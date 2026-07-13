from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from sevendays_bot.domain.events import ServerRestartWarning
from sevendays_bot.domain.restart import RestartAnnouncer

from .conftest import make_config

MADRID = ZoneInfo("Europe/Madrid")


@pytest.fixture
def announcer(bus, collector):
    collector.watch(ServerRestartWarning)
    return RestartAnnouncer(bus, make_config())


def at(hour: int, minute: int, day: int = 13) -> datetime:
    return datetime(2026, 7, day, hour, minute, tzinfo=MADRID)


def test_next_restart_is_today_if_it_hasnt_happened_yet(announcer):
    assert announcer.next_restart(at(7, 30)) == at(9, 0)


def test_next_restart_rolls_over_to_tomorrow(announcer):
    assert announcer.next_restart(at(9, 30)) == at(9, 0, day=14)


async def test_warnings_fire_once_each_as_the_hour_approaches(announcer, collector):
    for hour, minute in [(8, 25), (8, 31), (8, 35), (8, 46), (8, 50), (8, 56), (8, 59), (9, 0)]:
        await announcer._check(at(hour, minute))

    assert [w.minutes_left for w in collector.of(ServerRestartWarning)] == [30, 15, 5, 1]


async def test_the_same_warning_is_not_repeated_on_every_tick(announcer, collector):
    """El bucle comprueba cada 20 segundos; sin control de idempotencia, spamearía el canal."""
    for minute in range(31, 40):
        await announcer._check(at(8, minute))

    assert len(collector.of(ServerRestartWarning)) == 1


async def test_warnings_fire_again_the_next_day(announcer, collector):
    await announcer._check(at(8, 35))
    await announcer._check(at(9, 5))  # el reinicio ya pasó: ahora apunta a mañana
    await announcer._check(at(8, 35, day=14))

    warnings = collector.of(ServerRestartWarning)
    assert len(warnings) == 2
    assert warnings[0].restart_at.date() != warnings[1].restart_at.date()
