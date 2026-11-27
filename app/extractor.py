import logging
import re
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

try:
    import pymupdf as fitz
except ImportError:
    import fitz


_FOOTER_PATTERNS = [
    re.compile(r"page\s*\d+\s*of\s*\d+", re.IGNORECASE),
    re.compile(r"^\s*\d+\s*$"),
    re.compile(r"confidential", re.IGNORECASE),
    re.compile(r"www\.\S+\.com", re.IGNORECASE),
]

_HEADER_PATTERNS = [
    re.compile(r"earnings\s+call\s+transcript", re.IGNORECASE),
    re.compile(r"conference\s+call\s+transcript", re.IGNORECASE),
]


def _remove_boilerplate(text: str) -> str:
    lines = text.splitlines()
    cleaned = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            cleaned.append("")
            continue
        skip = False
        for pat in _FOOTER_PATTERNS + _HEADER_PATTERNS:
            if pat.search(stripped):
                skip = True
                break
        if not skip:
            cleaned.append(line)
    return "\n".join(cleaned)


def _normalise_whitespace(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = "\n".join(l.rstrip() for l in text.splitlines())
    return text.strip()


def extract_text_from_pdf(pdf_path: str) -> Optional[str]:
    path = Path(pdf_path)
    if not path.exists():
        logger.error("PDF not found: %s", pdf_path)
        return None

    try:
        doc = fitz.open(str(path))
    except Exception as e:
        logger.error("Failed to open PDF %s: %s", pdf_path, e)
        return None

    pages_text: list[str] = []
    ocr_used = False

    for page_num, page in enumerate(doc, start=1):
        text = page.get_text("text")

        if len(text.strip()) < 50:
            ocr_used = True
            try:
                text = page.get_textpage_ocr(flags=0, language="eng", dpi=300).extractText()
            except Exception as ocr_err:
                logger.warning("OCR failed on page %d of %s: %s", page_num, pdf_path, ocr_err)
                text = ""

        pages_text.append(text)

    doc.close()

    if ocr_used:
        logger.info("OCR was used for some pages of %s", pdf_path)

    full_text = "\n".join(pages_text)
    full_text = _remove_boilerplate(full_text)
    full_text = _normalise_whitespace(full_text)

    if len(full_text.strip()) < 100:
        logger.warning("Very little text extracted from %s (%d chars)", pdf_path, len(full_text))
        return None

    return full_text


def extract_xbrl_metadata(xbrl_text: str) -> dict:
    meta: dict = {}

    patterns = {
        "company": re.compile(r"<EntityName>(.*?)</EntityName>", re.IGNORECASE | re.DOTALL),
        "scrip_code": re.compile(r"<ScripCode>(.*?)</ScripCode>", re.IGNORECASE | re.DOTALL),
        "quarter": re.compile(r"<Period>(.*?)</Period>", re.IGNORECASE | re.DOTALL),
        "event_date": re.compile(r"<EventDate>(.*?)</EventDate>", re.IGNORECASE | re.DOTALL),
    }

    for key, pat in patterns.items():
        m = pat.search(xbrl_text)
        if m:
            meta[key] = m.group(1).strip()

    return meta


def chunk_text(text: str, max_chars: int = 12_000, overlap_chars: int = 500) -> list[str]:
    if len(text) <= max_chars:
        return [text]

    paragraphs = re.split(r"\n{2,}", text)
    chunks: list[str] = []
    current_chunk: list[str] = []
    current_len = 0

    for para in paragraphs:
        para_len = len(para)
        if current_len + para_len > max_chars and current_chunk:
            chunks.append("\n\n".join(current_chunk))
            overlap = "\n\n".join(current_chunk)[-overlap_chars:]
            current_chunk = [overlap]
            current_len = len(overlap)
        current_chunk.append(para)
        current_len += para_len + 2

    if current_chunk:
        chunks.append("\n\n".join(current_chunk))

    return chunks
