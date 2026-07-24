"""Periodic health line for the server's game process, logged to the terminal.

The bot runs **off-box** from the 7DTD server, so it can't read the machine's CPU or total RAM
(that would need an agent on the server itself). What the telnet *does* expose is the game
server's own periodic `Time: ...` line — see `ServerStatus`. This module keeps the last one seen
and prints a compact summary every `MONITOR_INTERVAL` seconds:

    RSS (resident memory of the game process) → the closest signal to "RAM in use"
    FPS (server tick rate)                    → the standard proxy for "is the CPU coping"
    Heap / Max (Mono managed heap)            → a steady climb across reports smells like a leak

Output goes to the log, not to Discord or the game chat (that was the explicit ask). It never
drives any game state — it only observes.
"""

from __future__ import annotations

import asyncio
import logging

from ..bus import EventBus
from ..config import Config
from ..telnet.events import ServerStatus

log = logging.getLogger(__name__)


def _mb(value: float | None) -> str:
    return f"{value:.1f} MB" if value is not None else "—"


def _fps(value: float | None) -> str:
    return f"{value:.1f}" if value is not None else "—"


class ServerMonitor:
    """Caches the latest `ServerStatus` and logs a summary on a fixed cadence."""

    def __init__(self, bus: EventBus, cfg: Config) -> None:
        self._bus = bus
        self._cfg = cfg
        self._latest: ServerStatus | None = None

    def register(self) -> None:
        self._bus.subscribe(ServerStatus, self._on_status)

    async def _on_status(self, status: ServerStatus) -> None:
        # The `Time:` line arrives on the server's own schedule; we just keep the freshest one
        # and report it when the timer fires, rather than logging on every single line.
        self._latest = status

    def _format(self) -> str:
        if self._latest is None:
            return (
                "Estado del server: aún sin datos "
                "(esperando la línea 'Time:' que el servidor emite periódicamente)."
            )
        s = self._latest
        return (
            "Estado del server · "
            f"RAM proceso (RSS): {_mb(s.rss_mb)} · "
            f"Heap Mono: {_mb(s.heap_mb)} / {_mb(s.heap_max_mb)} · "
            f"FPS server: {_fps(s.fps)} · "
            f"Jugadores: {s.players} · Zombis: {s.zombies}"
        )

    async def run(self) -> None:
        if not self._cfg.monitor_enabled:
            log.info("Monitorización del server desactivada (MONITOR_ENABLED=false).")
            return

        log.info(
            "Monitorización del server: resumen cada %ss. Nota: el bot corre fuera de la "
            "máquina del servidor, así que estos son datos del PROCESO del juego (RSS/FPS/Heap), "
            "no la CPU ni la RAM total del equipo.",
            self._cfg.monitor_interval,
        )
        while True:
            await asyncio.sleep(self._cfg.monitor_interval)
            log.info(self._format())
