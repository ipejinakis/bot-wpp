"""
Diagnostica la conexión con la Cloud API sin exponer el token en pantalla.

Verifica, en orden:
  1. Que el token sirva y el phone number ID exista.
  2. Que la app esté suscripta a la cuenta de WhatsApp Business.
     Este es el paso que la interfaz de Meta no muestra claro y el que suele
     faltar cuando el webhook está verificado pero nunca llega un POST.

    python check_meta.py            # solo diagnostica
    python check_meta.py --fix      # además suscribe la app si falta
"""

from __future__ import annotations

import sys

import httpx

from app.config import settings

GRAPH = "https://graph.facebook.com/v21.0"


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.wa_access_token}"}


def main(fix: bool, waba_arg: str = "") -> int:
    if not settings.wa_access_token:
        print("❌ Falta WA_ACCESS_TOKEN en el .env")
        return 1

    with httpx.Client(timeout=20) as c:
        # ---- 1. El token y el numero ----
        print("→ Verificando el número...")
        r = c.get(
            f"{GRAPH}/{settings.wa_phone_number_id}",
            params={"fields": "display_phone_number,verified_name,id"},
            headers=_headers(),
        )
        if r.status_code != 200:
            print(f"❌ {r.status_code}: {r.text}")
            if r.status_code == 401:
                print("   El token venció o es inválido. Generá uno nuevo.")
            if r.status_code == 404:
                print("   El WA_PHONE_NUMBER_ID no existe o no es de esta app.")
            return 1

        num = r.json()
        print(f"   ✓ {num.get('display_phone_number')} ({num.get('verified_name', '')})")

        # ---- 2. La cuenta de negocio dueña del numero ----
        # Los numeros de prueba no exponen este campo, por eso se puede pasar
        # el ID a mano como argumento.
        waba = waba_arg
        if not waba:
            r = c.get(
                f"{GRAPH}/{settings.wa_phone_number_id}",
                params={"fields": "whatsapp_business_account"},
                headers=_headers(),
            )
            waba = (r.json().get("whatsapp_business_account") or {}).get("id", "")

        if not waba:
            print("⚠️  No pude deducir la cuenta de WhatsApp Business desde el número.")
            print("   Buscala en el panel de Meta ('Identificador de la cuenta de")
            print("   WhatsApp Business') y pasala como argumento:")
            print("       python check_meta.py --fix TU_WABA_ID")
            return 1

        print(f"   ✓ Cuenta de WhatsApp Business: {waba}")

        # ---- 3. La suscripcion, que es lo que suele faltar ----
        print("→ Verificando que la app esté suscripta...")
        r = c.get(f"{GRAPH}/{waba}/subscribed_apps", headers=_headers())
        if r.status_code != 200:
            print(f"❌ {r.status_code}: {r.text}")
            return 1

        apps = r.json().get("data", [])
        ids = []
        for a in apps:
            info = a.get("whatsapp_business_api_data", {})
            ids.append(str(info.get("id", "")))
            print(f"   · {info.get('name')} (id {info.get('id')})")

        # OJO: que haya "alguna" app suscripta no alcanza. Meta suscribe sola
        # una app interna ("WA DevX Webhook Events 1P App") que es la que
        # alimenta la tabla de webhooks de prueba del panel. Si esa es la unica,
        # los eventos se ven en la interfaz de Meta pero nunca llegan a tu URL.
        propia = settings.wa_app_id and settings.wa_app_id in ids

        if propia:
            print()
            print("✅ Tu app está suscripta. Todo en orden del lado de Meta.")
            print("   Si igual no llegan mensajes, revisá que la URL guardada en")
            print("   Meta sea la misma que muestra ngrok ahora.")
            return 0

        if not settings.wa_app_id:
            print()
            print("⚠️  No puedo confirmar si TU app está en esa lista.")
            print("   Cargá WA_APP_ID en el .env con el 'Identificador de la app'")
            print("   que figura arriba de todo en el panel de Meta.")
            return 1

        print()
        print(f"❌ Tu app ({settings.wa_app_id}) NO está suscripta a la cuenta.")
        print("   Por eso el webhook se verifica pero nunca recibe un POST.")

        if not fix:
            print()
            print("   Corregilo con: python check_meta.py --fix")
            return 1

        print("→ Suscribiendo la app...")
        r = c.post(f"{GRAPH}/{waba}/subscribed_apps", headers=_headers())
        if r.status_code == 200 and r.json().get("success"):
            print("   ✓ Listo. Mandá un mensaje al número y debería llegar.")
            return 0

        print(f"❌ No se pudo suscribir: {r.status_code} {r.text}")
        print("   Suele ser que al token le falta el permiso")
        print("   whatsapp_business_management.")
        return 1


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sys.exit(main(fix="--fix" in sys.argv, waba_arg=args[0] if args else ""))
