"""Dump the raw telnet stream to a file, to use as a parser fixture.

    python -m sevendays_bot.tools.sniff --out samples/live.log --duration 300

Sends `version`, `gg`, `gt` and `lp` on connect so the capture contains one example of every
command response, then just records whatever the server says.

To ask the server something specific instead — "does this command exist? what does it print?" —
pass `--command`, repeatable:

    python -m sevendays_bot.tools.sniff --command "help le" --command "le" --duration 15

That's the answer to every "I don't know what this server does" question in this project, and
it beats guessing. See decision D11: the server's help lies, but the server's output doesn't.

Whatever you pass is sent verbatim, so it will happily run a destructive command if you tell it
to. Stick to reads unless you mean it.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from pathlib import Path

from ..config import Config
from ..telnet.client import LOGON_OK, PASSWORD_PROMPT

PROBE_COMMANDS = ["version", "gg", "gt", "lp"]


async def sniff(
    cfg: Config, out: Path, duration: float, commands: Sequence[str] = PROBE_COMMANDS
) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"Conectando a {cfg.telnet_host}:{cfg.telnet_port}…")
    reader, writer = await asyncio.open_connection(cfg.telnet_host, cfg.telnet_port)

    lines = 0
    with out.open("w", encoding="utf-8") as fh:
        try:
            buffer = b""
            logged_in = not cfg.telnet_password
            probed = False
            deadline = asyncio.get_running_loop().time() + duration

            while asyncio.get_running_loop().time() < deadline:
                remaining = deadline - asyncio.get_running_loop().time()
                try:
                    chunk = await asyncio.wait_for(reader.read(4096), timeout=remaining)
                except TimeoutError:
                    break
                if not chunk:
                    print("El servidor cerró la conexión.")
                    break

                buffer += chunk
                if not logged_in and PASSWORD_PROMPT in buffer.decode("utf-8", "replace"):
                    writer.write(f"{cfg.telnet_password}\r\n".encode())
                    await writer.drain()
                    buffer = b""
                    continue

                while b"\n" in buffer:
                    raw, buffer = buffer.split(b"\n", 1)
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    if not logged_in and LOGON_OK in line:
                        logged_in = True
                    fh.write(line + "\n")
                    lines += 1
                    print(line)

                if logged_in and not probed:
                    probed = True
                    for command in commands:
                        print(f"\n>>> {command}")
                        writer.write(f"{command}\r\n".encode())
                    await writer.drain()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (OSError, ConnectionError):
                pass

    print(f"\n{lines} líneas guardadas en {out}")
    print(f"Ahora: python -m sevendays_bot.tools.replay {out} --stats")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("samples/live.log"))
    parser.add_argument("--duration", type=float, default=120.0, help="segundos a capturar")
    parser.add_argument(
        "--command",
        action="append",
        dest="commands",
        metavar="CMD",
        help="comando a enviar al conectar (repetible). Sustituye a los de por defecto.",
    )
    args = parser.parse_args()

    cfg = Config.from_env(require_discord=False)
    try:
        asyncio.run(sniff(cfg, args.out, args.duration, args.commands or PROBE_COMMANDS))
    except KeyboardInterrupt:
        # Ctrl+C is the normal way to stop a capture early. Don't dump a traceback for it.
        print("\nCaptura interrumpida.")


if __name__ == "__main__":
    main()
