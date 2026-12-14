# Design decisions

Short records of decisions and why. Newest last.

## 2026-12-14: Plan review decisions

1. **Tender layout.** Six sections: I Instructions to Bidders, II Bid Data Sheet, III General Conditions, IV Special Conditions, V Forms, VI Schedule of Requirements and notes page. Clauses come from I–IV; II overrides I and IV overrides III. A fixed synthetic layout keeps parsing and the precedence rule testable.
2. **Bid security is out of scope.** It belongs to the bidder, not the supplier, and adds an exchange-rate problem without testing anything new. No column, table, rule, eval case, tool output or PDF clause.
3. **Stage 1 loads ground truth.** The generator's ground truth goes straight into the tables. Stage 2 parses the generated PDFs and is tested against that ground truth.
4. **Schema additions.** `materials` (stable `material_key` from name and grade), `manufacturers` (with country), `certificates` (type including MAF, holder, material, expiry), `supply_history.outcome`, `tender_items.validation_status`. `users` waits until Stage 7. The sample waiver and the certificate rules cannot be checked without these.
5. **Price.** Quotes are in USD. Total = C&F unit price × quantity. Commission is a percentage of the total (3% in synthetic data), shown separately and not added to it. `Decimal`, `ROUND_HALF_UP`, 2 places on each line total and commission.
6. **Shelf life.** Remaining = total − age at shipment − transit. Pass only if remaining ≥ 2/3 of total and remaining ≥ the item minimum. The basis of the minimum (remaining or total) is configurable; remaining is the default because it is stricter.
7. **Quote validity.** The threshold comes from the governing clause, with a default of 91 days. Some tenders override it. A quote that matches a misprinted form date one day short is `needs_review`; any other shortfall fails.
8. **Starch certificates** apply only to the maize/corn and pre-gelatinised starch categories, set by an explicit category field. Matching on the word "starch" would misclassify other starches.
9. **Sample waiver.** Same `material_key` and same manufacturer, supplied by us satisfactorily in the two years before closing.
10. **Data shape.** About 100 quotes clustered on about 30 focus items. RFQs are staged per item.
11. **Parsing split.** Code parses clauses and tables. The model handles free-text specifications and notes. Extraction accuracy is reported separately for each. PDF layouts vary so the parser is not fitted to one template.
12. **Architecture.** Next.js → FastAPI → agent loop → MCP server → PostgreSQL. The agent is an MCP client of a separate MCP server process. The agent loop calls the LLM API. FastAPI alone handles approvals and writes them to PostgreSQL directly, so no MCP tool can approve.
13. **LLM provider: Google Gemini**, through the `google-genai` SDK, behind a small model interface so models can be switched or compared. Embeddings use `gemini-embedding-2` at 768 dimensions, which fits pgvector's HNSW index limit. Responses are cached during development; eval runs bypass the cache and are paced to stay within rate limits.
14. **Public demo.** Recorded runs by default; live runs behind a rate limit and a spending cap.

## 2026-12-14: Stage 1 decisions

15. **Shelf-life units are months.** Remaining = total − age at shipment − transit days ÷ 30, computed exactly with no rounding. The minimum is years × 12, and the 2/3 test is 3 × remaining ≥ 2 × total. Converting to days would make a 36-month shelf life fail a 3-year minimum.
16. **Approval is enforced in the database too.** The MCP server's role (`pa_mcp`) may read data and insert drafts, and nothing else. Only FastAPI's role (`pa_api`) may record approvals and change draft status. Triggers keep new drafts at `pending_approval` version 1, require an approval row for the draft's current version before it becomes approved or rejected, and bump the version and reset to pending when content is edited. A bug in application code therefore cannot approve anything.
17. **The commission rate is a setting** (`agent_commission_rate`, default 0.03), not a column on tenders or suppliers.
18. **Enumerations are text columns with CHECK constraints**, not PostgreSQL enum types, so later migrations stay simple. Money is `NUMERIC(14,4)` for unit prices and is read back as `Decimal`.
19. **One clause is one retrieval chunk.** `tender_chunks` holds Sections I–IV with section, clause number, heading and page, a generated full-text column (GIN index), and a 768-dimension embedding with an HNSW index. Embeddings stay empty until Stage 2.
20. **Certificates versus commitments.** Certificates on file (MAF, GMP, CoA, DMF, CEP) live in `certificates`. The MAF is issued per manufacturer, supplier and material. Shipment documents (non-GMO, food safety, veterinary, health) are batch-specific, so at bid stage a quote carries only written commitments in `quotes.commitments`.
21. **"European origin" means an EU manufacturer.** The generator places API makers only in EU countries or clearly outside Europe, so the UK/Switzerland ambiguity never arises in the data. Stage 3 should still decide how to treat it.
22. **Planted cases avoid the supplier-selection question.** No item has more than one fully compliant quote. Every other quote on a focus item ("distractor") has exactly one known defect. The plan does not yet say how to choose between two compliant quotes; that rule is needed before Stage 3.
23. **Award-stage document gaps are recorded as gaps, not as pass or fail.** The manifest lists the missing document, its due stage and the stage at which the gap matters. Stage 3 decides how a gap maps to pass, fail or needs review.
24. **Expected results are computed independently.** The generator's `expect` module and the tests recompute outcomes separately from the Stage 3 rules engine, so rule tests compare two implementations.
25. **Deterministic output across platforms.** One seeded RNG, no set iteration, reportlab in invariant mode, sorted JSON with LF line endings. The same seed gives byte-identical files on Windows and in the Linux container.
26. **PDF layouts.** Three variants (A, B, C) differ in clause numbering (`18.1` vs `ITB 18.1`, number-in-margin tables), schedule shape (portrait grid, landscape with separate grade column, item row plus specification row), units (years, months, "yrs") and notes layout (inline, two-column table, heading separated from rule). Every PDF carries a synthetic-data disclaimer on the cover.
27. **The loader refuses to replace data under workflow rows.** It replaces all reference and tender data in one transaction, but stops if any drafts, approvals or agent runs exist, so it can never silently discard approval history.
