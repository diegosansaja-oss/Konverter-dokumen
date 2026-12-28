from __future__ import annotations

import subprocess
from pathlib import Path

from .config import settings


class ConversionError(RuntimeError):
    pass


def convert_to_pdf(source: Path, output_dir: Path, profile_dir: Path) -> Path:
    """Konversi DOCX/PPTX ke PDF dengan LibreOffice headless.

    Profil LibreOffice terpisah per job/iterasi agar konversi paralel tidak
    saling mengunci profil pengguna yang sama.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    profile_dir.mkdir(parents=True, exist_ok=True)
    command = [
        settings.libreoffice_bin,
        f"-env:UserInstallation=file://{profile_dir.resolve()}",
        "--headless",
        "--nologo",
        "--norestore",
        "--convert-to",
        "pdf",
        "--outdir",
        str(output_dir),
        str(source),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=settings.libreoffice_timeout_seconds,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ConversionError(
            f"LibreOffice tidak ditemukan ({settings.libreoffice_bin}). "
            "Pasang LibreOffice atau jalankan backend lewat Docker."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise ConversionError(
            f"Konversi LibreOffice melebihi batas {settings.libreoffice_timeout_seconds} detik."
        ) from exc

    expected = output_dir / f"{source.stem}.pdf"
    if completed.returncode != 0 or not expected.exists() or expected.stat().st_size == 0:
        detail = (completed.stderr or completed.stdout or "").strip()[-800:]
        raise ConversionError(f"LibreOffice gagal mengonversi file. {detail}".strip())
    return expected
