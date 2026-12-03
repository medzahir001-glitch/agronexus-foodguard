"""FOODNEXA V1 — Laboratory Results Management.

Complete laboratory-results page with a resilient, read-only lot loader.
It first uses the traceability module, then falls back to the shared
Supabase connector's get_lots() function if no lots were returned.

A blank/not-tested result is never interpreted as zero or a negative result.
"""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

TABLE_NAME = "foodnexa_lab_results"
LOCAL_FILE = Path("foodnexa_lab_results.json")

TEST_GROUPS = [
    "Physico-chimique",
    "Microbiologique",
    "Contaminants",
    "Sensoriel",
    "Autre",
]
RESULT_TYPES = [
    "Quantitatif",
    "Qualitatif",
    "Présence / Absence",
    "Non testé",
]
STATUSES = [
    "À examiner",
    "Conforme selon la référence saisie",
    "Non conforme selon la référence saisie",
    "Résultat suspect / à confirmer",
    "Non applicable",
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _shared_lab_functions():
    from foodnexa_supabase import get_lab_results, save_lab_result
    return get_lab_results, save_lab_result


def _normalize(record: dict[str, Any]) -> dict[str, Any]:
    item = dict(record)
    defaults = {
        "id": "",
        "batch_id": None,
        "batch_code": "",
        "product_name": "",
        "test_group": "",
        "test_name": "",
        "result_type": "",
        "result_value": None,
        "unit": "",
        "qualitative_result": "",
        "method_name": "",
        "method_reference": "",
        "laboratory_name": "",
        "analyst_name": "",
        "sample_reference": "",
        "sampling_date": None,
        "analysis_date": None,
        "detection_limit": "",
        "quantification_limit": "",
        "measurement_uncertainty": "",
        "reference_source": "",
        "reference_clause": "",
        "interpretation_status": "À examiner",
        "comments": "",
        "created_at": "",
    }
    for key, value in defaults.items():
        if key not in item:
            item[key] = value
    if item.get("batch_id") is not None:
        item["batch_id"] = str(item["batch_id"])
    return item


def _local_read() -> list[dict[str, Any]]:
    try:
        raw = json.loads(LOCAL_FILE.read_text(encoding="utf-8"))
        rows = raw.get("results", []) if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            return []
        return [_normalize(row) for row in rows if isinstance(row, dict)]
    except (OSError, ValueError, TypeError):
        return []


def _local_write(rows: list[dict[str, Any]]) -> None:
    payload = {
        "version": 1,
        "results": [_normalize(row) for row in rows],
    }
    temp_file = LOCAL_FILE.with_suffix(".json.tmp")
    temp_file.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    temp_file.replace(LOCAL_FILE)


def load_results():
    try:
        get_lab_results, _ = _shared_lab_functions()
        rows = get_lab_results()
        return [_normalize(row) for row in (rows or []) if isinstance(row, dict)], "Supabase", None
    except Exception as exc:
        return (
            _local_read(),
            "JSON local (secours)",
            f"{type(exc).__name__}: {exc}. Vérifiez la connexion Supabase et les permissions.",
        )


def save_result(item: dict[str, Any]):
    item = _normalize(item)
    try:
        _, save_lab_result = _shared_lab_functions()
        saved = save_lab_result(item)
        saved = _normalize(saved if isinstance(saved, dict) else item)

        # Local secondary copy only; Supabase remains the primary backend.
        rows = [
            row for row in _local_read()
            if str(row.get("id")) != str(item.get("id"))
        ]
        rows.append(saved)
        try:
            _local_write(rows)
        except Exception:
            pass
        return True, "Supabase", None

    except ValueError as exc:
        return False, "Aucun stockage", str(exc)

    except Exception as exc:
        # Explicit fallback; never report this as a Supabase save.
        rows = [
            row for row in _local_read()
            if str(row.get("id")) != str(item.get("id"))
        ]
        rows.append(item)
        try:
            _local_write(rows)
            return True, "JSON local", f"Supabase : {type(exc).__name__}: {exc}"
        except Exception as local_exc:
            return (
                False,
                "Aucun stockage",
                f"Supabase : {exc} | Stockage local : {local_exc}",
            )


def _load_batches_for_lab():
    """Load lots without changing the traceability records.

    Primary: foodnexa_traceability.load_batches().
    Fallback: foodnexa_supabase.get_lots(), which queries the same verified
    Supabase table directly through the shared connector.
    """
    primary_error = None
    primary_storage = "Indisponible"

    try:
        from foodnexa_traceability import load_batches

        batches, primary_storage, primary_error = load_batches()
        batches = [
            _normalize_batch(row)
            for row in (batches or [])
            if isinstance(row, dict) and row.get("id")
        ]
        if batches:
            return batches, primary_storage, primary_error
    except Exception as exc:
        batches = []
        primary_error = f"{type(exc).__name__}: {exc}"

    try:
        from foodnexa_supabase import get_lots

        rows = get_lots(limit=500)
        fallback_batches = [
            _normalize_batch(row)
            for row in (rows or [])
            if isinstance(row, dict) and row.get("id")
        ]
        if fallback_batches:
            detail = (
                "Le chargement principal n'a retourné aucun lot; "
                "chargement réussi via le connecteur Supabase partagé."
            )
            if primary_error:
                detail += f" Détail du premier chemin : {primary_error}"
            return fallback_batches, "Supabase (connecteur partagé)", detail

        fallback_detail = "Le connecteur Supabase a répondu, mais aucun lot n'a été retourné."
        if primary_error:
            fallback_detail += f" Premier chemin : {primary_error}"
        return [], "Supabase (0 lot retourné)", fallback_detail

    except Exception as exc:
        fallback_error = f"{type(exc).__name__}: {exc}"
        return (
            [],
            "Indisponible",
            f"Chargement traceabilité : {primary_error or 'aucun lot retourné'}. "
            f"Chargement connecteur Supabase : {fallback_error}",
        )


def _normalize_batch(record: dict[str, Any]) -> dict[str, Any]:
    item = dict(record)
    item["id"] = str(item.get("id") or "")
    for key in ("batch_code", "product_name", "current_status"):
        value = item.get(key)
        item[key] = "" if value is None else str(value)
    return item


def _frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "Date analyse": row.get("analysis_date") or "",
                "Code lot": row.get("batch_code") or "",
                "Produit": row.get("product_name") or "",
                "Groupe": row.get("test_group") or "",
                "Analyse": row.get("test_name") or "",
                "Type résultat": row.get("result_type") or "",
                "Résultat": (
                    row.get("result_value")
                    if row.get("result_type") == "Quantitatif"
                    else row.get("qualitative_result")
                ),
                "Unité": row.get("unit") or "",
                "Laboratoire": row.get("laboratory_name") or "",
                "Statut saisi": row.get("interpretation_status") or "",
            }
            for row in rows
        ]
    )


def _validate_date(value: str, label: str) -> str | None:
    value = str(value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError(f"{label} doit respecter le format AAAA-MM-JJ.")


def render_lab_results() -> None:
    batches, batch_storage, batch_error = _load_batches_for_lab()
    rows, storage, error = load_results()

    st.title("🧫 Laboratory Results Management")
    st.caption(
        "Gestion des résultats d'analyses, méthodes, unités, laboratoires "
        "et rattachement aux lots FOODNEXA."
    )
    st.warning(
        "Saisissez uniquement les résultats réellement observés. "
        "« Non testé », une valeur vide, zéro et un résultat négatif sont différents. "
        "Le statut d'interprétation est une déclaration de l'utilisateur, "
        "pas une validation réglementaire automatique."
    )

    linked_ids = {
        str(row.get("batch_id"))
        for row in rows
        if row.get("batch_id")
    }
    laboratories = {
        str(row.get("laboratory_name")).strip().lower()
        for row in rows
        if str(row.get("laboratory_name") or "").strip()
    }

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Résultats enregistrés", len(rows))
    c2.metric("Lots disponibles", len(batches))
    c3.metric("Lots avec analyses", len(linked_ids))
    c4.metric("Laboratoires", len(laboratories))

    st.caption(
        f"Stockage résultats : **{storage}** · Traçabilité : **{batch_storage}**"
    )
    if error:
        st.info(error)
    if batch_error:
        st.warning(f"Diagnostic de chargement des lots : {batch_error}")

    tab_add, tab_view, tab_search = st.tabs(
        ["Ajouter un résultat", "Registre laboratoire", "Recherche / export"]
    )

    with tab_add:
        st.subheader("Nouvelle fiche de résultat")

        valid_batches = [
            batch for batch in batches
            if batch.get("id") and batch.get("batch_code")
        ]
        options = [""] + [str(batch["id"]) for batch in valid_batches]
        labels = {
            str(batch["id"]): (
                f"{batch.get('batch_code', '')} — "
                f"{batch.get('product_name', '')} "
                f"({batch.get('current_status', '')})"
            )
            for batch in valid_batches
        }

        with st.form("fnx_lab_result_add_v2", clear_on_submit=True):
            batch_id = st.selectbox(
                "Lot FOODNEXA lié (recommandé)",
                options,
                format_func=lambda value: (
                    "Aucun lot lié" if not value else labels.get(value, value)
                ),
            )
            batch = next(
                (
                    item for item in valid_batches
                    if str(item.get("id")) == batch_id
                ),
                {},
            )

            if not valid_batches:
                st.caption(
                    "Aucun lot n'a été chargé. Vous pouvez saisir un produit "
                    "manuellement, mais le résultat ne sera pas lié à un lot."
                )

            p1, p2 = st.columns(2)
            product_manual = p1.text_input("Produit si aucun lot lié")
            sample_ref = p2.text_input("Référence échantillon")

            p1, p2 = st.columns(2)
            group = p1.selectbox("Famille d'analyse", TEST_GROUPS)
            test_name = p2.text_input(
                "Paramètre / analyse *",
                placeholder="Ex. Flore aérobie mésophile",
            )

            p1, p2 = st.columns(2)
            result_type = p1.selectbox("Type de résultat", RESULT_TYPES)
            unit = p2.text_input("Unité", placeholder="UFC/g, mg/kg, pH…")

            numeric_value = None
            qualitative = ""
            if result_type == "Quantitatif":
                numeric_value = st.number_input(
                    "Valeur mesurée",
                    value=None,
                    placeholder="Saisir une valeur réellement mesurée",
                    format="%.8g",
                    help=(
                        "Un champ vide reste non renseigné. Saisissez 0 "
                        "uniquement si zéro a réellement été mesuré."
                    ),
                )
            elif result_type == "Qualitatif":
                qualitative = st.text_input(
                    "Résultat qualitatif",
                    placeholder="Ex. Couleur jaune pâle",
                )
            elif result_type == "Présence / Absence":
                qualitative = st.selectbox(
                    "Résultat",
                    ["— Sélectionner —", "Présence", "Absence", "Indéterminé"],
                )
            else:
                st.caption("Aucune valeur ne sera enregistrée pour un test non réalisé.")

            p1, p2 = st.columns(2)
            lab = p1.text_input("Laboratoire")
            analyst = p2.text_input("Analyste")

            p1, p2 = st.columns(2)
            sampling_date_input = p1.text_input(
                "Date de prélèvement (AAAA-MM-JJ)",
                placeholder="2026-11-17",
            )
            analysis_date_input = p2.text_input(
                "Date d'analyse (AAAA-MM-JJ)",
                placeholder="2026-11-17",
            )

            method = st.text_input("Méthode d'analyse / équipement")
            method_ref = st.text_input("Référence de méthode (ISO, NM, interne…)")

            p1, p2 = st.columns(2)
            lod = p1.text_input("Limite de détection (LOD)")
            loq = p2.text_input("Limite de quantification (LOQ)")
            uncertainty = st.text_input("Incertitude de mesure")

            p1, p2 = st.columns(2)
            ref_source = p1.text_input("Source de la référence / spécification")
            ref_clause = p2.text_input("Clause / article / version")

            status = st.selectbox("Interprétation déclarée", STATUSES)
            comments = st.text_area("Commentaires / observations", height=80)

            submitted = st.form_submit_button(
                "Enregistrer le résultat",
                type="primary",
                use_container_width=True,
            )

        if submitted:
            if not test_name.strip():
                st.error("Le nom du paramètre / de l'analyse est obligatoire.")
            elif result_type == "Quantitatif" and numeric_value is None:
                st.error(
                    "Saisissez la valeur réellement mesurée. "
                    "Si le test n'a pas été réalisé, choisissez « Non testé »."
                )
            elif result_type == "Quantitatif" and not unit.strip():
                st.error(
                    "L'unité est obligatoire pour un résultat quantitatif "
                    "(ex. UFC/g, mg/kg, pH)."
                )
            elif result_type == "Qualitatif" and not qualitative.strip():
                st.error("Saisissez le résultat qualitatif, ou choisissez Non testé.")
            elif (
                result_type == "Présence / Absence"
                and qualitative == "— Sélectionner —"
            ):
                st.error(
                    "Sélectionnez le résultat réellement observé : "
                    "Présence, Absence ou Indéterminé."
                )
            elif not batch_id and not product_manual.strip():
                st.error("Sélectionnez un lot ou renseignez le nom du produit.")
            else:
                try:
                    sampling_date = _validate_date(
                        sampling_date_input, "La date de prélèvement"
                    )
                    analysis_date = _validate_date(
                        analysis_date_input, "La date d'analyse"
                    )

                    item = {
                        "id": str(uuid.uuid4()),
                        "batch_id": batch_id or None,
                        "batch_code": batch.get("batch_code", "") if batch else "",
                        "product_name": (
                            batch.get("product_name", "")
                            if batch
                            else product_manual.strip()
                        ),
                        "test_group": group,
                        "test_name": test_name.strip(),
                        "result_type": result_type,
                        "result_value": (
                            float(numeric_value)
                            if result_type == "Quantitatif"
                            else None
                        ),
                        "unit": unit.strip(),
                        "qualitative_result": (
                            "" if result_type == "Non testé" else qualitative.strip()
                        ),
                        "laboratory_name": lab.strip(),
                        "analyst_name": analyst.strip(),
                        "sample_reference": sample_ref.strip(),
                        "sampling_date": sampling_date,
                        "analysis_date": analysis_date,
                        "method_name": method.strip(),
                        "method_reference": method_ref.strip(),
                        "detection_limit": lod.strip(),
                        "quantification_limit": loq.strip(),
                        "measurement_uncertainty": uncertainty.strip(),
                        "reference_source": ref_source.strip(),
                        "reference_clause": ref_clause.strip(),
                        "interpretation_status": (
                            "Non applicable" if result_type == "Non testé" else status
                        ),
                        "comments": comments.strip(),
                        "created_at": _now(),
                    }

                    ok, mode, save_error = save_result(item)
                    if ok:
                        st.success(f"Résultat enregistré ({mode}).")
                        if save_error:
                            st.warning(save_error)
                        st.rerun()
                    else:
                        st.error(save_error or "Échec de l'enregistrement.")

                except ValueError as exc:
                    st.error(str(exc))

    with tab_view:
        st.subheader("Registre des résultats")
        if rows:
            st.dataframe(_frame(rows), use_container_width=True, hide_index=True)
            csv_data = pd.DataFrame(rows).to_csv(index=False).encode("utf-8-sig")
            st.download_button(
                "Exporter tous les résultats (CSV)",
                csv_data,
                "foodnexa_lab_results.csv",
                "text/csv",
            )
        else:
            st.info("Aucun résultat laboratoire enregistré pour le moment.")

    with tab_search:
        term = st.text_input(
            "Rechercher par lot, produit, analyse, laboratoire ou échantillon"
        )
        normalized_term = term.strip().casefold()
        filtered = [
            row for row in rows
            if not normalized_term
            or normalized_term
            in " ".join(
                str(row.get(key) or "")
                for key in (
                    "batch_code",
                    "product_name",
                    "test_name",
                    "laboratory_name",
                    "sample_reference",
                )
            ).casefold()
        ]

        st.write(f"{len(filtered)} résultat(s)")
        if filtered:
            st.dataframe(_frame(filtered), use_container_width=True, hide_index=True)
            csv_data = pd.DataFrame(filtered).to_csv(index=False).encode("utf-8-sig")
            st.download_button(
                "Exporter la recherche CSV",
                csv_data,
                "foodnexa_lab_results_filtered.csv",
                "text/csv",
            )
