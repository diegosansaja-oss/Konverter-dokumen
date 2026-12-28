from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    storage_dir: Path = Path(os.getenv("STORAGE_DIR", "storage")).resolve()
    # Batas ukuran satu file unggahan (.docx/.pptx), dalam MB.
    max_upload_mb: int = max(1, _int_env("MAX_UPLOAD_MB", 50))
    max_fix_iterations: int = min(2, max(0, _int_env("MAX_FIX_ITERATIONS", 2)))
    # Berapa lama file job (sumber, salinan kerja, PDF hasil) disimpan
    # sesudah job selesai/gagal sebelum dihapus otomatis. Bawaan 1 jam:
    # cukup untuk mengunduh, tidak menumpuk data pengguna di server.
    job_retention_seconds: int = max(1, _int_env("JOB_RETENTION_SECONDS", 3600))
    # Pembatas laju: jumlah job baru per IP per jam. 0 = tanpa batas.
    rate_limit_jobs_per_hour: int = max(0, _int_env("RATE_LIMIT_JOBS_PER_HOUR", 10))
    # Jumlah job yang dikonversi bersamaan; sisanya antre (status queued).
    # Bawaan 2 agar server gratis tidak kehabisan memori oleh LibreOffice.
    max_concurrent_jobs: int = max(1, _int_env("MAX_CONCURRENT_JOBS", 2))
    # Perlindungan zip-bomb: total ukuran isi paket Office sesudah
    # diekstrak. Dokumen sah 50 MB hampir tidak pernah mengembang melewati
    # 300 MB (gambar/media di dalamnya sudah terkompresi), jadi batas ini
    # menolak paket yang sengaja dibuat mengembang jauh lebih besar.
    max_uncompressed_mb: int = max(1, _int_env("MAX_UNCOMPRESSED_MB", 300))
    # Jumlah entri maksimum di dalam paket Office; dokumen/slide sah
    # biasanya ratusan sampai beberapa ribu entri.
    max_zip_entries: int = max(1, _int_env("MAX_ZIP_ENTRIES", 10000))
    libreoffice_bin: str = os.getenv("LIBREOFFICE_BIN", "soffice")
    libreoffice_timeout_seconds: int = _int_env("LIBREOFFICE_TIMEOUT_SECONDS", 180)
    vision_provider: str = os.getenv("VISION_PROVIDER", "none").strip().lower()
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    vision_max_pages: int = max(1, _int_env("VISION_MAX_PAGES", 8))
    vision_timeout_seconds: int = _int_env("VISION_TIMEOUT_SECONDS", 90)
    cors_origins: tuple[str, ...] = tuple(
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000,"
            "https://konverter-dokumen-puce.vercel.app,"
            "https://konverter-dokumen.vercel.app"
        ).split(",")
        if origin.strip()
    )

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def max_uncompressed_bytes(self) -> int:
        return self.max_uncompressed_mb * 1024 * 1024

    @property
    def vision_enabled(self) -> bool:
        if self.vision_provider == "gemini":
            return bool(self.gemini_api_key)
        if self.vision_provider == "openai":
            return bool(self.openai_api_key)
        return False

    @property
    def inspection_mode(self) -> str:
        if self.vision_enabled:
            return f"vision-{self.vision_provider}+heuristik"
        return "heuristik-lokal"


settings = Settings()
settings.storage_dir.mkdir(parents=True, exist_ok=True)
