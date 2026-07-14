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


# Vanilla 7DTD zombie class names. Deliberately a fixed allowlist rather than "whatever the
# game knows about": entity *ids* shift between versions, and a stale id spawns a trader or a
# vehicle instead of a zombie.
#
# Left out on purpose (add them via APOCALYPSE_ZOMBIES if you want the pain):
#   zombieScreamer   — spawns more zombies, which fights our own headcount cap
#   zombieDemolition — one mistake and there's no base left
#
# Verify against your server with `listknownentitytypes` over telnet.
DEFAULT_ZOMBIES = (
    "zombieArlene", "zombieBoe", "zombieDarlene", "zombieJoe", "zombieMarlene",
    "zombieSteve", "zombieYo", "zombieBiker", "zombieBusinessMan", "zombieBurnt",
    "zombieFatCop", "zombieFatHawaiian", "zombieLumberjack", "zombieMoe",
    "zombieNurse", "zombieSkateboarder", "zombieSoldier", "zombieUtilityWorker",
    "zombieSteveCrawler", "zombieSpider", "zombieCop",
)


def _zombie_list(name: str) -> tuple[str, ...]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return DEFAULT_ZOMBIES

    names = [part.strip() for part in raw.split(",") if part.strip()]
    # Filter here as well as in the executor. A trader or a deer spawning into a horde because
    # of a typo is exactly the kind of thing that's obvious in hindsight.
    zombies = tuple(n for n in names if n.lower().startswith("zombie"))
    if rejected := [n for n in names if n not in zombies]:
        raise ConfigError(
            f"{name} solo admite entidades cuyo nombre empiece por 'zombie'. "
            f"Rechazadas: {', '.join(rejected)}"
        )
    if not zombies:
        raise ConfigError(f"{name} no contiene ningún zombi válido.")
    return zombies


def _lower_set(name: str) -> frozenset[str]:
    raw = os.getenv(name, "").strip()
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
    apocalypse_spawn_command: str
    apocalypse_zombies: tuple[str, ...]
    apocalypse_admins: frozenset[str]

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
            stats_enabled=_bool("STATS_ENABLED", True),
            stats_interval=_int("STATS_INTERVAL", 1800),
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
            apocalypse_every_n_hordes=_int("APOCALYPSE_EVERY_N_HORDES", 3),
            apocalypse_spawn_slots=_int("APOCALYPSE_SPAWN_SLOTS", 2),
            apocalypse_max_zombies=_int("APOCALYPSE_MAX_ZOMBIES", 60),
            apocalypse_spawn_interval=_float("APOCALYPSE_SPAWN_INTERVAL", 1.0),
            apocalypse_spawn_command=os.getenv(
                "APOCALYPSE_SPAWN_COMMAND", "spawnentityat {x} {y} {z} {entity}"
            ).strip(),
            apocalypse_zombies=_zombie_list("APOCALYPSE_ZOMBIES"),
            apocalypse_admins=_lower_set("APOCALYPSE_ADMINS"),
            teleport_enabled=_bool("TELEPORT_ENABLED", True),
            teleport_warmup=_int("TELEPORT_WARMUP", 5),
            teleport_tolerance=_float("TELEPORT_TOLERANCE", 0.5),
            teleport_cooldown=_int("TELEPORT_COOLDOWN", 0),
            teleport_block_home_in_bloodmoon=_bool("TELEPORT_BLOCK_HOME_IN_BLOODMOON", False),
            teleport_block_back_in_bloodmoon=_bool("TELEPORT_BLOCK_BACK_IN_BLOODMOON", False),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
            dry_run=dry_run,
        )
