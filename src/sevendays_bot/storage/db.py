"""SQLite persistence for the horde history.

Only two tables. The bot works fine without any of this (the report is built in memory and
posted immediately); persistence exists so a season leaderboard can be built later without
re-deriving anything.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

import aiosqlite

from ..domain.stats import HordeReport
from ..models import PlayerStats, Position, RewardItem

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS bloodmoons (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    game_day    INTEGER NOT NULL,
    started_at  TEXT    NOT NULL,
    ended_at    TEXT    NOT NULL,
    partial     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS bloodmoon_kills (
    bloodmoon_id INTEGER NOT NULL REFERENCES bloodmoons(id) ON DELETE CASCADE,
    player_key   TEXT    NOT NULL,
    player_name  TEXT    NOT NULL,
    kills        INTEGER NOT NULL,
    deaths       INTEGER NOT NULL,
    PRIMARY KEY (bloodmoon_id, player_key)
);

CREATE INDEX IF NOT EXISTS idx_kills_player ON bloodmoon_kills(player_key);

-- Homes must survive a restart of both the bot and the server (teleport rule 4).
CREATE TABLE IF NOT EXISTS homes (
    player_key  TEXT PRIMARY KEY,
    player_name TEXT NOT NULL,
    x REAL NOT NULL, y REAL NOT NULL, z REAL NOT NULL,
    updated_at  TEXT NOT NULL
);

-- All-time player stats.
--
-- `lp` only lists players who are ONLINE, so an all-time ranking cannot be built from it
-- alone — anyone not connected right now would silently vanish from the leaderboard. This
-- table is the memory of everyone we've ever seen.
--
-- `alive_seconds` / `longest_alive_seconds` are DERIVED: the telnet has no notion of time
-- alive. We accumulate playtime since the last death, and freeze the record when they die.
CREATE TABLE IF NOT EXISTS player_stats (
    player_key            TEXT PRIMARY KEY,
    player_name           TEXT    NOT NULL,
    zombie_kills          INTEGER NOT NULL DEFAULT 0,
    player_kills          INTEGER NOT NULL DEFAULT 0,
    deaths                INTEGER NOT NULL DEFAULT 0,
    level                 INTEGER,
    alive_seconds         REAL    NOT NULL DEFAULT 0,
    longest_alive_seconds REAL    NOT NULL DEFAULT 0,
    last_milestone        INTEGER NOT NULL DEFAULT 0,
    updated_at            TEXT    NOT NULL
);

-- Where the apocalypse horde spawns extra zombies. Set in-game with !apocalipsis1 / !apocalipsis2.
CREATE TABLE IF NOT EXISTS spawn_points (
    slot        INTEGER PRIMARY KEY,
    x REAL NOT NULL, y REAL NOT NULL, z REAL NOT NULL,
    set_by      TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- Last death position, for !back. Persisted too, so a bot restart doesn't lose it.
CREATE TABLE IF NOT EXISTS deaths (
    player_key  TEXT PRIMARY KEY,
    player_name TEXT NOT NULL,
    x REAL NOT NULL, y REAL NOT NULL, z REAL NOT NULL,
    died_at     TEXT NOT NULL
);

-- Blood-moon rewards owed to a player who was offline when the horde ended. `give` drops the
-- item at the player's feet, so it can only be handed over while they're online — these wait
-- here and are delivered on their next join. Persisted so a bot restart doesn't lose them.
CREATE TABLE IF NOT EXISTS pending_rewards (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    player_key  TEXT    NOT NULL,
    player_name TEXT    NOT NULL,
    item        TEXT    NOT NULL,
    count       INTEGER NOT NULL,
    quality     INTEGER,
    horde_day   INTEGER NOT NULL,
    created_at  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pending_player ON pending_rewards(player_key);
"""


class Database:
    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn

    @classmethod
    async def connect(cls, path: Path) -> Database:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(path)
        await conn.executescript(SCHEMA)
        await conn.commit()
        log.info("Base de datos lista en %s", path)
        return cls(conn)

    async def close(self) -> None:
        await self._conn.close()

    async def save_horde(self, report: HordeReport) -> int:
        cursor = await self._conn.execute(
            "INSERT INTO bloodmoons (game_day, started_at, ended_at, partial) VALUES (?, ?, ?, ?)",
            (
                report.day,
                report.started_at.isoformat(),
                report.ended_at.isoformat(),
                int(report.partial),
            ),
        )
        horde_id = cursor.lastrowid
        assert horde_id is not None
        await self._conn.executemany(
            "INSERT INTO bloodmoon_kills (bloodmoon_id, player_key, player_name, kills, deaths)"
            " VALUES (?, ?, ?, ?, ?)",
            [(horde_id, s.key, s.name, s.kills, s.deaths) for s in report.scores],
        )
        await self._conn.commit()
        return horde_id

    # ── teleports ───────────────────────────────────────────────────────────

    async def set_home(self, key: str, name: str, position: Position) -> None:
        await self._upsert_position("homes", "updated_at", key, name, position)

    async def get_home(self, key: str) -> Position | None:
        return await self._get_position("homes", key)

    async def set_death(self, key: str, name: str, position: Position) -> None:
        await self._upsert_position("deaths", "died_at", key, name, position)

    async def get_death(self, key: str) -> Position | None:
        return await self._get_position("deaths", key)

    async def _upsert_position(
        self, table: str, timestamp_column: str, key: str, name: str, position: Position
    ) -> None:
        # `table` and `timestamp_column` are never user input — they're literals from the four
        # methods above. The values always go through placeholders.
        await self._conn.execute(
            f"INSERT INTO {table} (player_key, player_name, x, y, z, {timestamp_column})"  # noqa: S608
            f" VALUES (?, ?, ?, ?, ?, datetime('now'))"
            f" ON CONFLICT(player_key) DO UPDATE SET"
            f"   player_name = excluded.player_name,"
            f"   x = excluded.x, y = excluded.y, z = excluded.z,"
            f"   {timestamp_column} = excluded.{timestamp_column}",
            (key, name, position.x, position.y, position.z),
        )
        await self._conn.commit()

    async def _get_position(self, table: str, key: str) -> Position | None:
        cursor = await self._conn.execute(
            f"SELECT x, y, z FROM {table} WHERE player_key = ?",  # noqa: S608
            (key,),
        )
        row = await cursor.fetchone()
        return Position(x=row[0], y=row[1], z=row[2]) if row else None

    # ── apocalypse spawn points ─────────────────────────────────────────────

    async def set_spawn_point(self, slot: int, position: Position, set_by: str) -> None:
        await self._conn.execute(
            "INSERT INTO spawn_points (slot, x, y, z, set_by, updated_at)"
            " VALUES (?, ?, ?, ?, ?, datetime('now'))"
            " ON CONFLICT(slot) DO UPDATE SET"
            "   x = excluded.x, y = excluded.y, z = excluded.z,"
            "   set_by = excluded.set_by, updated_at = excluded.updated_at",
            (slot, position.x, position.y, position.z, set_by),
        )
        await self._conn.commit()

    async def get_spawn_points(self) -> dict[int, Position]:
        cursor = await self._conn.execute(
            "SELECT slot, x, y, z FROM spawn_points ORDER BY slot"
        )
        return {
            row[0]: Position(x=row[1], y=row[2], z=row[3]) for row in await cursor.fetchall()
        }

    # ── pending blood-moon rewards ──────────────────────────────────────────

    async def add_pending_rewards(
        self, key: str, name: str, horde_day: int, items: Sequence[RewardItem]
    ) -> None:
        if not items:
            return
        await self._conn.executemany(
            "INSERT INTO pending_rewards"
            " (player_key, player_name, item, count, quality, horde_day, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, datetime('now'))",
            [(key, name, r.item, r.count, r.quality, horde_day) for r in items],
        )
        await self._conn.commit()

    async def get_pending_rewards(self, key: str) -> list[RewardItem]:
        cursor = await self._conn.execute(
            "SELECT item, count, quality FROM pending_rewards WHERE player_key = ?"
            " ORDER BY id",
            (key,),
        )
        return [
            RewardItem(item=row[0], count=row[1], quality=row[2])
            for row in await cursor.fetchall()
        ]

    async def clear_pending_rewards(self, key: str) -> None:
        await self._conn.execute("DELETE FROM pending_rewards WHERE player_key = ?", (key,))
        await self._conn.commit()

    # ── all-time player stats ───────────────────────────────────────────────

    async def load_player_stats(self) -> list[PlayerStats]:
        cursor = await self._conn.execute(
            "SELECT player_key, player_name, zombie_kills, player_kills, deaths, level,"
            "       alive_seconds, longest_alive_seconds, last_milestone"
            "  FROM player_stats"
        )
        return [
            PlayerStats(
                key=row[0],
                name=row[1],
                zombie_kills=row[2],
                player_kills=row[3],
                deaths=row[4],
                level=row[5],
                alive_seconds=row[6],
                longest_alive_seconds=row[7],
                last_milestone=row[8],
            )
            for row in await cursor.fetchall()
        ]

    async def save_player_stats(self, players: Sequence[PlayerStats]) -> None:
        if not players:
            return
        await self._conn.executemany(
            """
            INSERT INTO player_stats (
                player_key, player_name, zombie_kills, player_kills, deaths, level,
                alive_seconds, longest_alive_seconds, last_milestone, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(player_key) DO UPDATE SET
                player_name           = excluded.player_name,
                zombie_kills          = excluded.zombie_kills,
                player_kills          = excluded.player_kills,
                deaths                = excluded.deaths,
                level                 = excluded.level,
                alive_seconds         = excluded.alive_seconds,
                longest_alive_seconds = excluded.longest_alive_seconds,
                last_milestone        = excluded.last_milestone,
                updated_at            = excluded.updated_at
            """,
            [
                (
                    p.key, p.name, p.zombie_kills, p.player_kills, p.deaths, p.level,
                    p.alive_seconds, p.longest_alive_seconds, p.last_milestone,
                )
                for p in players
            ],
        )
        await self._conn.commit()

    # ── history ─────────────────────────────────────────────────────────────

    async def leaderboard(self, limit: int = 10) -> list[tuple[str, str, int, int]]:
        """All-time totals across non-partial hordes: (key, last known name, kills, deaths)."""
        cursor = await self._conn.execute(
            """
            SELECT k.player_key,
                   (SELECT player_name FROM bloodmoon_kills k2
                     WHERE k2.player_key = k.player_key
                     ORDER BY k2.bloodmoon_id DESC LIMIT 1) AS name,
                   SUM(k.kills)  AS kills,
                   SUM(k.deaths) AS deaths
              FROM bloodmoon_kills k
              JOIN bloodmoons b ON b.id = k.bloodmoon_id
             WHERE b.partial = 0
             GROUP BY k.player_key
             ORDER BY kills DESC
             LIMIT ?
            """,
            (limit,),
        )
        return list(await cursor.fetchall())  # type: ignore[arg-type]
