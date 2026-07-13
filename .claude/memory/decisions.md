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
