"""Wires the four layers together and runs them concurrently."""

from __future__ import annotations

import asyncio
import logging

from .bot.publisher import DiscordPublisher
from .bus import EventBus
from .config import Config
from .domain.bloodmoon import BloodMoonTracker
from .storage.db import Database
from .telnet.client import TelnetClient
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
        log.warning("DRY_RUN activo: no se publicará nada en Discord.")

    bus = EventBus()
    db = await Database.connect(cfg.db_path)

    tracker = BloodMoonTracker(bus, cfg)
    tracker.register()

    telnet = TelnetClient(cfg, bus)
    poller = Poller(telnet, cfg, is_horde_active=lambda: tracker.is_active)

    publisher = DiscordPublisher(cfg, bus, db)
    publisher.register()

    tasks = [
        asyncio.create_task(telnet.run(), name="telnet"),
        asyncio.create_task(poller.run(), name="poller"),
        asyncio.create_task(publisher.run(), name="discord"),
    ]

    try:
        # If any one of them dies (bad telnet password, invalid Discord token), bring the whole
        # bot down loudly instead of limping along half-working.
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        for task in done:
            if exc := task.exception():
                log.error("La tarea %s ha fallado: %s", task.get_name(), exc)
                raise exc
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await publisher.close()
        await db.close()
