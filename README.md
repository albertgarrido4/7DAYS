# 7DTD Bot

Bot para un servidor privado de **7 Days to Die**. Se engancha al telnet del servidor, lee el
stream de logs y actúa sobre dos salidas: **Discord** y el **chat del propio juego**.

| | Discord | Chat del juego |
|---|---|---|
| 🌕 Avisos de Blood Moon (2 días → 1 día → esta noche → 1 hora → ¡empezó!) | embed | texto |
| 📊 Informe post-horda con ranking de kills | ranking completo | podio (top 3) |
| 🔄 Aviso del reinicio diario de las 09:00 | embed | texto |
| 🏠 `!sethome` · `!home` · `!back` | — | ✅ |

> El bot **avisa** del reinicio, pero **no lo ejecuta**. De reiniciar se encarga tu cron/panel.
> Un bot que puede tirar el servidor acabará tirándolo por accidente.

## Las tres cosas que el telnet NO te da

Casi todo el diseño sale de aquí:

| No existe en el telnet | Cómo lo conseguimos igual |
|---|---|
| Un evento de "zombi matado" | El **delta** del contador `zombies=N` de `lp` entre las 22:00 y las 04:00 |
| Las coordenadas al morir (`GMSG: Player 'X' died` solo trae el nombre) | La última posición vista en `lp` antes de morir → de ahí sale `!back` |
| Un evento de daño | La **caída** de `health=N` en `lp` durante el warmup del teleport |

Por eso `lp` se sondea cada **3 segundos**: las tres cosas dependen de su frescura. Está todo
razonado en [.claude/memory/decisions.md](.claude/memory/decisions.md).

```
telnet.client ──▶ telnet.parser ──▶ EventBus ──▶ domain.bloodmoon ──┐
  (socket)        (líneas→eventos)   (pub/sub)   domain.teleport    ├─▶ bot.publisher (Discord)
      ▲                                          domain.restart     └─▶ game.chat     (say)
      │                                                │
telnet.executor ◀───────── commands.Say / TeleportPlayer / RequestPlayerList
```

## Teleports

| Comando | Qué hace |
|---|---|
| `!sethome` | Guarda tu posición actual como tu casa (persiste en SQLite) |
| `!home` | Te lleva a tu casa |
| `!back` | Te lleva a donde moriste |
| `!tp` | Ayuda |

Los TP **no son instantáneos**: hay una cuenta atrás de 5 segundos y **se cancelan si te mueves
o si te golpean**. Es lo que impide usar `!home` para escapar de una horda o de una caída.

Configurable en `.env`: `TELEPORT_WARMUP`, `TELEPORT_TOLERANCE`, `TELEPORT_COOLDOWN` y
`TELEPORT_BLOCK_HOME_IN_BLOODMOON` / `TELEPORT_BLOCK_BACK_IN_BLOODMOON` (por defecto los
teleports **sí** están permitidos durante la horda).

## Puesta en marcha

### 1. Servidor de 7DTD

En `serverconfig.xml`:

```xml
<property name="TelnetEnabled"  value="true"/>
<property name="TelnetPort"     value="8081"/>
<property name="TelnetPassword" value="una-password-larga"/>
```

> ⚠️ El telnet da **control total** del servidor. No lo expongas a internet abierto: limítalo
> por firewall a la IP donde corra el bot, o mejor, corre el bot en la misma máquina y usa
> `127.0.0.1`.

### 2. Bot de Discord

Ver [.claude/context/discord-setup.md](.claude/context/discord-setup.md). Resumen: creas la
app, copias el token, invitas al bot con permisos de *Send Messages* + *Embed Links*.

### 3. Instalar y arrancar

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -e ".[dev]"

copy .env.example .env          # y rellena los valores
python -m sevendays_bot
```

Con Docker:

```bash
docker compose up -d
docker compose logs -f
```

## Verificar el parser contra TU servidor

Los formatos de línea del telnet **cambian entre versiones de 7DTD**. Los regex de este repo
están escritos contra los formatos estándar pero **aún no se han validado contra tu servidor**.
Antes de fiarte de un informe, haz esto:

```bash
# 1. Captura 5 minutos de stream real
python -m sevendays_bot.tools.sniff --out samples/live.log --duration 300

# 2. Pásalo por el parser y mira qué reconoce y qué no
python -m sevendays_bot.tools.replay samples/live.log --stats
```

Si algo importante (`Day X, HH:MM`, las líneas de `lp`) aparece en "no reconocidas", hay que
ajustar el regex. El proceso está en [.claude/skills/telnet-parsing/SKILL.md](.claude/skills/telnet-parsing/SKILL.md).

También puedes arrancar el bot con `DRY_RUN=true` en `.env`: parsea y loguea todo pero no
publica nada en Discord.

## Desarrollo

```bash
pytest                                                  # 82 tests, sin red
ruff check .
python -m sevendays_bot.tools.replay samples/example.log --stats
```

Los tests **nunca** tocan el servidor ni el juego: el parser se prueba con strings, la máquina
de estados con secuencias de `(día, hora)` y los teleports contra un `FakeServer` que responde
a los `lp` con posiciones y vida guionizadas.

## Estado

| | |
|---|---|
| ✅ | Avisos de blood moon (con ventana si `BloodMoonRange > 0`) |
| ✅ | Informe post-horda con ranking, MVP, muertes y duración |
| ✅ | Los mismos avisos replicados en el chat del juego |
| ✅ | Aviso del reinicio diario (hora real, con zona horaria) |
| ✅ | Teleports con warmup y cancelación por movimiento/daño |
| ✅ | Reconexión automática del telnet con backoff |
| ✅ | Histórico en SQLite (hordas, casas, muertes) |
| ⏳ | Puente de chat juego ↔ Discord |
| ⏳ | Slash commands (`/players`, `/time`, `/nextbloodmoon`) |
| ⏳ | Leaderboard acumulado (la query ya está en `storage/db.py`) |
