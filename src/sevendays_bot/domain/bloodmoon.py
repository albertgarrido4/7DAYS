"""Blood moon state machine.

Fed *only* by `GameTime` events. No wall clock, no timers — which is what makes it
deterministic and testable: push a sequence of (day, hour) at it and assert the transitions.

Game rules (7DTD vanilla):
  * The horde falls on days that are multiples of `BloodMoonFrequency` (default 7).
  * It starts at 22:00 and ends at 04:00 *the next day* — it crosses the day rollover.
    The horde of day 7 ends at 04:00 of day 8. This is intentional; don't "fix" it.
  * `BloodMoonRange > 0` randomises the day by ±N. The exact day is then NOT knowable from
    telnet — there's no command for it. We degrade to a window plus corroboration.

See .claude/skills/bloodmoon-logic for the edge cases that are already handled.
"""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime
from enum import Enum, auto

from ..bus import EventBus
from ..config import Config
from ..telnet.events import GamePref, GameTime, PlayerListEntry, ServerStatus
from .events import (
    BloodMoonEnded,
    BloodMoonForecast,
    BloodMoonImminent,
    BloodMoonStarted,
    BloodMoonTonight,
)
from .stats import HordeStats, PlayerRegistry

log = logging.getLogger(__name__)

HORDE_START_HOUR = 22
HORDE_END_HOUR = 4

# Only used to corroborate a horde when BloodMoonRange > 0 makes the day ambiguous.
# Never a trigger on its own — see decision D2.
CORROBORATION_ZOMBIE_COUNT = 20


class State(Enum):
    IDLE = auto()
    ACTIVE = auto()


class ServerPrefs:
    """Game preferences read from `gg` at startup. Defaults match 7DTD vanilla."""

    def __init__(self) -> None:
        self.bloodmoon_frequency = 7
        self.bloodmoon_range = 0
        self.bloodmoon_warning = 8
        self.day_night_length = 60  # real minutes per in-game day

    def apply(self, pref: GamePref) -> None:
        mapping = {
            "bloodmoonfrequency": "bloodmoon_frequency",
            "bloodmoonrange": "bloodmoon_range",
            "bloodmoonwarning": "bloodmoon_warning",
            "daynightlength": "day_night_length",
        }
        attr = mapping.get(pref.name.lower())
        if attr is None:
            return
        try:
            setattr(self, attr, int(float(pref.value)))
        except (TypeError, ValueError):
            log.debug("GamePref %s con valor no numérico: %r", pref.name, pref.value)
            return
        log.info("GamePref %s = %s", pref.name, getattr(self, attr))

    @property
    def real_minutes_per_game_hour(self) -> float:
        return self.day_night_length / 24


class BloodMoonTracker:
    def __init__(self, bus: EventBus, cfg: Config) -> None:
        self._bus = bus
        self._cfg = cfg
        self.prefs = ServerPrefs()
        self.registry = PlayerRegistry()

        self.state = State.IDLE
        self._horde_day: int | None = None
        self._stats: HordeStats | None = None
        self._seen_clock = False
        self._last_time: GameTime | None = None
        self._live_zombies: int | None = None

        # Announcements already made for the upcoming horde. Every alert is emitted exactly
        # once; without this the poller would re-announce on every tick (every 30s).
        self._announced: set[str] = set()
        self._target_day: int | None = None

    def register(self) -> None:
        self._bus.subscribe(GameTime, self.on_game_time)
        self._bus.subscribe(PlayerListEntry, self.on_player_entry)
        self._bus.subscribe(GamePref, self.on_game_pref)
        self._bus.subscribe(ServerStatus, self.on_server_status)

    @property
    def is_active(self) -> bool:
        return self.state is State.ACTIVE

    # ── ingest ──────────────────────────────────────────────────────────────

    async def on_game_pref(self, pref: GamePref) -> None:
        self.prefs.apply(pref)

    async def on_server_status(self, status: ServerStatus) -> None:
        self._live_zombies = status.zombies

    async def on_player_entry(self, entry: PlayerListEntry) -> None:
        self.registry.update(entry)
        if self._stats is not None:
            self._stats.observe(entry)

    async def on_game_time(self, now: GameTime) -> None:
        cold_start = not self._seen_clock
        self._seen_clock = True

        # Game time is monotonic — except when `!atrasar` rewinds it. The once-per-horde
        # announcement set was consumed on the way forward, so without re-arming it the
        # postponed apocalypse would arrive silently: no "esta noche", no "1 hora", nothing.
        if self._last_time is not None and now.total_minutes < self._last_time.total_minutes:
            log.info(
                "El reloj ha retrocedido (%s -> %s): se rearman los avisos de horda.",
                self._last_time, now,
            )
            self._announced.clear()
            self._target_day = None
        self._last_time = now

        if self.state is State.ACTIVE:
            if not self._still_in_horde(now):
                await self._end(now)
            return

        horde_day = self._detect_start(now)
        if horde_day is not None:
            # On a cold start we have no idea what the counters were at 22:00, so we must not
            # pretend the current snapshot is a baseline. Decision D5.
            await self._start(horde_day, trust_baseline=not cold_start)
            return

        await self._maybe_announce(now)

    # ── horde day maths ─────────────────────────────────────────────────────

    @property
    def _enabled(self) -> bool:
        return self.prefs.bloodmoon_frequency > 0

    def is_horde_day(self, day: int) -> bool:
        """An exact multiple of the frequency."""
        return self._enabled and day > 0 and day % self.prefs.bloodmoon_frequency == 0

    def next_horde_day(self, day: int) -> int | None:
        """The next (or current) exact horde day, >= `day`."""
        if not self._enabled or day < 0:
            return None
        freq = self.prefs.bloodmoon_frequency
        return max(freq, math.ceil(day / freq) * freq)

    # ── apocalypse: every Nth horde is a bigger one ──────────────────────────

    @property
    def _apocalypse_period(self) -> int | None:
        """In game days. With freq 7 and every-3-hordes, that's day 21, 42, 63…"""
        every = self._cfg.apocalypse_every_n_hordes
        if not self._enabled or every <= 0:
            return None
        return self.prefs.bloodmoon_frequency * every

    def is_apocalypse_day(self, day: int) -> bool:
        period = self._apocalypse_period
        return bool(period) and day > 0 and day % period == 0

    def next_apocalypse_day(self, day: int) -> int | None:
        period = self._apocalypse_period
        if period is None or day < 0:
            return None
        return max(period, math.ceil(day / period) * period)

    def _is_candidate(self, day: int) -> bool:
        """Could a horde fall on this day, accounting for BloodMoonRange?"""
        if not self._enabled or day <= 0:
            return False
        freq, rng = self.prefs.bloodmoon_frequency, self.prefs.bloodmoon_range
        if rng <= 0:
            return self.is_horde_day(day)
        nearest = round(day / freq) * freq
        return nearest > 0 and abs(day - nearest) <= rng

    def _confirmed(self, day: int) -> bool:
        """For BloodMoonRange > 0 the day is ambiguous; try to corroborate."""
        if self.prefs.bloodmoon_range <= 0:
            return self.is_horde_day(day)
        if self._live_zombies is not None:
            return self._live_zombies >= CORROBORATION_ZOMBIE_COUNT
        # No corroboration signal available → trust only the exact multiple. We'd rather miss
        # a shifted horde than announce one that isn't happening.
        return self.is_horde_day(day)

    def _detect_start(self, now: GameTime) -> int | None:
        if self._is_candidate(now.day) and now.hour >= HORDE_START_HOUR:
            if self._confirmed(now.day):
                return now.day
        # Cold start after midnight, horde already running.
        if self._is_candidate(now.day - 1) and now.hour < HORDE_END_HOUR:
            if self._confirmed(now.day - 1):
                return now.day - 1
        return None

    def _still_in_horde(self, now: GameTime) -> bool:
        """Time-bounds only. Once ACTIVE the horde day is pinned: a dip in the zombie count
        must never be read as 'the horde ended'."""
        day = self._horde_day
        if day is None:
            return False
        if now.day == day:
            return now.hour >= HORDE_START_HOUR
        if now.day == day + 1:
            return now.hour < HORDE_END_HOUR
        return False  # we drifted past it (bot paused, clock jumped) → close it out

    # ── transitions ─────────────────────────────────────────────────────────

    async def _start(self, horde_day: int, *, trust_baseline: bool) -> None:
        # An empty-but-trusted registry ({}) is meaningful: nobody was online at 22:00.
        # `None` means "we don't know", which is a different thing entirely.
        seed = self.registry.snapshot() if trust_baseline else None

        self.state = State.ACTIVE
        self._horde_day = horde_day
        self._stats = HordeStats(
            day=horde_day, started_at=datetime.now(UTC), seed=seed
        )

        partial = self._stats.partial
        if partial:
            log.warning(
                "Horda del día %s detectada ya empezada: sin baseline fiable, "
                "el informe se marcará como parcial.",
                horde_day,
            )
        apocalypse = self.is_apocalypse_day(horde_day)
        log.info(
            "🩸 Blood moon día %s%s: EMPEZADA (%d jugadores)",
            horde_day,
            " [APOCALIPSIS]" if apocalypse else "",
            len(seed or {}),
        )

        await self._bus.publish(
            BloodMoonStarted(
                horde_day=horde_day,
                players_online=len(seed or {}),
                partial=partial,
                is_apocalypse=apocalypse,
            )
        )

    async def _end(self, now: GameTime) -> None:
        stats = self._stats
        horde_day = self._horde_day
        self.state = State.IDLE
        self._horde_day = None
        self._stats = None
        self._announced.clear()
        self._target_day = None

        if stats is None or horde_day is None:  # defensive; shouldn't happen
            return

        report = stats.build_report(
            ended_at=datetime.now(UTC), apocalypse=self.is_apocalypse_day(horde_day)
        )
        log.info(
            "🩸 Blood moon día %s: TERMINADA — %d kills entre %d jugadores%s",
            horde_day,
            report.total_kills,
            len(report.scores),
            " (parcial)" if report.partial else "",
        )
        await self._bus.publish(BloodMoonEnded(report=report))

    # ── announcements ───────────────────────────────────────────────────────

    async def _maybe_announce(self, now: GameTime) -> None:
        target = self.next_horde_day(now.day)
        if target is None:
            return

        if target != self._target_day:
            self._target_day = target
            self._announced.clear()

        days_until = target - now.day
        uncertain = self.prefs.bloodmoon_range > 0
        window = (
            (target - self.prefs.bloodmoon_range, target + self.prefs.bloodmoon_range)
            if uncertain
            else None
        )
        apocalypse = self.is_apocalypse_day(target)
        apocalypse_day = self.next_apocalypse_day(now.day)

        if days_until > 0:
            if days_until in self._cfg.warn_days and self._once(f"warn:{target}:{days_until}"):
                await self._bus.publish(
                    BloodMoonForecast(
                        horde_day=target,
                        days_until=days_until,
                        uncertain=uncertain,
                        window=window,
                        is_apocalypse=apocalypse,
                        apocalypse_day=apocalypse_day,
                        days_until_apocalypse=(
                            apocalypse_day - now.day if apocalypse_day else None
                        ),
                    )
                )
            return

        # days_until == 0 → the horde is tonight (we're not ACTIVE yet, so hour < 22).
        if now.hour >= self._cfg.tonight_hour and self._once(f"tonight:{target}"):
            await self._bus.publish(
                BloodMoonTonight(
                    horde_day=target, uncertain=uncertain, is_apocalypse=apocalypse
                )
            )

        if now.hour >= self._cfg.imminent_hour and self._once(f"imminent:{target}"):
            hours_left = max(0, HORDE_START_HOUR - now.hour)
            await self._bus.publish(
                BloodMoonImminent(
                    horde_day=target,
                    game_hours_left=hours_left,
                    real_minutes_left=hours_left * self.prefs.real_minutes_per_game_hour,
                    is_apocalypse=apocalypse,
                )
            )

    def _once(self, key: str) -> bool:
        """True the first time only. Every new alert MUST go through this or it will spam the
        channel on every poller tick."""
        if key in self._announced:
            return False
        self._announced.add(key)
        return True
