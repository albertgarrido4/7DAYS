"""Teleport system: !sethome / !home / !back, warmup, cancellation, persistence.

No socket, no game. A fake server answers every `RequestPlayerList` with a scripted `lp` entry,
which is exactly how the real warmup sees the world: a position and a health value at t=0 and
another pair at t=5s.

The warmup is set to 0s in these tests — the wait itself is `asyncio.sleep`, there's nothing to
verify about it. What matters is what gets compared across it.
"""

from __future__ import annotations

import pytest

from sevendays_bot.bus import EventBus
from sevendays_bot.commands import PrivateMessage, RequestPlayerList, Say, TeleportPlayer
from sevendays_bot.domain.stats import PlayerRegistry
from sevendays_bot.domain.teleport import TeleportManager
from sevendays_bot.models import Position
from sevendays_bot.storage.db import Database
from sevendays_bot.telnet.events import ChatMessage, PlayerDied, PlayerListEntry

from .conftest import make_config, player

HOME = Position(100.0, 40.0, 200.0)
SPOT = Position(10.0, 40.0, 20.0)


class FakeServer:
    """Answers `lp` requests with scripted entries."""

    def __init__(self, bus: EventBus, registry: PlayerRegistry) -> None:
        self._bus = bus
        self._registry = registry
        self.script: list[PlayerListEntry] = []
        self.current: PlayerListEntry | None = None

    def online(self, entry: PlayerListEntry) -> None:
        self.current = entry
        self._registry.update(entry)

    async def on_request(self, _: RequestPlayerList) -> None:
        entry = self.script.pop(0) if self.script else self.current
        if entry is not None:
            self._registry.update(entry)
            await self._bus.publish(entry)


@pytest.fixture
async def db(tmp_path):
    database = await Database.connect(tmp_path / "test.db")
    yield database
    await database.close()


@pytest.fixture
def build(bus, db, collector):
    """Returns a factory so a test can tweak the config."""

    def _build(**config_overrides):
        # Warmup 0 by default: the wait itself is just `asyncio.sleep`, there's nothing to
        # verify about it, and a real 5s wait per test would make the suite crawl. The
        # countdown test overrides it.
        config_overrides.setdefault("teleport_warmup", 0)
        cfg = make_config(**config_overrides)
        registry = PlayerRegistry()
        bloodmoon = {"active": False}
        manager = TeleportManager(
            bus, cfg, db,
            registry=registry,
            is_bloodmoon_active=lambda: bloodmoon["active"],
        )
        manager.register()

        server = FakeServer(bus, registry)
        bus.subscribe(RequestPlayerList, server.on_request)
        collector.watch(PrivateMessage, Say, TeleportPlayer)
        return manager, server, bloodmoon

    return _build


async def chat(bus: EventBus, text: str, *, entry: PlayerListEntry) -> None:
    await bus.publish(
        ChatMessage(
            sender=entry.name,
            text=text,
            platform_id=entry.platform_id,
            entity_id=entry.entity_id,
        )
    )


def said(collector) -> str:
    """Todo lo que se le ha dicho al jugador (en privado), en minúsculas.

    Los tests comprueban el *contenido*, no las mayúsculas: reformular un mensaje no debería
    romper un test, pero cambiar lo que se le dice al jugador sí.
    """
    return " || ".join(m.text for m in collector.of(PrivateMessage)).casefold()


# ── !sethome ────────────────────────────────────────────────────────────────


async def test_sethome_persists_across_a_bot_restart(bus, db, build, collector):
    _, server, _ = build()
    albert = player("Albert", pos=SPOT)
    server.online(albert)

    await chat(bus, "!sethome", entry=albert)

    # Straight from disk, not from memory: teleport rule 4.
    assert await db.get_home(albert.key) == SPOT
    assert "casa guardada" in said(collector)


# ── !home ───────────────────────────────────────────────────────────────────


async def test_home_teleports_you_if_you_stand_still(bus, db, build, collector):
    manager, server, _ = build()
    albert = player("Albert", pos=SPOT)
    server.online(albert)
    await db.set_home(albert.key, albert.name, HOME)

    await chat(bus, "!home", entry=albert)
    await manager.drain()

    [teleport] = collector.of(TeleportPlayer)
    assert teleport.position == HOME
    assert teleport.target == str(albert.entity_id)
    assert "teletransportado" in said(collector)


async def test_home_is_cancelled_if_you_move(bus, db, build, collector):
    """La regla que hace que el warmup sirva de algo: no puedes huir de una horda con !home."""
    manager, server, _ = build()
    albert = player("Albert", pos=SPOT)
    server.online(albert)
    await db.set_home(albert.key, albert.name, HOME)

    server.script = [
        player("Albert", pos=SPOT),
        player("Albert", pos=Position(SPOT.x + 5, SPOT.y, SPOT.z)),  # se ha movido 5 bloques
    ]

    await chat(bus, "!home", entry=albert)
    await manager.drain()

    assert not collector.of(TeleportPlayer)
    assert "cancelado" in said(collector)


async def test_a_step_within_tolerance_does_not_cancel(bus, db, build, collector):
    """La posición de `lp` tiene ruido; medio bloque no puede cancelar un TP legítimo."""
    manager, server, _ = build()
    albert = player("Albert", pos=SPOT)
    server.online(albert)
    await db.set_home(albert.key, albert.name, HOME)

    server.script = [
        player("Albert", pos=SPOT),
        player("Albert", pos=Position(SPOT.x + 0.2, SPOT.y, SPOT.z)),
    ]

    await chat(bus, "!home", entry=albert)
    await manager.drain()

    assert len(collector.of(TeleportPlayer)) == 1


async def test_home_is_cancelled_if_you_take_damage(bus, db, build, collector):
    """No hay evento de daño en el telnet. Lo deducimos de la caída de `health` en `lp`."""
    manager, server, _ = build()
    albert = player("Albert", pos=SPOT, health=100)
    server.online(albert)
    await db.set_home(albert.key, albert.name, HOME)

    server.script = [
        player("Albert", pos=SPOT, health=100),
        player("Albert", pos=SPOT, health=61),  # un zombi le ha mordido
    ]

    await chat(bus, "!home", entry=albert)
    await manager.drain()

    assert not collector.of(TeleportPlayer)
    assert "cancelado" in said(collector)


async def test_health_regen_does_not_cancel(bus, db, build, collector):
    """Solo cuenta que la vida BAJE. Curarse mientras esperas no puede cancelar el TP."""
    manager, server, _ = build()
    albert = player("Albert", pos=SPOT, health=70)
    server.online(albert)
    await db.set_home(albert.key, albert.name, HOME)

    server.script = [
        player("Albert", pos=SPOT, health=70),
        player("Albert", pos=SPOT, health=85),
    ]

    await chat(bus, "!home", entry=albert)
    await manager.drain()

    assert len(collector.of(TeleportPlayer)) == 1


async def test_home_without_a_saved_home(bus, build, collector):
    manager, server, _ = build()
    albert = player("Albert", pos=SPOT)
    server.online(albert)

    await chat(bus, "!home", entry=albert)
    await manager.drain()

    assert not collector.of(TeleportPlayer)
    assert "no tienes casa" in said(collector)


async def test_unverifiable_position_cancels_rather_than_allows(bus, db, build, collector):
    """Si el parser no da posición no podemos comprobar si te has movido. En ese caso se
    cancela: un fallo del parser no puede convertirse en un TP gratis e invulnerable."""
    manager, server, _ = build()
    albert = player("Albert", pos=SPOT)
    server.online(albert)
    await db.set_home(albert.key, albert.name, HOME)

    server.script = [
        player("Albert", pos=SPOT),
        PlayerListEntry(
            entity_id=171, name="Albert", platform_id="Steam_171",
            zombie_kills=0, player_kills=0, deaths=0, position=None, health=100,
        ),
    ]

    await chat(bus, "!home", entry=albert)
    await manager.drain()

    assert not collector.of(TeleportPlayer)


async def test_the_warmup_counts_down_out_loud(bus, db, build, collector):
    """5... 4... 3... 2... 1... Teleporting. Un tick por segundo, privado al jugador."""
    manager, server, _ = build(teleport_warmup=3)
    albert = player("Albert", pos=SPOT)
    server.online(albert)
    await db.set_home(albert.key, albert.name, HOME)

    await chat(bus, "!home", entry=albert)
    await manager.drain()

    ticks = [m.text for m in collector.of(PrivateMessage)]
    assert "3..." in ticks
    assert "2..." in ticks
    assert "1..." in ticks
    assert ticks.index("3...") < ticks.index("2...") < ticks.index("1...")
    assert "Teleporting..." in ticks
    assert len(collector.of(TeleportPlayer)) == 1


async def test_teleport_feedback_is_private_not_global(bus, db, build, collector):
    """Nada de esto le importa al resto del server. Y un countdown de 5 ticks por teleport en
    el chat global sería insufrible."""
    manager, server, _ = build()
    albert = player("Albert", pos=SPOT)
    server.online(albert)
    await db.set_home(albert.key, albert.name, HOME)

    await chat(bus, "!home", entry=albert)
    await manager.drain()

    messages = collector.of(PrivateMessage)
    assert messages
    assert all(m.target == str(albert.entity_id) for m in messages)
    assert not collector.of(Say)  # ni un solo mensaje al chat global


# ── !back ───────────────────────────────────────────────────────────────────


async def test_death_position_comes_from_the_last_poll_before_dying(bus, db, build, collector):
    """`GMSG: Player 'X' died` no trae coordenadas. La única fuente es la última posición
    vista en `lp`, que es justo lo que la Regla 5 pide cachear."""
    manager, server, _ = build()
    albert = player("Albert", pos=Position(-300.0, 55.0, 812.0))
    server.online(albert)

    await bus.publish(PlayerDied(name="Albert"))

    assert await db.get_death(albert.key) == Position(-300.0, 55.0, 812.0)

    await chat(bus, "!back", entry=albert)
    await manager.drain()

    [teleport] = collector.of(TeleportPlayer)
    assert teleport.position == Position(-300.0, 55.0, 812.0)


async def test_back_without_a_death(bus, build, collector):
    manager, server, _ = build()
    albert = player("Albert", pos=SPOT)
    server.online(albert)

    await chat(bus, "!back", entry=albert)
    await manager.drain()

    assert not collector.of(TeleportPlayer)
    assert "no hay posición de muerte" in said(collector)


async def test_death_of_an_unknown_player_is_ignored(bus, db, build):
    build()
    await bus.publish(PlayerDied(name="Fantasma"))
    assert await db.get_death("Steam_171") is None


# ── validaciones ────────────────────────────────────────────────────────────


async def test_command_from_a_player_not_in_lp_is_ignored(bus, build, collector):
    """Regla 3: si no está en `lp` (offline, no cargado), el comando se ignora en silencio."""
    manager, _, _ = build()  # nadie online: el registry está vacío

    ghost = player("Fantasma", eid=999)
    await chat(bus, "!home", entry=ghost)
    await manager.drain()

    assert collector.events == []


async def test_chat_that_is_not_a_command_is_ignored(bus, build, collector):
    manager, server, _ = build()
    albert = player("Albert", pos=SPOT)
    server.online(albert)

    await chat(bus, "hola, alguien tiene hormigón?", entry=albert)
    await manager.drain()

    assert collector.events == []


async def test_the_bots_own_say_echo_is_not_treated_as_a_command(bus, build, collector):
    """El server devuelve nuestros propios `say` como líneas de chat. Si no filtrásemos, el bot
    se respondería a sí mismo."""
    manager, server, _ = build()
    albert = player("Albert", pos=SPOT)
    server.online(albert)

    await bus.publish(
        ChatMessage(sender="Server", text="!home", platform_id="Server", entity_id=-1)
    )
    await manager.drain()

    assert collector.events == []


async def test_home_can_be_blocked_during_the_bloodmoon(bus, db, build, collector):
    manager, server, bloodmoon = build(teleport_block_home_in_bloodmoon=True)
    albert = player("Albert", pos=SPOT)
    server.online(albert)
    await db.set_home(albert.key, albert.name, HOME)
    bloodmoon["active"] = True

    await chat(bus, "!home", entry=albert)
    await manager.drain()

    assert not collector.of(TeleportPlayer)
    assert "blood moon" in said(collector)


async def test_home_is_allowed_during_the_bloodmoon_by_default(bus, db, build, collector):
    manager, server, bloodmoon = build()
    albert = player("Albert", pos=SPOT)
    server.online(albert)
    await db.set_home(albert.key, albert.name, HOME)
    bloodmoon["active"] = True

    await chat(bus, "!home", entry=albert)
    await manager.drain()

    assert len(collector.of(TeleportPlayer)) == 1
