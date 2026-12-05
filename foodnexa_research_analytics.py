
"""
FOODNEXA Research Analytics V6
Compact Donut Charts
Read-only multi-table analytics.
No database writes, updates, or deletes.
"""

from __future__ import annotations

import json

import pandas as pd
import plotly.express as px
import streamlit as st

from foodnexa_supabase import get_supabase_client


TABLES = {
    "Lots / Traçabilité": "foodnexa_traceability_batches",
    "Évaluations du risque": "risk_assessments",
    "Résultats laboratoire": "foodnexa_lab_results",
    "Observations scientifiques": "research_observations",
}


# =========================================================
# 1. SUPABASE DATA
# =========================================================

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
        return pd.Series("", index=df.index, dtype="object")

    return df[column].map(
        lambda value: "" if value is None else str(value).strip()
    )


def _valid_text(value) -> bool:
    text = str(value).strip()

    return text.casefold() not in {
        "",
        "none",
        "nan",
        "null",
    }


# =========================================================
# 2. LOT FILTERING
# =========================================================

def _filter_by_lot(
    df: pd.DataFrame,
    selected_batch: str,
    table_type: str,
    lot_id: str | None = None,
) -> pd.DataFrame:

    if selected_batch == "Tous les lots":
        return df.copy()

    if df.empty:
        return df.copy()

    # Risk assessments use batch_code as text.
    if table_type == "risks":

        if "batch_id" not in df.columns:
            return df.iloc[0:0].copy()

        return df[
            _text_series(df, "batch_id").str.casefold()
            == selected_batch.casefold()
        ].copy()

    # Laboratory results use traceability UUID.
    if table_type == "labs":

        if "batch_id" not in df.columns or not lot_id:
            return df.iloc[0:0].copy()

        return df[
            _text_series(df, "batch_id").str.casefold()
            == lot_id.casefold()
        ].copy()

    # Scientific observations use traceability_batch_id.
    if table_type == "research":

        if "traceability_batch_id" not in df.columns or not lot_id:
            return df.iloc[0:0].copy()

        return df[
            _text_series(
                df,
                "traceability_batch_id"
            ).str.casefold()
            == lot_id.casefold()
        ].copy()

    # Traceability uses batch_code.
    if table_type == "lots":

        if "batch_code" not in df.columns:
            return df.iloc[0:0].copy()

        return df[
            _text_series(df, "batch_code").str.casefold()
            == selected_batch.casefold()
        ].copy()

    return df.iloc[0:0].copy()


# =========================================================
# 3. COMPACT DONUT CHART
# =========================================================

def show_donut_chart(
    df: pd.DataFrame,
    names: str,
    values: str,
    title: str,
    height: int = 210,
) -> None:

    if df.empty:
        st.info("Aucune donnée disponible pour ce graphique.")
        return

    if names not in df.columns or values not in df.columns:
        st.info("Les colonnes nécessaires sont indisponibles.")
        return

    chart_data = df[[names, values]].copy()

    chart_data[values] = pd.to_numeric(
        chart_data[values],
        errors="coerce",
    )

    chart_data = chart_data.dropna(subset=[values])
    chart_data = chart_data[chart_data[values] > 0]

    if chart_data.empty:
        st.info("Aucune valeur disponible pour ce graphique.")
        return

    total = chart_data[values].sum()

    fig = px.pie(
        chart_data,
        names=names,
        values=values,
        hole=0.68,
    )

    fig.update_traces(
        textposition="inside",
        textinfo="percent",
        insidetextorientation="horizontal",
        marker=dict(
            line=dict(
                color="white",
                width=1,
            )
        ),
        hovertemplate=(
            "<b>%{label}</b><br>"
            "Nombre : %{value}<br>"
            "Pourcentage : %{percent}"
            "<extra></extra>"
        ),
        textfont=dict(size=10),
    )

    fig.update_layout(
        height=height,
        margin=dict(
            t=35,
            b=5,
            l=5,
            r=5,
        ),
        showlegend=True,
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=-0.12,
            xanchor="center",
            x=0.5,
            font=dict(size=9),
        ),
        title=dict(
            text=title,
            x=0.02,
            xanchor="left",
            font=dict(size=12),
        ),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        annotations=[
            dict(
                text=f"<b>{total:g}</b>",
                x=0.5,
                y=0.5,
                showarrow=False,
                font=dict(size=14),
            )
        ],
    )

    st.plotly_chart(
        fig,
        use_container_width=True,
        config={
            "displayModeBar": False,
            "responsive": True,
        },
    )


# =========================================================
# 4. CSV EXPORT
# =========================================================

def _safe_download(
    df: pd.DataFrame,
    filename: str,
    label: str,
) -> None:

    if df.empty:
        st.caption("Aucune ligne à exporter.")
        return

    export = df.copy()

    for col in export.columns:
        export[col] = export[col].map(
            lambda value: json.dumps(
                value,
                ensure_ascii=False,
                default=str,
            )
            if isinstance(value, (dict, list, tuple))
            else value
        )

    st.download_button(
        label=label,
        data=export.to_csv(index=False).encode("utf-8-sig"),
        file_name=filename,
        mime="text/csv",
    )


# =========================================================
# 5. DATA COMPLETENESS
# =========================================================

def _display_completeness(risks: pd.DataFrame) -> None:

    if "data_completeness" not in risks.columns:
        return

    values = pd.to_numeric(
        risks["data_completeness"],
        errors="coerce",
    ).dropna()

    if values.empty:
        st.info("Complétude non renseignée.")
        return

    average = float(values.mean())

    # Support both 0-1 and 0-100 storage formats.
    if 0 <= average <= 1:
        average *= 100

    st.metric(
        "Complétude moyenne documentée",
        f"{average:.1f}%",
    )


# =========================================================
# 6. MAIN RESEARCH ANALYTICS PAGE
# =========================================================

def render_research_analytics() -> None:

    st.title("📊 FOODNEXA Research Analytics V6")

    st.caption(
        "Analyse exploratoire multi-tables : traçabilité, "
        "risques, laboratoire et observations scientifiques."
    )

    st.warning(
        "Analyse descriptive uniquement. Les données manquantes "
        "ou non testées ne sont jamais interprétées comme zéro, "
        "négatives ou conformes."
    )

    # -----------------------------------------------------
    # Load Supabase tables
    # -----------------------------------------------------

    try:

        datasets = {
            key: _fetch(table)
            for key, table in TABLES.items()
        }

    except Exception as exc:

        st.error("Impossible de charger les tables Supabase.")

        st.code(
            f"{type(exc).__name__}: {exc}"
        )

        st.info(
            "Vérifiez la connexion Supabase et les droits "
            "de lecture du rôle utilisé par l'application."
        )

        return

    lots = datasets["Lots / Traçabilité"]
    risks = datasets["Évaluations du risque"]
    labs = datasets["Résultats laboratoire"]
    research = datasets["Observations scientifiques"]

    # -----------------------------------------------------
    # Build lot selector
    # -----------------------------------------------------

    lot_mapping = {}

    if not lots.empty and "batch_code" in lots.columns:

        for _, row in lots.iterrows():

            code = str(row.get("batch_code") or "").strip()
            lot_id = str(row.get("id") or "").strip()

            if _valid_text(code):
                lot_mapping[code] = lot_id

    lot_codes = sorted(
        lot_mapping.keys(),
        key=str.casefold,
    )

    selected_batch = st.selectbox(
        "Filtrer par numéro de lot",
        ["Tous les lots"] + lot_codes,
        index=0,
    )

    selected_lot_id = (
        lot_mapping.get(selected_batch)
        if selected_batch != "Tous les lots"
        else None
    )

    # -----------------------------------------------------
    # Apply filters
    # -----------------------------------------------------

    lots_f = _filter_by_lot(
        lots,
        selected_batch,
        "lots",
        selected_lot_id,
    )

    risks_f = _filter_by_lot(
        risks,
        selected_batch,
        "risks",
        selected_lot_id,
    )

    labs_f = _filter_by_lot(
        labs,
        selected_batch,
        "labs",
        selected_lot_id,
    )

    research_f = _filter_by_lot(
        research,
        selected_batch,
        "research",
        selected_lot_id,
    )

    # -----------------------------------------------------
    # Main indicators
    # -----------------------------------------------------

    st.divider()
    st.subheader("Vue d'ensemble")

    c1, c2, c3, c4 = st.columns(4)

    c1.metric("Lots", len(lots_f))
    c2.metric("Évaluations de risque", len(risks_f))
    c3.metric("Résultats laboratoire", len(labs_f))
    c4.metric("Observations scientifiques", len(research_f))

    # -----------------------------------------------------
    # Activity donut
    # -----------------------------------------------------

    st.divider()
    st.subheader("Activité par domaine")

    summary = pd.DataFrame({
        "Domaine": list(TABLES.keys()),
        "Enregistrements": [
            len(lots_f),
            len(risks_f),
            len(labs_f),
            len(research_f),
        ],
    })

    show_donut_chart(
        summary,
        "Domaine",
        "Enregistrements",
        "Répartition des enregistrements",
        height=210,
    )

    st.dataframe(
        summary,
        hide_index=True,
        use_container_width=True,
    )

    # -----------------------------------------------------
    # Risk analytics
    # -----------------------------------------------------

    st.divider()
    st.subheader("Évaluations du risque")

    if risks_f.empty:

        st.info(
            "Aucune évaluation de risque pour ce filtre."
        )

    else:

        if "analysis_status" in risks_f.columns:

            status_values = (
                risks_f["analysis_status"]
                .fillna("Non renseigné")
                .astype(str)
                .str.strip()
                .replace("", "Non renseigné")
            )

            status = (
                status_values
                .value_counts()
                .rename_axis("Statut")
                .reset_index(name="Nombre")
            )

            show_donut_chart(
                status,
                "Statut",
                "Nombre",
                "Répartition des statuts d'analyse",
                height=210,
            )

        if "risk_level" in risks_f.columns:

            valid_levels = (
                risks_f["risk_level"]
                .dropna()
                .astype(str)
                .str.strip()
            )

            valid_levels = valid_levels[
                valid_levels.ne("")
            ]

            if not valid_levels.empty:

                distribution = (
                    valid_levels
                    .value_counts()
                    .rename_axis("Niveau")
                    .reset_index(name="Nombre")
                )

                show_donut_chart(
                    distribution,
                    "Niveau",
                    "Nombre",
                    "Distribution des niveaux de risque attribués",
                    height=210,
                )

            else:

                st.info(
                    "Aucun niveau de risque attribué "
                    "aux analyses filtrées."
                )

        _display_completeness(risks_f)

        display_cols = [
            col for col in (
                "batch_id",
                "analysis_date",
                "risk_score",
                "risk_level",
                "data_completeness",
                "analysis_status",
            )
            if col in risks_f.columns
        ]

        st.markdown("**Historique des évaluations**")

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

    # -----------------------------------------------------
    # Laboratory results
    # -----------------------------------------------------

    st.divider()
    st.subheader("Résultats laboratoire")

    st.caption(
        "Les champs et valeurs sont présentés tels qu'enregistrés. "
        "Une absence de résultat ne signifie pas un résultat négatif."
    )

    if labs_f.empty:

        st.info(
            "Aucun résultat laboratoire pour ce filtre."
        )

    else:

        st.dataframe(
            labs_f,
            use_container_width=True,
            hide_index=True,
        )

        _safe_download(
            labs_f,
            "foodnexa_lab_results.csv",
            "Exporter les résultats laboratoire",
        )

    # -----------------------------------------------------
    # Scientific observations
    # -----------------------------------------------------

    st.divider()
    st.subheader("Observations scientifiques")

    if research_f.empty:

        st.info(
            "Aucune observation scientifique pour ce filtre."
        )

    else:

        st.dataframe(
            research_f,
            use_container_width=True,
            hide_index=True,
        )

        _safe_download(
            research_f,
            "foodnexa_research_observations.csv",
            "Exporter les observations",
        )

    # -----------------------------------------------------
    # Traceability register
    # -----------------------------------------------------

    st.divider()
    st.subheader("Registre de traçabilité")

    if lots_f.empty:

        st.info(
            "Aucun lot pour ce filtre."
        )

    else:

        display_cols = [
            col for col in (
                "batch_code",
                "product_name",
                "product_category",
                "supplier_name",
                "received_date",
                "production_date",
                "expiry_date",
                "current_status",
            )
            if col in lots_f.columns
        ]

        st.dataframe(
            lots_f[display_cols] if display_cols else lots_f,
            use_container_width=True,
            hide_index=True,
        )

    # -----------------------------------------------------
    # Footer
    # -----------------------------------------------------

    st.divider()

    st.caption(
        "Source : tables Supabase. Vue en lecture seule. "
        "Aucune donnée n'est modifiée par cette page."
    )
