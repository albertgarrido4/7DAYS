"""Item rewards for the top-3 killers of each blood moon.

The ranking already exists (`HordeReport.scores`, sorted, kills > 0); this hands the podium
actual loot via the `give` telnet command. Verified against the server: `give` DROPS the item
at the player's feet, so it only works while they're online. A top-3 player who logged off
before the horde ended (04:00) gets their reward saved and delivered on their next join.

Two things to know:

  * **The work runs in its own task, never inline.** Both handlers need a fresh `lp` to resolve
    live entity ids, and waiting for `lp` while sitting on the telnet reader loop's stack would
    block the very response we're waiting for — the exact deadlock that made `!dron` always say
    "no drone found". So the handlers spawn a task and return immediately.

  * **A partial report pays nobody.** If the bot came up mid-horde the kill counts aren't
    trustworthy, and this project would rather give nothing than reward bad data.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

from ..bus import EventBus
from ..commands import GiveItem, PrivateMessage, RequestPlayerList, Say
from ..config import Config
from ..models import RewardItem
from ..storage.db import Database
from ..telnet.events import PlayerJoined, PlayerListEntry
from .events import BloodMoonEnded, KillMilestone

log = logging.getLogger(__name__)

# Rank (1 = winner) → items. Item names are exact `listitems` class names, each dropped live
# against the server (7DTD V 3.0.1) and confirmed to actually materialise — a `listitems` hit
# alone is NOT enough (some questReward*Bundle items report "Dropped item" and give nothing).
# Edit freely; `quality` only matters for items that have one (weapons, tools, armour).
REWARDS: dict[int, list[RewardItem]] = {
    1: [RewardItem("thrownGrenadeNukeAdmin", 50), RewardItem("ammoBundle762mmBulletBall", 10)],
    2: [RewardItem("ammoRocketFrag", 40), RewardItem("ammoRocketHE", 40)],
    3: [RewardItem("questRewardT4FoodBundle", 1), RewardItem("drinkCanMegaCrush", 20)],
}

# Given to a player every time they cross a kill milestone (each STATS_MILESTONE_STEP zombies,
# 1000 by default). Same verified-items rule as REWARDS.
MILESTONE_REWARD: list[RewardItem] = [
    RewardItem("ammoBundle762mmBulletBall", 5),
    RewardItem("drinkCanMegaCrush", 10),
    RewardItem("questRewardT3FoodBundle", 1),
    RewardItem("ammoRocketFrag", 20),
]

# Friendly names for the chat announcement only — the class names are ugly. Falls back to the
# class name when a mapping is missing.
DISPLAY_NAMES: dict[str, str] = {
    "thrownGrenadeNukeAdmin": "granadas nucleares",
    "ammoBundle762mmBulletBall": "cajas de balas 7.62",
    "ammoRocketFrag": "cohetes Frag",
    "ammoRocketHE": "cohetes HE",
    "questRewardT4FoodBundle": "caja de comida T4",
    "questRewardT3FoodBundle": "caja de comida T3",
    "drinkCanMegaCrush": "Mega Crush",
}

# Seconds to gather a fresh `lp` response. The socket round-trip is near-instant, but give the
# server a beat. Tests patch this down.
PLAYER_LIST_WINDOW = 3.0

# Seconds between consecutive `give`s. Measured against the real server: three back-to-back
# gives produced only two "Dropped item" confirmations — commands fired in a burst can go
# missing. Nobody is waiting on milliseconds at 04:00, and a winner silently losing half their
# prize is exactly the kind of quiet failure this project keeps having to hunt down.
GIVE_INTERVAL = 0.5


def describe(items: Sequence[RewardItem]) -> str:
    return ", ".join(f"{it.count}x {DISPLAY_NAMES.get(it.item, it.item)}" for it in items)


class RewardManager:
    def __init__(self, bus: EventBus, cfg: Config, db: Database) -> None:
        self._bus = bus
        self._cfg = cfg
        self._db = db

        self._collecting = False
        self._seen: list[PlayerListEntry] = []
        self._collect_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()

    def register(self) -> None:
        if not self._cfg.rewards_enabled:
            log.info("Recompensas desactivadas.")
            return
        self._bus.subscribe(BloodMoonEnded, self.on_horde_ended)
        self._bus.subscribe(PlayerJoined, self.on_player_joined)
        self._bus.subscribe(KillMilestone, self.on_milestone)
        self._bus.subscribe(PlayerListEntry, self._on_player_entry)

    async def drain(self) -> None:
        """Wait for any in-flight give-out. Used on shutdown, and by the tests."""
        if self._tasks:
            await asyncio.gather(*tuple(self._tasks), return_exceptions=True)

    # ── ingest ──────────────────────────────────────────────────────────────

    async def _on_player_entry(self, entry: PlayerListEntry) -> None:
        if self._collecting:
            self._seen.append(entry)

    async def on_horde_ended(self, event: BloodMoonEnded) -> None:
        # Off the reader loop's stack: the give-out waits for a fresh `lp`, and blocking here
        # would stop that `lp` from ever being read. See the module docstring / the !dron bug.
        self._spawn(self._process_horde_end(event))

    async def on_player_joined(self, event: PlayerJoined) -> None:
        self._spawn(self._deliver_pending(event.name))

    async def on_milestone(self, event: KillMilestone) -> None:
        # A milestone is crossed by killing a zombie, so the player is online right now — no
        # pending path needed. Off the reader loop's stack all the same (fresh `lp`).
        if MILESTONE_REWARD:
            self._spawn(self._reward_milestone(event.name))

    # ── the actual work (in tasks) ───────────────────────────────────────────

    async def _process_horde_end(self, event: BloodMoonEnded) -> None:
        try:
            report = event.report
            if report.partial:
                log.info("Recompensas omitidas: informe parcial, los kills no son fiables.")
                return

            top3 = [s for s in report.scores if s.kills > 0][:3]
            if not top3:
                return

            online = await self._fresh_players()
            lines: list[str] = []
            dropped = False
            for rank, score in enumerate(top3, start=1):
                items = REWARDS.get(rank)
                if not items:
                    continue
                entry = online.get(score.key)
                label = f"{rank}o {score.name} ({describe(items)})"
                if entry is not None:
                    await self._give_all(str(entry.entity_id), items)
                    log.info("Premio de puesto %d entregado a %s", rank, score.name)
                    lines.append(label)
                    dropped = True
                else:
                    await self._db.add_pending_rewards(
                        score.key, score.name, report.day, items
                    )
                    log.info(
                        "Premio de puesto %d guardado para %s (offline)", rank, score.name
                    )
                    lines.append(f"{label} (al reconectar)")

            if lines:
                text = "[PREMIOS] Recompensas del top 3: " + " | ".join(lines)
                if dropped:
                    # `give` drops loot on the ground, not into the inventory — so a full
                    # inventory is fine, but players must know to look DOWN, not in their bag.
                    text += ". Recogedlos del suelo, estan a vuestros pies."
                await self._bus.publish(Say(text=text, color=self._cfg.color_info))
        except Exception:  # noqa: BLE001 - a reward hiccup must not take down the bot
            log.exception("Falló el reparto de recompensas de la horda")

    async def _deliver_pending(self, name: str) -> None:
        try:
            online = await self._fresh_players()
            entry = next(
                (e for e in online.values() if e.name.casefold() == name.casefold()), None
            )
            if entry is None:
                # They fired PlayerJoined but aren't in `lp` yet; the next join (or a manual
                # reconnect) will catch it. The rewards stay safely in the table.
                return

            pending = await self._db.get_pending_rewards(entry.key)
            if not pending:
                return

            await self._give_all(str(entry.entity_id), pending)
            await self._db.clear_pending_rewards(entry.key)
            await self._bus.publish(
                PrivateMessage(
                    target=str(entry.entity_id),
                    player_name=entry.name,
                    text=(
                        f"Tienes premios de la ultima horda: {describe(pending)}. "
                        f"Los tienes a tus pies."
                    ),
                    color=self._cfg.color_info,
                )
            )
            log.info("Premios pendientes entregados a %s", entry.name)
        except Exception:  # noqa: BLE001
            log.exception("Falló la entrega de premios pendientes a %s", name)

    async def _reward_milestone(self, name: str) -> None:
        try:
            online = await self._fresh_players()
            entry = next(
                (e for e in online.values() if e.name.casefold() == name.casefold()), None
            )
            if entry is None:
                # Crossed the milestone but not resolvable this instant. The stats module still
                # announces it; we just skip the loot (nowhere to drop it). No pending path —
                # milestones are earned live, not owed.
                log.info("Hito de %s pero no está en lp ahora mismo; sin premio.", name)
                return

            await self._give_all(str(entry.entity_id), MILESTONE_REWARD)
            await self._bus.publish(
                PrivateMessage(
                    target=str(entry.entity_id),
                    player_name=entry.name,
                    text=(
                        f"Premio por tu hito de kills: {describe(MILESTONE_REWARD)}. "
                        f"A tus pies."
                    ),
                    color=self._cfg.color_info,
                )
            )
            log.info("Premio de hito entregado a %s", entry.name)
        except Exception:  # noqa: BLE001
            log.exception("Falló el premio de hito para %s", name)

    async def _give_all(self, target: str, items: Sequence[RewardItem]) -> None:
        for i, it in enumerate(items):
            if i:
                # Space them out — see GIVE_INTERVAL. A burst loses commands.
                await asyncio.sleep(GIVE_INTERVAL)
            await self._bus.publish(
                GiveItem(target=target, item=it.item, count=it.count, quality=it.quality)
            )

    # ── helpers ───────────────────────────────────────────────────────────────

    async def _fresh_players(self) -> dict[str, PlayerListEntry]:
        """Force an `lp` and return who's online now, keyed by canonical player key.

        The shared registry accumulates and never evicts, so it can't tell us who is online
        *right now* — a player who left mid-horde still has a stale entry. A fresh `lp` can.
        """
        async with self._collect_lock:
            self._seen.clear()
            self._collecting = True
            try:
                await self._bus.publish(RequestPlayerList())
                await asyncio.sleep(PLAYER_LIST_WINDOW)
                return {e.key: e for e in self._seen}
            finally:
                self._collecting = False
                self._seen.clear()

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
