"""Wires the layers together and runs them concurrently."""

from __future__ import annotations

import asyncio
import logging

from .bot.publisher import DiscordPublisher
from .bus import EventBus
from .config import Config
from .domain.apocalypse import ApocalypseDirector
from .domain.bloodmoon import BloodMoonTracker
from .domain.monitor import ServerMonitor
from .domain.players import PlayerStatsTracker
from .domain.restart import RestartAnnouncer
from .domain.rewards import RewardManager
from .domain.teleport import TeleportManager
from .domain.timeskip import TimeSkipManager
from .game.chat import GameChatAnnouncer
from .game.stats import StatsAnnouncer
from .game.welcome import WelcomeAnnouncer
from .storage.db import Database
from .telnet.client import TelnetClient
from .telnet.executor import TelnetExecutor
from .telnet.poller import Poller

log = logging.getLogger(__name__)


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)-28s %(message)s",
        datefmt="%H:%M:%S",
    )
    # discord.py is chatty at INFO on the gateway.
    logging.getLogger("discord").setLevel(logging.WARNING)


async def main() -> None:
    cfg = Config.from_env()
    setup_logging(cfg.log_level)

    if cfg.dry_run:
        log.warning(
            "DRY_RUN activo: no se publica en Discord, no se manda `say` al juego y no se "
            "teletransporta a nadie. Solo se lee y se loguea."
        )
    elif not cfg.discord_enabled:
        log.warning(
            "DISCORD_ENABLED=false: el bot actúa sobre el JUEGO de verdad (say, teleports) "
            "pero no publica nada en Discord."
        )

    bus = EventBus()
    db = await Database.connect(cfg.db_path)

    # ── domain ──────────────────────────────────────────────────────────────
    tracker = BloodMoonTracker(bus, cfg)
    tracker.register()

    teleports = TeleportManager(
        bus, cfg, db,
        registry=tracker.registry,
        is_bloodmoon_active=lambda: tracker.is_active,
    )
    teleports.register()

    player_stats = PlayerStatsTracker(bus, cfg, db, registry=tracker.registry)
    await player_stats.load()
    player_stats.register()

    apocalypse = ApocalypseDirector(bus, cfg, db, registry=tracker.registry)
    apocalypse.register()

    rewards = RewardManager(bus, cfg, db)
    rewards.register()

    timeskip = TimeSkipManager(
        bus, cfg,
        registry=tracker.registry,
        is_bloodmoon_active=lambda: tracker.is_active,
        is_horde_day=tracker.is_horde_day,
    )
    timeskip.register()

    restarts = RestartAnnouncer(bus, cfg)

    monitor = ServerMonitor(bus, cfg)
    monitor.register()

    # ── outputs ─────────────────────────────────────────────────────────────
    game_chat = GameChatAnnouncer(bus, cfg)
    game_chat.register()

    welcome = WelcomeAnnouncer(bus, cfg)
    welcome.register()

    stats_announcer = StatsAnnouncer(bus, cfg, player_stats, registry=tracker.registry)
    stats_announcer.register()

    publisher = DiscordPublisher(cfg, bus, db)
    publisher.register()

    # ── transport ───────────────────────────────────────────────────────────
    telnet = TelnetClient(cfg, bus)
    executor = TelnetExecutor(telnet, bus, cfg)
    executor.register()
    poller = Poller(telnet, cfg)

    async def flush_stats_forever() -> None:
        while True:
            await asyncio.sleep(cfg.stats_flush_interval)
            await player_stats.flush()

    tasks = [
        asyncio.create_task(telnet.run(), name="telnet"),
        asyncio.create_task(poller.run(), name="poller"),
        asyncio.create_task(restarts.run(), name="restarts"),
        asyncio.create_task(monitor.run(), name="monitor"),
        asyncio.create_task(stats_announcer.run(), name="stats"),
        asyncio.create_task(flush_stats_forever(), name="stats-flush"),
        asyncio.create_task(publisher.run(), name="discord"),
    ]

    try:
        # If any one of them dies (bad telnet password, invalid Discord token), bring the whole
        # bot down loudly instead of limping along half-working.
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        for task in done:
            if exc := task.exception():
                log.error("La tarea %s ha fallado: %s", task.get_name(), exc)
                raise exc
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await apocalypse.stop()
        # Don't lose up to a minute of survival time and kill counts on a clean shutdown.
        await player_stats.flush()
        await publisher.close()
        await db.close()
