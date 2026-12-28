from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .config import settings
from .models import JobResponse
from .pipeline import submit_job
from .security import client_ip, rate_limiter, validate_office_package
from .store import store

ALLOWED_SUFFIXES = {".docx", ".pptx"}
CHUNK_BYTES = 1024 * 1024  # unggahan ditulis per 1 MB, tidak ke memori utuh
# Kelonggaran header/boundary multipart di atas batas file itu sendiri.
MULTIPART_OVERHEAD_BYTES = 1024 * 1024
ZIP_MAGIC = b"PK\x03\x04"


class GuardMiddleware:
    """Penjaga di depan endpoint unggah + header keamanan semua respons.

    Pembatas laju per IP dan penolakan Content-Length raksasa dilakukan
    sebelum badan permintaan dibaca, supaya unggahan berlebihan tidak
    sempat memenuhi disk/memori. Setiap percobaan POST /api/jobs
    dihitung, termasuk yang nanti gagal validasi.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if scope.get("method") == "POST" and scope.get("path") == "/api/jobs":
            headers = {
                key.decode("latin-1").lower(): value.decode("latin-1")
                for key, value in scope.get("headers", [])
            }
            client = scope.get("client") or (None, None)
            ip = client_ip(headers, client[0])
            if not rate_limiter.allow(ip):
                await self._reject(
                    send,
                    429,
                    "Terlalu banyak unggahan dari alamat ini. "
                    f"Batasnya {settings.rate_limit_jobs_per_hour} file per jam; "
                    "coba lagi nanti.",
                )
                return
            content_length = headers.get("content-length", "")
            if content_length.isdigit() and int(content_length) > (
                settings.max_upload_bytes + MULTIPART_OVERHEAD_BYTES
            ):
                await self._reject(
                    send,
                    413,
                    f"Ukuran file melebihi batas {settings.max_upload_mb} MB.",
                )
                return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {key.lower() for key, _ in headers}
                if b"x-content-type-options" not in present:
                    headers.append((b"x-content-type-options", b"nosniff"))
                if b"cache-control" not in present:
                    # Respons job/unduhan berisi data pengguna: jangan
                    # disimpan cache perantara maupun browser.
                    headers.append((b"cache-control", b"no-store"))
                if b"referrer-policy" not in present:
                    headers.append((b"referrer-policy", b"no-referrer"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)

    @staticmethod
    async def _reject(send, status: int, detail: str) -> None:
        body = json.dumps({"detail": detail}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


app = FastAPI(
    title="Agentic Doc Converter",
    description=(
        "Konversi DOCX/PPTX ke PDF dengan LibreOffice dan loop QA visual "
        "self-correcting (Vision LLM opsional + heuristik lokal)."
    ),
    version="1.1.0",
)
# Guard ditambah sebelum CORS agar CORS menjadi lapisan terluar dan
# respons penolakan guard tetap membawa header CORS untuk browser.
app.add_middleware(GuardMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
store.start_cleanup_thread()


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
        "job_retention_seconds": settings.job_retention_seconds,
        "rate_limit_jobs_per_hour": settings.rate_limit_jobs_per_hour,
        "max_concurrent_jobs": settings.max_concurrent_jobs,
    }


@app.post("/api/jobs", response_model=JobResponse, status_code=202)
async def create_job(file: UploadFile = File(...)) -> JobResponse:
    filename = sanitize_filename(file.filename or "")
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(400, "Hanya file .docx dan .pptx yang didukung.")

    job = store.create(filename, suffix)
    try:
        total = 0
        head = b""
        with job.source_path.open("wb") as out:
            while chunk := await file.read(CHUNK_BYTES):
                if len(head) < len(ZIP_MAGIC):
                    head = (head + chunk)[: len(ZIP_MAGIC)]
                total += len(chunk)
                if total > settings.max_upload_bytes:
                    raise HTTPException(
                        413,
                        f"Ukuran file melebihi batas {settings.max_upload_mb} MB.",
                    )
                out.write(chunk)
        if total == 0:
            raise HTTPException(400, "File kosong.")
        if head != ZIP_MAGIC:
            raise HTTPException(400, "File bukan paket Office Open XML yang valid.")
        problem = validate_office_package(job.source_path, suffix)
        if problem is not None:
            raise HTTPException(400, problem)
    except BaseException:
        # Job gagal validasi/unggah tidak meninggalkan file maupun record.
        store.discard(job)
        raise

    submit_job(job)
    return job.to_response()


def _job_or_raise(job_id: str):
    job = store.get(job_id)
    if job is not None:
        return job
    if store.is_expired(job_id):
        raise HTTPException(
            410,
            "Job sudah kedaluwarsa dan filenya telah dihapus dari server. "
            "Silakan unggah ulang dokumennya.",
        )
    raise HTTPException(404, "Job tidak ditemukan.")


@app.get("/api/jobs/{job_id}", response_model=JobResponse)
def get_job(job_id: str) -> JobResponse:
    return _job_or_raise(job_id).to_response()


@app.get("/api/jobs/{job_id}/download")
def download_job(job_id: str) -> FileResponse:
    job = _job_or_raise(job_id)
    if job.status != "done" or job.result_path is None or not job.result_path.exists():
        raise HTTPException(409, "PDF belum siap diunduh.")
    download_name = f"{Path(job.filename).stem}.pdf"
    return FileResponse(
        job.result_path,
        media_type="application/pdf",
        filename=download_name,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
