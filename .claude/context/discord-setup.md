# Alta del bot en Discord

## 1. Crear la aplicación

1. https://discord.com/developers/applications → **New Application**.
2. Pestaña **Bot** → **Reset Token** → copia el token a `DISCORD_TOKEN` en `.env`.
   El token se ve **una sola vez**. Si se filtra, se resetea desde aquí.

## 2. Intents

En **Bot → Privileged Gateway Intents**:

| Intent | ¿Necesario? |
|---|---|
| Presence Intent | ❌ No |
| Server Members Intent | ❌ No |
| **Message Content Intent** | ⚠️ Solo si algún día añadimos el **puente de chat Discord → juego**. Para el v1 (blood moon + informe) **no hace falta**. |

El código pide los intents mínimos (`discord.Intents.default()`); no lo subas a `all()`
"por si acaso" — un intent privilegiado de más obliga a verificación cuando el bot crece.

## 3. Invitar al servidor

**OAuth2 → URL Generator**:
- Scopes: `bot`, `applications.commands`
- Bot Permissions: `View Channels`, `Send Messages`, `Embed Links`, `Read Message History`

Abre la URL generada y elige tu servidor.

## 4. Config

En `.env`:

```
DISCORD_TOKEN=...
DISCORD_CHANNEL_ID=...   # click derecho en el canal → Copiar ID
```

Para copiar el ID del canal necesitas **Ajustes de usuario → Avanzado → Modo desarrollador**.

## 5. Estilo de los mensajes

`bot/embeds.py` es el **único** sitio donde se construyen embeds. Reglas:

- Color por tipo de evento: aviso `0xE67E22` (naranja), horda activa `0xC0392B` (rojo
  sangre), informe `0x2ECC71` (verde), error/desconexión `0x95A5A6` (gris).
- El informe post-horda lleva 🥇🥈🥉 en el podio y el resto numerado.
- Nunca hagas `@everyone` desde código sin que esté detrás de un flag de config
  (`PING_ROLE_ID`), y usa `allowed_mentions` explícito.
