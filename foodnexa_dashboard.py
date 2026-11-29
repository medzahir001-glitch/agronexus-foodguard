"""FOODNEXA Scientific Data Cleaning page UI V2.

This module only renders the Streamlit page. It does not write to Supabase or source CSVs.
"""
import pandas as pd
import streamlit as st

from foodnexa_cleaning_engine import clean_research_dataset


def render_scientific_cleaning_page(
    source: pd.DataFrame,
    source_name: str = "Source inconnue",
    source_error=None,
):
    st.title("🧹 FOODNEXA Scientific Data Cleaning Engine V2")
    st.write(
        "Prétraitement non destructif et profilage de la complétude "
        "des observations avant les analyses scientifiques."
    )

    st.warning(
        "Le moteur travaille sur une copie. Il ne modifie ni Supabase, "
        "ni le CSV source. Aucune valeur manquante n'est remplacée par zéro."
    )

    if source_error is not None and (source is None or source.empty):
        st.error(f"Impossible de charger les observations : {source_error}")
        return

    if source is None or source.empty:
        st.info("Aucune observation disponible. Ajoutez d'abord des données dans Research Data.")
        return

    st.caption(f"Source : {source_name} | Observations originales : {len(source)}")

    cleaned_data, audit_df, summary = clean_research_dataset(source)

    st.subheader("1. Indicateurs du prétraitement")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Observations", summary["rows_input"])
    c2.metric("Lignes à vérifier", summary["rows_flagged"])
    c3.metric("Événements d'audit", summary["audit_events"])
    c4.metric("Doublons détectés", summary["duplicate_rows_flagged"])

    st.subheader("2. Profil de complétude des données")
    a, b, c, d = st.columns(4)
    a.metric("Complétude renseignée", f'{summary["completeness_percentage"]}%')
    b.metric("Non renseignées", f'{summary["missing_cells_retained"]:,}')
    c.metric("Non testées", f'{summary["untested_cells"]:,}')
    d.metric("Non applicables", f'{summary["not_applicable_cells"]:,}')

    states = summary["cell_states"]
    total = max(summary["total_cells"], 1)
    st.caption(
        f"Cellules évaluées : {summary['total_cells']:,} | "
        f"Renseignées : {states['Renseigné']:,} | "
        f"Non renseignées : {states['Non renseigné']:,} | "
        f"Non testées : {states['Non testé']:,} | "
        f"Non applicables : {states['Non applicable']:,}"
    )

    if summary["total_cells"]:
        st.progress(
            min(max(summary["completeness_percentage"] / 100, 0.0), 1.0),
            text=f"Couverture des valeurs renseignées : {summary['completeness_percentage']}%",
        )

    st.info(
        "Interprétation : la complétude mesure la présence de valeurs exploitables, "
        "pas leur conformité ni l'innocuité du produit. « Non testé » signifie qu'un "
        "test n'a pas été effectué ; « Non renseigné » signifie que l'information "
        "est absente. Aucun de ces états n'est interprété comme un résultat négatif."
    )

    st.subheader("3. Variables les plus incomplètes")
    by_column = pd.DataFrame(summary["missing_by_column"])
    if not by_column.empty:
        by_column = by_column.sort_values(
            ["Couverture (%)", "Non renseignées"],
            ascending=[True, False],
            na_position="last",
        )
        st.dataframe(by_column, width="stretch", hide_index=True)
        st.download_button(
            "⬇️ Télécharger le profil par variable (CSV)",
            data=by_column.to_csv(index=False).encode("utf-8-sig"),
            file_name="foodnexa_missingness_by_variable.csv",
            mime="text/csv",
            use_container_width=True,
        )
    else:
        st.info("Aucune variable disponible pour calculer la couverture.")

    st.subheader("4. Complétude par observation / lot")
    by_row = pd.DataFrame(summary["missing_by_row"])
    if not by_row.empty:
        st.dataframe(by_row, width="stretch", hide_index=True)
        st.download_button(
            "⬇️ Télécharger le profil par observation (CSV)",
            data=by_row.to_csv(index=False).encode("utf-8-sig"),
            file_name="foodnexa_missingness_by_observation.csv",
            mime="text/csv",
            use_container_width=True,
        )

    st.subheader("5. Règles de prétraitement")
    st.markdown(
        """
        - Nettoyage des espaces superflus dans une copie de travail.
        - Conversion numérique des paramètres reconnus, sans imputation.
        - Séparation des états « Non renseigné », « Non testé » et « Non applicable ».
        - Vérification de plages techniques générales et signalement des valeurs atypiques.
        - Détection statistique IQR uniquement lorsque l'effectif le permet.
        - Détection des doublons exacts sans suppression automatique.
        - Conversion d'unité uniquement si l'unité est explicitement fournie et reconnue.
        """
    )
    st.warning(
        "Les plages sont des contrôles exploratoires de plausibilité technique, "
        "pas des limites réglementaires, des seuils microbiologiques officiels "
        "ou des critères de libération d'un produit."
    )

    st.subheader("6. Aperçu du dataset préparé")
    st.dataframe(cleaned_data, width="stretch", hide_index=True)
    st.download_button(
        "⬇️ Télécharger le dataset prétraité (CSV)",
        data=cleaned_data.to_csv(index=False).encode("utf-8-sig"),
        file_name="foodnexa_cleaned_research_dataset.csv",
        mime="text/csv",
        use_container_width=True,
    )

    st.subheader("7. Audit trail — historique des opérations")
    if audit_df.empty:
        st.success("Aucune transformation ou anomalie nécessitant un événement d'audit n'a été détectée.")
    else:
        st.dataframe(audit_df, width="stretch", hide_index=True)
        st.download_button(
            "⬇️ Télécharger le journal d'audit (CSV)",
            data=audit_df.to_csv(index=False).encode("utf-8-sig"),
            file_name="foodnexa_cleaning_audit.csv",
            mime="text/csv",
            use_container_width=True,
        )

    st.subheader("8. Garanties d'intégrité")
    g1, g2, g3 = st.columns(3)
    g1.metric("Suppression automatique", "Non")
    g2.metric("Imputation automatique", "Non")
    g3.metric("Source originale", "Préservée")
    st.caption(
        f"Cellules non renseignées conservées : {summary['missing_cells_retained']:,}. "
        f"Cellules non testées conservées : {summary['untested_cells']:,}. "
        "Aucune ligne n'est supprimée automatiquement."
    )
