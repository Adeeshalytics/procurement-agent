"""Low-level PDF reading: words with positions and weight, grouped into lines and cells.

Nothing here knows about tenders. Lines are split into "segments" wherever the gap between
two words is much wider than a space, which is how table columns show up in text PDFs.
Running headers and footers (lines repeated near the top or bottom of most pages) are dropped.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

COLUMN_GAP = 6.0  # points; a space at 7-10 pt is about 2-3 pt, table padding is 12 pt
LINE_TOLERANCE = 2.0  # points between word tops on one line
EDGE_BAND = 0.08  # top and bottom share of the page checked for running headers and footers


@dataclass
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    bold: bool


@dataclass
class Segment:
    words: list[Word]

    @property
    def x0(self) -> float:
        return self.words[0].x0

    @property
    def x1(self) -> float:
        return self.words[-1].x1

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def bold(self) -> bool:
        return all(w.bold for w in self.words)


@dataclass
class Line:
    page: int
    top: float
    words: list[Word]
    segments: list[Segment] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x0(self) -> float:
        return self.words[0].x0


@dataclass
class Page:
    number: int
    width: float
    height: float
    lines: list[Line]

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


def _segments(words: list[Word]) -> list[Segment]:
    out: list[Segment] = []
    for w in words:
        if out and w.x0 - out[-1].words[-1].x1 < COLUMN_GAP:
            out[-1].words.append(w)
        else:
            out.append(Segment([w]))
    return out


def _lines(page_no: int, words: list[Word]) -> list[Line]:
    lines: list[Line] = []
    for w in sorted(words, key=lambda w: (round(w.top, 1), w.x0)):
        if lines and abs(w.top - lines[-1].top) <= LINE_TOLERANCE:
            lines[-1].words.append(w)
        else:
            lines.append(Line(page_no, w.top, [w]))
    for line in lines:
        line.words.sort(key=lambda w: w.x0)
        line.segments = _segments(line.words)
    return lines


def _shape(text: str) -> str:
    return re.sub(r"\d+", "#", text)


def read_pdf(path: Path) -> list[Page]:
    pages: list[Page] = []
    with pdfplumber.open(path) as pdf:
        for number, p in enumerate(pdf.pages, start=1):
            raw = p.extract_words(keep_blank_chars=False, use_text_flow=False, extra_attrs=["fontname"])
            words = [
                Word(w["text"], w["x0"], w["x1"], w["top"], w["bottom"], "Bold" in w["fontname"]) for w in raw
            ]
            pages.append(Page(number, p.width, p.height, _lines(number, words)))
    return _drop_running_lines(pages)


def _drop_running_lines(pages: list[Page]) -> list[Page]:
    """Remove lines near the page edge whose text (digits ignored) repeats on most pages."""

    def edge(page: Page, line: Line) -> bool:
        return line.top < page.height * EDGE_BAND or line.top > page.height * (1 - EDGE_BAND)

    counts = Counter(_shape(line.text) for page in pages for line in page.lines if edge(page, line))
    repeated = {shape for shape, n in counts.items() if n >= max(2, len(pages) // 2)}
    for page in pages:
        page.lines = [ln for ln in page.lines if not (edge(page, ln) and _shape(ln.text) in repeated)]
    return pages


def normalise_space(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()
