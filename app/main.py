"""
Webhook de WhatsApp Cloud API.

Regla de oro: Meta espera un 200 en menos de ~5 segundos. Si tardás más,
reintenta el mensaje y el cliente recibe respuestas duplicadas. Por eso el POST
responde 200 al toque y el trabajo va a un BackgroundTask.
"""

from __future__ import annotations

import logging

from fastapi import BackgroundTasks, FastAPI, Request, Response

from app import flow, sheets, store
from app.config import MAX_TURNS, TIMEOUT_MESSAGE, settings
from app.whatsapp import IncomingMessage, parse_webhook, verify_signature, wa

logging.basicConfig(
    level=settings.log_level,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
log = logging.getLogger("bot")

app = FastAPI(title="Bot de WhatsApp - Toma de pedidos")


@app.on_event("startup")
def _startup() -> None:
    store.init_db()
    log.info("Bot iniciado")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


# --------------------------------------------------------------------------
# Verificacion del webhook (Meta pega un GET cuando lo configurás)
# --------------------------------------------------------------------------
@app.get("/webhook")
async def verify(request: Request) -> Response:
    params = request.query_params
    if (
        params.get("hub.mode") == "subscribe"
        and params.get("hub.verify_token") == settings.wa_verify_token
    ):
        log.info("Webhook verificado por Meta")
        return Response(content=params.get("hub.challenge", ""), media_type="text/plain")
    return Response(status_code=403, content="Token inválido")


# --------------------------------------------------------------------------
# Recepcion de mensajes
# --------------------------------------------------------------------------
@app.post("/webhook")
async def receive(request: Request, background: BackgroundTasks) -> Response:
    body = await request.body()

    if not verify_signature(body, request.headers.get("X-Hub-Signature-256")):
        log.warning("Firma inválida en el webhook")
        return Response(status_code=403)

    try:
        payload = await request.json()
    except Exception:
        return Response(status_code=200)  # 200 igual, para que Meta no reintente

    for msg in parse_webhook(payload):
        if store.already_processed(msg.message_id):
            log.info("Mensaje duplicado ignorado: %s", msg.message_id)
            continue
        background.add_task(handle_message, msg)

    return Response(status_code=200)


# --------------------------------------------------------------------------
# Logica de un mensaje
# --------------------------------------------------------------------------
async def handle_message(msg: IncomingMessage) -> None:
    log.info("[%s] << %s", msg.from_number, msg.text)

    try:
        await wa.mark_read(msg.message_id)

        conv = store.get_or_create(msg.from_number, msg.profile_name, msg.source)

        # Primer contacto: saludo + primera pregunta.
        if conv.turns == 0:
            conv.turns = 1
            store.save(conv)
            await _enviar(msg.from_number, flow.saludo_inicial())
            return

        # Pedido ya cerrado: no seguimos, espera a que lo llame el equipo.
        if conv.exported:
            log.info("[%s] pedido ya cerrado, sin respuesta automática", msg.from_number)
            return

        # Corte por conversación demasiado larga.
        if conv.turns >= MAX_TURNS:
            await wa.send_text(msg.from_number, TIMEOUT_MESSAGE)
            _cerrar(conv, estado="Incompleto - se cortó por límite")
            return

        res = flow.handle(conv.collected, msg.text, conv.errores)

        conv.collected = res.collected
        conv.errores = res.errores
        conv.turns += 1

        await _enviar(msg.from_number, res.replies)

        if res.cerrado:
            _cerrar(conv, estado=res.estado_lead)
        else:
            store.save(conv)

    except Exception:
        log.exception("Error procesando mensaje de %s", msg.from_number)
        await wa.send_text(
            msg.from_number,
            "Uh, se me complicó algo de mi lado 😅 "
            "Ya le avisé a una persona del equipo para que te escriba.",
        )


async def _enviar(to: str, replies: list[flow.Reply]) -> None:
    """Manda cada respuesta: con botones si los tiene, texto plano si no."""
    for r in replies:
        if r.buttons:
            await wa.send_buttons(to, r.text, r.buttons)
        else:
            await wa.send_text(to, r.text)
        log.info("[%s] >> %s", to, r.text.replace("\n", " | "))


def _cerrar(conv: store.Conversation, estado: str) -> None:
    """Manda el pedido a Sheets y marca la conversación como terminada."""
    sheets.append_lead(
        phone=conv.phone,
        profile_name=conv.profile_name,
        source=conv.source,
        collected=conv.collected,
        estado=estado,
    )
    conv.exported = True
    store.save(conv)
    log.info("[%s] cerrado (%s): %s", conv.phone, estado, conv.collected)
