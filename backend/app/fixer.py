from __future__ import annotations

import shutil
from pathlib import Path

from docx import Document
from docx.shared import Cm, Pt
from pptx import Presentation
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.util import Inches, Pt as PptxPt

from .models import Issue


def _scale_for_iteration(iteration: int) -> float:
    """Iterasi 1 lembut, iterasi 2 lebih tegas."""
    return 0.92 if iteration <= 1 else 0.84


def fix_docx(source: Path, destination: Path, issues: list[Issue], iteration: int) -> list[str]:
    shutil.copyfile(source, destination)
    document = Document(str(destination))
    applied: list[str] = []
    scale = _scale_for_iteration(iteration)
    target_margin_cm = 1.27 if iteration <= 1 else 1.0

    available_widths = []
    for section in document.sections:
        changed = False
        for attr in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
            current = getattr(section, attr)
            if current is None or current.cm > target_margin_cm:
                setattr(section, attr, Cm(target_margin_cm))
                changed = True
        available = section.page_width - section.left_margin - section.right_margin
        available_widths.append(available)
        if changed:
            applied.append(f"Margin halaman disesuaikan menjadi {target_margin_cm} cm")
    available_width = min(available_widths) if available_widths else Cm(17)

    font_changed = 0
    paragraphs = list(document.paragraphs)
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                paragraphs.extend(cell.paragraphs)
    for paragraph in paragraphs:
        for run in paragraph.runs:
            if run.font.size is not None and run.font.size.pt > 10:
                new_size = max(9.0, run.font.size.pt * scale)
                if new_size < run.font.size.pt:
                    run.font.size = Pt(new_size)
                    font_changed += 1
    if font_changed:
        applied.append(f"Ukuran font {font_changed} run diperkecil (faktor {scale})")

    for table in document.tables:
        table.autofit = True
        if not table.columns:
            continue
        widths = []
        for column in table.columns:
            width = column.width
            widths.append(width if width is not None and width > 0 else available_width / len(table.columns))
        total = sum(widths)
        if total > available_width:
            ratio = available_width / total
            for column, width in zip(table.columns, widths):
                column.width = int(width * ratio)
            for row in table.rows:
                for cell, width in zip(row.cells, widths):
                    cell.width = int(width * ratio)
            applied.append("Lebar kolom tabel diskalakan proporsional agar muat halaman")
        else:
            applied.append("Tabel diatur autofit")

    image_changed = 0
    for shape in document.inline_shapes:
        if shape.width > available_width:
            ratio = available_width / shape.width
            shape.width = int(shape.width * ratio)
            shape.height = int(shape.height * ratio)
            image_changed += 1
    if image_changed:
        applied.append(f"{image_changed} gambar diperkecil agar muat lebar halaman")

    document.save(str(destination))
    return applied or ["Tidak ada perubahan DOCX yang aman diterapkan"]


def _iter_shapes(shapes):
    for shape in shapes:
        yield shape
        if hasattr(shape, "shapes"):
            try:
                yield from _iter_shapes(shape.shapes)
            except Exception:
                pass


def fix_pptx(source: Path, destination: Path, issues: list[Issue], iteration: int) -> list[str]:
    shutil.copyfile(source, destination)
    presentation = Presentation(str(destination))
    applied: list[str] = []
    scale = _scale_for_iteration(iteration)
    slide_width = presentation.slide_width
    slide_height = presentation.slide_height
    margin = Inches(0.12)
    moved = resized = font_changed = 0

    for slide in presentation.slides:
        for shape in _iter_shapes(slide.shapes):
            try:
                left, top = int(shape.left or 0), int(shape.top or 0)
                width, height = int(shape.width or 0), int(shape.height or 0)
            except Exception:
                continue
            if width <= 0 or height <= 0:
                continue

            max_width = slide_width - 2 * margin
            max_height = slide_height - 2 * margin
            if width > max_width or height > max_height:
                ratio = min(max_width / width, max_height / height)
                width, height = int(width * ratio), int(height * ratio)
                resized += 1
            new_left = min(max(left, margin), max(margin, slide_width - margin - width))
            new_top = min(max(top, margin), max(margin, slide_height - margin - height))
            if (new_left, new_top) != (left, top):
                moved += 1
            try:
                shape.left, shape.top, shape.width, shape.height = new_left, new_top, width, height
            except Exception:
                pass

            if getattr(shape, "has_text_frame", False):
                text_frame = shape.text_frame
                text_frame.word_wrap = True
                try:
                    text_frame.auto_size = MSO_AUTO_SIZE.NONE
                except Exception:
                    pass
                for paragraph in text_frame.paragraphs:
                    for run in paragraph.runs:
                        if run.font.size is not None and run.font.size.pt > 12:
                            new_size = max(10.0, run.font.size.pt * scale)
                            if new_size < run.font.size.pt:
                                run.font.size = PptxPt(new_size)
                                font_changed += 1
            if getattr(shape, "has_table", False):
                table = shape.table
                total = sum(column.width for column in table.columns)
                if total > max_width:
                    ratio = max_width / total
                    for column in table.columns:
                        column.width = int(column.width * ratio)
                    applied.append("Lebar kolom tabel slide diskalakan agar muat")

    if moved:
        applied.append(f"{moved} elemen digeser kembali ke dalam batas slide")
    if resized:
        applied.append(f"{resized} elemen diperkecil agar muat slide")
    if font_changed:
        applied.append(f"Ukuran font {font_changed} run slide diperkecil (faktor {scale})")

    presentation.save(str(destination))
    return applied or ["Tidak ada perubahan PPTX yang aman diterapkan"]


def fix_document(source: Path, destination: Path, issues: list[Issue], iteration: int) -> list[str]:
    suffix = source.suffix.lower()
    if suffix == ".docx":
        return fix_docx(source, destination, issues, iteration)
    if suffix == ".pptx":
        return fix_pptx(source, destination, issues, iteration)
    raise ValueError(f"Format tidak didukung untuk perbaikan: {suffix}")
