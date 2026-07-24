"""`!vendedor` (forward to the next 06:00) and `!atrasar` (back to yesterday 06:00).

The interesting part isn't the jump — it's when each jump must be REFUSED. Time is shared by
everyone on the server, and the two commands have mirror-image guards around the horde:
!vendedor must never skip one, !atrasar exists only to postpone one.
"""

from __future__ import annotations

import pytest

from sevendays_bot.commands import PrivateMessage, Say, SetGameTime
from sevendays_bot.domain.stats import PlayerRegistry
from sevendays_bot.domain.timeskip import TimeSkipManager
from sevendays_bot.telnet.events import ChatMessage, GameTime

from .conftest import make_config, player


@pytest.fixture
def build(bus, collector):
    def _build(**overrides):
        registry = PlayerRegistry()
        world = {"bloodmoon": False, "horde_days": set()}
        manager = TimeSkipManager(
            bus,
            make_config(**overrides),
            registry=registry,
            is_bloodmoon_active=lambda: world["bloodmoon"],
            is_horde_day=lambda day: day in world["horde_days"],
        )
        manager.register()
        collector.watch(SetGameTime, Say, PrivateMessage)
        return manager, registry, world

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


def told(collector) -> str:
    return " || ".join(m.text for m in collector.of(PrivateMessage)).casefold()


# ── !vendedor ───────────────────────────────────────────────────────────────


async def test_vendedor_jumps_to_next_day_six_am(bus, build, collector):
    """El caso del enunciado: dia 299 17:55 → settime 300 6 0."""
    _, registry, _ = build()
    albert = player("Albert")
    registry.update(albert)
    await bus.publish(GameTime(day=299, hour=17, minute=55))

    await chat(bus, "!vendedor", entry=albert)

    assert collector.of(SetGameTime) == [SetGameTime(day=300, hour=6, minute=0)]
    # Y se anuncia a TODOS: el sol pegando un salto sin explicación asusta.
    [say] = collector.of(Say)
    assert "Albert" in say.text
    assert "dia 300" in say.text


async def test_vendedor_before_dawn_jumps_to_todays_reset(bus, build, collector):
    """A las 00:30 el reset de HOY (06:00) aún no ha pasado. Saltar a mañana quemaría un día
    entero de partida para nada."""
    _, registry, _ = build()
    albert = player("Albert")
    registry.update(albert)
    await bus.publish(GameTime(day=300, hour=0, minute=30))

    await chat(bus, "!vendedor", entry=albert)

    assert collector.of(SetGameTime) == [SetGameTime(day=300, hour=6, minute=0)]


async def test_vendedor_refused_during_the_bloodmoon(bus, build, collector):
    _, registry, world = build()
    albert = player("Albert")
    registry.update(albert)
    await bus.publish(GameTime(day=301, hour=23, minute=0))
    world["bloodmoon"] = True

    await chat(bus, "!vendedor", entry=albert)

    assert not collector.of(SetGameTime)
    assert "durante la horda" in told(collector)


async def test_vendedor_refused_on_a_horde_day(bus, build, collector):
    """Saltar del 301 12:00 al 302 06:00 se come la noche de horda del 301. Sería la forma
    perfecta de esquivar el apocalipsis (para eso está !atrasar, que al menos avergüenza)."""
    _, registry, world = build()
    albert = player("Albert")
    registry.update(albert)
    world["horde_days"] = {301}
    await bus.publish(GameTime(day=301, hour=12, minute=0))

    await chat(bus, "!vendedor", entry=albert)

    assert not collector.of(SetGameTime)
    assert "dia de horda" in told(collector)


async def test_vendedor_allowed_before_dawn_even_on_a_horde_day(bus, build, collector):
    """Día 301 a las 05:00: el salto es al MISMO día 06:00, la horda de esta noche sigue
    viniendo. No hay nada que esquivar, así que no hay nada que bloquear."""
    _, registry, world = build()
    albert = player("Albert")
    registry.update(albert)
    world["horde_days"] = {301}
    await bus.publish(GameTime(day=301, hour=5, minute=0))

    await chat(bus, "!vendedor", entry=albert)

    assert collector.of(SetGameTime) == [SetGameTime(day=301, hour=6, minute=0)]


# ── !atrasar ────────────────────────────────────────────────────────────────


async def test_atrasar_goes_back_to_yesterday_and_shames_the_coward(bus, build, collector):
    """Día 301 (horda) 17:00 → settime 300 6 0, y el server entero se entera de quién fue."""
    _, registry, world = build()
    albert = player("Albert")
    registry.update(albert)
    world["horde_days"] = {301}
    await bus.publish(GameTime(day=301, hour=17, minute=0))

    await chat(bus, "!atrasar", entry=albert)

    assert collector.of(SetGameTime) == [SetGameTime(day=300, hour=6, minute=0)]
    [say] = collector.of(Say)
    assert "Albert" in say.text
    assert "cagon" in say.text
    assert "dia 300" in say.text


async def test_atrasar_only_works_on_horde_days(bus, build, collector):
    """Su único propósito es posponer la horda de esta noche. Un día normal no hay nada que
    posponer — y sin este bloqueo sería una máquina de rebobinar la partida."""
    _, registry, world = build()
    albert = player("Albert")
    registry.update(albert)
    world["horde_days"] = {301}
    await bus.publish(GameTime(day=300, hour=12, minute=0))

    await chat(bus, "!atrasar", entry=albert)

    assert not collector.of(SetGameTime)
    assert "no toca apocalipsis" in told(collector)


async def test_atrasar_refused_once_the_horde_has_started(bus, build, collector):
    """A las 22:01 ya no hay marcha atrás: no se rebobina para salir de una pelea."""
    _, registry, world = build()
    albert = player("Albert")
    registry.update(albert)
    world["horde_days"] = {301}
    world["bloodmoon"] = True
    await bus.publish(GameTime(day=301, hour=23, minute=0))

    await chat(bus, "!atrasar", entry=albert)

    assert not collector.of(SetGameTime)
    assert "ya ha empezado" in told(collector)


async def test_atrasar_cannot_go_before_day_one(bus, build, collector):
    _, registry, world = build()
    albert = player("Albert")
    registry.update(albert)
    world["horde_days"] = {1}
    await bus.publish(GameTime(day=1, hour=12, minute=0))

    await chat(bus, "!atrasar", entry=albert)

    assert not collector.of(SetGameTime)


# ── compartido ──────────────────────────────────────────────────────────────


async def test_without_a_clock_reading_it_says_so(bus, build, collector):
    """El bot acaba de arrancar y aún no ha llegado ningún `gt`: no sabemos ni el día. Antes
    un 'no lo sé' honesto que un settime a ciegas."""
    _, registry, _ = build()
    albert = player("Albert")
    registry.update(albert)

    await chat(bus, "!vendedor", entry=albert)

    assert not collector.of(SetGameTime)
    assert "no se la hora" in told(collector)


async def test_a_player_not_in_lp_is_ignored(bus, build, collector):
    build()  # registry vacío
    await bus.publish(GameTime(day=299, hour=12, minute=0))

    await chat(bus, "!atrasar", entry=player("Fantasma", eid=99))

    assert not collector.events


async def test_the_bots_own_echo_is_ignored(bus, build, collector):
    _, registry, _ = build()
    registry.update(player("Albert"))
    await bus.publish(GameTime(day=299, hour=12, minute=0))

    await bus.publish(
        ChatMessage(sender="Server", text="!vendedor", platform_id="Server", entity_id=-1)
    )

    assert not collector.of(SetGameTime)


async def test_can_be_switched_off(bus, build, collector):
    _, registry, _ = build(timeskip_enabled=False)
    albert = player("Albert")
    registry.update(albert)
    await bus.publish(GameTime(day=299, hour=12, minute=0))

    await chat(bus, "!vendedor", entry=albert)

    assert not collector.events
