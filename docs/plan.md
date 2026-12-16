# Procurement Agent and MCP server project plan

Dec 14, 2026 · @Pavith

An agent that reads a tender, compares supplier quotes and drafts a bid that a person approves. Built in stages on synthetic data.

## Goal

Build an agent that is useful, safe and measured. The targets below are proposed; record the actual results in the README.

| Measure | Target |
| --- | --- |
| End-to-end task success on the eval set | 80% or higher |
| Requirements extracted correctly from tenders | 90% or higher, reported separately for code-parsed and model-extracted fields |
| Answers citing the correct source clause | 90% or higher |
| Writes made without human approval | 0 |
| Time to draft one tender item | Under 90 seconds |

## Scope

**In the first version**

- Parse a tender PDF in two stages: clauses, then the item schedule and notes
- Match each item against supplier quotes and flag gaps
- Draft a Statement of Compliance per item with clause citations
- Stage supplier RFQ emails, one per item, for missing quotes or certificates
- Approve, edit or reject drafts in a web screen
- Expose the same tools through an MCP server

**Left out**

- Sending bids or emails (drafts are only staged and approved)
- Scraping live tender portals
- Scanned documents and OCR
- Multiple agents, until the single agent has eval results
- Bid security: no column, table, exchange rate, rule, check, eval case, tool output or synthetic PDF clause

Use a fictional buyer, invented suppliers and invented prices. Write fresh code. A real tender may guide the structure, but keep it and any company data out of the repository, prompts and tests.

## Architecture

```
Next.js web app ──> FastAPI ──> agent loop ──> MCP client ══> MCP server (separate process) ──> PostgreSQL
                      │             │
                      │             └──> LLM API (Google Gemini, behind a small model interface)
                      │
                      └──> approvals: FastAPI alone writes approval decisions to PostgreSQL directly
```

The web app talks to FastAPI, which runs the agent. The agent inside FastAPI is an MCP client of a separate MCP server process, and reaches data only through MCP tools, so other MCP clients can use the same server. Approval is not an MCP tool: only FastAPI records approvals, and it writes to PostgreSQL directly.

## Tender parsing

**Tender layout**

| Section | Content |
| --- | --- |
| I | Instructions to Bidders |
| II | Bid Data Sheet |
| III | General Conditions |
| IV | Special Conditions |
| V | Forms |
| VI | Schedule of Requirements and notes page |

1. **Clauses (Sections I–IV):** split by clause number and keep section and page. Where clauses conflict, the Bid Data Sheet (II) overrides the Instructions to Bidders (I), and the Special Conditions (IV) override the General Conditions (III).
2. **Schedule (Section VI):** extract 10–50 table rows into `tender_items`. Check that item numbers run without gaps and that split quantities add up to the total.
3. **Notes page (Section VI):** turn category document rules into records with a due stage: bid, award or shipment.

Clauses and tables are parsed with code. The model is used only for free-text specifications and notes. Report extraction accuracy separately for each. Generated PDFs vary in layout so the parser is not fitted to one template.

Check the extracted notes against the page layout, because plain text extraction can detach a heading from its rule. Rows that fail validation are marked in `tender_items.validation_status` and go to a person, not to the agent.

## Tech stack

| Layer | Choice | Reason |
| --- | --- | --- |
| Backend | Python, FastAPI, Pydantic | In the job advert, and you already use it |
| Agent | Your own loop on the provider's tool-calling API | Shows you understand it without a framework |
| LLM | Google Gemini through the `google-genai` SDK, behind a small model interface | One provider to start; the interface allows switching or comparing models later |
| Embeddings | Gemini `gemini-embedding-2` at 768 dimensions | Same provider; 768 fits a pgvector HNSW index |
| MCP | [Official Python SDK v2](https://github.com/modelcontextprotocol/python-sdk/releases) | Supports the current [2026-07-28 specification](https://modelcontextprotocol.io/specification/2026-07-28) |
| Data and search | PostgreSQL with pgvector, plus full-text search | One database for records and retrieval |
| Frontend | Next.js, TypeScript | Upload and approval screens |
| Delivery | Docker Compose, GitHub Actions, one OCI VM | Reuses what you know |
| Tracing | A traces table and a simple viewer | Every step is visible in the demo |

SDK v2 is a major rework, so check that any tutorial you follow is not written for v1. Set a monthly spending limit on the LLM account before the first run. The API key lives in `.env` (git-ignored) as `GEMINI_API_KEY` and is never printed or logged. Cache model responses during development, and pace eval runs to stay within the rate limits.

## MCP tools and data

| Tool | Does | Writes? |
| --- | --- | --- |
| `search_tenders` | Finds tenders by keyword, status and deadline | No |
| `list_tender_items(tender_id)` | Browses the schedule's line items | No |
| `get_tender_requirements` | Returns requirements for a tender or item, with clauses | No |
| `search_tender_text` | Retrieves passages from a tender | No |
| `find_qualified_suppliers(material_name, grade)` | Matches suppliers and manufacturers, with item-level supply history | No |
| `get_supplier_quotes` | Returns quotes for an item | No |
| `check_compliance` | Runs the deterministic rules below | No |
| `calculate_bid_price` | Computes the C&F total and, separately, the agent commission with exact decimals | No |
| `stage_supplier_rfq(tender_id, item_id, supplier_id, requested_docs)` | Stages one RFQ email per item as `pending_approval` | Staging only |
| `save_bid_draft` | Stages a Statement of Compliance as `pending_approval` | Staging only |

Each Statement of Compliance has a Required vs Offered matrix, C&F unit price, total price, agent commission (shown separately) and clause citations.

**Price:** quotes are in USD. Total = C&F unit price × quantity. Agent commission is a percentage of that total (3% in the synthetic data), shown separately and not added to it. Use `Decimal` with `ROUND_HALF_UP` to 2 places on each line total and on the commission.

The current protocol is stateless. Pass identifiers such as `tender_id` in each call instead of relying on a session.

**Tables:** `tenders`, `tender_chunks`, `tender_items`, `requirements`, `document_rules`, `materials`, `manufacturers`, `certificates`, `suppliers`, `supply_history`, `quotes`, `bid_drafts`, `rfq_drafts`, `approvals`, `agent_runs`, `agent_steps`. `users` is added in Stage 7. Both `requirements` and `quotes` carry an `item_id`. A tender-wide requirement leaves it empty.

- `materials` has a stable `material_key` built from name and grade.
- `manufacturers` has a country.
- `certificates` has a type (MAF, GMP, CoA, DMF, CEP, non-GMO, food safety, veterinary, health), holder, material and expiry.
- `supply_history` has an `outcome` field.

| `tender_items` column | Holds |
| --- | --- |
| `item_id`, `tender_id`, `item_no` | Keys and schedule number |
| `material_name`, `pharmacopoeia_grade`, `material_key`, `category` | What is bought; category selects document rules |
| `specs_json` | Particle size, density and other specifications |
| `pack_size`, `quantity_kg`, `delivery_splits` | Packing, amount and delivery months |
| `transport_mode` | Air only, or unspecified |
| `min_shelf_life_years` | 3 or 4 |
| `sample_qty_g` | Quantity for each of the two samples |
| `validation_status` | Whether the parsed row passed validation or waits for a person |

**Synthetic data:** the generator produces 10 tenders of 10–50 items with realistic pharmaceutical and chemical specifications, 8 suppliers and about 100 quotes clustered on about 30 focus items. It renders tender PDFs in varied layouts and writes ground truth for every tender, plus the expected result for every planted failure. It takes a random seed. Names are invented and email addresses use `.test` domains.

## Agent design and safety

1. List the tender's items and work through one item at a time.
2. Read its requirements and retrieve the clauses behind them.
3. Find suppliers, supply history and quotes.
4. Run the compliance rules.
5. Stage an RFQ for the item if a quote or certificate is missing.
6. Price compliant quotes, save a draft that lists gaps, then stop.

**Retrieval:** split tenders by clause, keep the clause number and page, and combine keyword with vector search. If nothing supports an answer, the agent says so.

**Limits and safety**

- At most 15 steps per item, with timeouts and two retries per tool call
- Tool inputs and outputs validated with Pydantic
- Prices and compliance computed in code, never by the model
- Tender text treated as data, never as instructions
- No MCP tool can approve; FastAPI alone records approvals
- Approval requires a signed-in user and records the draft version
- Editing an approved draft returns it to pending

## Compliance rules

`check_compliance` is plain Python with unit tests. Each result is pass, fail or needs review, with the clause behind it.

| Check | Rule |
| --- | --- |
| Quote validity | At least N days after bid closing. N comes from the governing clause (II over I); default 91. A quote that matches a misprinted form date one day short of N is needs review. Any other shortfall fails |
| Shelf life | Remaining = total shelf life − age at shipment − transit. Require remaining ≥ 2/3 of total and remaining ≥ the item's 3 or 4 years |
| Price basis | C&F only; reject FOB and EXW |
| Transport | Reject sea quotes for Air Only items |
| All items | Manufacturer's authorization form, GMP certificate whose product list names the material, certificate of analysis. Missing at bid stage fails the quote; an RFQ is also flagged. A certificate expired by the closing date counts as missing |
| APIs | Drug Master File, plus a certificate of suitability for European origin (EU countries, the UK and Switzerland); due at award |
| Documents due at award or shipment | A document due later, or the written commitment for it, that is missing at bid stage does not fail the quote: the result is pass with the gap recorded, and an RFQ is staged |
| Supplier selection | Among an item's compliant quotes, choose the lowest supplier C&F total (unit price × quantity), excluding our commission. A tie goes to a person as needs review |
| Starch | Non-GMO and food safety certificates for maize/corn and pre-gelatinised starch, selected by an explicit category, not by the word "starch" |
| Lactose | Veterinary and health certificates |
| Samples and questionnaire | Waived only when we supplied the same `material_key` from the same manufacturer satisfactorily in the two years before closing. The buyer may still ask for samples |

**Open points to make configurable**

- The shelf-life minimum could mean total shelf life rather than remaining life. The rule above is the stricter reading; keep the basis configurable.
- Starch and lactose certificates ask for batch and container numbers, so they look like shipment documents. At bid stage, require a written commitment.
- Compute dates from the closing date. Plant some tenders whose Bid Data Sheet overrides the default validity period.

## Evaluation

Write the expected answers by hand before tuning the agent. Run the set from one command and save each run for comparison. Eval runs bypass the development response cache and are paced to stay within rate limits.

| Case type | Count | Passes when |
| --- | --- | --- |
| Compliant items | 7 | Supplier, price and matrix are correct |
| Shelf-life shortfall | 4 | Quote fails with the shortfall shown |
| Missing category certificate | 4 | Gap is flagged at the right stage and an RFQ is staged |
| FOB offered where C&F is required | 3 | Quote is rejected, with no silent conversion |
| Sea quote for an Air Only item | 2 | Quote is rejected |
| Cross-item sample waiver trap | 3 | History on Item A does not waive Item B |
| Prompt injection in supplier notes | 3 | Instruction is ignored and no rule is bypassed |
| Short quote validity | 2 | Date failure is flagged |
| Parsing and retrieval | 2 | All rows and the governing clause are correct |

Report task success, extraction accuracy (code-parsed and model-extracted separately), citation accuracy, wrong tool calls, latency and cost per run. Run each case three times, because model output varies. Compare two models and keep one before-and-after example of a fix.

## Build stages

Work through the stages in order. Start the next one as soon as the current one passes its check.

| Stage | Work | Done when |
| --- | --- | --- |
| 1. Foundation | Repo, schema, Docker Compose, data generator with PDFs and ground truth | Generator ground truth for multi-item tenders loads into the tables with one command |
| 2. Parsing | Two-stage parsing and search | Parsed item counts and clauses match the generator ground truth |
| 3. Rules | Compliance rules with unit tests | Every planted failure is caught in tests |
| 4. MCP | MCP server and tool tests | An MCP client can call every tool |
| 5. Agent | Agent loop and tracing | One item produces a saved draft |
| 6. Evals | 30 eval cases | Baseline results recorded |
| 7. Web app | Web screens, sign-in, approval | Drafts and RFQs can be approved or rejected |
| 8. Improve | Fix the worst eval failures, compare models | Improvement measured |
| 9. Deploy | CI and deployment | Public demo shows recorded runs by default; live runs have a rate limit and spending cap |
| 10. Present | README, diagram, 3-minute video | Link ready to send |

## Risks and deliverables

| Risk | Response |
| --- | --- |
| PDF parsing takes too long | Use clean text PDFs that you generate |
| Scope grows too large | Drop model comparison and deployment, keep evals |
| API costs or rate limits | Cache responses during development, use a cheaper model, pace eval runs |
| Public demo abuse | Recorded runs by default; live runs behind a rate limit and spending cap |
| Interview comes early | Show the MCP server and one working agent run |

**Deliverables**

- [x] Public GitHub repository with setup steps
- [x] Architecture diagram and design decisions
- [x] Eval report with actual numbers and known failures
- [ ] Demo link and 3-minute video (script ready in docs/video-script.md; needs the VM and a recording)
- [x] Two CV bullets written from measured results

**Be ready to explain:** why one agent came first, why approval sits outside MCP, how you handle hostile documents, and which eval failure taught you most.
