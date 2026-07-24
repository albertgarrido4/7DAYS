"""Blood moon state machine.

The tracker only ever sees `GameTime`, so a test is just a sequence of (day, hour) plus the
odd `lp` entry. No network, no clock, no Discord.
"""

from __future__ import annotations

import pytest

from sevendays_bot.domain.bloodmoon import BloodMoonTracker, State
from sevendays_bot.domain.events import (
    BloodMoonEnded,
    BloodMoonForecast,
    BloodMoonImminent,
    BloodMoonStarted,
    BloodMoonTonight,
)
from sevendays_bot.telnet.events import GamePref, GameTime

from .conftest import player

ALL_EVENTS = (
    BloodMoonForecast,
    BloodMoonTonight,
    BloodMoonImminent,
    BloodMoonStarted,
    BloodMoonEnded,
)


@pytest.fixture
def tracker(bus, cfg, collector):
    tracker = BloodMoonTracker(bus, cfg)
    tracker.register()
    collector.watch(*ALL_EVENTS)
    return tracker


async def tick(tracker, day: int, hour: int, minute: int = 0) -> None:
    await tracker.on_game_time(GameTime(day=day, hour=hour, minute=minute))


# ── horde day maths ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(("day", "expected"), [(1, 7), (6, 7), (7, 7), (8, 14), (14, 14), (15, 21)])
def test_next_horde_day(tracker, day, expected):
    assert tracker.next_horde_day(day) == expected


async def test_frequency_is_read_from_game_prefs(tracker):
    await tracker.on_game_pref(GamePref("BloodMoonFrequency", "10"))
    assert tracker.next_horde_day(3) == 10
    assert tracker.next_horde_day(11) == 20


# ── the happy path ──────────────────────────────────────────────────────────


async def test_full_horde_cycle(tracker, collector):
    await tracker.on_player_entry(player("Albert", eid=1, kills=300))
    await tracker.on_player_entry(player("Marta", eid=2, kills=200))

    await tick(tracker, 5, 12)  # 2 días antes → aviso
    await tick(tracker, 6, 9)  # 1 día antes → aviso
    await tick(tracker, 7, 8)  # el día → "esta noche"
    await tick(tracker, 7, 21)  # 1h antes → inminente
    assert tracker.state is State.IDLE

    await tick(tracker, 7, 22)  # ¡empieza!
    assert tracker.state is State.ACTIVE

    await tracker.on_player_entry(player("Albert", eid=1, kills=380))
    await tracker.on_player_entry(player("Marta", eid=2, kills=240))

    await tick(tracker, 8, 3)  # sigue activa (cruza medianoche)
    assert tracker.state is State.ACTIVE

    await tick(tracker, 8, 4)  # termina
    assert tracker.state is State.IDLE

    forecasts = collector.of(BloodMoonForecast)
    assert [f.days_until for f in forecasts] == [2, 1]
    assert len(collector.of(BloodMoonTonight)) == 1
    assert len(collector.of(BloodMoonImminent)) == 1
    assert len(collector.of(BloodMoonStarted)) == 1

    [ended] = collector.of(BloodMoonEnded)
    report = ended.report
    assert not report.partial
    assert report.day == 7
    assert [(s.name, s.kills) for s in report.scores] == [("Albert", 80), ("Marta", 40)]
    assert report.total_kills == 120
    assert report.mvp.name == "Albert"


# ── idempotencia de los avisos ──────────────────────────────────────────────


async def test_alerts_are_not_repeated_on_every_tick(tracker, collector):
    """El poller manda `gt` cada 30s. Sin el set de avisos emitidos, esto spamearía el canal."""
    for minute in range(0, 60, 10):
        await tick(tracker, 6, 9, minute)

    assert len(collector.of(BloodMoonForecast)) == 1


async def test_alerts_rearm_when_the_clock_goes_backwards(tracker, collector):
    """`!atrasar` rebobina el reloj para posponer la horda. Los avisos de ese día ya se
    consumieron a la ida; sin el rearme, el apocalipsis pospuesto llegaría EN SILENCIO."""
    await tick(tracker, 7, 8)  # "esta noche hay horda"
    assert len(collector.of(BloodMoonTonight)) == 1

    await tick(tracker, 6, 6)  # el cagón de turno rebobina al día 6
    await tick(tracker, 7, 8)  # el día 7 vuelve a llegar

    assert len(collector.of(BloodMoonTonight)) == 2


async def test_alerts_reset_for_the_next_horde(tracker, collector):
    await tick(tracker, 6, 9)
    await tick(tracker, 7, 22)
    await tick(tracker, 8, 4)
    await tick(tracker, 13, 9)  # 1 día antes de la horda del 14

    assert [f.horde_day for f in collector.of(BloodMoonForecast)] == [7, 14]


# ── casos borde ─────────────────────────────────────────────────────────────


async def test_cold_start_mid_horde_is_reported_as_partial(tracker, collector):
    """El bot arranca a las 01:00 del día 8, con la horda del día 7 ya en marcha."""
    await tick(tracker, 8, 1)

    assert tracker.state is State.ACTIVE
    [started] = collector.of(BloodMoonStarted)
    assert started.partial

    # No sabemos cuántas kills llevaba nadie a las 22:00, así que la primera lectura de `lp`
    # pasa a ser el baseline. Asumir 0 reportaría las 5000 kills de toda la partida como si
    # fueran de esta noche.
    await tracker.on_player_entry(player("Albert", eid=1, kills=5000))
    await tracker.on_player_entry(player("Albert", eid=1, kills=5030))
    await tick(tracker, 8, 4)

    [ended] = collector.of(BloodMoonEnded)
    assert ended.report.partial
    assert ended.report.scores[0].kills == 30


async def test_player_joining_mid_horde_only_scores_from_then(tracker, collector):
    await tracker.on_player_entry(player("Albert", eid=1, kills=300))
    await tick(tracker, 7, 20)
    await tick(tracker, 7, 22)

    await tracker.on_player_entry(player("Nil", eid=9, kills=1000))  # llega tarde
    await tracker.on_player_entry(player("Nil", eid=9, kills=1015))
    await tracker.on_player_entry(player("Albert", eid=1, kills=350))
    await tick(tracker, 8, 4)

    scores = {s.name: s.kills for s in collector.of(BloodMoonEnded)[0].report.scores}
    assert scores == {"Albert": 50, "Nil": 15}


async def test_player_leaving_mid_horde_keeps_their_score(tracker, collector):
    await tracker.on_player_entry(player("Albert", eid=1, kills=300))
    await tracker.on_player_entry(player("Marta", eid=2, kills=200))
    await tick(tracker, 7, 20)
    await tick(tracker, 7, 22)

    await tracker.on_player_entry(player("Marta", eid=2, kills=225))
    # Marta se desconecta: deja de aparecer en `lp`, pero sigue en el ranking.
    await tracker.on_player_entry(player("Albert", eid=1, kills=340))
    await tick(tracker, 8, 4)

    scores = {s.name: s.kills for s in collector.of(BloodMoonEnded)[0].report.scores}
    assert scores == {"Albert": 40, "Marta": 25}


async def test_horde_ends_even_if_the_clock_jumps(tracker):
    """Si el bot se queda sin telnet un buen rato, al volver la horda debe cerrarse igual."""
    await tick(tracker, 7, 22)
    assert tracker.state is State.ACTIVE

    await tick(tracker, 10, 12)  # tres días después
    assert tracker.state is State.IDLE


async def test_horde_does_not_start_on_a_normal_night(tracker, collector):
    await tick(tracker, 6, 23)
    assert tracker.state is State.IDLE
    assert not collector.of(BloodMoonStarted)


async def test_no_one_online_still_produces_a_clean_report(tracker, collector):
    """Registro vacío pero de confianza: nadie estaba conectado. Eso NO es un informe parcial.

    "No había nadie" ({}) y "no tengo ni idea" (None) son cosas distintas, y el código las
    distingue.
    """
    await tick(tracker, 7, 20)  # el bot ya estaba en marcha antes de las 22:00
    await tick(tracker, 7, 22)
    await tick(tracker, 8, 4)

    [ended] = collector.of(BloodMoonEnded)
    assert not ended.report.partial
    assert ended.report.scores == []


async def test_bloodmoon_range_widens_the_forecast_into_a_window(tracker, collector):
    await tracker.on_game_pref(GamePref("BloodMoonRange", "2"))
    await tick(tracker, 6, 9)

    [forecast] = collector.of(BloodMoonForecast)
    assert forecast.uncertain
    assert forecast.window == (5, 9)


async def test_frequency_zero_disables_everything(tracker, collector):
    await tracker.on_game_pref(GamePref("BloodMoonFrequency", "0"))
    await tick(tracker, 7, 22)

    assert tracker.state is State.IDLE
    assert collector.events == []
