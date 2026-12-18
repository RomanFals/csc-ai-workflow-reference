"""Automated evaluation harness verifying cleansing, guardrails, RBAC, and async latency."""

import time

from src.api import WorkflowService
from src.permissions import PermissionDeniedError


def build_eval_dataset(n_pairs: int = 200) -> list:
    records = []
    for i in range(n_pairs):
        code = f"MAT-{i:04d}"
        records.append(
            {
                "plant_id": "PLANT_A",
                "business_unit": "BU_EVAL",
                "finished_good": f"FG-{i % 20:02d}",
                "material_code": code,
                "description": f"Industrial Component {i}",
                "currency": "EUR",
                "unit_price": 100.0,
                "annual_volume": 100,
            }
        )
        records.append(
            {
                "plant_id": "PLANT_C",
                "business_unit": "BU_EVAL",
                "finished_good": f"FG-{i % 20:02d}",
                "material_code": code,
                "description": f"Industrial Component {i}",
                "currency": "EUR",
                "unit_price": 80.0,
                "annual_volume": 100,
            }
        )
    # Inject 20 dirty records that must NEVER produce recommendations
    for j in range(20):
        records.append(
            {
                "plant_id": "PLANT_A",
                "business_unit": "BU_EVAL",
                "finished_good": "FG-BAD",
                "material_code": f"DIRTY-{j:03d}",
                "description": "Corrupted Record",
                "currency": "EUR",
                "unit_price": 0.0 if j % 2 == 0 else -10.0,
                "annual_volume": 100,
            }
        )
    return records


def main() -> None:
    dataset = build_eval_dataset(200)
    svc = WorkflowService(raw_records=dataset)

    try:
        # 1. Measure non-blocking submission latency
        t0 = time.perf_counter()
        sub = svc.submit_recommendation_job("analyst_sg_01", "PLANT_A")
        submit_ms = (time.perf_counter() - t0) * 1000

        # 2. Poll until completion
        status = None
        while True:
            status = svc.get_job_status("analyst_sg_01", sub["job_id"])
            if status["status"] in {"COMPLETED", "FAILED"}:
                break
            time.sleep(0.01)
        total_ms = (time.perf_counter() - t0) * 1000

        recs = status["result"]["recommendations"]
        dirty_leaks = [r for r in recs if r["material_code"].startswith("DIRTY")]

        # 3. Verify RBAC isolation
        rbac_blocked = False
        try:
            svc.get_job_status("unknown_actor", sub["job_id"])
        except PermissionDeniedError:
            rbac_blocked = True

        print("=== CSC AI Workflow Automated Evals ===")
        print(f"Async submit latency : {submit_ms:.2f} ms (target < 50 ms)")
        print(f"End-to-end job time  : {total_ms:.2f} ms for {len(dataset)} raw records")
        print(f"Valid recommendations: {len(recs)} / 200 expected")
        print(f"Dirty record leaks   : {len(dirty_leaks)} (must be 0)")
        print(f"RBAC fail-closed     : {rbac_blocked} (must be True)")

        assert submit_ms < 50.0, "Async job submission exceeded 50ms SLA"
        assert len(recs) == 200, f"Expected 200 valid recommendations, got {len(recs)}"
        assert len(dirty_leaks) == 0, "Dirty records leaked into recommendations"
        assert rbac_blocked is True, "RBAC check failed to block unauthorized actor"
        print("ALL EVALS PASSED.")
    finally:
        svc.job_queue.shutdown(wait=True)


if __name__ == "__main__":
    main()
