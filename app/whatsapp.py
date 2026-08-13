"""Cliente de WhatsApp Cloud API (Meta) + parseo del payload del webhook."""

from __future__ import annotations

import hashlib
import hmac
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import settings

log = logging.getLogger(__name__)

GRAPH_VERSION = "v21.0"
BASE_URL = f"https://graph.facebook.com/{GRAPH_VERSION}"


# --------------------------------------------------------------------------
# Mensaje entrante normalizado
# --------------------------------------------------------------------------
@dataclass
class IncomingMessage:
    message_id: str
    from_number: str        # wa_id, ej "5491122334455"
    profile_name: str       # nombre del perfil de WhatsApp
    text: str
    timestamp: int
    referral: dict[str, Any] | None = None  # info del anuncio de FB/IG, si vino de ahi

    @property
    def source(self) -> str:
        """De dónde vino el lead: el anuncio Click-to-WhatsApp trae 'referral'."""
        if not self.referral:
            return "directo"
        src = self.referral.get("source_type", "ad")
        url = self.referral.get("source_url", "")
        if "instagram" in url:
            return f"instagram/{src}"
        if "facebook" in url or "fb.me" in url:
            return f"facebook/{src}"
        return src


def parse_webhook(payload: dict[str, Any]) -> list[IncomingMessage]:
    """
    Extrae los mensajes de texto de un payload del webhook.

    Meta manda una estructura anidada bastante fea y ademas manda eventos de
    'statuses' (entregado/leido) que NO son mensajes. Los filtramos aca.
    """
    messages: list[IncomingMessage] = []

    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})

            # contacts trae el nombre del perfil, indexado por wa_id
            names = {
                c.get("wa_id"): c.get("profile", {}).get("name", "")
                for c in value.get("contacts", [])
            }

            for msg in value.get("messages", []):
                text = _extract_text(msg)
                if text is None:
                    log.info("Mensaje ignorado de tipo %s", msg.get("type"))
                    continue

                wa_id = msg.get("from", "")
                messages.append(
                    IncomingMessage(
                        message_id=msg["id"],
                        from_number=wa_id,
                        profile_name=names.get(wa_id, ""),
                        text=text,
                        timestamp=int(msg.get("timestamp", 0)),
                        referral=msg.get("referral"),
                    )
                )

    return messages


def _extract_text(msg: dict[str, Any]) -> str | None:
    """Devuelve el texto util del mensaje, o None si es un tipo que no manejamos."""
    mtype = msg.get("type")

    if mtype == "text":
        return msg["text"]["body"]

    # Respuestas a botones o listas interactivas
    if mtype == "interactive":
        inter = msg.get("interactive", {})
        if inter.get("type") == "button_reply":
            return inter["button_reply"]["title"]
        if inter.get("type") == "list_reply":
            return inter["list_reply"]["title"]

    # Botones de plantillas
    if mtype == "button":
        return msg.get("button", {}).get("text")

    # audio / imagen / documento / ubicacion: avisamos que no lo procesamos
    if mtype in {"audio", "image", "document", "video", "sticker", "location"}:
        return f"[el usuario envió un {mtype}, que no puedo procesar]"

    return None


def verify_signature(body: bytes, signature_header: str | None) -> bool:
    """
    Valida el header X-Hub-Signature-256 con el App Secret.

    Sin esto cualquiera que sepa tu URL puede inyectar mensajes falsos.
    Si no configuraste WA_APP_SECRET, se saltea (solo para desarrollo).
    """
    if not settings.wa_app_secret:
        log.warning("WA_APP_SECRET no configurado: webhook SIN validar firma")
        return True

    if not signature_header or not signature_header.startswith("sha256="):
        return False

    expected = hmac.new(
        settings.wa_app_secret.encode(), body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header.removeprefix("sha256="))


# --------------------------------------------------------------------------
# Envio
# --------------------------------------------------------------------------
class WhatsAppClient:
    def __init__(self) -> None:
        self._url = f"{BASE_URL}/{settings.wa_phone_number_id}/messages"
        self._headers = {
            "Authorization": f"Bearer {settings.wa_access_token}",
            "Content-Type": "application/json",
        }

    async def send_text(self, to: str, body: str) -> None:
        """Manda un texto plano. WhatsApp corta en 4096 chars, asi que partimos."""
        for chunk in _split(body, 4000):
            await self._post(
                {
                    "messaging_product": "whatsapp",
                    "recipient_type": "individual",
                    "to": to,
                    "type": "text",
                    "text": {"preview_url": False, "body": chunk},
                }
            )

    async def send_buttons(
        self, to: str, body: str, buttons: list[str]
    ) -> None:
        """Botones de respuesta rapida. Maximo 3, y 20 chars por titulo."""
        await self._post(
            {
                "messaging_product": "whatsapp",
                "to": to,
                "type": "interactive",
                "interactive": {
                    "type": "button",
                    "body": {"text": body},
                    "action": {
                        "buttons": [
                            {
                                "type": "reply",
                                "reply": {"id": f"btn_{i}", "title": b[:20]},
                            }
                            for i, b in enumerate(buttons[:3])
                        ]
                    },
                },
            }
        )

    async def mark_read(self, message_id: str) -> None:
        """Tilde azul + hace que el bot se sienta vivo mientras piensa."""
        await self._post(
            {
                "messaging_product": "whatsapp",
                "status": "read",
                "message_id": message_id,
                "typing_indicator": {"type": "text"},
            }
        )

    async def _post(self, payload: dict[str, Any]) -> None:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(self._url, headers=self._headers, json=payload)

            # Reintento con el formato alternativo del numero argentino.
            if r.status_code >= 400 and _es_error_de_numero(r.text) and payload.get("to"):
                alt = _alternar_9(payload["to"])
                if alt != payload["to"]:
                    log.warning("Reintentando el envío a %s como %s", payload["to"], alt)
                    r = await client.post(
                        self._url, headers=self._headers, json={**payload, "to": alt}
                    )

            if r.status_code >= 400:
                # No relanzamos: si falla un envio no queremos tumbar el webhook
                # y que Meta reintente el mensaje entero.
                log.error("Error de WhatsApp API %s: %s", r.status_code, r.text)


def _es_error_de_numero(body: str) -> bool:
    """131030 = destinatario no autorizado, 131026 = no se pudo entregar."""
    return "131030" in body or "131026" in body


def _alternar_9(numero: str) -> str:
    """
    Agrega o saca el 9 de los celulares argentinos.

    Argentina es el caso raro: WhatsApp identifica a los celulares como
    549XXXXXXXXX, pero varios paneles de Meta guardan el numero sin el 9. Los
    dos apuntan a la misma persona, y cual de los dos funciona depende de como
    haya quedado cargado. En vez de adivinar, probamos el otro.
    """
    if not numero.startswith("54"):
        return numero

    resto = numero[2:]
    if resto.startswith("9"):
        return "54" + resto[1:]
    return "549" + resto


def _split(text: str, size: int) -> list[str]:
    if len(text) <= size:
        return [text]
    return [text[i : i + size] for i in range(0, len(text), size)]


wa = WhatsAppClient()
