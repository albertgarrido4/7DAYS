"""A minimal in-memory async pub/sub bus.

Keeps the telnet layer, the domain and Discord from importing each other. Handlers are
coroutines; a handler that raises is logged and isolated — one broken Discord embed must not
take down the log ingestion.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

log = logging.getLogger(__name__)

E = TypeVar("E")
Handler = Callable[[Any], Awaitable[None]]


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[type, list[Handler]] = defaultdict(list)

    def subscribe(self, event_type: type[E], handler: Callable[[E], Awaitable[None]]) -> None:
        self._handlers[event_type].append(handler)  # type: ignore[arg-type]

    async def publish(self, event: Any) -> None:
        handlers = self._handlers.get(type(event), ())
        if not handlers:
            return
        results = await asyncio.gather(
            *(h(event) for h in handlers), return_exceptions=True
        )
        for handler, result in zip(handlers, results, strict=True):
            if isinstance(result, BaseException):
                log.exception(
                    "El handler %s falló procesando %s",
                    getattr(handler, "__qualname__", handler),
                    type(event).__name__,
                    exc_info=result,
                )
