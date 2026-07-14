"""The apocalypse horde: every Nth blood moon, we top the world up with extra zombies.

Two things to understand before touching this.

**How many zombies are actually out there.** The only source is `Zom: N` in the periodic
`Time:` status line, and that line arrives every ~30 seconds — not every second. If we simply
compared "last reported count < 60" on every spawn tick, we'd spawn for 30 seconds against a
stale number and blow way past the cap. So we keep a running estimate:

    estimate = last reported count + what we've spawned since that report

and the estimate resets every time a fresh report lands. It can only ever *over*-estimate (a
zombie killed between reports still counts), which errs towards spawning too few. That is the
safe direction: too few zombies is a boring night, too many is an unplayable server.

**What we spawn.** Class names from a fixed allowlist, never numeric entity ids — ids shift
between game versions and a stale one would cheerfully spawn a trader or a vehicle. The
executor independently refuses anything not starting with `zombie`, so this is belt and braces.
"""

from __future__ import annotations

import asyncio
import logging
import random

from ..bus import EventBus
from ..commands import PrivateMessage, Say, SpawnZombie
from ..config import Config
from ..models import Position
from ..storage.db import Database
from ..telnet.events import ChatMessage, PlayerListEntry, ServerStatus
from .events import ApocalypseSpawnPointSet, BloodMoonEnded, BloodMoonStarted
from .stats import PlayerRegistry

log = logging.getLogger(__name__)

# `!apocalipsis1` → slot 1. `!apocalipsis` on its own reports where the points are.
COMMAND_PREFIX = "!apocalipsis"
STATUS_COMMAND = "!apocalipsis"


class ApocalypseDirector:
    def __init__(
        self,
        bus: EventBus,
        cfg: Config,
        db: Database,
        registry: PlayerRegistry,
    ) -> None:
        self._bus = bus
        self._cfg = cfg
        self._db = db
        self._registry = registry

        self._reported_zombies: int | None = None
        self._spawned_since_report = 0
        self._spawn_task: asyncio.Task | None = None
        self._spawned_this_horde = 0

    def register(self) -> None:
        self._bus.subscribe(ChatMessage, self.on_chat)
        self._bus.subscribe(ServerStatus, self.on_server_status)
        if not self._cfg.apocalypse_enabled:
            log.info("Apocalipsis desactivado: no se spawnearán zombis extra.")
            return
        self._bus.subscribe(BloodMoonStarted, self.on_horde_started)
        self._bus.subscribe(BloodMoonEnded, self.on_horde_ended)

    # ── zombie headcount ────────────────────────────────────────────────────

    async def on_server_status(self, status: ServerStatus) -> None:
        self._reported_zombies = status.zombies
        self._spawned_since_report = 0

    @property
    def estimated_zombies(self) -> int:
        """Our best guess right now. See the module docstring for why this exists."""
        base = self._reported_zombies if self._reported_zombies is not None else 0
        return base + self._spawned_since_report

    # ── chat commands ───────────────────────────────────────────────────────

    async def on_chat(self, message: ChatMessage) -> None:
        if message.is_from_server:
            return
        text = message.text.strip().casefold()
        if not text.startswith(COMMAND_PREFIX):
            return

        entry = self._registry.resolve(
            platform_id=message.platform_id,
            entity_id=message.entity_id,
            name=message.sender,
        )
        if entry is None:
            return  # not in `lp` — offline or not loaded

        if not self._is_admin(entry):
            await self._tell(entry, "No tienes permiso para mover los puntos del apocalipsis.")
            return

        if text == STATUS_COMMAND:
            await self._report_points(entry)
            return

        suffix = text[len(COMMAND_PREFIX):]
        if not suffix.isdigit():
            await self._tell(entry, "Usa !apocalipsis1 o !apocalipsis2.")
            return

        slot = int(suffix)
        if not 1 <= slot <= self._cfg.apocalypse_spawn_slots:
            await self._tell(
                entry,
                f"Solo hay {self._cfg.apocalypse_spawn_slots} puntos: "
                f"!apocalipsis1 … !apocalipsis{self._cfg.apocalypse_spawn_slots}.",
            )
            return

        await self._set_point(entry, slot)

    async def _set_point(self, entry: PlayerListEntry, slot: int) -> None:
        if entry.position is None:
            await self._tell(entry, "No puedo leer tu posición ahora mismo, prueba otra vez.")
            return

        await self._db.set_spawn_point(slot, entry.position, set_by=entry.name)
        await self._tell(
            entry, f"Punto de apocalipsis {slot} guardado en {entry.position}."
        )
        log.info(
            "Punto de apocalipsis %d fijado por %s en %s", slot, entry.name, entry.position
        )
        await self._bus.publish(
            ApocalypseSpawnPointSet(
                slot=slot, position=entry.position, player_name=entry.name
            )
        )

    async def _report_points(self, entry: PlayerListEntry) -> None:
        points = await self._db.get_spawn_points()
        if not points:
            await self._tell(
                entry, "No hay puntos de apocalipsis. Ponte en el sitio y usa !apocalipsis1."
            )
            return
        listing = " · ".join(f"{slot}: {pos}" for slot, pos in sorted(points.items()))
        await self._tell(entry, f"Puntos de apocalipsis → {listing}")

    def _is_admin(self, entry: PlayerListEntry) -> bool:
        """Empty allowlist = anybody can move the spawn points.

        Worth knowing: whoever sets a point decides where the extra horde lands. An open
        allowlist means any player can aim it at someone else's base.
        """
        admins = self._cfg.apocalypse_admins
        if not admins:
            return True
        return entry.name.casefold() in admins or (entry.platform_id or "") in admins

    # ── the spawn loop ──────────────────────────────────────────────────────

    async def on_horde_started(self, event: BloodMoonStarted) -> None:
        if not event.is_apocalypse:
            return
        if self._spawn_task is not None:
            return

        points = await self._db.get_spawn_points()
        if not points:
            log.warning("Horda de APOCALIPSIS sin puntos de spawn configurados.")
            await self._bus.publish(
                Say(
                    text=(
                        "[APOCALIPSIS] No hay puntos de spawn configurados. "
                        "Usad !apocalipsis1 y !apocalipsis2 antes de la proxima."
                    ),
                    color=self._cfg.color_bloodmoon,
                )
            )
            return

        self._spawned_this_horde = 0
        self._spawn_task = asyncio.create_task(self._spawn_loop(list(points.values())))
        log.info("APOCALIPSIS: spawner arrancado en %d puntos", len(points))

    async def on_horde_ended(self, _: BloodMoonEnded) -> None:
        await self.stop()

    async def stop(self) -> None:
        task, self._spawn_task = self._spawn_task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        log.info("APOCALIPSIS: spawner detenido (%d zombis invocados)", self._spawned_this_horde)

    async def _spawn_loop(self, points: list[Position]) -> None:
        """One zombie per point, once per tick, while the world is below the cap.

        Runs from the start of the horde to the end of it — it's cancelled by `on_horde_ended`,
        not by any timer of its own. That way a horde that runs long doesn't stop being an
        apocalypse halfway through.
        """
        try:
            while True:
                if self.estimated_zombies < self._cfg.apocalypse_max_zombies:
                    for point in points:
                        await self._bus.publish(
                            SpawnZombie(position=point, entity=self._pick_zombie())
                        )
                        self._spawned_since_report += 1
                        self._spawned_this_horde += 1
                else:
                    log.debug(
                        "Apocalipsis en pausa: ~%d zombis vivos (tope %d)",
                        self.estimated_zombies,
                        self._cfg.apocalypse_max_zombies,
                    )
                await asyncio.sleep(self._cfg.apocalypse_spawn_interval)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a spawn failure must not take down the bot
            log.exception("El spawner del apocalipsis ha fallado")

    def _pick_zombie(self) -> str:
        return random.choice(self._cfg.apocalypse_zombies)

    async def _tell(self, entry: PlayerListEntry, text: str) -> None:
        await self._bus.publish(
            PrivateMessage(
                target=str(entry.entity_id),
                player_name=entry.name,
                text=text,
                color=self._cfg.color_info,
            )
        )
