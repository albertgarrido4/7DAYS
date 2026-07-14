"""Drops a stat into the game chat every so often, and shouts about kill milestones.

Rules that keep it from becoming noise:

  * **Never announce to an empty server.** A stat broadcast nobody reads is just telnet
    traffic. If there's nobody online, we skip the tick entirely.
  * **Never the same stat twice in a row.** The whole point of a rotation is that it rotates.
  * **A stat with no data is skipped, not faked.** No deaths yet? Then there is no "top
    muertes", and we pick something else instead of printing an empty podium.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Callable

from ..bus import EventBus
from ..commands import Say
from ..config import Config
from ..domain.events import KillMilestone
from ..domain.players import PlayerStatsTracker
from ..domain.stats import PlayerRegistry
from ..telnet.events import ChatMessage

log = logging.getLogger(__name__)

STATS_COMMAND = "!stats"


def number(value: int) -> str:
    """7243 → '7.243'. Spanish thousands separator."""
    return f"{value:,}".replace(",", ".")


def duration(seconds: float) -> str:
    total_minutes = int(seconds // 60)
    hours, minutes = divmod(total_minutes, 60)
    if hours and minutes:
        return f"{hours}h {minutes}min"
    if hours:
        return f"{hours}h"
    return f"{minutes}min"


def _podium(entries: list[tuple[str, str]]) -> str:
    return " · ".join(f"{i + 1}. {name} ({value})" for i, (name, value) in enumerate(entries))


class StatsAnnouncer:
    def __init__(
        self,
        bus: EventBus,
        cfg: Config,
        tracker: PlayerStatsTracker,
        registry: PlayerRegistry,
    ) -> None:
        self._bus = bus
        self._cfg = cfg
        self._tracker = tracker
        self._registry = registry
        self._last: str | None = None

        # Each builder returns a line, or None when it has nothing worth saying yet.
        self._builders: dict[str, Callable[[], str | None]] = {
            "top_kills": self._top_kills,
            "top_deaths": self._top_deaths,
            "top_level": self._top_level,
            "current_life": self._current_life,
            "survival_record": self._survival_record,
            "best_ratio": self._best_ratio,
            "server_total": self._server_total,
        }

    def register(self) -> None:
        if not self._cfg.stats_enabled:
            log.info("Estadísticas periódicas desactivadas.")
            return
        self._bus.subscribe(KillMilestone, self.on_milestone)
        self._bus.subscribe(ChatMessage, self.on_chat)

    # ── on demand ───────────────────────────────────────────────────────────

    async def on_chat(self, message: ChatMessage) -> None:
        """`!stats` — una estadística ahora mismo, sin esperar al siguiente tick.

        Esperar media hora para comprobar si algo funciona es un ciclo de prueba pésimo, y ya
        nos costó una horda entera con el apocalipsis.
        """
        if message.is_from_server:
            return
        if message.text.strip().casefold() != STATS_COMMAND:
            return
        await self.announce_once()

    # ── milestones ──────────────────────────────────────────────────────────

    async def on_milestone(self, event: KillMilestone) -> None:
        await self._say(
            f"[STATS] ATENCION: {event.name} acaba de llegar a "
            f"{number(event.kills)} zombis matados."
        )

    # ── periodic rotation ───────────────────────────────────────────────────

    async def run(self) -> None:
        if not self._cfg.stats_enabled:
            return
        log.info(
            "Estadísticas en el chat cada %d minutos", self._cfg.stats_interval // 60
        )
        while True:
            await asyncio.sleep(self._cfg.stats_interval)
            try:
                await self.announce_once()
            except Exception:  # noqa: BLE001 - a bad stat must not kill the loop
                log.exception("Falló el anuncio de estadísticas")

    async def announce_once(self) -> bool:
        """Publish one stat. Returns False when there was nothing to say."""
        # All three reasons for saying nothing log at INFO. "It just doesn't do anything and
        # nobody says why" is the failure mode this project keeps having to fix.
        if not self._registry.has_data:
            log.info("Estadísticas: nadie conectado, no se anuncia nada.")
            return False

        message = self._pick()
        if message is None:
            log.info("Estadísticas: todavía no hay datos suficientes para ninguna.")
            return False

        log.info("Estadísticas: %s", message)
        await self._say(message)
        return True

    def _pick(self) -> str | None:
        """A stat that has data, and isn't the one we just showed."""
        candidates = [name for name in self._builders if name != self._last]
        random.shuffle(candidates)
        for name in candidates:
            if (line := self._builders[name]()) is not None:
                self._last = name
                return line
        # Everything else was empty — fall back to repeating the last one if it still works.
        if self._last and (line := self._builders[self._last]()) is not None:
            return line
        return None

    # ── the stats themselves ────────────────────────────────────────────────

    def _top_kills(self) -> str | None:
        top = self._tracker.top_by_kills(3)
        if not top:
            return None
        return "[STATS] TOP KILLS: " + _podium(
            [(p.name, number(p.zombie_kills)) for p in top]
        )

    def _top_deaths(self) -> str | None:
        top = self._tracker.top_by_deaths(3)
        if not top:
            return None
        return "[STATS] TOP MUERTES: " + _podium([(p.name, number(p.deaths)) for p in top])

    def _top_level(self) -> str | None:
        top = self._tracker.top_by_level(3)
        if not top:
            return None
        return "[STATS] TOP NIVEL: " + _podium([(p.name, str(p.level)) for p in top])

    def _current_life(self) -> str | None:
        best = self._tracker.longest_current_life()
        if best is None or best.alive_seconds < 60:
            return None
        return (
            f"[STATS] {best.name} lleva {duration(best.alive_seconds)} de juego sin morir. "
            f"Nadie aguanta mas."
        )

    def _survival_record(self) -> str | None:
        best = self._tracker.survival_record()
        if best is None or best.longest_alive_seconds < 60:
            return None
        return (
            f"[STATS] RECORD DE SUPERVIVENCIA: {best.name} aguanto "
            f"{duration(best.longest_alive_seconds)} sin morir."
        )

    def _best_ratio(self) -> str | None:
        best = self._tracker.best_ratio()
        if best is None:
            return None
        return (
            f"[STATS] MEJOR RATIO: {best.name}, {best.kill_ratio:.0f} zombis "
            f"por cada muerte."
        )

    def _server_total(self) -> str | None:
        total = self._tracker.total_kills()
        if total <= 0:
            return None
        deaths = self._tracker.total_deaths()
        return (
            f"[STATS] En este servidor se han matado {number(total)} zombis, "
            f"a cambio de {number(deaths)} muertes."
        )

    async def _say(self, text: str) -> None:
        await self._bus.publish(Say(text=text, color=self._cfg.color_info))
