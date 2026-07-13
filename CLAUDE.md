# 7DTD Discord Bot

Bot de Discord para un servidor privado de **7 Days to Die**. Se conecta al **telnet** del
servidor, parsea el stream de logs y publica en Discord:

1. **Avisos de Blood Moon** (faltan N días → esta noche → ha empezado).
2. **Informe post-horda**: ranking de kills de zombis por jugador, muertes, duración.

## Stack

- Python 3.11+ · `discord.py` · `asyncio` (telnet en crudo, **no** `telnetlib`: eliminado en 3.13)
- SQLite vía `aiosqlite` para persistir hordas y stats
- Config 100% por variables de entorno (`.env`), sin credenciales en el repo

## Arquitectura (resumen)

```
telnet.client  →  telnet.parser  →  EventBus  →  domain.bloodmoon  →  bot.cogs
 (socket)         (líneas→eventos)   (pub/sub)    (máquina estados)    (embeds Discord)
                                          ↑
                                    telnet.poller
                                 (gt / lp cada N seg)
```

Detalle completo en [.claude/context/architecture.md](.claude/context/architecture.md).

## Reglas del proyecto

- **Nunca inventes formatos de línea del telnet.** El formato varía entre versiones de 7DTD.
  Todo regex nuevo se valida contra una muestra real en `samples/` y se cubre con un test en
  `tests/test_parser.py`. Si no hay muestra, márcalo como `UNVERIFIED` y dilo.
- **El parser nunca revienta.** Una línea desconocida se ignora (y se cuenta en métricas),
  no lanza excepción. Un `INF`/`WRN` raro no puede tirar el bot.
- **Las kills de zombis NO vienen como evento en el log.** Se obtienen del contador
  `zombies=N` del comando `lp` y se calcula el *delta* entre inicio y fin de horda.
  Ver [.claude/context/telnet-protocol.md](.claude/context/telnet-protocol.md).
- Los tests no tocan la red: se testea contra fixtures de texto (`samples/`), nunca contra
  un servidor real.
- Idioma de los mensajes de Discord: **castellano**. Código, nombres y commits: inglés.

## Comandos

| Acción | Comando |
|---|---|
| Instalar | `pip install -e ".[dev]"` |
| Arrancar el bot | `python -m sevendays_bot` |
| Tests | `pytest` |
| Replay de un log sin Discord | `python -m sevendays_bot.tools.replay samples/<fichero>.log` |
| Sniffer del telnet real (a fichero) | `python -m sevendays_bot.tools.sniff --out samples/live.log` |

## Contexto adicional

- [.claude/context/telnet-protocol.md](.claude/context/telnet-protocol.md) — protocolo, comandos y formato de líneas (con nivel de confianza por cada uno)
- [.claude/context/architecture.md](.claude/context/architecture.md) — módulos, eventos, flujo
- [.claude/context/discord-setup.md](.claude/context/discord-setup.md) — crear la app, intents, permisos
- [.claude/memory/decisions.md](.claude/memory/decisions.md) — decisiones de diseño y su porqué
