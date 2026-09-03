"""Configuration, loaded exclusively from the environment (`.env`)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


class ConfigError(RuntimeError):
    """A required setting is missing or malformed."""


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigError(
            f"Falta la variable de entorno {name}. "
            f"Copia .env.example a .env y rellénala."
        )
    return value


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} debe ser un número entero, no {raw!r}") from exc


def _optional_int(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} debe ser un número entero o estar vacío, no {raw!r}") from exc


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "si", "sí"}


def _float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} debe ser un número, no {raw!r}") from exc


def _int_list(name: str, default: str) -> tuple[int, ...]:
    raw = os.getenv(name, default)
    try:
        values = {int(part) for part in raw.split(",") if part.strip()}
    except ValueError as exc:
        raise ConfigError(
            f"{name} debe ser una lista de enteros separados por comas. Recibido: {raw!r}"
        ) from exc
    return tuple(sorted(values, reverse=True))


# Kept out of the spawn pool by default. Matched as substrings (see apocalypse.on_entity_type),
# so `zombieRancher` also excludes every Feral/Radiated/Charged/Infernal rancher variant.
#   zombieRancher — the one that releases bee swarms (animalBeeSwarm) on death. Excluded by
#                   request; it was the only class the server owner ever asked to keep out.
# Screamers and demolishers used to be here too and were deliberately let back in:
#   - a screamer spawned by `spawnentityat` does NOT call in a horde of its own, so it never
#     competed with our headcount cap the way the original comment assumed;
#   - the demolisher is destructive on purpose — that is the point of the apocalypse.
DEFAULT_EXCLUDED = "zombieRancher"

# Entities added to the pool by EXACT name, on top of everything called `zombie*`. The zombie
# animals are all `animalZombie*`, so the prefix rule misses them; the dire wolf isn't undead at
# all. Exact matching is deliberate — the same catalog holds traders, vehicles and Twitch loot
# crates, and a substring rule here would eventually spawn one of those into a horde.
#   animalZombieBear — the zombie bear, by request
#   animalDireWolf   — a living animal, not a zombie, also by request
# Other spawnable options seen on V 3.2.0: animalZombieDog, animalZombieBoar,
# animalZombieVulture, animalZombieVultureRadiated (the vultures FLY over ground defences).
DEFAULT_EXTRA_ENTITIES = "animalZombieBear,animalDireWolf"


def _zombie_filter(name: str) -> frozenset[str]:
    """An OPTIONAL name filter, not the source of truth.

    The real list of spawnable zombies comes from the server itself at startup (see
    `domain/apocalypse.py`) — entity indices shift between versions, so hardcoding them is how
    you spawn a trader by accident. This just narrows that list if you only want, say, the
    feral ones. Empty = every zombie the server knows about.
    """
    raw = os.getenv(name, "").strip()
    if not raw:
        return frozenset()

    names = [part.strip() for part in raw.split(",") if part.strip()]
    if rejected := [n for n in names if not n.lower().startswith("zombie")]:
        raise ConfigError(
            f"{name} solo admite entidades cuyo nombre empiece por 'zombie'. "
            f"Rechazadas: {', '.join(rejected)}"
        )
    return frozenset(n.casefold() for n in names)


def _lower_set(name: str, default: str = "") -> frozenset[str]:
    raw = os.getenv(name, default).strip()
    return frozenset(part.strip().casefold() for part in raw.split(",") if part.strip())


def _hex_colour(name: str, default: str) -> str:
    raw = os.getenv(name, default).strip().lstrip("#").upper() or default
    if len(raw) != 6 or any(c not in "0123456789ABCDEF" for c in raw):
        raise ConfigError(
            f"{name} debe ser un color hexadecimal de 6 dígitos, ej. 'FF0000'. Recibido: {raw!r}"
        )
    return raw


def _time_of_day(name: str, default: str) -> tuple[int, int]:
    raw = os.getenv(name, default).strip() or default
    try:
        hour_str, minute_str = raw.split(":")
        hour, minute = int(hour_str), int(minute_str)
    except ValueError as exc:
        raise ConfigError(
            f"{name} debe tener formato HH:MM, ej. '09:00'. Recibido: {raw!r}"
        ) from exc
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ConfigError(f"{name} no es una hora válida: {raw!r}")
    return hour, minute


@dataclass(frozen=True)
class Config:
    discord_enabled: bool
    discord_token: str
    discord_channel_id: int
    ping_role_id: int | None

    telnet_host: str
    telnet_port: int
    telnet_password: str

    db_path: Path

    poll_interval: int
    player_poll_interval: int
    warn_days: tuple[int, ...]
    tonight_hour: int
    imminent_hour: int

    game_chat_enabled: bool
    welcome_enabled: bool
    welcome_delay: float

    monitor_enabled: bool
    monitor_interval: int

    stats_enabled: bool
    stats_interval: int
    stats_flush_interval: int
    stats_milestone_step: int
    color_info: str
    color_bloodmoon: str
    private_messages_enabled: bool
    private_message_command: str

    timezone: str
    restart_enabled: bool
    restart_time: tuple[int, int]
    restart_warnings: tuple[int, ...]

    apocalypse_enabled: bool
    apocalypse_every_n_hordes: int
    apocalypse_spawn_slots: int
    apocalypse_max_zombies: int
    apocalypse_spawn_interval: float
    apocalypse_spawn_jitter: float
    apocalypse_spawn_command: str
    apocalypse_catalog_command: str
    apocalypse_zombies: frozenset[str]
    apocalypse_exclude: frozenset[str]
    apocalypse_extra_entities: frozenset[str]
    apocalypse_admins: frozenset[str]
    apocalypse_supply_enabled: bool
    apocalypse_supply_entity: str
    apocalypse_test_enabled: bool

    timeskip_enabled: bool

    rewards_enabled: bool
    give_command: str

    teleport_enabled: bool
    teleport_warmup: int
    teleport_tolerance: float
    teleport_cooldown: int
    teleport_block_home_in_bloodmoon: bool
    teleport_block_back_in_bloodmoon: bool

    log_level: str
    dry_run: bool

    @classmethod
    def from_env(cls, *, require_discord: bool = True) -> Config:
        """Build the config from the environment.

        `require_discord=False` is used by the offline tools (replay, sniff), which need the
        telnet/behaviour settings but must run without a Discord token.
        """
        load_dotenv()

        dry_run = _bool("DRY_RUN", False)

        # Two independent things, deliberately not conflated:
        #   DRY_RUN         → don't touch ANYTHING (no Discord, no `say`, no teleports)
        #   DISCORD_ENABLED → run the game-side bot for real, but stay off Discord
        # The second is what lets you test `say` and `teleportplayer` against the live server
        # without having a Discord app set up yet.
        discord_enabled = _bool("DISCORD_ENABLED", True) and not dry_run

        # Credentials are only mandatory when we're actually going to post.
        if require_discord and discord_enabled:
            token = _required("DISCORD_TOKEN")
            channel_id = int(_required("DISCORD_CHANNEL_ID"))
        else:
            token = os.getenv("DISCORD_TOKEN", "")
            channel_id = _int("DISCORD_CHANNEL_ID", 0)

        return cls(
            discord_enabled=discord_enabled,
            discord_token=token,
            discord_channel_id=channel_id,
            ping_role_id=_optional_int("PING_ROLE_ID"),
            telnet_host=os.getenv("TELNET_HOST", "127.0.0.1").strip(),
            telnet_port=_int("TELNET_PORT", 8081),
            # Puede estar vacío: 7DTD permite telnet sin password, pero solo desde 127.0.0.1.
            telnet_password=os.getenv("TELNET_PASSWORD", "").strip(),
            db_path=Path(os.getenv("DB_PATH", "data/bot.db")),
            poll_interval=_int("POLL_INTERVAL", 30),
            # Fast on purpose: `!back` is only as precise as the last `lp` before the player
            # died, and the teleport warmup needs a recent position to compare against.
            player_poll_interval=_int("PLAYER_POLL_INTERVAL", 3),
            warn_days=_int_list("WARN_DAYS", "2,1"),
            tonight_hour=_int("TONIGHT_HOUR", 6),
            imminent_hour=_int("IMMINENT_HOUR", 21),
            game_chat_enabled=_bool("GAME_CHAT_ENABLED", True),
            welcome_enabled=_bool("WELCOME_ENABLED", True),
            # The client's chat isn't ready the instant the server logs the join; a greeting
            # fired at t=0 can land before the player can see it.
            welcome_delay=_float("WELCOME_DELAY", 5.0),
            monitor_enabled=_bool("MONITOR_ENABLED", True),
            # 10 min. The bot runs off-box, so this reports the game PROCESS (RSS/FPS/Heap from
            # the server's `Time:` line), not the machine's CPU/RAM — those need an agent on the
            # server itself, which is out of the telnet's reach.
            monitor_interval=_int("MONITOR_INTERVAL", 600),
            stats_enabled=_bool("STATS_ENABLED", True),
            # 10 min. Con 6 estadísticas en la rotación, la rueda completa da la vuelta en una
            # hora: suficiente para que no canse.
            stats_interval=_int("STATS_INTERVAL", 600),
            # Stats live in memory; the `lp` poll runs every 3s and committing a row per player
            # per poll would fsync the disk for nothing.
            stats_flush_interval=_int("STATS_FLUSH_INTERVAL", 60),
            stats_milestone_step=_int("STATS_MILESTONE_STEP", 1000),
            color_info=_hex_colour("COLOR_INFO", "00FF00"),
            color_bloodmoon=_hex_colour("COLOR_BLOODMOON", "FF0000"),
            private_messages_enabled=_bool("PRIVATE_MESSAGES_ENABLED", True),
            # `sayplayer <playername|entityid> <message>` — confirmed against the real server
            # (7DTD V 3.0.0). We always pass the entity id, never the name: names can contain
            # spaces and would split the argument.
            private_message_command=os.getenv(
                "PRIVATE_MESSAGE_COMMAND", 'sayplayer {target} "{text}"'
            ).strip(),
            timezone=os.getenv("TIMEZONE", "Europe/Madrid").strip(),
            restart_enabled=_bool("RESTART_ENABLED", True),
            restart_time=_time_of_day("RESTART_TIME", "09:00"),
            restart_warnings=_int_list("RESTART_WARNINGS", "30,15,5,1"),
            apocalypse_enabled=_bool("APOCALYPSE_ENABLED", True),
            # 1 = every blood moon is an apocalypse (the server's choice). Set to N to make
            # only every Nth horde one (e.g. 3 → days 21, 42, 63 with a 7-day frequency).
            apocalypse_every_n_hordes=_int("APOCALYPSE_EVERY_N_HORDES", 1),
            apocalypse_spawn_slots=_int("APOCALYPSE_SPAWN_SLOTS", 2),
            # Must be HIGHER than the server's own GamePref.MaxSpawnedZombies (60 by default),
            # or there is no headroom and the spawner silently does nothing: during a horde the
            # game already keeps its population at the limit. The bot warns at startup if these
            # two numbers leave no room.
            apocalypse_max_zombies=_int("APOCALYPSE_MAX_ZOMBIES", 120),
            apocalypse_spawn_interval=_float("APOCALYPSE_SPAWN_INTERVAL", 1.0),
            apocalypse_spawn_jitter=_float("APOCALYPSE_SPAWN_JITTER", 2.0),
            # `spawnentityat <entityidx> <x> <y> <z>` — the index comes FIRST, and it is a
            # number, not a class name.
            apocalypse_spawn_command=os.getenv(
                "APOCALYPSE_SPAWN_COMMAND", "spawnentityat {entity} {x} {y} {z}"
            ).strip(),
            # Run with no arguments, it prints the index → class-name listing. That's where the
            # spawnable zombies come from; we never hardcode an index.
            apocalypse_catalog_command=os.getenv(
                "APOCALYPSE_CATALOG_COMMAND", "spawnentityat"
            ).strip(),
            apocalypse_zombies=_zombie_filter("APOCALYPSE_ZOMBIES"),
            apocalypse_exclude=_lower_set("APOCALYPSE_EXCLUDE", DEFAULT_EXCLUDED),
            apocalypse_extra_entities=_lower_set(
                "APOCALYPSE_EXTRA_ENTITIES", DEFAULT_EXTRA_ENTITIES
            ),
            apocalypse_admins=_lower_set("APOCALYPSE_ADMINS"),
            # A supply crate at each spawn point when the apocalypse ends (when the ranking
            # posts). `sc_General` is verified; note it despawns after a few seconds.
            apocalypse_supply_enabled=_bool("APOCALYPSE_SUPPLY_ENABLED", True),
            apocalypse_supply_entity=os.getenv(
                "APOCALYPSE_SUPPLY_ENTITY", "sc_General"
            ).strip(),
            # `!apocalipsistest` spawns a real zombie on demand. Handy while setting things up,
            # but it's the one apocalypse command that acts on the world — separate switch.
            apocalypse_test_enabled=_bool("APOCALYPSE_TEST_ENABLED", True),
            # !vendedor and !atrasar. One switch and ONE shared cooldown for both: they are
            # the same dangerous thing (moving time for everyone), and alternating them must
            # not dodge the throttle. Unthrottled, each use burns most of an in-game day.
            timeskip_enabled=_bool("TIMESKIP_ENABLED", True),
            rewards_enabled=_bool("REWARDS_ENABLED", True),
            # `give <target> <item> <amount>` — verified against the server. The item list lives
            # in code (domain/rewards.py REWARDS); only the base command is templated here, so a
            # mod that renames `give` can be accommodated. Quality is appended by the executor.
            give_command=os.getenv("GIVE_COMMAND", "give {target} {item} {count}").strip(),
            teleport_enabled=_bool("TELEPORT_ENABLED", True),
            teleport_warmup=_int("TELEPORT_WARMUP", 5),
            teleport_tolerance=_float("TELEPORT_TOLERANCE", 0.5),
            teleport_cooldown=_int("TELEPORT_COOLDOWN", 0),
            teleport_block_home_in_bloodmoon=_bool("TELEPORT_BLOCK_HOME_IN_BLOODMOON", False),
            teleport_block_back_in_bloodmoon=_bool("TELEPORT_BLOCK_BACK_IN_BLOODMOON", False),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
            dry_run=dry_run,
        )
