"""Cross-plant material cost-saving recommendation engine with guardrails."""

from dataclasses import dataclass, asdict
from difflib import SequenceMatcher
from typing import Dict, List, Optional

from src.cleansing import CleanMaterialRecord


MAX_VALID_SAVINGS_PCT = 0.85  # Reject >85% savings as likely unit-of-measure mismatch


@dataclass
class Recommendation:
    recommendation_id: str
    target_plant: str
    source_plant: str
    material_code: str
    finished_good: str
    current_price_eur: float
    benchmark_price_eur: float
    savings_pct: float
    estimated_annual_savings_eur: float
    material_match_pct: float
    confidence: float
    status: str = "NEW"  # NEW | UNDER_REVIEW | NOT_APPLICABLE | INCORRECT_RECOMMENDATION

    def to_dict(self) -> dict:
        return asdict(self)


def _compute_match_score(a: CleanMaterialRecord, b: CleanMaterialRecord) -> float:
    """Compute material similarity using canonical code equality and description match."""
    if a.material_code == b.material_code:
        return 1.0
    desc_ratio = SequenceMatcher(None, a.description.lower(), b.description.lower()).ratio()
    code_ratio = SequenceMatcher(None, a.material_code, b.material_code).ratio()
    return round(0.6 * code_ratio + 0.4 * desc_ratio, 4)


def generate_recommendations(
    records: List[CleanMaterialRecord],
    target_plant: str,
    min_confidence: float = 0.70,
    min_match_pct: float = 0.80,
    suppressed_keys: Optional[set] = None,
) -> List[Recommendation]:
    """Generate validated cross-plant cost-saving recommendations for a target plant."""
    target = target_plant.strip().upper()
    suppressed = suppressed_keys or set()

    target_records = [r for r in records if r.plant_id == target]
    peer_records = [r for r in records if r.plant_id != target]

    # Index peer records by material_code for O(1) exact lookup before fuzzy fallback
    peers_by_code: Dict[str, List[CleanMaterialRecord]] = {}
    for p in peer_records:
        peers_by_code.setdefault(p.material_code, []).append(p)

    recommendations: List[Recommendation] = []
    for t in target_records:
        candidates = peers_by_code.get(t.material_code, peer_records)
        best_rec: Optional[Recommendation] = None

        for p in candidates:
            if p.unit_price_eur >= t.unit_price_eur:
                continue

            match_score = _compute_match_score(t, p)
            if match_score < min_match_pct:
                continue

            savings_pct = (t.unit_price_eur - p.unit_price_eur) / t.unit_price_eur
            # Guardrail: reject extreme savings that indicate dirty UOM / pack-size mismatch
            if savings_pct > MAX_VALID_SAVINGS_PCT:
                continue

            confidence = round(min(0.99, match_score * (0.75 + 0.25 * (1.0 - savings_pct))), 4)
            if confidence < min_confidence:
                continue

            suppression_key = (target, t.material_code, p.plant_id)
            if suppression_key in suppressed:
                continue

            est_savings = round((t.unit_price_eur - p.unit_price_eur) * t.annual_volume, 2)
            rec_id = f"REC-{target}-{t.material_code}-{p.plant_id}"

            candidate_rec = Recommendation(
                recommendation_id=rec_id,
                target_plant=target,
                source_plant=p.plant_id,
                material_code=t.material_code,
                finished_good=t.finished_good,
                current_price_eur=t.unit_price_eur,
                benchmark_price_eur=p.unit_price_eur,
                savings_pct=round(savings_pct * 100, 2),
                estimated_annual_savings_eur=est_savings,
                material_match_pct=round(match_score * 100, 2),
                confidence=confidence,
            )

            if best_rec is None or (
                candidate_rec.estimated_annual_savings_eur > best_rec.estimated_annual_savings_eur
            ):
                best_rec = candidate_rec

        if best_rec is not None:
            recommendations.append(best_rec)

    recommendations.sort(key=lambda r: r.estimated_annual_savings_eur, reverse=True)
    return recommendations
