"""Async telnet client for the 7DTD server console.

No `telnetlib` (removed in Python 3.13, and 7DTD doesn't negotiate real telnet options anyway
— it's a plain text socket with a password prompt). See decision D3.

Responsibilities, and nothing else:
  * connect, log in, reconnect with exponential backoff
  * turn bytes into lines and hand them to the parser
  * send queued outbound commands

It knows nothing about blood moons.
"""

from __future__ import annotations

import asyncio
import logging

from ..bus import EventBus
from ..config import Config
from .events import CommandRejected, ConnectionEstablished, ConnectionLost
from .parser import parse_line

log = logging.getLogger(__name__)

PASSWORD_PROMPT = "Please enter password:"
LOGON_OK = "Logon successful"
LOGON_FAIL = "Password incorrect"

LOGIN_TIMEOUT = 20.0
INITIAL_BACKOFF = 2.0
MAX_BACKOFF = 60.0

# Shapes a 7DTD console complaint takes when it doesn't like a command. Deliberately narrow:
# the log stream is full of routine WRN/ERR noise from the game engine that has nothing to do
# with us, and drowning the real signal would defeat the purpose.
COMMAND_ERROR_MARKERS = (
    "usage:",
    "unknown command",
    "command not found",
    "invalid argument",
    "wrong number of arguments",
    "could not find",
    "unable to parse",
    "executing command",  # 7DTD prefixes command exceptions with this
    # `entity class name 'X' unknown or not allowed to be instantiated`
    "not allowed to be instantiated",
)


class TelnetAuthError(RuntimeError):
    """Wrong telnet password. Retrying won't help, so we don't."""


class TelnetClient:
    def __init__(self, cfg: Config, bus: EventBus) -> None:
        self._cfg = cfg
        self._bus = bus
        self._outbox: asyncio.Queue[str] = asyncio.Queue()
        self._writer: asyncio.StreamWriter | None = None
        self.ready = asyncio.Event()
        self.unparsed_lines = 0
        self.total_lines = 0

    async def send(self, command: str) -> None:
        """Queue a command. Safe to call while disconnected — it goes out on reconnect."""
        await self._outbox.put(command)

    async def run(self) -> None:
        """Connect-and-serve forever, reconnecting on failure."""
        backoff = INITIAL_BACKOFF
        while True:
            try:
                await self._session()
                reason = "el servidor cerró la conexión"
            except TelnetAuthError:
                log.error("Password de telnet incorrecta. Revisa TELNET_PASSWORD en .env.")
                raise
            except asyncio.CancelledError:
                raise
            except (OSError, ConnectionError, TimeoutError) as exc:
                reason = f"{type(exc).__name__}: {exc}"
                log.warning("Conexión telnet perdida (%s)", reason)
            else:
                backoff = INITIAL_BACKOFF

            self.ready.clear()
            self._writer = None
            await self._bus.publish(ConnectionLost(reason=reason))

            log.info("Reintentando conexión en %.0fs…", backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF)

    async def _session(self) -> None:
        log.info("Conectando a telnet %s:%s…", self._cfg.telnet_host, self._cfg.telnet_port)
        reader, writer = await asyncio.open_connection(
            self._cfg.telnet_host, self._cfg.telnet_port
        )
        self._writer = writer
        writer_task: asyncio.Task[None] | None = None
        try:
            await asyncio.wait_for(self._login(reader, writer), timeout=LOGIN_TIMEOUT)
            log.info("Telnet conectado.")
            self.ready.set()
            await self._bus.publish(ConnectionEstablished())

            writer_task = asyncio.create_task(self._writer_loop(writer))
            await self._reader_loop(reader)
        finally:
            if writer_task is not None:
                writer_task.cancel()
            writer.close()
            try:
                await writer.wait_closed()
            except (OSError, ConnectionError):
                pass

    async def _login(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Wait for the password prompt and answer it.

        The prompt does NOT necessarily end in a newline, so we inspect the raw buffer rather
        than reading line by line. With an empty password (7DTD allows that, but only binds to
        127.0.0.1) there is no prompt at all, so we return immediately.
        """
        if not self._cfg.telnet_password:
            log.info("Sin password de telnet: se asume acceso local sin prompt.")
            return

        buffer = ""
        sent = False
        while True:
            chunk = await reader.read(4096)
            if not chunk:
                raise ConnectionError("el servidor cerró la conexión durante el login")
            buffer += chunk.decode("utf-8", errors="replace")

            if LOGON_FAIL in buffer:
                raise TelnetAuthError(LOGON_FAIL)
            if LOGON_OK in buffer:
                return
            if not sent and PASSWORD_PROMPT in buffer:
                writer.write(f"{self._cfg.telnet_password}\r\n".encode())
                await writer.drain()
                sent = True
                buffer = ""

    async def _writer_loop(self, writer: asyncio.StreamWriter) -> None:
        while True:
            command = await self._outbox.get()
            try:
                log.debug(">> %s", command)
                writer.write(f"{command}\r\n".encode())
                await writer.drain()
            except (OSError, ConnectionError) as exc:
                # Put it back: the reconnect will flush it.
                await self._outbox.put(command)
                log.debug("No se pudo enviar %r (%s); se reintentará al reconectar", command, exc)
                return

    async def _reader_loop(self, reader: asyncio.StreamReader) -> None:
        buffer = b""
        while True:
            chunk = await reader.read(4096)
            if not chunk:
                return  # clean EOF → run() reconnects
            buffer += chunk
            while b"\n" in buffer:
                raw, buffer = buffer.split(b"\n", 1)
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    await self._handle_line(line)

    async def _handle_line(self, line: str) -> None:
        self.total_lines += 1
        log.debug("<< %s", line)
        event = parse_line(line)
        if event is None:
            self.unparsed_lines += 1
            await self._surface_command_error(line)
            return
        await self._bus.publish(event)

    async def _surface_command_error(self, line: str) -> None:
        """Shout when the server rejects one of our commands.

        The bot fires commands into the socket and never waits for a reply — there's no
        request/response correlation in this protocol. Which meant that for a while, a command
        the server flat-out refused produced exactly nothing: no error, no warning, no clue.
        The apocalypse spent a whole horde "spawning" 120 zombies that the server was quietly
        throwing away.

        So: any line that looks like a console complaint gets logged at WARNING. It's a
        heuristic on a stream we don't control, so it can misfire — but a false warning costs a
        log line, and a missed one costs a night.
        """
        lowered = line.lower()
        if any(marker in lowered for marker in COMMAND_ERROR_MARKERS):
            log.warning("El servidor rechazó un comando: %s", line.strip())
            # Published, not just logged: the apocalypse spawner uses these to learn which
            # zombie classes the server refuses to instantiate, and stop picking them.
            await self._bus.publish(CommandRejected(text=line.strip()))
