# Arquitectura

## Principio rector

El telnet es una fuente **sucia, asíncrona y que se cae**. Todo lo demás debe estar aislado de
esa suciedad. De ahí las tres capas:

```
┌─ transporte ──────────────────────────────────────────────┐
│  telnet/client.py    socket asyncio, login, reconexión     │
│  telnet/poller.py    gt cada 30s · lp cada 3s              │
│  telnet/executor.py  commands.* → strings de telnet        │
└───────────────────────────┬───────────────────────────────┘
                            │ str (líneas crudas)
┌─ traducción ──────────────▼───────────────────────────────┐
│  telnet/parser.py   línea cruda → Event tipado (o None)    │
│  telnet/events.py   ChatMessage, PlayerListEntry, GameTime…│
└───────────────────────────┬───────────────────────────────┘
                            │ Event
┌─ dominio ─────────────────▼───────────────────────────────┐
│  bus.py               pub/sub asíncrono                    │
│  domain/bloodmoon.py  máquina de estados de la horda       │
│  domain/teleport.py   !sethome / !home / !back + warmup    │
│  domain/restart.py    aviso del reinicio (reloj real)      │
│  domain/stats.py      snapshots, deltas, registro jugadores│
│  storage/db.py        SQLite: hordas, casas, muertes       │
└──────────┬────────────────────────────┬───────────────────┘
           │ BloodMoonEnded…            │ commands.Say / TeleportPlayer
┌─ salidas ▼────────────────┐           │
│  bot/publisher.py Discord │           └──▶ vuelve a telnet/executor.py
│  bot/embeds.py    embeds  │
│  game/chat.py     say     │
└───────────────────────────┘
```

Las flechas de dependencia van **solo hacia abajo**. `domain/` no importa `discord` ni
`telnet.client`. `telnet/` no importa `domain/`. Esto es lo que permite testear todo sin red,
sin Discord y sin juego.

**Los comandos salientes son la excepción aparente, y por eso existe `commands.py` en la raíz**
(decisión D10): el dominio publica una *intención* (`Say`, `TeleportPlayer`,
`RequestPlayerList`) y `telnet/executor.py` es lo único que la traduce a un string de telnet.
Si el dominio llamase al cliente directamente tendrías un import circular (ya pasó con el
poller) y la lógica de teleports dejaría de ser testeable.

`models.py` (con `Position`) también vive en la raíz por lo mismo: lo necesitan las dos capas.

## EventBus

`bus.py` — pub/sub mínimo, en memoria, asíncrono.

- `bus.subscribe(EventType, handler)` — `handler` es una corrutina.
- `await bus.publish(event)` — llama a todos los handlers suscritos al tipo exacto.
- **Un handler que lanza excepción se loguea y no tumba a los demás.** El bot no puede morir
  porque un embed de Discord falle.

## Poller

`telnet/poller.py` manda comandos periódicamente. Las respuestas llegan por el mismo stream y
las recoge el parser normal (no hay correlación petición/respuesta).

| Comando | Frecuencia | De qué depende |
|---|---|---|
| `gt` | 30 s | La máquina de estados de la horda |
| `lp` | **3 s** | Ranking de kills · posición de muerte (`!back`) · detección de movimiento en el warmup |

`lp` va rápido porque tres cosas distintas dependen de su frescura, y todas se degradan **en
silencio** si lo subes. Ver decisión D7.

Además, el warmup de un teleport **fuerza** un `lp` fuera de cadencia
(`commands.RequestPlayerList`): una posición de hace 3 segundos es justo lo bastante vieja como
para no ver el movimiento que el warmup existe para detectar.

## Máquina de estados de la Blood Moon

`domain/bloodmoon.py`. Estados:

```
IDLE ──(faltan ≤ N días)──▶ WARNED ──(día horda, hora ≥ 22:00)──▶ ACTIVE
  ▲                                                                  │
  └──────────────────(hora ≥ 04:00 del día siguiente)────────────────┘
                              publica BloodMoonEnded
```

Se alimenta **solo de eventos `GameTime`** (del `gt`). La hora del juego es la única señal
fiable y monótona que tenemos.

Transiciones:
- **`ACTIVE` al entrar**: guarda `baseline` = snapshot de `zombies=N` por jugador
  (del último `PlayerList` recibido). Empieza a contar muertes de jugadores.
- **`ACTIVE` al salir**: `delta = snapshot_final - baseline` por jugador → ranking.

### Casos borde que ya están contemplados (no los rompas)

- **Jugador que entra a mitad de horda**: no tiene baseline → su baseline es su primer
  snapshot visto *dentro* de la horda. Cuenta solo lo que mate desde que entró.
- **Jugador que se va a mitad de horda**: se usa su último snapshot conocido. No desaparece
  del ranking.
- **El bot arranca con la horda ya empezada**: no hay baseline fiable → la horda se marca
  como `partial=True` y el informe lo dice explícitamente en vez de mentir con números malos.
- **El telnet se cae a mitad de horda**: al reconectar, el poller vuelve a llenar snapshots.
  El baseline sobrevive porque vive en memoria del tracker, no en el cliente.
- **`BloodMoonRange > 0`**: el día exacto **no es predecible**. El aviso se emite como
  ventana ("entre el día 19 y el 21") y el inicio real se detecta igualmente por hora.
- **Contador que baja** (wipe, jugador nuevo con mismo nombre): un delta negativo se
  normaliza a 0, nunca se muestra en negativo.

## Persistencia

SQLite, dos tablas:

- `bloodmoons(id, day, started_at, ended_at, partial)`
- `bloodmoon_kills(bloodmoon_id, player_id, player_name, kills, deaths)`

`player_id` es el `pltfmid` (Steam ID) cuando está disponible: el nombre puede cambiar.
Sirve para el histórico y para un futuro leaderboard de temporada.

## Identidad de jugador

Clave canónica: **`pltfmid`** (ej. `Steam_76561198...`). El nombre es solo para mostrar.
Si una versión del server no da `pltfmid` en `lp`, se cae a `entity_id` dentro de la sesión y
se marca la identidad como no persistente (`PlayerKey.is_stable == False`).
