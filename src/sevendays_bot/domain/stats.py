"""Horde scoring.

The whole ranking rests on one fact: **the telnet log never emits a "zombie killed" event.**
The only kill data available is the cumulative `zombies=N` counter in `lp`, so a horde score is
a *delta* of that counter between the start and the end of the horde. See decision D1.

Everything awkward here follows from that.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from ..telnet.events import PlayerListEntry


@dataclass(frozen=True, slots=True)
class PlayerScore:
    key: str
    name: str
    kills: int
    deaths: int


@dataclass(frozen=True, slots=True)
class HordeReport:
    day: int
    started_at: datetime
    ended_at: datetime
    scores: list[PlayerScore]
    partial: bool
    """True when we couldn't establish a trustworthy baseline (bot started mid-horde).

    The report says so out loud instead of publishing numbers that look real and aren't.
    """

    @property
    def total_kills(self) -> int:
        return sum(s.kills for s in self.scores)

    @property
    def total_deaths(self) -> int:
        return sum(s.deaths for s in self.scores)

    @property
    def duration(self):
        return self.ended_at - self.started_at

    @property
    def mvp(self) -> PlayerScore | None:
        return self.scores[0] if self.scores and self.scores[0].kills > 0 else None


@dataclass(slots=True)
class _Snapshot:
    name: str
    kills: int
    deaths: int


def _snap(entry: PlayerListEntry) -> _Snapshot:
    return _Snapshot(name=entry.name, kills=entry.zombie_kills, deaths=entry.deaths)


class HordeStats:
    """Accumulates per-player baselines and latest snapshots for one horde."""

    def __init__(
        self,
        day: int,
        started_at: datetime,
        seed: Mapping[str, PlayerListEntry] | None = None,
    ) -> None:
        self.day = day
        self.started_at = started_at

        # No seed → the bot came up with the horde already running. We have no idea what each
        # player's counter was at 22:00, so we refuse to guess (a baseline of 0 would report
        # every kill of the entire save as if it happened tonight). Decision D5.
        self.partial = seed is None

        self._baseline: dict[str, _Snapshot] = {}
        self._latest: dict[str, _Snapshot] = {}

        # Re-key off `entry.key` rather than trusting the mapping's keys: a caller that keys
        # the seed by name would silently produce a baseline that never matches an observation,
        # and every score would come out as 0.
        for entry in (seed or {}).values():
            self._baseline[entry.key] = _snap(entry)
            self._latest[entry.key] = _snap(entry)

    def observe(self, entry: PlayerListEntry) -> None:
        """Feed a fresh `lp` entry."""
        snapshot = _snap(entry)
        # A player who joins mid-horde gets their first in-horde reading as baseline: they are
        # only credited with what they kill from the moment we first see them.
        self._baseline.setdefault(entry.key, snapshot)
        # A player who leaves mid-horde keeps their last known snapshot and stays in the
        # ranking — we simply stop updating them.
        self._latest[entry.key] = snapshot

    def build_report(self, ended_at: datetime) -> HordeReport:
        scores: list[PlayerScore] = []
        for key, latest in self._latest.items():
            base = self._baseline.get(key, latest)
            scores.append(
                PlayerScore(
                    key=key,
                    name=latest.name,
                    # A negative delta means the counter reset under us (save wipe, recycled
                    # id). Clamp: we'd rather show 0 than a nonsense number.
                    kills=max(0, latest.kills - base.kills),
                    deaths=max(0, latest.deaths - base.deaths),
                )
            )
        scores.sort(key=lambda s: (-s.kills, s.deaths, s.name.lower()))
        return HordeReport(
            day=self.day,
            started_at=self.started_at,
            ended_at=ended_at,
            scores=scores,
            partial=self.partial,
        )


class PlayerRegistry:
    """Last known `lp` entry per player. Used to seed a horde's baseline at 22:00."""

    def __init__(self) -> None:
        self._players: dict[str, PlayerListEntry] = {}

    def update(self, entry: PlayerListEntry) -> None:
        self._players[entry.key] = entry

    def snapshot(self) -> dict[str, PlayerListEntry]:
        return dict(self._players)

    @property
    def has_data(self) -> bool:
        """False before the first `lp` response lands — there is nothing to baseline against."""
        return bool(self._players)
