"""Replay a captured telnet log through the real parser and the real blood moon tracker.

No network, no Discord. This is how you develop and debug the parser:

    python -m sevendays_bot.tools.replay samples/example.log --verbose

It prints the domain events that *would* have been posted to Discord, and tells you which
lines the parser didn't recognise (grouped, so 4000 `Time:` lines don't drown the output).
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from collections import Counter
from pathlib import Path

from ..bus import EventBus
from ..config import Config
from ..domain.bloodmoon import BloodMoonTracker
from ..domain.events import (
    BloodMoonEnded,
    BloodMoonForecast,
    BloodMoonImminent,
    BloodMoonStarted,
    BloodMoonTonight,
)
from ..telnet.parser import parse_line, strip_prefix

DOMAIN_EVENTS = (
    BloodMoonForecast,
    BloodMoonTonight,
    BloodMoonImminent,
    BloodMoonStarted,
    BloodMoonEnded,
)


def _shape(line: str) -> str:
    """Collapse a line to its 'shape' so similar noise groups together."""
    body = strip_prefix(line)
    body = re.sub(r"\d+", "#", body)
    body = re.sub(r"\s+", " ", body).strip()
    return body[:70]


async def replay(path: Path, *, verbose: bool, stats: bool) -> None:
    cfg = Config.from_env(require_discord=False)
    bus = EventBus()
    tracker = BloodMoonTracker(bus, cfg)
    tracker.register()

    async def announce(event: object) -> None:
        print(f"  >> \033[1;35m{type(event).__name__}\033[0m: {event}")

    for event_type in DOMAIN_EVENTS:
        bus.subscribe(event_type, announce)

    recognised: Counter[str] = Counter()
    unknown: Counter[str] = Counter()
    total = 0

    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        total += 1
        event = parse_line(line)
        if event is None:
            unknown[_shape(line)] += 1
            continue
        recognised[type(event).__name__] += 1
        if verbose:
            print(f"\033[2m{line[:100]}\033[0m\n   -> {event}")
        await bus.publish(event)

    print(f"\n{'-' * 70}\n{total} líneas procesadas\n")
    print("Reconocidas:")
    for name, count in recognised.most_common():
        print(f"  {count:6d}  {name}")

    if stats or not recognised:
        print("\nNo reconocidas (agrupadas por forma):")
        for shape, count in unknown.most_common(20):
            print(f"  {count:6d}  {shape}")

    unknown_total = sum(unknown.values())
    print(f"\n{unknown_total}/{total} líneas sin reconocer "
          f"({unknown_total / total * 100:.0f}%) — mucho de esto es ruido normal.")


def main() -> None:
    # Player names are UTF-8 and the Windows console defaults to cp1252, which would blow up
    # mid-report on the first accented character.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logfile", type=Path)
    parser.add_argument("-v", "--verbose", action="store_true", help="imprime línea a línea")
    parser.add_argument("--stats", action="store_true", help="lista las líneas no reconocidas")
    args = parser.parse_args()

    if not args.logfile.exists():
        raise SystemExit(f"No existe: {args.logfile}")

    asyncio.run(replay(args.logfile, verbose=args.verbose, stats=args.stats))


if __name__ == "__main__":
    main()
