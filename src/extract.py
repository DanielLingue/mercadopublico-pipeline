import json
import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

# Configuración de logs para ver el progreso en terminal y en GitHub Actions
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger(__name__)

BASE_URL = "https://api.mercadopublico.cl/servicios/v1/publico/licitaciones.json"
RAW_DIR = Path("data/raw")


def get_ticket() -> str:
    """Carga el ticket desde .env o variables de entorno (GitHub Secrets)."""
    load_dotenv()
    ticket = os.getenv("MERCADOPUBLICO_TICKET")
    if not ticket:
        raise ValueError(
            "No se encontró MERCADOPUBLICO_TICKET. "
            "Configúralo en tu archivo .env o en GitHub Secrets."
        )
    return ticket.strip()


def fetch_with_retry(
    session: requests.Session,
    params: dict[str, str],
    max_retries: int = 4,
    base_delay: float = 2.0,
) -> dict[str, Any]:
    """Ejecuta un GET con reintentos y backoff ante errores 500/429 o código 10500."""
    for attempt in range(1, max_retries + 1):
        try:
            response = session.get(BASE_URL, params=params, timeout=30)
            if response.status_code == 200:
                payload = response.json()
                # La API a veces devuelve HTTP 200 con un JSON de error interno (ej. 10500)
                if "Codigo" in payload and "Listado" not in payload:
                    wait = base_delay * attempt
                    logger.warning(
                        f"API devolvió aviso interno ({payload.get('Codigo')}: "
                        f"{payload.get('Mensaje')}). Reintento {attempt}/{max_retries} en {wait}s..."
                    )
                    time.sleep(wait)
                    continue
                return payload

            wait = base_delay * attempt
            logger.warning(
                f"HTTP {response.status_code}. Reintento {attempt}/{max_retries} en {wait}s..."
            )
            time.sleep(wait)

        except requests.RequestException as exc:
            wait = base_delay * attempt
            logger.warning(
                f"Error de red ({exc}). Reintento {attempt}/{max_retries} en {wait}s..."
            )
            time.sleep(wait)

    raise RuntimeError(f"Falló la consulta tras {max_retries} intentos: {params.get('codigo') or params.get('fecha')}")


def extract_licitaciones(
    target_date: datetime | None = None,
    max_details: int = 60,
    pause_seconds: float = 1.2,
) -> Path:
    """
    Extrae el listado de licitaciones de una fecha y descarga el detalle
    de hasta `max_details` licitaciones para respetar los límites de la API.
    """
    ticket = get_ticket()
    # Por defecto consultamos ayer, para tener el día cerrado completo
    if target_date is None:
        target_date = datetime.now() - timedelta(days=1)

    fecha_api = target_date.strftime("%d%m%Y")
    fecha_iso = target_date.strftime("%Y-%m-%d")

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    session = requests.Session()

    logger.info(f"Consultando listado de licitaciones para {fecha_iso} (fecha={fecha_api})...")
    listado_json = fetch_with_retry(session, {"fecha": fecha_api, "ticket": ticket})
    listado = listado_json.get("Listado", [])
    total_listado = len(listado)
    logger.info(f"Se encontraron {total_listado} licitaciones en el listado diario.")

    # Extraer detalle individual (limitado para evitar bloqueos y ejecuciones eternas)
    codigos = [item["CodigoExterno"] for item in listado[:max_details] if item.get("CodigoExterno")]
    detalles: list[dict[str, Any]] = []
    errores: list[dict[str, str]] = []

    for idx, codigo in enumerate(codigos, start=1):
        try:
            detail_json = fetch_with_retry(session, {"codigo": codigo, "ticket": ticket})
            items = detail_json.get("Listado", [])
            if items:
                detalles.append(items[0])
            else:
                errores.append({"codigo": codigo, "motivo": "Listado vacío en detalle"})
        except Exception as exc:
            logger.error(f"No se pudo obtener detalle de {codigo}: {exc}")
            errores.append({"codigo": codigo, "motivo": str(exc)})

        if idx % 10 == 0 or idx == len(codigos):
            logger.info(f"Progreso detalles: {idx}/{len(codigos)} (errores: {len(errores)})")

        time.sleep(pause_seconds)

    # Guardamos el archivo raw con metadatos de auditoría de ingesta
    output_payload = {
        "metadata": {
            "extracted_at_utc": datetime.utcnow().isoformat() + "Z",
            "target_date": fecha_iso,
            "total_in_daily_list": total_listado,
            "requested_details": len(codigos),
            "downloaded_details": len(detalles),
            "failed_details": len(errores),
        },
        "errors": errores,
        "licitaciones": detalles,
    }

    output_path = RAW_DIR / f"licitaciones_{target_date.strftime('%Y%m%d')}.json"
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(output_payload, f, ensure_ascii=False, indent=2)

    logger.info(f"Archivo raw guardado en: {output_path}")
    return output_path


if __name__ == "__main__":
    # Para probar rápido la primera vez, bajamos 25 detalles.
    # Luego en el pipeline automático lo subiremos a 60-100 diarios.
    extract_licitaciones(max_details=25)