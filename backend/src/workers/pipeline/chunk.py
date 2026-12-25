"""Pages → overlapping chunks of up to MAX_TOKENS tokens.

Text is cut into sentences, which are packed into chunks. A chunk ends when it
is full or when a new heading starts. Consecutive chunks of the same section
overlap, so a passage cut at a boundary is still whole in one of them.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

import tiktoken

from src.workers.pipeline.extract import Page

MAX_TOKENS = 700
OVERLAP_TOKENS = 100
MIN_SECTION_TOKENS = 200  # don't start a new chunk at a heading before this size
MAX_UNIT_TOKENS = 200     # longer "sentences" (tables, code, lists) are split further

_PARAGRAPH = re.compile(r"\n\s*\n|\n(?=#{1,6} )")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|(?<=[。！？।])\s*")
_HEADING = re.compile(r"#{1,6} ")


@dataclass(frozen=True)
class Chunk:
    index: int
    page: int | None  # where the chunk's new (non-overlap) text starts
    text: str
    token_count: int


@dataclass(frozen=True)
class _Unit:
    text: str
    tokens: int
    page: int | None
    separator: str  # what joins it to the previous unit
    heading: bool


@lru_cache
def _encoding() -> tiktoken.Encoding:
    # Used by the text-embedding-3 models. Downloaded and cached on first use.
    return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    return len(_encoding().encode_ordinary(text))


def chunk_pages(pages: list[Page]) -> list[Chunk]:
    """Synchronous and CPU-bound: run in a thread."""
    chunks: list[Chunk] = []
    current: list[_Unit] = []
    overlap = 0  # how many leading units of `current` repeat the previous chunk
    tokens = 0

    def flush() -> None:
        text = "".join((u.separator if i else "") + u.text for i, u in enumerate(current))
        chunks.append(Chunk(len(chunks), current[overlap].page, text, count_tokens(text)))

    for unit in _units(pages):
        new_section = unit.heading and tokens >= MIN_SECTION_TOKENS
        if len(current) > overlap and (new_section or tokens + unit.tokens > MAX_TOKENS):
            flush()
            current = [] if new_section else _tail(current)
            overlap = len(current)
            tokens = sum(u.tokens for u in current)
        current.append(unit)
        tokens += unit.tokens
    if len(current) > overlap:
        flush()
    return chunks


def _tail(units: list[_Unit]) -> list[_Unit]:
    """The last units that fit in the overlap."""
    total = 0
    for i in range(len(units) - 1, -1, -1):
        total += units[i].tokens
        if total > OVERLAP_TOKENS:
            return units[i + 1:]
    return []  # everything fits: repeating the whole chunk adds nothing


def _units(pages: list[Page]) -> Iterator[_Unit]:
    for page in pages:
        for paragraph in _PARAGRAPH.split(page.text):
            separator = "\n\n"
            for sentence in _SENTENCE.split(paragraph):
                for piece in _split_long(sentence):
                    heading = separator == "\n\n" and bool(_HEADING.match(piece))
                    # +1 for the separator, so a chunk never exceeds MAX_TOKENS.
                    yield _Unit(piece, count_tokens(piece) + 1, page.number, separator, heading)
                    separator = " "


def _split_long(text: str) -> Iterator[str]:
    """Halve text at a line break or space until each piece is small enough."""
    text = text.strip()
    if not text:
        return
    # The length check comes first: tokenizing a very long unbroken run is slow.
    if len(text) <= MAX_UNIT_TOKENS * 10 and count_tokens(text) <= MAX_UNIT_TOKENS:
        yield text
        return
    middle = len(text) // 2
    for whitespace in ("\n", " "):
        cut = text.rfind(whitespace, 1, middle + 1)
        if cut > middle // 2:
            break
    else:
        cut = middle
    yield from _split_long(text[:cut])
    yield from _split_long(text[cut:])
