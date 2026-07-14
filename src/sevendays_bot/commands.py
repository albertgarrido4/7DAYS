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
    """Send a line to the in-game global chat, visible to everyone."""

    text: str
    color: str | None = None
    """Hex, no `#` (e.g. "FF0000"). The executor wraps it in 7DTD's rich-text tags."""


@dataclass(frozen=True, slots=True)
class PrivateMessage:
    """Send a line to ONE player.

    Used for anything that only concerns that player (teleport countdowns, errors). Without
    this, five countdown ticks per teleport would spam the global chat for everyone.

    Vanilla 7DTD has no private-message console command — it comes from mods, and the exact
    name varies. The executor drives it from a configurable template
    (`PRIVATE_MESSAGE_COMMAND`) and falls back to a name-prefixed global `say` when private
    messaging is off.
    """

    target: str
    """Entity id, platform id or name."""
    player_name: str
    """Only used by the global-say fallback, to address the player by name."""
    text: str
    color: str | None = None


@dataclass(frozen=True, slots=True)
class TeleportPlayer:
    target: str
    """Entity id, platform id or name — `teleportplayer` accepts any of them."""
    position: Position


@dataclass(frozen=True, slots=True)
class SpawnZombie:
    """Spawn one zombie at a position, during an apocalypse horde.

    `entity` is a class name, never a numeric id: ids shift between versions and a stale one
    would happily spawn a trader, a vehicle or a deer. The executor refuses anything whose name
    doesn't start with `zombie`, so a typo in the config can't turn the horde into a petting zoo.
    """

    position: Position
    entity: str


@dataclass(frozen=True, slots=True)
class RequestPlayerList:
    """Ask for an `lp` right now, off the normal polling cadence.

    The teleport warmup needs a *fresh* position at t=0 and t=5s; it can't wait for the next
    scheduled poll.
    """
