"""Value types shared by every layer.

Lives at the root on purpose: both `telnet/` and `domain/` need `Position`, and putting it in
either one would create an import cycle the moment the other imported it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class RewardItem:
    """One line of a blood-moon reward: an item and how many.

    `quality` is only meaningful for items that have one (weapons, tools) and is None otherwise.
    Shared here because the reward table (`domain/rewards.py`), the DB and the outbound command
    all speak in these.
    """

    item: str
    count: int
    quality: int | None = None


@dataclass(frozen=True, slots=True)
class Position:
    x: float
    y: float
    z: float

    def distance_to(self, other: Position) -> float:
        return math.dist((self.x, self.y, self.z), (other.x, other.y, other.z))

    def __str__(self) -> str:
        return f"{self.x:.1f} {self.y:.1f} {self.z:.1f}"


@dataclass
class PlayerStats:
    """All-time stats for one player.

    Lives here rather than in `domain/` because `storage/` persists it and `domain/` computes
    it — putting it in either would make the two import each other.

    `alive_seconds` and `longest_alive_seconds` are DERIVED, not read from the game: the telnet
    has no concept of time alive. See `domain/players.py`.
    """

    key: str
    name: str
    zombie_kills: int = 0
    player_kills: int = 0
    deaths: int = 0
    level: int | None = None
    alive_seconds: float = 0.0
    longest_alive_seconds: float = 0.0
    last_milestone: int = 0

    last_seen: float = field(default=0.0, repr=False)
    """Monotonic timestamp of the last `lp` sighting. In memory only — it's meaningless across
    restarts, which is exactly why it isn't persisted."""

    @property
    def kill_ratio(self) -> float:
        """Zombies killed per death. With no deaths, the ratio is just the kill count."""
        return self.zombie_kills / self.deaths if self.deaths else float(self.zombie_kills)
