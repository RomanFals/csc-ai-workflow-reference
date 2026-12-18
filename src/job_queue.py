"""Asynchronous queue-based AI job orchestrator to prevent API timeouts."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional
import threading
import uuid


@dataclass
class JobRecord:
    job_id: str
    submitted_by: str
    target_plant: str
    status: str = "PENDING"  # PENDING | RUNNING | COMPLETED | FAILED
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    completed_at: Optional[str] = None
    result: Optional[Any] = None
    error: Optional[str] = None


class AsyncJobQueue:
    """Thread-backed async job queue separating job submission from status/result polling."""

    def __init__(self, max_workers: int = 2) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers)
        self._jobs: Dict[str, JobRecord] = {}
        self._lock = threading.Lock()

    def submit(
        self,
        submitted_by: str,
        target_plant: str,
        task_fn: Callable[[], Any],
    ) -> JobRecord:
        """Enqueue a long-running AI task and return its job_id immediately."""
        job_id = str(uuid.uuid4())
        record = JobRecord(
            job_id=job_id,
            submitted_by=submitted_by,
            target_plant=target_plant,
            status="PENDING",
        )
        with self._lock:
            self._jobs[job_id] = record

        def _runner() -> None:
            with self._lock:
                record.status = "RUNNING"
            try:
                output = task_fn()
                with self._lock:
                    record.result = output
                    record.status = "COMPLETED"
                    record.completed_at = datetime.now(timezone.utc).isoformat()
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    record.error = str(exc)
                    record.status = "FAILED"
                    record.completed_at = datetime.now(timezone.utc).isoformat()

        self._executor.submit(_runner)
        return record

    def get_status(self, job_id: str) -> Optional[JobRecord]:
        """Retrieve current status and result (if completed) for a given job_id."""
        with self._lock:
            return self._jobs.get(job_id)

    def shutdown(self, wait: bool = True) -> None:
        self._executor.shutdown(wait=wait)
