"""Apocalypse hordes: every Nth blood moon, topped up with extra zombies."""

from __future__ import annotations

import asyncio

import pytest

from sevendays_bot.commands import PrivateMessage, Say, SpawnSupply, SpawnZombie
from sevendays_bot.domain.apocalypse import ApocalypseDirector
from sevendays_bot.domain.bloodmoon import BloodMoonTracker
from sevendays_bot.domain.events import BloodMoonEnded, BloodMoonStarted
from sevendays_bot.domain.stats import HordeStats, PlayerRegistry
from sevendays_bot.models import Position
from sevendays_bot.storage.db import Database
from sevendays_bot.telnet.events import (
    ChatMessage,
    CommandRejected,
    EntityType,
    GamePref,
    ServerStatus,
)
from sevendays_bot.telnet.executor import is_zombie

from .conftest import make_config, player
from .test_bloodmoon import tick

BASE = Position(100.0, 40.0, 200.0)
GATE = Position(-50.0, 41.0, 75.0)


def horde_starts(day: int, *, apocalypse: bool) -> BloodMoonStarted:
    return BloodMoonStarted(
        horde_day=day, players_online=1, partial=False, is_apocalypse=apocalypse
    )


# What `spawnentityat` (no args) prints, in the real server's format (`131 - zombieWight...`).
# On that server indices 1..145 happen to be the zombies — which is EXACTLY the kind of fact we
# refuse to encode. Ranges shift with a game update or a new mod; names don't.
CATALOG = [
    EntityType(index=61, name="zombieArlene"),
    EntityType(index=124, name="zombieBurntRadiated"),
    EntityType(index=131, name="zombieWightRadiated"),
    EntityType(index=148, name="animalStag"),
    EntityType(index=203, name="vehicle4x4Truck"),
    EntityType(index=210, name="traderJoel"),
]


async def teach_catalog(bus) -> None:
    for entity in CATALOG:
        await bus.publish(entity)


@pytest.fixture
async def db(tmp_path):
    database = await Database.connect(tmp_path / "apoc.db")
    yield database
    await database.close()


@pytest.fixture
def build(bus, db, collector):
    def _build(**overrides):
        # 20ms ticks: the loop's cadence is `asyncio.sleep`, there's nothing to assert about
        # the real one, and a 1s tick would make the suite crawl.
        overrides.setdefault("apocalypse_spawn_interval", 0.02)
        cfg = make_config(**overrides)
        registry = PlayerRegistry()
        director = ApocalypseDirector(bus, cfg, db, registry=registry)
        director.register()
        collector.watch(SpawnZombie, SpawnSupply, Say, PrivateMessage)
        return director, registry

    return _build


async def chat(bus, text: str, *, entry) -> None:
    await bus.publish(
        ChatMessage(
            sender=entry.name,
            text=text,
            platform_id=entry.platform_id,
            entity_id=entry.entity_id,
        )
    )


# ── cada cuántas hordas ─────────────────────────────────────────────────────


@pytest.fixture
def tracker(bus, cfg, collector):
    """Config por defecto: TODAS las hordas son apocalipsis (every_n_hordes=1)."""
    tracker = BloodMoonTracker(bus, cfg)
    tracker.register()
    return tracker


@pytest.fixture
def tracker_every_3(bus, collector):
    """La cadencia sigue siendo configurable: solo cada tercera horda."""
    tracker = BloodMoonTracker(bus, make_config(apocalypse_every_n_hordes=3))
    tracker.register()
    return tracker


@pytest.mark.parametrize("day", [7, 14, 21, 28, 700])
def test_every_horde_is_an_apocalypse_by_default(tracker, day):
    assert tracker.is_apocalypse_day(day)


@pytest.mark.parametrize(
    ("day", "expected"),
    # Con every_n_hordes=3 y horda cada 7 días → días 21, 42, 63.
    [(7, False), (14, False), (21, True), (28, False), (35, False), (42, True), (63, True)],
)
def test_every_third_horde_still_works_as_a_setting(tracker_every_3, day, expected):
    assert tracker_every_3.is_apocalypse_day(day) is expected


def test_a_day_that_is_not_a_horde_day_is_never_an_apocalypse(tracker):
    assert not tracker.is_apocalypse_day(20)
    assert not tracker.is_apocalypse_day(22)


@pytest.mark.parametrize(("day", "expected"), [(1, 21), (20, 21), (21, 21), (22, 42), (42, 42)])
def test_next_apocalypse_day_with_every_3(tracker_every_3, day, expected):
    assert tracker_every_3.next_apocalypse_day(day) == expected


async def test_a_normal_forecast_also_says_how_far_the_apocalypse_is(
    tracker_every_3, collector
):
    """Solo tiene sentido con every_n_hordes > 1: con el valor por defecto (1) no existen
    hordas "normales" y este aviso combinado no se emite nunca."""
    from sevendays_bot.domain.events import BloodMoonForecast

    collector.watch(BloodMoonForecast)
    await tick(tracker_every_3, 13, 9)  # 1 día para la horda del 14, que NO es apocalipsis

    [forecast] = collector.of(BloodMoonForecast)
    assert not forecast.is_apocalypse
    assert forecast.days_until == 1
    assert forecast.apocalypse_day == 21
    assert forecast.days_until_apocalypse == 8


async def test_every_forecast_is_an_apocalypse_by_default(tracker, collector):
    from sevendays_bot.domain.events import BloodMoonForecast

    collector.watch(BloodMoonForecast)
    await tick(tracker, 13, 9)  # 1 día para la horda del 14

    [forecast] = collector.of(BloodMoonForecast)
    assert forecast.is_apocalypse
    assert forecast.horde_day == 14


async def test_the_apocalypse_forecast_is_flagged(tracker, collector):
    from sevendays_bot.domain.events import BloodMoonForecast

    collector.watch(BloodMoonForecast)
    await tick(tracker, 20, 9)  # 1 día para el día 21

    [forecast] = collector.of(BloodMoonForecast)
    assert forecast.is_apocalypse
    assert forecast.horde_day == 21


async def test_the_horde_start_and_report_carry_the_apocalypse_flag(tracker, collector):
    collector.watch(BloodMoonStarted, BloodMoonEnded)

    await tick(tracker, 21, 20)
    await tick(tracker, 21, 22)
    await tick(tracker, 22, 4)

    assert collector.of(BloodMoonStarted)[0].is_apocalypse
    assert collector.of(BloodMoonEnded)[0].report.apocalypse


async def test_a_horde_off_the_cadence_is_not_an_apocalypse(tracker_every_3, collector):
    collector.watch(BloodMoonStarted)

    await tick(tracker_every_3, 14, 20)
    await tick(tracker_every_3, 14, 22)

    assert not collector.of(BloodMoonStarted)[0].is_apocalypse


# ── !apocalipsis1 / !apocalipsis2 ───────────────────────────────────────────


async def test_setting_a_spawn_point_saves_the_current_position(bus, db, build, collector):
    _, registry = build()
    albert = player("Albert", pos=GATE)
    registry.update(albert)

    await chat(bus, "!apocalipsis1", entry=albert)

    assert await db.get_spawn_points() == {1: GATE}
    assert "guardado" in collector.of(PrivateMessage)[0].text


async def test_two_spawn_points(bus, db, build):
    _, registry = build()
    albert = player("Albert", pos=GATE)
    registry.update(albert)
    await chat(bus, "!apocalipsis1", entry=albert)

    albert = player("Albert", pos=BASE)
    registry.update(albert)
    await chat(bus, "!apocalipsis2", entry=albert)

    assert await db.get_spawn_points() == {1: GATE, 2: BASE}


async def test_an_out_of_range_slot_is_rejected(bus, db, build, collector):
    _, registry = build(apocalypse_spawn_slots=2)
    albert = player("Albert", pos=GATE)
    registry.update(albert)

    await chat(bus, "!apocalipsis9", entry=albert)

    assert await db.get_spawn_points() == {}
    assert "Solo hay 2 puntos" in collector.of(PrivateMessage)[0].text


async def test_only_admins_can_move_the_points_when_a_list_is_configured(bus, db, build, collector):
    """Quien fija el punto decide dónde cae la horda extra. Con la lista vacía puede hacerlo
    cualquiera, que es justo por lo que existe la opción de restringirlo."""
    _, registry = build(apocalypse_admins=frozenset({"dongarrafa"}))
    intruder = player("Griefer", eid=9, pos=BASE)
    registry.update(intruder)

    await chat(bus, "!apocalipsis1", entry=intruder)

    assert await db.get_spawn_points() == {}
    assert "No tienes permiso" in collector.of(PrivateMessage)[0].text


async def test_a_player_not_in_lp_is_ignored(bus, db, build, collector):
    build()  # registry vacío
    await chat(bus, "!apocalipsis1", entry=player("Fantasma", eid=99))
    assert await db.get_spawn_points() == {}
    assert not collector.events


# ── el spawner ──────────────────────────────────────────────────────────────


async def spawn_for(director, ticks: int = 4) -> None:
    await asyncio.sleep(0.02 * ticks)
    await director.stop()


async def test_zombies_are_spawned_at_every_saved_point(bus, db, build, collector):
    director, _ = build()
    await teach_catalog(bus)
    await db.set_spawn_point(1, GATE, set_by="Albert")
    await db.set_spawn_point(2, BASE, set_by="Albert")
    await bus.publish(ServerStatus(players=2, zombies=0))

    await bus.publish(horde_starts(21, apocalypse=True))
    await spawn_for(director)

    spawns = collector.of(SpawnZombie)
    assert spawns
    assert {s.position for s in spawns} == {GATE, BASE}


async def test_the_catalog_keeps_only_zombies(bus, db, build):
    """`spawnentityat` recibe un NÚMERO. El índice 210 es `traderJoel` en este servidor y podría
    ser otra cosa en el siguiente. Por eso el catálogo se pide al servidor y se filtra por
    nombre: un trader o un vehículo no llegan siquiera a entrar en el sorteo."""
    director, _ = build()
    await teach_catalog(bus)

    assert set(director.catalog.values()) == {
        "zombieArlene",
        "zombieBurntRadiated",
        "zombieWightRadiated",
    }
    assert 210 not in director.catalog  # traderJoel
    assert 203 not in director.catalog  # vehicle4x4Truck
    assert 148 not in director.catalog  # animalStag


async def test_only_zombies_are_ever_spawned(bus, db, build, collector):
    director, _ = build()
    await teach_catalog(bus)
    await db.set_spawn_point(1, GATE, set_by="Albert")
    await bus.publish(ServerStatus(players=1, zombies=0))

    await bus.publish(horde_starts(21, apocalypse=True))
    await spawn_for(director)

    assert collector.of(SpawnZombie)
    for spawn in collector.of(SpawnZombie):
        assert is_zombie(spawn.name)
        assert spawn.index in {61, 124, 131}


async def test_nothing_is_spawned_without_a_catalog(bus, db, build, collector):
    """Sin la lista del servidor no sabemos qué es cada índice. Inventarse un número podría
    meter un trader en la base de alguien, así que no se invoca nada. Decisión D8."""
    director, _ = build()
    # Ojo: NO se llama a teach_catalog.
    await db.set_spawn_point(1, GATE, set_by="Albert")
    await bus.publish(ServerStatus(players=1, zombies=0))

    await bus.publish(horde_starts(21, apocalypse=True))
    await spawn_for(director)

    assert not collector.of(SpawnZombie)
    assert "lista de entidades" in " ".join(s.text for s in collector.of(Say))


async def test_a_cap_with_no_headroom_spawns_nothing(bus, db, build, collector, caplog):
    """El fallo real: el servidor ya mantiene 60 zombis por su cuenta (MaxSpawnedZombies), y
    nuestro tope era TAMBIÉN 60. Durante la horda el mundo está lleno desde el primer segundo,
    así que no se invocaba nada — y todo parecía correcto."""
    director, _ = build(apocalypse_max_zombies=60)
    await teach_catalog(bus)
    await db.set_spawn_point(1, GATE, set_by="Albert")

    await bus.publish(GamePref("MaxSpawnedZombies", "60"))
    await bus.publish(ServerStatus(players=1, zombies=60))  # el juego, en su límite
    await bus.publish(horde_starts(21, apocalypse=True))
    await spawn_for(director)

    assert not collector.of(SpawnZombie)
    # Y sobre todo: que no se calle. Este era el segundo fallo.
    assert "APOCALIPSIS SIN EFECTO" in caplog.text


async def test_headroom_above_the_servers_own_limit_does_spawn(bus, db, build, collector):
    director, _ = build(apocalypse_max_zombies=120)
    await teach_catalog(bus)
    await db.set_spawn_point(1, GATE, set_by="Albert")

    await bus.publish(GamePref("MaxSpawnedZombies", "60"))
    await bus.publish(ServerStatus(players=1, zombies=60))
    await bus.publish(horde_starts(21, apocalypse=True))
    await spawn_for(director)

    assert collector.of(SpawnZombie)


async def test_the_test_command_spawns_one_zombie_at_your_feet(bus, build, collector):
    """Esperar a una horda para descubrir que el comando de spawn no funciona es un ciclo de
    prueba horrible. `!apocalipsistest` lo cierra: lo escribes y miras al suelo."""
    _, registry = build()
    await teach_catalog(bus)
    albert = player("Albert", pos=GATE)
    registry.update(albert)

    await chat(bus, "!apocalipsistest", entry=albert)

    [spawn] = collector.of(SpawnZombie)
    assert spawn.position == GATE
    assert is_zombie(spawn.name)


async def test_the_test_command_without_a_catalog_says_so(bus, build, collector):
    _, registry = build()
    albert = player("Albert", pos=GATE)
    registry.update(albert)

    await chat(bus, "!apocalipsistest", entry=albert)

    assert not collector.of(SpawnZombie)
    assert "Sin catalogo" in collector.of(PrivateMessage)[0].text


async def test_a_zombie_the_server_refuses_is_dropped_from_the_pool(bus, build, caplog):
    """`entity class name 'X' unknown or not allowed to be instantiated`. Sin esto, el spawner
    seguiría sacándolo del sorteo: un spawn desperdiciado cada segundo, y el mismo rechazo
    repetido en el log durante seis horas."""
    director, _ = build()
    await teach_catalog(bus)
    assert 124 in director.catalog

    await bus.publish(
        CommandRejected(
            text="entity class name 'zombieBurntRadiated' unknown "
            "or not allowed to be instantiated"
        )
    )

    assert 124 not in director.catalog
    assert set(director.catalog.values()) == {"zombieArlene", "zombieWightRadiated"}


async def test_an_unrelated_rejection_does_not_touch_the_catalog(bus, build):
    director, _ = build()
    await teach_catalog(bus)
    before = director.catalog

    await bus.publish(CommandRejected(text="Usage: teleportplayer <id> <x> <y> <z>"))

    assert director.catalog == before


async def test_the_excluded_zombies_stay_out(bus, build):
    """Lo que esté en APOCALYPSE_EXCLUDE no llega nunca al catálogo."""
    director, _ = build(apocalypse_exclude=frozenset({"zombiescreamer"}))
    await bus.publish(EntityType(index=90, name="zombieScreamer"))
    await bus.publish(EntityType(index=61, name="zombieArlene"))

    assert set(director.catalog.values()) == {"zombieArlene"}


async def test_extra_entities_join_the_pool_even_though_they_are_not_zombies(bus, build):
    """Los animales zombi se llaman `animalZombie*` y el huargo no es un no-muerto siquiera,
    así que la regla del prefijo `zombie` no los ve. Entran por nombre exacto."""
    director, _ = build(
        apocalypse_extra_entities=frozenset({"animalzombiebear", "animaldirewolf"})
    )
    for i, name in enumerate(["animalZombieBear", "animalDireWolf", "zombieArlene"]):
        await bus.publish(EntityType(index=150 + i, name=name))

    assert set(director.catalog.values()) == {
        "animalZombieBear", "animalDireWolf", "zombieArlene",
    }


async def test_extra_entities_match_exactly_so_no_trader_or_vehicle_gets_in(bus, build):
    """El riesgo real de abrir la puerta a los `animal*`.

    El catálogo del servidor no son solo zombis: trae traders, vehículos, torretas y las cajas
    de Twitch. Si esta lista se comparara por subcadena como la de exclusión, un token como
    "animalBear" arrastraría a `animalBearSmall`, y algo como "Supply" invocaría cajas de botín
    en plena horda. Por eso aquí el nombre tiene que coincidir entero.
    """
    # `animalBear` es prefijo de `animalBearSmall`, y ese es justo el par que distingue una
    # comparación exacta de una por subcadena. Con `animalZombieBear` el test pasaría con las
    # dos implementaciones y no probaría nada.
    director, _ = build(apocalypse_extra_entities=frozenset({"animalbear"}))
    for i, name in enumerate([
        "animalBear",         # el único que pedimos
        "animalBearSmall",    # el cachorro NO, aunque contenga el nombre entero
        "animalZombieBear",   # tampoco: tiene "animalBear"… pero no empieza igual
        "npcTraderJen",
        "vehicleMinibike",
        "TwitchAction_SupplyAmmo1",
        "junkTurretGun",
    ]):
        await bus.publish(EntityType(index=200 + i, name=name))

    assert set(director.catalog.values()) == {"animalBear"}


async def test_exclude_still_overrules_an_extra_entity(bus, build):
    """Cuando las dos listas se contradicen gana la que invoca menos: es la regla D8."""
    director, _ = build(
        apocalypse_extra_entities=frozenset({"animalzombiebear"}),
        apocalypse_exclude=frozenset({"animalzombiebear"}),
    )
    await bus.publish(EntityType(index=152, name="animalZombieBear"))
    await bus.publish(EntityType(index=61, name="zombieArlene"))

    assert set(director.catalog.values()) == {"zombieArlene"}


async def test_the_default_extra_entities_are_the_bear_and_the_dire_wolf(bus, build):
    """Lo que el dueño del servidor pidió: oso zombi y lobo huargo, y nada más.

    Los otros animales zombi del catálogo (perro, jabalí y sobre todo los buitres, que VUELAN
    por encima de las defensas) se dejaron fuera a propósito.
    """
    from sevendays_bot.config import DEFAULT_EXTRA_ENTITIES

    extra = frozenset(
        t.strip().casefold() for t in DEFAULT_EXTRA_ENTITIES.split(",") if t.strip()
    )
    director, _ = build(apocalypse_extra_entities=extra)
    for i, name in enumerate([
        "animalZombieBear", "animalDireWolf",
        "animalZombieDog", "animalZombieBoar",
        "animalZombieVulture", "animalZombieVultureRadiated",
    ]):
        await bus.publish(EntityType(index=250 + i, name=name))

    assert set(director.catalog.values()) == {"animalZombieBear", "animalDireWolf"}


async def test_by_default_only_the_bee_ranchers_are_excluded(bus, build):
    """Los ranchers sueltan enjambres de abejas al morir y son la única exclusión pedida.

    Este test existe porque una vez se coló `zombieScreamer` en la lista por defecto y las
    screamers desaparecieron de las hordas durante un apocalipsis entero sin que nada fallara:
    la exclusión es silenciosa por diseño. Si alguien vuelve a añadir una familia a
    DEFAULT_EXCLUDED, que sea a propósito y no de copiar un ejemplo.
    """
    from sevendays_bot.config import DEFAULT_EXCLUDED

    excluded = frozenset(t.strip().casefold() for t in DEFAULT_EXCLUDED.split(",") if t.strip())
    director, _ = build(apocalypse_exclude=excluded)
    for i, name in enumerate([
        "zombieScreamer", "zombieScreamerFeral", "zombieScreamerCharged",
        "zombieDemolition", "zombieArlene",
        "zombieRancher", "zombieRancherFeral",  # los de las abejas: los únicos fuera
    ]):
        await bus.publish(EntityType(index=400 + i, name=name))

    assert set(director.catalog.values()) == {
        "zombieScreamer", "zombieScreamerFeral", "zombieScreamerCharged",
        "zombieDemolition", "zombieArlene",
    }


async def test_exclude_matches_by_substring_so_one_token_drops_a_whole_family(bus, build):
    """`zombieRancher` tiene que quitar también Feral/Radiated/Charged/Infernal. La exclusión
    es por subcadena justo para no tener que enumerar cada variante."""
    director, _ = build(apocalypse_exclude=frozenset({"zombierancher"}))
    for i, name in enumerate([
        "zombieRancher",
        "zombieRancherFeral",
        "zombieRancherRadiated",
        "zombieRancherCharged",
        "zombieRancherInfernal",
        "zombieArlene",  # este NO es rancher: debe quedarse
    ]):
        await bus.publish(EntityType(index=300 + i, name=name))

    assert set(director.catalog.values()) == {"zombieArlene"}


async def test_an_explicit_zombie_list_narrows_the_pool(bus, build):
    director, _ = build(apocalypse_zombies=frozenset({"zombieburntradiated"}))
    await teach_catalog(bus)

    assert director.catalog == {124: "zombieBurntRadiated"}


async def test_spawning_stops_at_the_cap(bus, db, build, collector):
    """El servidor ya está lleno: no metemos más."""
    director, _ = build(apocalypse_max_zombies=60)
    await teach_catalog(bus)
    await db.set_spawn_point(1, GATE, set_by="Albert")
    await bus.publish(ServerStatus(players=1, zombies=60))

    await bus.publish(horde_starts(21, apocalypse=True))
    await spawn_for(director)

    assert not collector.of(SpawnZombie)


async def test_the_count_does_not_go_stale_between_status_lines(bus, db, build, collector):
    """`Zom: N` llega cada ~30s, no cada segundo. Si compararamos siempre contra el último
    número reportado, spawnearíamos durante 30 segundos contra un dato viejo y nos pasaríamos
    del tope de largo. Por eso se cuenta también lo que llevamos invocado."""
    director, _ = build(apocalypse_max_zombies=10)
    await teach_catalog(bus)
    await db.set_spawn_point(1, GATE, set_by="Albert")
    await bus.publish(ServerStatus(players=1, zombies=8))  # y no llega ninguno más

    await bus.publish(horde_starts(21, apocalypse=True))
    await spawn_for(director, ticks=15)

    # 8 reportados + 2 invocados = 10 → se para. Sin la estimación, habrían salido 15.
    assert len(collector.of(SpawnZombie)) == 2


async def test_a_fresh_status_line_resets_the_estimate(bus, db, build):
    director, _ = build(apocalypse_max_zombies=60)
    await teach_catalog(bus)
    await bus.publish(ServerStatus(players=1, zombies=20))
    director._spawned_since_report = 5
    assert director.estimated_zombies == 25

    await bus.publish(ServerStatus(players=1, zombies=30))
    assert director.estimated_zombies == 30


async def test_a_normal_horde_spawns_nothing(bus, db, build, collector):
    director, _ = build()
    await teach_catalog(bus)
    await db.set_spawn_point(1, GATE, set_by="Albert")
    await bus.publish(ServerStatus(players=1, zombies=0))

    await bus.publish(horde_starts(14, apocalypse=False))
    await spawn_for(director)

    assert not collector.of(SpawnZombie)


async def test_spawning_stops_when_the_horde_ends(bus, db, build, collector):
    from datetime import UTC, datetime

    director, _ = build()
    await teach_catalog(bus)
    await db.set_spawn_point(1, GATE, set_by="Albert")
    await bus.publish(ServerStatus(players=1, zombies=0))
    await bus.publish(horde_starts(21, apocalypse=True))

    await asyncio.sleep(0.05)
    report = HordeStats(day=21, started_at=datetime.now(UTC), seed={}).build_report(
        datetime.now(UTC), apocalypse=True
    )
    await bus.publish(BloodMoonEnded(report=report))

    spawned = len(collector.of(SpawnZombie))
    await asyncio.sleep(0.1)
    assert len(collector.of(SpawnZombie)) == spawned  # ni uno más


async def test_an_apocalypse_without_spawn_points_says_so(bus, db, build, collector):
    director, _ = build()
    await teach_catalog(bus)
    await bus.publish(horde_starts(21, apocalypse=True))
    await asyncio.sleep(0.05)

    assert not collector.of(SpawnZombie)
    assert "No hay puntos de spawn" in " ".join(s.text for s in collector.of(Say))


# ── suministros al terminar el apocalipsis ────────────────────────────────────


def apocalypse_ended(*, apocalypse: bool = True) -> BloodMoonEnded:
    from datetime import UTC, datetime

    report = HordeStats(day=21, started_at=datetime.now(UTC), seed={}).build_report(
        datetime.now(UTC), apocalypse=apocalypse
    )
    return BloodMoonEnded(report=report)


async def test_supply_drops_one_crate_at_each_spawn_point(bus, db, build, collector):
    director, _ = build()
    await db.set_spawn_point(1, GATE, set_by="Albert")
    await db.set_spawn_point(2, BASE, set_by="Albert")

    await bus.publish(apocalypse_ended())
    await director.drain()

    supplies = collector.of(SpawnSupply)
    assert {s.position for s in supplies} == {GATE, BASE}
    assert "Suministros soltados" in " ".join(s.text for s in collector.of(Say))


async def test_no_supply_after_a_normal_horde(bus, db, build, collector):
    director, _ = build()
    await db.set_spawn_point(1, GATE, set_by="Albert")

    await bus.publish(apocalypse_ended(apocalypse=False))
    await director.drain()

    assert not collector.of(SpawnSupply)


async def test_no_supply_when_disabled(bus, db, build, collector):
    director, _ = build(apocalypse_supply_enabled=False)
    await db.set_spawn_point(1, GATE, set_by="Albert")

    await bus.publish(apocalypse_ended())
    await director.drain()

    assert not collector.of(SpawnSupply)


async def test_no_supply_without_spawn_points(bus, db, build, collector):
    director, _ = build()  # no points configured

    await bus.publish(apocalypse_ended())
    await director.drain()

    assert not collector.of(SpawnSupply)
