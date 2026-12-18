"""What-if cost simulation engine rolling up Raw Material savings to FG, Plant, and BU."""

from typing import Dict, List

from src.cleansing import CleanMaterialRecord


def simulate_price_reductions(
    records: List[CleanMaterialRecord],
    reductions_pct: Dict[str, float],
) -> dict:
    """Simulate expected % price reductions and roll up savings across FG, Plant, and BU."""
    normalized_reductions = {
        k.strip().upper(): max(0.0, min(100.0, float(v))) for k, v in reductions_pct.items()
    }

    fg_summary: Dict[str, dict] = {}
    plant_summary: Dict[str, dict] = {}
    bu_summary: Dict[str, dict] = {}

    for rec in records:
        pct = normalized_reductions.get(rec.material_code, 0.0)
        savings_eur = round(rec.cogs_eur * (pct / 100.0), 2)

        for bucket, key in (
            (fg_summary, rec.finished_good),
            (plant_summary, rec.plant_id),
            (bu_summary, rec.business_unit),
        ):
            entry = bucket.setdefault(
                key, {"baseline_cogs_eur": 0.0, "simulated_savings_eur": 0.0}
            )
            entry["baseline_cogs_eur"] = round(entry["baseline_cogs_eur"] + rec.cogs_eur, 2)
            entry["simulated_savings_eur"] = round(entry["simulated_savings_eur"] + savings_eur, 2)

    for bucket in (fg_summary, plant_summary, bu_summary):
        for entry in bucket.values():
            base = entry["baseline_cogs_eur"]
            entry["cogs_reduction_pct"] = (
                round((entry["simulated_savings_eur"] / base) * 100, 4) if base > 0 else 0.0
            )

    return {
        "finished_goods": fg_summary,
        "plants": plant_summary,
        "business_units": bu_summary,
    }
