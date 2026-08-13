"""
Persistencia de conversaciones en SQLite.

Por que SQLite y no un dict en memoria: si el proceso se reinicia (deploy,
crash, autoscaling) perdés todas las charlas a medias. SQLite alcanza y sobra
para el volumen tipico de este caso; si algun dia crece, cambiar a Postgres es
cambiar el connection string y poco mas.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    phone        TEXT PRIMARY KEY,
    profile_name TEXT NOT NULL DEFAULT '',
    source       TEXT NOT NULL DEFAULT 'directo',
    collected    TEXT NOT NULL DEFAULT '{}',   -- JSON: respuestas del cliente
    turns        INTEGER NOT NULL DEFAULT 0,
    errores      INTEGER NOT NULL DEFAULT 0,   -- respuestas invalidas seguidas
    exported     INTEGER NOT NULL DEFAULT 0,   -- 1 = ya fue a Sheets
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

-- Dedupe: Meta reintenta el webhook si no respondemos 200 rapido, y sin esto
-- el bot contesta dos veces el mismo mensaje.
CREATE TABLE IF NOT EXISTS processed_messages (
    message_id   TEXT PRIMARY KEY,
    processed_at TEXT NOT NULL
);
"""


@dataclass
class Conversation:
    phone: str
    profile_name: str = ""
    source: str = "directo"
    collected: dict[str, Any] = field(default_factory=dict)
    turns: int = 0
    errores: int = 0
    exported: bool = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    path = Path(settings.database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with _db() as conn:
        conn.executescript(SCHEMA)

        # Migracion para bases creadas con la version anterior del bot.
        columnas = {r["name"] for r in conn.execute("PRAGMA table_info(conversations)")}
        if "errores" not in columnas:
            conn.execute(
                "ALTER TABLE conversations ADD COLUMN errores INTEGER NOT NULL DEFAULT 0"
            )


def get_or_create(phone: str, profile_name: str = "", source: str = "directo") -> Conversation:
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM conversations WHERE phone = ?", (phone,)
        ).fetchone()

        if row is None:
            conn.execute(
                "INSERT INTO conversations (phone, profile_name, source, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (phone, profile_name, source, _now(), _now()),
            )
            return Conversation(phone=phone, profile_name=profile_name, source=source)

        return Conversation(
            phone=row["phone"],
            profile_name=row["profile_name"],
            source=row["source"],
            collected=json.loads(row["collected"]),
            turns=row["turns"],
            errores=row["errores"],
            exported=bool(row["exported"]),
        )


def save(conv: Conversation) -> None:
    with _db() as conn:
        conn.execute(
            """UPDATE conversations
               SET profile_name = ?, source = ?, collected = ?,
                   turns = ?, errores = ?, exported = ?, updated_at = ?
               WHERE phone = ?""",
            (
                conv.profile_name,
                conv.source,
                json.dumps(conv.collected, ensure_ascii=False),
                conv.turns,
                conv.errores,
                int(conv.exported),
                _now(),
                conv.phone,
            ),
        )


def reset(phone: str) -> None:
    """Borra la conversacion. Util para testear o si el lead vuelve a escribir."""
    with _db() as conn:
        conn.execute("DELETE FROM conversations WHERE phone = ?", (phone,))


def already_processed(message_id: str) -> bool:
    """True si ya procesamos este mensaje. Marca el id de forma atomica."""
    with _db() as conn:
        try:
            conn.execute(
                "INSERT INTO processed_messages (message_id, processed_at) VALUES (?, ?)",
                (message_id, _now()),
            )
            return False
        except sqlite3.IntegrityError:
            return True
