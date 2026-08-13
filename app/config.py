"""
Configuracion central del bot.

ACA definis las preguntas. El bot las hace en el orden de la lista SLOTS, una
por vez, y no avanza hasta tener una respuesta valida. Cambiar esta lista
cambia todo: las preguntas, la validacion, las columnas de Google Sheets y el
resumen final. No hay que tocar nada mas.
"""

from dataclasses import dataclass, field
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


# --------------------------------------------------------------------------
# 1. Variables de entorno
# --------------------------------------------------------------------------
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # WhatsApp Cloud API
    wa_phone_number_id: str
    wa_access_token: str
    wa_verify_token: str
    wa_app_secret: str = ""
    wa_app_id: str = ""     # "Identificador de la app" del panel de Meta

    # Google Sheets
    # En local se usa el archivo. En la nube no se puede subir el JSON al repo,
    # asi que se pega su contenido entero en GOOGLE_CREDENTIALS_JSON.
    google_credentials_file: str = "credentials.json"
    google_credentials_json: str = ""
    google_sheet_id: str = ""
    google_worksheet_name: str = "Leads"

    # App
    database_path: str = "data/bot.db"
    log_level: str = "INFO"


settings = Settings()  # type: ignore[call-arg]


# --------------------------------------------------------------------------
# 2. Las preguntas
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Slot:
    """Una pregunta del formulario."""

    key: str                # nombre tecnico -> columna en Sheets
    label: str              # nombre legible -> header de la columna y resumen
    question: str           # el texto EXACTO que manda el bot
    required: bool = True

    # Si tiene opciones, se mandan como botones de WhatsApp (maximo 3).
    # La respuesta se valida contra esta lista.
    options: list[str] = field(default_factory=list)

    # Palabras que tambien cuentan como una opcion valida. Sin esto, un cliente
    # que escribe "delivery" en vez de tocar el boton "envio" queda trabado.
    aliases: dict[str, list[str]] = field(default_factory=dict)

    # Largo minimo para dar la respuesta por valida. Filtra los "ok", "si", "?"
    min_len: int = 2

    # Se pregunta solo si esta funcion devuelve True. None = se pregunta siempre.
    depends_on: str = ""    # formato "campo=valor"

    error: str = "No te entendí. ¿Me lo repetís?"


SLOTS: list[Slot] = [
    Slot(
        key="nombre",
        label="Nombre y apellido",
        question="¿Cuál es tu nombre y apellido?",
        min_len=3,
        error="Necesito tu nombre y apellido para registrar el pedido. ¿Me los pasás?",
    ),
    Slot(
        key="localidad",
        label="Localidad",
        question="¿En qué localidad estás?",
        min_len=3,
        error="¿Me decís la localidad? Por ejemplo: Rosario.",
    ),
    Slot(
        key="pedido",
        label="Pedido",
        question=(
            "¿Qué querés pedir? Contame los productos y las cantidades.\n\n"
            "Por ejemplo: 10 cajones de cerveza y 5 de gaseosa."
        ),
        min_len=3,
        error="Contame qué productos necesitás y en qué cantidad.",
    ),
    Slot(
        key="modalidad",
        label="Retiro o envío",
        question="¿Lo pasás a retirar o preferís que te lo enviemos?",
        options=["Retiro", "Envío"],
        aliases={
            "Retiro": ["retiro", "retirar", "retira", "paso a retirar", "lo busco"],
            "Envío": ["envio", "enviar", "envien", "delivery", "mandar",
                      "domicilio", "reparto", "me lo mandan"],
        },
        error="Elegí una de las dos opciones tocando un botón: retiro o envío.",
    ),
    Slot(
        key="direccion",
        label="Dirección",
        question="¿A qué dirección lo enviamos? Calle y altura, por favor.",
        depends_on="modalidad=Envío",
        min_len=5,
        error="Necesito la calle y la altura. Por ejemplo: San Martín 1234.",
    ),
]


def aplica(slot: Slot, collected: dict) -> bool:
    """True si esta pregunta corresponde segun lo que ya respondio el cliente."""
    if not slot.depends_on:
        return True
    campo, _, valor = slot.depends_on.partition("=")
    return collected.get(campo) == valor


def slots_activos(collected: dict) -> list[Slot]:
    return [s for s in SLOTS if aplica(s, collected)]


def missing_required(collected: dict) -> list[str]:
    """Que preguntas obligatorias faltan responder, segun el camino tomado."""
    return [
        s.key
        for s in slots_activos(collected)
        if s.required and not collected.get(s.key)
    ]


# --------------------------------------------------------------------------
# 3. Textos del bot
# --------------------------------------------------------------------------
BUSINESS_NAME = "Zacarias Pejinakis E Hijos S.R.L"

GREETING = (
    f"¡Hola! 👋 Soy el asistente de {BUSINESS_NAME}.\n\n"
    "Te hago unas preguntas cortas para tomar tu pedido y que alguien "
    "del equipo te contacte para confirmarlo."
)

# Resumen final antes de cerrar. Se arma solo con los datos que se respondieron.
SUMMARY_HEADER = "Repasemos que quede todo bien:"
SUMMARY_QUESTION = "¿Está correcto?"
CONFIRM_OPTIONS = ["Confirmar", "Corregir"]

CLOSING = (
    "¡Listo, {nombre}! 🙌 Ya quedó registrado tu pedido.\n\n"
    "En breve te escribe alguien del equipo para confirmarte todo. ¡Gracias!"
)

CORRECTION_MESSAGE = (
    "Ningún problema. Le paso tu pedido a una persona del equipo "
    "para que lo repase con vos. Te contactan en un rato. 🙌"
)

# Palabras con las que el cliente pide hablar con alguien de verdad.
HANDOFF_KEYWORDS = [
    "humano", "persona", "operador", "vendedor", "hablar con alguien",
    "asesor", "encargado",
]

HANDOFF_MESSAGE = (
    "Dale, le aviso a una persona del equipo para que te escriba. "
    "Te contactan en un rato. 🙌"
)

# Cortes de seguridad
MAX_TURNS = 40          # tras N mensajes, cortamos y derivamos a humano
MAX_ERRORS = 3          # tras N respuestas invalidas seguidas, derivamos

TIMEOUT_MESSAGE = (
    "Se nos hizo largo esto 😅 Le aviso a una persona del equipo "
    "para que siga con vos."
)
