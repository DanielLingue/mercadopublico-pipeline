import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger(__name__)

RAW_DIR = Path("data/raw")
PROCESSED_DIR = Path("data/processed")
REPORTS_DIR = Path("data/reports")

ESTADO_MAP = {
    5: "Publicada",
    6: "Cerrada",
    7: "Desierta",
    8: "Adjudicada",
    18: "Revocada",
    19: "Suspendida",
}

MONEDA_MAP = {
    "CLP": "CLP",
    "CLF": "UF",
    "UF": "UF",
    "UTM": "UTM",
    "USD": "USD",
    "EUR": "EUR",
}


def clean_text(value: Any) -> str | None:
    """Limpia espacios redundantes y devuelve None si el texto queda vacío."""
    if value is None or pd.isna(value):
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text if text else None


def normalize_region(value: Any) -> str:
    """Estandariza nombres de regiones de Chile ante variaciones de texto."""
    text = clean_text(value)
    if not text:
        return "Sin Región Informada"

    lower = text.lower()
    replacements = {
        "metropolitana": "Región Metropolitana de Santiago",
        "valpara": "Región de Valparaíso",
        "biob": "Región del Biobío",
        "bío-bío": "Región del Biobío",
        "araucan": "Región de La Araucanía",
        "los lagos": "Región de Los Lagos",
        "los ríos": "Región de Los Ríos",
        "los rios": "Región de Los Ríos",
        "maule": "Región del Maule",
        "o'higgins": "Región de O'Higgins",
        "ohiggins": "Región de O'Higgins",
        "coquimbo": "Región de Coquimbo",
        "antofagasta": "Región de Antofagasta",
        "atacama": "Región de Atacama",
        "tarapac": "Región de Tarapacá",
        "arica": "Región de Arica y Parinacota",
        "ñuble": "Región de Ñuble",
        "nuble": "Región de Ñuble",
        "ays": "Región de Aysén",
        "ais": "Región de Aysén",
        "magallanes": "Región de Magallanes",
    }
    for key, canonical in replacements.items():
        if key in lower:
            return canonical
    return text


def flatten_licitacion(item: dict[str, Any], target_date: str) -> dict[str, Any]:
    """Aplana el JSON anidado de Mercado Público a un diccionario plano."""
    comprador = item.get("Comprador") or {}
    fechas = item.get("Fechas") or {}
    items_block = item.get("Items") or {}

    codigo_estado = item.get("CodigoEstado")
    moneda_raw = clean_text(item.get("Moneda"))
    moneda_norm = MONEDA_MAP.get(moneda_raw.upper(), moneda_raw.upper()) if moneda_raw else "Sin Moneda"

    return {
        "source_date": target_date,
        "codigo_externo": clean_text(item.get("CodigoExterno")),
        "nombre": clean_text(item.get("Nombre")),
        "tipo_licitacion": clean_text(item.get("Tipo")),
        "codigo_estado": codigo_estado,
        "estado": ESTADO_MAP.get(codigo_estado, clean_text(item.get("Estado")) or "Desconocido"),
        "organismo": clean_text(comprador.get("NombreOrganismo")),
        "rut_unidad": clean_text(comprador.get("RutUnidad")),
        "comuna": clean_text(comprador.get("ComunaUnidad")) or "Sin Comuna",
        "region_raw": clean_text(comprador.get("RegionUnidad")),
        "region": normalize_region(comprador.get("RegionUnidad")),
        "moneda": moneda_norm,
        "monto_estimado": item.get("MontoEstimado"),
        "cantidad_items": items_block.get("Cantidad"),
        "fecha_creacion": fechas.get("FechaCreacion"),
        "fecha_publicacion": fechas.get("FechaPublicacion"),
        "fecha_cierre": fechas.get("FechaCierre"),
        "fecha_adjudicacion": fechas.get("FechaAdjudicacion"),
    }


def load_all_raw_files() -> tuple[pd.DataFrame, int]:
    """Lee todos los JSON de data/raw/ y construye un DataFrame consolidado."""
    raw_files = sorted(RAW_DIR.glob("licitaciones_*.json"))
    if not raw_files:
        raise FileNotFoundError(f"No se encontraron archivos JSON en {RAW_DIR}")

    rows: list[dict[str, Any]] = []
    for path in raw_files:
        with path.open("r", encoding="utf-8") as f:
            payload = json.load(f)
        target_date = payload.get("metadata", {}).get("target_date", path.stem.replace("licitaciones_", ""))
        for lic in payload.get("licitaciones", []):
            rows.append(flatten_licitacion(lic, target_date))

    df = pd.DataFrame(rows)
    logger.info(f"Leídos {len(raw_files)} archivo(s) raw con {len(df)} registros totales.")
    return df, len(raw_files)


def compute_regional_bias(df_before: pd.DataFrame, df_after: pd.DataFrame) -> dict[str, Any]:
    """Compara la distribución regional (%) antes y después de la limpieza."""
    if df_before.empty or df_after.empty:
        return {"max_diff_pp": 0.0, "bias_detected": False, "details": {}}

    dist_before = (df_before["region"].value_counts(normalize=True) * 100).round(2)
    dist_after = (df_after["region"].value_counts(normalize=True) * 100).round(2)

    comparison = pd.DataFrame({"before_pct": dist_before, "after_pct": dist_after}).fillna(0.0)
    comparison["diff_pp"] = (comparison["after_pct"] - comparison["before_pct"]).abs().round(2)

    max_diff = float(comparison["diff_pp"].max())
    return {
        "max_diff_pp": max_diff,
        "bias_detected": max_diff > 2.0,  # Umbral: > 2 puntos porcentuales
        "details": comparison.to_dict(orient="index"),
    }


def run_transform() -> dict[str, Any]:
    """Ejecuta limpieza, reglas de calidad, cuarentena y reporte de auditoría."""
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    df, n_files = load_all_raw_files()
    total_raw = len(df)

    # 1. Conversión de tipos
    date_cols = ["fecha_creacion", "fecha_publicacion", "fecha_cierre", "fecha_adjudicacion"]
    for col in date_cols:
        df[col] = pd.to_datetime(df[col], errors="coerce")

    df["monto_estimado"] = pd.to_numeric(df["monto_estimado"], errors="coerce")
    df["cantidad_items"] = pd.to_numeric(df["cantidad_items"], errors="coerce").astype("Int64")

    # 2. Deduplicación (conservamos la captura más reciente por codigo_externo)
    df = df.sort_values("source_date")
    dup_mask = df.duplicated(subset=["codigo_externo"], keep="last")
    n_duplicates = int(dup_mask.sum())
    df_dedup = df[~dup_mask].copy()

    # 3. Evaluación de reglas de calidad (motivos de cuarentena)
    reasons: list[list[str]] = [[] for _ in range(len(df_dedup))]

    for idx, row in enumerate(df_dedup.itertuples(index=False)):
        if not row.codigo_externo:
            reasons[idx].append("codigo_externo_nulo")
        if pd.isna(row.fecha_publicacion) or pd.isna(row.fecha_cierre):
            reasons[idx].append("fechas_criticas_nulas")
        elif row.fecha_cierre < row.fecha_publicacion:
            reasons[idx].append("fecha_cierre_anterior_a_publicacion")
        if pd.notna(row.monto_estimado) and row.monto_estimado < 0:
            reasons[idx].append("monto_negativo")

    df_dedup["dq_issues"] = ["; ".join(r) if r else None for r in reasons]

    quarantine_mask = df_dedup["dq_issues"].notna()
    df_quarantine = df_dedup[quarantine_mask].copy()
    df_clean = df_dedup[~quarantine_mask].drop(columns=["dq_issues"]).copy()

    # 4. Variables derivadas y flags de completitud (sin descartar por monto nulo)
    df_clean["dias_publicacion_a_cierre"] = (
        (df_clean["fecha_cierre"] - df_clean["fecha_publicacion"]).dt.total_seconds() / 86400
    ).round(2)
    df_clean["tiene_monto_estimado"] = df_clean["monto_estimado"].notna() & (df_clean["monto_estimado"] > 0)
    df_clean["region_normalizada_cambio"] = df_clean["region_raw"].fillna("") != df_clean["region"]

    # 5. Análisis de sesgo regional
    regional_bias = compute_regional_bias(df_dedup, df_clean)

    # 6. Guardar salidas en Parquet
    clean_path = PROCESSED_DIR / "licitaciones_clean.parquet"
    quarantine_path = PROCESSED_DIR / "licitaciones_quarantine.parquet"
    df_clean.to_parquet(clean_path, index=False)
    df_quarantine.to_parquet(quarantine_path, index=False)

    # 7. Reporte de auditoría
    n_clean = len(df_clean)
    n_quarantine = len(df_quarantine)
    discard_pct = round((n_quarantine / len(df_dedup)) * 100, 2) if len(df_dedup) else 0.0
    missing_amount_pct = round((~df_clean["tiene_monto_estimado"]).mean() * 100, 2) if n_clean else 0.0
    region_fixed_count = int(df_clean["region_normalizada_cambio"].sum())

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "raw_files_processed": n_files,
        "total_raw_records": total_raw,
        "duplicates_removed": n_duplicates,
        "records_evaluated": len(df_dedup),
        "clean_records": n_clean,
        "quarantine_records": n_quarantine,
        "discard_rate_pct": discard_pct,
        "missing_or_zero_amount_pct": missing_amount_pct,
        "regions_normalized_count": region_fixed_count,
        "quarantine_breakdown": df_quarantine["dq_issues"].value_counts().to_dict(),
        "regional_bias_check": {
            "max_diff_pp": regional_bias["max_diff_pp"],
            "bias_detected": regional_bias["bias_detected"],
        },
        "regional_distribution": regional_bias["details"],
    }

    report_path = REPORTS_DIR / "dq_report_latest.json"
    with report_path.open("w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    # Histórico de corridas en CSV para graficar evolución en Streamlit
    history_path = REPORTS_DIR / "dq_history.csv"
    history_row = pd.DataFrame([{
        "run_at_utc": report["generated_at_utc"],
        "raw_files": n_files,
        "total_raw": total_raw,
        "duplicates_removed": n_duplicates,
        "clean_records": n_clean,
        "quarantine_records": n_quarantine,
        "discard_rate_pct": discard_pct,
        "missing_amount_pct": missing_amount_pct,
        "max_regional_bias_pp": regional_bias["max_diff_pp"],
    }])
    if history_path.exists():
        history_df = pd.concat([pd.read_csv(history_path), history_row], ignore_index=True)
    else:
        history_df = history_row
    history_df.to_csv(history_path, index=False)

    logger.info(
        f"Transformación lista | Limpios: {n_clean} | Cuarentena: {n_quarantine} "
        f"({discard_pct}%) | Sin monto: {missing_amount_pct}% | "
        f"Sesgo regional máx: {regional_bias['max_diff_pp']} pp"
    )
    return report


if __name__ == "__main__":
    run_transform()