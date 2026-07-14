"""Events the domain *derives*. These are what Discord and the game chat react to."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ..models import Position
from .stats import HordeReport


@dataclass(frozen=True, slots=True)
class BloodMoonForecast:
    """"Faltan N días." Emitted once per horde, per configured warning day."""

    horde_day: int
    days_until: int
    uncertain: bool
    """True when BloodMoonRange > 0: the exact day is not predictable, only a window."""
    window: tuple[int, int] | None = None

    is_apocalypse: bool = False
    """True when the horde being announced is itself an apocalypse."""
    apocalypse_day: int | None = None
    days_until_apocalypse: int | None = None
    """So a normal forecast can also say how far the next apocalypse is."""


@dataclass(frozen=True, slots=True)
class BloodMoonTonight:
    horde_day: int
    uncertain: bool = False
    is_apocalypse: bool = False


@dataclass(frozen=True, slots=True)
class BloodMoonImminent:
    horde_day: int
    game_hours_left: int
    real_minutes_left: float
    is_apocalypse: bool = False


@dataclass(frozen=True, slots=True)
class BloodMoonStarted:
    horde_day: int
    players_online: int
    partial: bool
    """True when the bot came up with the horde already running — the report can't be trusted."""
    is_apocalypse: bool = False


@dataclass(frozen=True, slots=True)
class BloodMoonEnded:
    report: HordeReport


@dataclass(frozen=True, slots=True)
class ApocalypseSpawnPointSet:
    slot: int
    position: Position
    player_name: str


@dataclass(frozen=True, slots=True)
class KillMilestone:
    """A player has just crossed a round number of zombie kills."""

    name: str
    kills: int


@dataclass(frozen=True, slots=True)
class ServerRestartWarning:
    """The daily restart is coming. Real-world clock, not game time."""

    minutes_left: int
    restart_at: datetime
