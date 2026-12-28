from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .config import settings
from .converter import convert_to_pdf
from .fixer import fix_document
from .inspector import inspect_pdf
from .store import Job

# Antrean job: hanya MAX_CONCURRENT_JOBS konversi berjalan bersamaan,
# sisanya menunggu di antrean dengan status "queued" (bukan gagal),
# agar server gratis tidak kehabisan memori oleh banyak LibreOffice.
_executor = ThreadPoolExecutor(
    max_workers=settings.max_concurrent_jobs, thread_name_prefix="job"
)


def submit_job(job: Job) -> None:
    _executor.submit(run_job, job)


def run_job(job: Job) -> None:
    """Self-correcting loop: konversi -> inspeksi -> perbaiki, maks 2 perbaikan."""
    current_source = job.source_path
    best_pdf: Path | None = None
    try:
        for iteration in range(settings.max_fix_iterations + 1):
            job.iteration = iteration
            suffix_label = "" if iteration == 0 else f" (percobaan {iteration + 1})"
            job.event(
                "converting",
                f"Mengonversi dokumen ke PDF{suffix_label}...",
                "LibreOffice headless menjalankan konversi awal."
                if iteration == 0
                else "Mengonversi ulang hasil perbaikan.",
                20 + iteration * 18,
            )
            output_dir = job.work_dir / f"iter-{iteration}"
            pdf_path = convert_to_pdf(
                current_source,
                output_dir,
                job.work_dir / f"lo-profile-{iteration}",
            )
            best_pdf = pdf_path

            job.event(
                "inspecting",
                "Memeriksa tata letak...",
                f"Mode inspeksi: {settings.inspection_mode}.",
                42 + iteration * 18,
            )
            result = inspect_pdf(pdf_path)
            job.issues = result.issues
            job.page_count = result.page_count
            job.event(
                "inspecting",
                "Pemeriksaan tata letak selesai.",
                f"Status {result.status}. {result.note} "
                f"Ditemukan {len(result.issues)} temuan.",
                55 + iteration * 15,
            )

            if result.status == "PASS":
                break
            if iteration >= settings.max_fix_iterations:
                job.event(
                    "inspecting",
                    "Batas perbaikan tercapai, memakai hasil terbaik terakhir.",
                    "PDF terakhir tetap diberikan beserta catatan temuan tersisa.",
                    90,
                )
                break

            job.event(
                "fixing",
                "Memperbaiki margin dan tata letak...",
                "Auto-Fixer memodifikasi salinan dokumen sumber, bukan file asli.",
                68 + iteration * 12,
            )
            fixed_source = job.work_dir / f"fixed-{iteration + 1}{current_source.suffix.lower()}"
            fixes = fix_document(current_source, fixed_source, result.issues, iteration + 1)
            job.fixes_applied.extend(f"Iterasi {iteration + 1}: {fix}" for fix in fixes)
            current_source = fixed_source
            job.event(
                "fixing",
                "Perbaikan selesai, memeriksa ulang...",
                "; ".join(fixes),
                78 + iteration * 8,
            )

        if best_pdf is None:
            raise RuntimeError("Konversi tidak menghasilkan PDF.")
        final_path = job.work_dir / "result.pdf"
        shutil.copyfile(best_pdf, final_path)
        job.result_path = final_path
        job.mark_finished()
        remaining = [i for i in job.issues if i.severity in {"medium", "high"}]
        if remaining:
            job.event(
                "done",
                "Selesai dengan catatan temuan tersisa.",
                f"{len(remaining)} temuan belum sepenuhnya teratasi sesudah "
                f"{settings.max_fix_iterations} kali perbaikan; PDF terbaik terakhir siap diunduh.",
                100,
            )
        else:
            job.event("done", "Selesai. Tata letak lolos pemeriksaan.", "", 100)
    except Exception as exc:
        job.error = str(exc)
        job.mark_finished()
        job.event("failed", "Konversi gagal.", str(exc), job.progress)
