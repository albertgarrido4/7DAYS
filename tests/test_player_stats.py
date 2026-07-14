"""All-time stats: kill milestones, time alive, and the periodic chat rotation."""

from __future__ import annotations

import pytest

from sevendays_bot.commands import Say
from sevendays_bot.domain.events import KillMilestone
from sevendays_bot.domain.players import PlayerStatsTracker
from sevendays_bot.domain.stats import PlayerRegistry
from sevendays_bot.game.stats import StatsAnnouncer, duration, number
from sevendays_bot.storage.db import Database
from sevendays_bot.telnet.events import ChatMessage, PlayerDied

from .conftest import make_config, player


@pytest.fixture
async def db(tmp_path):
    database = await Database.connect(tmp_path / "stats.db")
    yield database
    await database.close()


@pytest.fixture
def build(bus, db, collector):
    def _build(**overrides):
        cfg = make_config(**overrides)
        registry = PlayerRegistry()
        tracker = PlayerStatsTracker(bus, cfg, db, registry=registry)
        tracker.register()
        announcer = StatsAnnouncer(bus, cfg, tracker, registry=registry)
        announcer.register()
        collector.watch(Say, KillMilestone)
        return tracker, announcer, registry

    return _build


async def see(tracker, registry, entry) -> None:
    """Simulate one `lp` line landing."""
    registry.update(entry)
    await tracker.on_player_entry(entry)


def said(collector) -> str:
    return " || ".join(s.text for s in collector.of(Say))


# ── formato ─────────────────────────────────────────────────────────────────


def test_thousands_separator_is_spanish():
    assert number(7243) == "7.243"


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(90, "1min"), (3600, "1h"), (22320, "6h 12min"), (0, "0min")],
)
def test_duration_format(seconds, expected):
    assert duration(seconds) == expected


# ── hitos de kills ──────────────────────────────────────────────────────────


async def test_crossing_a_thousand_kills_is_announced(bus, build, collector):
    tracker, _, registry = build(stats_milestone_step=1000)
    albert = player("Albert", kills=6990)

    await see(tracker, registry, albert)  # primera vez: fija el hito, NO anuncia
    assert not collector.of(KillMilestone)

    await see(tracker, registry, player("Albert", kills=7001))

    [milestone] = collector.of(KillMilestone)
    assert milestone.name == "Albert"
    assert milestone.kills == 7000
    assert "7.000 zombis" in said(collector)


async def test_an_existing_player_is_not_congratulated_for_old_kills(bus, build, collector):
    """Al arrancar el bot, DonGarrafa ya tiene 2.899 kills. Anunciar sus hitos pasados sería
    absurdo: se fija dónde está y se anuncia a partir de ahí."""
    tracker, _, registry = build(stats_milestone_step=1000)

    await see(tracker, registry, player("DonGarrafa", kills=2899))

    assert not collector.of(KillMilestone)
    assert tracker.all()[0].last_milestone == 2000


async def test_the_same_milestone_is_not_announced_twice(bus, build, collector):
    """`lp` llega cada 3 segundos. Sin control, el hito se anunciaría en cada sondeo."""
    tracker, _, registry = build(stats_milestone_step=1000)
    await see(tracker, registry, player("Albert", kills=6990))

    for _ in range(5):
        await see(tracker, registry, player("Albert", kills=7005))

    assert len(collector.of(KillMilestone)) == 1


# ── tiempo con vida ─────────────────────────────────────────────────────────


async def test_time_alive_accumulates_between_polls(bus, build):
    tracker, _, registry = build(player_poll_interval=3)
    albert = player("Albert")

    await see(tracker, registry, albert)
    stats = tracker.all()[0]
    stats.last_seen -= 2  # simula que el sondeo anterior fue hace 2 segundos
    await see(tracker, registry, albert)

    assert 1.5 <= stats.alive_seconds <= 2.5


async def test_a_long_gap_is_not_credited_as_time_alive(bus, build):
    """El bot estuvo caído 3 horas. Ese tiempo no es tiempo sobrevivido: regalarlo daría un
    récord de supervivencia falso."""
    tracker, _, registry = build(player_poll_interval=3)
    albert = player("Albert")

    await see(tracker, registry, albert)
    tracker.all()[0].last_seen -= 3 * 3600
    await see(tracker, registry, albert)

    assert tracker.all()[0].alive_seconds == 0


async def test_dying_resets_the_streak_and_saves_the_record(bus, build):
    tracker, _, registry = build()
    albert = player("Albert")
    await see(tracker, registry, albert)

    stats = tracker.all()[0]
    stats.alive_seconds = 9 * 3600  # nueve horas sin morir

    await bus.publish(PlayerDied(name="Albert"))

    assert stats.alive_seconds == 0
    assert stats.longest_alive_seconds == 9 * 3600


async def test_a_worse_streak_does_not_overwrite_the_record(bus, build):
    tracker, _, registry = build()
    await see(tracker, registry, player("Albert"))

    stats = tracker.all()[0]
    stats.longest_alive_seconds = 9 * 3600
    stats.alive_seconds = 600  # esta vez solo aguantó 10 minutos

    await bus.publish(PlayerDied(name="Albert"))

    assert stats.longest_alive_seconds == 9 * 3600


# ── persistencia ────────────────────────────────────────────────────────────


async def test_stats_survive_a_bot_restart(bus, db, build):
    tracker, _, registry = build()
    await see(tracker, registry, player("Albert", kills=500, deaths=3))
    tracker.all()[0].longest_alive_seconds = 7200
    await tracker.flush()

    # Un bot nuevo, misma base de datos.
    fresh = PlayerStatsTracker(bus, make_config(), db, registry=PlayerRegistry())
    await fresh.load()

    [stats] = fresh.all()
    assert stats.name == "Albert"
    assert stats.zombie_kills == 500
    assert stats.deaths == 3
    assert stats.longest_alive_seconds == 7200


async def test_offline_players_stay_in_the_ranking(bus, build):
    """`lp` solo lista a los conectados. Si el ranking saliera solo de ahí, quien no estuviera
    en ese momento desaparecería del top."""
    tracker, _, registry = build()
    await see(tracker, registry, player("Albert", eid=1, kills=5000))
    await see(tracker, registry, player("Marta", eid=2, kills=3000))

    # Marta se desconecta: deja de aparecer en `lp`, pero sigue en las stats.
    for _ in range(3):
        await see(tracker, registry, player("Albert", eid=1, kills=5010))

    assert [p.name for p in tracker.top_by_kills(3)] == ["Albert", "Marta"]


# ── el anuncio periódico ────────────────────────────────────────────────────


async def test_nothing_is_announced_to_an_empty_server(bus, db, build, collector):
    """Hay stats de sesiones anteriores, pero ahora mismo no hay nadie conectado. Un anuncio
    que no lee nadie es tráfico de telnet y nada más."""
    seed, _, seed_registry = build()
    await see(seed, seed_registry, player("Albert", kills=5000, deaths=10))
    await seed.flush()

    # Bot recién arrancado: las stats están en la BD, pero el registry (que es quien sabe
    # quién está online) sigue vacío porque aún no ha llegado ningún `lp`.
    cfg = make_config()
    empty_registry = PlayerRegistry()
    tracker = PlayerStatsTracker(bus, cfg, db, registry=empty_registry)
    await tracker.load()
    announcer = StatsAnnouncer(bus, cfg, tracker, registry=empty_registry)

    assert tracker.top_by_kills(3)  # datos sí hay
    assert await announcer.announce_once() is False  # pero no hay a quién contárselo
    assert not collector.of(Say)


async def test_a_stat_is_announced_when_someone_is_online(bus, build, collector):
    tracker, announcer, registry = build()
    await see(tracker, registry, player("Albert", kills=5000, deaths=10))

    assert await announcer.announce_once() is True
    assert "[STATS]" in said(collector)


async def test_the_stat_rotates(bus, build, collector):
    tracker, announcer, registry = build()
    await see(tracker, registry, player("Albert", eid=1, kills=5000, deaths=10))
    await see(tracker, registry, player("Marta", eid=2, kills=3000, deaths=4))

    for _ in range(6):
        await announcer.announce_once()

    kinds = [s.text.split(":")[0] for s in collector.of(Say)]
    assert not any(a == b for a, b in zip(kinds, kinds[1:], strict=False))


async def test_the_stats_command_announces_one_right_now(bus, build, collector):
    """Esperar media hora para comprobar si funciona es un ciclo de prueba pésimo."""
    tracker, _, registry = build()
    albert = player("Albert", kills=5000, deaths=10)
    await see(tracker, registry, albert)

    await bus.publish(
        ChatMessage(
            sender=albert.name,
            text="!stats",
            platform_id=albert.platform_id,
            entity_id=albert.entity_id,
        )
    )

    assert "[STATS]" in said(collector)


async def test_the_bots_own_echo_is_not_a_stats_command(bus, build, collector):
    tracker, _, registry = build()
    await see(tracker, registry, player("Albert", kills=5000))

    await bus.publish(
        ChatMessage(sender="Server", text="!stats", platform_id="Server", entity_id=-1)
    )

    assert not collector.of(Say)


async def test_an_empty_stat_is_skipped_not_faked(bus, build, collector):
    """Nadie ha muerto todavía: no hay 'top muertes'. Se elige otra cosa, no se imprime un
    podio vacío."""
    tracker, announcer, registry = build()
    await see(tracker, registry, player("Albert", kills=5000, deaths=0))

    for _ in range(10):
        await announcer.announce_once()

    assert "TOP MUERTES" not in said(collector)
    assert "TOP KILLS" in said(collector)
