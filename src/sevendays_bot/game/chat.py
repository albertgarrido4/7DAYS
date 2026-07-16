"""Mirrors the same announcements into the in-game chat.

The counterpart of `bot/embeds.py`: identical events, plain text instead of embeds. Keeping the
two apart means the Discord formatting can get as fancy as it likes without ever risking a
broken `say` line (and vice versa).

In-game chat is one line at a time and narrow, so the horde report is trimmed to the podium
plus a total. The full ranking lives in Discord.
"""

from __future__ import annotations

import logging

from ..bus import EventBus
from ..commands import Say
from ..config import Config
from ..domain.events import (
    BloodMoonEnded,
    BloodMoonForecast,
    BloodMoonImminent,
    BloodMoonStarted,
    BloodMoonTonight,
    ServerRestartWarning,
)

log = logging.getLogger(__name__)

PODIUM = 3


class GameChatAnnouncer:
    def __init__(self, bus: EventBus, cfg: Config) -> None:
        self._bus = bus
        self._cfg = cfg

    def register(self) -> None:
        if not self._cfg.game_chat_enabled:
            log.info("Anuncios en el chat del juego desactivados.")
            return
        self._bus.subscribe(BloodMoonForecast, self._on_forecast)
        self._bus.subscribe(BloodMoonTonight, self._on_tonight)
        self._bus.subscribe(BloodMoonImminent, self._on_imminent)
        self._bus.subscribe(BloodMoonStarted, self._on_started)
        self._bus.subscribe(BloodMoonEnded, self._on_ended)
        self._bus.subscribe(ServerRestartWarning, self._on_restart)

    async def _blood(self, text: str) -> None:
        """Everything blood-moon related goes out in red."""
        await self._bus.publish(Say(text=text, color=self._cfg.color_bloodmoon))

    async def _say(self, text: str) -> None:
        await self._bus.publish(Say(text=text, color=self._cfg.color_info))

    @staticmethod
    def _tag(is_apocalypse: bool) -> str:
        return "[APOCALIPSIS]" if is_apocalypse else "[BLOOD MOON]"

    @staticmethod
    def _days(count: int) -> str:
        return f"{count} dia" if count == 1 else f"{count} dias"

    @staticmethod
    def _faltan(count: int) -> str:
        """Verb agreement: 'Falta 1 dia', 'Faltan 2 dias'."""
        return f"Falta {count} dia" if count == 1 else f"Faltan {count} dias"

    async def _on_forecast(self, event: BloodMoonForecast) -> None:
        tag = self._tag(event.is_apocalypse)

        if event.uncertain and event.window:
            low, high = event.window
            await self._blood(
                f"{tag} Se acerca la horda: puede caer entre el dia {low} y el {high}."
            )
            return

        if event.is_apocalypse:
            await self._blood(
                f"{tag} {self._faltan(event.days_until)} para el APOCALIPSIS "
                f"del dia {event.horde_day}. Reforzad la base y cargad municion."
            )
            return

        line = (
            f"{tag} {self._faltan(event.days_until)} "
            f"para la horda del dia {event.horde_day}."
        )
        # On a normal forecast, also say how far the apocalypse still is — that's the whole
        # point of having a bigger event: knowing it's coming.
        if event.days_until_apocalypse and event.apocalypse_day:
            line += (
                f" Y {self._days(event.days_until_apocalypse)} para el APOCALIPSIS "
                f"(dia {event.apocalypse_day})."
            )
        await self._blood(line)

    async def _on_tonight(self, event: BloodMoonTonight) -> None:
        if event.is_apocalypse:
            await self._blood(
                f"[APOCALIPSIS] Hoy es dia {event.horde_day} y toca APOCALIPSIS. "
                f"A las 22:00 esto se llena de zombis. Preparaos de verdad."
            )
            return
        await self._blood(
            f"[BLOOD MOON] Hoy es dia {event.horde_day}: la horda entra a las 22:00. Preparaos."
        )

    async def _on_imminent(self, event: BloodMoonImminent) -> None:
        await self._blood(
            f"{self._tag(event.is_apocalypse)} La horda entra en 1 hora de juego "
            f"(~{event.real_minutes_left:.0f} min reales). "
            f"Ultima oportunidad para volver a la base."
        )

    async def _on_started(self, event: BloodMoonStarted) -> None:
        if event.is_apocalypse:
            await self._blood(
                f"[APOCALIPSIS] El APOCALIPSIS del dia {event.horde_day} ha EMPEZADO. "
                f"Que dios os pille confesados."
            )
            return
        await self._blood(f"[BLOOD MOON] La horda del dia {event.horde_day} ha EMPEZADO. Suerte.")

    async def _on_ended(self, event: BloodMoonEnded) -> None:
        report = event.report
        await self._blood(
            f"{self._tag(report.apocalypse)} Horda del dia {report.day} terminada. "
            f"{report.total_kills} zombis matados."
        )

        tag = self._tag(report.apocalypse)
        if report.partial:
            await self._blood(
                f"{tag} (El bot se conecto con la horda empezada: recuento parcial)"
            )

        ranked = [s for s in report.scores if s.kills > 0][:PODIUM]
        if not ranked:
            await self._blood(f"{tag} Nadie mato un solo zombi.")
            return

        podium = " | ".join(
            f"{i + 1}. {score.name}: {score.kills}" for i, score in enumerate(ranked)
        )
        await self._blood(f"{tag} Ranking: {podium}")

    async def _on_restart(self, event: ServerRestartWarning) -> None:
        if event.minutes_left <= 1:
            await self._say("[SERVER] Reinicio inminente. Poneos a salvo y desconectad.")
            return
        await self._say(
            f"[SERVER] Reinicio programado en {event.minutes_left} minutos. Buscad un sitio seguro."
        )
