"""Split a tender into sections and parse the clauses of Sections I-IV by code.

Handles the numbering styles seen in the documents: "18.1", "ITB 18.1" / "GCC 9.1" in the
general sections, and Bid Data Sheet / Special Conditions entries laid out either as a bold
heading followed by "ITB 18.1 - text", or as a three-column table (number, heading, text).
"""

import re
from dataclasses import dataclass, field

from procurement.generator.schema import ClauseRec
from procurement.parsing.pdftext import COLUMN_GAP, Line, Page, Word, _segments, normalise_space

SECTION_RE = re.compile(r"^Section (I|II|III|IV|V|VI) - (.+)$")
CLAUSE_NO_RE = re.compile(r"^(?:(ITB|GCC)\s+)?(\d+\.\d+)$")
AMENDED_SECTION = {"II": "I", "IV": "III"}
PREFIX_FOR = {"II": "ITB", "IV": "GCC"}
SMALL_WORDS = {"a", "an", "and", "as", "at", "by", "for", "in", "of", "on", "or", "the", "to"}


class ParseError(RuntimeError):
    pass


@dataclass
class Sections:
    cover: list[Line] = field(default_factory=list)
    body: dict[str, list[Line]] = field(default_factory=dict)
    titles: dict[str, str] = field(default_factory=dict)


def split_sections(pages: list[Page]) -> Sections:
    out = Sections()
    current: list[Line] = out.cover
    for page in pages:
        for line in page.lines:
            m = SECTION_RE.match(line.text)
            if m and all(w.bold for w in line.words):
                code = m.group(1)
                if code in out.body:
                    raise ParseError(f"Section {code} appears twice")
                out.titles[code] = m.group(2)
                current = out.body[code] = []
                continue
            current.append(line)
    missing = [c for c in ("I", "II", "III", "IV", "V", "VI") if c not in out.body]
    if missing:
        raise ParseError(f"sections not found: {', '.join(missing)}")
    return out


def title_case(text: str) -> str:
    """Turn an all-capitals heading into title case; leave mixed case alone."""
    if text != text.upper():
        return text
    words = text.lower().split()
    return " ".join(w if (i and w in SMALL_WORDS) else w[:1].upper() + w[1:] for i, w in enumerate(words))


def _group_heading(text: str) -> str:
    text = re.sub(r"^(Clause\s+)?\d+\s*[.\-]\s*", "", text.strip())
    return title_case(text.strip(" -"))


def _leading_number(words: list[Word]) -> tuple[str | None, list[Word]]:
    """A clause starts with bold words forming a clause number."""
    bold: list[Word] = []
    for w in words:
        if not w.bold:
            break
        bold.append(w)
    for n in range(min(2, len(bold)), 0, -1):
        candidate = " ".join(w.text for w in bold[:n])
        if CLAUSE_NO_RE.match(candidate):
            return candidate, words[n:]
    return None, words


@dataclass
class _Draft:
    section: str
    clause_no: str
    page: int
    heading: list[str]
    text: list[str]
    heading_x: float | None = None
    text_x: float | None = None


def parse_clauses(sections: Sections) -> list[ClauseRec]:
    clauses: list[ClauseRec] = []
    for code in ("I", "II", "III", "IV"):
        clauses.extend(_parse_section(code, sections.body[code]))
    return clauses


def _parse_section(code: str, lines: list[Line]) -> list[ClauseRec]:
    out: list[ClauseRec] = []
    group = ""  # running group heading (Sections I and III)
    pending: list[str] = []  # bold heading lines above an entry (Sections II and IV)
    draft: _Draft | None = None
    prev_heading_line = False

    def finish():
        nonlocal draft
        if draft is None:
            return
        no = draft.clause_no
        amends = None
        if code in AMENDED_SECTION:
            m = CLAUSE_NO_RE.match(no)
            if not m or m.group(1) != PREFIX_FOR[code]:
                raise ParseError(f"Section {code} entry without {PREFIX_FOR[code]} reference: {no}")
            amends = (AMENDED_SECTION[code], m.group(2))
        else:
            no = CLAUSE_NO_RE.match(no).group(2)  # drop an ITB/GCC prefix in Sections I and III
        out.append(
            ClauseRec(
                section=code,
                clause_no=no,
                heading=normalise_space(" ".join(draft.heading)),
                text=normalise_space(" ".join(draft.text)).lstrip("- ").strip(),
                page=draft.page,
                amends=amends,
            )
        )
        draft = None

    for line in lines:
        number, rest = _leading_number(line.words)
        if number:
            finish()
            draft = _Draft(code, number, line.page, [], [])
            rest_segments = _segments(rest)
            table_row = code in AMENDED_SECTION and len(rest_segments) >= 2
            if table_row:
                draft.heading_x, draft.text_x = rest_segments[0].x0, rest_segments[1].x0
                draft.heading.append(rest_segments[0].text)
                draft.text.extend(s.text for s in rest_segments[1:])
            else:
                draft.heading = [group] if code not in AMENDED_SECTION else [" ".join(pending)]
                draft.text.append(" ".join(w.text for w in rest))
            pending = []
            prev_heading_line = False
            continue

        if all(w.bold for w in line.words):  # a group label or an entry heading
            finish()
            if code in AMENDED_SECTION:
                pending = (pending if prev_heading_line else []) + [line.text]
            else:
                group = (
                    _group_heading(line.text)
                    if not prev_heading_line
                    else _group_heading(f"{group} {line.text}")
                )
            prev_heading_line = True
            continue

        prev_heading_line = False
        if draft is None:
            continue
        if draft.text_x is not None:  # continuation of a table row: place each cell by position
            for seg in _segments(line.words):
                to_heading = abs(seg.x0 - draft.heading_x) < abs(seg.x0 - draft.text_x)
                (draft.heading if to_heading else draft.text).append(seg.text)
        else:
            draft.text.append(line.text)
    finish()
    if not out:
        raise ParseError(f"no clauses found in Section {code}")
    return out


__all__ = ["COLUMN_GAP", "ParseError", "Sections", "parse_clauses", "split_sections", "title_case"]
