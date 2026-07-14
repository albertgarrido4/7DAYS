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
    apocalypse: bool = False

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

    def build_report(self, ended_at: datetime, *, apocalypse: bool = False) -> HordeReport:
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
            apocalypse=apocalypse,
        )


class PlayerRegistry:
    """Last known `lp` entry per player.

    Three jobs, all of them because the log stream alone is not enough:
      * seed a horde's baseline at 22:00 (scoring)
      * hold each player's last known position (`!back` — the death event has no coordinates)
      * resolve a bare player *name* back to a player (the death event only gives us a name)
    """

    def __init__(self) -> None:
        self._players: dict[str, PlayerListEntry] = {}
        self._by_name: dict[str, str] = {}

    def update(self, entry: PlayerListEntry) -> None:
        self._players[entry.key] = entry
        self._by_name[entry.name.casefold()] = entry.key

    def get(self, key: str) -> PlayerListEntry | None:
        return self._players.get(key)

    def key_for_name(self, name: str) -> str | None:
        return self._by_name.get(name.casefold())

    def by_name(self, name: str) -> PlayerListEntry | None:
        key = self.key_for_name(name)
        return self._players.get(key) if key else None

    def resolve(
        self,
        *,
        platform_id: str | None = None,
        entity_id: int | None = None,
        name: str | None = None,
    ) -> PlayerListEntry | None:
        """Find a player from whatever a chat line gave us.

        Chat lines carry a platform id and an entity id; either can be missing or stale, so we
        fall back through all three. Returning None means "not in `lp`" — the caller must then
        ignore the command (the player is offline or not loaded).
        """
        if platform_id and (entry := self._players.get(platform_id)):
            return entry
        if entity_id is not None and (entry := self._players.get(f"eid:{entity_id}")):
            return entry
        if entity_id is not None:
            for entry in self._players.values():
                if entry.entity_id == entity_id:
                    return entry
        if name:
            return self.by_name(name)
        return None

    def snapshot(self) -> dict[str, PlayerListEntry]:
        return dict(self._players)

    @property
    def has_data(self) -> bool:
        """False before the first `lp` response lands — there is nothing to baseline against."""
        return bool(self._players)
