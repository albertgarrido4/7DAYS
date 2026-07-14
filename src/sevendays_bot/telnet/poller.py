"""Periodically asks the server for state the log doesn't push on its own.

Two things the log never tells us and we have to go and fetch:

  * `gt` — the game clock. The only signal the blood moon machine trusts.
  * `lp` — player list. Carries the cumulative zombie-kill counter (the horde ranking is a
    delta of it), the position (the only source for `!sethome` / `!back`, since the death
    event has no coordinates) and health (the only way to detect damage during a TP warmup).

`lp` is polled fast (a few seconds) because `!back` is only as precise as the last poll before
the player died.

Responses come back mixed into the normal log stream and are picked up by the parser like any
other line — there is no request/response correlation.
"""

from __future__ import annotations

import asyncio
import logging

from ..config import Config
from .client import TelnetClient

log = logging.getLogger(__name__)


class Poller:
    def __init__(self, client: TelnetClient, cfg: Config) -> None:
        self._client = client
        self._cfg = cfg

    async def run(self) -> None:
        await self._client.ready.wait()
        # Once, at startup: the server version (helps diagnose a parser mismatch), the game
        # prefs the blood moon prediction depends on, and the entity listing.
        await self._client.send("version")
        await self._client.send("gg")
        if self._cfg.apocalypse_enabled:
            # Prints `<index> <className>` for every entity the server knows about. The
            # apocalypse spawner picks its zombies from this, because the indices it needs are
            # not stable across versions and must never be hardcoded.
            await self._client.send(self._cfg.apocalypse_catalog_command)

        await asyncio.gather(
            self._loop("gt", self._cfg.poll_interval),
            self._loop("lp", self._cfg.player_poll_interval),
        )

    async def _loop(self, command: str, interval: int) -> None:
        while True:
            await self._client.ready.wait()
            await self._client.send(command)
            await asyncio.sleep(interval)
