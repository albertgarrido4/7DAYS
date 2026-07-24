"""Typed events produced by the telnet parser.

These mirror what the *server* says. Anything derived (blood moon state, rankings) lives in
`domain/`, not here.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..models import Position


@dataclass(frozen=True, slots=True)
class GameTime:
    """Response to `gt`. The only clock the bot trusts."""

    day: int
    hour: int
    minute: int

    @property
    def total_minutes(self) -> int:
        """Absolute in-game minutes. Monotonic — safe to compare across days."""
        return self.day * 24 * 60 + self.hour * 60 + self.minute

    def __str__(self) -> str:
        return f"Día {self.day}, {self.hour:02d}:{self.minute:02d}"


@dataclass(frozen=True, slots=True)
class PlayerListEntry:
    """One line of `lp`.

    `zombie_kills` is the player's *cumulative* zombie kill counter for the whole save, not a
    per-horde value. The horde ranking is the delta of this field. See
    .claude/context/telnet-protocol.md.
    """

    entity_id: int
    name: str
    platform_id: str | None
    zombie_kills: int
    player_kills: int
    deaths: int
    position: Position | None = None
    """Where the player is. This is the ONLY source of position data — the log never emits a
    death location, so `!back` relies on the last position polled before the death."""
    level: int | None = None
    health: int | None = None
    """Used by the teleport warmup: a drop in health means the player was hit. The log has no
    damage event, so this delta is how we detect it."""
    ping: int | None = None

    @property
    def key(self) -> str:
        """Canonical identity. Falls back to the entity id, which is only session-stable."""
        return self.platform_id or f"eid:{self.entity_id}"

    @property
    def is_stable(self) -> bool:
        """True when the identity survives a reconnect (i.e. we have a platform id)."""
        return self.platform_id is not None


@dataclass(frozen=True, slots=True)
class EntityListEntry:
    """One line of `le` (listents).

    The only way to see anything that isn't a player: drones, vehicles, zombies, loot bags.
    `lp` lists players and nothing else.

    `owner_id` is the gold here — it's what makes `!dron` able to find *your* drone rather than
    one of the orphaned ones lying around the map.
    """

    entity_id: int
    entity_type: str
    """`EntityDrone`, `EntityZombie`, `EntityMotorcycle`, `EntityLootContainer`…"""
    owner_id: int | None = None
    """`belongsPlayerId`. None when the field is absent, -1 when the entity is orphaned."""
    position: Position | None = None
    health: int | None = None
    dead: bool = False

    @property
    def is_drone(self) -> bool:
        return self.entity_type.casefold() == "entitydrone"

    @property
    def is_owned(self) -> bool:
        """False for orphaned entities (`belongsPlayerId=-1`), which really do litter the map."""
        return self.owner_id is not None and self.owner_id >= 0


@dataclass(frozen=True, slots=True)
class PlayerListEnd:
    """`Total of N in the game` — marks the end of an `lp` response."""

    total: int


@dataclass(frozen=True, slots=True)
class GamePref:
    """One line of `gg`, e.g. `GamePref.BloodMoonFrequency = 7`."""

    name: str
    value: str


@dataclass(frozen=True, slots=True)
class EntityType:
    """One line of the entity listing that `spawnentityat` prints when given no arguments.

    `spawnentityat` takes a numeric INDEX, not a class name — and those indices are not stable
    across game versions or mod changes. Hardcoding one is how you end up spawning a trader
    into someone's base after an update. So we ask the server for the mapping at startup and
    keep only the indices whose *name* says zombie.
    """

    index: int
    name: str

    @property
    def is_zombie(self) -> bool:
        return self.name.lower().startswith("zombie")


@dataclass(frozen=True, slots=True)
class PlayerJoined:
    name: str


@dataclass(frozen=True, slots=True)
class PlayerLeft:
    name: str


@dataclass(frozen=True, slots=True)
class PlayerDied:
    name: str
    killer: str | None = None


@dataclass(frozen=True, slots=True)
class ChatMessage:
    sender: str
    text: str
    channel: str = "Global"
    platform_id: str | None = None
    entity_id: int | None = None

    @property
    def is_from_server(self) -> bool:
        """True for the echo of our own `say` command. Never forward these: it loops."""
        return self.entity_id == -1 or self.platform_id == "Server" or self.sender == "Server"


@dataclass(frozen=True, slots=True)
class ServerStatus:
    """Periodic `Time: ... FPS: F Heap: H Max: M ... Ply: N Zom: N ... RSS: R` line.

    `players`/`zombies` are corroboration only, never a trigger (decision D2). The health
    fields below are what the daily hardware monitor (`domain/monitor.py`) logs: with the bot
    running off-box, the telnet can't see the machine's CPU or total RAM, so this line is the
    only window onto how the game *process* is coping.

    The format is VERIFIED against 7DTD V 3.0.0 b259 (see REAL_STATUS in tests/test_parser.py).
    Every health field is optional: a version that drops one just yields None, and the monitor
    prints "—" for it rather than breaking.
    """

    players: int
    zombies: int
    fps: float | None = None
    """Server tick rate. The only CPU-load signal the telnet gives: low FPS = the box is choking."""
    heap_mb: float | None = None
    """Mono managed heap in use. A steady climb across reports is the fingerprint of a leak."""
    heap_max_mb: float | None = None
    """Mono heap ceiling."""
    rss_mb: float | None = None
    """Resident memory of the game process — the closest thing to "RAM used" we can see."""


@dataclass(frozen=True, slots=True)
class CommandRejected:
    """The server complained about something we sent it.

    There is no request/response correlation in this protocol, so we don't know *which* command
    this refers to — only that one of them was refused. Consumers match on the text.
    """

    text: str


@dataclass(frozen=True, slots=True)
class ConnectionEstablished:
    pass


@dataclass(frozen=True, slots=True)
class ConnectionLost:
    reason: str
