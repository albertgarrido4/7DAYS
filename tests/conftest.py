from __future__ import annotations

from pathlib import Path

import pytest

from sevendays_bot.bus import EventBus
from sevendays_bot.config import Config
from sevendays_bot.telnet.events import PlayerListEntry


@pytest.fixture
def cfg() -> Config:
    return Config(
        discord_token="test",
        discord_channel_id=1,
        ping_role_id=None,
        telnet_host="127.0.0.1",
        telnet_port=8081,
        telnet_password="x",
        db_path=Path("data/test.db"),
        poll_interval=30,
        player_poll_interval=60,
        warn_days=(2, 1),
        tonight_hour=6,
        imminent_hour=21,
        log_level="DEBUG",
        dry_run=True,
    )


@pytest.fixture
def bus() -> EventBus:
    return EventBus()


@pytest.fixture
def collector(bus: EventBus):
    """Records every event published for the given types."""

    class Collector:
        def __init__(self) -> None:
            self.events: list[object] = []

        def watch(self, *types: type) -> None:
            for event_type in types:
                bus.subscribe(event_type, self._record)

        async def _record(self, event: object) -> None:
            self.events.append(event)

        def of(self, event_type: type) -> list:
            return [e for e in self.events if isinstance(e, event_type)]

    return Collector()


def player(
    name: str = "Albert",
    *,
    eid: int = 171,
    kills: int = 100,
    deaths: int = 0,
    pltfmid: str | None = None,
) -> PlayerListEntry:
    return PlayerListEntry(
        entity_id=eid,
        name=name,
        platform_id=pltfmid if pltfmid is not None else f"Steam_{eid}",
        zombie_kills=kills,
        player_kills=0,
        deaths=deaths,
    )
