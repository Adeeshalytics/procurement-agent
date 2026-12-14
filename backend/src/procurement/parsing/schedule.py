"""Parse the Schedule of Requirements (Section VI) by code.

Column positions come from the header row (each header cell starts where its column starts),
so the same method reads every layout and tables that continue across pages. Rows start
where the first column holds an item number. A full-width line that starts in the first
column without an item number is a spanning specification row.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from procurement.parsing.clauses import ParseError
from procurement.parsing.pdftext import Line, Segment, normalise_space

MONTHS = {
    m: i
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        start=1,
    )
}
MONTH_ABBR = {m[:3]: i for m, i in MONTHS.items()}

# Header label -> field. Checked in this order; the first match wins.
HEADER_FIELDS = (
    ("specification", "specs"),
    ("pharmacop", "grade"),
    ("shelf", "shelf_life"),
    ("sample", "sample"),
    ("transp", "transport"),
    ("delivery", "delivery"),
    ("qty", "quantity"),
    ("quantity", "quantity"),
    ("pack", "pack"),
    ("category", "category"),
    ("material", "material"),
    ("description", "material"),
)
REQUIRED = (
    "item_no",
    "material",
    "category",
    "pack",
    "quantity",
    "delivery",
    "transport",
    "shelf_life",
    "sample",
)
SPEC_ROW = re.compile(r"^Specifications?\s*[-:]\s*", re.IGNORECASE)


@dataclass
class RawRow:
    item_no: int
    page: int
    cells: dict[str, list[str]] = field(default_factory=dict)  # field -> text lines
    spec_lines: list[str] = field(default_factory=list)  # spanning specification row

    def cell(self, name: str) -> str:
        return normalise_space(" ".join(self.cells.get(name, [])))

    def cell_lines(self, name: str) -> str:
        return "\n".join(self.cells.get(name, []))


@dataclass
class Columns:
    starts: list[float]
    fields: list[str]
    header_fragments: set[str]

    def index(self, x: float) -> int:
        i = 0
        for n, start in enumerate(self.starts):
            if x + 2.0 >= start:
                i = n
        return i


def _is_item_start(line: Line, first_col: tuple[float, float]) -> bool:
    """An item row has its number in the first column and cells in at least two others."""
    first = line.segments[0]
    return (
        len(line.segments) >= 3
        and first_col[0] - 3.0 <= first.x0 < first_col[1]
        and re.fullmatch(r"\d{1,3}", first.text) is not None
    )


def _columns(header: list[Line]) -> Columns:
    segs: list[Segment] = sorted((s for ln in header for s in ln.segments), key=lambda s: s.x0)
    starts: list[float] = []
    labels: list[list[str]] = []
    for s in segs:
        if starts and abs(s.x0 - starts[-1]) <= 3.0:
            labels[-1].append(s.text)
        else:
            starts.append(s.x0)
            labels.append([s.text])
    fields: list[str] = []
    for n, parts in enumerate(labels):
        squashed = re.sub(r"\s+", "", " ".join(parts)).lower()
        name = next((f for key, f in HEADER_FIELDS if key in squashed), None)
        if name is None and n == 0:
            name = "item_no"
        fields.append(name or f"unknown_{n}")
    missing = [f for f in REQUIRED if f not in fields]
    if missing:
        raise ParseError(f"schedule header lacks columns: {', '.join(missing)}")
    return Columns(starts, fields, {s.text for s in segs})


def read_rows(lines: list[Line]) -> list[RawRow]:
    lines = [ln for ln in lines if ln.words]
    if not lines:
        raise ParseError("the schedule is empty")
    left = min(ln.x0 for ln in lines)
    first_item = next((i for i, ln in enumerate(lines) if _is_item_start(ln, (left, left + 3.0))), None)
    if first_item is None:
        raise ParseError("no item rows found in the schedule")
    cols = _columns(lines[:first_item])
    first_col_end = cols.starts[1] if len(cols.starts) > 1 else float("inf")
    first_col = (cols.starts[0], first_col_end)

    rows: list[RawRow] = []
    in_header = False
    number_open = False  # the item number may wrap onto the next line in a narrow column
    page = lines[0].page
    for line in lines[first_item:]:
        if line.page != page:  # a new page repeats the header row
            page, in_header = line.page, True
        if in_header:
            if all(s.text in cols.header_fragments for s in line.segments):
                continue
            in_header = False
        first = line.segments[0]
        in_first_col = first_col[0] - 3.0 <= first.x0 < first_col[1]
        rest = line.words[len(first.words) :]
        # An item's first line always fills the quantity cell; a wrapped item-number line never does.
        has_quantity = any(cols.fields[cols.index(w.x0)] == "quantity" for w in rest)
        if number_open and in_first_col and not has_quantity and re.fullmatch(r"\d{1,2}", first.text):
            rows[-1].item_no = int(f"{rows[-1].item_no}{first.text}")
            words = rest
        elif _is_item_start(line, first_col):
            rows.append(RawRow(int(first.text), line.page))
            words = line.words[len(first.words) :]
            number_open = True
        elif rows and (SPEC_ROW.match(line.text) or rows[-1].spec_lines) and line.x0 < first_col_end:
            rows[-1].spec_lines.append(SPEC_ROW.sub("", line.text))
            number_open = False
            continue
        elif rows:
            words = line.words
            number_open = False
        else:
            continue
        per_col: dict[str, list[str]] = {}
        for w in words:
            name = cols.fields[cols.index(w.x0)]
            per_col.setdefault(name, []).append(w.text)
        for name, parts in per_col.items():
            rows[-1].cells.setdefault(name, []).append(" ".join(parts))
    return rows


# ---------------------------------------------------------------- field parsers


def parse_quantity(text: str) -> Decimal | None:
    m = re.search(r"\d[\d,]*(?:\.\d+)?", text)
    if not m:
        return None
    try:
        return Decimal(m.group(0).replace(",", ""))
    except InvalidOperation:
        return None


DELIVERY_PATTERNS = (
    # Mar-2027: 1,800
    re.compile(r"(?P<mon>[A-Za-z]{3,9})-(?P<year>\d{4})\s*:\s*(?P<qty>\d[\d,]*)"),
    # March 2027 - 1800 kg
    re.compile(r"(?P<mon>[A-Za-z]{3,9})\s+(?P<year>\d{4})\s*-\s*(?P<qty>\d[\d,]*)"),
    # 2027-03 (1,800 kg)
    re.compile(r"(?P<year>\d{4})-(?P<monnum>\d{2})\s*\(\s*(?P<qty>\d[\d,]*)\s*kg\s*\)"),
)


def parse_delivery(text: str) -> list[tuple[str, Decimal]] | None:
    for pattern in DELIVERY_PATTERNS:
        found = list(pattern.finditer(text))
        if not found:
            continue
        out = []
        for m in found:
            if m.groupdict().get("monnum"):
                month = int(m.group("monnum"))
            else:
                name = m.group("mon").lower()
                month = MONTHS.get(name) or MONTH_ABBR.get(name[:3])
            if not month or not 1 <= month <= 12:
                return None
            out.append((f"{m.group('year')}-{month:02d}", Decimal(m.group("qty").replace(",", ""))))
        return out
    return None


def parse_shelf_life_years(text: str) -> int | None:
    m = re.search(r"(\d+)\s*(years?|yrs?|months?)", text, re.IGNORECASE)
    if not m:
        return None
    value = int(m.group(1))
    if m.group(2).lower().startswith("m"):
        return value // 12 if value % 12 == 0 else None
    return value


def parse_transport(text: str) -> str:
    squashed = re.sub(r"\s+", "", text).lower()
    return "air_only" if "aironly" in squashed else "unspecified"


CATEGORY_TERMS = (  # checked in order on the squashed, lower-case label
    ("activepharmaceutical", "api"),
    ("maize", "starch_maize"),
    ("corn", "starch_maize"),
    ("pre-gelatinised", "starch_pregelatinised"),
    ("pregelatinised", "starch_pregelatinised"),
    ("pregelatinized", "starch_pregelatinised"),
    ("otherstarch", "starch_other"),
    ("lactose", "lactose"),
    ("excipient-other", "excipient_other"),
)


def parse_category(text: str) -> str | None:
    squashed = re.sub(r"\s+", "", text).lower()
    return next((cat for term, cat in CATEGORY_TERMS if term in squashed), None)


def split_material(material: str, grade: str | None) -> tuple[str, str | None]:
    """Name and grade from "Name, Grade", "Name (Grade)" or separate cells."""
    if grade:
        return material, grade
    m = re.match(r"^(.*\S)\s*\(([^()]+)\)$", material)
    if m:
        return m.group(1), m.group(2)
    if ", " in material:
        name, grade = material.rsplit(", ", 1)
        return name, grade
    return material, None
