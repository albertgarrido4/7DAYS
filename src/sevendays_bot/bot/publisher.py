"""Subscribes to domain events and posts them to Discord.

This is the only module allowed to talk to Discord. It reads from the bus and never writes to
it — nothing downstream depends on it, so if Discord is down the log ingestion keeps running.
"""

from __future__ import annotations

import logging

import discord

from ..bus import EventBus
from ..config import Config
from ..domain.events import (
    BloodMoonEnded,
    BloodMoonForecast,
    BloodMoonImminent,
    BloodMoonStarted,
    BloodMoonTonight,
    ServerRestartWarning,
)
from ..storage.db import Database
from . import embeds

log = logging.getLogger(__name__)


class DiscordPublisher:
    def __init__(self, cfg: Config, bus: EventBus, db: Database | None = None) -> None:
        self._cfg = cfg
        self._bus = bus
        self._db = db

        # Minimal intents: we only send. `message_content` is privileged and is NOT needed
        # until/unless we add the Discord → game chat bridge. See .claude/context/discord-setup.md
        self.client = discord.Client(intents=discord.Intents.default())

        @self.client.event
        async def on_ready() -> None:  # pragma: no cover - needs a live gateway
            log.info("Conectado a Discord como %s", self.client.user)

    def register(self) -> None:
        self._bus.subscribe(BloodMoonForecast, self._on_forecast)
        self._bus.subscribe(BloodMoonTonight, self._on_tonight)
        self._bus.subscribe(BloodMoonImminent, self._on_imminent)
        self._bus.subscribe(BloodMoonStarted, self._on_started)
        self._bus.subscribe(BloodMoonEnded, self._on_ended)
        self._bus.subscribe(ServerRestartWarning, self._on_restart)

    async def run(self) -> None:
        # Don't even connect when Discord is off (DISCORD_ENABLED=false, or DRY_RUN). Otherwise
        # a missing or stale token would crash the bot on startup even though nothing is ever
        # going to be posted.
        if not self._cfg.discord_enabled:
            log.info("Discord desactivado. Los avisos se muestran solo en el log y en el juego.")
            return
        await self.client.start(self._cfg.discord_token)

    async def close(self) -> None:
        await self.client.close()

    # ── handlers ────────────────────────────────────────────────────────────

    async def _on_forecast(self, event: BloodMoonForecast) -> None:
        await self._post(embeds.forecast(event))

    async def _on_tonight(self, event: BloodMoonTonight) -> None:
        await self._post(embeds.tonight(event), ping=True)

    async def _on_imminent(self, event: BloodMoonImminent) -> None:
        await self._post(embeds.imminent(event), ping=True)

    async def _on_started(self, event: BloodMoonStarted) -> None:
        await self._post(embeds.started(event), ping=True)

    async def _on_restart(self, event: ServerRestartWarning) -> None:
        await self._post(embeds.restart(event))

    async def _on_ended(self, event: BloodMoonEnded) -> None:
        if self._db is not None:
            try:
                await self._db.save_horde(event.report)
            except Exception:  # noqa: BLE001 - never lose the post because the DB hiccuped
                log.exception("No se pudo guardar la horda en la base de datos")
        await self._post(embeds.report(event))

    # ── sending ─────────────────────────────────────────────────────────────

    async def _post(self, embed: discord.Embed, *, ping: bool = False) -> None:
        if not self._cfg.discord_enabled:
            # There's no gateway connection in this mode, so `wait_until_ready()` below would
            # block forever. Log the announcement and stop here.
            prefix = "[DRY_RUN]" if self._cfg.dry_run else "[SIN DISCORD]"
            log.info("%s %s | %s", prefix, embed.title, embed.description or "")
            return

        channel = await self._resolve_channel()
        if channel is None:
            return

        content: str | None = None
        # Never mention anyone unless a role was explicitly configured, and be explicit about
        # what we allow — a stray @everyone in an embed must not fire.
        allowed = discord.AllowedMentions.none()
        if ping and self._cfg.ping_role_id:
            content = f"<@&{self._cfg.ping_role_id}>"
            allowed = discord.AllowedMentions(roles=True)

        try:
            await channel.send(content=content, embed=embed, allowed_mentions=allowed)
        except discord.DiscordException:
            log.exception("No se pudo publicar en Discord")

    async def _resolve_channel(self) -> discord.abc.Messageable | None:
        await self.client.wait_until_ready()
        channel = self.client.get_channel(self._cfg.discord_channel_id)
        if channel is None:
            try:
                channel = await self.client.fetch_channel(self._cfg.discord_channel_id)
            except discord.DiscordException:
                log.exception(
                    "No se pudo acceder al canal %s. ¿Es correcto DISCORD_CHANNEL_ID y el "
                    "bot tiene permiso de ver el canal?",
                    self._cfg.discord_channel_id,
                )
                return None
        if not isinstance(channel, discord.abc.Messageable):
            log.error("El canal %s no admite mensajes.", self._cfg.discord_channel_id)
            return None
        return channel
