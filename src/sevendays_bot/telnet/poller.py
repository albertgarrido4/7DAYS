"""Periodically asks the server for state the log doesn't push on its own.

`gt` gives us the clock (the only thing the blood moon machine trusts) and `lp` gives us the
cumulative zombie-kill counter per player, which is the only source of kill data at all.

Responses come back mixed into the normal log stream and are picked up by the parser like any
other line — there is no request/response correlation.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from ..config import Config
from .client import TelnetClient

log = logging.getLogger(__name__)


class Poller:
    def __init__(
        self,
        client: TelnetClient,
        cfg: Config,
        is_horde_active: Callable[[], bool],
    ) -> None:
        self._client = client
        self._cfg = cfg
        # A predicate, not the tracker itself: the telnet layer must not import the domain
        # (it's the wrong direction, and it's a circular import).
        self._is_horde_active = is_horde_active

    async def run(self) -> None:
        await self._client.ready.wait()
        # Ask once at startup: server version (helps diagnose parser mismatches) and the game
        # prefs the blood moon prediction depends on.
        await self._client.send("version")
        await self._client.send("gg")

        tick = 0
        while True:
            await self._client.ready.wait()
            await self._client.send("gt")

            # During the horde we poll `lp` on every tick: the final snapshot needs to be as
            # close to the 04:00 cutoff as possible, and players who log off mid-horde are
            # frozen at their last known snapshot.
            interval = self._cfg.poll_interval
            player_every = 1 if self._is_horde_active() else max(
                1, round(self._cfg.player_poll_interval / interval)
            )
            if tick % player_every == 0:
                await self._client.send("lp")

            tick += 1
            await asyncio.sleep(interval)
