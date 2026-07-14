"""Events the domain *derives*. These are what Discord actually reacts to."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .stats import HordeReport


@dataclass(frozen=True, slots=True)
class BloodMoonForecast:
    """"Faltan N días." Emitted once per horde, per configured warning day."""

    horde_day: int
    days_until: int
    uncertain: bool
    """True when BloodMoonRange > 0: the exact day is not predictable, only a window."""
    window: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class BloodMoonTonight:
    horde_day: int
    uncertain: bool = False


@dataclass(frozen=True, slots=True)
class BloodMoonImminent:
    horde_day: int
    game_hours_left: int
    real_minutes_left: float


@dataclass(frozen=True, slots=True)
class BloodMoonStarted:
    horde_day: int
    players_online: int
    partial: bool
    """True when the bot came up with the horde already running — the report can't be trusted."""


@dataclass(frozen=True, slots=True)
class BloodMoonEnded:
    report: HordeReport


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
