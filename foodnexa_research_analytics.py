"""
FOODNEXA Research Analytics V3
Read-only multi-table analytics for the verified Supabase schema.
Does not write, update, or delete any data.
"""
from __future__ import annotations

import json
from datetime import date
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

def render_research_analytics() -> None:
    st.title("📊 FOODNEXA Research Analytics V3")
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
        st.code(f"{type(exc).__name__}: {exc}")
        st.info(
            "Vérifiez la connexion Supabase et les droits de lecture du rôle "
            "utilisé par l'application."
        )
        return

    lots = datasets["Lots / Traçabilité"]
    risks = datasets["Évaluations du risque"]
    labs = datasets["Résultats laboratoire"]
    research = datasets["Observations scientifiques"]

    lot_codes = []
    if not lots.empty and "batch_code" in lots.columns:
        lot_codes.extend(_text_series(lots, "batch_code").tolist())
    for frame in (risks, labs, research):
        col = _batch_column(frame)
        if col:
            lot_codes.extend(_text_series(frame, col).tolist())
    lot_codes = sorted({v for v in lot_codes if v and v.casefold() not in {"none", "nan", "null"}})

    selected_batch = st.selectbox(
        "Filtrer par numéro de lot",
        ["Tous les lots"] + lot_codes,
        index=0,
    )

    lots_f = _filter_batch(lots, selected_batch)
    risks_f = _filter_batch(risks, selected_batch)
    labs_f = _filter_batch(labs, selected_batch)
    research_f = _filter_batch(research, selected_batch)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Lots", len(lots_f))
    c2.metric("Évaluations de risque", len(risks_f))
    c3.metric("Résultats laboratoire", len(labs_f))
    c4.metric("Observations scientifiques", len(research_f))

    st.divider()
    st.subheader("Activité par domaine")
    summary = pd.DataFrame({
        "Domaine": list(TABLES.keys()),
        "Enregistrements": [
            len(lots_f), len(risks_f), len(labs_f), len(research_f)
        ],
    })
    st.bar_chart(summary.set_index("Domaine"), height=260)
    st.dataframe(summary, hide_index=True, use_container_width=True)

    if not risks_f.empty:
        st.subheader("Évaluations du risque")
        if "analysis_status" in risks_f.columns:
            status = (
                risks_f["analysis_status"].fillna("Non renseigné")
                .astype(str).value_counts().rename_axis("Statut")
                .reset_index(name="Nombre")
            )
            st.markdown("**Statut des analyses**")
            st.bar_chart(status.set_index("Statut"), height=220)
        if "risk_level" in risks_f.columns:
            valid = risks_f["risk_level"].dropna().astype(str).str.strip()
            valid = valid[valid.ne("")]
            if not valid.empty:
                risk_dist = valid.value_counts().rename_axis("Niveau").reset_index(name="Nombre")
                st.markdown("**Distribution des niveaux attribués uniquement**")
                st.bar_chart(risk_dist.set_index("Niveau"), height=220)
            else:
                st.info("Aucun niveau de risque attribué aux analyses filtrées.")
        if "data_completeness" in risks_f.columns:
            comp = pd.to_numeric(risks_f["data_completeness"], errors="coerce").dropna()
            if not comp.empty:
                st.metric("Complétude moyenne documentée", f"{comp.mean():.1f}%")

    if not labs_f.empty:
        st.subheader("Résultats laboratoire")
        st.caption(
            "Les champs et valeurs sont présentés tels qu'enregistrés. "
            "Une absence de résultat ne signifie pas un résultat négatif."
        )
        st.dataframe(labs_f, use_container_width=True, hide_index=True)
        _safe_download(labs_f, "foodnexa_lab_results.csv", "Exporter les résultats laboratoire")

    if not research_f.empty:
        st.subheader("Observations scientifiques")
        st.dataframe(research_f, use_container_width=True, hide_index=True)
        _safe_download(research_f, "foodnexa_research_observations.csv", "Exporter les observations")

    if not lots_f.empty:
        st.subheader("Registre de traçabilité")
        display_cols = [
            c for c in (
                "batch_code", "product_name", "product_category", "supplier_name",
                "received_date", "production_date", "expiry_date", "current_status"
            ) if c in lots_f.columns
        ]
        st.dataframe(
            lots_f[display_cols] if display_cols else lots_f,
            use_container_width=True,
            hide_index=True,
        )

    if not risks_f.empty:
        st.subheader("Historique des évaluations")
        display_cols = [
            c for c in (
                "batch_id", "analysis_date", "risk_score", "risk_level",
                "data_completeness", "analysis_status"
            ) if c in risks_f.columns
        ]
        st.dataframe(
            risks_f[display_cols] if display_cols else risks_f,
            use_container_width=True,
            hide_index=True,
        )
        _safe_download(risks_f, "foodnexa_risk_assessments.csv", "Exporter les évaluations de risque")

    st.divider()
    st.caption(
        "Source : tables Supabase vérifiées. Vue en lecture seule ; aucune donnée "
        "n'est modifiée par cette page."
    )
