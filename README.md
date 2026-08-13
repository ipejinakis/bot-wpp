# Bot de WhatsApp — Calificación de leads

Bot que atiende a la gente que llega desde anuncios de Facebook/Instagram,
conversa con ellos, extrae los datos que necesita el equipo comercial y los
deja en una planilla de Google Sheets para que un vendedor los contacte.

```
Anuncio IG/FB  →  WhatsApp  →  Webhook (FastAPI)  →  Flujo de preguntas fijas
                                      ↓
                              SQLite (estado)
                                      ↓
                         Google Sheets ← pedido completo
```

## Cómo funciona

No hay LLM. Es una máquina de estados sobre la lista `SLOTS` de `app/config.py`:
la próxima pregunta es siempre el primer campo sin responder que aplique al
camino que tomó el cliente. Predecible, gratis y trivial de testear.

Detalles que resuelve el motor:

- **Preguntas condicionales.** La dirección solo se pregunta si eligió envío.
- **Botones interactivos** para las preguntas con opciones cerradas, pero acepta
  también texto libre con sinónimos ("delivery", "paso a retirar") y el número
  de opción.
- **Resumen y confirmación** antes de cerrar. Si el cliente toca *Corregir*, el
  pedido igual se guarda marcado para que lo repase una persona — no se pierde.
- **Salidas de emergencia**: si escribe "quiero hablar con alguien", o si falla
  tres veces seguidas en la misma pregunta, se deriva a un humano.

## Lo primero que tenés que tocar

`app/config.py`, lista `SLOTS`. Ahí van las preguntas, su texto literal, las
opciones de los botones y los mensajes de error. Cambiar esa lista actualiza
también las columnas de Sheets y el resumen final.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # completá las credenciales
```

### 1. WhatsApp Cloud API

1. [developers.facebook.com](https://developers.facebook.com) → crear app tipo **Business**.
2. Agregar el producto **WhatsApp**.
3. En *API Setup* copiás el **Phone number ID** → `WA_PHONE_NUMBER_ID`.
4. Token: el de prueba dura 24hs. Para producción creá un **System User** en
   Business Manager con permisos `whatsapp_business_messaging` y
   `whatsapp_business_management`, y generá un token sin vencimiento → `WA_ACCESS_TOKEN`.
5. `WA_APP_SECRET` sale de *Configuración → Básica* de la app.
6. `WA_VERIFY_TOKEN` lo inventás vos (cualquier string random).

### 2. Google Sheets

1. Google Cloud Console → proyecto nuevo → habilitar **Google Sheets API**.
2. Crear **Service Account** → Keys → JSON → guardar como `credentials.json`.
3. Abrir el JSON, copiar el `client_email`.
4. En tu Sheet: **Compartir** → pegar ese email → **Editor**.
5. El `GOOGLE_SHEET_ID` es lo que va entre `/d/` y `/edit` en la URL.

### 3. Probar el flujo sin WhatsApp

```bash
python simulate.py                # charlás vos
python simulate.py --auto envio   # guion con envío
python simulate.py --auto retiro  # guion con retiro
```

Corre sin internet y sin credenciales. Acá es donde iterás las preguntas.

### 4. Levantar el webhook

```bash
uvicorn app.main:app --reload --port 8000
ngrok http 8000             # en otra terminal
```

En Meta → WhatsApp → Configuration → Webhooks:

- **Callback URL**: `https://TU-URL.ngrok.io/webhook`
- **Verify token**: el mismo que pusiste en `WA_VERIFY_TOKEN`
- Suscribite al campo **`messages`** (si no, no llega nada)

### 5. Conectar los anuncios

En Meta Ads Manager, campaña con objetivo **Interacción → Mensajes**, destino
**WhatsApp**. Los mensajes que lleguen desde ahí traen un campo `referral` que
el bot ya lee y guarda en la columna *Origen*, así sabés qué anuncio funciona.

## Token permanente

El token que muestra el panel dura 24 horas. Para producción:

1. [business.facebook.com/settings/system-users](https://business.facebook.com/settings/system-users)
   → **Agregar** → nombre `bot-whatsapp`, rol **Administrador**.
2. **Agregar activos** → pestaña *Apps* → tu app → permiso **Control total**.
3. **Generar token nuevo** → elegí la app → vencimiento **Nunca** → marcá
   `whatsapp_business_messaging` y `whatsapp_business_management`.
4. Copialo (se muestra una sola vez) y ponelo en `WA_ACCESS_TOKEN`.

Verificá que quedó bien con `python check_meta.py`.

## Deploy en Railway

1. Subí el repo a GitHub. Verificá antes que `.env` y `credentials.json` **no**
   estén incluidos: `git status --ignored` tiene que mostrarlos como ignorados.
2. [railway.app](https://railway.app) → *New Project* → *Deploy from GitHub*.
   El `Procfile` y el `runtime.txt` ya están, no hay que configurar el build.
3. **Variables**: copiá todas las del `.env`, con dos diferencias:
   - `GOOGLE_CREDENTIALS_JSON` = el contenido completo del `credentials.json`,
     en una sola línea. (`GOOGLE_CREDENTIALS_FILE` se ignora si esta está.)
   - `DATABASE_PATH=/data/bot.db`
4. **Volumen**: *New* → *Volume*, montado en `/data`. Sin esto, cada deploy
   borra las conversaciones a medias y los mensajes ya procesados.
5. *Settings* → *Networking* → **Generate Domain**. Esa URL es fija.
6. En Meta, cambiá la URL del webhook por `https://TU-APP.up.railway.app/webhook`
   y volvé a verificar. Ojo: hay que cambiarla en **Webhooks** (objeto *Cuenta de
   WhatsApp Business*), que es la que Meta usa de verdad.

Chequeo final: `curl https://TU-APP.up.railway.app/health`.

## Estructura

```
app/
  config.py     ← las preguntas y los textos. Empezá acá.
  flow.py       ← motor: máquina de estados sobre SLOTS
  whatsapp.py   ← cliente Cloud API + parseo del webhook
  store.py      ← SQLite: conversaciones y dedupe
  sheets.py     ← exportación a Google Sheets
  main.py       ← endpoints FastAPI
simulate.py     ← probar el flujo por consola
test_sheets.py  ← probar solo la conexión con Sheets
check_meta.py   ← diagnosticar la conexión con la Cloud API
```

## Cuando tengas el número definitivo

1. Registrarlo en *WhatsApp → Paso 2: Configuración de producción*. No puede
   estar activo en la app de WhatsApp: si lo estuvo, hay que eliminar esa cuenta
   primero y esperar unos días.
2. Completar la **verificación del negocio** (Paso 3). Piden constancia de AFIP
   y datos de la empresa; puede tardar varios días.
3. Cambiar `WA_PHONE_NUMBER_ID` por el del número nuevo. El resto no se toca.
4. Correr `python check_meta.py --fix TU_WABA_ID` para suscribir la app a la
   cuenta nueva. **Esto es fácil de olvidar y es exactamente lo que hace que el
   webhook se verifique pero nunca llegue un mensaje.**
5. Recién ahí desaparece el límite de 5 destinatarios.

## Detalles que importan

- **Ventana de 24hs**: solo podés responder libremente dentro de las 24hs del
  último mensaje del cliente. Después necesitás una plantilla aprobada por Meta.
  Avisale al equipo comercial que el contacto no puede quedar para dentro de
  tres días.
- **Dedupe**: Meta reintenta si tardás en responder 200. Por eso todo el trabajo
  pesado va en background y los `message_id` se registran en SQLite.
- **Costo**: cero por conversación. Sin LLM, lo único que se paga es el hosting
  y, cuando pases a un número productivo, lo que cobre Meta por conversación.
- **Datos personales**: estás guardando teléfonos y datos de contacto. Ley 25.326
  en Argentina — conviene un aviso de privacidad y que el Sheet no sea público.

- **El 9 argentino**: WhatsApp identifica a los celulares como `549XXXXXXXXX`,
  pero varios paneles de Meta los guardan sin el 9. Si el envío falla con el
  error 131030, el cliente reintenta solo con el otro formato.

## Pendiente / ideas

- Notificar al vendedor por WhatsApp o email cuando entra un pedido.
- Un inbox compartido (Chatwoot) para que el vendedor siga la conversación
  desde el mismo número en vez de llamar desde otro.
- Horario de atención: fuera de hora, avisar cuándo se responde.
