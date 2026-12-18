"""Data cleansing and normalization pipeline for raw ERP material records."""

from dataclasses import dataclass
import re
from typing import Dict, List, Tuple


FX_TO_EUR: Dict[str, float] = {
    "EUR": 1.0,
    "USD": 0.92,
    "INR": 0.011,
    "SGD": 0.69,
    "CNY": 0.13,
}


@dataclass(frozen=True)
class CleanMaterialRecord:
    """Validated and normalized material record ready for AI inference."""

    plant_id: str
    business_unit: str
    finished_good: str
    material_code: str
    description: str
    unit_price_eur: float
    annual_volume: float
    cogs_eur: float


@dataclass
class CleansingReport:
    """Audit summary of records accepted vs. quarantined during cleansing."""

    total_raw: int
    accepted: int
    rejected: int
    rejection_reasons: Dict[str, int]


def normalize_material_code(raw_code: str) -> str:
    """Canonicalize material codes by stripping whitespace and punctuation."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", (raw_code or "").strip().upper())
    return cleaned


def cleanse_material_records(
    raw_records: List[dict],
) -> Tuple[List[CleanMaterialRecord], CleansingReport]:
    """Filter dirty ERP records, normalize currencies to EUR, and deduplicate."""
    accepted: List[CleanMaterialRecord] = []
    reasons: Dict[str, int] = {}
    seen_keys = set()

    def reject(reason: str) -> None:
        reasons[reason] = reasons.get(reason, 0) + 1

    for row in raw_records:
        plant_id = str(row.get("plant_id", "")).strip().upper()
        bu = str(row.get("business_unit", "")).strip().upper()
        fg = str(row.get("finished_good", "")).strip().upper()
        code = normalize_material_code(str(row.get("material_code", "")))
        desc = " ".join(str(row.get("description", "")).split())
        currency = str(row.get("currency", "")).strip().upper()

        if not plant_id or not code or not fg:
            reject("missing_required_identifier")
            continue

        if currency not in FX_TO_EUR:
            reject("unsupported_currency")
            continue

        try:
            raw_price = float(row.get("unit_price", 0))
            volume = float(row.get("annual_volume", 0))
        except (TypeError, ValueError):
            reject("non_numeric_price_or_volume")
            continue

        if raw_price <= 0 or volume <= 0:
            reject("non_positive_price_or_volume")
            continue

        unit_price_eur = round(raw_price * FX_TO_EUR[currency], 4)
        # Guard against extreme ERP data-entry typos (e.g., 1000x unit mismatch)
        if unit_price_eur > 50_000:
            reject("price_outlier_exceeds_guardrail")
            continue

        dedup_key = (plant_id, fg, code)
        if dedup_key in seen_keys:
            reject("duplicate_plant_fg_material")
            continue
        seen_keys.add(dedup_key)

        accepted.append(
            CleanMaterialRecord(
                plant_id=plant_id,
                business_unit=bu or "GENERAL",
                finished_good=fg,
                material_code=code,
                description=desc,
                unit_price_eur=unit_price_eur,
                annual_volume=volume,
                cogs_eur=round(unit_price_eur * volume, 2),
            )
        )

    report = CleansingReport(
        total_raw=len(raw_records),
        accepted=len(accepted),
        rejected=len(raw_records) - len(accepted),
        rejection_reasons=reasons,
    )
    return accepted, report
