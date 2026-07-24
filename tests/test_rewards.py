"""Recompensas de objetos al top-3 de cada Blood Moon.

Sin red: un `FakeServer` responde al `lp` forzado publicando los jugadores "online", y se
asertan los `GiveItem` que salen al bus. El `give` real cae en las manos del executor (que sí
tiene su propio test).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from sevendays_bot.commands import GiveItem, PrivateMessage, RequestPlayerList, Say
from sevendays_bot.domain import rewards as rewards_module
from sevendays_bot.domain.events import BloodMoonEnded, KillMilestone
from sevendays_bot.domain.rewards import MILESTONE_REWARD, RewardManager
from sevendays_bot.domain.stats import HordeReport, PlayerScore
from sevendays_bot.storage.db import Database
from sevendays_bot.telnet.events import PlayerJoined

from .conftest import make_config, player

START = datetime(2026, 7, 18, 22, 0, tzinfo=UTC)
END = datetime(2026, 7, 19, 4, 0, tzinfo=UTC)


def report(scores: list[PlayerScore], *, partial: bool = False, day: int = 21) -> HordeReport:
    return HordeReport(day=day, started_at=START, ended_at=END, scores=scores, partial=partial)


def score(name: str, key: str, kills: int, deaths: int = 0) -> PlayerScore:
    return PlayerScore(key=key, name=name, kills=kills, deaths=deaths)


class FakeServer:
    """Answers a forced `lp` (RequestPlayerList) by publishing whoever is 'online' right now."""

    def __init__(self, bus) -> None:
        self._bus = bus
        self.online: list = []

    async def on_request(self, _: RequestPlayerList) -> None:
        for entry in self.online:
            await self._bus.publish(entry)


@pytest.fixture
async def db(tmp_path):
    database = await Database.connect(tmp_path / "rewards.db")
    yield database
    await database.close()


@pytest.fixture
def build(bus, db, collector, monkeypatch):
    def _build(**overrides):
        # Both waits are fixed sleeps; the real values would make the suite crawl and prove
        # nothing. What matters is what gets sent, not how long we nap between sends.
        monkeypatch.setattr(rewards_module, "PLAYER_LIST_WINDOW", 0.01)
        monkeypatch.setattr(rewards_module, "GIVE_INTERVAL", 0.0)
        manager = RewardManager(bus, make_config(**overrides), db)
        manager.register()
        server = FakeServer(bus)
        bus.subscribe(RequestPlayerList, server.on_request)
        collector.watch(GiveItem, Say, PrivateMessage)
        return manager, server

    return _build


def by_target(collector) -> dict[str, list[tuple[str, int, int | None]]]:
    out: dict[str, list[tuple[str, int, int | None]]] = {}
    for g in collector.of(GiveItem):
        out.setdefault(g.target, []).append((g.item, g.count, g.quality))
    return out


# ── reparto al terminar la horda ──────────────────────────────────────────────


async def test_top3_online_get_their_rank_rewards(bus, db, build, collector):
    manager, server = build()
    a, m, n = player("Albert", eid=1), player("Marta", eid=2), player("Nil", eid=3)
    server.online = [a, m, n]

    await bus.publish(
        BloodMoonEnded(
            report=report([
                score("Albert", a.key, 100),
                score("Marta", m.key, 80),
                score("Nil", n.key, 60),
            ])
        )
    )
    await manager.drain()

    gifts = by_target(collector)
    # 1º Albert (eid 1): 20 granadas nucleares + 5 cajas de 7.62
    assert ("thrownGrenadeNukeAdmin", 20, None) in gifts["1"]
    assert ("ammoBundle762mmBulletBall", 5, None) in gifts["1"]
    # 2º Marta: cohetes Frag + cohetes HE
    assert ("ammoRocketFrag", 20, None) in gifts["2"]
    assert ("ammoRocketHE", 20, None) in gifts["2"]
    # 3º Nil: caja de comida T4 + Mega Crush
    assert ("questRewardT4FoodBundle", 1, None) in gifts["3"]
    assert ("drinkCanMegaCrush", 10, None) in gifts["3"]
    # y se anuncia el podio, con el aviso de que el loot cae al suelo
    announcement = " ".join(s.text for s in collector.of(Say))
    assert "[PREMIOS]" in announcement
    assert "a vuestros pies" in announcement


async def test_players_with_no_kills_get_nothing(bus, db, build, collector):
    manager, server = build()
    a, z = player("Albert", eid=1), player("Zzz", eid=9)
    server.online = [a, z]

    await bus.publish(
        BloodMoonEnded(report=report([score("Albert", a.key, 50), score("Zzz", z.key, 0)]))
    )
    await manager.drain()

    assert {g.target for g in collector.of(GiveItem)} == {"1"}


async def test_only_the_top_three_are_rewarded(bus, db, build, collector):
    manager, server = build()
    ps = [player(f"P{i}", eid=i) for i in range(1, 6)]
    server.online = ps

    await bus.publish(
        BloodMoonEnded(
            report=report([score(f"P{i}", ps[i - 1].key, 100 - i) for i in range(1, 6)])
        )
    )
    await manager.drain()

    assert {g.target for g in collector.of(GiveItem)} == {"1", "2", "3"}  # P4/P5 nada


async def test_partial_report_pays_nobody(bus, db, build, collector):
    """El bot arrancó a mitad de horda: los kills no son fiables, así que no se premia."""
    manager, server = build()
    a = player("Albert", eid=1)
    server.online = [a]

    await bus.publish(
        BloodMoonEnded(report=report([score("Albert", a.key, 100)], partial=True))
    )
    await manager.drain()

    assert not collector.of(GiveItem)


async def test_disabled_does_nothing(bus, db, build, collector):
    manager, server = build(rewards_enabled=False)
    a = player("Albert", eid=1)
    server.online = [a]

    await bus.publish(BloodMoonEnded(report=report([score("Albert", a.key, 100)])))
    await manager.drain()

    assert not collector.events


async def test_horde_end_does_not_block_the_caller(bus, db, build, collector, monkeypatch):
    """El reparto espera un `lp` fresco, y el lector del telnet es quien lo entrega. Si el
    handler no soltara el stack, bloquearía la respuesta que espera — el bug del !dron."""
    manager, server = build()
    monkeypatch.setattr(rewards_module, "PLAYER_LIST_WINDOW", 0.3)
    a = player("Albert", eid=1)
    server.online = [a]

    t0 = asyncio.get_running_loop().time()
    await bus.publish(BloodMoonEnded(report=report([score("Albert", a.key, 100)])))
    elapsed = asyncio.get_running_loop().time() - t0

    assert elapsed < 0.1, "on_horde_ended ha bloqueado al lector esperando el lp"
    await manager.drain()
    assert collector.of(GiveItem)


# ── jugador offline → guardar y entregar al reconectar ────────────────────────


async def test_offline_winner_is_saved_then_delivered_on_join(bus, db, build, collector):
    manager, server = build()
    albert, marta = player("Albert", eid=1), player("Marta", eid=2)
    # Marta quedó 2ª pero está desconectada al terminar la horda.
    server.online = [albert]

    await bus.publish(
        BloodMoonEnded(
            report=report([score("Albert", albert.key, 100), score("Marta", marta.key, 80)])
        )
    )
    await manager.drain()

    # Albert (online) cobra; Marta todavía no.
    assert {g.target for g in collector.of(GiveItem)} == {"1"}
    pending = await db.get_pending_rewards(marta.key)
    assert any(p.item == "ammoRocketFrag" for p in pending)  # premio del 2º puesto

    # Marta reconecta con un entity id NUEVO pero la misma pltfmid (que es lo estable): los
    # premios se resuelven contra el lp fresco, no contra el id viejo.
    marta_back = player("Marta", eid=77, pltfmid=marta.platform_id)
    server.online = [albert, marta_back]
    await bus.publish(PlayerJoined(name="Marta"))
    await manager.drain()

    marta_gifts = [g for g in collector.of(GiveItem) if g.target == "77"]
    assert any(g.item == "ammoRocketFrag" for g in marta_gifts)
    assert await db.get_pending_rewards(marta.key) == []  # ya no hay pendientes
    assert any("premios" in m.text.lower() for m in collector.of(PrivateMessage))


async def test_join_with_no_pending_rewards_is_a_noop(bus, db, build, collector):
    manager, server = build()
    albert = player("Albert", eid=1)
    server.online = [albert]

    await bus.publish(PlayerJoined(name="Albert"))
    await manager.drain()

    assert not collector.of(GiveItem)


async def test_pending_rewards_survive_and_are_keyed_by_platform_id(bus, db, build, collector):
    """La clave del premio es el pltfmid (estable), no el entity id (cambia entre sesiones)."""
    manager, server = build()
    server.online = []  # nadie online al cerrar

    await bus.publish(BloodMoonEnded(report=report([score("Marta", "Steam_ABC", 100)])))
    await manager.drain()

    assert not collector.of(GiveItem)
    assert await db.get_pending_rewards("Steam_ABC")


# ── premio por hito de kills ──────────────────────────────────────────────────


async def test_kill_milestone_gives_the_milestone_reward(bus, db, build, collector):
    manager, server = build()
    albert = player("Albert", eid=1)
    server.online = [albert]

    await bus.publish(KillMilestone(name="Albert", kills=7000))
    await manager.drain()

    gifts = [(g.item, g.count) for g in collector.of(GiveItem) if g.target == "1"]
    for item in MILESTONE_REWARD:
        assert (item.item, item.count) in gifts
    # aviso privado al jugador, no spam global
    assert any("hito" in m.text.lower() for m in collector.of(PrivateMessage))
    assert not collector.of(Say)


async def test_kill_milestone_of_an_unresolvable_player_gives_nothing(bus, db, build, collector):
    """El hito se cruza matando un zombi (está online), pero si justo no aparece en el lp no hay
    dónde soltar el loot: se omite (el módulo de stats ya anuncia el hito por su cuenta)."""
    manager, server = build()
    server.online = []  # no está en el lp

    await bus.publish(KillMilestone(name="Fantasma", kills=5000))
    await manager.drain()

    assert not collector.of(GiveItem)


async def test_milestone_rewards_are_not_persisted(bus, db, build, collector):
    """A diferencia del premio de horda, el de hito no se guarda: se gana en directo."""
    manager, server = build()
    server.online = []

    await bus.publish(KillMilestone(name="Fantasma", kills=5000))
    await manager.drain()

    assert await db.get_pending_rewards("Steam_999") == []
