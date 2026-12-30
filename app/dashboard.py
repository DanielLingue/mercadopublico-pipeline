import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

st.set_page_config(
    page_title="Mercado Público Chile | Pipeline & Calidad de Datos",
    page_icon="📊",
    layout="wide",
)

CLEAN_PATH = Path("data/processed/licitaciones_clean.parquet")
QUARANTINE_PATH = Path("data/processed/licitaciones_quarantine.parquet")
REPORT_PATH = Path("data/reports/dq_report_latest.json")
HISTORY_PATH = Path("data/reports/dq_history.csv")


@st.cache_data(ttl=300)
def load_data():
    if not CLEAN_PATH.exists() or not REPORT_PATH.exists():
        return None, None, None, None

    df_clean = pd.read_parquet(CLEAN_PATH)
    df_quarantine = (
        pd.read_parquet(QUARANTINE_PATH) if QUARANTINE_PATH.exists() else pd.DataFrame()
    )
    with REPORT_PATH.open("r", encoding="utf-8") as f:
        report = json.load(f)

    df_history = pd.read_csv(HISTORY_PATH) if HISTORY_PATH.exists() else pd.DataFrame()
    return df_clean, df_quarantine, report, df_history


df_clean, df_quarantine, report, df_history = load_data()

if df_clean is None:
    st.error("No se encontraron datos procesados. Ejecuta `python -m src.pipeline` primero.")
    st.stop()

# --- Encabezado ---
st.title("📊 Monitor de Licitaciones — Mercado Público Chile")
st.caption(
    f"Pipeline automatizado diario vía GitHub Actions | "
    f"Última actualización UTC: **{report.get('generated_at_utc', 'N/D')}** | "
    f"Archivos raw consolidados: **{report.get('raw_files_processed', 0)}**"
)

# --- Barra lateral de filtros ---
st.sidebar.header("Filtros de Negocio")

regiones = sorted(df_clean["region"].dropna().unique())
sel_regiones = st.sidebar.multiselect("Región", regiones, default=regiones)

estados = sorted(df_clean["estado"].dropna().unique())
sel_estados = st.sidebar.multiselect("Estado", estados, default=estados)

monedas = sorted(df_clean["moneda"].dropna().unique())
sel_monedas = st.sidebar.multiselect("Moneda", monedas, default=monedas)

df_filtered = df_clean[
    df_clean["region"].isin(sel_regiones)
    & df_clean["estado"].isin(sel_estados)
    & df_clean["moneda"].isin(sel_monedas)
].copy()

# --- Pestañas principales ---
tab_negocio, tab_calidad = st.tabs(["🏛️ Panorama de Licitaciones", "🛡️ Auditoría de Calidad de Datos"])

with tab_negocio:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Licitaciones limpias", f"{len(df_filtered):,}")

    pct_con_monto = (
        round(df_filtered["tiene_monto_estimado"].mean() * 100, 1) if len(df_filtered) else 0.0
    )
    c2.metric("Con monto informado", f"{pct_con_monto}%")

    mediana_dias = (
        round(df_filtered["dias_publicacion_a_cierre"].median(), 1) if len(df_filtered) else 0.0
    )
    c3.metric("Mediana días al cierre", f"{mediana_dias} días")
    c4.metric("Regiones activas", f"{df_filtered['region'].nunique()}")

    st.divider()

    col_left, col_right = st.columns([3, 2])

    with col_left:
        reg_counts = (
            df_filtered["region"].value_counts().reset_index(name="licitaciones")
            .rename(columns={"index": "region"})
        )
        fig_reg = px.bar(
            reg_counts,
            x="licitaciones",
            y="region",
            orientation="h",
            title="Licitaciones limpias por región",
            labels={"licitaciones": "Cantidad", "region": ""},
            text_auto=True,
        )
        fig_reg.update_layout(yaxis={"categoryorder": "total ascending"}, height=420)
        st.plotly_chart(fig_reg, use_container_width=True)

    with col_right:
        moneda_counts = (
            df_filtered["moneda"].value_counts().reset_index(name="licitaciones")
            .rename(columns={"index": "moneda"})
        )
        fig_mon = px.pie(
            moneda_counts,
            names="moneda",
            values="licitaciones",
            hole=0.45,
            title="Distribución por moneda declarada",
        )
        fig_mon.update_layout(height=420)
        st.plotly_chart(fig_mon, use_container_width=True)

    st.subheader("Detalle de licitaciones filtradas")
    cols_show = [
        "source_date",
        "codigo_externo",
        "nombre",
        "organismo",
        "region",
        "estado",
        "moneda",
        "monto_estimado",
        "dias_publicacion_a_cierre",
    ]
    st.dataframe(
        df_filtered[cols_show].sort_values("source_date", ascending=False),
        use_container_width=True,
        hide_index=True,
    )

with tab_calidad:
    bias_info = report.get("regional_bias_check", {})
    max_diff = bias_info.get("max_diff_pp", 0.0)
    bias_flag = bias_info.get("bias_detected", False)

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Evaluados (sin dup.)", f"{report.get('records_evaluated', 0):,}")
    k2.metric("En cuarentena", f"{report.get('quarantine_records', 0):,}")
    k3.metric("Tasa de descarte", f"{report.get('discard_rate_pct', 0.0)}%")
    k4.metric("Regiones normalizadas", f"{report.get('regions_normalized_count', 0):,}")
    k5.metric(
        "Sesgo regional máx.",
        f"{max_diff} pp",
        delta="Alerta (> 2 pp)" if bias_flag else "Dentro de umbral",
        delta_color="inverse" if bias_flag else "normal",
    )

    if bias_flag:
        st.warning(
            f"Se detectó una variación máxima de **{max_diff} pp** en la distribución regional tras "
            "enviar registros inválidos a cuarentena. Con muestras pequeñas el impacto porcentual es "
            "más sensible; monitorea esta métrica a medida que el pipeline acumula días."
        )
    else:
        st.success(
            f"Validación de sesgo aprobada: la limpieza modificó el peso regional en a lo sumo **{max_diff} pp**."
        )

    st.divider()
    col_q1, col_q2 = st.columns(2)

    with col_q1:
        reg_dist = report.get("regional_distribution", {})
        if reg_dist:
            df_bias = (
                pd.DataFrame.from_dict(reg_dist, orient="index")
                .reset_index()
                .rename(columns={"index": "region"})
            )
            df_bias_melt = df_bias.melt(
                id_vars="region",
                value_vars=["before_pct", "after_pct"],
                var_name="etapa",
                value_name="porcentaje",
            )
            df_bias_melt["etapa"] = df_bias_melt["etapa"].map(
                {"before_pct": "Antes de limpiar", "after_pct": "Después de limpiar"}
            )
            fig_bias = px.bar(
                df_bias_melt,
                x="porcentaje",
                y="region",
                color="etapa",
                barmode="group",
                orientation="h",
                title="Distribución regional (%) antes vs. después de la limpieza",
                labels={"porcentaje": "% del total", "region": "", "etapa": ""},
            )
            fig_bias.update_layout(height=460)
            st.plotly_chart(fig_bias, use_container_width=True)

    with col_q2:
        breakdown = report.get("quarantine_breakdown", {})
        if breakdown:
            df_q_reason = pd.DataFrame(
                list(breakdown.items()), columns=["motivo", "registros"]
            )
            fig_q = px.bar(
                df_q_reason,
                x="motivo",
                y="registros",
                title="Motivos de envío a cuarentena",
                text_auto=True,
            )
            fig_q.update_layout(height=460)
            st.plotly_chart(fig_q, use_container_width=True)
        else:
            st.info("No hay registros en cuarentena en la última corrida.")

    if not df_history.empty and len(df_history) > 1:
        st.subheader("Evolución histórica del pipeline")
        fig_hist = px.line(
            df_history,
            x="run_at_utc",
            y=["clean_records", "quarantine_records"],
            markers=True,
            title="Registros limpios vs. cuarentena por ejecución",
            labels={"run_at_utc": "Ejecución (UTC)", "value": "Registros", "variable": "Serie"},
        )
        st.plotly_chart(fig_hist, use_container_width=True)

    if not df_quarantine.empty:
        st.subheader("Registros en cuarentena (auditoría)")
        q_cols = [
            c
            for c in [
                "source_date",
                "codigo_externo",
                "organismo",
                "region",
                "estado",
                "fecha_publicacion",
                "fecha_cierre",
                "dq_issues",
            ]
            if c in df_quarantine.columns
        ]
        st.dataframe(df_quarantine[q_cols], use_container_width=True, hide_index=True)