"""All-time player stats, and the kill milestones that fall out of them.

Two things the telnet does NOT give you, and how we build them anyway:

  * **Time alive.** There is no such field, anywhere. We accumulate it: every `lp` poll adds
    the elapsed time to the player's counter, and a death resets it (after saving the record).
    That makes it *playtime since the last death*, which is what people actually mean by "llevo
    6 horas sin morir" — measuring wall-clock time since the death would also count the hours
    they were offline.

  * **An all-time leaderboard.** `lp` only lists players who are ONLINE. Anyone disconnected
    would silently drop out of the ranking, so every player we've ever seen is persisted.

Everything lives in memory and is flushed to SQLite periodically: the poll runs every 3s, and
committing a row per player per poll would fsync the disk for no reason.
"""

from __future__ import annotations

import logging
import time

from ..bus import EventBus
from ..config import Config
from ..models import PlayerStats
from ..storage.db import Database
from ..telnet.events import PlayerDied, PlayerListEntry
from .events import KillMilestone
from .stats import PlayerRegistry

log = logging.getLogger(__name__)


class PlayerStatsTracker:
    def __init__(self, bus: EventBus, cfg: Config, db: Database, registry: PlayerRegistry) -> None:
        self._bus = bus
        self._cfg = cfg
        self._db = db
        self._registry = registry
        self._players: dict[str, PlayerStats] = {}
        self._dirty: set[str] = set()

    async def load(self) -> None:
        for stats in await self._db.load_player_stats():
            self._players[stats.key] = stats
        log.info("Estadísticas cargadas de %d jugadores", len(self._players))

    def register(self) -> None:
        self._bus.subscribe(PlayerListEntry, self.on_player_entry)
        self._bus.subscribe(PlayerDied, self.on_player_died)

    # ── ingest ──────────────────────────────────────────────────────────────

    async def on_player_entry(self, entry: PlayerListEntry) -> None:
        now = time.monotonic()
        stats = self._players.get(entry.key)
        if stats is None:
            stats = PlayerStats(key=entry.key, name=entry.name, last_seen=now)
            self._players[entry.key] = stats
        else:
            elapsed = now - stats.last_seen
            # Only credit time that plausibly comes from an uninterrupted poll cadence. A huge
            # gap means the bot was down or the player was offline — neither is time spent
            # alive in-game, and crediting it would hand someone a fake survival record.
            max_gap = self._cfg.player_poll_interval * 3
            if 0 < elapsed <= max_gap:
                stats.alive_seconds += elapsed
            stats.last_seen = now

        stats.name = entry.name
        stats.zombie_kills = entry.zombie_kills
        stats.player_kills = entry.player_kills
        stats.deaths = entry.deaths
        stats.level = entry.level
        self._dirty.add(entry.key)

        await self._check_milestone(stats)

    async def on_player_died(self, event: PlayerDied) -> None:
        entry = self._registry.by_name(event.name)
        if entry is None:
            return
        stats = self._players.get(entry.key)
        if stats is None:
            return

        if stats.alive_seconds > stats.longest_alive_seconds:
            stats.longest_alive_seconds = stats.alive_seconds
            log.info(
                "Nuevo récord de supervivencia de %s: %.0f min",
                stats.name,
                stats.alive_seconds / 60,
            )
        stats.alive_seconds = 0.0
        self._dirty.add(entry.key)
        await self.flush()  # a record is worth an immediate write

    async def _check_milestone(self, stats: PlayerStats) -> None:
        step = self._cfg.stats_milestone_step
        if step <= 0:
            return
        reached = (stats.zombie_kills // step) * step
        if reached <= stats.last_milestone or reached == 0:
            return

        # First sighting of an existing player: don't announce the milestone they crossed
        # months ago. Just record where they already are.
        first_sighting = stats.last_milestone == 0 and stats.alive_seconds == 0
        stats.last_milestone = reached
        self._dirty.add(stats.key)

        if first_sighting:
            log.debug("Hito inicial de %s fijado en %d (no se anuncia)", stats.name, reached)
            return

        await self._bus.publish(KillMilestone(name=stats.name, kills=reached))

    # ── persistence ─────────────────────────────────────────────────────────

    async def flush(self) -> None:
        if not self._dirty:
            return
        rows = [self._players[key] for key in self._dirty if key in self._players]
        self._dirty.clear()
        await self._db.save_player_stats(rows)

    # ── queries (the announcer reads from memory, not from SQLite) ───────────

    def all(self) -> list[PlayerStats]:
        return list(self._players.values())

    def top_by_kills(self, limit: int = 3) -> list[PlayerStats]:
        ranked = [p for p in self._players.values() if p.zombie_kills > 0]
        return sorted(ranked, key=lambda p: -p.zombie_kills)[:limit]

    def top_by_deaths(self, limit: int = 3) -> list[PlayerStats]:
        ranked = [p for p in self._players.values() if p.deaths > 0]
        return sorted(ranked, key=lambda p: -p.deaths)[:limit]

    def top_by_level(self, limit: int = 3) -> list[PlayerStats]:
        ranked = [p for p in self._players.values() if p.level]
        return sorted(ranked, key=lambda p: -(p.level or 0))[:limit]

    def best_ratio(self, min_kills: int = 50) -> PlayerStats | None:
        """Best zombies-per-death. Needs a minimum of kills, or someone with 3 kills and no
        deaths would top the table forever."""
        eligible = [p for p in self._players.values() if p.zombie_kills >= min_kills]
        return max(eligible, key=lambda p: p.kill_ratio, default=None)

    def longest_current_life(self) -> PlayerStats | None:
        """Who has gone longest without dying, right now."""
        alive = [p for p in self._players.values() if p.alive_seconds > 0]
        return max(alive, key=lambda p: p.alive_seconds, default=None)

    def survival_record(self) -> PlayerStats | None:
        holders = [p for p in self._players.values() if p.longest_alive_seconds > 0]
        return max(holders, key=lambda p: p.longest_alive_seconds, default=None)

    def total_kills(self) -> int:
        return sum(p.zombie_kills for p in self._players.values())

    def total_deaths(self) -> int:
        return sum(p.deaths for p in self._players.values())
