---
name: telnet-parsing
description: Usar al añadir, cambiar o depurar el parseo de líneas del telnet de 7 Days to Die — nuevos eventos, regex que no matchean, campos nuevos en `lp`/`gg`/`gt`, o cuando una versión del servidor cambia un formato. Cubre el workflow obligatorio de muestra-real → test → regex.
---

# Parsear el telnet de 7DTD

## La regla de oro

**No escribas un regex a partir de lo que crees recordar del formato.** Los formatos cambian
entre versiones de 7DTD (A20 → A21 → 1.0 → 2.x) y un regex que "parece razonable" pero no
matchea produce un bot que funciona *en apariencia* y reporta ceros.

Orden correcto, sin saltarse pasos:

1. **Consigue una muestra real.**
   ```bash
   python -m sevendays_bot.tools.sniff --out samples/live.log --duration 300
   ```
   Si no hay acceso al servidor en este momento: pídele al usuario que pegue las líneas
   relevantes. Si tampoco, escribe el regex y **etiquétalo `UNVERIFIED`** en
   `.claude/context/telnet-protocol.md` y en un comentario del código. Nunca lo des por bueno.

2. **Escribe el test primero**, en `tests/test_parser.py`, con la línea literal de la muestra:
   ```python
   def test_parses_player_list_entry():
       line = "1. id=171, Nombre, pos=(-45.3, 39.0, 96.7), ..., zombies=52, ..."
       ev = parse_line(line)
       assert isinstance(ev, PlayerListEntry)
       assert ev.zombie_kills == 52
   ```

3. **Ahora sí, el regex.**

4. **Actualiza `.claude/context/telnet-protocol.md`**: el formato y su etiqueta de confianza
   (`VERIFIED` si viene de una muestra real).

## Cómo se escribe un regex aquí

**Ancla poco, tolera mucho.** El enemigo es un campo nuevo en medio de la línea.

❌ Frágil — se rompe si la versión añade un campo:
```python
r"id=(\d+), (.+), pos=\(.+\), rot=\(.+\), remote=(\w+), health=(\d+), deaths=(\d+), zombies=(\d+)"
```

✅ Robusto — ancla el principio y luego coge pares `clave=valor` sueltos:
```python
HEAD = re.compile(r"^\s*\d+\.\s+id=(?P<eid>\d+),\s*(?P<name>.+?),\s*pos=")
PAIR = re.compile(r"(\w+)=([^,]+)")
```
Un campo nuevo se ignora solo. Un campo que desaparece → `.get()` con default, no `KeyError`.

## Contrato del parser

`parse_line(line: str) -> Event | None`

- Devuelve `None` para cualquier línea que no reconozca. **Eso es normal**, no un error: el
  95% del stream es ruido (`INF Time:`, warnings de física, etc.).
- **Nunca lanza.** Si un `int(...)` puede petar, va en `try/except` y devuelve `None`.
  Un log corrupto no puede tumbar el bot.
- Es **puro**: sin I/O, sin estado, sin reloj. Por eso se testea con strings y ya.

## El bucle de eco del chat

Cuando el bot manda `say "..."`, el servidor devuelve **esa misma frase como línea de chat**.
Si la reenvías a Discord sin filtrar, tienes un bucle. Filtra por `from 'Server'` /
`entity id '-1'`. Hay un test que lo cubre; no lo borres.

## Depurar sin servidor

```bash
python -m sevendays_bot.tools.replay samples/live.log --verbose
```
Reproduce el fichero línea a línea contra el parser y el EventBus reales (sin red, sin
Discord) y muestra qué evento sale de cada línea y cuáles quedan sin reconocer.
