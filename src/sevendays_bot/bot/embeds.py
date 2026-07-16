"""The one and only place where Discord embeds are built.

Keeping this pure (report → Embed, no I/O) means the report layout can be eyeballed from a
test or the replay tool without a Discord connection.
"""

from __future__ import annotations

from datetime import timedelta

import discord

from ..domain.events import (
    BloodMoonEnded,
    BloodMoonForecast,
    BloodMoonImminent,
    BloodMoonStarted,
    BloodMoonTonight,
    ServerRestartWarning,
)
from ..domain.stats import HordeReport

ORANGE = 0xE67E22
BLOOD_RED = 0xC0392B
GREEN = 0x2ECC71
GREY = 0x95A5A6
BLUE = 0x3498DB
PURPLE = 0x8E44AD

MEDALS = ["🥇", "🥈", "🥉"]
MAX_RANKED = 15


def _format_duration(delta: timedelta) -> str:
    total = int(delta.total_seconds())
    hours, rest = divmod(total, 3600)
    minutes = rest // 60
    if hours:
        return f"{hours}h {minutes}min"
    return f"{minutes}min"


def _days(count: int) -> str:
    return f"{count} día" if count == 1 else f"{count} días"


def forecast(event: BloodMoonForecast) -> discord.Embed:
    if event.is_apocalypse:
        embed = discord.Embed(
            title=f"☠️ APOCALIPSIS en {_days(event.days_until)}",
            description=(
                f"La horda del **día {event.horde_day}** será un apocalipsis: "
                f"zombis extra sin parar, de 22:00 a 04:00. "
                f"Id reforzando la base y cargando munición."
            ),
            color=PURPLE,
        )
    else:
        embed = discord.Embed(
            title=f"🌕 Blood Moon en {_days(event.days_until)}",
            description=(
                f"La horda del **día {event.horde_day}** se acerca. "
                f"Id preparando defensas, munición y bloques."
            ),
            color=ORANGE,
        )
        if event.days_until_apocalypse and event.apocalypse_day:
            embed.add_field(
                name="☠️ Próximo apocalipsis",
                value=(
                    f"En **{_days(event.days_until_apocalypse)}** "
                    f"(día {event.apocalypse_day})."
                ),
                inline=False,
            )

    if event.uncertain and event.window:
        low, high = event.window
        embed.add_field(
            name="⚠️ Día no exacto",
            value=(
                f"El servidor tiene `BloodMoonRange` activado: la horda puede caer "
                f"entre el **día {low}** y el **día {high}**."
            ),
            inline=False,
        )
    return embed


def tonight(event: BloodMoonTonight) -> discord.Embed:
    if event.is_apocalypse:
        embed = discord.Embed(
            title="☠️ Esta noche: APOCALIPSIS",
            description=(
                f"Día **{event.horde_day}**. De **22:00** a **04:00**, zombis extra "
                f"sin parar. Esta no es una horda cualquiera."
            ),
            color=PURPLE,
        )
    else:
        embed = discord.Embed(
            title="🩸 Esta noche hay Blood Moon",
            description=(
                f"Día **{event.horde_day}**. La horda entra a las **22:00** "
                f"y termina a las **04:00**."
            ),
            color=ORANGE,
        )
    if event.uncertain:
        embed.set_footer(text="El día exacto no es predecible (BloodMoonRange > 0).")
    return embed


def imminent(event: BloodMoonImminent) -> discord.Embed:
    return discord.Embed(
        title="⏰ La horda entra en 1 hora de juego",
        description=(
            f"Unos **{event.real_minutes_left:.0f} minutos reales**. "
            f"Última oportunidad para volver a la base."
        ),
        color=BLOOD_RED,
    )


def started(event: BloodMoonStarted) -> discord.Embed:
    if event.is_apocalypse:
        embed = discord.Embed(
            title="☠️🧟 ¡EL APOCALIPSIS HA EMPEZADO!",
            description=(
                f"Día **{event.horde_day}**. Zombis extra hasta las 04:00. "
                f"Que dios os pille confesados."
            ),
            color=PURPLE,
        )
    else:
        embed = discord.Embed(
            title="🩸🧟 ¡LA HORDA HA EMPEZADO!",
            description=f"Blood Moon del **día {event.horde_day}**. Que empiece la carnicería.",
            color=BLOOD_RED,
        )
    embed.add_field(name="Jugadores conectados", value=str(event.players_online))
    if event.partial:
        embed.set_footer(
            text=(
                "El bot se ha conectado con la horda ya empezada: "
                "el ranking final será incompleto."
            )
        )
    return embed


def restart(event: ServerRestartWarning) -> discord.Embed:
    when = event.restart_at.strftime("%H:%M")
    if event.minutes_left <= 1:
        return discord.Embed(
            title="🔄 Reinicio inminente",
            description="El servidor se reinicia **ahora**. Poneos a salvo y desconectad.",
            color=BLUE,
        )
    return discord.Embed(
        title=f"🔄 Reinicio en {event.minutes_left} minutos",
        description=f"El servidor se reinicia a las **{when}**. Buscad un sitio seguro.",
        color=BLUE,
    )


def report(event: BloodMoonEnded) -> discord.Embed:
    rep: HordeReport = event.report

    embed = discord.Embed(
        title=(
            f"📊 Informe del APOCALIPSIS — Día {rep.day}"
            if rep.apocalypse
            else f"📊 Informe de la Blood Moon — Día {rep.day}"
        ),
        color=GREY if rep.partial else GREEN,
    )

    if rep.partial:
        embed.description = (
            "⚠️ **Informe parcial.** El bot no estaba conectado cuando empezó la horda, "
            "así que no hay una referencia fiable de kills previas. "
            "Los números de abajo solo cuentan desde que el bot se conectó."
        )

    ranked = [s for s in rep.scores if s.kills > 0][:MAX_RANKED]

    if not ranked:
        embed.add_field(
            name="Ranking de kills",
            value="Nadie mató un solo zombi. 🦗",
            inline=False,
        )
    else:
        lines = []
        for i, score in enumerate(ranked):
            prefix = MEDALS[i] if i < len(MEDALS) else f"`{i + 1}.`"
            death_note = f" · 💀 {score.deaths}" if score.deaths else ""
            lines.append(f"{prefix} **{score.name}** — {score.kills} kills{death_note}")
        embed.add_field(name="Ranking de kills", value="\n".join(lines), inline=False)

    embed.add_field(name="🧟 Zombis totales", value=str(rep.total_kills))
    embed.add_field(name="💀 Muertes", value=str(rep.total_deaths))
    embed.add_field(name="⏱️ Duración", value=_format_duration(rep.duration))

    if mvp := rep.mvp:
        embed.set_footer(text=f"MVP de la noche: {mvp.name} con {mvp.kills} kills 🏆")

    return embed
