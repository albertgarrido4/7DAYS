from __future__ import annotations

import asyncio
import sys

from .app import main
from .config import ConfigError


def run() -> None:
    try:
        asyncio.run(main())
    except ConfigError as exc:
        print(f"Error de configuración: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    except KeyboardInterrupt:
        print("\nAdiós.")


if __name__ == "__main__":
    run()
