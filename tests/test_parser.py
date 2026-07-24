"""Parser tests.

Every line here should be a LITERAL copy from a real capture in `samples/`. Right now they're
copied from the synthetic `samples/example.log` — when a real capture lands, replace them and
flip the confidence tags in .claude/context/telnet-protocol.md.
"""

from __future__ import annotations

import pytest

from sevendays_bot.models import Position
from sevendays_bot.telnet.events import (
    ChatMessage,
    EntityListEntry,
    EntityType,
    GamePref,
    GameTime,
    PlayerDied,
    PlayerJoined,
    PlayerLeft,
    PlayerListEnd,
    PlayerListEntry,
    ServerStatus,
)
from sevendays_bot.telnet.parser import parse_line

LP_LINE = (
    "1. id=171, Albert, pos=(-45.3, 39.0, 96.7), rot=(0.0, 105.4, 0.0), remote=True, "
    "health=100, deaths=2, zombies=340, players=1, score=340, level=25, "
    "pltfmid=Steam_76561198000000001, crossid=EOS_0002aaa, ip=10.0.0.5, ping=28"
)


def test_game_time():
    event = parse_line("Day 7, 21:35")
    assert event == GameTime(day=7, hour=21, minute=35)
    assert event.total_minutes == 7 * 1440 + 21 * 60 + 35


def test_game_time_with_log_prefix():
    assert parse_line("2024-05-01T21:34:56 12345.678 INF Day 7, 21:35") == GameTime(7, 21, 35)


def test_game_time_rejects_impossible_clock():
    assert parse_line("Day 7, 99:99") is None


def test_player_list_entry():
    event = parse_line(LP_LINE)
    assert isinstance(event, PlayerListEntry)
    assert event.entity_id == 171
    assert event.name == "Albert"
    assert event.zombie_kills == 340
    assert event.player_kills == 1
    assert event.deaths == 2
    assert event.level == 25
    assert event.ping == 28
    assert event.platform_id == "Steam_76561198000000001"
    assert event.key == "Steam_76561198000000001"
    assert event.is_stable


def test_player_list_entry_position():
    """`pos=(x, y, z)` lleva comas dentro, así que necesita su propio regex: el parseo genérico
    de `clave=valor` lo cortaría en la primera coma. De esto dependen !sethome y !back."""
    event = parse_line(LP_LINE)
    assert event.position == Position(-45.3, 39.0, 96.7)


def test_player_list_entry_with_an_unreadable_position_still_counts_kills():
    """Una posición ilegible degrada los teleports, pero NO debe tirar el ranking de la horda:
    los contadores de kills siguen ahí. `position=None` y seguimos."""
    line = LP_LINE.replace("pos=(-45.3, 39.0, 96.7)", "pos=?")
    event = parse_line(line)
    assert isinstance(event, PlayerListEntry)
    assert event.position is None
    assert event.zombie_kills == 340


def test_player_list_entry_survives_an_unknown_extra_field():
    """A future 7DTD version adding a field must not break the match — that's the whole reason
    the regex only anchors up to `pos=` and then reads loose key=value pairs."""
    line = LP_LINE.replace("level=25", "level=25, brandnewfield=42")
    event = parse_line(line)
    assert isinstance(event, PlayerListEntry)
    assert event.zombie_kills == 340


def test_player_list_entry_with_spaces_in_name():
    line = LP_LINE.replace("Albert", "El Tio Albert")
    event = parse_line(line)
    assert isinstance(event, PlayerListEntry)
    assert event.name == "El Tio Albert"


def test_player_list_entry_without_platform_id_falls_back_to_entity_id():
    line = LP_LINE.replace("pltfmid=Steam_76561198000000001, ", "")
    event = parse_line(line)
    assert isinstance(event, PlayerListEntry)
    assert event.platform_id is None
    assert event.key == "eid:171"
    assert not event.is_stable


def test_player_list_entry_without_zombie_counter_is_useless():
    # No `zombies=` → we can't score with it, so it's not an event we care about.
    line = LP_LINE.replace("zombies=340, ", "")
    assert parse_line(line) is None


def test_player_list_total():
    assert parse_line("Total of 3 in the game") == PlayerListEnd(total=3)


def test_game_pref():
    assert parse_line("GamePref.BloodMoonFrequency = 7") == GamePref("BloodMoonFrequency", "7")


# ── listado de entidades (`spawnentityat` sin argumentos) ───────────────────


def test_entity_type_listing():
    """Formato real del servidor: `131 - zombieWightRadiated`."""
    event = parse_line("131 - zombieWightRadiated")
    assert event == EntityType(index=131, name="zombieWightRadiated")
    assert event.is_zombie


@pytest.mark.parametrize(
    "line",
    [
        "131 - zombieWightRadiated",  # el formato real
        "131 zombieWightRadiated",  # por si otra versión lo escribe distinto
        "131. zombieWightRadiated",
    ],
)
def test_entity_type_tolerates_other_separators(line):
    assert parse_line(line) == EntityType(index=131, name="zombieWightRadiated")


def test_entity_type_knows_what_is_not_a_zombie():
    """De esto depende que no invoquemos un trader: el índice es un número sin significado,
    y lo único que lo distingue es el nombre."""
    assert not parse_line("210 - traderJoel").is_zombie
    assert not parse_line("203 - vehicle4x4Truck").is_zombie
    assert not parse_line("48 - animalStag").is_zombie


def test_an_lp_line_is_not_mistaken_for_an_entity_type():
    """Las dos empiezan por un número. La de `lp` tiene que ganar."""
    assert isinstance(parse_line(LP_LINE), PlayerListEntry)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("GMSG: Player 'Albert' joined the game", PlayerJoined("Albert")),
        ("GMSG: Player 'Albert' left the game", PlayerLeft("Albert")),
        ("GMSG: Player 'Albert' died", PlayerDied("Albert")),
        ("GMSG: Player 'Albert' killed by 'Marta'", PlayerDied("Albert", killer="Marta")),
    ],
)
def test_gmsg_events(line, expected):
    assert parse_line(line) == expected


def test_chat_message():
    line = (
        "Chat (from 'Steam_76561198000000002', entity id '172', to 'Global'): "
        "'Marta': hola que tal"
    )
    event = parse_line(line)
    assert event == ChatMessage(
        sender="Marta",
        text="hola que tal",
        channel="Global",
        platform_id="Steam_76561198000000002",
        entity_id=172,
    )
    assert not event.is_from_server


def test_chat_from_server_is_flagged():
    """The echo of our own `say`. Forwarding this to Discord would create a loop."""
    line = "Chat (from 'Server', entity id '-1', to 'Global'): 'Server': aviso"
    event = parse_line(line)
    assert isinstance(event, ChatMessage)
    assert event.is_from_server


def test_server_status():
    line = (
        "Time: 60.00m FPS: 41.10 Heap: 1200.5MB Max: 1500.0MB Chunks: 500 CGO: 0 "
        "Ply: 3 Zom: 64 Ent: 70 (64) Items: 2 CO: 1 RSS: 4100.0MB"
    )
    assert parse_line(line) == ServerStatus(
        players=3,
        zombies=64,
        fps=41.10,
        heap_mb=1200.5,
        heap_max_mb=1500.0,
        rss_mb=4100.0,
    )


def test_server_status_without_health_fields():
    """A trimmed `Time:` line (a version that drops FPS/Heap/RSS) must still parse Ply/Zom."""
    event = parse_line("Time: 60.00m Ply: 2 Zom: 5")
    assert isinstance(event, ServerStatus)
    assert (event.players, event.zombies) == (2, 5)
    assert event.fps is None
    assert event.rss_mb is None


# ── Líneas REALES del servidor (7DTD V 3.0.0 b259, capturadas el 2026-07-13) ────────────────
# Copiadas literalmente de samples/live.log. La IP y el Steam ID están anonimizados; el resto,
# byte a byte. Si una actualización de 7DTD cambia un formato, estos tests son lo que salta.

REAL_LP = (
    "0. id=171, DonGarrafa, pos=(2337.4, 3.1, -2633.3), rot=(0.0, 320.6, 0.0), remote=True, "
    "health=300, deaths=64, zombies=2899, players=0, score=2591, level=279, "
    "pltfmid=Steam_76561190000000000, crossid=EOS_0002cfa474404f5ca935862330452c42, "
    "ip=10.0.0.1, ping=15"
)
REAL_STATUS = (
    "2026-07-13T16:33:59 30121.816 INF Time: 501.30m FPS: 19.93 Heap: 2829.9MB Max: 2893.9MB "
    "Chunks: 234 CGO: 43 Ply: 1 Zom: 1 Ent: 58 (60) Items: 53 CO: 1 RSS: 3989.8MB"
)


def test_real_server_player_list_line():
    event = parse_line(REAL_LP)
    assert isinstance(event, PlayerListEntry)
    assert event.name == "DonGarrafa"
    assert event.zombie_kills == 2899
    assert event.deaths == 64
    assert event.position == Position(2337.4, 3.1, -2633.3)
    # Ojo: la vida NO tiene tope 100 en este server. La detección de daño compara si BAJA,
    # nunca contra un máximo asumido.
    assert event.health == 300
    assert event.key == "Steam_76561190000000000"


def test_real_server_player_list_is_zero_indexed():
    """V 3.0.0 numera la lista desde `0.`, no desde `1.`. El regex usa \\d+ y lo aguanta."""
    assert REAL_LP.startswith("0. ")
    assert parse_line(REAL_LP) is not None


def test_real_server_game_time():
    assert parse_line("Day 39, 11:49") == GameTime(day=39, hour=11, minute=49)


def test_real_server_game_prefs():
    assert parse_line("GamePref.BloodMoonFrequency = 7") == GamePref("BloodMoonFrequency", "7")
    assert parse_line("GamePref.BloodMoonRange = 0") == GamePref("BloodMoonRange", "0")
    assert parse_line("GamePref.DayNightLength = 60") == GamePref("DayNightLength", "60")


def test_real_server_status_line():
    assert parse_line(REAL_STATUS) == ServerStatus(
        players=1,
        zombies=1,
        fps=19.93,
        heap_mb=2829.9,
        heap_max_mb=2893.9,
        rss_mb=3989.8,
    )


# ── `le` (listents) ─────────────────────────────────────────────────────────
# Líneas literales de la captura del 2026-07-16 (V 3.0.1 b4).

REAL_DRONE = (
    "1. id=80118, [type=EntityDrone, id=80118, belongsPlayerId=171], "
    "pos=(1992.8, 51.9, -570.0), rot=(0.0, 182.8, 0.0), lifetime=float.Max, "
    "remote=False, dead=False, health=600"
)


def test_real_server_entity_line():
    event = parse_line(REAL_DRONE)
    assert isinstance(event, EntityListEntry)
    assert event.entity_id == 80118
    assert event.entity_type == "EntityDrone"
    assert event.owner_id == 171
    assert event.position == Position(1992.8, 51.9, -570.0)
    assert event.health == 600
    assert not event.dead
    assert event.is_drone
    assert event.is_owned


def test_an_entity_line_is_not_mistaken_for_a_player():
    """Trampa mortal: `le` y `lp` empiezan igual (`N. id=NNN,`). Sin el chequeo del `[type=`,
    el regex de jugadores casaría y leería `[type=EntityDrone, ...]` como el nombre de alguien."""
    assert not isinstance(parse_line(REAL_DRONE), PlayerListEntry)
    assert isinstance(parse_line(LP_LINE), PlayerListEntry)


def test_an_orphaned_drone():
    """`belongsPlayerId=-1`: drones abandonados que están tirados por el mapa de verdad."""
    line = (
        "2. id=60551, [type=EntityDrone, id=60551, belongsPlayerId=-1], "
        "pos=(1974.3, 50.1, -564.5), rot=(0.0, 166.0, 0.0), lifetime=float.Max, "
        "remote=False, dead=False, health=565"
    )
    event = parse_line(line)
    assert event.owner_id == -1
    assert event.is_drone
    assert not event.is_owned


def test_an_entity_with_no_owner_field():
    line = (
        "4. id=63231, [type=EntityMotorcycle, name=vehicleMotorcycle, id=63231], "
        "pos=(1988.2, 59.1, -574.4), rot=(0.0, 260.5, 295.3), lifetime=float.Max, "
        "remote=False, dead=False, health=1638"
    )
    event = parse_line(line)
    assert event.entity_type == "EntityMotorcycle"
    assert event.owner_id is None
    assert not event.is_drone
    assert not event.is_owned


def test_a_dead_entity():
    line = (
        "8. id=77392, [type=EntityLootContainer, name=?], pos=(1964.2, 44.5, -578.3), "
        "rot=(17.1, 254.9, 297.9), lifetime=-0.1, remote=False, dead=True,"
    )
    event = parse_line(line)
    assert event.entity_type == "EntityLootContainer"
    assert event.dead


@pytest.mark.parametrize(
    "line",
    [
        "",
        "   ",
        "basura aleatoria",
        "2024-05-01T21:34:56 12345.678 WRN Something odd happened",
        "Day",
        "Day x, y:z",
        "1. id=abc, roto",
        "GMSG: algo que no reconocemos",
        "Chat (formato raro)",
        "1. id=171, Albert, pos=(1,2,3), zombies=no_es_un_numero",
    ],
)
def test_never_raises_and_returns_none_for_junk(line):
    assert parse_line(line) is None
