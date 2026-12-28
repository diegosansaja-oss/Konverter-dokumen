"""Pembatas laju per IP dan validasi paket Office (anti zip-bomb)."""

from __future__ import annotations

import re
import threading
import time
import zipfile
from pathlib import Path

from .config import settings

WINDOW_SECONDS = 3600  # jendela pembatas laju: per jam


class RateLimiter:
    """Hitung percobaan membuat job per IP dalam jendela 1 jam terakhir.

    Disimpan di memori satu instance; entri lama dibersihkan berkala
    (paling lama tiap 5 menit) agar tidak bocor.
    """

    def __init__(self, limit_per_hour: int) -> None:
        self.limit = limit_per_hour
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        self._last_prune = 0.0

    def allow(self, ip: str, now: float | None = None) -> bool:
        """Catat satu percobaan; True bila masih di bawah batas."""
        if self.limit <= 0:
            return True
        now = time.time() if now is None else now
        cutoff = now - WINDOW_SECONDS
        with self._lock:
            if now - self._last_prune >= 300:
                self._last_prune = now
                self._hits = {
                    key: [ts for ts in stamps if ts > cutoff]
                    for key, stamps in self._hits.items()
                }
                self._hits = {k: v for k, v in self._hits.items() if v}
            stamps = [ts for ts in self._hits.get(ip, []) if ts > cutoff]
            if len(stamps) >= self.limit:
                self._hits[ip] = stamps
                return False
            stamps.append(now)
            self._hits[ip] = stamps
            return True


rate_limiter = RateLimiter(settings.rate_limit_jobs_per_hour)


def client_ip(headers, client_host: str | None) -> str:
    """IP klien; di belakang proxy Railway pakai X-Forwarded-For pertama."""
    forwarded = headers.get("x-forwarded-for", "")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return client_host or "tidak-dikenal"


# Bagian wajib di dalam paket Office Open XML, untuk menolak zip sembarangan.
REQUIRED_PARTS = {
    ".docx": "word/document.xml",
    ".pptx": "ppt/presentation.xml",
}
_DRIVE_RE = re.compile(r"^[a-zA-Z]:")


def _is_unsafe_entry(name: str) -> bool:
    if not name:
        return True
    if name.startswith(("/", "\\")) or _DRIVE_RE.match(name):
        return True
    parts = re.split(r"[/\\]", name)
    return any(part == ".." for part in parts)


def validate_office_package(path: Path, suffix: str) -> str | None:
    """Periksa isi paket Office; kembalikan pesan penolakan atau None.

    Selain bagian wajib, ini perlindungan zip-bomb: jumlah entri dan
    total ukuran tak-terkompresi dibatasi (lihat config.py), entri
    dengan path traversal/absolut, symlink, atau terenkripsi ditolak.
    Ukuran dibaca dari direktori pusat ZIP tanpa mengekstrak apa pun.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
    except zipfile.BadZipFile:
        return "File Office rusak atau bukan ZIP valid."

    if len(infos) > settings.max_zip_entries:
        return (
            f"Isi file terlalu kompleks: {len(infos)} bagian, "
            f"batasnya {settings.max_zip_entries} bagian."
        )

    total_uncompressed = 0
    names: set[str] = set()
    for info in infos:
        if _is_unsafe_entry(info.filename):
            return "Isi file mengandung jalur bagian yang tidak aman."
        # Symlink di dalam ZIP (mode Unix 0o120000) tidak wajar di dokumen.
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            return "Isi file mengandung tautan (symlink) yang tidak diizinkan."
        if info.flag_bits & 0x1:
            return "File terenkripsi/berkata sandi tidak didukung."
        total_uncompressed += info.file_size
        if total_uncompressed > settings.max_uncompressed_bytes:
            return (
                "Isi file mengembang terlalu besar saat dibuka "
                f"(melebihi {settings.max_uncompressed_mb} MB), "
                "sehingga ditolak demi keamanan server."
            )
        names.add(info.filename)

    required = REQUIRED_PARTS[suffix]
    if required not in names:
        return (
            f"Isi file tidak sesuai format {suffix} "
            f"(bagian {required} tidak ditemukan)."
        )
    return None
