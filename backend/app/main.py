from __future__ import annotations

import re
import zipfile
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .config import settings
from .models import JobResponse
from .pipeline import run_job
from .store import store

ALLOWED_SUFFIXES = {".docx", ".pptx"}
# Bagian wajib di dalam paket Office Open XML, untuk menolak file zip sembarangan.
REQUIRED_PARTS = {
    ".docx": "word/document.xml",
    ".pptx": "ppt/presentation.xml",
}

app = FastAPI(
    title="Agentic Doc Converter",
    description=(
        "Konversi DOCX/PPTX ke PDF dengan LibreOffice dan loop QA visual "
        "self-correcting (Vision LLM opsional + heuristik lokal)."
    ),
    version="1.0.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def sanitize_filename(filename: str) -> str:
    name = Path(filename or "dokumen").name
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")
    return name or "dokumen"


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "inspection_mode": settings.inspection_mode,
        "vision_provider": settings.vision_provider,
        "vision_enabled": settings.vision_enabled,
        "max_upload_mb": settings.max_upload_mb,
        "max_fix_iterations": settings.max_fix_iterations,
    }


@app.post("/api/jobs", response_model=JobResponse, status_code=202)
async def create_job(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
) -> JobResponse:
    filename = sanitize_filename(file.filename or "")
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(400, "Hanya file .docx dan .pptx yang didukung.")

    content = await file.read()
    if not content:
        raise HTTPException(400, "File kosong.")
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            413, f"Ukuran file melebihi batas {settings.max_upload_mb} MB."
        )
    if not content.startswith(b"PK\x03\x04"):
        raise HTTPException(400, "File bukan paket Office Open XML yang valid.")

    job = store.create(filename, suffix)
    job.source_path.write_bytes(content)

    try:
        with zipfile.ZipFile(job.source_path) as archive:
            names = set(archive.namelist())
    except zipfile.BadZipFile as exc:
        raise HTTPException(400, "File Office rusak atau bukan ZIP valid.") from exc
    if REQUIRED_PARTS[suffix] not in names:
        raise HTTPException(
            400,
            f"Isi file tidak sesuai format {suffix} "
            f"(bagian {REQUIRED_PARTS[suffix]} tidak ditemukan).",
        )

    background_tasks.add_task(run_job, job)
    return job.to_response()


@app.get("/api/jobs/{job_id}", response_model=JobResponse)
def get_job(job_id: str) -> JobResponse:
    job = store.get(job_id)
    if job is None:
        raise HTTPException(404, "Job tidak ditemukan.")
    return job.to_response()


@app.get("/api/jobs/{job_id}/download")
def download_job(job_id: str) -> FileResponse:
    job = store.get(job_id)
    if job is None:
        raise HTTPException(404, "Job tidak ditemukan.")
    if job.status != "done" or job.result_path is None or not job.result_path.exists():
        raise HTTPException(409, "PDF belum siap diunduh.")
    download_name = f"{Path(job.filename).stem}.pdf"
    return FileResponse(
        job.result_path,
        media_type="application/pdf",
        filename=download_name,
    )
