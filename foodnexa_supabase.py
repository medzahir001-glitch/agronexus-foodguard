"""FOODNEXA Supabase connector aligned with the five verified public tables.

Safe persistence layer: no DELETE, TRUNCATE, or destructive schema operations.
Existing traceability lot metadata is preserved when risk assessments are saved.
"""
from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
from math import isfinite
from numbers import Real
from typing import Any, Optional
from uuid import UUID, uuid4
import json

import streamlit as st
from supabase import Client, create_client

TABLE_RESEARCH = "research_observations"
TABLE_RISK = "risk_assessments"
TABLE_PROFILES = "foodnexa_product_profiles"
TABLE_TRACEABILITY = "foodnexa_traceability_batches"
TABLE_LAB = "foodnexa_lab_results"


@lru_cache(maxsize=1)
def get_supabase_client() -> Client:
    try:
        url = st.secrets.get("SUPABASE_URL")
        key = st.secrets.get("SUPABASE_KEY")
    except Exception:
        url = key = None
    if not url or not key:
        raise RuntimeError(
            "Configuration Supabase absente. Vérifiez SUPABASE_URL et SUPABASE_KEY "
            "dans Streamlit Cloud → Settings → Secrets."
        )
    return create_client(str(url).strip(), str(key).strip())


def _clean_value(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "item") and callable(value.item):
        try:
            value = value.item()
        except (ValueError, TypeError):
            pass
    if value is None:
        return None
    if isinstance(value, Real) and not isinstance(value, bool):
        try:
            if not isfinite(float(value)):
                return None
        except (TypeError, ValueError, OverflowError):
            return None
    if isinstance(value, dict):
        return {str(k): _clean_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean_value(v) for v in value]
    if value.__class__.__name__ in {"NAType", "NaTType"}:
        return None
    return value


def _clean_record(record: dict) -> dict:
    return {str(k): _clean_value(v) for k, v in record.items()}


def _first_row(result: Any, fallback: dict) -> dict:
    data = getattr(result, "data", None) or []
    return data[0] if data else fallback


def _text_value(value: Any) -> Optional[str]:
    value = _clean_value(value)
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _date_value(value: Any) -> Optional[str]:
    """Convert supported date values to ISO format; blank values become NULL."""
    value = _clean_value(value)
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text_value = str(value).strip()
    if not text_value:
        return None
    # Validate ISO dates before sending them to PostgreSQL.
    try:
        return date.fromisoformat(text_value[:10]).isoformat()
    except ValueError as exc:
        raise ValueError(f"Date invalide : {text_value}. Format attendu : AAAA-MM-JJ.") from exc


def _find_lot_by_code(batch_code: str) -> Optional[dict]:
    rows = (
        get_supabase_client().table(TABLE_TRACEABILITY)
        .select("id,batch_code,product_name,current_status")
        .eq("batch_code", batch_code).limit(1).execute().data or []
    )
    return rows[0] if rows else None


def register_lot(batch_id: str, product_name: str, status: str = "En attente") -> dict:
    """Return the matching lot; create only if it does not already exist.

    Existing current_status and other metadata are never overwritten here.
    """
    code = str(batch_id or "").strip()
    product = str(product_name or "").strip()
    if not code or not product:
        raise ValueError("batch_id et product_name sont obligatoires.")

    existing = _find_lot_by_code(code)
    if existing:
        # Fill a genuinely empty product name only; preserve all other lot data.
        if not str(existing.get("product_name") or "").strip():
            updated = (
                get_supabase_client().table(TABLE_TRACEABILITY)
                .update({"product_name": product})
                .eq("id", existing["id"]).execute()
            )
            return _first_row(updated, {**existing, "product_name": product})
        return existing

    payload = {
        "batch_code": code,
        "product_name": product,
        "current_status": status or "En attente",
    }
    result = get_supabase_client().table(TABLE_TRACEABILITY).insert(payload).execute()
    return _first_row(result, payload)


def save_risk_assessment(
    batch_id: str,
    product_name: str,
    risk_score: Optional[float],
    risk_level: Optional[str],
    confidence: Optional[float] = None,
    inputs: Optional[dict] = None,
    factor_scores: Optional[dict] = None,
    reasons: Optional[list] = None,
    recommendations: Optional[list] = None,
    data_completeness: Optional[float] = None,
    analysis_status: str = "Complete",
) -> dict:
    code = str(batch_id or "").strip()
    product = str(product_name or "").strip()
    if not code or not product:
        raise ValueError("batch_id et product_name sont obligatoires.")

    # The risk table has an FK to traceability_batches.batch_code.
    # Do not hide a registration/FK failure: report it to the caller.
    register_lot(code, product)

    payload = _clean_record({
        "batch_id": code,
        "risk_score": risk_score,
        "risk_level": risk_level,
        "confidence": confidence,
        "data_completeness": data_completeness,
        "analysis_status": analysis_status,
        "inputs": inputs or {},
        "factor_scores": factor_scores or {},
        "reasons": reasons or [],
        "recommendations": recommendations or [],
    })
    result = get_supabase_client().table(TABLE_RISK).insert(payload).execute()
    return _first_row(result, payload)


def _resolve_traceability_link(batch_code: str, supplied_id: Any = None) -> Optional[str]:
    """Resolve only an exact, verified UUID/code relationship; never guess."""
    client = get_supabase_client()
    if supplied_id:
        candidate = str(supplied_id).strip()
        try:
            UUID(candidate)
        except (ValueError, TypeError, AttributeError):
            raise ValueError("traceability_batch_id doit être un UUID valide.")
        rows = (
            client.table(TABLE_TRACEABILITY).select("id,batch_code")
            .eq("id", candidate).limit(1).execute().data or []
        )
        if not rows:
            raise ValueError("Le lot de traçabilité sélectionné n'existe plus dans Supabase.")
        if str(rows[0].get("batch_code") or "").strip() != batch_code:
            raise ValueError(
                "Le batch_id de l'observation ne correspond pas au lot de traçabilité sélectionné."
            )
        return str(rows[0]["id"])

    # Manual batch code: exact lookup is safe because batch_code is UNIQUE.
    # If no matching lot exists, keep the FK NULL instead of inventing a link.
    found = _find_lot_by_code(batch_code)
    return str(found["id"]) if found and found.get("id") else None


def save_research_observation(observation: dict) -> dict:
    """Insert one distinct observation and attach only a verified lot UUID."""
    if not isinstance(observation, dict):
        raise TypeError("observation doit être un dictionnaire.")
    item = _clean_record(observation)
    batch_code = str(item.get("batch_id") or "").strip()
    if not batch_code:
        raise ValueError("Research observation requires batch_id.")

    allowed = {
        "observation_id", "traceability_batch_id", "batch_id", "product_name",
        "temperature_celsius", "storage_days", "ph", "cold_chain_broken",
        "hygiene_controlled", "pasteurized", "total_viable_count",
        "enterobacteriaceae_count", "coliform_count",
        "staphylococcus_aureus_count", "salmonella_detected", "sensory_status",
        "nonconformity_detected", "expert_risk_label", "product_category",
        "sample_reference", "supplier", "sampling_date", "analysis_date",
        "laboratory", "analyst", "process_data", "physicochemical_results",
        "microbiological_results", "contaminant_results", "sensory_results",
        "packaging_results", "analysis_units", "analysis_methods",
        "applicable_limits_reference", "notes",
    }
    payload = {k: v for k, v in item.items() if k in allowed}
    payload["batch_id"] = batch_code
    payload["observation_id"] = str(item.get("observation_id") or uuid4())

    resolved_id = _resolve_traceability_link(
        batch_code, item.get("traceability_batch_id")
    )
    # Always include explicit NULL when there is no exact matching lot.
    payload["traceability_batch_id"] = resolved_id

    for field in (
        "process_data", "physicochemical_results", "microbiological_results",
        "contaminant_results", "sensory_results", "packaging_results",
    ):
        value = payload.get(field)
        if value is None:
            payload[field] = {}
        elif not isinstance(value, dict):
            raise TypeError(f"{field} doit être un objet JSON (dictionnaire).")

    # These two verified schema columns are TEXT, not JSONB.
    for field in ("analysis_units", "analysis_methods"):
        if field in payload:
            payload[field] = _text_value(payload[field])

    result = get_supabase_client().table(TABLE_RESEARCH).insert(payload).execute()
    return _first_row(result, payload)


def save_research_dataset(records: list[dict]) -> int:
    count = 0
    for record in records or []:
        save_research_observation(record)
        count += 1
    return count


def get_lots(limit: int = 100) -> list[dict]:
    result = (
        get_supabase_client().table(TABLE_TRACEABILITY).select("*")
        .order("created_at", desc=True).limit(max(1, int(limit))).execute()
    )
    return result.data or []


def get_risk_assessments(batch_id: Optional[str] = None, limit: int = 100) -> list[dict]:
    query = (
        get_supabase_client().table(TABLE_RISK).select("*")
        .order("analysis_date", desc=True).limit(max(1, int(limit)))
    )
    if batch_id:
        query = query.eq("batch_id", str(batch_id).strip())
    return query.execute().data or []


def get_all_risk_assessments(page_size: int = 500, max_records: int = 20000) -> list[dict]:
    page_size = max(1, min(int(page_size), 1000))
    max_records = max(1, int(max_records))
    client = get_supabase_client()
    rows, start = [], 0
    while len(rows) < max_records:
        end = min(start + page_size - 1, max_records - 1)
        page = (
            client.table(TABLE_RISK).select("*")
            .order("analysis_date", desc=True).range(start, end).execute().data or []
        )
        rows.extend(page)
        if len(page) < page_size:
            break
        start += page_size
    return rows[:max_records]


def get_research_observations(limit: int = 500) -> list[dict]:
    result = (
        get_supabase_client().table(TABLE_RESEARCH).select("*")
        .order("created_at", desc=True).limit(max(1, int(limit))).execute()
    )
    return result.data or []


def get_all_research_observations(page_size: int = 500, max_records: int = 20000) -> list[dict]:
    page_size = max(1, min(int(page_size), 1000))
    max_records = max(1, int(max_records))
    client = get_supabase_client()
    rows, start = [], 0
    while len(rows) < max_records:
        end = min(start + page_size - 1, max_records - 1)
        page = (
            client.table(TABLE_RESEARCH).select("*")
            .order("created_at", desc=True).range(start, end).execute().data or []
        )
        rows.extend(page)
        if len(page) < page_size:
            break
        start += page_size
    return rows[:max_records]


def add_traceability_event(
    batch_id: str,
    event_type: str,
    event_description: str = "",
    responsible_person: Optional[str] = None,
    metadata: Optional[dict] = None,
) -> dict:
    code, kind = str(batch_id or "").strip(), str(event_type or "").strip()
    if not code or not kind:
        raise ValueError("batch_id et event_type sont obligatoires.")
    client = get_supabase_client()
    found = (
        client.table(TABLE_TRACEABILITY).select("id,events")
        .eq("batch_code", code).limit(1).execute().data or []
    )
    if not found:
        raise ValueError(f"Lot introuvable dans la traçabilité : {code}")
    events = found[0].get("events") or []
    if not isinstance(events, list):
        events = []
    events.append(_clean_record({
        "event_id": str(uuid4()),
        "event_type": kind,
        "event_description": event_description,
        "responsible_person": responsible_person,
        "metadata": metadata or {},
    }))
    result = (
        client.table(TABLE_TRACEABILITY).update({"events": events})
        .eq("id", found[0]["id"]).execute()
    )
    return _first_row(result, {"batch_code": code, "events": events})


def get_traceability_events(batch_id: str, limit: int = 200) -> list[dict]:
    code = str(batch_id or "").strip()
    if not code:
        raise ValueError("batch_id est obligatoire.")
    rows = (
        get_supabase_client().table(TABLE_TRACEABILITY).select("events")
        .eq("batch_code", code).limit(1).execute().data or []
    )
    if not rows:
        return []
    events = rows[0].get("events") or []
    return list(reversed(events[-max(1, int(limit)):])) if isinstance(events, list) else []


def get_lab_results(limit: int = 500) -> list[dict]:
    """Read laboratory results from Supabase without modifying records."""
    result = (
        get_supabase_client().table(TABLE_LAB).select("*")
        .order("created_at", desc=True).limit(max(1, int(limit))).execute()
    )
    return result.data or []


def _find_traceability_lot_for_lab(item: dict) -> tuple[Optional[dict], str]:
    """Find a lot by exact UUID or exact batch code; never infer a relationship."""
    client = get_supabase_client()
    supplied_id = str(
        item.get("batch_id") or item.get("traceability_batch_id") or ""
    ).strip()
    supplied_code = str(item.get("batch_code") or "").strip()

    if supplied_id:
        try:
            UUID(supplied_id)
            is_uuid = True
        except (ValueError, TypeError, AttributeError):
            is_uuid = False

        if is_uuid:
            rows = (
                client.table(TABLE_TRACEABILITY).select("id,batch_code,product_name")
                .eq("id", supplied_id).limit(1).execute().data or []
            )
            if not rows:
                raise ValueError("Le lot sélectionné n'existe pas dans Supabase.")
            lot = rows[0]
            actual_code = str(lot.get("batch_code") or "")
            if supplied_code and supplied_code != actual_code:
                raise ValueError("Le code du lot ne correspond pas à son UUID.")
            return lot, actual_code

        # A non-UUID batch_id is treated as a batch code, with exact matching only.
        if not supplied_code:
            supplied_code = supplied_id

    if supplied_code:
        lot = _find_lot_by_code(supplied_code)
        if lot:
            return lot, str(lot.get("batch_code") or "")

    return None, supplied_code


def save_lab_result(item: dict) -> dict:
    """Insert one lab result into foodnexa_lab_results.

    The batch foreign key is populated only after an exact lot lookup. No existing
    lab result or traceability record is updated or deleted by this function.
    """
    if not isinstance(item, dict):
        raise TypeError("Le résultat de laboratoire doit être un dictionnaire.")

    data = _clean_record(item)
    lot, batch_code = _find_traceability_lot_for_lab(data)

    if not batch_code:
        raise ValueError(
            "Le code du lot est obligatoire. Sélectionnez un lot existant "
            "ou saisissez son code exact."
        )

    product_name = str(
        data.get("product_name") or (lot or {}).get("product_name") or ""
    ).strip()
    if not product_name:
        raise ValueError("Le nom du produit est obligatoire.")

    result_type = str(data.get("result_type") or "").strip()
    allowed_types = {
        "Quantitatif", "Qualitatif", "Présence / Absence", "Non testé"
    }
    if result_type not in allowed_types:
        raise ValueError("Type de résultat invalide.")

    result_value = data.get("result_value")
    if result_type == "Quantitatif":
        if result_value is None or result_value == "":
            raise ValueError("Une valeur mesurée est obligatoire pour un résultat quantitatif.")
        try:
            result_value = float(result_value)
        except (TypeError, ValueError) as exc:
            raise ValueError("La valeur mesurée doit être numérique.") from exc
        if not isfinite(result_value):
            raise ValueError("La valeur mesurée doit être un nombre fini.")
    else:
        result_value = None

    test_group = str(data.get("test_group") or "").strip()
    test_name = str(data.get("test_name") or "").strip()
    if not test_group or not test_name:
        raise ValueError("La famille et le paramètre d'analyse sont obligatoires.")

    payload = {
        "id": str(uuid4()),
        "batch_id": str(lot["id"]) if lot else None,
        "batch_code": batch_code,
        "product_name": product_name,
        "test_group": test_group,
        "test_name": test_name,
        "result_type": result_type,
        "result_value": result_value,
        "unit": str(data.get("unit") or ""),
        "qualitative_result": str(data.get("qualitative_result") or ""),
        "laboratory_name": str(data.get("laboratory_name") or data.get("laboratory") or ""),
        "analyst_name": str(data.get("analyst_name") or data.get("analyst") or ""),
        "sample_reference": str(data.get("sample_reference") or ""),
        "sampling_date": _date_value(data.get("sampling_date")),
        "analysis_date": _date_value(data.get("analysis_date")),
        "method_name": str(data.get("method_name") or ""),
        "method_reference": str(data.get("method_reference") or ""),
        "detection_limit": str(data.get("detection_limit") or ""),
        "quantification_limit": str(data.get("quantification_limit") or ""),
        "measurement_uncertainty": str(data.get("measurement_uncertainty") or ""),
        "reference_source": str(data.get("reference_source") or ""),
        "reference_clause": str(data.get("reference_clause") or ""),
        "interpretation_status": str(data.get("interpretation_status") or "À examiner"),
        "comments": str(data.get("comments") or ""),
    }

    result = get_supabase_client().table(TABLE_LAB).insert(payload).execute()
    return _first_row(result, payload)


def test_supabase_connection() -> dict:
    """Read-only check of the five verified tables and their real key columns.

    research_observations has primary key `id`; `observation_id` is a separate
    UUID identifier used by the app for observation identity/reconciliation.
    """
    client = get_supabase_client()
    checks = (
        (TABLE_RESEARCH, "id,observation_id"),
        (TABLE_RISK, "id"),
        (TABLE_PROFILES, "id"),
        (TABLE_TRACEABILITY, "id"),
        (TABLE_LAB, "id"),
    )
    total_rows = 0
    checked_tables = []
    for table, columns in checks:
        result = client.table(table).select(columns).limit(1).execute()
        total_rows += len(result.data or [])
        checked_tables.append(table)
    return {
        "connected": True,
        "rows_returned": total_rows,
        "tables_checked": checked_tables,
        "tables_count": len(checked_tables),
    }
