"""Turns outbound `commands.*` into telnet command strings.

The only place in the codebase that writes to the game server. Everything upstream just
publishes an intent and stays testable.
"""

from __future__ import annotations

import logging

from ..bus import EventBus
from ..commands import RequestPlayerList, Say, TeleportPlayer
from .client import TelnetClient

log = logging.getLogger(__name__)

SAY_MAX_LENGTH = 200


def sanitise_say(text: str) -> str:
    """Make a string safe to pass inside `say "..."`.

    A double quote in the text would close the argument early, and the rest of the line would
    be interpreted by the server console as further commands — this is a command-injection
    guard, not cosmetics. Player names end up in these strings, and players choose their names.
    """
    cleaned = text.replace('"', "'").replace("\r", " ").replace("\n", " ")
    return cleaned[:SAY_MAX_LENGTH]


class TelnetExecutor:
    def __init__(self, client: TelnetClient, bus: EventBus) -> None:
        self._client = client
        self._bus = bus

    def register(self) -> None:
        self._bus.subscribe(Say, self._on_say)
        self._bus.subscribe(TeleportPlayer, self._on_teleport)
        self._bus.subscribe(RequestPlayerList, self._on_request_players)

    async def _on_say(self, command: Say) -> None:
        await self._client.send(f'say "{sanitise_say(command.text)}"')

    async def _on_teleport(self, command: TeleportPlayer) -> None:
        pos = command.position
        # `teleportplayer <target> <x> <y> <z>`; integers are what the console expects.
        await self._client.send(
            f"teleportplayer {command.target} "
            f"{round(pos.x)} {round(pos.y)} {round(pos.z)}"
        )
        log.info("Teletransportando %s a %s", command.target, pos)

    async def _on_request_players(self, _: RequestPlayerList) -> None:
        await self._client.send("lp")
