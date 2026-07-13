"""SQLite persistence for the horde history.

Only two tables. The bot works fine without any of this (the report is built in memory and
posted immediately); persistence exists so a season leaderboard can be built later without
re-deriving anything.
"""

from __future__ import annotations

import logging
from pathlib import Path

import aiosqlite

from ..domain.stats import HordeReport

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
