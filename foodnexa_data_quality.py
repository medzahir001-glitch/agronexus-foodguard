"""
FOODNEXA Scientific Data Quality Engine V3
------------------------------------------
Evaluates research-dataset documentation, completeness, technical validity,
internal consistency, traceability fields, analytical-domain coverage and
research readiness.

IMPORTANT:
- This is a dataset-quality/documentation tool, NOT a food-safety test.
- It does NOT establish regulatory conformity or predict contamination.
- Missing or unperformed tests are never converted to zero or interpreted
  as negative / safe / conforming.
- Original input DataFrames are never modified.
- Backward-compatible public function: generate_quality_report(df).
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Any

import pandas as pd


IDENTITY_FIELDS = ["batch_id", "batch_code", "product_name", "product_category"]
TRACEABILITY_FIELDS = [
    "sample_reference", "sample_id", "supplier", "supplier_name",
    "sampling_date", "collection_date", "analysis_date", "laboratory",
    "lab_name", "analyst", "traceability_batch_id",
]
METHOD_FIELDS = [
    "analysis_units", "analysis_methods", "applicable_limits_reference",
    "method_reference", "standard_reference",
]

ANALYSIS_GROUPS = {
    "Physico-chimique": [
        "temperature_celsius", "temperature", "storage_days", "ph",
        "humidity_percent", "moisture_percent", "dry_matter_percent",
        "ash_percent", "protein_percent", "fat_percent",
        "titratable_acidity", "density", "conductivity", "viscosity",
        "brix", "salt_percent", "particle_size",
    ],
    "Microbiologique": [
        "total_viable_count", "total_viable_count_cfu_g",
        "enterobacteriaceae_count", "enterobacteriaceae_cfu_g",
        "coliform_count", "coliform_cfu_g", "e_coli_count", "e_coli_cfu_g",
        "yeast_mould_count", "yeast_mould_cfu_g",
        "staphylococcus_aureus_count", "staphylococcus_aureus_cfu_g",
        "bacillus_cereus_count", "bacillus_cereus_cfu_g",
        "listeria_monocytogenes_count", "salmonella_detected",
        "salmonella", "microbiological_results",
    ],
    "Contaminants": [
        "pesticide_residue", "lead", "cadmium", "mercury", "arsenic",
        "aflatoxin", "mycotoxin", "contaminant_results",
    ],
    "Processus": [
        "processing_temperature_celsius", "processing_time_minutes",
        "cooling_temperature_celsius", "cooling_time_minutes",
        "cold_chain_broken", "hygiene_controlled", "pasteurized",
        "process_parameters",
    ],
    "Sensoriel": ["sensory_status", "organoleptic_results", "sensory_results"],
    "Emballage": [
        "net_weight", "seal_integrity_score", "vacuum_level",
        "packaging_integrity", "packaging_results",
    ],
}

NUMERIC_RANGES = {
    "ph": (0, 14),
    "temperature": (-100, 150),
    "temperature_celsius": (-100, 150),
    "storage_days": (0, None),
    "humidity_percent": (0, 100),
    "moisture_percent": (0, 100),
    "dry_matter_percent": (0, 100),
    "ash_percent": (0, 100),
    "protein_percent": (0, 100),
    "fat_percent": (0, 100),
    "salt_percent": (0, 100),
    "total_viable_count": (0, None),
    "total_viable_count_cfu_g": (0, None),
    "enterobacteriaceae_count": (0, None),
    "enterobacteriaceae_cfu_g": (0, None),
    "coliform_count": (0, None),
    "coliform_cfu_g": (0, None),
    "e_coli_count": (0, None),
    "e_coli_cfu_g": (0, None),
    "yeast_mould_count": (0, None),
    "yeast_mould_cfu_g": (0, None),
    "staphylococcus_aureus_count": (0, None),
    "staphylococcus_aureus_cfu_g": (0, None),
    "bacillus_cereus_count": (0, None),
    "bacillus_cereus_cfu_g": (0, None),
    "listeria_monocytogenes_count": (0, None),
    "processing_time_minutes": (0, None),
    "cooling_time_minutes": (0, None),
    "processing_temperature_celsius": (-100, 200),
    "cooling_temperature_celsius": (-100, 150),
    "seal_integrity_score": (0, 100),
    "risk_score": (0, 100),
    "confidence": (0, 100),
    "data_completeness": (0, 100),
}

MISSING_TEXT = {
    "", "nan", "none", "null", "na", "n/a", "not tested", "not_tested",
    "not available", "unknown", "non renseigné", "non renseigne",
    "non analysé", "non analysée", "non analyse", "non analysee",
    "non évalué", "non evalue", "non évaluée", "non evaluee",
}

TRUE_TEXT = {"true", "1", "yes", "oui", "positive", "positif", "présent", "present"}
FALSE_TEXT = {"false", "0", "no", "non", "negative", "négatif", "negatif", "absent"}


def _is_missing_scalar(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, (dict, list, tuple, set)):
        return len(value) == 0
    try:
        result = pd.isna(value)
        if isinstance(result, bool):
            return result
        # numpy.bool_ and similar scalar booleans
        if getattr(result, "ndim", 1) == 0:
            return bool(result)
    except (TypeError, ValueError):
        pass
    return False


def _is_present(value: Any) -> bool:
    """False only for genuinely missing/unreported values; numeric zero is present."""
    if _is_missing_scalar(value):
        return False
    if isinstance(value, (dict, list, tuple, set)):
        return len(value) > 0
    return str(value).strip().casefold() not in MISSING_TEXT


def _available_fields(df: pd.DataFrame, fields: list[str]) -> list[str]:
    return [field for field in fields if field in df.columns]


def _coverage(df: pd.DataFrame, fields: list[str]) -> dict:
    fields = _available_fields(df, fields)
    possible = len(df) * len(fields)
    if possible == 0:
        return {"available": 0, "possible": 0, "percent": 0.0, "fields": fields}
    available = sum(int(df[field].map(_is_present).sum()) for field in fields)
    return {
        "available": int(available),
        "possible": int(possible),
        "percent": round(available / possible * 100, 1),
        "fields": fields,
    }


def _json_safe(value: Any) -> Any:
    """Convert nested JSON/NumPy values to deterministic JSON-safe values."""
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in sorted(value.items(), key=lambda x: str(x[0]))}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, set):
        items = [_json_safe(v) for v in value]
        return sorted(items, key=lambda x: json.dumps(x, ensure_ascii=False, sort_keys=True, default=str))
    if _is_missing_scalar(value):
        return None
    if hasattr(value, "item") and callable(getattr(value, "item", None)):
        try:
            return value.item()
        except (ValueError, TypeError):
            pass
    if isinstance(value, (datetime, pd.Timestamp)):
        return value.isoformat()
    return value


def _duplicate_count(df: pd.DataFrame) -> int:
    """Count exact duplicate records without crashing on JSONB dict/list cells."""
    if df.empty:
        return 0
    safe = df.copy()
    for column in safe.columns:
        if safe[column].dtype == "object":
            safe[column] = safe[column].map(
                lambda value: json.dumps(
                    _json_safe(value), ensure_ascii=False, sort_keys=True,
                    default=str, separators=(",", ":")
                ) if isinstance(value, (dict, list, tuple, set)) else
                ("<NA>" if _is_missing_scalar(value) else value)
            )
    return int(safe.duplicated(keep="first").sum())


def _numeric_issues(df: pd.DataFrame) -> list[dict]:
    issues = []
    for field, (low, high) in NUMERIC_RANGES.items():
        if field not in df.columns:
            continue
        raw = df[field]
        present = raw.map(_is_present)
        numeric = pd.to_numeric(raw, errors="coerce")
        invalid_text = present & numeric.isna()
        for pos in range(len(df)):
            if bool(invalid_text.iloc[pos]):
                issues.append({
                    "Ligne": pos + 1, "Champ": field,
                    "Problème": "Valeur renseignée mais non numérique",
                    "Type": "Validité",
                })
        invalid_range = numeric.notna() & (
            (numeric < low) | ((numeric > high) if high is not None else False)
        )
        for pos in range(len(df)):
            if bool(invalid_range.iloc[pos]):
                issues.append({
                    "Ligne": pos + 1, "Champ": field,
                    "Problème": f"Valeur hors plage technique ({low} à {high if high is not None else 'sans maximum'})",
                    "Type": "Validité",
                })
    return issues


def _date_consistency_issues(df: pd.DataFrame) -> list[dict]:
    issues = []
    date_columns = [
        c for c in [
            "production_date", "manufacturing_date", "sampling_date",
            "collection_date", "analysis_date", "expiry_date",
        ] if c in df.columns
    ]
    if not date_columns:
        return issues

    parsed = {c: pd.to_datetime(df[c], errors="coerce", utc=True) for c in date_columns}
    pairs = [
        ("production_date", "sampling_date"),
        ("manufacturing_date", "sampling_date"),
        ("production_date", "analysis_date"),
        ("manufacturing_date", "analysis_date"),
        ("sampling_date", "analysis_date"),
        ("production_date", "expiry_date"),
        ("manufacturing_date", "expiry_date"),
    ]
    for earlier, later in pairs:
        if earlier not in parsed or later not in parsed:
            continue
        invalid = parsed[earlier].notna() & parsed[later].notna() & (
            parsed[earlier] > parsed[later]
        )
        for pos in range(len(df)):
            if bool(invalid.iloc[pos]):
                issues.append({
                    "Ligne": pos + 1, "Champ": f"{earlier} / {later}",
                    "Problème": "Ordre chronologique incohérent",
                    "Type": "Cohérence",
                })
    return issues


def _traceability_issues(df: pd.DataFrame) -> list[dict]:
    issues = []
    # A research observation should have at least one batch identifier.
    batch_fields = [c for c in ["batch_id", "batch_code", "traceability_batch_id"] if c in df.columns]
    if batch_fields:
        for pos, (_, row) in enumerate(df.iterrows(), start=1):
            if not any(_is_present(row[c]) for c in batch_fields):
                issues.append({
                    "Ligne": pos, "Champ": "batch_id / batch_code",
                    "Problème": "Observation sans identifiant de lot",
                    "Type": "Traçabilité",
                })
    # Where both identifiers exist, flag disagreement rather than silently choosing one.
    if "batch_id" in df.columns and "batch_code" in df.columns:
        for pos, (_, row) in enumerate(df.iterrows(), start=1):
            a, b = row["batch_id"], row["batch_code"]
            if _is_present(a) and _is_present(b) and str(a).strip() != str(b).strip():
                issues.append({
                    "Ligne": pos, "Champ": "batch_id / batch_code",
                    "Problème": "Identifiants de lot différents",
                    "Type": "Traçabilité",
                })
    return issues


def _method_issues(df: pd.DataFrame) -> list[dict]:
    issues = []
    method_cols = [c for c in ["analysis_methods", "analysis_method", "method_reference"] if c in df.columns]
    unit_cols = [c for c in ["analysis_units", "analysis_unit", "unit"] if c in df.columns]
    # Only check metadata if at least one measured-result column is present and populated.
    result_candidates = []
    for fields in ANALYSIS_GROUPS.values():
        result_candidates.extend(fields)
    result_cols = [c for c in dict.fromkeys(result_candidates) if c in df.columns]
    for pos, (_, row) in enumerate(df.iterrows(), start=1):
        has_result = any(_is_present(row[c]) for c in result_cols)
        if not has_result:
            continue
        if method_cols and not any(_is_present(row[c]) for c in method_cols):
            issues.append({
                "Ligne": pos + 1, "Champ": "analysis_methods",
                "Problème": "Résultat analytique renseigné sans méthode documentée",
                "Type": "Documentation",
            })
        if unit_cols and not any(_is_present(row[c]) for c in unit_cols):
            issues.append({
                "Ligne": pos + 1, "Champ": "analysis_units",
                "Problème": "Résultat analytique renseigné sans unité documentée",
                "Type": "Documentation",
            })
    return issues


def generate_quality_report(df: Any) -> dict:
    """
    Generate a transparent dataset-quality report.

    Backward-compatible keys retained:
    rows, columns, quality_score, duplicates, coverage, issues,
    issue_count, score_components, message, interpretation.
    """
    data = df.copy() if isinstance(df, pd.DataFrame) else pd.DataFrame(df or [])
    rows, columns = len(data), len(data.columns)

    if data.empty:
        return {
            "rows": rows, "columns": columns, "quality_score": 0.0,
            "duplicates": 0, "coverage": {}, "issues": [], "issue_count": 0,
            "score_components": {}, "dimensions": {}, "research_readiness": 0.0,
            "readiness_label": "Aucune donnée",
            "message": "Aucune observation à évaluer.",
            "interpretation": (
                "Indicateur de qualité documentaire et technique du dataset uniquement; "
                "ce n'est ni un score de sécurité sanitaire ni une conformité réglementaire."
            ),
        }

    identity = _coverage(data, IDENTITY_FIELDS)
    trace = _coverage(data, TRACEABILITY_FIELDS)
    methods = _coverage(data, METHOD_FIELDS)
    groups = {name: _coverage(data, fields) for name, fields in ANALYSIS_GROUPS.items()}
    group_values = [item["percent"] for item in groups.values() if item["fields"]]
    analytical = round(sum(group_values) / len(group_values), 1) if group_values else 0.0

    issues = []
    issues.extend(_numeric_issues(data))
    issues.extend(_date_consistency_issues(data))
    issues.extend(_traceability_issues(data))
    issues.extend(_method_issues(data))
    duplicates = _duplicate_count(data)

    identity_score = identity["percent"]
    trace_score = trace["percent"]
    method_score = methods["percent"]
    validity_issue_count = sum(1 for x in issues if x["Type"] == "Validité")
    consistency_issue_count = sum(1 for x in issues if x["Type"] in {"Cohérence", "Traçabilité"})
    documentation_issue_count = sum(1 for x in issues if x["Type"] == "Documentation")

    # Scores are explicitly documentary/technical. Unperformed optional tests
    # are reflected in coverage, not treated as failed laboratory results.
    validity_score = max(0.0, 100.0 - min(100.0, validity_issue_count / max(rows, 1) * 20.0))
    consistency_score = max(0.0, 100.0 - min(100.0, consistency_issue_count / max(rows, 1) * 20.0))
    documentation_score = max(0.0, 100.0 - min(100.0, documentation_issue_count / max(rows, 1) * 20.0))

    # Stable weighted score, keeping V2's broad balance while adding explicit
    # validity and consistency dimensions.
    score = (
        identity_score * 0.20
        + trace_score * 0.20
        + method_score * 0.10
        + analytical * 0.20
        + validity_score * 0.15
        + consistency_score * 0.10
        + documentation_score * 0.05
    )
    if duplicates:
        score *= max(0.0, 1.0 - min(duplicates / rows, 1.0) * 0.10)

    if duplicates:
        issues.append({
            "Ligne": "—", "Champ": "Enregistrement",
            "Problème": f"{duplicates} doublon(s) exact(s) détecté(s) — à vérifier",
            "Type": "Doublons",
        })

    dimensions = {
        "Complétude identité (%)": round(identity_score, 1),
        "Traçabilité documentaire (%)": round(trace_score, 1),
        "Méthodes et unités (%)": round(method_score, 1),
        "Couverture analytique (%)": round(analytical, 1),
        "Validité technique (%)": round(validity_score, 1),
        "Cohérence interne (%)": round(consistency_score, 1),
        "Documentation des résultats (%)": round(documentation_score, 1),
    }

    # Research readiness is a separate screening indicator, not scientific validation.
    readiness = round(
        identity_score * 0.20
        + trace_score * 0.25
        + method_score * 0.20
        + analytical * 0.15
        + validity_score * 0.10
        + consistency_score * 0.10,
        1,
    )
    if duplicates:
        readiness = round(readiness * max(0.0, 1.0 - min(duplicates / rows, 1.0) * 0.10), 1)

    if readiness >= 80:
        readiness_label = "Documentation favorable — validation scientifique requise"
    elif readiness >= 60:
        readiness_label = "Partiellement exploitable — compléter les métadonnées"
    elif readiness >= 40:
        readiness_label = "Données à consolider avant analyse"
    else:
        readiness_label = "Documentation insuffisante pour une analyse robuste"

    coverage = {
        "Identité produit": identity,
        "Traçabilité": trace,
        "Méthodes et unités": methods,
        "Analyses par domaine": groups,
    }
    score_components = {
        "Identité produit (20%)": round(identity_score, 1),
        "Traçabilité (20%)": round(trace_score, 1),
        "Méthodes/unités (10%)": round(method_score, 1),
        "Couverture analytique (20%)": round(analytical, 1),
        "Validité technique (15%)": round(validity_score, 1),
        "Cohérence interne (10%)": round(consistency_score, 1),
        "Documentation (5%)": round(documentation_score, 1),
    }

    return {
        "rows": rows,
        "columns": columns,
        "quality_score": round(score, 1),
        "duplicates": duplicates,
        "coverage": coverage,
        "score_components": score_components,
        "dimensions": dimensions,
        "research_readiness": readiness,
        "readiness_label": readiness_label,
        "issues": issues,
        "issue_count": len(issues),
        "issue_counts_by_type": {
            kind: sum(1 for issue in issues if issue.get("Type") == kind)
            for kind in ["Validité", "Cohérence", "Traçabilité", "Documentation", "Doublons"]
        },
        "message": (
            "Les champs analytiques non renseignés sont considérés comme non documentés/non testés; "
            "ils ne sont jamais convertis en zéro, en résultat négatif ou en conformité."
        ),
        "interpretation": (
            "Le score mesure la qualité documentaire et technique du dataset. "
            "L'indicateur Research Readiness estime son niveau de préparation documentaire "
            "pour des travaux de recherche. Aucun des deux ne constitue un score de sécurité "
            "sanitaire, une décision réglementaire ou une validation scientifique du moteur."
        ),
    }


# Backward-compatible alias for older app versions, if used.
def assess_dataset_quality(df: Any) -> dict:
    return generate_quality_report(df)
