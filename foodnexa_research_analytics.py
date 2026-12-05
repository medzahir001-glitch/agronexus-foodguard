"""
FOODNEXA Research Analytics V7
Compact, read-only multi-table analytics for the FOODNEXA Supabase schema.

Design goals:
- Two-column chart layout to reduce vertical whitespace.
- Compact Plotly doughnut charts.
- Preserve exploratory filters, source tables, CSV exports and read-only behavior.
- Missing / untested values are never interpreted as zero, negative or compliant.
"""
from __future__ import annotations

import json
from typing import Any

import pandas as pd
import streamlit as st

from foodnexa_supabase import get_supabase_client

TABLES = {
    "Lots / Traçabilité": "foodnexa_traceability_batches",
    "Évaluations du risque": "risk_assessments",
    "Résultats laboratoire": "foodnexa_lab_results",
    "Observations scientifiques": "research_observations",
}

COLORS = {
    "blue": "#1672C4",
    "blue_light": "#83C7F4",
    "green": "#16834A",
    "green_light": "#9BD8B2",
    "red": "#D83A3A",
    "orange": "#E69A32",
    "pink": "#F3A5AE",
    "gray": "#AAB7B0",
    "ink": "#20352B",
}


def _fetch(table: str, limit: int = 5000) -> pd.DataFrame:
    result = (
        get_supabase_client()
        .table(table)
        .select("*")
        .limit(limit)
        .execute()
    )
    return pd.DataFrame(result.data or [])


def _text_series(df: pd.DataFrame, column: str) -> pd.Series:
    if column not in df.columns:
        return pd.Series([""] * len(df), index=df.index, dtype="object")
    return df[column].map(lambda x: "" if x is None else str(x).strip())


def _batch_column(df: pd.DataFrame) -> str | None:
    for col in ("batch_code", "batch_id", "batch_reference", "lot_code"):
        if col in df.columns:
            return col
    return None


def _filter_batch(df: pd.DataFrame, selected: str) -> pd.DataFrame:
    if not selected or selected == "Tous les lots":
        return df
    col = _batch_column(df)
    if col is None:
        return df.iloc[0:0].copy()
    return df[_text_series(df, col).str.casefold() == selected.casefold()].copy()


def _safe_download(df: pd.DataFrame, filename: str, label: str) -> None:
    if df.empty:
        st.caption("Aucune ligne à exporter.")
        return
    export = df.copy()
    for col in export.columns:
        export[col] = export[col].map(
            lambda v: json.dumps(v, ensure_ascii=False, default=str)
            if isinstance(v, (dict, list, tuple)) else v
        )
    st.download_button(
        label,
        data=export.to_csv(index=False).encode("utf-8-sig"),
        file_name=filename,
        mime="text/csv",
        use_container_width=False,
    )


def _donut(labels: list[str], values: list[int], center: str,
           colors: list[str], height: int = 230):
    """Return a compact Plotly doughnut; no chart is created for empty data."""
    import plotly.graph_objects as go

    cleaned = [
        (str(label), int(value), colors[i % len(colors)])
        for i, (label, value) in enumerate(zip(labels, values))
        if value is not None and int(value) > 0
    ]
    if not cleaned:
        return None

    fig = go.Figure(
        data=[
            go.Pie(
                labels=[x[0] for x in cleaned],
                values=[x[1] for x in cleaned],
                hole=0.68,
                sort=False,
                direction="clockwise",
                marker={
                    "colors": [x[2] for x in cleaned],
                    "line": {"color": "#FFFFFF", "width": 2},
                },
                textinfo="percent",
                textposition="inside",
                insidetextfont={"size": 10, "color": "#FFFFFF"},
                hovertemplate="<b>%{label}</b><br>Nombre : %{value}<br>Part : %{percent}<extra></extra>",
            )
        ]
    )
    fig.update_layout(
        height=height,
        margin={"l": 4, "r": 4, "t": 4, "b": 34},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        showlegend=True,
        legend={
            "orientation": "h",
            "yanchor": "top",
            "y": -0.08,
            "xanchor": "center",
            "x": 0.5,
            "font": {"size": 9, "color": COLORS["ink"]},
        },
        annotations=[
            {
                "text": str(center),
                "x": 0.5,
                "y": 0.5,
                "showarrow": False,
                "font": {"size": 20, "color": COLORS["ink"], "family": "Arial"},
            }
        ],
        font={"family": "Arial", "color": COLORS["ink"], "size": 10},
    )
    return fig


def _render_chart(container, title: str, labels: list[str], values: list[int],
                  center: str, colors: list[str], empty_message: str):
    with container:
        st.markdown(f"**{title}**")
        if not any(int(v) > 0 for v in values):
            st.info(empty_message)
            return
        try:
            import plotly  # noqa: F401
            fig = _donut(labels, values, center, colors)
            if fig is not None:
                st.plotly_chart(
                    fig,
                    use_container_width=True,
                    config={"displayModeBar": False, "responsive": True},
                )
        except ImportError:
            st.warning("Plotly n'est pas installé. Ajoutez `plotly>=5.18.0` dans requirements.txt.")


def render_research_analytics() -> None:
    st.title("📊 FOODNEXA Research Analytics V7")
    st.caption(
        "Vue exploratoire multi-tables : traçabilité, risques, laboratoire et observations."
    )
    st.warning(
        "Analyse descriptive uniquement. Les données manquantes ou non testées "
        "ne sont jamais interprétées comme zéro, négatives ou conformes."
    )

    try:
        datasets = {label: _fetch(table) for label, table in TABLES.items()}
    except Exception as exc:
        st.error("Impossible de charger les tables Supabase.")
        st.caption(f"Type d'erreur : {type(exc).__name__}")
        st.code(str(exc)[:1200])
        st.info(
            "Vérifiez la connexion Supabase et les droits de lecture du rôle "
            "utilisé par l'application."
        )
        return

    lots = datasets["Lots / Traçabilité"]
    risks = datasets["Évaluations du risque"]
    labs = datasets["Résultats laboratoire"]
    research = datasets["Observations scientifiques"]

    lot_codes: list[str] = []
    if not lots.empty and "batch_code" in lots.columns:
        lot_codes.extend(_text_series(lots, "batch_code").tolist())
    for frame in (risks, labs, research):
        col = _batch_column(frame)
        if col:
            lot_codes.extend(_text_series(frame, col).tolist())
    lot_codes = sorted({
        value for value in lot_codes
        if value and value.casefold() not in {"none", "nan", "null"}
    })

    selected_batch = st.selectbox(
        "Filtrer par numéro de lot",
        ["Tous les lots"] + lot_codes,
        index=0,
    )

    lots_f = _filter_batch(lots, selected_batch)
    risks_f = _filter_batch(risks, selected_batch)
    labs_f = _filter_batch(labs, selected_batch)
    research_f = _filter_batch(research, selected_batch)

    # KPI row
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Lots", len(lots_f))
    k2.metric("Évaluations de risque", len(risks_f))
    k3.metric("Résultats laboratoire", len(labs_f))
    k4.metric("Observations scientifiques", len(research_f))

    st.divider()

    # Compact overview: domain distribution donut and its exact count table.
    st.subheader("Vue d'ensemble des données")
    domain_labels = list(TABLES.keys())
    domain_values = [len(lots_f), len(risks_f), len(labs_f), len(research_f)]
    left, right = st.columns([1, 1.25], gap="medium")
    _render_chart(
        left,
        "Répartition des enregistrements par domaine",
        domain_labels,
        domain_values,
        str(sum(domain_values)),
        [COLORS["blue"], COLORS["blue_light"], COLORS["red"], COLORS["pink"]],
        "Aucun enregistrement dans les domaines sélectionnés.",
    )
    with right:
        st.markdown("**Détail des enregistrements**")
        summary = pd.DataFrame({
            "Domaine": domain_labels,
            "Enregistrements": domain_values,
        })
        st.dataframe(
            summary,
            hide_index=True,
            use_container_width=True,
            height=190,
        )

    st.divider()

    # Risk analytics: side-by-side charts, not vertically stacked.
    st.subheader("Évaluations du risque")
    status_labels: list[str] = []
    status_values: list[int] = []
    if not risks_f.empty and "analysis_status" in risks_f.columns:
        status = (
            risks_f["analysis_status"]
            .fillna("Non renseigné")
            .astype(str)
            .str.strip()
            .replace("", "Non renseigné")
            .value_counts()
        )
        status_labels = [str(x) for x in status.index]
        status_values = [int(x) for x in status.values]

    risk_labels: list[str] = []
    risk_values: list[int] = []
    if not risks_f.empty and "risk_level" in risks_f.columns:
        # Only explicitly assigned levels are counted; null/blank stays unclassified.
        valid = risks_f["risk_level"].dropna().astype(str).str.strip()
        valid = valid[valid.ne("")]
        if not valid.empty:
            dist = valid.value_counts()
            risk_labels = [str(x) for x in dist.index]
            risk_values = [int(x) for x in dist.values]

    risk_left, risk_right = st.columns(2, gap="medium")
    _render_chart(
        risk_left,
        "Répartition des statuts d'analyse",
        status_labels,
        status_values,
        str(sum(status_values)),
        [COLORS["blue"], COLORS["blue_light"], COLORS["orange"], COLORS["gray"]],
        "Aucun statut d'analyse renseigné.",
    )
    _render_chart(
        risk_right,
        "Distribution des niveaux de risque attribués",
        risk_labels,
        risk_values,
        str(sum(risk_values)),
        [COLORS["green"], COLORS["red"], COLORS["orange"], COLORS["blue_light"]],
        "Aucun niveau de risque attribué aux analyses filtrées.",
    )

    if not risks_f.empty and "data_completeness" in risks_f.columns:
        completeness = pd.to_numeric(
            risks_f["data_completeness"], errors="coerce"
        ).dropna()
        if not completeness.empty:
            st.metric(
                "Complétude moyenne documentée",
                f"{completeness.mean():.1f}%",
            )

    st.divider()

    # Source tables: preserve full data and CSV exports.
    if not labs_f.empty:
        st.subheader("Résultats laboratoire")
        st.caption(
            "Les champs et valeurs sont présentés tels qu'enregistrés. "
            "Une absence de résultat ne signifie pas un résultat négatif."
        )
        st.dataframe(labs_f, use_container_width=True, hide_index=True)
        _safe_download(
            labs_f,
            "foodnexa_lab_results.csv",
            "Exporter les résultats laboratoire",
        )
    else:
        st.subheader("Résultats laboratoire")
        st.info("Aucun résultat laboratoire pour le filtre sélectionné.")

    if not research_f.empty:
        st.subheader("Observations scientifiques")
        st.dataframe(research_f, use_container_width=True, hide_index=True)
        _safe_download(
            research_f,
            "foodnexa_research_observations.csv",
            "Exporter les observations",
        )
    else:
        st.subheader("Observations scientifiques")
        st.info("Aucune observation scientifique pour le filtre sélectionné.")

    if not lots_f.empty:
        st.subheader("Registre de traçabilité")
        display_cols = [
            col for col in (
                "batch_code", "product_name", "product_category", "supplier_name",
                "received_date", "production_date", "expiry_date", "current_status"
            ) if col in lots_f.columns
        ]
        st.dataframe(
            lots_f[display_cols] if display_cols else lots_f,
            use_container_width=True,
            hide_index=True,
        )
        _safe_download(
            lots_f,
            "foodnexa_traceability_batches.csv",
            "Exporter le registre de traçabilité",
        )
    else:
        st.subheader("Registre de traçabilité")
        st.info("Aucun lot pour le filtre sélectionné.")

    if not risks_f.empty:
        st.subheader("Historique des évaluations")
        display_cols = [
            col for col in (
                "batch_id", "analysis_date", "risk_score", "risk_level",
                "data_completeness", "analysis_status"
            ) if col in risks_f.columns
        ]
        st.dataframe(
            risks_f[display_cols] if display_cols else risks_f,
            use_container_width=True,
            hide_index=True,
        )
        _safe_download(
            risks_f,
            "foodnexa_risk_assessments.csv",
            "Exporter les évaluations de risque",
        )
    else:
        st.subheader("Historique des évaluations")
        st.info("Aucune évaluation pour le filtre sélectionné.")

    st.divider()
    st.caption(
        "Source : tables Supabase. Vue en lecture seule ; aucune donnée "
        "n'est créée, modifiée ou supprimée par cette page."
    )
