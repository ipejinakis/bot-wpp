"""
Simulador de conversación por consola.

Corre el mismo motor que el bot real, sin WhatsApp, sin Sheets y sin conexión
a internet. Sirve para ajustar las preguntas antes de tocar nada de Meta.

    python simulate.py
    python simulate.py --auto        # pedido con envío
    python simulate.py --auto retiro # pedido con retiro
"""

from __future__ import annotations

import argparse
import json
import sys

from app import flow
from app.config import missing_required

GUIONES = {
    "envio": [
        "Juan Pejinakis",
        "Rosario",
        "10 cajones de cerveza y 5 de gaseosa",
        "delivery",
        "San Martín 1234",
        "confirmar",
    ],
    "retiro": [
        "Ana Gomez",
        "Funes",
        "3 cajones de agua",
        "paso a retirar",
        "si",
    ],
}


def mostrar(replies: list[flow.Reply]) -> None:
    for r in replies:
        print(f"\n🤖 {r.text}")
        if r.buttons:
            print("   [ " + " ] [ ".join(r.buttons) + " ]")
    print()


def conversar(auto: str | None) -> int:
    collected: dict[str, str] = {}
    errores = 0

    mostrar(flow.saludo_inicial())

    guion = iter(GUIONES.get(auto, [])) if auto else None

    while True:
        if guion is not None:
            try:
                texto = next(guion)
            except StopIteration:
                print("⚠️  Se acabó el guion sin cerrar la conversación.")
                break
            print(f"👤 {texto}")
        else:
            texto = input("👤 ").strip()
            if texto.lower() in {"salir", "exit", "q"}:
                break
            if not texto:
                continue

        res = flow.handle(collected, texto, errores)
        collected, errores = res.collected, res.errores
        mostrar(res.replies)

        if res.cerrado:
            print(f"── conversación cerrada · estado: {res.estado_lead}")
            break

    print("─" * 60)
    print("DATOS CAPTURADOS:")
    print(json.dumps(collected, indent=2, ensure_ascii=False))

    faltan = missing_required(collected)
    print("✅ Pedido completo" if not faltan else f"❌ Faltan: {faltan}")
    return 0 if not faltan else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument(
        "--auto",
        nargs="?",
        const="envio",
        choices=list(GUIONES),
        help="corre un guion en vez de pedir input",
    )
    sys.exit(conversar(p.parse_args().auto))
