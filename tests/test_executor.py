"""The executor is the only thing that writes to the game server, so it's the only place a
malicious string can turn into a server command."""

from __future__ import annotations

import pytest

from sevendays_bot.bus import EventBus
from sevendays_bot.commands import PrivateMessage, Say, SpawnZombie
from sevendays_bot.models import Position
from sevendays_bot.telnet.executor import SAY_MAX_LENGTH, colourise, sanitise_say

from .conftest import make_config


class FakeClient:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, command: str) -> None:
        self.sent.append(command)


@pytest.fixture
def executor():
    from sevendays_bot.telnet.executor import TelnetExecutor

    def _build(**overrides):
        bus = EventBus()
        client = FakeClient()
        ex = TelnetExecutor(client, bus, make_config(dry_run=False, **overrides))
        ex.register()
        return bus, client

    return _build


# ── colores ─────────────────────────────────────────────────────────────────


def test_colourise_wraps_in_7dtd_rich_text_tags():
    assert colourise("hola", "FF0000") == "[FF0000]hola[-]"


def test_colourise_without_a_colour_leaves_the_text_alone():
    assert colourise("hola", None) == "hola"


async def test_say_goes_out_coloured(executor):
    bus, client = executor()
    await bus.publish(Say(text="La horda ha empezado", color="FF0000"))
    assert client.sent == ['say "[FF0000]La horda ha empezado[-]"']


# ── mensajes privados ───────────────────────────────────────────────────────


async def test_private_message_uses_sayplayer(executor):
    """`sayplayer <playername|entityid> <message>` — confirmado contra el server real."""
    bus, client = executor()
    await bus.publish(
        PrivateMessage(target="171", player_name="Albert", text="3...", color="00FF00")
    )
    assert client.sent == ['sayplayer 171 "[00FF00]3...[-]"']


async def test_private_message_targets_the_entity_id_never_the_name(executor):
    """`sayplayer` acepta nombre o entity id. Usamos SIEMPRE el id: un nombre con espacios
    partiría el argumento y el mensaje se interpretaría como comandos sueltos."""
    bus, client = executor()
    await bus.publish(
        PrivateMessage(target="171", player_name="El Tio Albert", text="hola")
    )
    assert client.sent == ['sayplayer 171 "hola"']


async def test_private_message_falls_back_to_global_say_when_unavailable(executor):
    """Si el servidor no tiene comando de privados, nadie debe quedarse sin su feedback: se
    manda por el chat global, dirigiéndose al jugador por su nombre."""
    bus, client = executor(private_messages_enabled=False)
    await bus.publish(
        PrivateMessage(target="171", player_name="Albert", text="3...", color="00FF00")
    )
    assert client.sent == ['say "[00FF00]Albert: 3...[-]"']


async def test_a_custom_private_message_command_template_is_honoured(executor):
    bus, client = executor(private_message_command="whisper {target} {text}")
    await bus.publish(PrivateMessage(target="171", player_name="Albert", text="hola"))
    assert client.sent == ["whisper 171 hola"]


def test_a_quote_in_a_player_name_cannot_break_out_of_the_say_argument():
    """`say "..."` — a double quote would close the argument and the rest of the line would be
    read by the console as further commands. Players choose their own names."""
    evil = 'Albert" ; ban 76561198000000001 ; say "'
    assert '"' not in sanitise_say(evil)


def test_newlines_cannot_inject_a_second_command():
    assert "\n" not in sanitise_say("hola\nkick Albert")
    assert "\r" not in sanitise_say("hola\rkick Albert")


def test_long_messages_are_truncated():
    assert len(sanitise_say("x" * 500)) == SAY_MAX_LENGTH


def test_normal_text_is_left_alone():
    assert sanitise_say("[BLOOD MOON] Faltan 2 dias") == "[BLOOD MOON] Faltan 2 dias"


# ── spawns ──────────────────────────────────────────────────────────────────


async def test_spawn_sends_the_class_name_not_the_index(executor):
    """La ayuda dice `spawnentityat <entityidx> ...`, pero la implementación quiere el NOMBRE.
    Mandarle el número te devuelve:
        entity class name '96' unknown or not allowed to be instantiated
    """
    bus, client = executor()
    await bus.publish(
        SpawnZombie(position=Position(-50.4, 41.2, 75.9), index=124, name="zombieBurntRadiated")
    )
    assert client.sent == ["spawnentityat zombieBurntRadiated -50 41 76"]


async def test_a_non_zombie_is_never_sent(executor):
    """El comando recibe un número, así que el nombre es lo ÚNICO que separa un zombi de un
    trader apareciendo en la base de alguien. Si no dice zombie, no sale del bot."""
    bus, client = executor()
    await bus.publish(
        SpawnZombie(position=Position(0, 0, 0), index=210, name="traderJoel")
    )
    assert client.sent == []
