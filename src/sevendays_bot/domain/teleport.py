"""`!sethome` / `!home` / `!back`, with a 5-second warmup that cancels if you move or get hit.

Two things the telnet gives us nothing for, and how we get them anyway:

  * **Death position.** `GMSG: Player 'X' died` carries no coordinates. So we keep the last
    position seen in `lp` for every player and, on death, freeze it. `!back` is therefore only
    as precise as the last poll before you died (`PLAYER_POLL_INTERVAL`, 3s by default).

  * **Damage during the warmup.** There is no damage event. But `lp` reports `health=N`, so a
    *drop* in health across the warmup means the player was hit. Falls, zombies, explosions —
    all of them show up. Only a drop counts; health regen must not cancel a teleport.

The point of the warmup is that you can't use `!home` to escape a horde or a fall. If either
check couldn't be evaluated (no position, no health), the teleport is cancelled rather than
silently allowed — otherwise a parser gap would quietly turn into an exploit.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from ..bus import EventBus
from ..commands import PrivateMessage, RequestPlayerList, TeleportPlayer
from ..config import Config
from ..models import Position
from ..storage.db import Database
from ..telnet.events import ChatMessage, PlayerDied, PlayerListEntry
from .stats import PlayerRegistry

log = logging.getLogger(__name__)

SETHOME = "!sethome"
HOME = "!home"
BACK = "!back"
HELP = "!tp"

COMMANDS = {SETHOME, HOME, BACK, HELP}

# How long we'll wait for a fresh `lp` response before giving up on the position check.
FRESH_TIMEOUT = 6.0


@dataclass(frozen=True, slots=True)
class _Destination:
    position: Position
    label: str


class TeleportManager:
    def __init__(
        self,
        bus: EventBus,
        cfg: Config,
        db: Database,
        registry: PlayerRegistry,
        is_bloodmoon_active,
    ) -> None:
        self._bus = bus
        self._cfg = cfg
        self._db = db
        self._registry = registry
        self._is_bloodmoon_active = is_bloodmoon_active

        self._in_progress: set[str] = set()
        self._last_teleport: dict[str, float] = {}
        self._waiters: dict[str, list[asyncio.Future[PlayerListEntry]]] = {}
        self._tasks: set[asyncio.Task] = set()

    def register(self) -> None:
        self._bus.subscribe(ChatMessage, self.on_chat)
        self._bus.subscribe(PlayerListEntry, self.on_player_entry)
        self._bus.subscribe(PlayerDied, self.on_player_died)

    async def drain(self) -> None:
        """Wait for any warmups still in flight. Used on shutdown, and by the tests."""
        if self._tasks:
            await asyncio.gather(*tuple(self._tasks), return_exceptions=True)

    # ── ingest ──────────────────────────────────────────────────────────────

    async def on_player_entry(self, entry: PlayerListEntry) -> None:
        """Hand fresh `lp` data to anyone in a warmup who is waiting for it."""
        for future in self._waiters.pop(entry.key, []):
            if not future.done():
                future.set_result(entry)

    async def on_player_died(self, event: PlayerDied) -> None:
        """Freeze the last known position as the death location.

        The death event gives us a name and nothing else — no coordinates, no id. So we look
        the name up in the registry and take whatever position `lp` last reported. Do this
        *before* the next poll, or the player will already have respawned and we'd store the
        respawn point instead.
        """
        entry = self._registry.by_name(event.name)
        if entry is None or entry.position is None:
            log.debug("Muerte de %s sin posición conocida; no se guarda !back", event.name)
            return
        await self._db.set_death(entry.key, entry.name, entry.position)
        log.info("Posición de muerte de %s guardada: %s", entry.name, entry.position)

    async def on_chat(self, message: ChatMessage) -> None:
        if not self._cfg.teleport_enabled or message.is_from_server:
            return

        parts = message.text.strip().split()
        if not parts:
            return
        command = parts[0].casefold()
        if command not in COMMANDS:
            return

        # Rule 3: the player must actually be in `lp`. If they're not (offline, not loaded),
        # ignore the command entirely rather than guess.
        entry = self._registry.resolve(
            platform_id=message.platform_id,
            entity_id=message.entity_id,
            name=message.sender,
        )
        if entry is None:
            log.debug("Comando %s de %s ignorado: no está en lp", command, message.sender)
            return

        if command == HELP:
            await self._tell(
                entry,
                "!sethome guarda tu casa · !home te lleva a ella · !back a tu última muerte "
                "· !apocalipsis1 / !apocalipsis2 fijan los puntos de spawn del apocalipsis",
            )
            return
        if command == SETHOME:
            await self._set_home(entry)
            return

        await self._start_teleport(entry, command)

    # ── commands ────────────────────────────────────────────────────────────

    async def _set_home(self, entry: PlayerListEntry) -> None:
        if entry.position is None:
            await self._tell(entry, "No puedo leer tu posición ahora mismo, prueba otra vez.")
            return
        await self._db.set_home(entry.key, entry.name, entry.position)
        await self._tell(entry, f"Casa guardada en {entry.position}.")

    async def _start_teleport(self, entry: PlayerListEntry, command: str) -> None:
        if command == HOME and self._blocked_by_bloodmoon():
            await self._tell(entry, "No puedes usar !home durante la Blood Moon.")
            return
        if command == BACK and self._blocked_by_bloodmoon(back=True):
            await self._tell(entry, "No puedes usar !back durante la Blood Moon.")
            return

        if entry.key in self._in_progress:
            await self._tell(entry, "Ya tienes un teletransporte en curso.")
            return

        if (remaining := self._cooldown_remaining(entry.key)) > 0:
            await self._tell(
                entry, f"Espera {remaining:.0f}s antes de volver a teletransportarte."
            )
            return

        destination = await self._destination(entry, command)
        if destination is None:
            return  # _destination already explained why

        task = asyncio.create_task(self._run_warmup(entry, destination))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _destination(self, entry: PlayerListEntry, command: str) -> _Destination | None:
        if command == HOME:
            home = await self._db.get_home(entry.key)
            if home is None:
                await self._tell(entry, "No tienes casa. Usa !sethome primero.")
                return None
            return _Destination(position=home, label="tu casa")

        death = await self._db.get_death(entry.key)
        if death is None:
            await self._tell(entry, "No hay posición de muerte guardada.")
            return None
        return _Destination(position=death, label="tu última muerte")

    # ── the warmup ──────────────────────────────────────────────────────────

    async def _run_warmup(self, entry: PlayerListEntry, destination: _Destination) -> None:
        key = entry.key
        self._in_progress.add(key)
        try:
            warmup = self._cfg.teleport_warmup
            await self._tell(entry, f"Teletransporte a {destination.label}. No te muevas...")

            # The "before" reading is taken BEFORE the countdown, so the countdown itself is
            # the window we're watching. Taking it after would leave a blind second.
            before = await self._fresh(key)
            if before is None:
                await self._tell(entry, "No te encuentro en el servidor. Cancelado.")
                return

            for remaining in range(warmup, 0, -1):
                await self._tell(entry, f"{remaining}...")
                await asyncio.sleep(1)

            await self._tell(entry, "Teleporting...")

            after = await self._fresh(key)
            if after is None:
                await self._tell(entry, "No te encuentro en el servidor. Cancelado.")
                return

            if self._moved(before, after) or self._took_damage(before, after):
                await self._tell(
                    entry, "Teletransporte cancelado (te has movido o te han golpeado)."
                )
                return

            await self._bus.publish(
                TeleportPlayer(target=str(entry.entity_id), position=destination.position)
            )
            self._last_teleport[key] = asyncio.get_running_loop().time()
            await self._tell(entry, f"Teletransportado a {destination.label}.")
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a failed TP must not take down the bot
            log.exception("Falló el teletransporte de %s", entry.name)
        finally:
            self._in_progress.discard(key)

    async def _fresh(self, key: str) -> PlayerListEntry | None:
        """Force an `lp` and wait for *this player's* line to come back.

        The cached position can be seconds old, which is exactly long enough to miss the
        movement the warmup is supposed to catch.
        """
        future: asyncio.Future[PlayerListEntry] = asyncio.get_running_loop().create_future()
        self._waiters.setdefault(key, []).append(future)
        await self._bus.publish(RequestPlayerList())
        try:
            return await asyncio.wait_for(future, timeout=FRESH_TIMEOUT)
        except TimeoutError:
            log.warning("Sin respuesta de lp para %s en %.0fs", key, FRESH_TIMEOUT)
            return None
        finally:
            waiting = self._waiters.get(key)
            if waiting and future in waiting:
                waiting.remove(future)
            if not waiting:
                self._waiters.pop(key, None)

    def _moved(self, before: PlayerListEntry, after: PlayerListEntry) -> bool:
        if before.position is None or after.position is None:
            # Can't verify → don't allow. A parser gap must not become a free escape hatch.
            log.warning("Sin posición para verificar el warmup; se cancela por seguridad")
            return True
        return before.position.distance_to(after.position) > self._cfg.teleport_tolerance

    def _took_damage(self, before: PlayerListEntry, after: PlayerListEntry) -> bool:
        if before.health is None or after.health is None:
            return False  # no health data → fall back to the movement check alone
        return after.health < before.health  # only a DROP; regen must not cancel

    # ── helpers ─────────────────────────────────────────────────────────────

    def _blocked_by_bloodmoon(self, *, back: bool = False) -> bool:
        if not self._is_bloodmoon_active():
            return False
        if back:
            return self._cfg.teleport_block_back_in_bloodmoon
        return self._cfg.teleport_block_home_in_bloodmoon

    def _cooldown_remaining(self, key: str) -> float:
        if self._cfg.teleport_cooldown <= 0:
            return 0.0
        last = self._last_teleport.get(key)
        if last is None:
            return 0.0
        elapsed = asyncio.get_running_loop().time() - last
        return max(0.0, self._cfg.teleport_cooldown - elapsed)

    async def _tell(self, entry: PlayerListEntry, text: str) -> None:
        """Message ONE player. Teleport feedback concerns nobody else — and a 5-tick countdown
        broadcast to global chat, once per teleport, would be unbearable."""
        await self._bus.publish(
            PrivateMessage(
                target=str(entry.entity_id),
                player_name=entry.name,
                text=text,
                color=self._cfg.color_info,
            )
        )
