# 7DTD Blood Moon Bot

Bot de Discord para un servidor privado de **7 Days to Die**. Se engancha al telnet del
servidor, lee el stream de logs y publica en un canal:

- 🌕 **Avisos de Blood Moon** — faltan 2 días → falta 1 día → esta noche → queda 1 hora → ¡ha empezado!
- 📊 **Informe post-horda** — ranking de kills de zombis, muertes y duración, al terminar la horda.

## Cómo funciona (y por qué importa)

El telnet de 7DTD **no emite un evento cuando alguien mata un zombi**. Lo único que hay es el
contador acumulado `zombies=N` que devuelve el comando `lp`. Así que el ranking de la horda es
un **delta**: se hace una foto de los contadores a las 22:00, otra a las 04:00, y se restan.

Todo lo demás del diseño sale de ahí. Está explicado en
[.claude/context/architecture.md](.claude/context/architecture.md) y
[.claude/memory/decisions.md](.claude/memory/decisions.md).

```
telnet.client  →  telnet.parser  →  EventBus  →  domain.bloodmoon  →  bot.publisher
  (socket)        (líneas→eventos)   (pub/sub)   (máquina estados)     (embeds Discord)
                                          ↑
                                    telnet.poller
                                  (gt / lp periódicos)
```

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
pytest                                                  # 55 tests, sin red
ruff check .
python -m sevendays_bot.tools.replay samples/example.log --stats
```

Los tests **nunca** tocan el servidor: el parser se prueba con strings y la máquina de estados
con secuencias de `(día, hora)`.

## Estado

| | |
|---|---|
| ✅ | Avisos de blood moon (con ventana si `BloodMoonRange > 0`) |
| ✅ | Informe post-horda con ranking, MVP, muertes y duración |
| ✅ | Reconexión automática del telnet con backoff |
| ✅ | Histórico en SQLite (base para un leaderboard de temporada) |
| ⏳ | Puente de chat juego ↔ Discord |
| ⏳ | Slash commands (`/players`, `/time`, `/nextbloodmoon`) |
| ⏳ | Leaderboard acumulado (la query ya está en `storage/db.py`) |
