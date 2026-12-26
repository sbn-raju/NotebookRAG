"""Extraction and chunking. Needs no running services."""

from io import BytesIO

import docx
import pytest

from src.services.messaging import PermanentJobError
from src.workers.pipeline.chunk import MAX_TOKENS, chunk_pages, count_tokens
from src.workers.pipeline.extract import Page, clean, extract

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def make_pdf(pages: list[list[str]]) -> bytes:
    """Minimal PDF with one text line per string."""
    n = len(pages)
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Count {n} /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(n))}] >>".encode(),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, lines in enumerate(pages):
        stream = ("BT /F1 12 Tf 14 TL 50 750 Td " + " ".join(f"({t}) Tj T*" for t in lines) + " ET").encode()
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * i} 0 R "
                       "/Resources << /Font << /F1 3 0 R >> >> >>".encode())
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, obj)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, xref)


def test_pdf_keeps_page_numbers_and_drops_headers_and_footers():
    names = ["alpha", "beta", "gamma", "delta"]
    data = make_pdf([["Annual Report", f"About {t}.", f"Page {i}"] for i, t in enumerate(names, start=1)])
    pages = extract(data, "application/pdf")
    assert pages == [Page(i, f"About {t}.") for i, t in enumerate(names, start=1)]


def test_docx_headings_and_tables_in_order():
    d = docx.Document()
    d.add_heading("Results", level=2)
    d.add_paragraph("Before the table.")
    table = d.add_table(rows=1, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Revenue", "10"
    d.add_paragraph("After the table.")
    buffer = BytesIO()
    d.save(buffer)
    [page] = extract(buffer.getvalue(), DOCX)
    assert page.text == "## Results\n\nBefore the table.\n\nRevenue | 10\n\nAfter the table."


@pytest.mark.parametrize("data", ["héllo".encode(), "héllo".encode("utf-8-sig"), "héllo".encode("utf-16"),
                                  "héllo".encode("cp1252")])
def test_text_encodings(data):
    assert extract(data, "text/plain") == [Page(None, "héllo")]


@pytest.mark.parametrize(("data", "mime", "message"), [
    (b"hello", "application/pdf", "not a valid PDF"),
    (b"%PDF-1.4 garbage", "application/pdf", "could not be read"),
    (make_pdf([[]]), "application/pdf", "No text found"),
    (b"hello", DOCX, "could not be read"),
    (b" \n ", "text/plain", "No text found"),
])
def test_bad_files_fail_permanently(data, mime, message):
    with pytest.raises(PermanentJobError, match=message):
        extract(data, mime)


def test_chunks_are_bounded_overlap_and_lose_nothing():
    sentences = [f"Sentence number {i} says something about topic {i % 7}." for i in range(400)]
    pages = [Page(1, " ".join(sentences[:200])), Page(2, " ".join(sentences[200:]))]
    chunks = chunk_pages(pages)
    assert len(chunks) > 2 and [c.index for c in chunks] == list(range(len(chunks)))
    assert all(c.token_count == count_tokens(c.text) <= MAX_TOKENS for c in chunks)
    assert all(any(s in c.text for c in chunks) for s in sentences)
    for a, b in zip(chunks, chunks[1:]):
        assert b.text.split(". ")[0] in a.text
    assert chunks[0].page == 1 and chunks[-1].page == 2


def test_heading_starts_a_new_chunk():
    body = "This sentence fills up the section. " * 40
    chunks = chunk_pages([Page(None, f"# One\n{body}\n# Two\n{body}")])
    assert [c.text.split("\n")[0] for c in chunks] == ["# One", "# Two"]


@pytest.mark.parametrize("text", ["x" * 100_000, "漢字" * 5_000, "a,b,c\n" * 5_000])
def test_text_without_sentences_is_still_split(text):
    chunks = chunk_pages([Page(None, text)])
    assert len(chunks) > 1 and all(c.token_count <= MAX_TOKENS for c in chunks)


def test_pdf_artifacts_are_repaired():
    assert clean("\ufb01nance\u200b cafe\u0301 10\u00b2") == "finance caf\u00e9 10\u00b2"
    [page] = extract(make_pdf([["The infor-", "mation of Jean-", "Paul, pages 10-", "20."]]), "application/pdf")
    assert page.text == "The information of Jean-\nPaul, pages 10-\n20."
