from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .config import settings
from .models import HistoryEvent, Issue, JobResponse


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Job:
    id: str
    filename: str
    source_path: Path
    work_dir: Path
    status: str = "queued"
    stage_label: str = "Menunggu antrean..."
    progress: int = 5
    iteration: int = 0
    issues: list[Issue] = field(default_factory=list)
    fixes_applied: list[str] = field(default_factory=list)
    history: list[HistoryEvent] = field(default_factory=list)
    page_count: int | None = None
    result_path: Path | None = None
    error: str | None = None
    created_at: str = field(default_factory=now_iso)
    finished_at: str | None = None

    def event(self, status: str, label: str, detail: str = "", progress: int | None = None) -> None:
        self.status = status
        self.stage_label = label
        if progress is not None:
            self.progress = max(0, min(100, progress))
        self.history.append(
            HistoryEvent(time=now_iso(), status=status, label=label, detail=detail)
        )

    def to_response(self) -> JobResponse:
        return JobResponse(
            id=self.id,
            filename=self.filename,
            status=self.status,  # type: ignore[arg-type]
            stage_label=self.stage_label,
            progress=self.progress,
            iteration=self.iteration,
            max_fix_iterations=settings.max_fix_iterations,
            inspection_mode=settings.inspection_mode,
            issues=self.issues,
            fixes_applied=self.fixes_applied,
            history=self.history,
            page_count=self.page_count,
            download_url=f"/api/jobs/{self.id}/download" if self.result_path else None,
            error=self.error,
            created_at=self.created_at,
            finished_at=self.finished_at,
        )


class JobStore:
    """Penyimpanan job dalam memori; cukup untuk satu instance backend."""

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def create(self, filename: str, suffix: str) -> Job:
        job_id = uuid.uuid4().hex
        work_dir = settings.storage_dir / job_id
        work_dir.mkdir(parents=True, exist_ok=False)
        job = Job(
            id=job_id,
            filename=filename,
            source_path=work_dir / f"source{suffix}",
            work_dir=work_dir,
        )
        job.event("queued", "Menunggu antrean...", "File diterima server.", 5)
        with self._lock:
            self._jobs[job_id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)


store = JobStore()
