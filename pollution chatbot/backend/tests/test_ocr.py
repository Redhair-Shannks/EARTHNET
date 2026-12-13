"""
Check 5 from the design: scans and phone photos go through real Tesseract OCR
and come out searchable. Skipped where Tesseract (or its Hindi pack) is not
installed; everything else in the suite runs without it.
"""

import io
import os
from pathlib import Path

import pytest

from app.rag import config
from app.rag.extract import extract, tesseract_available
from app.rag.ingest import ingest_document
from app.rag.retriever import search
from app.rag.store import tokenize

pymupdf = pytest.importorskip("pymupdf")


def _languages():
    if not tesseract_available():
        return set()
    import pytesseract

    return set(pytesseract.get_languages(config=""))


LANGS = _languages()
needs_tesseract = pytest.mark.skipif("eng" not in LANGS, reason="Tesseract is not installed")
needs_hindi = pytest.mark.skipif("hin" not in LANGS, reason="Tesseract Hindi pack (hin) is not installed")

DEVANAGARI_FONTS = [
    Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts" / "Nirmala.ttc",
    Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts" / "mangal.ttf",
    Path("/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansDevanagari-Regular.ttf"),
    Path("/System/Library/Fonts/Supplemental/Devanagari Sangam MN.ttc"),
]

CONSENT_HTML = """
<h2>Consent to Operate</h2>
<p>The PM10 emission limit for the kiln stack of Raipur Cement Works is 50 mg/Nm3.
Stack monitoring must be carried out every quarter by an accredited laboratory.</p>
<table border="1" cellpadding="6">
<tr><th>Parameter</th><th>Limit</th></tr>
<tr><td>SO2</td><td>80 mg/Nm3</td></tr>
<tr><td>NOx</td><td>60 mg/Nm3</td></tr>
</table>
"""

HINDI_HTML = """
<p>प्रदूषण नियंत्रण बोर्ड का आदेश</p>
<p>चिमनी से धूल का उत्सर्जन 50 मिलीग्राम से कम होना चाहिए।</p>
"""


@pytest.fixture(autouse=True)
def no_vlm(monkeypatch):
    # Prove Tesseract alone reads these pages: no Gemini vision fallback.
    monkeypatch.setattr(config, "VLM_FALLBACK_ENABLED", False)


def _render(html, dpi, font=None):
    """Lay out HTML on an A4-width page (with real text shaping) and return a PIL image of it."""
    from PIL import Image

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=420)
    css, archive = "* {font-size: 15px;}", None
    if font is not None:
        css = f"@font-face {{font-family: deva; src: url({font.name});}} * {{font-family: deva; font-size: 18px;}}"
        archive = pymupdf.Archive(str(font.parent))
    page.insert_htmlbox(pymupdf.Rect(40, 30, 555, 400), html, css=css, archive=archive)
    pix = page.get_pixmap(dpi=dpi)
    return Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")


def _scanned_pdf(path, image):
    """An image-only PDF, like a scanner makes: no text layer at all."""
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=80)
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=420)
    page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(path)
    assert pymupdf.open(path)[0].get_text().strip() == ""
    return path


def _phone_photo(path, image):
    """The page photographed at an angle on a dark desk, saved sideways with an EXIF rotation tag."""
    cv2 = pytest.importorskip("cv2")  # also what flattens the page in extract.py
    import numpy as np
    from PIL import Image

    page = np.array(image)
    h, w = page.shape[:2]
    canvas_w, canvas_h = int(w * 1.3), int(h * 1.4)
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = np.float32([[canvas_w * 0.12, canvas_h * 0.10], [canvas_w * 0.90, canvas_h * 0.14],
                      [canvas_w * 0.86, canvas_h * 0.88], [canvas_w * 0.10, canvas_h * 0.92]])
    photo = cv2.warpPerspective(page, cv2.getPerspectiveTransform(src, dst), (canvas_w, canvas_h),
                                borderValue=(45, 40, 38))
    stored = Image.fromarray(photo).rotate(90, expand=True)  # the camera stored it sideways
    exif = Image.Exif()
    exif[0x0112] = 6  # "rotate 90 degrees clockwise to display"
    stored.save(path, format="JPEG", quality=85, exif=exif)
    return path


@needs_tesseract
def test_scanned_pdf_is_read_with_ocr(tmp_path):
    pdf = _scanned_pdf(tmp_path / "scan.pdf", _render(CONSENT_HTML, dpi=200).rotate(1.0, expand=True, fillcolor="white"))
    result = extract(pdf)
    text = " ".join(" ".join(b.text for b in result.blocks).split())
    assert result.ocr_pages == [1] and result.vlm_pages == []
    assert all(b.method == "ocr" for b in result.blocks)
    assert "Consent to Operate" in text
    assert "PM10" in text and "50 mg/Nm3" in text and "accredited laboratory" in text
    assert "80 mg/Nm3" in text and "so2" in tokenize(text)  # table cells survive as text
    assert result.ocr_confidence[1] >= config.OCR_MIN_CONFIDENCE
    assert not any("low OCR confidence" in w for w in result.warnings)


@needs_tesseract
def test_phone_photo_is_rotated_flattened_and_read(tmp_path):
    photo = _phone_photo(tmp_path / "IMG_2041.jpg", _render(CONSENT_HTML, dpi=150))
    result = extract(photo)
    text = " ".join(" ".join(b.text for b in result.blocks).split())
    assert result.file_type == "jpeg" and result.ocr_pages == [1]
    assert "Consent to Operate" in text  # the desk border left after flattening is trimmed
    assert "PM10" in text and "kiln stack" in text and "50 mg/Nm3" in text
    assert {"so2", "nox"} <= set(tokenize(text))  # even if OCR reads S02 / N0x
    assert result.ocr_confidence[1] >= config.OCR_MIN_CONFIDENCE


@needs_hindi
def test_hindi_scan_is_read_and_searchable(tmp_path, chunk_store, upload_root):
    font = next((f for f in DEVANAGARI_FONTS if f.exists()), None)
    if font is None:
        pytest.skip("no Devanagari font on this machine to draw the test page")
    pdf = _scanned_pdf(upload_root / "hindi_order.pdf", _render(HINDI_HTML, dpi=300, font=font))

    result = extract(pdf)
    text = " ".join(b.text for b in result.blocks)
    assert result.ocr_pages == [1]
    for word in ("प्रदूषण", "नियंत्रण", "चिमनी", "उत्सर्जन", "मिलीग्राम"):
        assert word in text

    summary = ingest_document("docH", str(pdf), "indA", "reg1", pdf.name, on_status=lambda *_: None)
    assert summary["status"] == "ready" and summary["ocr_pages"] == [1]
    hit = search("चिमनी से धूल का उत्सर्जन", {"industry_id": "indA"})
    assert hit.found and hit.chunks[0]["metadata"]["doc_id"] == "docH"
    assert hit.chunks[0]["metadata"]["method"] == "ocr"
