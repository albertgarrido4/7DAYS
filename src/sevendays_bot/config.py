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


@dataclass(frozen=True)
class Config:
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

    log_level: str
    dry_run: bool

    @classmethod
    def from_env(cls, *, require_discord: bool = True) -> Config:
        """Build the config from the environment.

        `require_discord=False` is used by the offline tools (replay, sniff), which need the
        telnet/behaviour settings but must run without a Discord token.
        """
        load_dotenv()

        raw_warn = os.getenv("WARN_DAYS", "2,1")
        try:
            days = {int(part) for part in raw_warn.split(",") if part.strip()}
        except ValueError as exc:
            raise ConfigError(
                f"WARN_DAYS debe ser una lista de enteros, ej. '2,1'. Recibido: {raw_warn!r}"
            ) from exc
        warn_days = tuple(sorted(days, reverse=True))

        if require_discord:
            token = _required("DISCORD_TOKEN")
            channel_id = int(_required("DISCORD_CHANNEL_ID"))
        else:
            # The offline tools (replay, sniff) must run with no Discord credentials at all.
            token = os.getenv("DISCORD_TOKEN", "")
            channel_id = _int("DISCORD_CHANNEL_ID", 0)

        return cls(
            discord_token=token,
            discord_channel_id=channel_id,
            ping_role_id=_optional_int("PING_ROLE_ID"),
            telnet_host=os.getenv("TELNET_HOST", "127.0.0.1").strip(),
            telnet_port=_int("TELNET_PORT", 8081),
            # Puede estar vacío: 7DTD permite telnet sin password, pero solo desde 127.0.0.1.
            telnet_password=os.getenv("TELNET_PASSWORD", "").strip(),
            db_path=Path(os.getenv("DB_PATH", "data/bot.db")),
            poll_interval=_int("POLL_INTERVAL", 30),
            player_poll_interval=_int("PLAYER_POLL_INTERVAL", 60),
            warn_days=warn_days,
            tonight_hour=_int("TONIGHT_HOUR", 6),
            imminent_hour=_int("IMMINENT_HOUR", 21),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
            dry_run=_bool("DRY_RUN", False),
        )
