"""The apocalypse horde: every Nth blood moon, we top the world up with extra zombies.

Two things to understand before touching this.

**How many zombies are actually out there.** The only source is `Zom: N` in the periodic
`Time:` status line, and that line arrives every ~30 seconds — not every second. If we simply
compared "last reported count < 60" on every spawn tick, we'd spawn for 30 seconds against a
stale number and blow way past the cap. So we keep a running estimate:

    estimate = last reported count + what we've spawned since that report

and the estimate resets every time a fresh report lands. It can only ever *over*-estimate (a
zombie killed between reports still counts), which errs towards spawning too few. That is the
safe direction: too few zombies is a boring night, too many is an unplayable server.

**What we spawn.** `spawnentityat` takes a numeric *index*, not a class name — and those
indices are just positions in a list that shifts between game versions and mod loadouts. A
hardcoded number is how you spawn a trader into someone's base after an update.

So we never hardcode one. At startup the bot asks the server for its own entity listing
(`spawnentityat` with no arguments) and keeps only the indices whose name starts with `zombie`.
The mapping is rebuilt on every boot, so it can't go stale. If the listing never arrives, the
spawner refuses to run rather than guess — same rule as the teleport warmup (decision D8).
"""

from __future__ import annotations

import asyncio
import logging
import random
import re

from ..bus import EventBus
from ..commands import PrivateMessage, Say, SpawnSupply, SpawnZombie
from ..config import Config
from ..models import Position
from ..storage.db import Database
from ..telnet.events import (
    ChatMessage,
    CommandRejected,
    EntityType,
    GamePref,
    PlayerListEntry,
    ServerStatus,
)
from .events import ApocalypseSpawnPointSet, BloodMoonEnded, BloodMoonStarted
from .stats import PlayerRegistry

log = logging.getLogger(__name__)

# `!apocalipsis1` → slot 1. `!apocalipsis` on its own reports where the points are.
COMMAND_PREFIX = "!apocalipsis"
STATUS_COMMAND = "!apocalipsis"
TEST_COMMAND = "!apocalipsistest"

# `entity class name 'zombieFoo' unknown or not allowed to be instantiated`
REJECTED_ENTITY_RE = re.compile(r"entity class name '([^']+)'", re.IGNORECASE)


class ApocalypseDirector:
    def __init__(
        self,
        bus: EventBus,
        cfg: Config,
        db: Database,
        registry: PlayerRegistry,
    ) -> None:
        self._bus = bus
        self._cfg = cfg
        self._db = db
        self._registry = registry

        self._catalog: dict[int, str] = {}
        self._reported_zombies: int | None = None
        self._spawned_since_report = 0
        self._spawn_task: asyncio.Task | None = None
        self._supply_task: asyncio.Task | None = None
        self._spawned_this_horde = 0
        self._max_spawned_zombies: int | None = None
        self._at_cap = False

    def register(self) -> None:
        self._bus.subscribe(ChatMessage, self.on_chat)
        self._bus.subscribe(ServerStatus, self.on_server_status)
        self._bus.subscribe(EntityType, self.on_entity_type)
        self._bus.subscribe(GamePref, self.on_game_pref)
        self._bus.subscribe(CommandRejected, self.on_command_rejected)
        if not self._cfg.apocalypse_enabled:
            log.info("Apocalipsis desactivado: no se spawnearán zombis extra.")
            return
        self._bus.subscribe(BloodMoonStarted, self.on_horde_started)
        self._bus.subscribe(BloodMoonEnded, self.on_horde_ended)

    # ── the entity catalog ──────────────────────────────────────────────────

    async def on_entity_type(self, entity: EntityType) -> None:
        """Learn one line of the server's own entity listing.

        Anything that isn't a zombie is dropped right here, so a numeric index for a trader or
        a vehicle never even enters the pool we choose from.

        The one door out of that rule is `apocalypse_extra_entities`, which admits named
        entities the `zombie` prefix misses — the zombie animals are all called `animalZombie*`,
        and the dire wolf isn't undead at all. It is an exact-name allowlist precisely because
        this catalog also holds traders, vehicles and Twitch loot crates: a loose match here
        would spawn a minibike into the horde.
        """
        name = entity.name.casefold()
        extra = {n.casefold() for n in self._cfg.apocalypse_extra_entities}
        if not entity.is_zombie and name not in extra:
            return
        # Substring match, so one exclude token kills a whole family: `zombieRancher` drops
        # zombieRancher, zombieRancherFeral, ...Radiated, ...Charged, ...Infernal at once.
        if any(token in name for token in self._cfg.apocalypse_exclude):
            return
        # `apocalypse_zombies` narrows the *zombie* pool; it has no say over the extras, which
        # are already an explicit by-name choice. Exclude, above, still overrules both — when
        # the two lists disagree, the one that spawns less wins.
        if (allowed := self._cfg.apocalypse_zombies) and name not in extra:
            if name not in allowed:
                return
        self._catalog[entity.index] = entity.name
        if len(self._catalog) == 1:
            log.info("Catálogo de entidades recibido; empezando a recoger zombis…")

    @property
    def catalog(self) -> dict[int, str]:
        return dict(self._catalog)

    async def on_command_rejected(self, event: CommandRejected) -> None:
        """Drop a zombie class the server refuses to instantiate.

        `entity class name 'X' unknown or not allowed to be instantiated` — some classes in the
        listing simply can't be spawned. Without this, the spawner would keep drawing them from
        the pool, wasting a spawn slot every second and filling the log with the same rejection
        for six hours.
        """
        match = REJECTED_ENTITY_RE.search(event.text)
        if not match:
            return
        name = match.group(1)

        for index, known in list(self._catalog.items()):
            if known.casefold() == name.casefold():
                del self._catalog[index]
                log.warning(
                    "El servidor no permite invocar %s: fuera del sorteo "
                    "(quedan %d tipos de zombi).",
                    known,
                    len(self._catalog),
                )
                return

    async def on_game_pref(self, pref: GamePref) -> None:
        """Watch for `MaxSpawnedZombies`, and complain if our cap leaves no room.

        This is the trap that makes the whole feature do nothing, silently: the server keeps
        its own population topped up to `MaxSpawnedZombies` all by itself. If our cap is the
        same number (both default to 60), then during a horde the world is already at the limit
        and we never spawn a single extra zombie — and everything *looks* fine.
        """
        if pref.name.casefold() != "maxspawnedzombies":
            return
        try:
            self._max_spawned_zombies = int(float(pref.value))
        except (TypeError, ValueError):
            return

        if not self._cfg.apocalypse_enabled:
            return
        if self._cfg.apocalypse_max_zombies <= self._max_spawned_zombies:
            log.warning(
                "APOCALIPSIS SIN EFECTO: el servidor ya mantiene hasta %d zombis "
                "(GamePref.MaxSpawnedZombies) y tu APOCALYPSE_MAX_ZOMBIES es %d. "
                "No hay margen: no se invocará ni un zombi extra. "
                "Sube APOCALYPSE_MAX_ZOMBIES por encima de %d "
                "(y MaxSpawnedZombies en serverconfig.xml, o el juego los despawneará).",
                self._max_spawned_zombies,
                self._cfg.apocalypse_max_zombies,
                self._max_spawned_zombies,
            )
        else:
            log.info(
                "Apocalipsis: el servidor mantiene %d zombis, nosotros subimos el tope a %d "
                "(margen de %d).",
                self._max_spawned_zombies,
                self._cfg.apocalypse_max_zombies,
                self._cfg.apocalypse_max_zombies - self._max_spawned_zombies,
            )

    # ── zombie headcount ────────────────────────────────────────────────────

    async def on_server_status(self, status: ServerStatus) -> None:
        self._reported_zombies = status.zombies
        self._spawned_since_report = 0

    @property
    def estimated_zombies(self) -> int:
        """Our best guess right now. See the module docstring for why this exists."""
        base = self._reported_zombies if self._reported_zombies is not None else 0
        return base + self._spawned_since_report

    # ── chat commands ───────────────────────────────────────────────────────

    async def on_chat(self, message: ChatMessage) -> None:
        if message.is_from_server:
            return
        text = message.text.strip().casefold()
        if not text.startswith(COMMAND_PREFIX):
            return

        entry = self._registry.resolve(
            platform_id=message.platform_id,
            entity_id=message.entity_id,
            name=message.sender,
        )
        if entry is None:
            return  # not in `lp` — offline or not loaded

        if not self._is_admin(entry):
            await self._tell(entry, "No tienes permiso para mover los puntos del apocalipsis.")
            return

        if text == STATUS_COMMAND:
            await self._report_points(entry)
            return

        if text == TEST_COMMAND:
            # Gated on its own: unlike the other two, this one actually spawns an entity into
            # the world. On a server where only point-setting should be possible, it's off.
            if not self._cfg.apocalypse_test_enabled:
                await self._tell(entry, "El comando de prueba esta desactivado.")
                return
            await self._spawn_one_now(entry)
            return

        suffix = text[len(COMMAND_PREFIX):]
        if not suffix.isdigit():
            await self._tell(entry, "Usa !apocalipsis1 o !apocalipsis2.")
            return

        slot = int(suffix)
        if not 1 <= slot <= self._cfg.apocalypse_spawn_slots:
            await self._tell(
                entry,
                f"Solo hay {self._cfg.apocalypse_spawn_slots} puntos: "
                f"!apocalipsis1 … !apocalipsis{self._cfg.apocalypse_spawn_slots}.",
            )
            return

        await self._set_point(entry, slot)

    async def _set_point(self, entry: PlayerListEntry, slot: int) -> None:
        if entry.position is None:
            await self._tell(entry, "No puedo leer tu posición ahora mismo, prueba otra vez.")
            return

        await self._db.set_spawn_point(slot, entry.position, set_by=entry.name)
        await self._tell(
            entry, f"Punto de apocalipsis {slot} guardado en {entry.position}."
        )
        log.info(
            "Punto de apocalipsis %d fijado por %s en %s", slot, entry.name, entry.position
        )
        await self._bus.publish(
            ApocalypseSpawnPointSet(
                slot=slot, position=entry.position, player_name=entry.name
            )
        )

    async def _report_points(self, entry: PlayerListEntry) -> None:
        """Doubles as the in-game diagnostic. The three things that make the spawner do
        nothing are exactly the three it reports: no points, no catalog, no headroom."""
        points = await self._db.get_spawn_points()

        if points:
            listing = " · ".join(f"{slot}: {pos}" for slot, pos in sorted(points.items()))
            await self._tell(entry, f"Puntos: {listing}")
        else:
            await self._tell(
                entry, "No hay puntos. Ponte donde quieras y escribe !apocalipsis1."
            )

        await self._tell(
            entry,
            f"Zombis disponibles: {len(self._catalog)} · "
            f"vivos ahora: ~{self.estimated_zombies} · "
            f"tope: {self._cfg.apocalypse_max_zombies}"
            + (
                f" · el servidor ya mantiene {self._max_spawned_zombies}"
                if self._max_spawned_zombies is not None
                else ""
            ),
        )

        if not self._catalog:
            await self._tell(entry, "AVISO: sin catalogo de entidades, no se invocara nada.")
        elif (
            self._max_spawned_zombies is not None
            and self._cfg.apocalypse_max_zombies <= self._max_spawned_zombies
        ):
            await self._tell(
                entry,
                "AVISO: el tope no deja margen sobre lo que el servidor ya mantiene. "
                "No se invocara ni un zombi extra.",
            )

    async def _spawn_one_now(self, entry: PlayerListEntry) -> None:
        """`!apocalipsistest` — one zombie, right here, right now.

        Waiting for a horde to find out the spawn command doesn't work is a terrible feedback
        loop. This closes it: type the command, look at your feet.
        """
        if not self._catalog:
            await self._tell(entry, "Sin catalogo de entidades: no puedo invocar nada.")
            return
        if entry.position is None:
            await self._tell(entry, "No puedo leer tu posicion ahora mismo.")
            return

        index, name = self._pick_zombie()
        await self._tell(entry, f"Invocando {name} (indice {index}) en tu posicion...")
        log.info("PRUEBA: invocando %s (%d) en %s", name, index, entry.position)
        await self._bus.publish(
            SpawnZombie(position=entry.position, index=index, name=name)
        )

    def _is_admin(self, entry: PlayerListEntry) -> bool:
        """Empty allowlist = anybody can move the spawn points.

        Worth knowing: whoever sets a point decides where the extra horde lands. An open
        allowlist means any player can aim it at someone else's base.
        """
        admins = self._cfg.apocalypse_admins
        if not admins:
            return True
        return entry.name.casefold() in admins or (entry.platform_id or "") in admins

    # ── the spawn loop ──────────────────────────────────────────────────────

    async def on_horde_started(self, event: BloodMoonStarted) -> None:
        if not event.is_apocalypse:
            return
        if self._spawn_task is not None:
            return

        if not self._catalog:
            # We never learned which index is a zombie. Spawning by a guessed number could put
            # a trader or a vehicle in the world, so we don't spawn at all. Decision D8.
            log.error(
                "APOCALIPSIS sin catálogo de entidades: no se invocará nada. "
                "El servidor no respondió a `%s`, o el parser no reconoció su formato.",
                self._cfg.apocalypse_catalog_command,
            )
            await self._announce(
                "[APOCALIPSIS] No he podido leer la lista de entidades del servidor. "
                "No se invocaran zombis extra esta noche."
            )
            return

        points = await self._db.get_spawn_points()
        if not points:
            log.warning("Horda de APOCALIPSIS sin puntos de spawn configurados.")
            await self._announce(
                "[APOCALIPSIS] No hay puntos de spawn configurados. "
                "Usad !apocalipsis1 y !apocalipsis2 antes de la proxima."
            )
            return

        self._spawned_this_horde = 0
        self._at_cap = False
        self._spawn_task = asyncio.create_task(self._spawn_loop(list(points.values())))
        log.info(
            "APOCALIPSIS: spawner arrancado — %d puntos, %d tipos de zombi, "
            "~%d vivos ahora, tope %d",
            len(points),
            len(self._catalog),
            self.estimated_zombies,
            self._cfg.apocalypse_max_zombies,
        )

    async def _announce(self, text: str) -> None:
        await self._bus.publish(Say(text=text, color=self._cfg.color_bloodmoon))

    async def on_horde_ended(self, event: BloodMoonEnded) -> None:
        await self.stop()
        if event.report.apocalypse and self._cfg.apocalypse_supply_enabled:
            # Off the reader loop's stack: spacing the drops means small sleeps, and the
            # reader shouldn't sit blocked for them (same reasoning as the reward manager).
            self._supply_task = asyncio.create_task(self._drop_supplies())

    async def _drop_supplies(self) -> None:
        """One supply crate at each spawn point, when the apocalypse ends (as the ranking
        posts). Verified caveat: `sc_General` despawns after a few seconds, so it's meant for
        players who are already at the point, not a treasure hunt."""
        try:
            points = await self._db.get_spawn_points()
            if not points:
                return
            for i, point in enumerate(points.values()):
                if i:
                    # Spaced like the gives: a burst of spawnentityat can lose commands.
                    await asyncio.sleep(self._cfg.apocalypse_spawn_interval)
                await self._bus.publish(SpawnSupply(position=point))
            log.info("APOCALIPSIS: %d suministros soltados en los puntos de spawn", len(points))
            await self._announce(
                "[APOCALIPSIS] Suministros soltados en los puntos del apocalipsis. "
                "Corred a por ellos."
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a supply hiccup must not take down the bot
            log.exception("Falló el soltado de suministros")

    async def drain(self) -> None:
        """Wait for a pending supply drop. Used by the tests; harmless in production."""
        if self._supply_task is not None:
            await asyncio.gather(self._supply_task, return_exceptions=True)

    async def stop(self) -> None:
        task, self._spawn_task = self._spawn_task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        log.info("APOCALIPSIS: spawner detenido (%d zombis invocados)", self._spawned_this_horde)

    async def _spawn_loop(self, points: list[Position]) -> None:
        """One zombie per point, once per tick, while the world is below the cap.

        Runs from the start of the horde to the end of it — it's cancelled by `on_horde_ended`,
        not by any timer of its own. That way a horde that runs long doesn't stop being an
        apocalypse halfway through.
        """
        try:
            while True:
                at_cap = self.estimated_zombies >= self._cfg.apocalypse_max_zombies
                # Log the transition, not every tick — but at INFO, because "nothing is
                # happening and nobody said why" is how this feature failed the first time.
                if at_cap != self._at_cap:
                    self._at_cap = at_cap
                    log.info(
                        "Apocalipsis %s: ~%d zombis vivos (tope %d)",
                        "EN PAUSA" if at_cap else "invocando de nuevo",
                        self.estimated_zombies,
                        self._cfg.apocalypse_max_zombies,
                    )

                if not at_cap:
                    for point in points:
                        index, name = self._pick_zombie()
                        log.debug("Apocalipsis: %s (%d) en %s", name, index, point)
                        await self._bus.publish(
                            SpawnZombie(
                                position=self._jitter(point), index=index, name=name
                            )
                        )
                        self._spawned_since_report += 1
                        self._spawned_this_horde += 1

                await asyncio.sleep(self._cfg.apocalypse_spawn_interval)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a spawn failure must not take down the bot
            log.exception("El spawner del apocalipsis ha fallado")

    def _pick_zombie(self) -> tuple[int, str]:
        return random.choice(list(self._catalog.items()))

    def _jitter(self, point: Position) -> Position:
        """Scatter the spawns a couple of blocks around the point.

        Dropping every zombie on the exact same coordinate, once a second for six hours, piles
        them into one square. The height is left alone — nudging Y is how you spawn them inside
        the ground or on the roof.
        """
        radius = self._cfg.apocalypse_spawn_jitter
        if radius <= 0:
            return point
        return Position(
            x=point.x + random.uniform(-radius, radius),
            y=point.y,
            z=point.z + random.uniform(-radius, radius),
        )

    async def _tell(self, entry: PlayerListEntry, text: str) -> None:
        await self._bus.publish(
            PrivateMessage(
                target=str(entry.entity_id),
                player_name=entry.name,
                text=text,
                color=self._cfg.color_info,
            )
        )
