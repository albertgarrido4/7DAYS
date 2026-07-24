"""Raw telnet line → typed event.

Contract (do not break it — see .claude/skills/telnet-parsing):
  * `parse_line` returns None for anything it doesn't recognise. That is the normal case:
    most of the stream is noise.
  * `parse_line` never raises. A malformed line must not take down the bot.
  * `parse_line` is pure: no I/O, no state, no clock. That's what makes it testable.

Regexes anchor as little as possible. 7DTD changes these formats between versions; a regex
that pins every field breaks the moment one is added. Confidence tags for each format live in
.claude/context/telnet-protocol.md.
"""

from __future__ import annotations

import re

from ..models import Position
from .events import (
    ChatMessage,
    EntityListEntry,
    EntityType,
    GamePref,
    GameTime,
    PlayerDied,
    PlayerJoined,
    PlayerLeft,
    PlayerListEnd,
    PlayerListEntry,
    ServerStatus,
)

Event = (
    ChatMessage
    | EntityListEntry
    | EntityType
    | GamePref
    | GameTime
    | PlayerDied
    | PlayerJoined
    | PlayerLeft
    | PlayerListEnd
    | PlayerListEntry
    | ServerStatus
)

# `2024-05-01T21:34:56 12345.678 INF <rest>` → `<rest>`.
# Command responses (gt / lp / gg) arrive WITHOUT this prefix, so it must be optional.
LOG_PREFIX_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\s+[\d.]+\s+(?:INF|WRN|ERR)\s+", re.IGNORECASE
)

# `gt` → "Day 7, 21:35"
GAME_TIME_RE = re.compile(r"^Day\s+(\d+),\s*(\d{1,2}):(\d{2})\s*$", re.IGNORECASE)

# `lp` → "1. id=171, Nombre, pos=(...), ..., zombies=52, ..."
# Anchor only up to `pos=`; everything after is read as loose key=value pairs so that a new
# field in a future version is simply ignored instead of breaking the match.
PLAYER_HEAD_RE = re.compile(r"^\s*\d+\.\s+id=(\d+),\s*(.+?),\s*pos=", re.IGNORECASE)
KEY_VALUE_RE = re.compile(r"(\w+)=([^,]+)")

# `pos=(-45.3, 39.0, 96.7)` needs its own regex: the value contains commas, so the generic
# key=value pass above chops it at the first one. Position is what `!sethome` / `!back` are
# built on, so getting this wrong silently breaks the whole teleport system.
POSITION_RE = re.compile(
    r"pos=\(\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*\)", re.IGNORECASE
)

# `le` (listents) → "1. id=80118, [type=EntityDrone, id=80118, belongsPlayerId=171], pos=(...)"
#
# Careful: this has the SAME `N. id=NNN,` shape as an `lp` player line. The two are told apart
# by the `[type=` bracket, and the entity check runs first — otherwise the player regex would
# match an entity and read `[type=EntityDrone, ...]` as somebody's name.
ENTITY_HEAD_RE = re.compile(r"^\s*\d+\.\s+id=(\d+),\s*\[type=(\w+)", re.IGNORECASE)
ENTITY_OWNER_RE = re.compile(r"belongsPlayerId=(-?\d+)", re.IGNORECASE)
ENTITY_DEAD_RE = re.compile(r"\bdead=(True|False)\b", re.IGNORECASE)
ENTITY_HEALTH_RE = re.compile(r"\bhealth=(\d+)\b", re.IGNORECASE)

PLAYER_TOTAL_RE = re.compile(r"^Total of (\d+) in the game\s*$", re.IGNORECASE)

# `gg` → "GamePref.BloodMoonFrequency = 7"
GAME_PREF_RE = re.compile(r"^GamePref\.(\w+)\s*=\s*(.*)$")

GMSG_JOINED_RE = re.compile(r"^GMSG: Player '(.+)' joined the game\s*$")
GMSG_LEFT_RE = re.compile(r"^GMSG: Player '(.+)' left the game\s*$")
GMSG_KILLED_RE = re.compile(r"^GMSG: Player '(.+)' killed by '(.+)'\s*$")
GMSG_DIED_RE = re.compile(r"^GMSG: Player '(.+)' died\s*$")

CHAT_RE = re.compile(
    r"^Chat \(from '(?P<pid>[^']*)', entity id '(?P<eid>-?\d+)', to '(?P<chan>[^']*)'\):"
    r"\s*'(?P<name>.*)':\s?(?P<text>.*)$"
)

# `Ply`/`Zom` are corroboration only — never drive a state transition (decision D2). They also
# gate whether we emit a ServerStatus at all; the health fields below are optional extras.
STATUS_RE = re.compile(r"\bPly:\s*(\d+).*?\bZom:\s*(\d+)")

# Health fields of the same `Time:` line, each searched independently so a missing one just
# comes back None. VERIFIED against 7DTD V 3.0.0 b259 (REAL_STATUS in tests/test_parser.py):
#   Time: 501.30m FPS: 19.93 Heap: 2829.9MB Max: 2893.9MB ... RSS: 3989.8MB
STATUS_FPS_RE = re.compile(r"\bFPS:\s*([\d.]+)", re.IGNORECASE)
STATUS_HEAP_RE = re.compile(r"\bHeap:\s*([\d.]+)\s*MB", re.IGNORECASE)
STATUS_HEAP_MAX_RE = re.compile(r"\bMax:\s*([\d.]+)\s*MB", re.IGNORECASE)
STATUS_RSS_RE = re.compile(r"\bRSS:\s*([\d.]+)\s*MB", re.IGNORECASE)

# `spawnentityat` with no arguments prints the known entity classes, one per line:
#   `131 - zombieWightRadiated`
# The separator is a dash on this server; the dot/colon variants are tolerated in case another
# version formats it differently. A false positive is harmless — the catalog throws away
# anything whose name doesn't start with `zombie`.
ENTITY_TYPE_RE = re.compile(r"^(\d+)\s*[-.:)]?\s*([A-Za-z][A-Za-z0-9_]*)\s*$")


def strip_prefix(line: str) -> str:
    return LOG_PREFIX_RE.sub("", line).strip()


def _to_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        return int(raw.strip())
    except (TypeError, ValueError):
        return None


def _search_float(pattern: re.Pattern[str], body: str) -> float | None:
    if not (match := pattern.search(body)):
        return None
    try:
        return float(match.group(1))
    except (TypeError, ValueError):
        return None


def _parse_position(body: str) -> Position | None:
    if not (match := POSITION_RE.search(body)):
        return None
    try:
        return Position(float(match.group(1)), float(match.group(2)), float(match.group(3)))
    except ValueError:
        return None


def _parse_entity_entry(body: str) -> EntityListEntry | None:
    head = ENTITY_HEAD_RE.match(body)
    if not head:
        return None

    entity_id = _to_int(head.group(1))
    if entity_id is None:
        return None

    owner_id = None
    if owner := ENTITY_OWNER_RE.search(body):
        owner_id = _to_int(owner.group(1))

    dead = False
    if flag := ENTITY_DEAD_RE.search(body):
        dead = flag.group(1).lower() == "true"

    health = None
    if hp := ENTITY_HEALTH_RE.search(body):
        health = _to_int(hp.group(1))

    return EntityListEntry(
        entity_id=entity_id,
        entity_type=head.group(2),
        owner_id=owner_id,
        position=_parse_position(body),
        health=health,
        dead=dead,
    )


def _parse_player_entry(body: str) -> PlayerListEntry | None:
    head = PLAYER_HEAD_RE.match(body)
    if not head:
        return None

    entity_id = _to_int(head.group(1))
    if entity_id is None:
        return None
    name = head.group(2).strip()

    fields = {k.lower(): v.strip() for k, v in KEY_VALUE_RE.findall(body)}

    # `zombies` is the whole point of parsing this line. Without it the entry is useless.
    zombie_kills = _to_int(fields.get("zombies"))
    if zombie_kills is None:
        return None

    platform_id = fields.get("pltfmid") or None
    position = _parse_position(body)

    return PlayerListEntry(
        entity_id=entity_id,
        name=name,
        platform_id=platform_id,
        zombie_kills=zombie_kills,
        player_kills=_to_int(fields.get("players")) or 0,
        deaths=_to_int(fields.get("deaths")) or 0,
        position=position,
        level=_to_int(fields.get("level")),
        health=_to_int(fields.get("health")),
        ping=_to_int(fields.get("ping")),
    )


def parse_line(line: str) -> Event | None:
    """Translate one raw telnet line into an event, or None if it isn't one we care about."""
    try:
        body = strip_prefix(line)
        if not body:
            return None

        if m := GAME_TIME_RE.match(body):
            hour, minute = int(m.group(2)), int(m.group(3))
            if not (0 <= hour < 24 and 0 <= minute < 60):
                return None
            return GameTime(day=int(m.group(1)), hour=hour, minute=minute)

        if body[:1].isdigit() and "id=" in body:
            # Entities first: an `le` line has the same `N. id=NNN,` prefix as an `lp` one, and
            # the player regex would happily read `[type=EntityDrone, ...]` as a player's name.
            if "[type=" in body:
                if entity := _parse_entity_entry(body):
                    return entity
                return None
            if entry := _parse_player_entry(body):
                return entry

        if m := PLAYER_TOTAL_RE.match(body):
            return PlayerListEnd(total=int(m.group(1)))

        # Must come AFTER the `lp` checks: those lines also start with a digit.
        if body[:1].isdigit() and (m := ENTITY_TYPE_RE.match(body)):
            return EntityType(index=int(m.group(1)), name=m.group(2))

        if m := GAME_PREF_RE.match(body):
            return GamePref(name=m.group(1), value=m.group(2).strip())

        if body.startswith("GMSG: "):
            if m := GMSG_JOINED_RE.match(body):
                return PlayerJoined(name=m.group(1))
            if m := GMSG_LEFT_RE.match(body):
                return PlayerLeft(name=m.group(1))
            if m := GMSG_KILLED_RE.match(body):
                return PlayerDied(name=m.group(1), killer=m.group(2))
            if m := GMSG_DIED_RE.match(body):
                return PlayerDied(name=m.group(1))
            return None

        if body.startswith("Chat "):
            if m := CHAT_RE.match(body):
                return ChatMessage(
                    sender=m.group("name"),
                    text=m.group("text"),
                    channel=m.group("chan"),
                    platform_id=m.group("pid") or None,
                    entity_id=_to_int(m.group("eid")),
                )
            return None

        if body.startswith("Time:"):
            if m := STATUS_RE.search(body):
                return ServerStatus(
                    players=int(m.group(1)),
                    zombies=int(m.group(2)),
                    fps=_search_float(STATUS_FPS_RE, body),
                    heap_mb=_search_float(STATUS_HEAP_RE, body),
                    heap_max_mb=_search_float(STATUS_HEAP_MAX_RE, body),
                    rss_mb=_search_float(STATUS_RSS_RE, body),
                )
            return None

        return None
    except Exception:  # noqa: BLE001 - the parser is not allowed to take the bot down
        return None
