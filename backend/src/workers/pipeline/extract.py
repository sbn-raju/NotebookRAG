"""Raw file bytes → cleaned text, page by page.

Problems with the document itself raise PermanentJobError: retrying can't fix
them, and the message is stored on the source for the user to read.
"""

import codecs
import re
import unicodedata
import zipfile
from collections import Counter
from dataclasses import dataclass
from io import BytesIO

import docx
import pypdf
from docx.table import Table

from src.services.messaging import PermanentJobError

DOCX_MAX_UNPACKED_BYTES = 300 * 1024 * 1024  # a small .docx can unpack to gigabytes
RUNNING_LINE_MIN_PAGES = 4                   # too few pages to tell a header from content
RUNNING_LINE_SHARE = 0.6


@dataclass(frozen=True)
class Page:
    number: int | None  # only PDFs have page numbers
    text: str


def extract(data: bytes, mime_type: str) -> list[Page]:
    """Non-empty pages of cleaned text. Synchronous and CPU-bound: run in a thread."""
    if mime_type == "application/pdf":
        pages = _strip_running_lines(_pdf(data))
    elif mime_type in ("text/plain", "text/markdown"):
        pages = [Page(None, _decode(data))]
    elif mime_type.endswith("wordprocessingml.document"):
        pages = [Page(None, _docx(data))]
    else:
        raise PermanentJobError(f"Unsupported file type: {mime_type}")

    pages = [Page(p.number, clean(p.text)) for p in pages]
    pages = [p for p in pages if p.text]
    if not pages:
        raise PermanentJobError("No text found. Scanned documents (images only) are not supported.")
    return pages


# Typographic ligatures, which PDFs use for plain letter pairs ("ﬁnance"), and
# invisible characters. Full NFKC normalization would go too far: 10² → 102.
_CHARACTERS = str.maketrans({
    "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl",
    "\x00": None, "\u00ad": None, "\u200b": None, "\u2060": None, "\ufeff": None,
})


def clean(text: str) -> str:
    # Lone surrogates (seen in broken PDFs) can't be encoded as UTF-8.
    text = text.encode("utf-8", "ignore").decode("utf-8").translate(_CHARACTERS)
    text = unicodedata.normalize("NFC", text)  # "e" + accent → "é"
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[^\S\n]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _pdf(data: bytes) -> list[Page]:
    if b"%PDF-" not in data[:1024]:
        raise PermanentJobError("The file is not a valid PDF")
    try:
        reader = pypdf.PdfReader(BytesIO(data))
        # Many PDFs are encrypted with an empty password and open normally.
        if reader.is_encrypted and not reader.decrypt(""):
            raise PermanentJobError("The PDF is password-protected")
        return [Page(i, _join_split_words(page.extract_text())) for i, page in enumerate(reader.pages, start=1)]
    except PermanentJobError:
        raise
    except Exception as e:  # noqa: BLE001 - malformed PDFs raise many exception types
        raise PermanentJobError("The PDF could not be read") from e


def _join_split_words(text: str) -> str:
    """Undo hyphenation at line ends ("infor-\\nmation"). Only between lowercase
    letters, so ranges and names (10-\\n20, Jean-\\nPaul) stay as they are."""
    return re.sub(r"(?<=[^\W\d_])[-\u00ad] ?\n(?=[^\W\d_])",
                  lambda m: "" if text[m.start() - 1].islower() and text[m.end()].islower() else m[0], text)


def _docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(BytesIO(data)) as z:
            if sum(f.file_size for f in z.infolist()) > DOCX_MAX_UNPACKED_BYTES:
                raise PermanentJobError("The DOCX file is too large when unpacked")
        blocks = []
        for item in docx.Document(BytesIO(data)).iter_inner_content():  # in reading order
            if isinstance(item, Table):
                blocks.append("\n".join(" | ".join(c.text.strip() for c in row.cells) for row in item.rows))
                continue
            style = (item.style.name or "") if item.style else ""
            heading = re.fullmatch(r"Heading (\d)", style)
            prefix = "#" * min(int(heading[1]), 6) + " " if heading and item.text.strip() else ""
            blocks.append(prefix + item.text)
        return "\n\n".join(blocks)
    except PermanentJobError:
        raise
    except Exception as e:  # noqa: BLE001 - not a zip, not a Word file, broken XML, ...
        raise PermanentJobError("The DOCX file could not be read") from e


def _decode(data: bytes) -> str:
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _strip_running_lines(pages: list[Page]) -> list[Page]:
    """Drop the first/last line of each page if it repeats across most pages
    (headers, footers, "Page 3 of 10"). Digits are ignored when comparing."""
    if len(pages) < RUNNING_LINE_MIN_PAGES:
        return pages

    def normalized(line: str) -> str:
        return re.sub(r"\d+", "#", line.strip())

    split = [[line for line in p.text.splitlines() if line.strip()] for p in pages]
    threshold = len(pages) * RUNNING_LINE_SHARE
    first = Counter(normalized(lines[0]) for lines in split if lines)
    last = Counter(normalized(lines[-1]) for lines in split if lines)

    result = []
    for page, lines in zip(pages, split):
        text = page.text.strip()
        # Keep a page's only line: it may be content.
        if len(lines) > 1 and first[normalized(lines[0])] > threshold:
            text = text.removeprefix(lines[0].strip())
        if len(lines) > 1 and last[normalized(lines[-1])] > threshold:
            text = text.removesuffix(lines[-1].strip())
        result.append(Page(page.number, text))
    return result
