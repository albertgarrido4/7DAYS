from __future__ import annotations

from pathlib import Path

import pytest

from sevendays_bot.bus import EventBus
from sevendays_bot.config import Config
from sevendays_bot.models import Position
from sevendays_bot.telnet.events import PlayerListEntry


def make_config(**overrides) -> Config:
    defaults = dict(
        discord_enabled=True,
        discord_token="test",
        discord_channel_id=1,
        ping_role_id=None,
        telnet_host="127.0.0.1",
        telnet_port=8081,
        telnet_password="x",
        db_path=Path("data/test.db"),
        poll_interval=30,
        player_poll_interval=3,
        warn_days=(2, 1),
        tonight_hour=6,
        imminent_hour=21,
        game_chat_enabled=True,
        welcome_enabled=True,
        welcome_delay=0.0,
        monitor_enabled=True,
        monitor_interval=600,
        stats_enabled=True,
        stats_interval=1800,
        stats_flush_interval=60,
        stats_milestone_step=1000,
        color_info="00FF00",
        color_bloodmoon="FF0000",
        private_messages_enabled=True,
        private_message_command='sayplayer {target} "{text}"',
        timezone="Europe/Madrid",
        restart_enabled=True,
        restart_time=(9, 0),
        restart_warnings=(30, 15, 5, 1),
        apocalypse_enabled=True,
        apocalypse_every_n_hordes=1,
        apocalypse_spawn_slots=2,
        apocalypse_max_zombies=60,
        apocalypse_spawn_interval=1.0,
        apocalypse_spawn_jitter=0.0,
        apocalypse_spawn_command="spawnentityat {entity} {x} {y} {z}",
        apocalypse_catalog_command="spawnentityat",
        apocalypse_zombies=frozenset(),
        apocalypse_exclude=frozenset(),
        apocalypse_admins=frozenset(),
        apocalypse_supply_enabled=True,
        apocalypse_supply_entity="sc_General",
        apocalypse_test_enabled=True,
        apocalypse_extra_entities=frozenset(),
        timeskip_enabled=True,
        rewards_enabled=True,
        give_command="give {target} {item} {count}",
        teleport_enabled=True,
        teleport_warmup=5,
        teleport_tolerance=0.5,
        teleport_cooldown=0,
        teleport_block_home_in_bloodmoon=False,
        teleport_block_back_in_bloodmoon=False,
        log_level="DEBUG",
        dry_run=True,
    )
    return Config(**{**defaults, **overrides})


@pytest.fixture
def cfg() -> Config:
    return make_config()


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
    pos: Position | None = None,
    health: int | None = 100,
) -> PlayerListEntry:
    return PlayerListEntry(
        entity_id=eid,
        name=name,
        platform_id=pltfmid if pltfmid is not None else f"Steam_{eid}",
        zombie_kills=kills,
        player_kills=0,
        deaths=deaths,
        position=pos if pos is not None else Position(0.0, 0.0, 0.0),
        health=health,
    )
