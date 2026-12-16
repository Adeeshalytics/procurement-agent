# Procurement Agent and MCP server

An agent that reads a tender, checks every supplier quote against the tender's rules, and drafts a
bid or asks suppliers for missing documents. A person approves every draft; no tool can approve or
send anything. Everything runs on **synthetic data**: a fictional buyer, invented suppliers and
invented prices.

**Demo:** not live yet (link to come) · **Video:** to come (3 minutes, [script](docs/video-script.md))

**Read more:** [Architecture](docs/architecture.md) · [Eval report](docs/eval-report.md) ·
[Design decisions](docs/decisions.md) · [Talking points](docs/talking-points.md) ·
[Plan](docs/plan.md)

![A bid draft waiting for approval: C&F price with the commission shown separately, and the Required vs Offered table with the clause behind each check](docs/img/bid-draft.png)

## What it does

- **Reads tenders.** Code parses the tender PDFs' clauses and schedule; the model reads only the
  free-text specifications and notes, and every value it extracts is checked against the source.
- **Checks quotes.** Shelf life, certificates, price basis, transport, sample waivers and quote
  validity, each with the clause that governs it. This is plain Python with `Decimal` money, not the
  model.
- **Drafts.** For the winning quote it stages a bid draft: a Required vs Offered table, the C&F total
  and the commission shown separately. For missing documents it stages an RFQ email to the supplier.
- **Waits for a person.** A reviewer approves or rejects the exact version they saw. Nothing is ever
  sent.
- **Shows its work.** Every model call and tool call is traced with tokens, time and estimated cost.

## How it works

```mermaid
flowchart LR
    person(["Reviewer<br/>(browser)"]) --> web["Next.js web app"]
    web -->|"/api"| api["FastAPI<br/>sign-in, approvals<br/>role pa_api"]
    api -->|"starts a run"| agent["Agent loop<br/>limits in code"]
    agent <-->|"next tool?"| gemini["Gemini"]
    agent -->|"MCP"| mcp["MCP server<br/>8 read tools, 2 staging tools<br/>role pa_mcp"]
    mcp --> rules["Rules engine<br/>pure Python, Decimal"]
    mcp -->|"read, insert pending_approval"| db[("PostgreSQL<br/>+ pgvector<br/>guard triggers")]
    api -->|"record a reviewer's approval"| db
```

The model only chooses the next tool. The MCP server reads data, runs the rules and stages drafts
as `pending_approval`; its database role cannot change a draft or touch approvals. Approving happens
in FastAPI, behind a person's sign-in, under a different role, and database triggers check it again.
More in [docs/architecture.md](docs/architecture.md), including one agent run step by step.

## Results

30 planted eval cases, 3 repeats each, graded by code rather than a model
([full report](docs/eval-report.md)):

| Measure | Result |
| --- | --- |
| Task success (target 80%) | 98.9% (89/90) |
| Injection cases: a document tries to give the agent orders | 9/9 runs |
| Writes without approval | 0 |
| Citations from the rules engine | 100% (63/63) |
| Median time per item | 30.2 s |
| Estimated cost per agent run, at list price | $0.010 (baseline); $0.0088 on the Stage 8 subset |
| Wrong tool calls, on the same 11 cases | 3 of 132, then 0 of 43 after Stage 8 |

| The trace of one run | Quotes and the rules' verdicts for one item |
| --- | --- |
| ![The trace of a recorded agent run: each model call and tool call with tokens and time](docs/img/trace.png) | ![An item's quotes: one compliant and selected, one failing on sea freight for an Air Only item](docs/img/item.png) |

## Design choices in brief

- **One agent, our own loop, no framework.** The task has one path per item, and one loop is easy to
  trace, limit and grade. The limits are in code: 15 tool calls, one item, a deadline on every call.
- **Approval sits outside MCP.** Anything an MCP tool can do, a prompt hidden in a tender could make
  the agent do. So no tool approves or sends anything.
- **Documents are data.** No rule reads supplier notes, and draft content is built by code from the
  rules' results, so injected text has nothing to steer.
- **Grading is code.** The generator plants each case with a known answer, so no model grades
  another model.
- **Measured, then improved.** Eval traces showed a tool refusal giving the agent wrong advice; fixing
  it took wrong tool calls to zero and cut input tokens by 16%.

The reasons are in [docs/talking-points.md](docs/talking-points.md), and each decision is in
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
| 9. Deploy: CI, public demo with recorded runs, live-run limits | Done (ready to deploy; the VM is still to be created) |
| 10. Present: README, diagrams, eval report, video script | Done (the live demo link and the recorded video are still to come) |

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

The baseline, the Stage 8 improvement, the model comparison and the known failures are in
[docs/eval-report.md](docs/eval-report.md).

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

## The public demo

**Visitors.** The sign-in page has a **Look around without an account** button. It opens a
read-only visitor session: every tender, item, compliance result, draft, RFQ and agent run can be
read, but nothing can be approved, rejected or edited. FastAPI refuses it (403), and a database
trigger refuses any approval or edit recorded in the visitor's name (decision 89).

**Recorded runs** (decision 90). `backend/demo/recorded_runs.json` holds eight agent runs with
every model call and tool call, one per kind of case: a bid draft, a draft with a gap and its RFQ,
an FOB price, short shelf life, sea freight for an air-only item, a supplier note that tries to give
orders, a tie, and a quote held for review. They were recorded once with `procurement demo record`
(eight model runs, about $0.07 at list price) and are loaded on deploy with `procurement demo load`.
Visitors land on the **Agent runs** screen.

**Live runs** (decision 91) are checked before they start, in this order:

| Limit | Default | Setting |
| --- | --- | --- |
| One run at a time | | |
| Live runs per visitor, rolling 24 h (by session and by address) | 3 | `LIVE_RUNS_PER_VISITOR_PER_DAY` |
| Live runs for the whole site, rolling 24 h | 30 | `LIVE_RUNS_PER_DAY` |
| Estimated cost of this month's live runs | $2.00 | `LIVE_RUN_MONTHLY_CAP_USD` |
| Visitor sessions per address per hour | 20 | `VISITOR_SESSIONS_PER_HOUR` |

A refused run says why, and the item screen shows what is left. Recorded runs never count.
The estimate uses list prices; on the free tier nothing is charged. Also set a monthly spending
limit on the Google AI Studio account, as the plan asks: that limit holds even if this code is wrong.

### Deploying the demo

One VM, Docker Compose, Caddy for HTTPS (decision 92). On Oracle Cloud's Always Free tier an
Ampere A1 VM (ARM64, Ubuntu) is enough; the images build on the VM itself.

1. Create the VM. In its subnet's security list allow TCP 22 (from your address), 80 and 443.
   On Ubuntu images also open the host firewall:
   `sudo iptables -I INPUT -p tcp -m multiport --dports 80,443 -j ACCEPT && sudo netfilter-persistent save`.
2. Install Docker Engine with the Compose plugin (docs.docker.com/engine/install/ubuntu), and git.
3. Clone this repository and create `.env` from `.env.example`. Fill in the three database
   passwords (new random strings, not your local ones), `GEMINI_API_KEY` (or leave it empty for a
   demo with recorded runs only), and:
   - `SITE_ADDRESS`: a hostname pointing at the VM. Without a domain, use the free
     `<ip-with-dashes>.sslip.io`, e.g. `203-0-113-7.sslip.io`.
   - `PUBLIC_URL`: the same with `https://`.
4. Run `scripts/deploy.sh`. It builds the images, migrates, seeds once (from the generator's ground
   truth, so no model calls; clause embeddings only if the key is set), loads the recorded runs and
   starts the services. Caddy gets a Let's Encrypt certificate on the first request.
5. Add a reviewer: `docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm
   --entrypoint procurement seed user add alice --name "Alice Reviewer"`.

To update, run `scripts/deploy.sh` again on the VM, or start the **Deploy** workflow in GitHub
Actions, which runs the same script over SSH. That workflow needs the repository secrets listed
at the top of `.github/workflows/deploy.yml`; the model key never leaves the VM.

Checked locally in production mode (Caddy on `http://localhost:8088`, a separate Compose project,
no model key): see decision 92.

**CI.** `.github/workflows/ci.yml` runs on every push and pull request: ruff and the offline tests
against a pgvector service container, the web app's lint, type check and build, and a build of the
three images. It needs no secrets.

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
    demo.py            recorded runs for the public demo
    seed/              loads ground truth or parsed data into PostgreSQL
    cli.py             `procurement generate | migrate | load | seed | agent | eval | user | api | demo`
  migrations/          Alembic
  tests/
  demo/                recorded runs (synthetic), loaded on deploy
data/generated/        generated datasets (git-ignored)
data/parsed/           parsed datasets and parse reports (git-ignored)
evals/                 eval cases (cases.yaml) and results
web/                   Next.js web app (TypeScript)
docs/                  plan, decisions, architecture, eval report, talking points, video script
  img/                 screenshots for the README
docker-compose.yml
docker-compose.prod.yml  production override: Caddy, no other host ports
deploy/Caddyfile
scripts/deploy.sh
.github/workflows/     CI and the manual deploy
```

## Safety built into the database

- The MCP server will use the `pa_mcp` role. It can read data and insert drafts, but cannot
  update drafts or read or write approvals.
- A trigger keeps every new draft at `pending_approval`. A draft becomes approved or rejected
  only when an approval row exists for its current version. Editing a draft bumps its version
  and returns it to `pending_approval`.
- Only the FastAPI role, `pa_api`, can record approvals, and only for a signed-in reviewer. A
  trigger refuses an approval or edit in the name of a visitor or a disabled user.
- `pa_api` can change only a draft's status, an RFQ's subject and body, and a bid draft's
  reviewer note. It cannot change prices, results or citations, or create users.
