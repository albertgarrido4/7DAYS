"""The two clock-manipulation chat commands.

`!vendedor` — jump FORWARD to the next 06:00. There is no console command that restocks a
trader, but stock rolls over at 06:00, so skipping the clock there does the job. Past 06:00
that's tomorrow; in the small hours it's *today* 06:00 (jumping to tomorrow would burn a day).

`!atrasar` — jump BACK to yesterday 06:00. The coward's button: it postpones the apocalypse
by a day, and the whole server gets told exactly whose fault that is.

They live in one manager because they are the same dangerous thing — moving time for
EVERYONE.

The guards are mirror images, both about the horde:
  * `!vendedor` must NOT work on a horde day (jumping past midnight would skip the horde);
  * `!atrasar` must ONLY work on a horde day (its entire purpose is postponing tonight's
    horde), and not once the horde has started — no rewinding out of a fight.

The current time comes from the `gt` poll and can be up to POLL_INTERVAL stale. Harmless for
`!vendedor` (the target is always ahead). For `!atrasar` the target is yesterday, far from any
staleness window.

One knock-on effect handled elsewhere: when the clock moves backwards, BloodMoonTracker
re-arms its once-per-horde announcements, so the postponed apocalypse gets announced again.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from ..bus import EventBus
from ..commands import PrivateMessage, Say, SetGameTime
from ..config import Config
from ..telnet.events import ChatMessage, GameTime, PlayerListEntry
from .stats import PlayerRegistry

log = logging.getLogger(__name__)

VENDEDOR = "!vendedor"
ATRASAR = "!atrasar"

RESET_HOUR = 6
"""Both commands land at 06:00: trader restock time, and a clean start of day."""


class TimeSkipManager:
    def __init__(
        self,
        bus: EventBus,
        cfg: Config,
        registry: PlayerRegistry,
        is_bloodmoon_active: Callable[[], bool],
        is_horde_day: Callable[[int], bool],
    ) -> None:
        self._bus = bus
        self._cfg = cfg
        self._registry = registry
        self._is_bloodmoon_active = is_bloodmoon_active
        self._is_horde_day = is_horde_day

        self._now: GameTime | None = None

    def register(self) -> None:
        if not self._cfg.timeskip_enabled:
            log.info("!vendedor / !atrasar desactivados.")
            return
        self._bus.subscribe(GameTime, self.on_game_time)
        self._bus.subscribe(ChatMessage, self.on_chat)

    async def on_game_time(self, now: GameTime) -> None:
        self._now = now

    async def on_chat(self, message: ChatMessage) -> None:
        if message.is_from_server:
            return
        command = message.text.strip().casefold()
        if command not in (VENDEDOR, ATRASAR):
            return

        # Same rule as every chat command: the player must be in `lp`, or we ignore it.
        entry = self._registry.resolve(
            platform_id=message.platform_id,
            entity_id=message.entity_id,
            name=message.sender,
        )
        if entry is None:
            return

        if self._now is None:
            await self._tell(entry, "Aun no se la hora del juego. Prueba en unos segundos.")
            return

        if command == VENDEDOR:
            await self._vendedor(entry, self._now)
        else:
            await self._atrasar(entry, self._now)

    # ── !vendedor ───────────────────────────────────────────────────────────

    async def _vendedor(self, entry: PlayerListEntry, now: GameTime) -> None:
        if self._is_bloodmoon_active():
            await self._tell(entry, "No puedes adelantar el tiempo durante la horda.")
            return

        # Before dawn, today's 06:00 hasn't happened yet — jumping to tomorrow would waste a
        # whole day. Past dawn, the next restock is tomorrow's.
        target_day = now.day if now.hour < RESET_HOUR else now.day + 1

        # The dodge guard: a jump that crosses tonight's midnight skips tonight's horde.
        # (A same-day jump to 06:00 doesn't — tonight still happens.)
        if target_day != now.day and self._is_horde_day(now.day):
            await self._tell(
                entry,
                "Hoy es dia de horda: adelantar el tiempo se la saltaria. "
                "Si lo que quieres es librarte del apocalipsis, eso es !atrasar.",
            )
            return

        log.info(
            "%s adelanta el tiempo: dia %d %02d:%02d -> dia %d 06:00",
            entry.name, now.day, now.hour, now.minute, target_day,
        )
        # Announce to EVERYONE before the jump. The sun teleporting across the sky with no
        # explanation is the kind of thing that gets the server blamed for being haunted.
        await self._bus.publish(
            Say(
                text=(
                    f"{entry.name} ha adelantado el tiempo al dia {target_day}, 06:00. "
                    f"Tienda del vendedor reseteada."
                ),
                color=self._cfg.color_info,
            )
        )
        await self._bus.publish(SetGameTime(day=target_day, hour=RESET_HOUR, minute=0))

    # ── !atrasar ────────────────────────────────────────────────────────────

    async def _atrasar(self, entry: PlayerListEntry, now: GameTime) -> None:
        # Order matters: on a horde night both conditions hold, and "ya ha empezado" is the
        # answer that actually explains why rewinding is no longer on the table.
        if self._is_bloodmoon_active():
            await self._tell(
                entry, "La horda ya ha empezado: ahora te aguantas y peleas."
            )
            return

        if not self._is_horde_day(now.day):
            await self._tell(
                entry, "Hoy no toca apocalipsis. No hay nada que atrasar."
            )
            return

        if now.day <= 1:
            await self._tell(entry, "No se puede retroceder mas: es el primer dia.")
            return

        target_day = now.day - 1
        log.info(
            "%s ATRASA el tiempo: dia %d %02d:%02d -> dia %d 06:00",
            entry.name, now.day, now.hour, now.minute, target_day,
        )
        # Public shaming is the feature, not a side effect. Red, like the apocalypse
        # they're running from.
        await self._bus.publish(
            Say(
                text=(
                    f"{entry.name} es un cagon: atrasamos al dia {target_day} porque "
                    f"tiene miedo del apocalipsis."
                ),
                color=self._cfg.color_bloodmoon,
            )
        )
        await self._bus.publish(SetGameTime(day=target_day, hour=RESET_HOUR, minute=0))

    # ── shared ──────────────────────────────────────────────────────────────

    async def _tell(self, entry: PlayerListEntry, text: str) -> None:
        await self._bus.publish(
            PrivateMessage(
                target=str(entry.entity_id),
                player_name=entry.name,
                text=text,
                color=self._cfg.color_info,
            )
        )
