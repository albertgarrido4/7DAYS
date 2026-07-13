"""Outbound commands: things the bot wants the *game server* to do.

These travel on the same bus as everything else. The domain publishes them; `telnet/executor.py`
is the only thing that consumes them and turns them into telnet strings.

Why not let the domain call the telnet client directly? Because then `domain/` would import
`telnet/`, the dependency arrow would point the wrong way, and the teleport logic would stop
being testable without a socket. This way a test just asserts "a TeleportPlayer was published".
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import Position


@dataclass(frozen=True, slots=True)
class Say:
    """Send a line to the in-game global chat."""

    text: str


@dataclass(frozen=True, slots=True)
class TeleportPlayer:
    target: str
    """Entity id, platform id or name — `teleportplayer` accepts any of them."""
    position: Position


@dataclass(frozen=True, slots=True)
class RequestPlayerList:
    """Ask for an `lp` right now, off the normal polling cadence.

    The teleport warmup needs a *fresh* position at t=0 and t=5s; it can't wait for the next
    scheduled poll.
    """
