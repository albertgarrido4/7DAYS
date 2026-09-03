"""El perfil "solo apocalipsis" (.env.apocalipsis.example).

Estos tests existen porque un flag puede estar en la config y aun así no cortar nada — es el
fallo silencioso de siempre en este proyecto. Aquí se comprueba el comportamiento REAL de cada
manager con los flags del perfil puestos: quién se calla, quién sigue vivo, y sobre todo que el
RECUENTO DE KILLS sigue saliendo aunque no haya recompensas.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from sevendays_bot.commands import GiveItem, PrivateMessage, Say, SpawnSupply
from sevendays_bot.domain.apocalypse import ApocalypseDirector
from sevendays_bot.domain.events import BloodMoonEnded, KillMilestone
from sevendays_bot.domain.rewards import RewardManager
from sevendays_bot.domain.stats import HordeStats, PlayerRegistry
from sevendays_bot.domain.teleport import TeleportManager
from sevendays_bot.domain.timeskip import TimeSkipManager
from sevendays_bot.game.chat import GameChatAnnouncer
from sevendays_bot.game.stats import StatsAnnouncer
from sevendays_bot.game.welcome import WelcomeAnnouncer
from sevendays_bot.models import Position
from sevendays_bot.storage.db import Database
from sevendays_bot.telnet.events import ChatMessage, PlayerJoined

from .conftest import make_config, player

# Exactamente los flags del perfil .env.apocalipsis.example.
PROFILE = dict(
    apocalypse_enabled=True,
    game_chat_enabled=True,
    private_messages_enabled=True,
    rewards_enabled=False,
    apocalypse_supply_enabled=False,
    apocalypse_test_enabled=False,
    teleport_enabled=False,
    timeskip_enabled=False,
    stats_enabled=False,
    welcome_enabled=False,
    restart_enabled=False,
    discord_enabled=False,
)


@pytest.fixture
def cfg_profile():
    return make_config(**PROFILE)


@pytest.fixture
async def db(tmp_path):
    database = await Database.connect(tmp_path / "profile.db")
    yield database
    await database.close()


async def chat(bus, text: str, *, entry) -> None:
    await bus.publish(
        ChatMessage(
            sender=entry.name,
            text=text,
            platform_id=entry.platform_id,
            entity_id=entry.entity_id,
        )
    )


def horde_ended(*, apocalypse: bool = True, scores=None) -> BloodMoonEnded:
    stats = HordeStats(day=21, started_at=datetime.now(UTC), seed={})
    report = stats.build_report(datetime.now(UTC), apocalypse=apocalypse)
    if scores is not None:
        report = type(report)(
            day=report.day,
            started_at=report.started_at,
            ended_at=report.ended_at,
            scores=scores,
            partial=False,
            apocalypse=apocalypse,
        )
    return BloodMoonEnded(report=report)


# ── lo que DEBE seguir funcionando ────────────────────────────────────────────


async def test_apocalipsis1_and_2_still_work(bus, db, cfg_profile, collector):
    """Los dos únicos comandos que el perfil deja usar."""
    registry = PlayerRegistry()
    director = ApocalypseDirector(bus, cfg_profile, db, registry=registry)
    director.register()
    collector.watch(PrivateMessage)

    albert = player("Albert", pos=Position(10, 40, 20))
    registry.update(albert)
    await chat(bus, "!apocalipsis1", entry=albert)

    albert2 = player("Albert", pos=Position(50, 41, 60))
    registry.update(albert2)
    await chat(bus, "!apocalipsis2", entry=albert2)

    points = await db.get_spawn_points()
    assert set(points) == {1, 2}
    assert all("guardado" in m.text for m in collector.of(PrivateMessage))


async def test_the_kill_ranking_still_publishes_without_rewards(bus, cfg_profile, collector):
    """Lo que el usuario quiere conservar: el podio top 3, sin premios.

    El ranking sale de game/chat.py, que escucha BloodMoonEnded — un suscriptor
    independiente del RewardManager. Por eso rewards_enabled=false no lo toca.
    """
    from sevendays_bot.domain.stats import PlayerScore

    game_chat = GameChatAnnouncer(bus, cfg_profile)
    game_chat.register()
    collector.watch(Say)

    await bus.publish(
        horde_ended(
            scores=[
                PlayerScore("k1", "DonGarrafa", 300, 2),
                PlayerScore("k2", "superfly", 180, 0),
                PlayerScore("k3", "Zeno", 90, 5),
            ]
        )
    )

    said = " ".join(s.text for s in collector.of(Say))
    assert "Ranking" in said
    assert "DonGarrafa" in said and "superfly" in said and "Zeno" in said
    assert "300" in said  # el recuento de kills, no solo el nombre


async def test_game_chat_does_not_revive_any_chat_command(bus, cfg_profile, collector):
    """game_chat_enabled=true es seguro: GameChatAnnouncer nunca escucha ChatMessage."""
    game_chat = GameChatAnnouncer(bus, cfg_profile)
    game_chat.register()
    collector.watch(Say, PrivateMessage)

    for text in ("!home", "!sethome", "!stats", "!vendedor", "!help"):
        await bus.publish(
            ChatMessage(sender="Albert", text=text, platform_id="Steam_1", entity_id=1)
        )

    assert not collector.events


# ── lo que NO debe responder ──────────────────────────────────────────────────


@pytest.mark.parametrize("command", ["!sethome", "!home", "!back", "!dron", "!help"])
async def test_teleport_commands_are_dead(bus, db, cfg_profile, collector, command):
    registry = PlayerRegistry()
    manager = TeleportManager(
        bus, cfg_profile, db, registry=registry, is_bloodmoon_active=lambda: False
    )
    manager.register()
    collector.watch(Say, PrivateMessage)

    albert = player("Albert", pos=Position(10, 40, 20))
    registry.update(albert)
    await chat(bus, command, entry=albert)
    await manager.drain()

    assert not collector.events


@pytest.mark.parametrize("command", ["!vendedor", "!atrasar"])
async def test_timeskip_commands_are_dead(bus, cfg_profile, collector, command):
    registry = PlayerRegistry()
    manager = TimeSkipManager(
        bus, cfg_profile,
        registry=registry,
        is_bloodmoon_active=lambda: False,
        is_horde_day=lambda day: True,
    )
    manager.register()
    collector.watch(Say, PrivateMessage)

    albert = player("Albert")
    registry.update(albert)
    await chat(bus, command, entry=albert)

    assert not collector.events


async def test_stats_command_is_dead(bus, db, cfg_profile, collector):
    from sevendays_bot.domain.players import PlayerStatsTracker

    registry = PlayerRegistry()
    tracker = PlayerStatsTracker(bus, cfg_profile, db, registry=registry)
    announcer = StatsAnnouncer(bus, cfg_profile, tracker, registry=registry)
    announcer.register()
    collector.watch(Say)

    albert = player("Albert")
    registry.update(albert)
    await chat(bus, "!stats", entry=albert)

    assert not collector.of(Say)


async def test_apocalipsistest_is_refused_but_explains_itself(bus, db, cfg_profile, collector):
    """Es el único comando del apocalipsis que actúa sobre el mundo, así que va aparte.
    Y cuando se rechaza, se dice — un comando que calla sin más parece roto."""
    from sevendays_bot.commands import SpawnZombie
    from sevendays_bot.telnet.events import EntityType

    registry = PlayerRegistry()
    director = ApocalypseDirector(bus, cfg_profile, db, registry=registry)
    director.register()
    await bus.publish(EntityType(index=61, name="zombieArlene"))
    collector.watch(SpawnZombie, PrivateMessage)

    albert = player("Albert", pos=Position(10, 40, 20))
    registry.update(albert)
    await chat(bus, "!apocalipsistest", entry=albert)

    assert not collector.of(SpawnZombie)
    assert "desactivado" in collector.of(PrivateMessage)[0].text


# ── nada de recompensas ───────────────────────────────────────────────────────


async def test_no_loot_at_horde_end(bus, db, cfg_profile, collector):
    manager = RewardManager(bus, cfg_profile, db)
    manager.register()
    collector.watch(GiveItem, Say)

    await bus.publish(horde_ended())
    await manager.drain()

    assert not collector.of(GiveItem)


async def test_no_loot_on_kill_milestone(bus, db, cfg_profile, collector):
    manager = RewardManager(bus, cfg_profile, db)
    manager.register()
    collector.watch(GiveItem)

    await bus.publish(KillMilestone(name="Albert", kills=7000))
    await manager.drain()

    assert not collector.of(GiveItem)


async def test_no_supply_crate_at_horde_end(bus, db, cfg_profile, collector):
    registry = PlayerRegistry()
    director = ApocalypseDirector(bus, cfg_profile, db, registry=registry)
    director.register()
    await db.set_spawn_point(1, Position(10, 40, 20), set_by="Albert")
    collector.watch(SpawnSupply)

    await bus.publish(horde_ended())
    await director.drain()

    assert not collector.of(SpawnSupply)


async def test_no_welcome_message_on_join(bus, cfg_profile, collector):
    announcer = WelcomeAnnouncer(bus, cfg_profile)
    announcer.register()
    collector.watch(Say)

    await bus.publish(PlayerJoined(name="Albert"))
    await announcer.drain()

    assert not collector.of(Say)
