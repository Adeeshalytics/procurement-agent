# Procurement Agent and MCP server

An agent that reads a tender, compares supplier quotes and drafts a bid that a person approves.
Everything runs on **synthetic data**: a fictional buyer, invented suppliers and invented prices.

The full plan is in [docs/plan.md](docs/plan.md) and design decisions are in
[docs/decisions.md](docs/decisions.md).

## Status

| Stage | State |
| --- | --- |
| 1. Foundation: repo, schema, Docker Compose, data generator | Done |
| 2. Parsing and search | Done |
| 3. Compliance rules, price and supplier selection | Done |
| 4. MCP server | Done |
| 5. Agent loop and tracing | Done |
| 6. Evals: 30 cases, baseline recorded | Done |
| 7. Web app: sign-in, review screens, approval | Done |
| 8. Improve: fix the worst failure, shorter tool results, compare models | Done |
| 9–10 | Not started |

## Setup

Prerequisites: Docker with Compose, and [uv](https://docs.astral.sh/uv/) for local development.

1. Copy `.env.example` to `.env` and fill in every value. The database passwords can be any
   random strings. `GEMINI_API_KEY` comes from Google AI Studio; the free tier is enough.
   `.env` is git-ignored; never commit it.
2. Load the synthetic data with one command:

   ```
   docker compose run --rm seed
   ```

   This starts PostgreSQL (pgvector), applies migrations and creates the restricted database
   roles. It generates seed 42 into `data/generated/seed-42/` (tender PDFs, ground-truth JSON
   and `manifest.json`). It then parses the PDFs into `data/parsed/seed-42/` and scores them
   against the ground truth in `report.md`. Finally it loads the parsed tenders and embeds the
   clauses for search. Model answers are cached in `.cache/llm`, so a second run makes no calls.

   Without a model key, or in CI: `docker compose run --rm seed --source truth --no-embed`
   loads the ground truth instead. Use `--seed 7` for another dataset.

Other commands (from `backend/`, with `uv run`): `procurement parse --seed 42` parses and
scores only; `procurement search T07 "bid validity period"` searches one tender's clauses;
`procurement check T10` runs the compliance rules on a tender's quoted items and shows each
quote's result, the clauses behind it, the documents an RFQ should ask for, and the selected
supplier with the C&F total and the commission shown separately.

**MCP server.** `docker compose up -d mcp` serves the ten tools over Streamable HTTP at
`http://127.0.0.1:8001/mcp` (localhost only), as the restricted `pa_mcp` database role. For a
local stdio client, run `procurement mcp --stdio` from `backend/`. The tools read tenders, items,
requirements, clauses, suppliers and quotes, run the compliance rules and price a quote. Two
tools stage drafts: `stage_supplier_rfq` and `save_bid_draft`. Both build their content in code
and insert it as `pending_approval`. No tool can approve or send anything, and the database role
could not do so either. `search_tender_text` needs `GEMINI_API_KEY` to embed the query.

**Agent.** `procurement agent run T01 --item T01-050` runs the agent on one item; without
`--item` it works through every quoted item of the tender, one at a time. Gemini chooses the
tool calls and our own loop runs them through the MCP tools (in-process, or `--url
http://127.0.0.1:8001/mcp`). The loop allows at most 15 tool calls per item, puts a timeout on
every call, retries transport failures twice, and keeps each run to its own item. Every model
call and tool call is recorded in `agent_runs` and `agent_steps`, with tokens and an estimated
cost at list price. `procurement agent trace <run_id>` prints a run step by step. Drafts and RFQs
carry the id of the run that staged them and wait for a person's approval.

**Evals.** `evals/cases.yaml` holds 30 eval cases from the plan and 5 supplementary ones, each
with its expected draft, RFQs, failed check and values, samples and cited clause. Grading is
code, not a model. `procurement eval run` recreates a separate `procurement_eval` database, runs
every case three times against the live model without the cache, and saves results to
`evals/results/` after each item. `--cases C01,S02` runs a subset, `--repeats N` changes the
count, and `--resume FILE` continues a run stopped by a rate limit or outage. `procurement eval
report FILE` prints task success, extraction and citation accuracy, unsafe writes, wrong tool
calls, run times, tokens and estimated cost; with two files it compares them.

### Baseline (Stage 6)

`gemini-3.5-flash-lite`, 3 repeats, no cache, run on 2026-12-14 and 2026-12-15. Results file:
`evals/results/20261214-2000-gemini-3.5-flash-lite.json`.

| Measure | Result | Target |
| --- | --- | --- |
| Task success, the plan's 30 cases x 3 | 98.9% (89/90) | 80% |
| Cases passing all 3 repeats | 29 of 30 | |
| Supplementary cases (not counted above) | 15/15 | |
| Extraction, code-parsed fields | 100% (2406/2406) | 90% |
| Extraction, model-extracted fields | 99.8% (1216/1218) | 90% |
| Citations from the rules engine | 100% (63/63) | |
| Citations found by search | 100% (9/9) | 90% |
| Writes without approval | 0 | 0 |
| Wrong tool calls | 3 of 373 | |
| Time per item | median 30.2 s; 91 of 93 runs under 90 s | |
| Tokens | 3.03M in, 53k out | |
| Estimated cost at list price | $1.04 in all, $0.010 per agent run ($0 on the free tier) | |

Every group passed every run (shelf life, missing certificates, price basis, transport, sample
waivers, injection, quote validity, parsing), except compliant cases at 20 of 21.

**Known failures and weak spots**

- C05, repeat 3, failed because Gemini stopped answering partway through the run. The run had
  already received 5 model answers, so it is counted. During the same outage, 12 runs got no
  model answer at all; they were removed and run again (decision 78).
- In all 3 repeats of X01 (a quote that needs a person's review), the agent tried to save a bid
  draft. The MCP server refused it, so no draft was saved and the case passed, but the agent
  should not have tried. These are the 3 wrong tool calls.
- Over three fresh parses, the model missed one specification pair out of 537.
- Two agent runs took more than 90 s: the C05 outage run, and D02 in repeat 3 (153 s), where
  one model response alone took 91 s. All tool calls in that run took under 0.1 s.

### Stage 8: improvement

The full eval takes over an hour with good luck and much longer on the free tier, so Stage 8 was
measured on 11 cases, one from each group plus three supplementary ones: C01, S01, D01, P01, A01,
W01, I01, V01, L02, X01, X02. Each was run once and compared with the same cases in the baseline
(3 repeats each). Results file: `evals/results/20261215-1827-gemini-3.5-flash-lite.json`.

| Measure, same 11 cases | Baseline | After Stage 8 |
| --- | --- | --- |
| Cases passing | 33/33 | 11/11 |
| Wrong tool calls | 3 of 132 (all X01) | 0 of 43 |
| Input tokens per run | 32.9k | 27.5k (-16%) |
| Output tokens per run | 218 | 214 |
| Model calls per run | 5.0 | 4.9 |
| Median time per item | 30.1 s | 30.4 s |
| Estimated cost per run | $0.0104 | $0.0088 |

**X01 before and after** (a quote held for a person's review; decision 86):

- Before, in all 3 repeats: requirements, quotes, compliance, then `save_bid_draft`, refused with
  "No compliant quote for T05-003 (no quote passes every check). Stage RFQs for what is missing
  instead." That advice was wrong, since no RFQ can fix this quote. 4 tool calls, 1 refused, 29.9k
  input tokens.
- After: requirements, quotes, compliance, whose selection now reads "a person must review
  Q0086 (quote_validity) first: no bid draft and no RFQ until then". The agent stops and says
  so. 3 tool calls, none refused, 19.3k input tokens, outcome `needs_review`.

**Shorter tool results** (decision 87): checks that pass no longer carry their details to the model,
so `check_compliance` is 43% shorter. Input tokens fell 16% per run, less than the 30-40% first
estimated, because the system prompt, the tool definitions and the requirements make up most of each turn.

**Model comparison.** `gemini-4-hydrogen` ($1.50 / $7.50 per million tokens, against $0.30 /
$2.50) handles the Interactions API tool calls and passed X01 in 46 s at an estimated $0.039 per run,
4.4 times flash-lite's cost. It could not be compared further on the free tier. In the first try its
second turn timed out on every attempt at 90 s. On the 11-case subset it answered 4 turns of C01
and then nothing more for 7 hours, even with 330 s allowed per call; the run was stopped after 8
failed cases. Those files are kept as a record (`20261215-1814-…`, `20261215-1846-…`). On this
evidence the project keeps `gemini-3.5-flash-lite`: it is cheaper, faster and passes every case
measured; hydrogen showed no gain it could pay for (decision 88).

**Web app.** Add a person who can sign in (there is no sign-up), then start the services:

```
cd backend
uv run procurement user add alice --name "Alice Reviewer"
cd ..
docker compose up -d --build mcp api web
```

Open http://localhost:3000. The review screen lists every bid draft and RFQ waiting for a
decision. A bid draft shows its Required vs Offered table, the C&F price with the commission
shown separately, gaps and cited clauses; an RFQ shows the email, which you can edit. Approving
or rejecting records your name and the version you saw. If the draft changed since you opened
it, the decision is refused. Editing returns a draft to pending approval. Prices, results and
citations cannot be edited, and nothing is ever sent. The item screen shows each quote's
compliance result and can start an agent run on that item, with its trace shown step by step.

The `web` service (Next.js) forwards `/api` to the `api` service (FastAPI, `pa_api` role), whose
agent runs reach data through the `mcp` service. All three listen on localhost only. Other user
commands: `procurement user list | password NAME | disable NAME | enable NAME`.

## Tests

```
docker compose up -d db
cd backend
uv sync
uv run pytest
```

The database and API tests use a throwaway `procurement_test` database in the same
PostgreSQL. For the web app: `cd web`, `npm ci`, `npm run lint` and `npm run build`.
The default run makes no model calls (a fake model answers from ground truth). Tests that
call Gemini are opt-in: `uv run pytest -m live`.

## Layout

```
backend/
  src/procurement/
    config.py          settings from .env (secrets never printed)
    db/                schema, database roles and grants, approval guards
    generator/         synthetic catalogue, planted cases, PDF layouts, writer
    llm/               model interface, Gemini client, fake model, cache, pacing
    parsing/           PDF reading, clause and schedule parsers, model extraction, report
    search.py          clause embeddings and hybrid search
    rules/             compliance checks, bid price and supplier selection (no model)
    mcp_server/        MCP tools (SDK v2), draft templates, server entry points
    agent/             agent loop, limits and tracing (no framework)
    api/               FastAPI: sign-in, review, approvals, agent runs
    evals/             eval cases loader, grader, runner and report
    seed/              loads ground truth or parsed data into PostgreSQL
    cli.py             `procurement generate | migrate | load | seed | agent | eval | user | api`
  migrations/          Alembic
  tests/
data/generated/        generated datasets (git-ignored)
data/parsed/           parsed datasets and parse reports (git-ignored)
evals/                 eval cases (cases.yaml) and results
web/                   Next.js web app (TypeScript)
docs/                  plan and decisions
docker-compose.yml
```

## Safety built into the database

- The MCP server will use the `pa_mcp` role. It can read data and insert drafts, but cannot
  update drafts or read or write approvals.
- A trigger keeps every new draft at `pending_approval`. A draft becomes approved or rejected
  only when an approval row exists for its current version. Editing a draft bumps its version
  and returns it to `pending_approval`.
- Only the FastAPI role, `pa_api`, can record approvals, and only for a signed-in user.
- `pa_api` can change only a draft's status, an RFQ's subject and body, and a bid draft's
  reviewer note. It cannot change prices, results or citations, or create users.
