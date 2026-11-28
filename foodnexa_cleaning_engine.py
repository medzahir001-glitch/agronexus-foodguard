"""FOODNEXA Scientific Data Cleaning Engine V2.

Non-destructive preprocessing and missing-data profiling for research observations.
- Never writes to Supabase or overwrites the source dataset.
- Never converts missing, untested, or not-applicable results to zero.
- Flags implausible values and statistical outliers; never deletes rows automatically.
- Converts units only when an explicit, recognized unit is supplied.
- Keeps the V1 public API: clean_research_dataset(frame) -> (data, audit_df, summary).
"""
from __future__ import annotations

import json
import math
from typing import Any

import pandas as pd


NESTED_JSON_COLUMNS = [
    "physicochemical_results", "microbiological_results", "contaminant_results",
    "process_data", "sensory_results", "packaging_results",
]

NUMERIC_COLUMNS = [
    "temperature_celsius", "storage_days", "ph", "humidity_percent",
    "moisture_percent", "dry_matter_percent", "ash_percent", "protein_percent",
    "fat_percent", "titratable_acidity", "density", "conductivity", "viscosity",
    "brix", "salt_percent", "particle_size", "total_viable_count",
    "enterobacteriaceae_count", "coliform_count", "e_coli_count",
    "yeast_mould_count", "staphylococcus_aureus_count", "bacillus_count",
    "lead", "cadmium", "mercury", "arsenic", "aflatoxin", "mycotoxin",
    "pesticide_residue",
]

# Broad technical screening ranges only; not legal limits or release criteria.
PLAUSIBILITY = {
    "temperature_celsius": (-80, 100), "storage_days": (0, 36500), "ph": (0, 14),
    "humidity_percent": (0, 100), "moisture_percent": (0, 100),
    "dry_matter_percent": (0, 100), "ash_percent": (0, 100),
    "protein_percent": (0, 100), "fat_percent": (0, 100),
    "salt_percent": (0, 100), "brix": (0, 100), "particle_size": (0, 1_000_000),
    "total_viable_count": (0, 1e15), "enterobacteriaceae_count": (0, 1e15),
    "coliform_count": (0, 1e15), "e_coli_count": (0, 1e15),
    "yeast_mould_count": (0, 1e15), "staphylococcus_aureus_count": (0, 1e15),
    "bacillus_count": (0, 1e15), "lead": (0, 1e9), "cadmium": (0, 1e9),
    "mercury": (0, 1e9), "arsenic": (0, 1e9), "aflatoxin": (0, 1e9),
    "mycotoxin": (0, 1e9), "pesticide_residue": (0, 1e9),
}

MISSING_TOKENS = {"", "nan", "none", "null", "<na>", "na", "n/a"}
UNTESTED_TOKENS = {
    "not tested", "untested", "non testé", "non testée", "non analyse",
    "non analysé", "non analysée", "not analysed", "not analyzed",
    "not performed", "non réalisé", "non réalisée", "non effectue",
    "non effectué", "non effectuée", "pending test", "test pending",
}
NOT_APPLICABLE_TOKENS = {
    "not applicable", "n/a - not applicable", "non applicable", "sans objet",
}


def _token(value: Any) -> str:
    return str(value).strip().casefold() if isinstance(value, str) else ""


def _missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return _token(value) in MISSING_TOKENS
    try:
        result = pd.isna(value)
        return bool(result) if not hasattr(result, "__len__") else False
    except (TypeError, ValueError):
        return False


def _state(value: Any) -> str:
    """Classify cell state without changing its value."""
    if _missing(value):
        return "Non renseigné"
    token = _token(value)
    if token in UNTESTED_TOKENS:
        return "Non testé"
    if token in NOT_APPLICABLE_TOKENS:
        return "Non applicable"
    return "Renseigné"


def _parse_mapping(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            return {}
    return {}


def _flatten_nested(frame: pd.DataFrame) -> pd.DataFrame:
    data = frame.copy(deep=True).reset_index(drop=True)
    for column in NESTED_JSON_COLUMNS:
        if column not in data.columns:
            continue
        mappings = [_parse_mapping(v) for v in data[column].tolist()]
        keys = []
        for item in mappings:
            for key in item:
                key = str(key).strip()
                if key and key not in keys:
                    keys.append(key)
        for key in keys:
            if key not in data.columns:
                data[key] = [item.get(key, pd.NA) for item in mappings]
            else:
                values = data[key].tolist()
                for i, item in enumerate(mappings):
                    if i < len(values) and _missing(values[i]) and key in item:
                        values[i] = item[key]
                data[key] = pd.Series(values, dtype="object")
    return data


def _unit_map(value: Any) -> dict:
    return _parse_mapping(value)


def _convert_explicit_unit(field: str, value: float, unit: Any):
    """Return (converted value, canonical unit, note); otherwise preserve."""
    u = str(unit).strip().casefold().replace("°", "").replace(" ", "") if not _missing(unit) else ""
    if field == "temperature_celsius" and u in {"f", "fahrenheit", "degf"}:
        return (value - 32) * 5 / 9, "°C", "Explicit °F to °C conversion."
    if field == "temperature_celsius" and u in {"c", "celsius", "degc"}:
        return value, "°C", "Explicit Celsius unit confirmed."
    if field in {"lead", "cadmium", "mercury", "arsenic", "aflatoxin", "mycotoxin", "pesticide_residue"}:
        if u in {"ug/kg", "µg/kg", "mcg/kg"}:
            return value / 1000, "mg/kg", "Explicit µg/kg to mg/kg conversion."
        if u == "mg/kg":
            return value, "mg/kg", "Explicit mg/kg unit confirmed."
    return value, (str(unit).strip() if not _missing(unit) else "Not specified"), \
        "No conversion: missing unit or no validated conversion rule."


def _coverage_profile(data: pd.DataFrame):
    """Return dataset, per-column and per-row presence profiles.

    Original JSON group containers are excluded from the denominator because their
    values are represented by the flattened analytical fields as well.
    """
    excluded = set(NESTED_JSON_COLUMNS) | {"cleaning_flags", "cleaning_status"}
    columns = [c for c in data.columns if c not in excluded]
    total_cells = len(data) * len(columns)
    counts = {"Renseigné": 0, "Non renseigné": 0, "Non testé": 0, "Non applicable": 0}
    by_column = []

    for col in columns:
        states = [_state(v) for v in data[col].tolist()]
        for state in states:
            counts[state] += 1
        n = len(states)
        missing_n = states.count("Non renseigné")
        untested_n = states.count("Non testé")
        na_n = states.count("Non applicable")
        present_n = states.count("Renseigné")
        by_column.append({
            "Variable": str(col),
            "Valeurs renseignées": present_n,
            "Non renseignées": missing_n,
            "Non testées": untested_n,
            "Non applicables": na_n,
            "Couverture (%)": round(present_n / n * 100, 1) if n else None,
        })

    by_row = []
    batch_col = "batch_id" if "batch_id" in data.columns else None
    for idx in range(len(data)):
        states = [_state(data.iloc[idx][c]) for c in columns]
        n = len(states)
        present_n = states.count("Renseigné")
        batch = data.iloc[idx][batch_col] if batch_col else ""
        by_row.append({
            "Ligne": idx + 1,
            "Lot": "" if _missing(batch) else str(batch),
            "Variables renseignées": present_n,
            "Non renseignées": states.count("Non renseigné"),
            "Non testées": states.count("Non testé"),
            "Non applicables": states.count("Non applicable"),
            "Complétude (%)": round(present_n / n * 100, 1) if n else None,
        })

    non_missing = counts["Renseigné"] + counts["Non testé"] + counts["Non applicable"]
    return {
        "coverage_columns": columns,
        "total_cells": int(total_cells),
        "cell_states": counts,
        "missing_by_column": by_column,
        "missing_by_row": by_row,
        "completeness_percentage": round(counts["Renseigné"] / total_cells * 100, 1) if total_cells else 0.0,
        "missing_percentage": round(counts["Non renseigné"] / total_cells * 100, 1) if total_cells else 0.0,
        "untested_percentage": round(counts["Non testé"] / total_cells * 100, 1) if total_cells else 0.0,
        "not_applicable_percentage": round(counts["Non applicable"] / total_cells * 100, 1) if total_cells else 0.0,
        "non_missing_cells": int(non_missing),
    }


def clean_research_dataset(frame: pd.DataFrame):
    """Create a cleaned working copy, row-level audit log, and V2 summary."""
    if not isinstance(frame, pd.DataFrame):
        frame = pd.DataFrame(frame)
    raw = frame.copy(deep=True)
    data = _flatten_nested(raw)
    audit = []
    row_flags = [[] for _ in range(len(data))]

    # Trim whitespace in the working copy; keep explicit status labels.
    for column in data.columns:
        if data[column].dtype == "object":
            cleaned = []
            for i, value in enumerate(data[column].tolist()):
                if isinstance(value, str):
                    new_value = value.strip()
                    if new_value != value:
                        audit.append({
                            "row": i + 1, "batch_id": data.iloc[i].get("batch_id", ""),
                            "field": column, "action": "Trim whitespace",
                            "original": value, "processed": new_value, "status": "Cleaned",
                        })
                    cleaned.append(pd.NA if _token(new_value) in MISSING_TOKENS else new_value)
                else:
                    cleaned.append(value)
            data[column] = pd.Series(cleaned, dtype="object")

    units_by_row = [
        _unit_map(v) for v in data.get("analysis_units", pd.Series([{}] * len(data))).tolist()
    ]

    for field in NUMERIC_COLUMNS:
        if field not in data.columns:
            continue
        processed_values = []
        for i, original in enumerate(data[field].tolist()):
            if _missing(original):
                processed_values.append(pd.NA)
                continue

            # Preserve explicit status values; they are not invalid numeric results.
            if _state(original) in {"Non testé", "Non applicable"}:
                processed_values.append(original)
                continue

            try:
                number = float(str(original).replace(",", ".").strip())
                if not math.isfinite(number):
                    raise ValueError("Non-finite number")
            except (TypeError, ValueError, OverflowError):
                processed_values.append(pd.NA)
                row_flags[i].append(f"{field}: valeur non numérique")
                audit.append({
                    "row": i + 1, "batch_id": data.iloc[i].get("batch_id", ""),
                    "field": field, "action": "Invalid numeric value flagged",
                    "original": str(original), "processed": "Missing in cleaned copy",
                    "status": "Review required",
                })
                continue

            unit = units_by_row[i].get(field) if i < len(units_by_row) else None
            converted, canonical_unit, note = _convert_explicit_unit(field, number, unit)
            if converted != number or (
                not _missing(unit) and canonical_unit.casefold() != str(unit).strip().casefold()
            ):
                audit.append({
                    "row": i + 1, "batch_id": data.iloc[i].get("batch_id", ""),
                    "field": field, "action": "Explicit unit normalization",
                    "original": f"{number} {unit}", "processed": f"{converted:.8g} {canonical_unit}",
                    "status": "Converted",
                })
            low_high = PLAUSIBILITY.get(field)
            if low_high and not (low_high[0] <= converted <= low_high[1]):
                row_flags[i].append(f"{field}: hors plage de plausibilité technique")
                audit.append({
                    "row": i + 1, "batch_id": data.iloc[i].get("batch_id", ""),
                    "field": field, "action": "Plausibility range flag",
                    "original": str(original), "processed": str(converted),
                    "status": "Review required",
                })
            processed_values.append(converted)
        data[field] = pd.Series(processed_values, dtype="object")

    # Statistical IQR screening: flag only, no deletion or winsorization.
    for field in NUMERIC_COLUMNS:
        if field not in data.columns:
            continue
        numeric = pd.to_numeric(data[field], errors="coerce").dropna()
        if len(numeric) < 4:
            continue
        q1, q3 = numeric.quantile([0.25, 0.75])
        iqr = q3 - q1
        if iqr <= 0:
            continue
        lower, upper = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        for idx, value in pd.to_numeric(data[field], errors="coerce").items():
            if pd.notna(value) and (value < lower or value > upper):
                row_flags[idx].append(f"{field}: statistical outlier (IQR)")
                audit.append({
                    "row": idx + 1, "batch_id": data.iloc[idx].get("batch_id", ""),
                    "field": field, "action": "IQR outlier flag",
                    "original": str(value), "processed": str(value),
                    "status": "Review required; retained",
                })

    # Exact duplicate detection handles JSONB/dict/list values by stable serialization.
    def _stable_cell(value):
        if isinstance(value, (dict, list)):
            return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
        if _missing(value):
            return "<MISSING>"
        return str(value)

    stable = data.apply(lambda col: col.map(_stable_cell))
    duplicate_mask = stable.duplicated(keep="first")
    for idx in data.index[duplicate_mask]:
        row_flags[idx].append("Exact duplicate observation")
        audit.append({
            "row": idx + 1, "batch_id": data.iloc[idx].get("batch_id", ""),
            "field": "__row__", "action": "Exact duplicate detection",
            "original": "Duplicate row", "processed": "Retained",
            "status": "Review required",
        })

    # Profile missingness before adding engine-generated status columns.
    coverage = _coverage_profile(data)

    data["cleaning_flags"] = [
        "; ".join(flags) if flags else "Aucun signalement" for flags in row_flags
    ]
    data["cleaning_status"] = [
        "À vérifier" if flags else "Prétraitement sans alerte" for flags in row_flags
    ]

    summary = {
        "rows_input": int(len(raw)),
        "rows_output": int(len(data)),
        "columns_output": int(len(data.columns)),
        "numeric_fields_processed": int(sum(1 for c in NUMERIC_COLUMNS if c in data.columns)),
        "rows_flagged": int(sum(bool(flags) for flags in row_flags)),
        "audit_events": int(len(audit)),
        # Legacy key retained for compatibility: counts truly blank/null cells only.
        "missing_cells_retained": int(coverage["cell_states"]["Non renseigné"]),
        "duplicate_rows_flagged": int(duplicate_mask.sum()),
        "source_preserved": True,
        "automatic_row_deletion": False,
        "automatic_missing_value_imputation": False,
        # V2 missingness and completeness profile.
        "total_cells": coverage["total_cells"],
        "non_missing_cells": coverage["non_missing_cells"],
        "completeness_percentage": coverage["completeness_percentage"],
        "missing_percentage": coverage["missing_percentage"],
        "untested_cells": int(coverage["cell_states"]["Non testé"]),
        "untested_percentage": coverage["untested_percentage"],
        "not_applicable_cells": int(coverage["cell_states"]["Non applicable"]),
        "not_applicable_percentage": coverage["not_applicable_percentage"],
        "cell_states": coverage["cell_states"],
        "missing_by_column": coverage["missing_by_column"],
        "missing_by_row": coverage["missing_by_row"],
    }
    audit_df = pd.DataFrame(
        audit,
        columns=["row", "batch_id", "field", "action", "original", "processed", "status"],
    )
    return data, audit_df, summary
