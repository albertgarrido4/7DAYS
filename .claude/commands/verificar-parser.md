---
description: Captura el telnet real del servidor y comprueba qué reconoce el parser (y qué no)
---

Valida el parser contra el servidor de verdad. Es el paso que convierte los regex
`UNVERIFIED` en `VERIFIED`.

1. Si no existe `samples/live.log` (o el usuario pide una captura nueva), captura una:
   ```
   python -m sevendays_bot.tools.sniff --out samples/live.log --duration 300
   ```
   Si el telnet no está accesible desde aquí, **para y díselo** — no sigas con la muestra
   sintética fingiendo que has validado algo.

2. Pásala por el parser:
   ```
   python -m sevendays_bot.tools.replay samples/live.log --stats
   ```

3. Lanza el agente `telnet-detective` sobre `samples/live.log` para que clasifique lo que no
   se ha reconocido y detecte discrepancias con `.claude/context/telnet-protocol.md`.

4. Con su informe:
   - Añade un test en `tests/test_parser.py` con la **línea literal** de la muestra.
   - Ajusta el regex hasta que pase.
   - Actualiza la etiqueta de confianza en `.claude/context/telnet-protocol.md`.

Presta atención especial a estas dos, que es de lo único de lo que depende el informe:
- `Day X, HH:MM` (respuesta de `gt`)
- las líneas de `lp` y su campo `zombies=N`

Si alguna de las dos no se reconoce, **el bot no funciona** por muy verde que esté el resto.
