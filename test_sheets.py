"""
Prueba la conexión con Google Sheets sin tocar WhatsApp ni el LLM.

Escribe un lead de prueba y te dice exactamente qué falló si algo falla.

    python test_sheets.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from app.config import settings


def main() -> int:
    print("→ Verificando configuración...")

    cred = Path(settings.google_credentials_file)
    if not cred.exists():
        print(f"❌ No encuentro {cred.resolve()}")
        print("   Descargá el JSON de la service account y guardalo con ese nombre.")
        return 1

    if not settings.google_sheet_id:
        print("❌ Falta GOOGLE_SHEET_ID en el .env")
        print("   Es lo que va entre /d/ y /edit en la URL de tu planilla.")
        return 1

    import json

    email = json.loads(cred.read_text()).get("client_email", "?")
    print(f"   Service account: {email}")
    print(f"   Sheet ID: {settings.google_sheet_id}")
    print(f"   Hoja: {settings.google_worksheet_name}")

    print("→ Escribiendo un lead de prueba...")
    from app import sheets

    ok = sheets.append_lead(
        phone="5491100000000",
        profile_name="Prueba",
        source="test",
        collected={
            "nombre": "Juan Prueba",
            "localidad": "Rosario",
            "pedido": "2 docenas de empanadas",
            "modalidad": "envío",
            "direccion": "San Martín 1234",
        },
        estado="Test - borrar",
    )

    if not ok:
        print()
        print("❌ Falló. Las causas típicas:")
        print("   - No compartiste la planilla con el email de la service account.")
        print(f"     Compartila con: {email} (permiso Editor)")
        print("   - El GOOGLE_SHEET_ID está mal copiado.")
        print("   - No habilitaste la Google Sheets API en el proyecto de Cloud.")
        return 1

    print()
    print("✅ Listo. Abrí la planilla, tenés una fila nueva (borrala después).")
    print(f"   https://docs.google.com/spreadsheets/d/{settings.google_sheet_id}")
    print(f"   Columnas: {', '.join(sheets.HEADERS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
