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
class SetGameTime:
    """Advance the world clock (`settime <day> <hour> <minute>`).

    This changes time for EVERYONE on the server — crops, quests, bedroll expiry, and most
    importantly the blood moon schedule. Whoever publishes this is responsible for having
    checked that the jump doesn't skip a horde night; the executor just sends it.
    """

    day: int
    hour: int
    minute: int


@dataclass(frozen=True, slots=True)
class SpawnZombie:
    """Spawn one zombie at a position, during an apocalypse horde.

    `spawnentityat` takes a numeric index, so `index` is what actually goes on the wire. But an
    index means nothing on its own — it's a position in a list that shifts between game versions
    and mod loadouts, and a stale one spawns a trader or a vehicle instead of a zombie.

    So the `name` travels with it, straight from the server's own entity listing, and the
    executor refuses to send anything whose name doesn't say zombie. Never build one of these
    from a hardcoded number.
    """

    position: Position
    index: int
    name: str


@dataclass(frozen=True, slots=True)
class GiveItem:
    """Drop an item in front of a player (`give <target> <item> <amount> [quality]`).

    Verified against the server: `give` DROPS the item at the player's feet, so the target must
    be online and loaded — an offline target is the caller's problem, not the executor's.

    `item` is an exact item class name from `listitems` (e.g. `gunMGT3M60`). The executor
    refuses anything that isn't a bare alphanumeric token, so a stray name can't inject a
    console command.
    """

    target: str
    """Entity id of the player. Resolved at give-time — entity ids are only session-stable."""
    item: str
    count: int
    quality: int | None = None
    """Only meaningful for items that have a quality (weapons, tools). Omitted when None."""


@dataclass(frozen=True, slots=True)
class SpawnSupply:
    """Spawn a supply crate at a position (`spawnentityat <entity> <x> <y> <z>`).

    A separate command from `SpawnZombie` on purpose: the crate is deliberately NOT a zombie,
    so it can't share the `is_zombie` guard. The entity name comes from config
    (`apocalypse_supply_entity`, verified against the server), not from player input.

    Verified caveat: `spawnentityat sc_General` DOES spawn the crate, but the game's air-drop
    manager doesn't register it ("not in the list"), and it despawns after a few seconds — fine
    for whoever's standing on the point, tight for anyone who has to run there.
    """

    position: Position


@dataclass(frozen=True, slots=True)
class RequestEntityList:
    """Ask for an `le` right now.

    Not polled on a schedule: the listing is every entity in the world (loot bags included, so
    hundreds of lines) and only `!dron` ever needs it.
    """


@dataclass(frozen=True, slots=True)
class RequestPlayerList:
    """Ask for an `lp` right now, off the normal polling cadence.

    The teleport warmup needs a *fresh* position at t=0 and t=5s; it can't wait for the next
    scheduled poll.
    """
