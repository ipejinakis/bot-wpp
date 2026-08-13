"""
Motor del bot: una maquina de estados sobre la lista SLOTS.

No hay LLM. El estado es simplemente "que campos ya tengo": la proxima pregunta
es el primer slot aplicable sin responder. Eso hace que el bot sea totalmente
predecible y reproducible, y que testearlo sea trivial.

Estados posibles:
    preguntando  -> falta al menos un slot obligatorio
    confirmando  -> estan todos, se muestra el resumen y se esperan botones
    cerrado      -> el cliente confirmo, o pidio un humano, o se corto por limite
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Literal

from app.config import (
    CLOSING,
    CONFIRM_OPTIONS,
    CORRECTION_MESSAGE,
    GREETING,
    HANDOFF_KEYWORDS,
    HANDOFF_MESSAGE,
    MAX_ERRORS,
    SUMMARY_HEADER,
    SUMMARY_QUESTION,
    Slot,
    slots_activos,
)

Estado = Literal["preguntando", "confirmando", "cerrado"]


@dataclass
class Reply:
    """Un mensaje a enviar. Si trae botones, va como mensaje interactivo."""

    text: str
    buttons: list[str] = field(default_factory=list)


@dataclass
class Result:
    replies: list[Reply]
    collected: dict[str, str]
    errores: int                    # respuestas invalidas seguidas
    cerrado: bool = False
    estado_lead: str = ""           # que se escribe en la columna Estado de Sheets


# --------------------------------------------------------------------------
# Normalizacion
# --------------------------------------------------------------------------
def _norm(texto: str) -> str:
    """Minusculas, sin acentos y sin espacios de sobra, para comparar."""
    sin_acentos = "".join(
        c for c in unicodedata.normalize("NFD", texto)
        if unicodedata.category(c) != "Mn"
    )
    return sin_acentos.lower().strip()


def _match_opcion(slot: Slot, texto: str) -> str | None:
    """
    Devuelve la opcion canonica que eligio el cliente, o None si no matchea.

    Acepta el titulo exacto del boton, el numero de opcion, y los alias
    configurados. Los alias se buscan con limites de palabra: sin eso, el alias
    "1" matcheaba dentro de "10 cajones de cerveza" y el bot daba por elegida
    una opcion que el cliente nunca dijo.
    """
    t = _norm(texto)

    for opcion in slot.options:
        if t == _norm(opcion):
            return opcion

    # "1" o "2" solo valen si el mensaje entero es ese numero.
    if t.isdigit():
        i = int(t)
        if 1 <= i <= len(slot.options):
            return slot.options[i - 1]

    for opcion, alias in slot.aliases.items():
        for a in alias:
            if re.search(rf"\b{re.escape(_norm(a))}\b", t):
                return opcion

    return None


def pide_humano(texto: str) -> bool:
    t = _norm(texto)
    return any(_norm(k) in t for k in HANDOFF_KEYWORDS)


# --------------------------------------------------------------------------
# Preguntas
# --------------------------------------------------------------------------
def proxima_pregunta(collected: dict[str, str]) -> Slot | None:
    """El primer slot aplicable que todavia no tiene respuesta."""
    for slot in slots_activos(collected):
        if not collected.get(slot.key):
            return slot
    return None


def _preguntar(slot: Slot) -> Reply:
    return Reply(text=slot.question, buttons=list(slot.options))


def _resumen(collected: dict[str, str]) -> Reply:
    lineas = [
        f"*{s.label}:* {collected[s.key]}"
        for s in slots_activos(collected)
        if collected.get(s.key)
    ]
    texto = f"{SUMMARY_HEADER}\n\n" + "\n".join(lineas) + f"\n\n{SUMMARY_QUESTION}"
    return Reply(text=texto, buttons=list(CONFIRM_OPTIONS))


# --------------------------------------------------------------------------
# Entrada del flujo
# --------------------------------------------------------------------------
def saludo_inicial() -> list[Reply]:
    """Lo que manda el bot cuando alguien escribe por primera vez."""
    primera = proxima_pregunta({})
    replies = [Reply(text=GREETING)]
    if primera:
        replies.append(_preguntar(primera))
    return replies


def handle(collected: dict[str, str], texto: str, errores: int = 0) -> Result:
    """
    Procesa un mensaje del cliente y devuelve que responder.

    `collected` no se muta: se trabaja sobre una copia y se devuelve la nueva.
    """
    collected = dict(collected)

    if pide_humano(texto):
        return Result(
            replies=[Reply(text=HANDOFF_MESSAGE)],
            collected=collected,
            errores=0,
            cerrado=True,
            estado_lead="Pidió hablar con una persona",
        )

    pendiente = proxima_pregunta(collected)

    # ---- Ya respondio todo: estamos esperando la confirmacion ----
    if pendiente is None:
        eleccion = _match_confirmacion(texto)

        if eleccion == "Confirmar":
            return Result(
                replies=[Reply(text=CLOSING.format(nombre=collected.get("nombre", "")))],
                collected=collected,
                errores=0,
                cerrado=True,
                estado_lead="Nuevo",
            )

        if eleccion == "Corregir":
            return Result(
                replies=[Reply(text=CORRECTION_MESSAGE)],
                collected=collected,
                errores=0,
                cerrado=True,
                estado_lead="A revisar - el cliente pidió corregir",
            )

        # No toco ningun boton: reenviamos el resumen.
        return _con_error(collected, errores, [_resumen(collected)])

    # ---- Falta responder: validamos contra el slot pendiente ----
    if pendiente.options:
        opcion = _match_opcion(pendiente, texto)
        if opcion is None:
            return _con_error(
                collected, errores,
                [Reply(text=pendiente.error, buttons=list(pendiente.options))],
            )
        collected[pendiente.key] = opcion
    else:
        limpio = texto.strip()
        if len(limpio) < pendiente.min_len:
            return _con_error(collected, errores, [Reply(text=pendiente.error)])
        collected[pendiente.key] = limpio

    # ---- Siguiente paso ----
    siguiente = proxima_pregunta(collected)
    if siguiente:
        return Result([_preguntar(siguiente)], collected, errores=0)

    return Result([_resumen(collected)], collected, errores=0)


def _match_confirmacion(texto: str) -> str | None:
    t = _norm(texto)
    if t in {"confirmar", "si", "sí", "ok", "dale", "correcto", "esta bien", "1"}:
        return "Confirmar"
    if t in {"corregir", "no", "mal", "cambiar", "2"}:
        return "Corregir"
    return None


def _con_error(collected: dict[str, str], errores: int, replies: list[Reply]) -> Result:
    """
    Suma un error. Si el cliente se traba MAX_ERRORS veces seguidas, cortamos y
    derivamos: insistir con la misma pregunta es la forma mas rapida de perder
    un pedido.
    """
    errores += 1

    if errores >= MAX_ERRORS:
        return Result(
            replies=[Reply(text=HANDOFF_MESSAGE)],
            collected=collected,
            errores=errores,
            cerrado=True,
            estado_lead="Incompleto - el cliente se trabó",
        )

    return Result(replies, collected, errores=errores)
