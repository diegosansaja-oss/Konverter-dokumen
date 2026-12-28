from __future__ import annotations

import shutil
import threading
import time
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
    # Waktu selesai (epoch) untuk menghitung masa retensi file job.
    finished_epoch: float | None = None

    def event(self, status: str, label: str, detail: str = "", progress: int | None = None) -> None:
        self.status = status
        self.stage_label = label
        if progress is not None:
            self.progress = max(0, min(100, progress))
        self.history.append(
            HistoryEvent(time=now_iso(), status=status, label=label, detail=detail)
        )

    def mark_finished(self) -> None:
        self.finished_at = now_iso()
        self.finished_epoch = time.time()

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
    """Penyimpanan job dalam memori; cukup untuk satu instance backend.

    File setiap job (sumber, salinan kerja, PDF hasil) dihapus otomatis
    paling lambat JOB_RETENTION_SECONDS sesudah job selesai/gagal.
    ID job yang sudah terhapus diingat sementara (tombstone) supaya API
    bisa menjawab 410 Gone, bukan 404, selama masa ingatan itu.
    """

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._expired: dict[str, float] = {}
        self._lock = threading.Lock()
        self._cleanup_thread: threading.Thread | None = None

    def create(self, filename: str, suffix: str) -> Job:
        self.cleanup_expired()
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
        self.cleanup_expired()
        with self._lock:
            return self._jobs.get(job_id)

    def is_expired(self, job_id: str) -> bool:
        self.cleanup_expired()
        with self._lock:
            return job_id in self._expired

    def discard(self, job: Job) -> None:
        """Hapus job yang gagal validasi tanpa meninggalkan file/record."""
        with self._lock:
            self._jobs.pop(job.id, None)
        shutil.rmtree(job.work_dir, ignore_errors=True)

    def cleanup_expired(self, now: float | None = None) -> int:
        """Hapus file job yang masa retensinya lewat. Kembalikan jumlahnya."""
        now = time.time() if now is None else now
        retention = settings.job_retention_seconds
        with self._lock:
            doomed = [
                job
                for job in self._jobs.values()
                if job.status in {"done", "failed"}
                and job.finished_epoch is not None
                and job.finished_epoch + retention <= now
            ]
            for job in doomed:
                del self._jobs[job.id]
                self._expired[job.id] = now
            # Tombstone tidak disimpan selamanya: cukup selama masa
            # retensi (minimal 1 jam) agar memori tidak bocor.
            tombstone_ttl = max(retention, 3600)
            self._expired = {
                job_id: ts
                for job_id, ts in self._expired.items()
                if ts + tombstone_ttl > now
            }
        for job in doomed:
            shutil.rmtree(job.work_dir, ignore_errors=True)
        return len(doomed)

    def start_cleanup_thread(self) -> None:
        """Tugas latar belakang yang membersihkan job kedaluwarsa berkala."""
        with self._lock:
            if self._cleanup_thread is not None and self._cleanup_thread.is_alive():
                return
            interval = max(1.0, min(60.0, settings.job_retention_seconds / 2))

            def _loop() -> None:
                while True:
                    time.sleep(interval)
                    try:
                        self.cleanup_expired()
                    except Exception:
                        pass  # pembersihan berikutnya akan mencoba lagi

            self._cleanup_thread = threading.Thread(
                target=_loop, name="job-cleanup", daemon=True
            )
            self._cleanup_thread.start()


store = JobStore()
