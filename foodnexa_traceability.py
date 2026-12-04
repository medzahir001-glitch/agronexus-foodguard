"""FOODNEXA Batch Traceability V25.

Operational lot register and traceability event log.
This module records information supplied by users; it does not certify
legal compliance or replace a validated recall procedure.
"""
from __future__ import annotations

import json
import math
import os
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

TABLE_NAME = "foodnexa_traceability_batches"
LOCAL_FILE = Path("foodnexa_traceability.json")

EVENT_TYPES = [
    "Création du lot", "Réception", "Contrôle qualité", "Stockage",
    "Transfert", "Transformation", "Expédition", "Livraison",
    "Blocage / quarantaine", "Libération", "Autre",
]
STATUSES = [
    "En attente", "En stock", "En cours de contrôle", "Libéré",
    "Bloqué / quarantaine", "Expédié", "Clôturé",
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_events(value: Any) -> list[dict[str, Any]]:
    """Return a safe list for the JSONB events column."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            value = []
    if not isinstance(value, list):
        return []
    return [dict(x) for x in value if isinstance(x, dict)]


def _normalize(row: dict[str, Any]) -> dict[str, Any]:
    """Normalize a database/local row without inventing missing measurements."""
    item = dict(row)

    item["id"] = str(item.get("id") or uuid.uuid4())

    # product_profile_id is UUID nullable after the V23 database migration.
    profile_id = item.get("product_profile_id")
    if profile_id is None or str(profile_id).strip() == "":
        item["product_profile_id"] = None
    else:
        item["product_profile_id"] = str(profile_id).strip()

    item["events"] = _safe_events(item.get("events"))

    # Separate display/archive state from the operational current_status.
    archived_value = item.get("is_archived", False)
    if isinstance(archived_value, str):
        item["is_archived"] = archived_value.strip().casefold() in {"true", "1", "yes", "oui"}
    else:
        item["is_archived"] = bool(archived_value)

    text_fields = (
        "batch_code", "product_name", "product_category",
        "supplier_name", "supplier_batch_code", "origin_country",
        "quantity_unit", "receiving_temperature_c", "destination",
        "storage_conditions", "current_status", "notes",
    )
    for key in text_fields:
        value = item.get(key)
        item[key] = "" if value is None else str(value)

    if not item["current_status"].strip():
        item["current_status"] = "En attente"

    # NUMERIC values must be numbers or NULL, never an empty string.
    quantity = item.get("quantity")
    if quantity is None or str(quantity).strip() == "":
        item["quantity"] = None
    else:
        try:
            parsed_quantity = float(quantity)
            item["quantity"] = parsed_quantity if math.isfinite(parsed_quantity) else None
        except (TypeError, ValueError, OverflowError):
            item["quantity"] = None

    # Unknown dates remain NULL.
    for key in ("received_date", "production_date", "expiry_date"):
        value = item.get(key)
        item[key] = (
            str(value).strip()
            if value is not None and str(value).strip()
            else None
        )

    if not item.get("created_at"):
        item["created_at"] = _now()
    if not item.get("updated_at"):
        item["updated_at"] = _now()

    return item


def _local_read() -> list[dict[str, Any]]:
    if not LOCAL_FILE.exists():
        return []
    try:
        raw = json.loads(LOCAL_FILE.read_text(encoding="utf-8"))
        rows = raw.get("batches", []) if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            return []
        return [_normalize(x) for x in rows if isinstance(x, dict)]
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return []


def _local_write(rows: list[dict[str, Any]]) -> None:
    """Write JSON atomically to reduce the chance of a partial/corrupt file."""
    payload = {
        "version": 2,
        "batches": [_normalize(x) for x in rows],
    }
    temp_file = LOCAL_FILE.with_suffix(".json.tmp")
    temp_file.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    temp_file.replace(LOCAL_FILE)


def _client():
    """Create the server-side Supabase client; never expose keys in the UI."""
    try:
        url = st.secrets.get("SUPABASE_URL")
        key = st.secrets.get("SUPABASE_KEY")
    except Exception:
        url = os.getenv("SUPABASE_URL")
        key = os.getenv("SUPABASE_KEY")

    if not url or not key:
        return None

    try:
        from supabase import create_client
        return create_client(str(url), str(key))
    except Exception:
        return None


def load_batches() -> tuple[list[dict[str, Any]], str, str | None]:
    client = _client()
    if client:
        try:
            response = (
                client.table(TABLE_NAME)
                .select("*")
                .order("created_at", desc=True)
                .execute()
            )
            rows = response.data or []
            return [_normalize(x) for x in rows if isinstance(x, dict)], "Supabase", None
        except Exception as exc:
            return (
                _local_read(),
                "JSON local (secours)",
                f"{type(exc).__name__}: {exc}",
            )

    return (
        _local_read(),
        "JSON local",
        "Supabase non configuré pour le module de traçabilité.",
    )


def save_batch(batch: dict[str, Any]) -> tuple[bool, str, str | None]:
    """Save to Supabase first; local JSON is only a fallback/secondary copy."""
    item = _normalize(batch)
    item["updated_at"] = _now()

    profile_id = item.get("product_profile_id")
    if profile_id:
        try:
            item["product_profile_id"] = str(uuid.UUID(str(profile_id)))
        except (ValueError, TypeError, AttributeError):
            return (
                False,
                "Aucun stockage",
                "Identifiant du profil produit invalide : UUID attendu.",
            )

    client = _client()
    if client:
        try:
            client.table(TABLE_NAME).upsert(item, on_conflict="id").execute()

            # Secondary local copy of this saved row. This is not a full
            # database export or a substitute for a Supabase backup.
            try:
                current = [
                    x for x in _local_read()
                    if str(x.get("id")) != item["id"]
                ]
                current.append(item)
                _local_write(current)
            except Exception:
                pass

            return True, "Supabase", None

        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
    else:
        error = "Supabase non configuré; sauvegarde locale uniquement."

    # Explicit fallback: caller receives JSON local as the backend label.
    try:
        current = [
            x for x in _local_read()
            if str(x.get("id")) != item["id"]
        ]
        current.append(item)
        _local_write(current)
        return True, "JSON local", error
    except Exception as exc:
        return False, "Aucun stockage", f"{type(exc).__name__}: {exc}"


def _date_text(value: str) -> str | None:
    value = str(value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError("Les dates doivent être au format AAAA-MM-JJ.")


def _completeness(batch: dict[str, Any]) -> tuple[int, int]:
    required = [
        "batch_code", "product_profile_id", "product_name",
        "supplier_name", "supplier_batch_code", "received_date",
        "destination",
    ]
    completed = sum(
        batch.get(key) is not None and bool(str(batch.get(key)).strip())
        for key in required
    )
    return completed, len(required)


def _batch_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    return pd.DataFrame([{
        "Code lot": x.get("batch_code", ""),
        "Produit": x.get("product_name", ""),
        "Profil produit lié": "Oui" if x.get("product_profile_id") else "Non / historique",
        "Fournisseur": x.get("supplier_name", ""),
        "Lot fournisseur": x.get("supplier_batch_code", ""),
        "Réception": x.get("received_date") or "",
        "Expiration": x.get("expiry_date") or "",
        "Statut": x.get("current_status", ""),
        "Événements": len(x.get("events", [])),
        "Archivé": "Oui" if x.get("is_archived", False) else "Non",
    } for x in rows])


def _valid_temperature(value: str, label: str = "La température") -> float | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = float(raw)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{label} doit être une valeur numérique.")
    if not math.isfinite(parsed):
        raise ValueError(f"{label} doit être un nombre fini.")
    return parsed


def render_traceability() -> None:
    from foodnexa_product_library import load_profiles

    all_batches, storage_mode, storage_error = load_batches()
    # Active register by default. Archived rows remain available in their own tab.
    batches = [row for row in all_batches if not row.get("is_archived", False)]
    archived_batches = [row for row in all_batches if row.get("is_archived", False)]
    profiles, profile_storage_mode, profile_storage_error = load_profiles()

    st.title("🔗 Batch Traceability")
    st.caption("Registre des lots, fournisseurs, mouvements et événements de traçabilité.")
    st.info(
        "Ce module conserve les informations déclarées par l'utilisateur. "
        "Il aide à retrouver les lots et leurs événements, mais ne constitue "
        "pas à lui seul une procédure de rappel validée ni une preuve de conformité réglementaire."
    )

    total_events = sum(len(x.get("events", [])) for x in all_batches)
    blocked = sum(x.get("current_status") == "Bloqué / quarantaine" for x in batches)
    suppliers = len({
        str(x.get("supplier_name", "")).strip().lower()
        for x in batches
        if str(x.get("supplier_name", "")).strip()
    })

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Lots visibles", len(batches))
    k2.metric("Lots archivés", len(archived_batches))
    k3.metric("Événements conservés", total_events)
    k4.metric("Lots bloqués", blocked)

    st.caption(f"Stockage : **{storage_mode}**")
    if storage_error:
        st.warning(
            f"{storage_error} "
            "Une sauvegarde JSON locale ne confirme pas une écriture dans Supabase. "
            "Vérifiez les Secrets, les permissions et le schéma de la table."
        )

    tab_overview, tab_new, tab_detail, tab_dossier, tab_search, tab_archive = st.tabs([
        "Vue d'ensemble", "Enregistrer un lot", "Détail & événements",
        "Dossier scientifique", "Recherche / traçabilité", "Corbeille / archivés",
    ])

    with tab_overview:
        st.subheader("Registre des lots")
        if batches:
            st.dataframe(_batch_frame(batches), use_container_width=True, hide_index=True)
            export_rows = []
            for row in batches:
                export_row = {k: v for k, v in row.items() if k != "events"}
                export_row["events_json"] = json.dumps(
                    row.get("events", []), ensure_ascii=False
                )
                export_rows.append(export_row)
            export = pd.DataFrame(export_rows).to_csv(index=False).encode("utf-8-sig")
            st.download_button(
                "Télécharger le registre CSV",
                export,
                "foodnexa_traceability_register.csv",
                "text/csv",
            )
        else:
            st.info(
                "Aucun lot enregistré. Créez le premier lot dans l'onglet Enregistrer un lot."
            )

    with tab_new:
        st.subheader("Créer une fiche de lot")

        profile_labels: dict[str, str] = {}
        for profile in profiles:
            profile_id = profile.get("id")
            if not profile_id:
                continue
            try:
                normalized_id = str(uuid.UUID(str(profile_id)))
            except (ValueError, TypeError, AttributeError):
                continue
            profile_labels[normalized_id] = (
                f"{profile.get('product_name', 'Produit')} — "
                f"{profile.get('product_category', '')}"
            )

        if profile_storage_mode != "Supabase":
            st.warning(
                "Création opérationnelle suspendue : les profils produits doivent "
                "être chargés depuis Supabase pour garantir que la clé étrangère UUID "
                "référence un profil réellement enregistré. "
                f"Stockage actuel des profils : {profile_storage_mode}."
            )
            if profile_storage_error:
                st.caption(str(profile_storage_error))

        elif not profile_labels:
            st.info(
                "Aucun profil produit valide disponible dans Supabase. "
                "Créez d'abord un profil dans Product Intelligence Library."
            )

        else:
            with st.form("fnx_trace_new_batch_v25", clear_on_submit=True):
                selected_profile = st.selectbox(
                    "Profil produit obligatoire *",
                    options=list(profile_labels.keys()),
                    format_func=lambda value: profile_labels.get(value, value),
                    help=(
                        "Chaque nouveau lot doit être rattaché à un profil produit "
                        "existant dans Supabase."
                    ),
                )

                col1, col2 = st.columns(2)
                batch_code = col1.text_input(
                    "Code lot FOODNEXA *", placeholder="Ex. LOT-2026-001"
                )
                supplier = col2.text_input("Fournisseur *")
                supplier_batch = col1.text_input("Code lot fournisseur *")
                origin = col2.text_input("Origine / pays")
                received = col1.text_input(
                    "Date de réception (AAAA-MM-JJ) *", placeholder="2026-11-29"
                )
                production = col2.text_input(
                    "Date de production (AAAA-MM-JJ)", placeholder="2026-11-28"
                )
                expiry = col1.text_input(
                    "Date limite / expiration (AAAA-MM-JJ)", placeholder="2026-12-15"
                )
                destination = col2.text_input("Destination / site de stockage *")

                q1, q2 = st.columns(2)
                quantity = q1.number_input(
                    "Quantité *", min_value=0.001, value=1.0, step=1.0
                )
                unit = q2.selectbox(
                    "Unité",
                    ["kg", "g", "L", "mL", "unités", "cartons", "palettes", "Autre"],
                )
                temp = st.text_input(
                    "Température à réception (°C)", placeholder="Ex. 4.0"
                )
                storage = st.text_input(
                    "Conditions de stockage",
                    placeholder="Ex. Réfrigéré — consigne documentée",
                )
                status = st.selectbox("Statut initial", STATUSES, index=0)
                notes = st.text_area("Notes / référence documentaire", height=80)

                submitted = st.form_submit_button(
                    "Enregistrer le lot", type="primary", use_container_width=True
                )

            if submitted:
                try:
                    required_values = [
                        batch_code, supplier, supplier_batch, received, destination
                    ]

                    if not all(str(value).strip() for value in required_values):
                        st.error("Complétez tous les champs obligatoires marqués *.")

                    elif not selected_profile or selected_profile not in profile_labels:
                        st.error("Sélectionnez un profil produit valide du catalogue Supabase.")

                    elif any(
                        str(row.get("batch_code", "")).strip().casefold()
                        == batch_code.strip().casefold()
                        for row in all_batches
                    ):
                        st.error("Ce code lot FOODNEXA existe déjà, y compris dans les lots archivés. Utilisez un code unique.")

                    else:
                        profile = next(
                            (
                                p for p in profiles
                                if str(p.get("id")) == selected_profile
                            ),
                            None,
                        )

                        if profile is None:
                            st.error(
                                "Le profil sélectionné n'existe plus. "
                                "Actualisez le catalogue puis réessayez."
                            )
                        else:
                            # Re-check the selected ID before database insertion.
                            normalized_profile_id = str(uuid.UUID(selected_profile))

                            received_date = _date_text(received)
                            production_date = _date_text(production)
                            expiry_date = _date_text(expiry)
                            _valid_temperature(temp)

                            if (
                                expiry_date and received_date
                                and date.fromisoformat(expiry_date)
                                < date.fromisoformat(received_date)
                            ):
                                raise ValueError(
                                    "La date d'expiration ne peut pas précéder "
                                    "la date de réception."
                                )

                            if (
                                expiry_date and production_date
                                and date.fromisoformat(expiry_date)
                                < date.fromisoformat(production_date)
                            ):
                                raise ValueError(
                                    "La date d'expiration ne peut pas précéder "
                                    "la date de production."
                                )

                            item = {
                                "id": str(uuid.uuid4()),
                                "batch_code": batch_code.strip(),
                                "product_profile_id": normalized_profile_id,
                                "product_name": profile.get("product_name", ""),
                                "product_category": profile.get("product_category", ""),
                                "supplier_name": supplier.strip(),
                                "supplier_batch_code": supplier_batch.strip(),
                                "origin_country": origin.strip(),
                                "received_date": received_date,
                                "production_date": production_date,
                                "expiry_date": expiry_date,
                                "quantity": float(quantity),
                                "quantity_unit": unit,
                                "receiving_temperature_c": temp.strip(),
                                "destination": destination.strip(),
                                "storage_conditions": storage.strip(),
                                "current_status": status,
                                "notes": notes.strip(),
                                "events": [{
                                    "event_id": str(uuid.uuid4()),
                                    "event_type": "Création du lot",
                                    "event_date": _now(),
                                    "location": destination.strip(),
                                    "actor": "Utilisateur FOODNEXA",
                                    "notes": "Fiche de lot créée.",
                                }],
                            }

                            ok, backend, error = save_batch(item)

                            if ok and backend == "Supabase":
                                st.success(
                                    "Lot enregistré durablement dans Supabase "
                                    "et lié au profil produit."
                                )
                                st.rerun()
                            elif ok:
                                st.warning(
                                    "Lot sauvegardé uniquement dans le JSON local. "
                                    "Il n'a pas été enregistré dans Supabase; "
                                    "ne le considérez pas comme un lot synchronisé."
                                )
                                if error:
                                    st.caption(error)
                            else:
                                st.error(f"Échec de sauvegarde : {error}")

                except ValueError as exc:
                    st.error(str(exc))
                except Exception as exc:
                    st.error(
                        f"Erreur inattendue pendant la validation : "
                        f"{type(exc).__name__}: {exc}"
                    )

    with tab_detail:
        st.subheader("Consulter un lot et ajouter un événement")

        if not batches:
            st.info("Enregistrez un lot pour activer cette section.")
        else:
            ids = [row["id"] for row in batches]
            chosen = st.selectbox(
                "Sélectionner le lot",
                ids,
                format_func=lambda value: next(
                    (
                        f"{row.get('batch_code')} — {row.get('product_name')}"
                        for row in batches if row["id"] == value
                    ),
                    value,
                ),
                key="fnx_trace_detail_id",
            )
            item = next(row for row in batches if row["id"] == chosen)
            filled, total = _completeness(item)

            st.markdown(
                f"#### {item.get('batch_code')} — {item.get('product_name')}"
            )
            st.progress(
                filled / total if total else 0,
                text=(
                    f"Complétude des champs de traçabilité : {filled}/{total} "
                    f"({round(filled / total * 100) if total else 0}%) "
                    "— indicateur documentaire, pas un score de conformité"
                ),
            )

            a, b, c = st.columns(3)
            a.write(f"**Fournisseur :** {item.get('supplier_name') or '—'}")
            b.write(f"**Lot fournisseur :** {item.get('supplier_batch_code') or '—'}")
            c.write(f"**Statut :** {item.get('current_status') or '—'}")
            a.write(f"**Réception :** {item.get('received_date') or '—'}")
            b.write(f"**Expiration :** {item.get('expiry_date') or '—'}")
            c.write(f"**Destination :** {item.get('destination') or '—'}")

            st.divider()
            st.markdown("##### Supprimer ce lot de la liste active")
            st.warning(
                "Cette action archive le lot : il disparaît de la liste active, "
                "mais le lot, ses analyses, ses résultats laboratoire et ses liens "
                "restent conservés dans Supabase. Vous pourrez le restaurer depuis "
                "l'onglet Corbeille / archivés."
            )
            confirm_archive = st.checkbox(
                f"Je confirme l'archivage du lot {item.get('batch_code', '')}",
                key=f"fnx_confirm_archive_{item['id']}",
            )
            if st.button(
                "🗑️ Supprimer de la liste active",
                key=f"fnx_archive_batch_{item['id']}",
                type="secondary",
                disabled=not confirm_archive,
                use_container_width=True,
            ):
                archived_item = dict(item)
                archived_item["is_archived"] = True
                archived_item["events"] = _safe_events(item.get("events")) + [{
                    "event_id": str(uuid.uuid4()),
                    "event_type": "Autre",
                    "event_date": _now(),
                    "location": "FOODNEXA",
                    "actor": "Utilisateur FOODNEXA",
                    "notes": "Lot archivé depuis l'interface. Aucune donnée liée supprimée.",
                }]
                ok, backend, error = save_batch(archived_item)
                if ok and backend == "Supabase":
                    st.success("Lot archivé dans Supabase. Les données liées sont conservées.")
                    st.rerun()
                elif ok:
                    st.error(
                        "Archivage effectué uniquement dans le JSON local, pas dans Supabase. "
                        "Vérifiez la migration SQL et la connexion avant de considérer l'action terminée."
                    )
                    if error:
                        st.caption(error)
                else:
                    st.error(f"Archivage impossible : {error}")

            st.markdown("##### Historique chronologique")
            events = sorted(
                item.get("events", []),
                key=lambda event: str(event.get("event_date", "")),
            )
            if events:
                st.dataframe(
                    pd.DataFrame([{
                        "Date / heure": event.get("event_date", ""),
                        "Événement": event.get("event_type", ""),
                        "Lieu": event.get("location", ""),
                        "Responsable": event.get("actor", ""),
                        "Notes": event.get("notes", ""),
                    } for event in events]),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.caption("Aucun événement supplémentaire.")

            with st.form("fnx_trace_add_event_v25"):
                st.markdown("##### Ajouter un événement")
                e1, e2 = st.columns(2)
                event_type = e1.selectbox("Type d'événement", EVENT_TYPES)
                new_status = e2.selectbox(
                    "Nouveau statut", ["Ne pas modifier"] + STATUSES
                )
                location = st.text_input("Lieu / site")
                actor = st.text_input("Responsable / opérateur")
                event_temp = st.text_input(
                    "Température observée (°C), si pertinente"
                )
                event_notes = st.text_area("Détails / référence", height=70)
                add_event = st.form_submit_button(
                    "Ajouter à l'historique", use_container_width=True
                )

            if add_event:
                try:
                    _valid_temperature(event_temp, "La température observée")
                    new_event = {
                        "event_id": str(uuid.uuid4()),
                        "event_type": event_type,
                        "event_date": _now(),
                        "location": location.strip(),
                        "actor": actor.strip(),
                        "temperature_c": event_temp.strip(),
                        "notes": event_notes.strip(),
                    }

                    updated_item = dict(item)
                    updated_item["events"] = (
                        _safe_events(item.get("events")) + [new_event]
                    )
                    if new_status != "Ne pas modifier":
                        updated_item["current_status"] = new_status

                    ok, backend, error = save_batch(updated_item)

                    if ok and backend == "Supabase":
                        st.success("Événement enregistré dans Supabase.")
                        st.rerun()
                    elif ok:
                        st.warning(
                            "Événement sauvegardé uniquement dans le JSON local. "
                            "Il n'est pas synchronisé avec Supabase."
                        )
                        if error:
                            st.caption(error)
                    else:
                        st.error(f"Enregistrement impossible : {error}")

                except ValueError as exc:
                    st.error(str(exc))

    with tab_dossier:
        st.subheader("Dossier scientifique intégré du lot")
        st.caption(
            "Vue en lecture seule des évaluations de risque, résultats laboratoire "
            "et observations de recherche liés au lot sélectionné."
        )

        if not batches:
            st.info(
                "Aucun lot disponible. Enregistrez d'abord un lot dans le registre de traçabilité."
            )
        else:
            dossier_id = st.selectbox(
                "Sélectionner un lot pour consulter son dossier",
                [row["id"] for row in batches],
                format_func=lambda value: next(
                    (
                        f"{row.get('batch_code')} — {row.get('product_name')}"
                        for row in batches if row["id"] == value
                    ),
                    value,
                ),
                key="fnx_trace_dossier_id",
            )
            dossier = next(row for row in batches if row["id"] == dossier_id)
            code = str(dossier.get("batch_code", "")).strip()
            client = _client()

            risk_rows: list[dict[str, Any]] = []
            lab_rows: list[dict[str, Any]] = []
            research_rows: list[dict[str, Any]] = []
            errors: list[str] = []

            if client:
                try:
                    risk_rows = (
                        client.table("risk_assessments")
                        .select(
                            "id,batch_id,analysis_date,risk_score,risk_level,"
                            "confidence,data_completeness,analysis_status"
                        )
                        .eq("batch_id", code)
                        .order("analysis_date", desc=True)
                        .execute()
                        .data or []
                    )
                except Exception as exc:
                    errors.append(f"Évaluations de risque : {type(exc).__name__}")

                try:
                    lab_rows = (
                        client.table("foodnexa_lab_results")
                        .select(
                            "id,batch_id,batch_code,product_name,test_group,test_name,"
                            "result_type,result_value,unit,qualitative_result,"
                            "laboratory_name,analysis_date,interpretation_status"
                        )
                        .eq("batch_id", str(dossier_id))
                        .order("created_at", desc=True)
                        .execute()
                        .data or []
                    )
                except Exception as exc:
                    errors.append(f"Résultats laboratoire : {type(exc).__name__}")

                try:
                    research_rows = (
                        client.table("research_observations")
                        .select(
                            "observation_id,batch_id,product_name,product_category,"
                            "sampling_date,analysis_date,expert_risk_label,created_at"
                        )
                        .eq("traceability_batch_id", str(dossier_id))
                        .order("created_at", desc=True)
                        .execute()
                        .data or []
                    )
                except Exception as exc:
                    errors.append(f"Observations de recherche : {type(exc).__name__}")
            else:
                st.warning(
                    "Connexion Supabase indisponible. "
                    "Le dossier intégré nécessite une connexion Supabase active."
                )

            st.markdown(f"#### {code} — {dossier.get('product_name', '')}")
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Analyses de risque", len(risk_rows))
            m2.metric("Résultats laboratoire", len(lab_rows))
            m3.metric("Observations recherche liées", len(research_rows))
            m4.metric("Événements traçabilité", len(dossier.get("events", [])))

            for error in errors:
                st.warning(
                    error + " — vérifiez les permissions et la structure de la table concernée."
                )

            st.markdown("##### Évaluations expérimentales du risque")
            if risk_rows:
                st.dataframe(
                    pd.DataFrame([{
                        "Date": row.get("analysis_date"),
                        "Score": row.get("risk_score"),
                        "Niveau": row.get("risk_level"),
                        "Complétude (%)": row.get("data_completeness"),
                        "Statut": row.get("analysis_status"),
                        "Confiance": row.get("confidence"),
                    } for row in risk_rows]),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info("Aucune évaluation de risque Supabase liée à ce code lot.")

            st.markdown("##### Résultats de laboratoire")
            if lab_rows:
                st.dataframe(
                    pd.DataFrame([{
                        "Date": row.get("analysis_date"),
                        "Famille": row.get("test_group"),
                        "Analyse": row.get("test_name"),
                        "Type": row.get("result_type"),
                        "Valeur": (
                            row.get("result_value")
                            if row.get("result_type") == "Quantitatif"
                            else row.get("qualitative_result")
                        ),
                        "Unité": row.get("unit"),
                        "Laboratoire": row.get("laboratory_name"),
                        "Interprétation déclarée": row.get("interpretation_status"),
                    } for row in lab_rows]),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info("Aucun résultat laboratoire n'est encore rattaché à ce lot.")

            st.markdown("##### Observations du dataset de recherche")
            if research_rows:
                st.dataframe(
                    pd.DataFrame([{
                        "Date prélèvement": row.get("sampling_date"),
                        "Date analyse": row.get("analysis_date"),
                        "Produit": row.get("product_name"),
                        "Catégorie": row.get("product_category"),
                        "Étiquette experte": row.get("expert_risk_label"),
                        "ID observation": row.get("observation_id"),
                    } for row in research_rows]),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info(
                    "Aucune observation de recherche n'est encore liée par "
                    "l'identifiant UUID du lot. Les observations historiques "
                    "non liées restent conservées dans Research Data."
                )

            st.caption(
                "Cette vue rassemble les enregistrements liés dans Supabase. "
                "Elle ne fusionne pas les résultats, ne calcule pas de conformité "
                "et ne transforme pas une donnée absente en résultat négatif."
            )

    with tab_search:
        st.subheader("Recherche et périmètre de traçabilité")
        query = st.text_input(
            "Rechercher par code lot, produit, fournisseur ou lot fournisseur",
            key="fnx_trace_search",
        )
        status_filter = st.selectbox(
            "Filtrer par statut",
            ["Tous"] + STATUSES,
            key="fnx_trace_status_filter",
        )

        filtered = [
            row for row in batches
            if status_filter == "Tous"
            or row.get("current_status") == status_filter
        ]

        if query.strip():
            q = query.strip().casefold()
            filtered = [
                row for row in filtered
                if any(
                    q in str(row.get(key, "")).casefold()
                    for key in (
                        "batch_code", "product_name", "supplier_name",
                        "supplier_batch_code", "origin_country", "destination",
                    )
                )
            ]

        st.caption(f"Résultats : {len(filtered)} lot(s)")
        if filtered:
            filtered_frame = _batch_frame(filtered)
            st.dataframe(filtered_frame, use_container_width=True, hide_index=True)
            st.download_button(
                "Exporter les résultats de recherche",
                filtered_frame.to_csv(index=False).encode("utf-8-sig"),
                "foodnexa_traceability_search.csv",
                "text/csv",
            )
        else:
            st.info("Aucun lot correspondant aux filtres.")

    with tab_archive:
        st.subheader("Lots archivés — restauration possible")
        st.caption(
            "Les lots archivés sont masqués du registre actif. Ils ne sont pas supprimés "
            "de Supabase et leurs évaluations, résultats et observations restent conservés."
        )
        if archived_batches:
            st.dataframe(_batch_frame(archived_batches), use_container_width=True, hide_index=True)
            archived_ids = [row["id"] for row in archived_batches]
            restore_id = st.selectbox(
                "Choisir un lot à restaurer",
                archived_ids,
                format_func=lambda value: next(
                    (f"{row.get('batch_code')} — {row.get('product_name')}"
                     for row in archived_batches if row["id"] == value), value
                ),
                key="fnx_restore_batch_id",
            )
            restore_row = next(row for row in archived_batches if row["id"] == restore_id)
            confirm_restore = st.checkbox(
                f"Je confirme la restauration du lot {restore_row.get('batch_code', '')}",
                key=f"fnx_confirm_restore_{restore_id}",
            )
            if st.button(
                "Restaurer dans la liste active",
                key=f"fnx_restore_batch_{restore_id}",
                disabled=not confirm_restore,
                use_container_width=True,
            ):
                restored_item = dict(restore_row)
                restored_item["is_archived"] = False
                restored_item["events"] = _safe_events(restore_row.get("events")) + [{
                    "event_id": str(uuid.uuid4()),
                    "event_type": "Autre",
                    "event_date": _now(),
                    "location": "FOODNEXA",
                    "actor": "Utilisateur FOODNEXA",
                    "notes": "Lot restauré dans la liste active.",
                }]
                ok, backend, error = save_batch(restored_item)
                if ok and backend == "Supabase":
                    st.success("Lot restauré dans Supabase.")
                    st.rerun()
                elif ok:
                    st.error("Restauration locale uniquement : Supabase n'a pas été mis à jour.")
                    if error:
                        st.caption(error)
                else:
                    st.error(f"Restauration impossible : {error}")
        else:
            st.info("Aucun lot archivé pour le moment.")

    st.divider()
    st.caption(
        "FOODNEXA V25 — Traçabilité opérationnelle avec archivage réversible. "
        "La qualité des données dépend des informations et justificatifs saisis par les utilisateurs."
    )
