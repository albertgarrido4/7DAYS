# Decisiones de diseño

Registro de *por qué* algo es como es. Si vas a cambiar una de estas cosas, lee primero el
motivo — probablemente ya se probó la alternativa.

---

## D1 — Las kills se sacan de `lp`, no del log

**Fecha:** 2026-07-13

El telnet de 7DTD **no emite una línea por cada zombi muerto**. Lo intuitivo (parsear un
evento de kill) no existe. Lo que sí hay es el campo `zombies=N` en la salida de `lp`, que es
el contador acumulado del jugador.

→ El ranking de la horda es `zombies` al cierre menos `zombies` al inicio.

**Consecuencia:** la precisión del ranking depende de la frecuencia de sondeo de `lp`. Por eso
durante la horda se sondea cada 30 s en vez de cada 60 s.

---

## D2 — La detección de la horda es por hora de juego, no por número de zombis

**Fecha:** 2026-07-13

Se valoró detectar la horda por el pico de `Zom: N` de la línea de estado. Se descartó como
señal *primaria*:

- El formato de esa línea no está verificado y cambia entre versiones.
- Un umbral de zombis da falsos positivos (un jugador limpiando un POI grande, un screamer).
- La hora del juego (`gt`) es monótona, fiable y define la horda por reglas del propio juego
  (22:00 → 04:00).

Queda como señal de **corroboración** opcional, nunca como disparador.

---

## D3 — Sin `telnetlib`

**Fecha:** 2026-07-13

`telnetlib` está **eliminado en Python 3.13** (deprecado en 3.11 por PEP 594). Además el
telnet de 7DTD no negocia opciones IAC de verdad: es un socket de texto plano con un prompt
de password. `asyncio.open_connection` sobra y va mejor (async nativo, sin hilos).

---

## D4 — `pltfmid` como identidad, no el nombre

**Fecha:** 2026-07-13

Los jugadores se cambian el nombre. El histórico de un leaderboard se corrompe si la clave es
el nombre. `pltfmid` (`Steam_7656...`) es estable.

---

## D5 — Horda parcial en vez de números mentirosos

**Fecha:** 2026-07-13

Si el bot arranca (o se reconecta sin baseline) con la horda ya en marcha, **no** se inventa
un baseline de 0 — eso reportaría las kills de toda la partida como si fueran de la horda.
La horda se marca `partial=True` y el informe lo dice.

Regla general del proyecto: **antes que un número inventado, un "no lo sé" honesto.**

---

## D6 — El daño se deduce de `health`, no de un evento

**Fecha:** 2026-07-13

El telnet **no tiene evento de daño**. Se dio por imposible cancelar un teleport "si te
golpean"… hasta caer en que `lp` reporta `health=N`. Si la vida **baja** entre el inicio y el
final del warmup, le han dado.

Cubre zombis, caídas y explosiones. Solo se comprueba que **baje**: con `!=` en vez de `<`,
regenerar vida te cancelaría el teleport.

---

## D7 — `PLAYER_POLL_INTERVAL` = 3 segundos

**Fecha:** 2026-07-13

Antes era 60s. Bajó a 3 porque de golpe tres cosas dependen de la frescura de `lp`:

- la precisión del ranking de la horda,
- **`!back`**: el evento de muerte no trae coordenadas, así que la posición de muerte *es* la
  última que vimos en `lp`. Con 60s de sondeo, `!back` te dejaría a un minuto de donde moriste,
- la detección de movimiento durante el warmup.

Subir este valor degrada las tres a la vez, y de forma silenciosa.

---

## D8 — Si no se puede verificar el warmup, se cancela

**Fecha:** 2026-07-13

Si falta la posición (parser roto, campo renombrado en una versión nueva), `_moved()` devuelve
`True` y el teleport se cancela.

La alternativa —permitirlo cuando no podemos comprobar nada— convertiría un fallo del parser en
un exploit: TP instantáneo e incancelable para escapar de la horda. **Ante la duda, no
teletransportes.**

---

## D9 — El bot avisa del reinicio, pero no lo ejecuta

**Fecha:** 2026-07-13

El reinicio de las 09:00 lo hace el cron/panel de siempre. El bot solo publica los avisos.

Un bot que puede tirar el servidor acabará tirando el servidor por accidente (un bug en el
cálculo de la hora, un cambio de zona horaria, un `datetime.now()` naive). El comando
`shutdown` **no está implementado a propósito** — no basta con no llamarlo, es que no existe.

---

## D11 — La ayuda del servidor no es la verdad. La verdad es lo que responde el servidor

**Fecha:** 2026-07-14

`help spawnentityat` dice:

```
spawnentityat <entityidx> <x> <y> <z>
```

**Miente.** Quiere el **nombre de clase**, no el índice. Mandarle el número devuelve:

```
entity class name '96' unknown or not allowed to be instantiated
```

Costó una horda entera de depuración, y todo el diseño previo (catálogo de índices, filtro por
nombre para no invocar un trader) se construyó sobre una premisa falsa que venía **de la propia
documentación del servidor**.

El catálogo sigue haciendo falta —de ahí salen los nombres válidos— pero la lección es la regla
del proyecto llevada un paso más allá: no basta con no inventarse los formatos. **Tampoco te
fíes de lo que el servidor dice de sí mismo. Fíate de lo que hace.**

---

## D12 — Un comando rechazado no puede desaparecer en silencio

**Fecha:** 2026-07-14

El bot dispara comandos al socket y **no espera respuesta**: este protocolo no correlaciona
petición y respuesta. Durante un tiempo eso significó que un comando rechazado producía
*exactamente nada*. Ni error, ni aviso, ni pista.

El apocalipsis se pasó una horda entera anunciando "120 zombis invocados" mientras el servidor
los tiraba a la basura uno a uno. El log decía que todo iba bien.

`telnet/client.py` reconoce ahora las quejas de la consola (`COMMAND_ERROR_MARKERS`), las loguea
a WARNING y publica un `CommandRejected`. Que además sirve para algo: el spawner del apocalipsis
lo usa para **sacar del sorteo** las clases de zombi que el servidor se niega a instanciar; si no,
las volvería a elegir cada segundo durante seis horas.

**Al añadir un comando nuevo, comprueba que su mensaje de error cae en esa lista de marcadores.**
Un fallo silencioso cuesta una noche entera.

---

## D10 — Los comandos salientes viajan por el bus, no por llamada directa

**Fecha:** 2026-07-13

`domain/` publica `commands.Say` / `commands.TeleportPlayer`; `telnet/executor.py` es lo único
que los convierte en strings de telnet.

Podría llamar al cliente directamente, pero entonces `domain/` importaría `telnet/` (flecha en
sentido contrario, e import circular — ya pasó una vez con el poller), y la lógica de teleports
dejaría de ser testeable sin socket. Así, un test simplemente afirma "se publicó un
`TeleportPlayer`".
