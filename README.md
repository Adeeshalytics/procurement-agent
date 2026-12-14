# Procurement Agent and MCP server

An agent that reads a tender, compares supplier quotes and drafts a bid that a person approves.
Everything runs on **synthetic data**: a fictional buyer, invented suppliers and invented prices.

The full plan is in [docs/plan.md](docs/plan.md) and design decisions are in
[docs/decisions.md](docs/decisions.md).

## Status

| Stage | State |
| --- | --- |
| 1. Foundation: repo, schema, Docker Compose, data generator | Done |
| 2–10 | Not started |

## Setup

Prerequisites: Docker with Compose, and [uv](https://docs.astral.sh/uv/) for local development.

1. Copy `.env.example` to `.env` and fill in every value. The database passwords can be any
   random strings. `.env` is git-ignored; never commit it.
2. Load the synthetic data with one command:

   ```
   docker compose run --rm seed
   ```

   This starts PostgreSQL (pgvector), applies migrations, creates the restricted database
   roles, generates seed 42 into `data/generated/seed-42/` (tender PDFs, ground-truth JSON and
   `manifest.json`) and loads it. It prints the row count of every table next to the manifest.
   Use `docker compose run --rm seed --seed 7` for another dataset.

## Tests

```
docker compose up -d db
cd backend
uv sync
uv run pytest
```

The database tests use a throwaway `procurement_test` database in the same PostgreSQL.

## Layout

```
backend/
  src/procurement/
    config.py          settings from .env (secrets never printed)
    db/                schema, database roles and grants, approval guards
    generator/         synthetic catalogue, planted cases, PDF layouts, writer
    seed/              loads ground truth into PostgreSQL
    cli.py             `procurement generate | migrate | load | seed`
  migrations/          Alembic
  tests/
data/generated/        generated datasets (git-ignored)
docs/                  plan and decisions
docker-compose.yml
```

## Safety built into the database

- The MCP server will use the `pa_mcp` role. It can read data and insert drafts, but cannot
  update drafts or read or write approvals.
- A trigger keeps every new draft at `pending_approval`. A draft becomes approved or rejected
  only when an approval row exists for its current version. Editing a draft bumps its version
  and returns it to `pending_approval`.
- Only the FastAPI role, `pa_api`, can record approvals.
