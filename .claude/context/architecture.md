# Arquitectura

## Principio rector

El telnet es una fuente **sucia, asíncrona y que se cae**. Todo lo demás debe estar aislado de
esa suciedad. De ahí las tres capas:

```
┌─ transporte ──────────────────────────────────────────────┐
│  telnet/client.py   socket asyncio, login, reconexión con  │
│                     backoff, cola de comandos salientes    │
└───────────────────────────┬───────────────────────────────┘
                            │ str (líneas crudas)
┌─ traducción ──────────────▼───────────────────────────────┐
│  telnet/parser.py   línea cruda → Event tipado (o None)    │
│  telnet/events.py   dataclasses: ChatMessage, PlayerList…  │
└───────────────────────────┬───────────────────────────────┘
                            │ Event
┌─ dominio ─────────────────▼───────────────────────────────┐
│  bus.py             pub/sub asíncrono                      │
│  domain/bloodmoon.py  máquina de estados de la horda       │
│  domain/stats.py    snapshots y deltas de kills            │
│  storage/db.py      SQLite (hordas + participaciones)      │
└───────────────────────────┬───────────────────────────────┘
                            │ BloodMoonStarted / BloodMoonEnded…
┌─ presentación ────────────▼───────────────────────────────┐
│  bot/cogs/*.py      suscriptores que postean en Discord    │
│  bot/embeds.py      construcción de los embeds             │
└───────────────────────────────────────────────────────────┘
```

Las flechas van **solo hacia abajo**. `domain/` no importa `discord`. `telnet/` no importa
`domain/`. Esto es lo que permite testear todo sin red y sin Discord.

## EventBus

`bus.py` — pub/sub mínimo, en memoria, asíncrono.

- `bus.subscribe(EventType, handler)` — `handler` es una corrutina.
- `await bus.publish(event)` — llama a todos los handlers suscritos al tipo exacto.
- **Un handler que lanza excepción se loguea y no tumba a los demás.** El bot no puede morir
  porque un embed de Discord falle.

## Poller

`telnet/poller.py` manda comandos periódicamente. Las respuestas llegan por el mismo stream y
las recoge el parser normal:

| Comando | Frecuencia normal | Durante la horda |
|---|---|---|
| `gt` | cada 30 s | cada 30 s |
| `lp` | cada 60 s | cada 30 s |

`lp` se sondea más a menudo durante la horda para que el snapshot final esté lo más pegado
posible al minuto de cierre (si un jugador se desconecta antes del final, su último snapshot
conocido es el que cuenta).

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
