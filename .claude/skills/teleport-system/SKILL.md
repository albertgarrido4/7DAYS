---
name: teleport-system
description: Usar al tocar los comandos de teleport del chat del juego (!sethome, !home, !back), el warmup de 5 segundos, la cancelación por movimiento o daño, o al añadir un comando de chat nuevo. Contiene las dos deducciones no obvias sobre las que se sostiene todo el sistema.
---

# Sistema de teleports

## Las dos cosas que el telnet NO te da (y cómo las conseguimos igual)

Si no entiendes esto, cualquier cambio que hagas aquí romperá algo en silencio.

### 1. La posición de muerte no existe

`GMSG: Player 'X' died` trae **el nombre y nada más**. Ni coordenadas, ni id.

Solución: se cachea la última posición vista en `lp` de cada jugador (`PlayerRegistry`) y, al
llegar el evento de muerte, se congela. Por eso:

- `PLAYER_POLL_INTERVAL` está en **3 segundos**. Subirlo empeora `!back` directamente: la
  precisión del punto de muerte *es* la frecuencia del sondeo.
- Hay que guardar la posición **antes de que llegue el siguiente `lp`**, o el jugador ya habrá
  reaparecido y guardaríamos el punto de respawn.

### 2. El daño no existe

**No hay evento de daño en el telnet.** Ninguno.

Solución: `lp` reporta `health=N`. Si la vida **baja** entre el inicio y el final del warmup,
le han dado. Cubre zombis, caídas y explosiones.

Solo cuenta que **baje**. Si comprobaras `!=` en vez de `<`, regenerar vida te cancelaría el
teleport. Hay un test para eso; no lo borres.

## El warmup

```
!home  →  say "teletransporte en 5 segundos"
       →  lp  (posición y vida ANTES)
       →  esperar 5s
       →  lp  (posición y vida DESPUÉS)
       →  ¿te has movido (> TELEPORT_TOLERANCE) o has perdido vida?
              sí → cancelar
              no → teleportplayer
```

Las lecturas de `lp` del warmup son **forzadas** (`commands.RequestPlayerList`), no las del
sondeo periódico: una posición de hace 3 segundos es exactamente lo bastante vieja como para
no ver el movimiento que el warmup existe para detectar.

`TELEPORT_TOLERANCE` (0.5 bloques) existe porque la posición de `lp` tiene ruido. Ponerla a 0
cancelaría teleports legítimos de gente que está quieta.

## Reglas que ya están implementadas — no las rompas

| Regla | Dónde |
|---|---|
| Sin casa guardada → "usa !sethome primero" | `_destination` |
| Sin muerte guardada → "no hay posición de muerte" | `_destination` |
| Jugador que no está en `lp` → **ignorar en silencio** | `on_chat` → `registry.resolve` |
| El eco de nuestro propio `say` no es un comando | `ChatMessage.is_from_server` |
| Las casas sobreviven a reinicios (bot y server) | tabla `homes` en SQLite |
| Un TP en curso no se puede lanzar dos veces | `_in_progress` |

## Si no se puede verificar, se cancela

Si falta la posición (parser roto, campo nuevo), `_moved()` devuelve **True** → se cancela.

Es deliberado. La alternativa —dejar pasar el TP cuando no podemos comprobar nada— convertiría
un fallo del parser en un exploit: teleport instantáneo e incancelable para escapar de la
horda. **Ante la duda, no teletransportes.**

## Añadir un comando de chat nuevo

1. Añádelo a `COMMANDS` en `domain/teleport.py` (o crea otro manager si no es de teleports).
2. Todo lo que salga hacia el chat va con `Say(...)` publicado al bus — **nunca** llames al
   cliente de telnet desde el dominio.
3. Todo texto acaba pasando por `sanitise_say()`: los nombres de jugador van dentro de un
   `say "..."` y un `"` en un nick es inyección de comandos en la consola del server.
4. Test en `tests/test_teleport.py` con el `FakeServer`: sin socket, sin juego.
