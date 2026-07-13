---
name: bloodmoon-logic
description: Usar al tocar la máquina de estados de la blood moon, la predicción del día de horda, los avisos escalonados o el cálculo del ranking de kills del informe post-horda. Contiene las reglas del juego y los casos borde que ya están resueltos.
---

# Lógica de Blood Moon

## Reglas del juego (7DTD vanilla)

- La horda ocurre en los días **múltiplos de `BloodMoonFrequency`** (por defecto 7).
- **Empieza a las 22:00** de ese día y **termina a las 04:00** del día siguiente.
  (El contador de día sube a las 00:00, así que la horda cruza el cambio de día: la horda del
  día 7 termina a las 04:00 del día 8. Esto ya está contemplado — no lo "arregles".)
- **`BloodMoonRange`** (def. 0) añade un margen aleatorio de ±N días. Si es `> 0`,
  **el día exacto no se puede predecir desde el telnet**. No hay comando que lo diga.
- `DayNightLength` = minutos **reales** que dura un día de juego (def. 60). Es lo que traduce
  "faltan 2 horas de juego" a "faltan ~5 minutos reales".

## Estados

```
IDLE ──(faltan ≤ WARN_DAYS)──▶ WARNED ──(día horda ∧ hora ≥ 22)──▶ ACTIVE ──(hora ≥ 04)──▶ IDLE
```

La máquina se alimenta **solo de `GameTime`**. Sin reloj real, sin timers. Eso la hace
determinista y testeable: le metes una secuencia de `(día, hora)` y compruebas las
transiciones. Ver `tests/test_bloodmoon.py`.

## El cálculo del ranking — lo importante

Las kills **no vienen en el log**. Se calculan como delta del contador `zombies=N` de `lp`:

```
kills_horda(jugador) = zombies_al_cierre - zombies_al_inicio
```

De ahí salen todos los casos borde. **Están resueltos; no los rompas:**

| Caso | Qué hace el código |
|---|---|
| Jugador entra a mitad de horda | Baseline = su primer snapshot *dentro* de la horda |
| Jugador se va a mitad de horda | Se usa su último snapshot conocido, sigue en el ranking |
| Bot arranca con la horda en marcha | `partial=True`, el informe lo dice — **no** se asume baseline 0 |
| Delta negativo (wipe, nombre reciclado) | Se normaliza a 0, nunca se muestra negativo |
| Telnet se cae y vuelve | El baseline vive en el tracker (memoria), no en el cliente → sobrevive |
| `BloodMoonRange > 0` | El aviso es una **ventana** de días, no un día exacto |

## Al añadir un aviso nuevo

Los avisos son **idempotentes**: cada uno se emite **una sola vez** por horda. Se lleva un
`set` de avisos ya emitidos que se limpia al volver a `IDLE`. Si añades un aviso nuevo y no lo
metes en ese set, el bot spameará el canal cada 30 segundos (cada tick del poller). Es el bug
más fácil de cometer aquí.

## Testear

Nunca contra un servidor. Se le inyecta una secuencia de `GameTime` al tracker:

```python
async def test_horde_starts_at_22h():
    tracker = BloodMoonTracker(bus, prefs)
    await tracker.on_game_time(GameTime(day=7, hour=21, minute=59))
    assert tracker.state is State.WARNED
    await tracker.on_game_time(GameTime(day=7, hour=22, minute=0))
    assert tracker.state is State.ACTIVE
```
