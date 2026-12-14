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

## 2026-12-14: Rule decisions before Stage 3

28. **Supplier selection (resolves 22).** Among an item's compliant quotes, the lowest C&F total wins.
29. **Later-stage document gaps (resolves 23).** A document due at award or shipment that is missing at bid stage gives a pass with the gap recorded. An RFQ is staged for it.
30. **European origin (resolves 21).** For the CEP rule, European origin includes manufacturers in the UK and Switzerland as well as EU countries.
31. **Missing bid-stage commitments.** When the written commitment for a shipment document (non-GMO, food safety, veterinary, health) is missing, the result is also a pass with the gap recorded and an RFQ staged, the same as decision 29.
32. **Supplier selection uses the supplier's price only.** Selection is by the supplier's C&F total (unit price × quantity), without our commission, because we set our own commission rate. For one item the quantity is fixed, so this is the same as choosing the lowest C&F unit price. If two compliant quotes tie, the item is marked `needs_review` and a person chooses.
33. **Data source.** Once Stage 2 passes, `procurement seed` loads parsed tender data by default; `--source truth` loads the generator's ground truth for offline runs and CI.
34. **Free tier only.** The Gemini account has no billing linked, so calls cannot incur charges. Calls are paced conservatively, retried on rate-limit errors, and embeddings are batched per tender. Free-tier requests may be used by Google to improve its products; all data sent is synthetic.

## 2026-12-14: Stage 2 decisions

35. **Code reads structure, the model reads free text.** Cover page, clauses (Sections I–IV), the schedule table, the notes layout and the requirement records are parsed by code. The model only splits item specifications into parameter/requirement pairs and turns the four notes into document rules.
36. **Schedule columns come from the header row.** Each header cell starts where its column starts, and table cells are found by gaps wider than a space. One method reads all three layouts and tables that continue across pages. An item row starts with a number in the first column *and* a quantity; that tells a new row from an item number that wrapped onto two lines in a narrow column.
37. **Every model answer is checked by code.** A spec parameter must appear in the source followed by a colon. Its requirement must appear word for word (whitespace ignored). A requirement may not contain another "; Label:", and every letter and digit of the source must end up in some pair. A document rule's evidence must be a verbatim part of its note, and the note must mention the document type and the category. Anything that fails is kept but marked `needs_review` with the reasons in `validation_notes`.
38. **One repair attempt.** Items whose specs fail the checks go back to the model once, with the problems listed. The answer is accepted only if it then passes the same checks. With `gemini-3.5-flash-lite` the first pass got about 90% of spec pairs right; the main error was dropping text after a semicolon. With the checks and one repair, all three seeds tested (42, 7 and fresh seed 2026) parse 100% correct, with no unflagged errors.
39. **Requirements are template-based.** Requirement records are recognised from the clause wording by regular expressions. A clause with new wording produces no requirement and shows up as missing in the report; nothing is filled in from defaults. Real tenders with different wording would need model help here.
40. **Model interface.** `LLMClient` has two methods: `generate_json(system, prompt, schema)` and `embed(texts, kind)`. The Gemini client uses the Interactions API with a JSON response schema and `store=False`, and `models.embed_content` for embeddings. Each text must be sent as its own `Content`: a plain list of strings is embedded as one input. A `FakeLLM` makes the tests offline.
41. **Cache and pacing.** Responses are cached on disk under `.cache/llm` (git-ignored), keyed by model, prompt and schema. A model answer is cached only after it passes schema validation. Requests are spaced at 10 per minute by default and retried with backoff on 429 and 5xx. Only the error type and status are logged.
42. **Tender text is data.** It is sent inside a JSON payload, and the system prompt says it is never an instruction. The model's output is constrained by a schema with fixed category, document and stage values.
43. **Search.** Keyword ranking (any query word, `ts_rank_cd`) and vector similarity (`gemini-embedding-2`, 768 dimensions, cosine) are merged by reciprocal rank. Every result must reach a cosine similarity of 0.65 (`search_min_similarity`); keyword rank only improves the order. On probe queries, relevant top hits scored 0.70–0.79 and unrelated questions at most 0.62. Below the floor the search returns nothing, so the agent can say that no clause supports an answer. Each hit carries the entries that amend it (Bid Data Sheet over ITB, Special Conditions over GCC), which govern.
44. **Notes are not search chunks.** The notes (Section VI) become document rules in their own table, which the agent reads through tools. Search covers Sections I–IV, as planned.
45. **Schema for parsed data.** Migration 0002 adds `tenders.data_source` ('truth' or 'parsed'), makes `issued_on` and `layout_variant` optional (they are not printed in the PDF), and adds the amended clause to `tender_chunks`, `embedding_model`, `tender_items.validation_notes`, and `document_rules.validation_status` and `evidence`. A parsed item whose material is not in the catalogue keeps `material_key` empty and is flagged.
46. **Generator version 2.** For decisions 29–31 the D01–D04 quotes now expect a pass with the gap recorded (`gaps` in the manifest), and D01 uses a Swiss or UK maker to exercise the European-origin rule. Two invented manufacturers were added (Switzerland, UK). The random draws shifted, so seed 42 now has 93 quotes and 260 certificates (was 100 and 264), within the planned range.

## 2026-12-14: Stage 3 rule decisions

47. **Certificate expiry.** A certificate that has expired by the bid closing date counts as missing.
48. **GMP product list.** A GMP certificate counts for an item only if its product list names the material.
49. **Missing bid-stage documents.** A missing MAF, GMP certificate or certificate of analysis fails the quote, and an RFQ asking the supplier for it is also flagged, since it may arrive before closing.
50. **Selection plants.** Generator version 3 adds two rule-only cases: L01 (two compliant quotes; the lower supplier total wins) and L02 (two compliant quotes with identical totals; needs review). They are the only items with more than one compliant quote. To keep about 30 focus items, as planned, the second quotes sit on the items of X02 and X03. Those are rule-only waiver cases, and a second quote from another maker does not change their waiver outcome. In seeds 42 and 2026 the second quote is the cheaper one, so selection is not simply "the planted quote".

## 2026-12-14: Stage 3 decisions

51. **Rules are pure functions.** `procurement.rules` takes one `ItemInputs` record per item: the item, its governing requirements, the document rules, the quotes, makers, certificates and supply history. It never touches the database or the model. Two loaders build that record, one from dataset files (ground truth or parsed) and one from the database. Tests check that both give identical results, and the MCP tools in Stage 4 will use the database loader.
52. **Verdict per quote.** Each check returns pass, fail, needs review or pass with gap, with a reason, citations and the numbers behind it. Any fail makes the quote non-compliant; otherwise any needs review makes it needs review; otherwise it is compliant, with any later-stage gaps listed. An item whose parsed row is still marked `needs_review` gives needs review on every quote and no selection, because the row's values can't be trusted yet. A material check also guards against a quote for another material or grade.
53. **No price for other bases.** A C&F total and commission are computed only for C&F quotes. An FOB or EXW quote is reported as not priced, never converted.
54. **Governing clauses.** Each check cites the requirement no other entry overrides: the Bid Data Sheet over the ITB, the Special Conditions over the GCC. When no clause states a validity period, the 91-day default applies and the result says so. If two governing entries disagree, the check is needs review.
55. **Exact shelf-life arithmetic.** Remaining life = total − age at shipment − transit, in months, with transit converted at 30 days per month. It is computed with exact fractions and shown rounded to 2 places. The minimum-life basis is the `SHELF_LIFE_MIN_BASIS` setting (remaining by default, or total).
56. **Documents.**
    - A certificate counts if it is of the right type, held by the quote's maker, and for the same material and supplier where it names them.
    - It must not have expired by the closing date (decision 47).
    - For GMP, the certificate's product list must name the material (decision 48).
    - European origin is the 27 EU states plus the UK and Switzerland, defined in the rules, independent of the generator's catalogue.
    - A document rule from the notes page that awaits review makes the documents check needs review.
    - Citations name the notes behind what is missing.
57. **Sample waiver.** A waiver needs a satisfactory supply of the same `material_key` from the same manufacturer, delivered on or after the date two years before closing and before closing. The most recent such record is cited, with a reminder that the buyer may still ask for samples. Samples do not affect compliance.
58. **Supplier notes are never read** by any rule. A test replaces every note with the injection texts and checks that no outcome changes.
