"""Lightweight zero-dependency HTTP API exposing async AI jobs, feedback, and simulation."""

from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

from src.cleansing import cleanse_material_records
from src.job_queue import AsyncJobQueue
from src.permissions import PermissionDeniedError, enforce_plant_access, resolve_user
from src.recommender import generate_recommendations
from src.simulator import simulate_price_reductions


SAMPLE_RAW_ERP_DATA: List[dict] = [
    {
        "plant_id": "PLANT_A",
        "business_unit": "POWER_SYS",
        "finished_good": "FG-1001",
        "material_code": "S1A-93636",
        "description": "Double Coat Copper Contact Tip",
        "currency": "USD",
        "unit_price": 12.50,
        "annual_volume": 20000,
    },
    {
        "plant_id": "PLANT_C",
        "business_unit": "POWER_SYS",
        "finished_good": "FG-2001",
        "material_code": "S1A93636",
        "description": "Double Coat Copper Contact Tip",
        "currency": "EUR",
        "unit_price": 8.10,
        "annual_volume": 30000,
    },
    {
        "plant_id": "PLANT_A",
        "business_unit": "POWER_SYS",
        "finished_good": "FG-1002",
        "material_code": "BAD-0001",
        "description": "Corrupted Negative Price Record",
        "currency": "EUR",
        "unit_price": -5.0,
        "annual_volume": 1000,
    },
    {
        "plant_id": "PLANT_A",
        "business_unit": "POWER_SYS",
        "finished_good": "FG-1001",
        "material_code": "M-88120",
        "description": "Precision Copper Busbar 12mm",
        "currency": "EUR",
        "unit_price": 18.40,
        "annual_volume": 15000,
    },
    {
        "plant_id": "PLANT_C",
        "business_unit": "POWER_SYS",
        "finished_good": "FG-2002",
        "material_code": "M88120",
        "description": "Precision Copper Busbar 12mm",
        "currency": "EUR",
        "unit_price": 13.80,
        "annual_volume": 12000,
    },
    {
        "plant_id": "PLANT_A",
        "business_unit": "IND_AUTO",
        "finished_good": "FG-1003",
        "material_code": "C-44019",
        "description": "High-Temp Polyamide Housing",
        "currency": "SGD",
        "unit_price": 6.20,
        "annual_volume": 40000,
    },
    {
        "plant_id": "PLANT_D",
        "business_unit": "IND_AUTO",
        "finished_good": "FG-3001",
        "material_code": "C44019",
        "description": "High-Temp Polyamide Housing",
        "currency": "EUR",
        "unit_price": 3.15,
        "annual_volume": 25000,
    },
]


class WorkflowService:
    """In-memory application service wiring cleansing, RBAC, async queue, and feedback."""

    def __init__(self, raw_records: List[dict] = SAMPLE_RAW_ERP_DATA) -> None:
        self.raw_records = raw_records
        self.job_queue = AsyncJobQueue(max_workers=2)
        self.suppressed_recommendations: Set[Tuple[str, str, str]] = set()
        self.feedback_log: List[dict] = []

    def submit_recommendation_job(
        self, user_id: str, target_plant: str, min_confidence: float = 0.70
    ) -> dict:
        user = resolve_user(user_id)
        enforce_plant_access(user, target_plant)

        def _run_pipeline() -> dict:
            clean_records, report = cleanse_material_records(self.raw_records)
            recs = generate_recommendations(
                clean_records,
                target_plant=target_plant,
                min_confidence=min_confidence,
                suppressed_keys=set(self.suppressed_recommendations),
            )
            return {
                "cleansing_report": asdict(report),
                "recommendations": [r.to_dict() for r in recs],
            }

        job = self.job_queue.submit(
            submitted_by=user.user_id,
            target_plant=target_plant.strip().upper(),
            task_fn=_run_pipeline,
        )
        return {"job_id": job.job_id, "status": job.status, "created_at": job.created_at}

    def get_job_status(self, user_id: str, job_id: str) -> Optional[dict]:
        user = resolve_user(user_id)
        job = self.job_queue.get_status(job_id)
        if job is None:
            return None
        enforce_plant_access(user, job.target_plant)
        return asdict(job)

    def submit_feedback(
        self, user_id: str, target_plant: str, material_code: str, source_plant: str, decision: str
    ) -> dict:
        user = resolve_user(user_id)
        enforce_plant_access(user, target_plant)
        normalized_decision = decision.strip().upper()
        if normalized_decision in {"NOT_APPLICABLE", "INCORRECT_RECOMMENDATION"}:
            self.suppressed_recommendations.add(
                (target_plant.strip().upper(), material_code.strip().upper(), source_plant.strip().upper())
            )
        entry = {
            "user_id": user.user_id,
            "target_plant": target_plant.strip().upper(),
            "material_code": material_code.strip().upper(),
            "source_plant": source_plant.strip().upper(),
            "decision": normalized_decision,
        }
        self.feedback_log.append(entry)
        return entry

    def run_simulation(self, user_id: str, target_plant: str, reductions_pct: Dict[str, float]) -> dict:
        user = resolve_user(user_id)
        enforce_plant_access(user, target_plant)
        clean_records, _ = cleanse_material_records(self.raw_records)
        scoped = [r for r in clean_records if r.plant_id == target_plant.strip().upper()]
        return simulate_price_reductions(scoped, reductions_pct)

    def get_plant_summary(self, user_id: str, target_plant: str) -> dict:
        user = resolve_user(user_id)
        enforce_plant_access(user, target_plant)
        clean_records, report = cleanse_material_records(self.raw_records)
        scoped = [r for r in clean_records if r.plant_id == target_plant.strip().upper()]
        total_cogs = round(sum(r.cogs_eur for r in scoped), 2)
        return {
            "plant_id": target_plant.strip().upper(),
            "total_cogs_eur": total_cogs,
            "material_count": len(scoped),
            "cleansing_report": asdict(report),
            "materials": [asdict(r) for r in scoped],
        }


def make_handler(service: WorkflowService):
    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, status_code: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_POST(self) -> None:  # noqa: N802
            user_id = self.headers.get("X-User-Id", "")
            path = urlparse(self.path).path
            try:
                body = self._read_json()
                if path == "/jobs/recommendations":
                    res = service.submit_recommendation_job(
                        user_id=user_id,
                        target_plant=body["target_plant"],
                        min_confidence=float(body.get("min_confidence", 0.70)),
                    )
                    self._send_json(202, res)
                elif path == "/simulate":
                    res = service.run_simulation(
                        user_id=user_id,
                        target_plant=body["target_plant"],
                        reductions_pct=body.get("reductions_pct", {}),
                    )
                    self._send_json(200, res)
                elif path == "/recommendations/feedback":
                    res = service.submit_feedback(
                        user_id=user_id,
                        target_plant=body["target_plant"],
                        material_code=body["material_code"],
                        source_plant=body["source_plant"],
                        decision=body["decision"],
                    )
                    self._send_json(200, res)
                else:
                    self._send_json(404, {"error": "Not found"})
            except PermissionDeniedError as exc:
                self._send_json(403, {"error": str(exc)})
            except (KeyError, ValueError, json.JSONDecodeError) as exc:
                self._send_json(400, {"error": str(exc)})

        def do_GET(self) -> None:  # noqa: N802
            user_id = self.headers.get("X-User-Id", "")
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                if path in {"/", "/index.html"}:
                    html_file = Path(__file__).resolve().parent.parent / "web" / "index.html"
                    content = html_file.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(content)))
                    self.end_headers()
                    self.wfile.write(content)
                elif path.startswith("/summary/"):
                    plant_id = path.split("/summary/", 1)[1]
                    res = service.get_plant_summary(user_id=user_id, target_plant=plant_id)
                    self._send_json(200, res)
                elif path.startswith("/jobs/"):
                    job_id = path.split("/jobs/", 1)[1]
                    res = service.get_job_status(user_id=user_id, job_id=job_id)
                    if res is None:
                        self._send_json(404, {"error": "Job not found"})
                    else:
                        self._send_json(200, res)
                else:
                    self._send_json(404, {"error": "Not found"})
            except PermissionDeniedError as exc:
                self._send_json(403, {"error": str(exc)})

    return Handler


if __name__ == "__main__":
    svc = WorkflowService()
    server = ThreadingHTTPServer(("127.0.0.1", 8000), make_handler(svc))
    print("CSC AI Workflow Reference API listening on http://127.0.0.1:8000")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        svc.job_queue.shutdown(wait=True)
        server.server_close()
