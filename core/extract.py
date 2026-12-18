"""Извлечение текста из документов для агента.

``workspace.read_text`` декодирует байты как текст. Для pdf/docx/xlsx/pptx это
бессмыслица: там zip-контейнеры и сжатые потоки. Модуль достаёт из них плоский
текст, чтобы модель видела содержимое, а не мусор.

Зависимости опциональны: нет библиотеки — вернём None и caller откатится на
обычное чтение байтов.
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Optional

MAX_CHARS = 120_000
MAX_PDF_PAGES = 120
MAX_SHEETS = 40
MAX_SLIDES = 60

DOC_EXT = {".pdf", ".docx", ".xlsx", ".pptx"}


def _clip(text: str) -> str:
    text = (text or "").strip()
    if len(text) > MAX_CHARS:
        return text[:MAX_CHARS] + "\n[... обрезано по лимиту ...]"
    return text


def _tidy(text: str) -> str:
    lines: list[str] = []
    blank = 0
    for raw in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.rstrip()
        if not line:
            blank += 1
            if blank > 2:
                continue
        else:
            blank = 0
        lines.append(line)
    return "\n".join(lines).strip()


def pdf_text(data: bytes) -> Optional[str]:
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    try:
        reader = PdfReader(io.BytesIO(data))
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:  # noqa: BLE001
                pass
        chunks: list[str] = []
        for index, page in enumerate(reader.pages):
            if index >= MAX_PDF_PAGES:
                chunks.append(f"[... остальные страницы пропущены: {len(reader.pages)} всего ...]")
                break
            try:
                chunks.append(f"[стр. {index + 1}]\n{page.extract_text() or ''}")
            except Exception:  # noqa: BLE001
                continue
        text = _tidy("\n\n".join(chunks))
        return text or None
    except Exception:  # noqa: BLE001
        return None


def docx_text(data: bytes) -> Optional[str]:
    try:
        from docx import Document
    except ImportError:
        return None
    try:
        doc = Document(io.BytesIO(data))
        chunks: list[str] = []
        for para in doc.paragraphs:
            line = para.text.strip()
            if not line:
                continue
            style = (para.style.name or "").lower() if para.style else ""
            chunks.append(f"\n## {line}" if style.startswith("heading") else line)
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    chunks.append(" | ".join(cells))
        text = _tidy("\n".join(chunks))
        return text or None
    except Exception:  # noqa: BLE001
        return None


def xlsx_text(data: bytes) -> Optional[str]:
    try:
        from openpyxl import load_workbook
    except ImportError:
        return None
    try:
        wb = load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        chunks: list[str] = []
        for name in wb.sheetnames[:MAX_SHEETS]:
            sheet = wb[name]
            chunks.append(f"[лист: {name}]")
            rows = 0
            for row in sheet.iter_rows(values_only=True):
                cells = ["" if v is None else str(v) for v in row]
                if not any(c.strip() for c in cells):
                    continue
                chunks.append(" | ".join(cells).rstrip(" |"))
                rows += 1
                if rows >= 400:
                    chunks.append("[... лист обрезан ...]")
                    break
        try:
            wb.close()
        except Exception:  # noqa: BLE001
            pass
        text = _tidy("\n".join(chunks))
        return text or None
    except Exception:  # noqa: BLE001
        return None


def pptx_text(data: bytes) -> Optional[str]:
    try:
        from pptx import Presentation
    except ImportError:
        return None
    try:
        prs = Presentation(io.BytesIO(data))
        chunks: list[str] = []
        for index, slide in enumerate(prs.slides):
            if index >= MAX_SLIDES:
                chunks.append("[... остальные слайды пропущены ...]")
                break
            chunks.append(f"[слайд {index + 1}]")
            for shape in slide.shapes:
                if getattr(shape, "has_text_frame", False):
                    for para in shape.text_frame.paragraphs:
                        line = "".join(r.text for r in para.runs).strip()
                        if line:
                            chunks.append(line)
                if getattr(shape, "has_table", False):
                    for row in shape.table.rows:
                        cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                        if any(cells):
                            chunks.append(" | ".join(cells))
        text = _tidy("\n".join(chunks))
        return text or None
    except Exception:  # noqa: BLE001
        return None


def zip_listing(data: bytes) -> Optional[str]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = [f"{i.filename} ({i.file_size} Б)" for i in zf.infolist()][:400]
        if not names:
            return None
        return _clip("[архив]\n" + "\n".join(names))
    except Exception:  # noqa: BLE001
        return None


def extract(name: str, data: bytes) -> Optional[str]:
    """Текст документа по имени файла, либо None, если не умеем."""
    ext = Path(name).suffix.lower()
    text: Optional[str] = None
    if ext == ".pdf":
        text = pdf_text(data)
    elif ext == ".docx":
        text = docx_text(data)
    elif ext == ".xlsx":
        text = xlsx_text(data)
    elif ext == ".pptx":
        text = pptx_text(data)
    elif ext == ".zip":
        text = zip_listing(data)
    if not text:
        return None
    return _clip(text)


def can_extract(name: str) -> bool:
    return Path(name).suffix.lower() in DOC_EXT or Path(name).suffix.lower() == ".zip"