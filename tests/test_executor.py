"""The executor is the only thing that writes to the game server, so it's the only place a
malicious string can turn into a server command."""

from __future__ import annotations

from sevendays_bot.telnet.executor import SAY_MAX_LENGTH, sanitise_say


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
