"""Greets players when they join, with a message that isn't the same one every time.

Two things that aren't obvious:

  * **The greeting is delayed a few seconds.** A player's chat window isn't ready the instant
    the server logs `joined the game`; a `say` fired at that exact moment can land before the
    client can render it, and the player sees nothing. `WELCOME_DELAY` covers that.

  * **The last message is never repeated back-to-back.** Pure `random.choice` happily says the
    same line twice in a row, which is exactly what makes a bot feel broken. We reshuffle
    around the previous pick instead.
"""

from __future__ import annotations

import asyncio
import logging
import random

from ..bus import EventBus
from ..commands import Say
from ..config import Config
from ..telnet.events import PlayerJoined

log = logging.getLogger(__name__)

# Edita libremente. `{name}` se sustituye por el nombre del jugador.
WELCOME_MESSAGES: tuple[str, ...] = (
    "{name} ha llegado al apocalipsis. Que dure.",
    "Bienvenido {name}. Recuerda: los zombis corren como negros.",
    "{name} se une a la partida. Un superviviente más para la horda.",
    "Atención: {name} acaba de entrar. Escondan la comida.",
    "Bienvenido {name}. Escribe !help para ver los comandos disponibles.",
    "{name} ha entrado al servidor. Suerte ahí fuera.",

    "Ya era hora, {name}. Hay piedra que picar.",
    "{name} aparece entre los escombros. Bienvenido.",
    "Bienvenido {name}. No mueras el primero, queda feo.",
    "{name} se ha conectado. La Blood Moon no espera a nadie.",
    "Un placer verte de nuevo, {name}. O eso creo.",
    "{name} entra en la zona. Que empiece la matanza.",
    "Bienvenido {name}. Usa !sethome antes de que sea tarde.",
    "{name} ha vuelto. Los zombis le echaban de menos.",
)



class WelcomeAnnouncer:
    def __init__(self, bus: EventBus, cfg: Config) -> None:
        self._bus = bus
        self._cfg = cfg
        self._last: str | None = None
        self._tasks: set[asyncio.Task] = set()

    def register(self) -> None:
        if not self._cfg.welcome_enabled:
            log.info("Mensajes de bienvenida desactivados.")
            return
        self._bus.subscribe(PlayerJoined, self.on_player_joined)

    def pick(self) -> str:
        """A random message, never the same one twice in a row."""
        options = [m for m in WELCOME_MESSAGES if m != self._last] or list(WELCOME_MESSAGES)
        choice = random.choice(options)
        self._last = choice
        return choice

    async def on_player_joined(self, event: PlayerJoined) -> None:
        task = asyncio.create_task(self._greet(event.name))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _greet(self, name: str) -> None:
        # Fire and forget: this must not block the event bus for `WELCOME_DELAY` seconds, or
        # every other handler waiting on the join event would stall behind it.
        await asyncio.sleep(self._cfg.welcome_delay)
        await self._bus.publish(
            Say(
                text=self.pick().format(name=name),
                color=self._cfg.color_info,
            )
        )

    async def drain(self) -> None:
        """Wait for pending greetings. Used on shutdown, and by the tests."""
        if self._tasks:
            await asyncio.gather(*tuple(self._tasks), return_exceptions=True)
