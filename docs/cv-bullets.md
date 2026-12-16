# CV bullets

Written from the measured results in [eval-report.md](eval-report.md). Pick two.

- Built a procurement agent and MCP server (Python, FastAPI, PostgreSQL/pgvector, official MCP SDK
  v2, Next.js) that checks supplier quotes against tender rules and drafts bids for human approval;
  98.9% task success on 30 planted eval cases x 3 runs, graded by code, with zero writes without
  approval.
- Kept every compliance verdict and price in deterministic Python with exact decimal arithmetic, and
  enforced approval in three layers (MCP tool design, separate database roles, database triggers),
  so no model output or injected document text can approve or send anything; prompt-injection cases
  passed 9 of 9 runs.
- Used eval traces to find a tool response that misled the agent, and cut wrong tool calls from 3 of
  132 to 0 of 43 and input tokens by 16% per run on the same cases, at about $0.009 per agent run.
- Built a public demo (Docker Compose on one VM; say "deployed" once it is live) with recorded agent runs, read-only visitor access, per-visitor and site-wide
  rate limits and a monthly spending cap, with CI on GitHub Actions and Caddy for HTTPS.
