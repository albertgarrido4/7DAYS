from __future__ import annotations

import pytest

from sevendays_bot.commands import Say
from sevendays_bot.game.welcome import WELCOME_MESSAGES, WelcomeAnnouncer
from sevendays_bot.telnet.events import PlayerJoined

from .conftest import make_config


@pytest.fixture
def welcome(bus, collector):
    def _build(**overrides):
        # No delay in tests: the wait is just `asyncio.sleep`, there's nothing to assert about it.
        overrides.setdefault("welcome_delay", 0)
        announcer = WelcomeAnnouncer(bus, make_config(**overrides))
        announcer.register()
        collector.watch(Say)
        return announcer

    return _build


async def test_greets_the_player_by_name(bus, welcome, collector):
    announcer = welcome()

    await bus.publish(PlayerJoined(name="superfly"))
    await announcer.drain()

    [message] = collector.of(Say)
    assert "superfly" in message.text


async def test_the_greeting_is_coloured(bus, welcome, collector):
    announcer = welcome(color_info="00FF00")

    await bus.publish(PlayerJoined(name="superfly"))
    await announcer.drain()

    assert collector.of(Say)[0].color == "00FF00"


async def test_the_message_varies(bus, welcome, collector):
    """Si siempre saludara igual, no haría falta una lista."""
    announcer = welcome()

    for i in range(30):
        await bus.publish(PlayerJoined(name=f"player{i}"))
    await announcer.drain()

    templates = {m.text.replace(f"player{i}", "{name}") for i, m in enumerate(collector.of(Say))}
    assert len(templates) > 1


def test_the_same_message_is_never_repeated_twice_in_a_row():
    """`random.choice` a secas repite tarde o temprano, y dos saludos idénticos seguidos son
    justo lo que hace que un bot parezca roto."""
    announcer = WelcomeAnnouncer(None, make_config())  # type: ignore[arg-type]

    picks = [announcer.pick() for _ in range(200)]
    assert not any(a == b for a, b in zip(picks, picks[1:], strict=False))


def test_every_message_has_a_name_placeholder():
    """Un mensaje sin {name} saldría sin saludar a nadie y nadie se daría cuenta hasta verlo."""
    for message in WELCOME_MESSAGES:
        assert "{name}" in message
        assert message.format(name="superfly")  # no explota con otros placeholders sueltos


async def test_can_be_switched_off(bus, welcome, collector):
    announcer = welcome(welcome_enabled=False)

    await bus.publish(PlayerJoined(name="superfly"))
    await announcer.drain()

    assert not collector.of(Say)
