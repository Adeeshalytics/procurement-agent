"""Split the notes page into notes by code. Headings are the bold words after "Note N"."""

import re

from procurement.parsing.clauses import ParseError
from procurement.parsing.extract import Note
from procurement.parsing.pdftext import Line, normalise_space

NOTE_REF = re.compile(r"^Note\s+(\d+)\b")


def split_notes(lines: list[Line]) -> list[Note]:
    notes: list[dict] = []
    for line in lines:
        words = list(line.words)
        if len(words) >= 2 and words[0].bold and words[0].text == "Note" and words[1].bold:
            m = re.match(r"(\d+)", words[1].text)
            if m:
                notes.append({"ref": f"Note {m.group(1)}", "page": line.page, "heading": [], "text": []})
                tail = words[1].text[len(m.group(1)) :]
                words = words[2:]
                if tail.strip(" :-."):
                    notes[-1]["heading"].append(tail.strip(" :-"))
        if not notes:
            continue
        for w in words:
            notes[-1]["heading" if w.bold else "text"].append(w.text)
    if not notes:
        raise ParseError("no notes found")
    out = []
    for n in notes:
        heading = normalise_space(" ".join(n["heading"])).strip(" :-").rstrip(".").strip()
        heading = heading.lstrip(":- ").strip()
        out.append(
            Note(
                note_ref=n["ref"], heading=heading, text=normalise_space(" ".join(n["text"])), page=n["page"]
            )
        )
    return out
