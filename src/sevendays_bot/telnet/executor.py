"""Turns outbound `commands.*` into telnet command strings.

The only place in the codebase that writes to the game server. Everything upstream just
publishes an intent and stays testable.
"""

from __future__ import annotations

import logging
import re

from ..bus import EventBus
from ..commands import (
    GiveItem,
    PrivateMessage,
    RequestEntityList,
    RequestPlayerList,
    Say,
    SetGameTime,
    SpawnSupply,
    SpawnZombie,
    TeleportPlayer,
)
from ..config import Config
from .client import TelnetClient

log = logging.getLogger(__name__)

SAY_MAX_LENGTH = 200
ZOMBIE_PREFIX = "zombie"

# Item class names are bare tokens (`gunMGT3M60`, `ammo762mmBulletBall`). Anything outside this
# set — a space, a quote — could break out of the `give` argument and run as a console command.
SAFE_ITEM_RE = re.compile(r"^[A-Za-z0-9_]+$")


def is_safe_item(item: str) -> bool:
    return bool(SAFE_ITEM_RE.match(item.strip()))


def is_zombie(entity: str) -> bool:
    """The last line of defence before we spawn something into a live server.

    Every vanilla zombie class name starts with `zombie` (`zombieArlene`, `zombieDog`,
    `zombieVulture`…). Animals are `animal*`, traders are `trader*`, vehicles `vehicle*`. So a
    prefix check is enough to guarantee that a typo in `APOCALYPSE_ZOMBIES` — or a stale entity
    list after a game update — can never spawn a trader or a deer into someone's base.
    """
    return entity.strip().lower().startswith(ZOMBIE_PREFIX)


def sanitise_say(text: str) -> str:
    """Make a string safe to pass inside `say "..."`.

    A double quote in the text would close the argument early, and the rest of the line would
    be interpreted by the server console as further commands — this is a command-injection
    guard, not cosmetics. Player names end up in these strings, and players choose their names.
    """
    cleaned = text.replace('"', "'").replace("\r", " ").replace("\n", " ")
    return cleaned[:SAY_MAX_LENGTH]


def colourise(text: str, color: str | None) -> str:
    """Wrap text in 7DTD's rich-text colour tags: `[RRGGBB]texto[-]`.

    `[-]` pops back to the previous colour. The tag itself contains no quotes, so it survives
    `sanitise_say` unchanged — but colour it *after* sanitising anyway, so a player-supplied
    string can never inject a tag of its own.
    """
    if not color:
        return text
    return f"[{color}]{text}[-]"


class TelnetExecutor:
    def __init__(self, client: TelnetClient, bus: EventBus, cfg: Config) -> None:
        self._client = client
        self._bus = bus
        self._cfg = cfg

    def register(self) -> None:
        self._bus.subscribe(Say, self._on_say)
        self._bus.subscribe(PrivateMessage, self._on_private_message)
        self._bus.subscribe(TeleportPlayer, self._on_teleport)
        self._bus.subscribe(SetGameTime, self._on_set_game_time)
        self._bus.subscribe(GiveItem, self._on_give_item)
        self._bus.subscribe(SpawnZombie, self._on_spawn_zombie)
        self._bus.subscribe(SpawnSupply, self._on_spawn_supply)
        self._bus.subscribe(RequestPlayerList, self._on_request_players)
        self._bus.subscribe(RequestEntityList, self._on_request_entities)

    async def _write(self, command: str) -> None:
        """Every write to the game server goes through here.

        DRY_RUN has to bite at this exact point, not only in the Discord publisher: a "dry run"
        that still moves players around and spams the in-game chat isn't a dry run.
        """
        if self._cfg.dry_run:
            log.info("[DRY_RUN] no se envía: %s", command)
            return
        await self._client.send(command)

    async def _on_say(self, command: Say) -> None:
        body = colourise(sanitise_say(command.text), command.color)
        await self._write(f'say "{body}"')

    async def _on_private_message(self, command: PrivateMessage) -> None:
        text = sanitise_say(command.text)

        if not self._cfg.private_messages_enabled:
            # No private-message command available → fall back to global chat, addressing the
            # player by name. Noisier, but nobody silently loses their teleport feedback.
            body = colourise(f"{command.player_name}: {text}", command.color)
            await self._write(f'say "{body}"')
            return

        body = colourise(text, command.color)
        await self._write(
            self._cfg.private_message_command.format(target=command.target, text=body)
        )

    async def _on_teleport(self, command: TeleportPlayer) -> None:
        pos = command.position
        # `teleportplayer <target> <x> <y> <z>`; integers are what the console expects.
        log.info("Teletransportando %s a %s", command.target, pos)
        await self._write(
            f"teleportplayer {command.target} "
            f"{round(pos.x)} {round(pos.y)} {round(pos.z)}"
        )

    async def _on_set_game_time(self, command: SetGameTime) -> None:
        log.info(
            "Adelantando el reloj del mundo a dia %d, %02d:%02d",
            command.day, command.hour, command.minute,
        )
        await self._write(f"settime {command.day} {command.hour} {command.minute}")

    async def _on_give_item(self, command: GiveItem) -> None:
        if not is_safe_item(command.item):
            # Refuse rather than send: the item name goes onto the command line unquoted, so a
            # name with a space or quote could tack on a second console command.
            log.error("Nombre de objeto no seguro, bloqueado: %r", command.item)
            return

        # `give_command` is a template so the base command can be overridden per server/mod;
        # quality is optional (only weapons/tools have it) so it's appended, not templated.
        line = self._cfg.give_command.format(
            target=command.target, item=command.item, count=command.count
        )
        if command.quality is not None:
            line += f" {command.quality}"
        log.info("Dando %dx %s a %s", command.count, command.item, command.target)
        await self._write(line)

    async def _on_spawn_zombie(self, command: SpawnZombie) -> None:
        if not is_zombie(command.name):
            # Refuse rather than send. `spawnentityat` takes a bare number, so this name check
            # is the ONLY thing standing between a bug upstream and a trader materialising in
            # the middle of someone's base.
            log.error(
                "Se ha intentado spawnear la entidad %d (%r), que no es un zombi. Bloqueado.",
                command.index,
                command.name,
            )
            return

        pos = command.position
        await self._write(
            self._cfg.apocalypse_spawn_command.format(
                # `spawnentityat` wants the CLASS NAME, despite its help text saying
                # `<entityidx>`. Passing the number gets you:
                #   entity class name '96' unknown or not allowed to be instantiated
                # The index is still available as {index} in case a mod expects it.
                entity=command.name,
                index=command.index,
                x=round(pos.x),
                y=round(pos.y),
                z=round(pos.z),
            )
        )

    async def _on_spawn_supply(self, command: SpawnSupply) -> None:
        entity = self._cfg.apocalypse_supply_entity
        if not is_safe_item(entity):
            # Same guard as give: the name goes on the command line unquoted.
            log.error("Nombre de suministro no seguro, bloqueado: %r", entity)
            return
        pos = command.position
        log.info("Soltando suministro %s en %s", entity, pos)
        await self._write(
            self._cfg.apocalypse_spawn_command.format(
                entity=entity, index=0, x=round(pos.x), y=round(pos.y), z=round(pos.z)
            )
        )

    async def _on_request_players(self, _: RequestPlayerList) -> None:
        # NOT routed through _write: `lp` is a read. It must keep working under DRY_RUN, or the
        # teleport warmup would have nothing to compare and every dry-run TP would "cancel".
        await self._client.send("lp")

    async def _on_request_entities(self, _: RequestEntityList) -> None:
        await self._client.send("le")  # a read, like `lp` — exempt from DRY_RUN on purpose
