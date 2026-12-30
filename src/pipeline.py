import argparse
import logging
from datetime import datetime, timedelta

from src.extract import extract_licitaciones
from src.transform import run_transform

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger(__name__)


def run_pipeline(days_ago: int = 1, max_details: int = 50, pause_seconds: float = 2.0) -> None:
    target_date = datetime.now() - timedelta(days=days_ago)
    logger.info(
        f"Iniciando pipeline | Fecha objetivo: {target_date.strftime('%Y-%m-%d')} | "
        f"Max detalles: {max_details}"
    )

    raw_path = extract_licitaciones(
        target_date=target_date,
        max_details=max_details,
        pause_seconds=pause_seconds,
    )
    logger.info(f"Extracción finalizada: {raw_path}")

    report = run_transform()
    logger.info(
        "Pipeline completado | "
        f"Limpios: {report['clean_records']} | "
        f"Cuarentena: {report['quarantine_records']} ({report['discard_rate_pct']}%) | "
        f"Sesgo regional máx: {report['regional_bias_check']['max_diff_pp']} pp"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pipeline diario de Mercado Público")
    parser.add_argument("--days-ago", type=int, default=1, help="Días hacia atrás a consultar (default: 1 = ayer)")
    parser.add_argument("--max-details", type=int, default=50, help="Máximo de licitaciones a detallar por corrida")
    parser.add_argument("--pause", type=float, default=2.0, help="Pausa en segundos entre llamadas")
    args = parser.parse_args()

    run_pipeline(days_ago=args.days_ago, max_details=args.max_details, pause_seconds=args.pause)