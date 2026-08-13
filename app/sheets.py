"""
Exportacion de leads a Google Sheets.

Setup (una sola vez):
1. console.cloud.google.com -> crear proyecto -> habilitar "Google Sheets API".
2. Crear una Service Account -> Keys -> Add key -> JSON. Guardalo como credentials.json.
3. Abrir el JSON, copiar el "client_email" (algo@proyecto.iam.gserviceaccount.com).
4. En tu Google Sheet: Compartir -> pegar ese email -> permiso de Editor.
5. Copiar el ID del sheet de la URL y ponerlo en GOOGLE_SHEET_ID.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

import gspread
from google.oauth2.service_account import Credentials

from app.config import SLOTS, settings

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

# Columnas fijas + una por cada slot definido en config.py
BASE_HEADERS = ["Fecha", "Teléfono", "Nombre WhatsApp", "Origen"]
HEADERS = BASE_HEADERS + [s.label for s in SLOTS] + ["Estado"]


def _credentials() -> Credentials:
    """
    Las credenciales salen de la variable de entorno si existe, y si no del
    archivo. En la nube se usa la variable porque el credentials.json no se
    sube al repo (está en el .gitignore, y con razón).
    """
    if settings.google_credentials_json:
        return Credentials.from_service_account_info(
            json.loads(settings.google_credentials_json), scopes=SCOPES
        )
    return Credentials.from_service_account_file(
        settings.google_credentials_file, scopes=SCOPES
    )


@lru_cache(maxsize=1)
def _worksheet() -> gspread.Worksheet:
    """Abre (o crea) la hoja y garantiza que los headers esten puestos."""
    sh = gspread.authorize(_credentials()).open_by_key(settings.google_sheet_id)

    try:
        ws = sh.worksheet(settings.google_worksheet_name)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(
            title=settings.google_worksheet_name, rows=1000, cols=len(HEADERS)
        )

    if ws.row_values(1) != HEADERS:
        ws.update(range_name="A1", values=[HEADERS])
        ws.format(
            f"A1:{chr(64 + len(HEADERS))}1",
            {"textFormat": {"bold": True}, "backgroundColor": {"red": 0.9, "green": 0.9, "blue": 0.9}},
        )
    return ws


def append_lead(
    phone: str,
    profile_name: str,
    source: str,
    collected: dict[str, Any],
    estado: str = "Nuevo",
) -> bool:
    """
    Agrega una fila con el lead. Devuelve True si salio bien.

    Nunca relanza la excepcion: si Sheets se cae no queremos que el bot deje de
    responderle al cliente. El error queda en el log y el lead sigue en SQLite,
    asi que se puede reexportar despues.
    """
    fecha = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
    row = (
        [fecha, phone, profile_name, source]
        + [str(collected.get(s.key, "")) for s in SLOTS]
        + [estado]
    )

    try:
        _worksheet().append_row(row, value_input_option="USER_ENTERED")
        log.info("Lead exportado a Sheets: %s", phone)
        return True
    except Exception:
        log.exception("Falló la exportación a Sheets del lead %s", phone)
        return False
