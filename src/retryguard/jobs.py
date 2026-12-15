"""Background jobs for long-running experiments (LLM runs are rate limited)."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

ProgressFn = Callable[[int, int], None]


class JobManager:
    """In-process job queue with one worker, so LLM calls never run concurrently.

    Jobs live in memory and expire after ``ttl_s``. This fits a single free
    instance; a multi-instance deployment would need a shared queue (e.g. Redis).
    """

    def __init__(self, max_jobs: int = 50, ttl_s: float = 3600):
        self.max_jobs = max_jobs
        self.ttl_s = ttl_s
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="retryguard-job")

    def _prune(self) -> None:
        now = time.time()
        for job_id in [k for k, v in self._jobs.items() if now - v["created_at"] > self.ttl_s]:
            self._jobs.pop(job_id, None)

    def active_count(self) -> int:
        with self._lock:
            return sum(job["status"] in {"queued", "running"} for job in self._jobs.values())

    def submit(self, work: Callable[[ProgressFn], dict[str, Any]], total: int) -> dict[str, Any]:
        with self._lock:
            self._prune()
            if len(self._jobs) >= self.max_jobs:
                raise RuntimeError("Too many jobs are stored; try again shortly.")
            job_id = str(uuid4())
            job = {
                "job_id": job_id,
                "status": "queued",
                "created_at": time.time(),
                "progress": {"completed": 0, "total": total},
                "result": None,
                "error": None,
            }
            self._jobs[job_id] = job

        def progress(completed: int, of: int) -> None:
            with self._lock:
                job["progress"] = {"completed": completed, "total": of}

        def runner() -> None:
            with self._lock:
                job["status"] = "running"
            try:
                result = work(progress)
            except Exception as exc:  # noqa: BLE001 - surface any failure to the client
                with self._lock:
                    job["status"], job["error"] = "failed", str(exc) or exc.__class__.__name__
                return
            with self._lock:
                job["status"], job["result"] = "succeeded", result

        self._executor.submit(runner)
        return self.view(job_id)  # type: ignore[return-value]

    def view(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            return {key: value for key, value in job.items() if key != "created_at"}
