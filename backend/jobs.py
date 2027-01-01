"""jobs.py — background document processing with live progress."""

import logging
import secrets
import threading
import time
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from errors import AppError

logger = logging.getLogger(__name__)

JOB_TTL_SECONDS = 3600
MAX_ACTIVE_JOBS = 20
CANCELLED_MESSAGE = "Upload cancelled because the account is being deleted."


class _JobProgress:
    """Callable progress reporter that also exposes its cancellation state."""

    def __init__(self, manager, job_id: str, cancel_event: threading.Event):
        self.manager = manager
        self.job_id = job_id
        self.cancel_event = cancel_event

    def __call__(self, stage: str, percent: int) -> None:
        if self.is_cancelled():
            raise AppError(CANCELLED_MESSAGE, 409)
        self.manager._update(self.job_id, stage=stage, percent=percent)

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()


class JobManager:
    def __init__(self, workers: int = 2):
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ingest")
        self._jobs: dict = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._revoked_owners: set[str] = set()
        self._owner_locks: dict = {}
        self._lock = threading.Lock()

    def submit(self, owner: str, filename: str, work: Callable) -> str:
        """Start work(progress) in the background."""
        self._forget_old()

        with self._lock:
            if owner in self._revoked_owners:
                raise AppError("This account is no longer active.", 410)

            active = sum(
                1 for job in self._jobs.values()
                if job["status"] in ("queued", "processing")
            )
            if active >= MAX_ACTIVE_JOBS:
                raise AppError(
                    "The server is busy processing other uploads. Please try again in a minute.",
                    503,
                    {"Retry-After": "30"},
                )

            job_id = secrets.token_urlsafe(12)
            cancel_event = threading.Event()

            self._jobs[job_id] = {
                "id": job_id,
                "owner": owner,
                "filename": filename,
                "status": "queued",
                "stage": "Waiting to start",
                "percent": 0,
                "result": None,
                "error": None,
                "status_code": None,
                "created": time.time(),
            }
            self._cancel_events[job_id] = cancel_event

            # Submit while holding the lock so account revocation cannot
            # slip between job registration and worker submission.
            try:
                self._pool.submit(self._run, job_id, work, cancel_event)
            except Exception:
                self._jobs.pop(job_id, None)
                self._cancel_events.pop(job_id, None)
                raise

        return job_id

    def _update(self, job_id: str, **fields) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.update(fields)

    def _run(self, job_id: str, work: Callable, cancel_event: threading.Event) -> None:
        try:
            if cancel_event.is_set():
                raise AppError(CANCELLED_MESSAGE, 409)

            self._update(job_id, status="processing", stage="Starting", percent=1)

            progress = _JobProgress(self, job_id, cancel_event)
            result = work(progress)

            if cancel_event.is_set():
                raise AppError(CANCELLED_MESSAGE, 409)

            self._update(job_id, status="done", stage="Done", percent=100, result=result)

        except AppError as exc:
            self._update(
                job_id,
                status="error",
                error=exc.message,
                status_code=exc.status_code,
            )
        except Exception:
            logger.exception("Background job failed")
            self._update(
                job_id,
                status="error",
                error="Processing failed unexpectedly.",
                status_code=500,
            )
        finally:
            with self._lock:
                self._cancel_events.pop(job_id, None)

    def cancel_owner(self, owner: str) -> None:
        """Revoke future jobs and signal all active uploads for this owner."""
        with self._lock:
            self._revoked_owners.add(owner)

            for job_id, job in self._jobs.items():
                if (
                    job["owner"] == owner
                    and job["status"] in ("queued", "processing")
                ):
                    event = self._cancel_events.get(job_id)
                    if event is not None:
                        event.set()

    def owner_is_revoked(self, owner: str) -> bool:
        """Return whether this owner has been permanently revoked in this process."""
        with self._lock:
            return owner in self._revoked_owners

    def _owner_lock(self, owner: str):
        with self._lock:
            return self._owner_locks.setdefault(owner, threading.Lock())

    @contextmanager
    def owner_operation(self, owner: str):
        """Serialize an account operation against deletion."""
        lock = self._owner_lock(owner)
        with lock:
            if self.owner_is_revoked(owner):
                raise AppError("This account is no longer active.", 410)
            yield

    @contextmanager
    def owner_deletion(self, owner: str):
        """Wait for active operations, revoke the owner, then perform cleanup."""
        lock = self._owner_lock(owner)
        with lock:
            self.cancel_owner(owner)
            yield

    def get(self, job_id: str, owner: str) -> dict | None:
        """A job is visible only to the owner who created it."""
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job["owner"] != owner:
                return None
            return {k: v for k, v in job.items() if k not in ("owner", "created")}

    def _forget_old(self) -> None:
        cutoff = time.time() - JOB_TTL_SECONDS
        with self._lock:
            old_ids = [
                job_id
                for job_id, job in self._jobs.items()
                if job["created"] < cutoff and job["status"] in ("done", "error")
            ]
            for job_id in old_ids:
                self._jobs.pop(job_id, None)
                self._cancel_events.pop(job_id, None)
