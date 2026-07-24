from __future__ import annotations

import pytest

from sevendays_bot.domain.monitor import ServerMonitor
from sevendays_bot.telnet.events import ServerStatus

from .conftest import make_config


@pytest.fixture
def monitor(bus):
    m = ServerMonitor(bus, make_config())
    m.register()
    return m


def test_summary_before_any_status(monitor):
    """With no `Time:` line seen yet, the monitor says so instead of inventing numbers."""
    text = monitor._format()
    assert "aún sin datos" in text


async def test_summary_reports_the_latest_status(bus, monitor):
    await bus.publish(
        ServerStatus(
            players=1, zombies=1, fps=19.93, heap_mb=2829.9, heap_max_mb=2893.9, rss_mb=3989.8
        )
    )
    text = monitor._format()
    assert "3989.8 MB" in text  # RSS ≈ RAM en uso del proceso
    assert "19.9" in text  # FPS
    assert "2829.9 MB" in text and "2893.9 MB" in text  # heap usado / máximo
    assert "Jugadores: 1" in text and "Zombis: 1" in text


async def test_keeps_only_the_freshest_status(bus, monitor):
    await bus.publish(ServerStatus(players=1, zombies=1, rss_mb=3000.0))
    await bus.publish(ServerStatus(players=2, zombies=9, rss_mb=4200.0))
    text = monitor._format()
    assert "4200.0 MB" in text
    assert "Jugadores: 2" in text
    assert "3000.0 MB" not in text


async def test_missing_health_fields_render_as_dash(bus, monitor):
    """A version that drops FPS/RSS must not blow up the summary — it shows an em dash."""
    await bus.publish(ServerStatus(players=0, zombies=0))
    text = monitor._format()
    assert "—" in text
    assert "Jugadores: 0" in text


async def test_disabled_monitor_run_returns_immediately(bus):
    """MONITOR_ENABLED=false: run() logs and exits rather than looping forever."""
    m = ServerMonitor(bus, make_config(monitor_enabled=False))
    m.register()
    await m.run()  # would hang if it entered the sleep loop
