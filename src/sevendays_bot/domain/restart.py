"""Warns that the daily server restart is coming.

Unlike everything else in `domain/`, this one runs on the **real** clock, not the game clock —
the restart happens at 09:00 wall time. Hence the timezone in the config: a naive
`datetime.now()` on a server running UTC would fire the warnings at the wrong hour.

The bot only *announces*. It never sends `shutdown` — restarting is the job of whatever already
restarts the server (cron, panel, systemd). A bot that can kill the server is a bot that will
eventually kill the server by accident.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ..bus import EventBus
from ..config import Config
from .events import ServerRestartWarning

log = logging.getLogger(__name__)

CHECK_INTERVAL = 20.0


class RestartAnnouncer:
    def __init__(self, bus: EventBus, cfg: Config) -> None:
        self._bus = bus
        self._cfg = cfg
        self._tz = ZoneInfo(cfg.timezone)
        # Announcements already made, keyed by (date, minutes). Without this the 20-second
        # check loop would re-announce the same warning again and again.
        self._announced: set[tuple[date, int]] = set()

    def next_restart(self, now: datetime) -> datetime:
        hour, minute = self._cfg.restart_time
        today = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return today if today > now else today + timedelta(days=1)

    async def run(self) -> None:
        if not self._cfg.restart_enabled:
            log.info("Avisos de reinicio desactivados.")
            return

        hour, minute = self._cfg.restart_time
        log.info(
            "Avisos de reinicio: %02d:%02d %s, con %s minutos de antelación",
            hour, minute, self._cfg.timezone, list(self._cfg.restart_warnings),
        )
        while True:
            await self._check(datetime.now(self._tz))
            await asyncio.sleep(CHECK_INTERVAL)

    async def _check(self, now: datetime) -> None:
        restart_at = self.next_restart(now)
        minutes_left = (restart_at - now).total_seconds() / 60

        for threshold in sorted(self._cfg.restart_warnings):
            # Fire the moment we cross into the window, not at an exact tick — the loop only
            # wakes every 20s and would otherwise miss the minute entirely.
            if minutes_left <= threshold:
                key = (restart_at.date(), threshold)
                if key not in self._announced:
                    self._announced.add(key)
                    await self._bus.publish(
                        ServerRestartWarning(
                            minutes_left=threshold,
                            restart_at=restart_at,
                        )
                    )
                break

        # Once the restart time has passed, forget the day so tomorrow's warnings can fire.
        self._announced = {
            key for key in self._announced if key[0] >= restart_at.date()
        }
