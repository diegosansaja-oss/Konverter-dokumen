from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import httpx

from .config import settings
from .models import InspectionResult, Issue

EDGE_TOLERANCE_PT = 10.0
OUTSIDE_TOLERANCE_PT = 2.0

VISION_PROMPT = """Anda adalah agen QA visual untuk hasil konversi dokumen ke PDF.
Periksa gambar halaman/slide yang diberikan. Cari cacat tata letak:
- teks menumpuk atau saling menutupi;
- teks/tabel terpotong margin atau keluar halaman;
- halaman kosong yang tidak disengaja;
- elemen keluar dari batas slide;
- gambar menutupi teks penting.

Jawab HANYA JSON valid tanpa markdown, dengan skema persis:
{"status":"PASS"|"NEEDS_FIX","issues":[{"page":1,"type":"text_overlap|table_overflow|blank_page|element_out_of_bounds|image_overlap|other","severity":"low|medium|high","description":"...","suggested_fix":"..."}]}
Nomor page mengikuti nomor halaman yang disebut sebelum tiap gambar.
Jika tidak ada cacat berarti, status PASS dan issues kosong.
Jangan mengarang masalah pada halaman yang normal."""


def _issue(page: int, type_: str, severity: str, description: str, fix: str) -> Issue:
    return Issue(
        page=page,
        type=type_,  # type: ignore[arg-type]
        severity=severity,  # type: ignore[arg-type]
        description=description,
        suggested_fix=fix,
        source="heuristic",
    )


def inspect_heuristic(pdf_path: Path) -> tuple[list[Issue], int]:
    """Inspeksi lokal tanpa API key memakai geometri teks/gambar PyMuPDF."""
    issues: list[Issue] = []
    with fitz.open(pdf_path) as document:
        page_count = document.page_count
        for index, page in enumerate(document, start=1):
            rect = page.rect
            blocks = page.get_text("blocks")
            text_blocks = [b for b in blocks if len(b) >= 5 and str(b[4]).strip()]
            images = page.get_images(full=True)
            drawings = page.get_drawings()

            if not text_blocks and not images and len(drawings) < 3:
                issues.append(
                    _issue(
                        index,
                        "blank_page",
                        "medium",
                        "Halaman tampak kosong (tidak ada teks atau gambar terbaca).",
                        "Periksa jeda halaman/slide kosong pada dokumen sumber.",
                    )
                )
                continue

            for block in text_blocks:
                x0, y0, x1, y1 = (float(block[0]), float(block[1]), float(block[2]), float(block[3]))
                if (
                    x0 < rect.x0 - OUTSIDE_TOLERANCE_PT
                    or y0 < rect.y0 - OUTSIDE_TOLERANCE_PT
                    or x1 > rect.x1 + OUTSIDE_TOLERANCE_PT
                    or y1 > rect.y1 + OUTSIDE_TOLERANCE_PT
                ):
                    issues.append(
                        _issue(
                            index,
                            "text_out_of_bounds",
                            "high",
                            "Blok teks keluar dari batas halaman/slide sehingga berisiko terpotong.",
                            "Perkecil font atau geser/perkecil kotak teks agar muat.",
                        )
                    )
                    break
                if (
                    x0 < rect.x0 + EDGE_TOLERANCE_PT
                    or x1 > rect.x1 - EDGE_TOLERANCE_PT
                    or y1 > rect.y1 - EDGE_TOLERANCE_PT
                ):
                    issues.append(
                        _issue(
                            index,
                            "text_near_edge",
                            "medium",
                            "Teks sangat dekat dengan tepi halaman/slide dan berisiko terpotong.",
                            "Sesuaikan margin, perkecil font, atau geser elemen ke dalam.",
                        )
                    )
                    break

            for image in images:
                for image_rect in page.get_image_rects(image[0]):
                    if (
                        image_rect.x0 < rect.x0 - OUTSIDE_TOLERANCE_PT
                        or image_rect.y0 < rect.y0 - OUTSIDE_TOLERANCE_PT
                        or image_rect.x1 > rect.x1 + OUTSIDE_TOLERANCE_PT
                        or image_rect.y1 > rect.y1 + OUTSIDE_TOLERANCE_PT
                    ):
                        issues.append(
                            _issue(
                                index,
                                "image_out_of_bounds",
                                "high",
                                "Gambar keluar dari batas halaman/slide.",
                                "Perkecil atau geser gambar agar seluruhnya di dalam batas.",
                            )
                        )
                        break
    return issues, page_count


def _render_pages(pdf_path: Path, max_pages: int) -> list[tuple[int, str]]:
    rendered: list[tuple[int, str]] = []
    with fitz.open(pdf_path) as document:
        for index in range(min(document.page_count, max_pages)):
            page = document[index]
            pixmap = page.get_pixmap(matrix=fitz.Matrix(1.4, 1.4), alpha=False)
            rendered.append((index + 1, base64.b64encode(pixmap.tobytes("png")).decode()))
    return rendered


def parse_vision_json(text: str) -> list[Issue]:
    """Parse JSON vision secara defensif, toleran code fence dan teks pengantar."""
    cleaned = re.sub(r"```(?:json)?|```", "", text).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return []
    try:
        payload: Any = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return []
    issues: list[Issue] = []
    for raw in payload.get("issues", []) if isinstance(payload, dict) else []:
        if not isinstance(raw, dict):
            continue
        severity = str(raw.get("severity", "medium")).lower()
        if severity not in {"low", "medium", "high"}:
            severity = "medium"
        try:
            page = max(1, int(raw.get("page", 1)))
        except (TypeError, ValueError):
            page = 1
        issues.append(
            Issue(
                page=page,
                type=str(raw.get("type", "other")),
                severity=severity,  # type: ignore[arg-type]
                description=str(raw.get("description", "Cacat visual terdeteksi.")),
                suggested_fix=str(raw.get("suggested_fix", "")),
                source="vision",
            )
        )
    return issues


def _inspect_gemini(pages: list[tuple[int, str]]) -> list[Issue]:
    parts: list[dict[str, Any]] = [{"text": VISION_PROMPT}]
    for page_number, image_b64 in pages:
        parts.append({"text": f"Halaman {page_number}:"})
        parts.append({"inline_data": {"mime_type": "image/png", "data": image_b64}})
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.gemini_model}:generateContent"
    )
    response = httpx.post(
        url,
        params={"key": settings.gemini_api_key},
        json={
            "contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        },
        timeout=settings.vision_timeout_seconds,
    )
    response.raise_for_status()
    payload = response.json()
    text = payload["candidates"][0]["content"]["parts"][0]["text"]
    return parse_vision_json(text)


def _inspect_openai(pages: list[tuple[int, str]]) -> list[Issue]:
    content: list[dict[str, Any]] = [{"type": "text", "text": VISION_PROMPT}]
    for page_number, image_b64 in pages:
        content.append({"type": "text", "text": f"Halaman {page_number}:"})
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{image_b64}", "detail": "low"},
            }
        )
    response = httpx.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {settings.openai_api_key}"},
        json={
            "model": settings.openai_model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": content}],
        },
        timeout=settings.vision_timeout_seconds,
    )
    response.raise_for_status()
    text = response.json()["choices"][0]["message"]["content"]
    return parse_vision_json(text)


def inspect_pdf(pdf_path: Path) -> InspectionResult:
    heuristic_issues, page_count = inspect_heuristic(pdf_path)
    issues = list(heuristic_issues)
    note = "Inspeksi heuristik lokal PyMuPDF (tanpa Vision LLM)."

    if settings.vision_enabled:
        try:
            pages = _render_pages(pdf_path, settings.vision_max_pages)
            if settings.vision_provider == "gemini":
                vision_issues = _inspect_gemini(pages)
            else:
                vision_issues = _inspect_openai(pages)
            seen = {(issue.page, issue.type) for issue in issues}
            for issue in vision_issues:
                if (issue.page, issue.type) not in seen:
                    issues.append(issue)
                    seen.add((issue.page, issue.type))
            checked = min(page_count, settings.vision_max_pages)
            note = (
                f"Inspeksi Vision LLM ({settings.vision_provider}) pada {checked} "
                f"dari {page_count} halaman + heuristik lokal."
            )
        except Exception as exc:  # Vision gagal tidak boleh menggagalkan konversi.
            note = (
                "Vision LLM gagal dihubungi, hasil memakai heuristik lokal saja. "
                f"Detail: {type(exc).__name__}."
            )

    blocking = [issue for issue in issues if issue.severity in {"medium", "high"}]
    return InspectionResult(
        status="NEEDS_FIX" if blocking else "PASS",
        issues=issues,
        mode=settings.inspection_mode,
        page_count=page_count,
        note=note,
    )
