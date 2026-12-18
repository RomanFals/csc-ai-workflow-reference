"""Unit and integration tests for cleansing, RBAC, async jobs, guardrails, and simulation."""

import time
import unittest

from src.api import WorkflowService
from src.cleansing import cleanse_material_records
from src.permissions import PermissionDeniedError


DIRTY_DATASET = [
    # Valid target record (USD -> EUR = 10.0 * 0.92 = 9.20 EUR)
    {
        "plant_id": "PLANT_A",
        "business_unit": "BU_1",
        "finished_good": "FG_100",
        "material_code": "MAT-001",
        "description": "Copper Busbar 10mm",
        "currency": "USD",
        "unit_price": 10.0,
        "annual_volume": 1000,
    },
    # Valid lower-cost peer plant record (6.0 EUR) -> valid recommendation
    {
        "plant_id": "PLANT_C",
        "business_unit": "BU_1",
        "finished_good": "FG_200",
        "material_code": "MAT001",
        "description": "Copper Busbar 10mm",
        "currency": "EUR",
        "unit_price": 6.0,
        "annual_volume": 2000,
    },
    # Dirty record: negative price -> must be rejected by cleansing
    {
        "plant_id": "PLANT_A",
        "business_unit": "BU_1",
        "finished_good": "FG_100",
        "material_code": "MAT-BAD-NEG",
        "description": "Corrupted Negative Price",
        "currency": "EUR",
        "unit_price": -3.5,
        "annual_volume": 500,
    },
    # Dirty record: extreme outlier (>50k EUR/unit) -> must be rejected
    {
        "plant_id": "PLANT_A",
        "business_unit": "BU_1",
        "finished_good": "FG_100",
        "material_code": "MAT-OUTLIER",
        "description": "UOM Error 1000x",
        "currency": "EUR",
        "unit_price": 99000.0,
        "annual_volume": 10,
    },
    # Dirty record: duplicate (PLANT_A, FG_100, MAT001) -> must be deduplicated
    {
        "plant_id": "PLANT_A",
        "business_unit": "BU_1",
        "finished_good": "FG_100",
        "material_code": "MAT-001",
        "description": "Copper Busbar 10mm",
        "currency": "USD",
        "unit_price": 10.0,
        "annual_volume": 1000,
    },
]


class TestCSCWorkflow(unittest.TestCase):
    def setUp(self) -> None:
        self.service = WorkflowService(raw_records=DIRTY_DATASET)

    def tearDown(self) -> None:
        self.service.job_queue.shutdown(wait=True)

    def test_cleansing_quarantines_dirty_records(self) -> None:
        clean, report = cleanse_material_records(DIRTY_DATASET)
        self.assertEqual(report.total_raw, 5)
        self.assertEqual(report.accepted, 2)
        self.assertEqual(report.rejected, 3)
        self.assertEqual(report.rejection_reasons["non_positive_price_or_volume"], 1)
        self.assertEqual(report.rejection_reasons["price_outlier_exceeds_guardrail"], 1)
        self.assertEqual(report.rejection_reasons["duplicate_plant_fg_material"], 1)
        self.assertEqual(len(clean), 2)

    def test_rbac_blocks_unauthorized_plant_access(self) -> None:
        with self.assertRaises(PermissionDeniedError):
            self.service.submit_recommendation_job("analyst_sg_01", "PLANT_C")

        with self.assertRaises(PermissionDeniedError):
            self.service.submit_recommendation_job("unknown_user", "PLANT_A")

    def test_async_job_lifecycle_and_feedback_suppression(self) -> None:
        submission = self.service.submit_recommendation_job("analyst_sg_01", "PLANT_A")
        job_id = submission["job_id"]

        # Poll until completed
        status = None
        for _ in range(30):
            status = self.service.get_job_status("analyst_sg_01", job_id)
            if status and status["status"] == "COMPLETED":
                break
            time.sleep(0.02)

        self.assertIsNotNone(status)
        self.assertEqual(status["status"], "COMPLETED")
        recs = status["result"]["recommendations"]
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["material_code"], "MAT001")
        self.assertEqual(recs[0]["source_plant"], "PLANT_C")
        self.assertAlmostEqual(recs[0]["estimated_annual_savings_eur"], 3200.0, places=2)

        # Submit human-in-the-loop feedback marking it Not Applicable
        self.service.submit_feedback(
            user_id="analyst_sg_01",
            target_plant="PLANT_A",
            material_code="MAT001",
            source_plant="PLANT_C",
            decision="NOT_APPLICABLE",
        )

        # Re-run job and verify the suppressed recommendation does not reappear
        submission2 = self.service.submit_recommendation_job("analyst_sg_01", "PLANT_A")
        for _ in range(30):
            status2 = self.service.get_job_status("analyst_sg_01", submission2["job_id"])
            if status2 and status2["status"] == "COMPLETED":
                break
            time.sleep(0.02)
        self.assertEqual(len(status2["result"]["recommendations"]), 0)

    def test_what_if_simulation_rollup(self) -> None:
        sim = self.service.run_simulation(
            user_id="analyst_sg_01",
            target_plant="PLANT_A",
            reductions_pct={"MAT001": 10.0},
        )
        # Baseline COGS = 9.20 EUR * 1000 = 9200.0 EUR; 10% reduction = 920.0 EUR
        self.assertEqual(sim["plants"]["PLANT_A"]["baseline_cogs_eur"], 9200.0)
        self.assertEqual(sim["plants"]["PLANT_A"]["simulated_savings_eur"], 920.0)
        self.assertEqual(sim["finished_goods"]["FG_100"]["simulated_savings_eur"], 920.0)


if __name__ == "__main__":
    unittest.main()
