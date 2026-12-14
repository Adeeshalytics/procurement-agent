"""Clause retrieval: keyword ranking plus vector similarity, merged by reciprocal rank.

A result carries its clause number, section, page and text. When a Bid Data Sheet or
Special Conditions entry amends the clause, the entry is attached and marked as governing.
Every result must reach a minimum vector similarity; keyword rank only improves the order.
If nothing is similar enough the result is empty, so the agent can say that no clause
supports an answer.
"""

from dataclasses import dataclass, field

from sqlalchemy import Connection, Engine, bindparam, select, text, update

from procurement.config import get_settings
from procurement.db import models as m
from procurement.llm.base import LLMClient

RRF_K = 60
CANDIDATES = 20
SECTION_NAMES = {
    "I": "Instructions to Bidders",
    "II": "Bid Data Sheet",
    "III": "General Conditions of Contract",
    "IV": "Special Conditions of Contract",
}


def chunk_text(section: str, clause_no: str, heading: str, body: str) -> str:
    return f"{SECTION_NAMES[section]} {clause_no} - {heading}. {body}"


def index_chunks(engine: Engine, llm: LLMClient, tender_id: str | None = None) -> int:
    """Embed every chunk that has no embedding from the current model. Returns the count embedded."""
    with engine.connect() as conn:
        query = select(m.TenderChunk).where(
            (m.TenderChunk.embedding.is_(None)) | (m.TenderChunk.embedding_model != llm.embedding_model)
        )
        if tender_id:
            query = query.where(m.TenderChunk.tender_id == tender_id)
        rows = conn.execute(query.order_by(m.TenderChunk.chunk_id)).all()
    if not rows:
        return 0
    vectors = llm.embed(
        [chunk_text(r.section, r.clause_no, r.heading, r.text) for r in rows], kind="document"
    )
    stmt = (
        update(m.TenderChunk)
        .where(m.TenderChunk.chunk_id == bindparam("cid"))
        .values(embedding=bindparam("vec"), embedding_model=llm.embedding_model)
    )
    with engine.begin() as conn:
        conn.execute(stmt, [{"cid": r.chunk_id, "vec": v} for r, v in zip(rows, vectors, strict=True)])
    return len(rows)


@dataclass
class Hit:
    tender_id: str
    section: str
    clause_no: str
    heading: str
    text: str
    page: int
    score: float
    keyword_rank: int | None
    vector_rank: int | None
    similarity: float | None
    amends: dict | None = None  # the clause this entry amends
    amended_by: list[dict] = field(default_factory=list)  # entries that amend this clause and govern it

    def citation(self) -> str:
        return f"Section {self.section}, {self.clause_no} (page {self.page})"


def _clause_dict(row) -> dict:
    return {
        "section": row.section,
        "clause_no": row.clause_no,
        "heading": row.heading,
        "text": row.text,
        "page": row.page,
    }


# Any query word may match (OR), ranked by cover density. Stop words alone give no keyword hits.
KEYWORD_SQL = text(
    """
    WITH query AS (
        SELECT replace(plainto_tsquery('english', :q)::text, '&', '|')::tsquery AS q
    )
    SELECT chunk_id, ts_rank_cd(tsv, query.q) AS rank
    FROM tender_chunks, query
    WHERE tender_id = :tender_id AND numnode(query.q) > 0 AND tsv @@ query.q
    ORDER BY rank DESC, chunk_id
    LIMIT :n
    """
)


def search(
    conn: Connection,
    llm: LLMClient,
    tender_id: str,
    query: str,
    *,
    k: int = 5,
    min_similarity: float | None = None,
) -> list[Hit]:
    if min_similarity is None:
        min_similarity = get_settings().search_min_similarity
    keyword = [
        r.chunk_id for r in conn.execute(KEYWORD_SQL, {"q": query, "tender_id": tender_id, "n": CANDIDATES})
    ]
    qvec = llm.embed([query], kind="query")[0]
    distance = m.TenderChunk.embedding.cosine_distance(qvec)
    vector_rows = conn.execute(
        select(m.TenderChunk.chunk_id, (1 - distance).label("sim"))
        .where(m.TenderChunk.tender_id == tender_id, m.TenderChunk.embedding.is_not(None))
        .order_by(distance, m.TenderChunk.chunk_id)
        .limit(CANDIDATES)
    ).all()
    similarity = {r.chunk_id: float(r.sim) for r in vector_rows}
    vector = [r.chunk_id for r in vector_rows]

    scores: dict[int, float] = {}
    for ranks in (keyword, vector):
        for rank, cid in enumerate(ranks, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (RRF_K + rank)
    kw_set = set(keyword)
    eligible = [cid for cid in scores if similarity.get(cid, 0.0) >= min_similarity]
    top = sorted(eligible, key=lambda c: (-scores[c], c))[:k]
    if not top:
        return []

    chunks = {
        r.chunk_id: r for r in conn.execute(select(m.TenderChunk).where(m.TenderChunk.tender_id == tender_id))
    }
    by_clause = {(r.section, r.clause_no): r for r in chunks.values()}
    hits = []
    for cid in top:
        r = chunks[cid]
        hit = Hit(
            tender_id=tender_id,
            section=r.section,
            clause_no=r.clause_no,
            heading=r.heading,
            text=r.text,
            page=r.page,
            score=round(scores[cid], 6),
            keyword_rank=keyword.index(cid) + 1 if cid in kw_set else None,
            vector_rank=vector.index(cid) + 1 if cid in similarity else None,
            similarity=round(similarity[cid], 4) if cid in similarity else None,
        )
        if r.amends_section:
            original = by_clause.get((r.amends_section, r.amends_clause_no))
            hit.amends = (
                _clause_dict(original)
                if original
                else {"section": r.amends_section, "clause_no": r.amends_clause_no}
            )
        hit.amended_by = [
            _clause_dict(a)
            for a in chunks.values()
            if (a.amends_section, a.amends_clause_no) == (r.section, r.clause_no)
        ]
        hits.append(hit)
    return hits
