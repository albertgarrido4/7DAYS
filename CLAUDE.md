# 7DTD Discord Bot

Bot para un servidor privado de **7 Days to Die**. Se conecta al **telnet** del servidor,
parsea el stream de logs y actúa sobre dos salidas: **Discord** y el **chat del propio juego**.

| | Discord | Chat del juego |
|---|---|---|
| Avisos de Blood Moon (faltan N días → esta noche → 1 hora → ¡empezó!) | ✅ embed | ✅ texto (rojo) |
| Informe post-horda con ranking de kills | ✅ embed completo | ✅ podio (top 3) |
| Recompensas de objetos al top 3 de cada horda (`give`) | — | ✅ + guardado si offline |
| Aviso de reinicio diario (09:00, hora real) | ✅ embed | ✅ texto |
| Estadísticas rotativas cada 30 min + hitos de kills | — | ✅ |
| Bienvenida aleatoria al entrar | — | ✅ |
| `!sethome` / `!home` / `!back` / `!dron` | — | ✅ privado, con countdown |
| `!vendedor` (reset tienda) / `!atrasar` (posponer horda) / `!help` | — | ✅ |

El bot **avisa** del reinicio pero **no lo ejecuta** (decisión D9).

Además saca al **terminal** (ni Discord ni chat) un resumen de salud del proceso del juego cada
`MONITOR_INTERVAL` (10 min): RSS (≈ RAM en uso), FPS (proxy de CPU) y heap de Mono, leídos de la
línea `Time:` del servidor (`domain/monitor.py`). El bot corre **fuera** de la máquina del
servidor, así que la CPU% y la RAM total del equipo no son visibles por telnet.

## Stack

- Python 3.11+ · `discord.py` · `asyncio` (telnet en crudo, **no** `telnetlib`: eliminado en 3.13)
- SQLite vía `aiosqlite`: hordas, casas (`!sethome`) y posiciones de muerte (`!back`)
- Config 100% por variables de entorno (`.env`), sin credenciales en el repo

## Las cuatro cosas que el telnet NO te da

Casi todo el diseño sale de aquí. **Si no lo tienes presente, romperás algo en silencio.**

| No existe | Cómo lo conseguimos igual |
|---|---|
| Evento de "zombi matado" | Delta del contador `zombies=N` de `lp` entre las 22:00 y las 04:00 |
| Coordenadas al morir (`GMSG: Player 'X' died` solo trae el nombre) | Última posición vista en `lp` antes de la muerte |
| Evento de daño | Caída de `health=N` en `lp` entre el inicio y el fin del warmup |
| Tiempo con vida | Se acumula: cada `lp` suma el tiempo transcurrido; morir lo resetea |

Por eso `PLAYER_POLL_INTERVAL` está en **3 segundos**: todo depende de la frescura de `lp`.
Subirlo las degrada a la vez.

Y una más, que no es de parseo pero muerde igual: **`lp` solo lista a los jugadores ONLINE.**
Cualquier ranking histórico tiene que salir de `player_stats` (SQLite), no de `lp`, o quien no
esté conectado en ese momento desaparece de la tabla.

## Arquitectura

```
telnet.client ──▶ telnet.parser ──▶ EventBus ──▶ domain.bloodmoon ──┐
  (socket)        (líneas→eventos)   (pub/sub)   domain.teleport    ├─▶ bot.publisher (Discord)
      ▲                                          domain.restart     └─▶ game.chat     (say)
      │                                                │
telnet.executor ◀───────── commands.Say / TeleportPlayer / RequestPlayerList
```

Las flechas de dependencia van **solo hacia abajo**: `domain/` no importa `discord` ni
`telnet/`; `telnet/` no importa `domain/`. Los comandos salientes viajan por el bus como
eventos (decisión D10) — **nunca** llames al cliente de telnet desde el dominio.

Detalle en [.claude/context/architecture.md](.claude/context/architecture.md).

## Reglas del proyecto

- **Nunca inventes formatos de línea del telnet.** Cambian entre versiones. Todo regex nuevo se
  valida contra una muestra real en `samples/` y se cubre con un test. Sin muestra → márcalo
  `UNVERIFIED` y dilo.
- **El parser nunca revienta.** Línea desconocida → `None`, no excepción.
- **Todo lo que salga hacia `say` pasa por `sanitise_say()`.** Un `"` en un nick es inyección
  de comandos en la consola del servidor.
- **Ante la duda, no teletransportes** (decisión D8): si no se puede verificar el warmup, se
  cancela. Un fallo del parser no puede convertirse en un exploit.
- Los tests no tocan la red ni el juego: fixtures de texto y un `FakeServer`.
- Mensajes de Discord y del juego: **castellano**. Código, nombres y commits: inglés.

## Comandos

| Acción | Comando |
|---|---|
| Instalar | `pip install -e ".[dev]"` |
| Arrancar | `python -m sevendays_bot` |
| Tests (82, sin red) | `pytest` |
| Lint | `ruff check .` |
| Replay de un log sin Discord | `python -m sevendays_bot.tools.replay samples/example.log --stats` |
| Capturar telnet real | `python -m sevendays_bot.tools.sniff --out samples/live.log` |

## Contexto adicional

- [.claude/context/telnet-protocol.md](.claude/context/telnet-protocol.md) — protocolo y formatos (con nivel de confianza por cada uno)
- [.claude/context/architecture.md](.claude/context/architecture.md) — módulos, eventos, flujo
- [.claude/context/discord-setup.md](.claude/context/discord-setup.md) — app, intents, permisos
- [.claude/memory/decisions.md](.claude/memory/decisions.md) — 10 decisiones de diseño y su porqué
- Skills: `telnet-parsing`, `bloodmoon-logic`, `teleport-system`
