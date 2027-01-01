"""extractors.py — turn uploaded files into page-level text."""

import glob
import io
import logging
import os
import shutil
import zipfile

from errors import UnprocessableError, UnsupportedMediaError

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = ("pdf", "docx", "pptx", "xlsx", "txt", "md", "csv")

MAX_PDF_PAGES = int(os.getenv("MAX_PDF_PAGES", "400"))
MAX_UNZIPPED_BYTES = int(float(os.getenv("MAX_UNZIPPED_MB", "200")) * 1024 * 1024)   # guards against zip bombs
OCR_ENABLED = os.getenv("OCR_ENABLED", "false").lower() in {"1", "true", "yes"}
OCR_LANGUAGES = os.getenv("OCR_LANGUAGES", "eng")
OCR_MAX_PAGES = int(os.getenv("OCR_MAX_PAGES", "50"))                                  # keeps scans from hogging the CPU

# Office files are zip archives that must contain this member to be genuine.
_OFFICE_MEMBER = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}


def _page(text: str, number: int, name: str) -> dict:
    return {"text": text, "page": number, "doc_name": name}


def ocr_available() -> bool:
    """OCR needs both the OCR_ENABLED switch and the Tesseract program on this machine."""
    return OCR_ENABLED and shutil.which("tesseract") is not None


def _ensure_tessdata() -> None:
    """PyMuPDF must know where Tesseract's language files live; look in the usual places."""
    if os.environ.get("TESSDATA_PREFIX"):
        return
    for pattern in ("/usr/share/tesseract-ocr/*/tessdata", "/usr/share/tessdata", "/usr/local/share/tessdata"):
        found = sorted(glob.glob(pattern))
        if found:
            os.environ["TESSDATA_PREFIX"] = found[-1]
            return


def _ocr_page(page) -> str:
    _ensure_tessdata()
    textpage = page.get_textpage_ocr(language=OCR_LANGUAGES, dpi=200, full=True)
    return page.get_text(textpage=textpage).strip()


def _extract_pdf(data: bytes, name: str):
    try:
        import pymupdf as fitz  # PyMuPDF >= 1.24.3
    except ImportError:  # older releases only expose the legacy name
        import fitz

    pages = []
    ocr_pages = 0
    with fitz.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass:
            raise UnprocessableError("This PDF is password-protected. Remove the password and upload it again.")
        total = len(doc)
        if total > MAX_PDF_PAGES:
            raise UnprocessableError(f"This PDF has {total} pages; the limit is {MAX_PDF_PAGES}. Split it and upload the parts.")
        use_ocr = ocr_available()
        for number, page in enumerate(doc, 1):
            text = page.get_text().strip()
            if not text and use_ocr and ocr_pages < OCR_MAX_PAGES:
                try:
                    text = _ocr_page(page)
                    ocr_pages += 1
                except Exception as exc:   # a bad scan must not fail the whole upload
                    logger.warning("OCR failed on page %d of %s: %s", number, name, exc)
            if text:
                pages.append(_page(text, number, name))
    if not pages and total:
        if OCR_ENABLED and not use_ocr:
            reason = "OCR is switched on but Tesseract is not installed on the server."
        elif use_ocr:
            reason = "OCR ran but could not recognise any text."
        else:
            reason = "This looks like a scanned PDF, and OCR is switched off on this server."
        raise UnprocessableError(f"No text could be extracted. {reason}")
    if ocr_pages:
        logger.info("OCR recognised text on %d page(s) of %s", ocr_pages, name)
    return pages, total


def _extract_docx(data: bytes, name: str):
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(io.BytesIO(data))
    lines = []
    for child in doc.element.body.iterchildren():  # keep paragraphs and tables in document order
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = Paragraph(child, doc).text.strip()
            if text:
                lines.append(text)
        elif tag == "tbl":
            for row in Table(child, doc).rows:
                cells = []
                for cell in row.cells:
                    value = cell.text.strip()
                    if value and (not cells or cells[-1] != value):  # merged cells repeat
                        cells.append(value)
                if cells:
                    lines.append(" | ".join(cells))
    text = "\n".join(lines)
    return ([_page(text, 1, name)], 1) if text else ([], 1)


def _shape_text(shape) -> list[str]:
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    lines = []
    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        for inner in shape.shapes:
            lines.extend(_shape_text(inner))
    if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
        lines.append(shape.text_frame.text.strip())
    if getattr(shape, "has_table", False) and shape.has_table:
        for row in shape.table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                lines.append(" | ".join(cells))
    return lines


def _extract_pptx(data: bytes, name: str):
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    slides = []
    for number, slide in enumerate(prs.slides, 1):
        lines = []
        for shape in slide.shapes:
            lines.extend(_shape_text(shape))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"Speaker notes: {notes}")
        if lines:
            slides.append(_page("\n".join(lines), number, name))
    return slides, len(prs.slides)


def _extract_xlsx(data: bytes, name: str):
    import openpyxl

    workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sheets = []
    try:
        for number, sheet in enumerate(workbook.worksheets, 1):
            rows = []
            for row in sheet.iter_rows(values_only=True):
                line = " | ".join(str(cell) for cell in row if cell is not None and str(cell).strip())
                if line:
                    rows.append(line)
            if rows:
                sheets.append(_page(f"Sheet: {sheet.title}\n" + "\n".join(rows), number, name))
        total = len(workbook.worksheets)
    finally:
        workbook.close()
    return sheets, total


def _extract_text(data: bytes, name: str):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    text = text.strip()
    return ([_page(text, 1, name)], 1) if text else ([], 1)


_EXTRACTORS = {
    "pdf": _extract_pdf, "docx": _extract_docx, "pptx": _extract_pptx, "xlsx": _extract_xlsx,
    "txt": _extract_text, "md": _extract_text, "csv": _extract_text,
}


def extension_of(filename: str) -> str:
    return filename.lower().rsplit(".", 1)[-1] if "." in filename else ""


def _sniff(data: bytes, ext: str, filename: str) -> None:
    """Check that the content matches the extension, and that archives are not decompression bombs."""
    if ext == "pdf":
        if b"%PDF-" not in data[:1024]:
            raise UnsupportedMediaError(f"'{filename}' does not look like a real PDF file.")
    elif ext in _OFFICE_MEMBER:
        if data[:4] != b"PK\x03\x04":
            raise UnsupportedMediaError(f"'{filename}' does not look like a real .{ext} file.")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = archive.infolist()
                if sum(m.file_size for m in members) > MAX_UNZIPPED_BYTES or len(members) > 20000:
                    raise UnprocessableError("This file expands to an unreasonable size and was rejected for safety.")
                if _OFFICE_MEMBER[ext] not in {m.filename for m in members}:
                    raise UnsupportedMediaError(f"'{filename}' does not look like a real .{ext} file.")
        except zipfile.BadZipFile as exc:
            raise UnsupportedMediaError(f"'{filename}' is damaged or is not a real .{ext} file.") from exc
    elif ext in ("txt", "md", "csv"):
        if b"\x00" in data[:8192]:
            raise UnsupportedMediaError(f"'{filename}' looks like a binary file, not text.")


def extract_pages(data: bytes, filename: str):
    """Return ([{text, page, doc_name}], total_pages). Raises UnsupportedMediaError / UnprocessableError."""
    ext = extension_of(filename)
    extractor = _EXTRACTORS.get(ext)
    if extractor is None:
        raise UnsupportedMediaError(
            f"Unsupported file type '.{ext}'. Supported: " + ", ".join(f".{e}" for e in SUPPORTED_EXTENSIONS) + "."
        )
    _sniff(data, ext, filename)
    try:
        pages, total = extractor(data, filename)
    except (UnprocessableError, UnsupportedMediaError):
        raise
    except Exception as exc:
        logger.warning("Could not read %s: %s: %s", filename, type(exc).__name__, exc)
        raise UnprocessableError(
            "This file could not be read. It may be corrupted, password-protected or in an unexpected format."
        ) from exc
    if not pages:
        raise UnprocessableError("The file contains no readable text.")
    return pages, total
