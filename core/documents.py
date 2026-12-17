"""Сборка документов: pdf, docx, xlsx, pptx, html, txt, md, csv, json, zip.

Работает со структурой разделов (heading + bullets), поэтому презентации
получаются ровно такими, сколько слайдов запросил агент.
"""
from __future__ import annotations

import csv
import io
import json
import re
from typing import Optional

from PIL import Image

from . import workspace

SUPPORTED = {".pdf", ".docx", ".xlsx", ".pptx", ".html", ".htm", ".txt", ".md",
             ".csv", ".json", ".zip", ".svg"}

ACCENT_HEX = "#1F4E79"


class DocError(Exception):
    pass


# --------------------------------------------------------------------------
# Нормализация структуры
# --------------------------------------------------------------------------

def clean_bullets(raw) -> list[str]:
    if isinstance(raw, str):
        raw = raw.splitlines()
    out: list[str] = []
    for item in raw or []:
        line = str(item).strip()
        line = re.sub(r"^[-*•—–]\s*", "", line)
        line = re.sub(r"^\d+[.)]\s*", "", line)
        if line:
            out.append(line)
    return out


def pages_from_sections(sections) -> list[dict]:
    pages: list[dict] = []
    for sec in sections or []:
        if isinstance(sec, str):
            sec = {"heading": sec, "bullets": []}
        if not isinstance(sec, dict):
            continue
        heading = str(sec.get("heading") or sec.get("title") or "").strip()
        bullets = clean_bullets(sec.get("bullets") or sec.get("text") or sec.get("body"))
        if heading or bullets:
            pages.append({"heading": heading, "bullets": bullets})
    return pages


def pages_from_text(title: str, text: str) -> list[dict]:
    """Текст → разделы. Заголовками считаются строки вида '# ...' или '=== ... =='."""
    pages: list[dict] = []
    current = {"heading": "", "bullets": []}
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#") or (stripped.startswith("===") and stripped.endswith("===")):
            if current["heading"] or current["bullets"]:
                pages.append(current)
            current = {"heading": re.sub(r"^#+\s*|^=+\s*|=+$", "", stripped).strip(),
                       "bullets": []}
            continue
        line = re.sub(r"^[-*•—–]\s*", "", stripped)
        line = re.sub(r"^\d+[.)]\s*", "", line)
        if line:
            current["bullets"].append(line)
    if current["heading"] or current["bullets"]:
        pages.append(current)
    if not pages:
        pages = [{"heading": title or "Документ", "bullets": []}]
    return pages


def normalize(title: str, content) -> list[dict]:
    if isinstance(content, list) and (not content or isinstance(content[0], dict)):
        pages = pages_from_sections(content)
        if pages:
            return pages
    if isinstance(content, str):
        return pages_from_text(title, content)
    return pages_from_text(title, "")


def _fmt_bullets(bullets: list[str]) -> str:
    return "\n".join(f"- {b}" for b in bullets)


# --------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------

def _register_font() -> str:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for candidate in (
        "C:/Windows/Fonts/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ):
        try:
            pdfmetrics.registerFont(TTFont("Body", candidate))
            return "Body"
        except Exception:
            continue
    return "Helvetica"


def build_pdf(title: str, pages: list[dict], images: Optional[list[bytes]] = None) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (Image as RLImage, Paragraph, SimpleDocTemplate,
                                    Spacer)

    font = _register_font()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, title=title or "Документ",
                            leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm)
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("H1", parent=styles["Heading1"], fontName=font, fontSize=22,
                        spaceAfter=12, textColor=ACCENT_HEX)
    h2 = ParagraphStyle("H2", parent=styles["Heading2"], fontName=font, fontSize=15,
                        spaceBefore=12, spaceAfter=8, textColor=ACCENT_HEX)
    body = ParagraphStyle("Body", parent=styles["BodyText"], fontName=font,
                          fontSize=11, leading=16, spaceAfter=5)
    bullet = ParagraphStyle("Bullet", parent=body, leftIndent=14, bulletIndent=2)

    story = [Paragraph(_esc(title or "Документ"), h1), Spacer(1, 8)]
    for page in pages:
        if page.get("heading"):
            story.append(Paragraph(_esc(page["heading"]), h2))
        for line in page.get("bullets") or []:
            story.append(Paragraph(_esc(line), bullet, bulletText="•"))
        story.append(Spacer(1, 6))

    for raw in images or []:
        try:
            img = Image.open(io.BytesIO(raw))
            img.load()
            w, h = img.size
            max_w, max_h = 170 * mm, 230 * mm
            ratio = min(max_w / w, max_h / h, 1.0)
            stream = io.BytesIO()
            img.convert("RGB").save(stream, "JPEG", quality=88)
            stream.seek(0)
            story.append(Spacer(1, 10))
            story.append(RLImage(stream, width=w * ratio, height=h * ratio))
        except Exception:
            continue
    doc.build(story)
    return buf.getvalue()


def _esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# --------------------------------------------------------------------------
# DOCX
# --------------------------------------------------------------------------

def build_docx(title: str, pages: list[dict], images: Optional[list[bytes]] = None) -> bytes:
    from docx import Document
    from docx.shared import Inches

    doc = Document()
    doc.add_heading(title or "Документ", level=0)
    for page in pages:
        if page.get("heading"):
            doc.add_heading(page["heading"], level=1)
        for line in page.get("bullets") or []:
            doc.add_paragraph(line, style="List Bullet")
    for raw in images or []:
        try:
            img = Image.open(io.BytesIO(raw))
            img.load()
            stream = io.BytesIO()
            img.convert("RGB").save(stream, "JPEG", quality=88)
            stream.seek(0)
            doc.add_picture(stream, width=Inches(6))
        except Exception:
            continue
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------------
# XLSX
# --------------------------------------------------------------------------

def build_xlsx(title: str, pages: list[dict], images: Optional[list[bytes]] = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = (title or "Данные")[:31]
    ws.append([title or "Данные"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([])
    header_done = False
    for page in pages:
        if page.get("heading"):
            ws.append([page["heading"]])
            ws.cell(row=ws.max_row, column=1).font = Font(bold=True, color="1F4E79")
        for line in page.get("bullets") or []:
            cells = [c.strip() for c in re.split(r"\t|\s*\|\s*|\s{3,}", line) if c.strip()]
            ws.append(cells or [line])
            if not header_done and cells:
                for cell in ws[ws.max_row]:
                    cell.font = Font(bold=True)
                    cell.fill = PatternFill("solid", start_color="DCE6F1")
                header_done = True
    for col in range(1, 8):
        letter = ws.cell(row=1, column=col).column_letter
        ws.column_dimensions[letter].width = 28
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------------
# PPTX
# --------------------------------------------------------------------------

def build_pptx(title: str, pages: list[dict], images: Optional[list[bytes]] = None) -> bytes:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    accent = RGBColor(31, 78, 121)
    dark = RGBColor(34, 34, 34)

    def text_box(slide, text: str, left: float, top: float, width: float, height: float,
                 size: int, bold: bool = False, color=dark) -> None:
        box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
        tf = box.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = text
        p.font.size = Pt(size)
        p.font.bold = bold
        p.font.color.rgb = color

    # Титульный слайд
    cover = prs.slides.add_slide(blank)
    bar = cover.shapes.add_shape(1, Inches(0), Inches(3.05), Inches(13.333), Inches(0.06))
    bar.fill.solid()
    bar.fill.fore_color.rgb = accent
    bar.line.fill.background()
    text_box(cover, title or "Презентация", 0.9, 3.35, 11.5, 1.4, 40, True, accent)

    for page in pages:
        slide = prs.slides.add_slide(blank)
        heading = page.get("heading") or ""
        bullets = page.get("bullets") or []
        strip = slide.shapes.add_shape(1, Inches(0), Inches(0), Inches(13.333), Inches(0.22))
        strip.fill.solid()
        strip.fill.fore_color.rgb = accent
        strip.line.fill.background()
        text_box(slide, heading, 0.75, 0.5, 11.9, 1.2, 30, True, accent)
        if bullets:
            size = 20 if len(bullets) <= 5 else 17 if len(bullets) <= 8 else 15
            box = slide.shapes.add_textbox(Inches(0.9), Inches(1.85), Inches(11.6), Inches(5.1))
            tf = box.text_frame
            tf.word_wrap = True
            for i, line in enumerate(bullets[:11]):
                p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                p.text = f"• {line}"
                p.font.size = Pt(size)
                p.font.color.rgb = dark
                p.space_after = Pt(10)

    for raw in images or []:
        try:
            img = Image.open(io.BytesIO(raw))
            img.load()
            w, h = img.size
            stream = io.BytesIO()
            img.convert("RGB").save(stream, "JPEG", quality=92)
            stream.seek(0)
            slide = prs.slides.add_slide(blank)
            max_w, max_h = 11.6, 6.3
            ratio = min(max_w / (w / 96), max_h / (h / 96), 1.0)
            width = w / 96 * ratio
            height = h / 96 * ratio
            slide.shapes.add_picture(stream, Inches((13.333 - width) / 2),
                                     Inches((7.5 - height) / 2), width=Inches(width))
        except Exception:
            continue
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------------
# HTML / текст
# --------------------------------------------------------------------------

def build_html(title: str, pages: list[dict], images: Optional[list[bytes]] = None) -> bytes:
    import base64

    parts = [
        "<!doctype html><html lang='ru'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>{_esc(title)}</title>",
        "<style>:root{color-scheme:light dark}body{font-family:system-ui,-apple-system,"
        "sans-serif;max-width:860px;margin:48px auto;padding:0 22px;line-height:1.7;"
        "color:#1b1b1f}h1{color:#1F4E79;font-size:2rem;margin-bottom:8px}"
        "h2{color:#1F4E79;margin-top:36px;font-size:1.25rem;border-left:4px solid #1F4E79;"
        "padding-left:12px}li{margin:7px 0}img{max-width:100%;border-radius:10px;margin:16px 0}"
        "</style></head><body>",
        f"<h1>{_esc(title)}</h1>",
    ]
    for page in pages:
        if page.get("heading"):
            parts.append(f"<h2>{_esc(page['heading'])}</h2>")
        bullets = page.get("bullets") or []
        if bullets:
            parts.append("<ul>" + "".join(f"<li>{_esc(b)}</li>" for b in bullets) + "</ul>")
    for raw in images or []:
        try:
            img = Image.open(io.BytesIO(raw))
            img.load()
            stream = io.BytesIO()
            img.convert("RGB").save(stream, "JPEG", quality=85)
            b64 = base64.b64encode(stream.getvalue()).decode("ascii")
            parts.append(f"<img src='data:image/jpeg;base64,{b64}' alt=''>")
        except Exception:
            continue
    parts.append("</body></html>")
    return "".join(parts).encode("utf-8")


def build_plain(ext: str, title: str, pages: list[dict]) -> bytes:
    if ext == ".md":
        body = [f"# {title}", ""]
        for page in pages:
            if page.get("heading"):
                body.extend([f"## {page['heading']}", ""])
            body.extend(f"- {b}" for b in page.get("bullets") or [])
            body.append("")
        return "\n".join(body).encode("utf-8")

    if ext == ".csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        for page in pages:
            if page.get("heading"):
                writer.writerow([page["heading"]])
            for line in page.get("bullets") or []:
                writer.writerow([c.strip() for c in
                                 re.split(r"\t|\s*\|\s*|\s{3,}", line) if c.strip()] or [line])
        return buf.getvalue().encode("utf-8-sig")

    if ext == ".json":
        payload = {"title": title,
                   "pages": [{"heading": p.get("heading"),
                              "bullets": p.get("bullets") or []} for p in pages]}
        return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")

    if ext == ".svg":
        rows = []
        y = 150
        for page in pages:
            if page.get("heading"):
                rows.append(f"<text x='60' y='{y}' font-size='26' font-weight='bold' "
                            f"font-family='sans-serif' fill='#1F4E79'>"
                            f"{_esc(page['heading'][:60])}</text>")
                y += 40
            for b in (page.get("bullets") or [])[:6]:
                rows.append(f"<text x='85' y='{y}' font-size='19' font-family='sans-serif' "
                            f"fill='#222'>• {_esc(b[:70])}</text>")
                y += 30
            y += 20
        svg = (f"<svg xmlns='http://www.w3.org/2000/svg' width='900' height='{max(700, y + 60)}'>"
               f"<rect width='100%' height='100%' fill='#ffffff'/>"
               f"<text x='60' y='90' font-size='36' font-weight='bold' font-family='sans-serif' "
               f"fill='#1F4E79'>{_esc(title)}</text>{''.join(rows)}</svg>")
        return svg.encode("utf-8")

    body = [title, "=" * max(3, len(title)), ""]
    for page in pages:
        if page.get("heading"):
            body.extend([page["heading"], "-" * max(3, len(page["heading"]))])
        body.extend(page.get("bullets") or [])
        body.append("")
    return "\n".join(body).encode("utf-8")


# --------------------------------------------------------------------------
# Универсальная сборка
# --------------------------------------------------------------------------

def build(ext: str, title: str, content,
          images: Optional[list[bytes]] = None) -> tuple[bytes, str]:
    ext = (ext or ".docx").lower()
    if ext not in SUPPORTED:
        ext = ".docx"
    pages = normalize(title, content)
    if ext == ".pdf":
        return build_pdf(title, pages, images), ext
    if ext == ".docx":
        return build_docx(title, pages, images), ext
    if ext == ".xlsx":
        return build_xlsx(title, pages, images), ext
    if ext == ".pptx":
        return build_pptx(title, pages, images), ext
    if ext in (".html", ".htm"):
        return build_html(title, pages, images), ".html"
    if ext == ".zip":
        return build_plain(".txt", title, pages), ".txt"
    return build_plain(ext, title, pages), ext


# --------------------------------------------------------------------------
# Вставка картинок в готовые документы
# --------------------------------------------------------------------------

def attach_image_to_pptx(user_id: int, pptx_rel: str, image_rel: str,
                         slide_index: int = -1) -> dict:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation(io.BytesIO(workspace.read_bytes(user_id, pptx_rel)))
    img_bytes = workspace.read_bytes(user_id, image_rel)
    img = Image.open(io.BytesIO(img_bytes))
    img.load()
    stream = io.BytesIO()
    img.convert("RGB").save(stream, "JPEG", quality=92)
    stream.seek(0)

    slides = list(prs.slides)
    if not slides:
        slides = [prs.slides.add_slide(prs.slide_layouts[6])]
    idx = len(slides) - 1 if slide_index is None or slide_index < 0 else min(
        slide_index, len(slides) - 1)
    slide = slides[idx]

    w, h = img.size
    sw, sh = prs.slide_width / 914400, prs.slide_height / 914400
    max_w, max_h = sw * 0.86, sh * 0.72
    ratio = min(max_w / (w / 96), max_h / (h / 96), 1.0)
    width = w / 96 * ratio
    height = h / 96 * ratio
    slide.shapes.add_picture(stream, Inches((sw - width) / 2), Inches((sh - height) / 2),
                             width=Inches(width), height=Inches(height))
    buf = io.BytesIO()
    prs.save(buf)
    result = workspace.write_file(user_id, pptx_rel, buf.getvalue())
    result["slide"] = idx + 1
    result["slides_total"] = len(prs.slides)
    return result


def attach_image_to_docx(user_id: int, docx_rel: str, image_rel: str) -> dict:
    from docx import Document
    from docx.shared import Inches

    doc = Document(io.BytesIO(workspace.read_bytes(user_id, docx_rel)))
    img_bytes = workspace.read_bytes(user_id, image_rel)
    img = Image.open(io.BytesIO(img_bytes))
    img.load()
    stream = io.BytesIO()
    img.convert("RGB").save(stream, "JPEG", quality=90)
    stream.seek(0)
    doc.add_picture(stream, width=Inches(6))
    buf = io.BytesIO()
    doc.save(buf)
    return workspace.write_file(user_id, docx_rel, buf.getvalue())


def attach_image_to_pdf(user_id: int, pdf_rel: str, image_rel: str) -> dict:
    """Добавляет страницу с картинкой в конец PDF."""
    from pypdf import PdfReader, PdfWriter

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Image as RLImage, SimpleDocTemplate

    img_bytes = workspace.read_bytes(user_id, image_rel)
    img = Image.open(io.BytesIO(img_bytes))
    img.load()
    stream = io.BytesIO()
    img.convert("RGB").save(stream, "JPEG", quality=88)
    stream.seek(0)

    extra = io.BytesIO()
    doc = SimpleDocTemplate(extra, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm)
    w, h = img.size
    ratio = min((186 * mm) / w, (260 * mm) / h, 1.0)
    doc.build([RLImage(stream, width=w * ratio, height=h * ratio)])

    writer = PdfWriter()
    try:
        for page in PdfReader(io.BytesIO(workspace.read_bytes(user_id, pdf_rel))).pages:
            writer.add_page(page)
    except Exception:
        pass
    for page in PdfReader(extra).pages:
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return workspace.write_file(user_id, pdf_rel, out.getvalue())