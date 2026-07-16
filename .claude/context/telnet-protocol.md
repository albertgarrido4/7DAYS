# Protocolo Telnet de 7 Days to Die

> **Nivel de confianza.** Cada formato lleva una etiqueta:
> `VERIFIED` = confirmado contra una muestra real en `samples/`.
> `LIKELY` = formato estándar y estable entre versiones, pero **aún sin muestra propia**.
> `UNVERIFIED` = hay que confirmarlo contra el servidor antes de fiarse.
>
> Al validar algo contra el servidor real, **actualiza la etiqueta aquí** y añade el caso a
> `tests/test_parser.py`.

## Servidor de referencia

**7 Days to Die V 3.0.0 (b259)**, dedicado, con `TFP_Harmony` + `TFP_CommandExtensions`.
Capturado el 2026-07-13. Las líneas literales están congeladas en `tests/test_parser.py`
(bloque "Líneas REALES del servidor").

Detalles de esta versión que sorprenden:

- **`lp` numera desde `0.`**, no desde `1.`.
- **La vida no tiene tope 100** (`health=300` en un jugador de nivel 279). Nunca asumas un
  máximo: la detección de daño compara si la vida **baja**, no contra un valor fijo.

### Estado de la verificación

**Todo el protocolo está validado en vivo** contra este servidor (2026-07-13):

| | Cómo se comprobó |
|---|---|
| ✅ `gt`, `gg`, `lp` (con `pos` y `health`), `Time: ... Ply/Zom` | Captura con `sniff` + `replay` |
| ✅ Líneas de `Chat` → comandos `!sethome` / `!home` / `!back` / `!tp` | Sesión con `DRY_RUN=true` |
| ✅ `GMSG: Player 'X' died` → posición de muerte del caché de `lp` | Sesión con `DRY_RUN=true` |
| ✅ Ciclo de horda completo con el delta de kills correcto | Saltando el reloj con `settime` |
| ✅ **`say`** y **`teleportplayer`** ejecutados de verdad | Sesión con `DISCORD_ENABLED=false` |

Las líneas literales están congeladas en `tests/test_parser.py`. Si una actualización de 7DTD
cambia un formato, saltará ahí.

## Conexión

En `serverconfig.xml` del servidor:

```xml
<property name="TelnetEnabled" value="true"/>
<property name="TelnetPort"    value="8081"/>
<property name="TelnetPassword" value="..."/>   <!-- vacío = solo permite 127.0.0.1 -->
```

Handshake (`LIKELY`):

1. El servidor manda un banner de bienvenida.
2. Si hay password, manda una línea que contiene `Please enter password:`.
3. El cliente responde `<password>\r\n`.
4. El servidor responde con algo que contiene `Logon successful.`
5. A partir de ahí el socket es un stream de líneas de log + las respuestas a los comandos
   que envíes, **mezcladas en el mismo canal** (no hay correlación petición/respuesta).

Por eso el parser es puramente **line-based**: no espera respuestas, reacciona a lo que llega.

Todos los comandos se envían terminados en `\r\n`.

## Comandos que usamos

| Comando | Alias | Para qué | Confianza |
|---|---|---|---|
| `gt` | `gettime` | Día y hora del juego | ✅ `VERIFIED` |
| `lp` | `listplayers` | Jugadores online: kills de zombis, **posición** y **vida** | ✅ `VERIFIED` |
| `gg` | `getgamepref` | Preferencias del server (BloodMoonFrequency, etc.) | ✅ `VERIFIED` |
| `version` | | Versión del server (útil para diagnosticar el parser) | ✅ `VERIFIED` |
| `say "<msg>"` | | Mandar mensaje al chat global | ✅ `VERIFIED` |
| `sayplayer <playername\|entityid> <msg>` | | Mensaje **privado** a un jugador | ✅ `VERIFIED` |
| `teleportplayer <id> <x> <y> <z>` | `tele` | Teletransportar a un jugador | ✅ `VERIFIED` |
| `le` | `listents` | Lista **todas** las entidades: drones, vehículos, zombis, bolsas | ✅ `VERIFIED` |
| `spawnentityat <nombre> <x> <y> <z>` | | Invocar una entidad en un punto | ✅ `VERIFIED` |
| `spawnentityat` (sin args) | | Lista `<índice> - <nombre>` de todas las entidades | ✅ `VERIFIED` |

### ⚠️ `spawnentityat` quiere el NOMBRE, aunque su ayuda diga lo contrario

La ayuda del comando dice `spawnentityat <entityidx> <x> <y> <z>`. **Es engañosa.** Si le mandas
el número, el servidor responde:

```
entity class name '96' unknown or not allowed to be instantiated
```

Lo que quiere es el **nombre de clase**: `spawnentityat zombieUtilityWorkerInfernal 923 63 -2049`.

Esto costó una horda entera de depuración. Es el ejemplo perfecto de la regla del proyecto:
**la ayuda del servidor no es la verdad; la verdad es lo que responde el servidor.**

### El catálogo de entidades

Aun así hace falta el listado, porque de ahí salen los **nombres** válidos. `spawnentityat` sin
argumentos imprime:

```
131 - zombieWightRadiated
```

El bot lo pide al arrancar y se queda con los que empiezan por `zombie`. En este servidor los
índices 1–145 son zombis, pero **eso no está codificado en ninguna parte**: un rango de índices
se rompe con cualquier actualización o mod. Los nombres no.

Y hay clases que el servidor **se niega** a instanciar aunque estén en la lista. Cuando eso
pasa, el bot lee el rechazo y **saca esa clase del sorteo**, o seguiría intentándolo cada
segundo durante seis horas.

### `le` (listents) — lo único que ve más allá de los jugadores  (`VERIFIED`)

`lp` lista jugadores y nada más. `le` lista **todo**:

```
1. id=80118, [type=EntityDrone, id=80118, belongsPlayerId=171], pos=(1992.8, 51.9, -570.0), rot=(0.0, 182.8, 0.0), lifetime=float.Max, remote=False, dead=False, health=600
2. id=60551, [type=EntityDrone, id=60551, belongsPlayerId=-1], pos=(1974.3, 50.1, -564.5), ...
4. id=63231, [type=EntityMotorcycle, name=vehicleMotorcycle, id=63231], pos=(...), ...
8. id=77392, [type=EntityLootContainer, name=?], pos=(...), lifetime=-0.1, remote=False, dead=True,
```

**`belongsPlayerId` es la clave**: casa una entidad con el entity id de su dueño (el mismo que
da `lp`). Es lo que permite que `!dron` encuentre *tu* dron. Un `-1` significa huérfano — y hay
drones abandonados tirados por el mapa de verdad, así que "el dron más cercano" cogería uno de
esos.

> ⚠️ **La línea de `le` tiene la MISMA forma que la de `lp`** (`N. id=NNN, ...`). El parser las
> distingue por el `[type=`, y comprueba las entidades **primero**. Sin eso, el regex de
> jugadores casaría y leería `[type=EntityDrone, ...]` como el nombre de alguien.

`le` no se sondea nunca: son cientos de líneas (cada bolsa de loot es una entidad). Solo se pide
bajo demanda, desde `!dron`.

### No se puede mover una entidad que no sea un jugador  (`VERIFIED`)

Probado contra el servidor:

```
>>> teleportplayer 80118 1992 52 -564      (80118 = un dron)
Playername or entity/userid id not found.
```

La ayuda de `teleportplayer` dice que acepta `<user id / player name / entity id>`, pero ese
entity id tiene que ser **el de un jugador**. D11 otra vez.

Y no hay alternativa: `teleport` y `teleportpoirelative` son solo para el jugador local, `tppoi`
es una ventana del cliente, y `teleportentity` **no existe**. Por eso `!dron` te lleva **a ti**
al dron, y no al revés.

`teleportplayer` sí entiende **`y = -1` como "al suelo"**, lo que evita dejar a alguien dentro de
una roca al ir a por un dron atascado.

### Los comandos rechazados no se pierden

El bot dispara comandos al socket y **no espera respuesta** (este protocolo no correlaciona
petición y respuesta). Durante un tiempo eso significó que un comando rechazado no producía
absolutamente nada: ni error, ni aviso. El apocalipsis se pasó una horda entera "invocando" 120
zombis que el servidor tiraba a la basura en silencio.

Ahora `telnet/client.py` reconoce las quejas de la consola (`COMMAND_ERROR_MARKERS`), las loguea
a WARNING y publica un `CommandRejected`. **Si añades un comando nuevo, comprueba que su error
cae en esa lista.**

### `sayplayer` y los colores

`sayplayer` acepta nombre **o** entity id. **Usamos siempre el entity id**: un nombre con
espacios partiría el argumento y el resto del mensaje se leería como comandos sueltos.

El chat renderiza rich text de Unity: `[RRGGBB]texto[-]` (el `[-]` vuelve al color anterior).
Se aplica el color **después** de sanear el texto, para que un string que venga de un jugador
no pueda colar una etiqueta propia.

### `say` — inyección de comandos

`say` recibe el mensaje **entre comillas dobles**. Un `"` dentro del texto cierra el argumento
y **el resto de la línea la ejecuta la consola del servidor como comandos**. Los nombres de los
jugadores acaban dentro de estos strings, y los nombres los eligen ellos.

Todo lo que salga hacia `say` pasa **obligatoriamente** por `sanitise_say()`
(`telnet/executor.py`). No construyas un `say` a mano en ningún otro sitio.

### `teleportplayer`

`teleportplayer <entityid|pltfmid|nombre> <x> <y> <z>` con coordenadas enteras.
Es el único comando destructivo que manda el bot: mueve gente. Solo se emite desde
`TelnetExecutor`, y solo en respuesta a un `commands.TeleportPlayer` del dominio.

## Formatos de línea

### Prefijo común

Las líneas de log llevan un prefijo de timestamp que **ignoramos**:

```
2024-05-01T21:34:56 12345.678 INF <contenido>
```

El parser hace `strip` del prefijo con `LOG_PREFIX_RE` y trabaja sobre `<contenido>`.
Las respuestas a comandos (`gt`, `lp`, `gg`) **no llevan prefijo**.

### `gt` → hora del juego  (`LIKELY`)

```
Day 7, 21:35
```

### `lp` → lista de jugadores  (`LIKELY`)

```
1. id=171, Nombre Jugador, pos=(-45.3, 39.0, 96.7), rot=(0.0, 105.4, 0.0), remote=True, health=100, deaths=0, zombies=52, players=0, score=52, level=15, pltfmid=Steam_76561198000000000, crossid=EOS_0002..., ip=1.2.3.4, ping=25
Total of 1 in the game
```

Esta línea es **la fuente de casi todo lo que hace el bot**, porque el log no empuja nada de
esto por su cuenta:

| Campo | Para qué | Por qué no hay alternativa |
|---|---|---|
| `zombies=N` | Ranking de kills de la horda (delta inicio→fin) | El log **no** emite una línea por zombi muerto |
| `pos=(x,y,z)` | `!sethome` y `!back` | El evento de muerte **no trae coordenadas** |
| `health=N` | Cancelar un teleport si te han golpeado | **No existe** evento de daño en el telnet |
| `deaths=N` | Muertes en el informe de la horda | — |

El parser NO hace un regex monolítico de la línea entera (rompería en cuanto una versión
añada o quite un campo). Hace:
1. Regex del prefijo `^\s*\d+\.\s+id=(\d+),\s*(.+?),\s*pos=` → entity id + nombre.
   (El nombre puede llevar espacios, comas no.)
2. Regex **propio** para `pos=(x, y, z)`: lleva comas dentro, así que el parseo genérico de
   `clave=valor` lo cortaría en la primera coma.
3. Parseo genérico de todos los pares `clave=valor` del resto de la línea.

Así, si aparece un campo nuevo, simplemente lo ignoramos.

Si `pos=` es ilegible, la entrada **sigue siendo válida** (con `position=None`): degrada los
teleports pero no debe tirar el ranking de la horda.

### `gg` → preferencias  (`LIKELY`)

```
GamePref.BloodMoonEnemyCount = 8
GamePref.BloodMoonFrequency = 7
GamePref.BloodMoonRange = 0
GamePref.BloodMoonWarning = 8
GamePref.DayNightLength = 60
GamePref.DayLightLength = 18
```

Las que nos importan:
- **`BloodMoonFrequency`** (def. 7): cada cuántos días hay horda.
- **`BloodMoonRange`** (def. 0): margen aleatorio de días. Si es `0`, la horda cae exactamente
  en los múltiplos de la frecuencia. Si es `> 0`, **el día exacto no es predecible** desde
  fuera; solo podemos dar una ventana.
- `BloodMoonWarning` (def. 8): hora a la que el juego avisa a los jugadores (cielo rojo).
- `DayNightLength` (def. 60): minutos reales que dura un día de juego. Sirve para traducir
  "faltan 3 horas de juego" a minutos reales.

### Eventos de jugador  (`LIKELY`)

```
GMSG: Player 'Nombre' joined the game
GMSG: Player 'Nombre' left the game
GMSG: Player 'Nombre' died
GMSG: Player 'Nombre' killed by 'Otro'
```

### Chat  (`LIKELY`)

```
Chat (from 'Steam_76561198000000000', entity id '171', to 'Global'): 'Nombre': hola
```

El bot **también genera** líneas de chat cuando manda `say`, con
`from 'Server'` / entity id `-1`. Hay que filtrarlas o se produce un bucle de eco.

### Línea de estado periódica  (`UNVERIFIED`)

```
Time: 60.00m FPS: 45.30 Heap: 1234.5MB Max: 1500.0MB Chunks: 500 CGO: 0 Ply: 2 Zom: 48 Ent: 55 (48) Items: 3 CO: 1 RSS: 4000.0MB
```

`Zom: N` = zombis vivos en el mundo. **Solo se usa como señal de corroboración** para
detectar el pico de la horda; la detección primaria es por hora de juego. No construyas
lógica crítica sobre esta línea sin verificarla.

## Cómo verificar todo esto contra el servidor real

```bash
python -m sevendays_bot.tools.sniff --out samples/live.log --duration 300
```

Vuelca el stream crudo del telnet a fichero (y envía `version`, `gg`, `gt`, `lp` al arrancar).
Luego se usa como fixture:

```bash
python -m sevendays_bot.tools.replay samples/live.log
```
