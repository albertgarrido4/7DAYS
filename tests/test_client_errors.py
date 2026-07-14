"""The bot fires commands into the socket and never waits for a reply — this protocol has no
request/response correlation. So a command the server flat-out refuses used to produce nothing
at all: no error, no warning, no clue. An entire apocalypse "spawned" 120 zombies that the
server was quietly throwing away.

Now anything that looks like a console complaint is surfaced at WARNING.
"""

from __future__ import annotations

import logging

import pytest

from sevendays_bot.bus import EventBus
from sevendays_bot.telnet.client import TelnetClient

from .conftest import make_config


@pytest.fixture
def client():
    return TelnetClient(make_config(), EventBus())


@pytest.mark.parametrize(
    "line",
    [
        "Usage: spawnentityat <entityidx> <x> <y> <z>",
        "Unknown command 'spawnentityat'",
        "Invalid argument: -2052",
        "Could not find entity with index 999",
        # El que nos costó una horda entera.
        "entity class name '96' unknown or not allowed to be instantiated",
    ],
)
async def test_a_rejected_command_is_surfaced(client, caplog, line):
    with caplog.at_level(logging.WARNING):
        await client._handle_line(line)

    assert "rechazó un comando" in caplog.text
    assert line in caplog.text


@pytest.mark.parametrize(
    "line",
    [
        "2026-07-13T16:33:59 30121.816 INF Time: 501.30m FPS: 19.93 Ply: 1 Zom: 1",
        "Day 39, 11:49",
        "GamePref.BloodMoonFrequency = 7",
        "2026-07-13T16:33:59 30121.816 WRN Something the physics engine is unhappy about",
    ],
)
async def test_normal_traffic_is_not_flagged(client, caplog, line):
    """El stream está lleno de ruido WRN/ERR del motor que no tiene nada que ver con nosotros.
    Si lo marcásemos todo, la señal real se ahogaría y esto no serviría de nada."""
    with caplog.at_level(logging.WARNING):
        await client._handle_line(line)

    assert "rechazó un comando" not in caplog.text
