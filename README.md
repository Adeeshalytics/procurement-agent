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
| 6. Evals | Built and tested; baseline run pending (see below) |
| 7. Web app: sign-in, review screens, approval | Done |
| 8–10 | Not started |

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

The baseline is not recorded yet. A first run passed all 74 case runs that got model answers,
then Gemini stopped responding (decision 78). The numbers will go here once the run completes.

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
