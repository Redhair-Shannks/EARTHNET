"""
Step 2: read the text out of an uploaded file.

- Digital PDF pages: PyMuPDF reads the text layer directly (never OCR these).
- Scanned PDF pages (almost no text layer): rendered at 300 DPI, OCR'd with
  Tesseract (eng+hin), and sent to the VLM only if OCR confidence is low.
- Tables on digital pages: pdfplumber, emitted as Markdown and kept whole.
- DOCX: converted to PDF with LibreOffice; python-docx is the fallback.
- Phone photos (JPG, PNG, HEIC, TIFF): EXIF rotation, grayscale, page
  flattening when OpenCV is installed, contrast, then OCR like a scan. A photo
  with no text (a chart, a site photo) gets a VLM description instead.

The file type comes from the first bytes, never the extension.
"""

import io
import logging
import shutil
import statistics
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from app.rag import config

log = logging.getLogger("rag.extract")

IMAGE_MIME = {"jpeg": "image/jpeg", "png": "image/png", "tiff": "image/tiff", "heic": "image/heic"}
HEIC_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"}

VLM_TRANSCRIBE_PROMPT = (
    "You are reading one page or photo from an environmental compliance document. "
    "Transcribe all visible text exactly as written. Keep every number, unit and code unchanged "
    "(for example SO2, PM2.5, mg/Nm3, consent order numbers). Write tables as Markdown tables. "
    "If a value is unreadable write [illegible] rather than guessing. "
    "If the image contains no text (a chart, a photo of a site), describe only what is visible "
    "in 3 to 6 factual sentences. Output only the transcription or description."
)


class ExtractionError(Exception):
    pass


@dataclass
class Block:
    page: int
    text: str
    kind: str = "text"          # text | heading | table | image_description
    method: str = "text_layer"  # text_layer | ocr | vlm | docx


@dataclass
class Extraction:
    file_type: str
    page_count: int = 0
    blocks: list = field(default_factory=list)
    ocr_pages: list = field(default_factory=list)
    vlm_pages: list = field(default_factory=list)
    ocr_confidence: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)


# ── File type ────────────────────────────────────────────────────

def sniff_file_type(path):
    with open(path, "rb") as fh:
        head = fh.read(1024)
    if b"%PDF" in head[:1024]:
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if head[4:8] == b"ftyp" and head[8:12] in HEIC_BRANDS:
        return "heic"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as zf:
                if "word/document.xml" in zf.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            return None
    return None


# ── OCR helpers ──────────────────────────────────────────────────

_tesseract_ok = None


def tesseract_available():
    global _tesseract_ok
    if _tesseract_ok is None:
        try:
            import pytesseract

            if config.TESSERACT_CMD:
                pytesseract.pytesseract.tesseract_cmd = config.TESSERACT_CMD
            pytesseract.get_tesseract_version()
            _tesseract_ok = True
        except Exception as exc:
            log.warning("Tesseract not available, OCR disabled: %s", exc)
            _tesseract_ok = False
    return _tesseract_ok


def _has_other_script(text):
    """True if the text has letters outside the Latin alphabet (Devanagari, for example)."""
    return any(ch.isalpha() and ord(ch) > 0x24F for ch in text)


def ocr_image(image):
    """OCR a PIL image. Returns (text, mean word confidence 0-100).

    Several languages together (eng+hin) read mixed pages, but on an
    English-only page the extra model costs accuracy (SO2 comes out as $02).
    So when a multi-language pass finds no letters of the other scripts, the
    page is read again with the first language alone, and that reading is kept
    unless it is clearly worse. (Confidence runs a little higher with more
    models loaded, so the two scores are not compared head to head.)
    """
    import pytesseract

    languages = config.OCR_LANGUAGES
    try:
        text, conf = _ocr_pass(image, languages)
    except pytesseract.TesseractError as exc:
        if languages == "eng":
            raise
        log.warning("OCR with %s failed (%s); retrying with eng only", languages, exc)
        return _ocr_pass(image, "eng")

    primary = languages.split("+")[0]
    if primary != languages and text.strip() and not _has_other_script(text):
        alt_text, alt_conf = _ocr_pass(image, primary)
        if alt_conf >= conf - 10.0 and len(alt_text.strip()) >= 0.8 * len(text.strip()):
            return alt_text, alt_conf
    return text, conf


def _ocr_pass(image, languages):
    import pytesseract

    data = pytesseract.image_to_data(image, lang=languages, output_type=pytesseract.Output.DICT)
    paragraphs, confidences = {}, []
    for i, word in enumerate(data["text"]):
        word = (word or "").strip()
        conf = float(data["conf"][i])
        if not word or conf < 0:
            continue
        confidences.append(conf)
        para = paragraphs.setdefault((data["block_num"][i], data["par_num"][i]), {})
        para.setdefault(data["line_num"][i], []).append(word)

    text = "\n\n".join(
        "\n".join(" ".join(words) for _, words in sorted(lines.items()))
        for _, lines in sorted(paragraphs.items())
    )
    return text, (statistics.mean(confidences) if confidences else 0.0)


def _order_corners(pts):
    import numpy as np

    s, d = pts.sum(axis=1), np.diff(pts, axis=1).ravel()
    return np.array([pts[s.argmin()], pts[d.argmin()], pts[s.argmax()], pts[d.argmax()]], dtype="float32")


def _flatten_page(gray):
    """Find the paper's four corners and warp them to a rectangle (needs OpenCV)."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return gray
    h, w = gray.shape[:2]
    edges = cv2.dilate(cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150), None)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:5]:
        if cv2.contourArea(contour) < 0.25 * h * w:
            break
        approx = cv2.approxPolyDP(contour, 0.02 * cv2.arcLength(contour, True), True)
        if len(approx) != 4:
            continue
        tl, tr, br, bl = rect = _order_corners(approx.reshape(4, 2).astype("float32"))
        width = int(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
        height = int(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))
        if width < 200 or height < 200:
            break
        dst = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype="float32")
        flat = cv2.warpPerspective(gray, cv2.getPerspectiveTransform(rect, dst), (width, height))
        # The corners sit on the paper's edge, so a sliver of desk survives the warp; a dark
        # border there makes Tesseract misread the lines next to it. Margins are wider than this.
        inset = max(2, int(0.015 * min(width, height)))
        return flat[inset:height - inset, inset:width - inset]
    return gray


def prepare_photo(image):
    """EXIF rotation, grayscale, page flattening, contrast."""
    from PIL import Image, ImageOps

    image = ImageOps.exif_transpose(image)
    gray = image.convert("L")
    try:
        import numpy as np

        gray = Image.fromarray(_flatten_page(np.array(gray)))
    except ImportError:
        pass
    return ImageOps.autocontrast(gray, cutoff=1)


def _image_bytes(image, fmt="PNG"):
    buf = io.BytesIO()
    image.save(buf, format=fmt)
    return buf.getvalue()


def _read_hard_page(result, page_no, image, vlm_image=None):
    """OCR one page image; hand it to the VLM when OCR is weak or finds nothing."""
    text, conf = "", 0.0
    if tesseract_available():
        try:
            text, conf = ocr_image(image)
            result.ocr_pages.append(page_no)
            result.ocr_confidence[page_no] = round(conf, 1)
        except Exception as exc:
            result.warnings.append(f"Page {page_no}: OCR failed ({exc})")
    else:
        result.warnings.append(f"Page {page_no}: Tesseract is not installed, so OCR was skipped")

    weak = len(text.strip()) < config.MIN_TEXT_CHARS_PER_PAGE or conf < config.OCR_MIN_CONFIDENCE
    if weak and config.VLM_FALLBACK_ENABLED:
        try:
            from app.rag.providers import get_generator

            vlm_text = get_generator().read_image(_image_bytes(vlm_image or image), "image/png", VLM_TRANSCRIBE_PROMPT)
            if vlm_text.strip():
                result.vlm_pages.append(page_no)
                kind = "image_description" if len(text.strip()) < config.MIN_TEXT_CHARS_PER_PAGE else "text"
                return [Block(page=page_no, text=vlm_text.strip(), kind=kind, method="vlm")]
        except Exception as exc:
            result.warnings.append(f"Page {page_no}: VLM fallback failed ({exc})")

    if text.strip():
        if conf < config.OCR_MIN_CONFIDENCE:
            result.warnings.append(f"Page {page_no}: low OCR confidence ({conf:.0f}); check numbers against the original")
        return [Block(page=page_no, text=p.strip(), method="ocr") for p in text.split("\n\n") if p.strip()]
    result.warnings.append(f"Page {page_no}: no readable text")
    return []


# ── PDF ──────────────────────────────────────────────────────────

def _table_to_markdown(rows):
    rows = [[(cell or "").replace("\n", " ").strip() for cell in row] for row in rows if row]
    rows = [r for r in rows if any(r)]
    if len(rows) < 2:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


def _pdf_tables(path, page_numbers):
    """pdfplumber tables per page: {page_no: [(bbox, markdown), ...]}."""
    if not config.EXTRACT_TABLES or not page_numbers:
        return {}
    try:
        import pdfplumber
    except ImportError:
        return {}
    out = {}
    try:
        with pdfplumber.open(path) as pdf:
            for page_no in page_numbers:
                page = pdf.pages[page_no - 1]
                for table in page.find_tables():
                    md = _table_to_markdown(table.extract())
                    if md:
                        out.setdefault(page_no, []).append((table.bbox, md))
    except Exception as exc:
        log.warning("pdfplumber failed on %s: %s", path, exc)
    return out


def _inside(bbox, region):
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    return region[0] <= cx <= region[2] and region[1] <= cy <= region[3]


def _body_font_size(doc):
    sizes = []
    for page in doc:
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    if span["text"].strip():
                        sizes.append(round(span["size"], 1))
        if len(sizes) > 5000:
            break
    return statistics.median(sizes) if sizes else 10.0


def _page_blocks(page, page_no, body_size, table_regions):
    blocks = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0 or any(_inside(block["bbox"], r) for r in table_regions):
            continue
        lines, max_size, bold_chars, total_chars = [], 0.0, 0, 0
        for line in block["lines"]:
            text = "".join(span["text"] for span in line["spans"]).strip()
            if text:
                lines.append(text)
            for span in line["spans"]:
                n = len(span["text"].strip())
                total_chars += n
                max_size = max(max_size, span["size"])
                if span["flags"] & 16:
                    bold_chars += n
        text = "\n".join(lines).strip()
        if not text:
            continue
        short = len(lines) <= 2 and len(text) <= 120 and not text.endswith((".", ":", ";", ","))
        is_heading = short and (max_size >= body_size * 1.15 or (total_chars and bold_chars / total_chars > 0.8))
        blocks.append(Block(page=page_no, text=text, kind="heading" if is_heading else "text"))
    return blocks


def _open_pdf(path):
    try:
        import pymupdf
    except ImportError:  # PyMuPDF older than 1.24
        import fitz as pymupdf
    return pymupdf.open(path)


def extract_pdf(path, result=None):
    result = result or Extraction(file_type="pdf")
    with _open_pdf(path) as doc:
        if doc.needs_pass:
            raise ExtractionError("The PDF is password-protected")
        result.page_count = doc.page_count
        body_size = _body_font_size(doc)
        digital = [i + 1 for i, page in enumerate(doc)
                   if len(page.get_text("text").strip()) >= config.MIN_TEXT_CHARS_PER_PAGE]
        tables = _pdf_tables(path, digital)

        for i, page in enumerate(doc):
            page_no = i + 1
            if page_no in digital:
                page_tables = tables.get(page_no, [])
                result.blocks.extend(_page_blocks(page, page_no, body_size, [bbox for bbox, _ in page_tables]))
                result.blocks.extend(Block(page=page_no, text=md, kind="table") for _, md in page_tables)
            else:
                from PIL import Image

                pix = page.get_pixmap(dpi=config.OCR_DPI)
                image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L")
                result.blocks.extend(_read_hard_page(result, page_no, image))
    return result


# ── DOCX ─────────────────────────────────────────────────────────

def _docx_to_pdf(path, out_dir):
    soffice = shutil.which(config.SOFFICE_CMD) or shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return None
    try:
        subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", str(out_dir), str(path)],
                       check=True, capture_output=True, timeout=180)
    except Exception as exc:
        log.warning("LibreOffice conversion failed: %s", exc)
        return None
    pdfs = list(Path(out_dir).glob("*.pdf"))
    return pdfs[0] if pdfs else None


def extract_docx(path):
    with tempfile.TemporaryDirectory() as tmp:
        # LibreOffice picks the output name from the input name, so give it a clean copy.
        src = Path(tmp) / "input.docx"
        shutil.copyfile(path, src)
        pdf_path = _docx_to_pdf(src, tmp)
        if pdf_path:
            return extract_pdf(pdf_path, Extraction(file_type="docx"))

    import docx  # python-docx

    result = Extraction(file_type="docx", page_count=1)
    result.warnings.append("LibreOffice not found: DOCX read without page numbers (all text cited as page 1)")
    document = docx.Document(path)
    for para in document.paragraphs:
        text = para.text.strip()
        if text:
            kind = "heading" if (para.style is not None and para.style.name.lower().startswith(("heading", "title"))) else "text"
            result.blocks.append(Block(page=1, text=text, kind=kind, method="docx"))
    for table in document.tables:
        md = _table_to_markdown([[cell.text for cell in row.cells] for row in table.rows])
        if md:
            result.blocks.append(Block(page=1, text=md, kind="table", method="docx"))
    return result


# ── Photos and image files ───────────────────────────────────────

def extract_image(path, file_type):
    from PIL import Image, ImageOps

    if file_type == "heic":
        try:
            import pillow_heif

            pillow_heif.register_heif_opener()
        except ImportError:
            raise ExtractionError("HEIC photos need the pillow-heif package; upload a JPG or PNG instead")
    result = Extraction(file_type=file_type, page_count=1)
    with Image.open(path) as original:
        frames = getattr(original, "n_frames", 1)
        result.page_count = frames
        for frame in range(frames):
            original.seek(frame)
            upright = ImageOps.exif_transpose(original).convert("RGB")
            # OCR reads the cleaned page; the VLM gets the upright colour photo.
            result.blocks.extend(_read_hard_page(result, frame + 1, prepare_photo(original), vlm_image=upright))
    return result


# ── Entry point ──────────────────────────────────────────────────

def extract(path):
    path = Path(path)
    if not path.exists():
        raise ExtractionError(f"File not found: {path}")
    file_type = sniff_file_type(path)
    if file_type == "pdf":
        result = extract_pdf(path)
    elif file_type == "docx":
        result = extract_docx(path)
    elif file_type in IMAGE_MIME:
        result = extract_image(path, file_type)
    else:
        raise ExtractionError("Unsupported file type: upload a PDF, DOCX, JPG, PNG, TIFF or HEIC file")

    if not any(b.text.strip() for b in result.blocks):
        raise ExtractionError("No readable text found. Please upload a clearer scan or photo.")
    return result
