# Video script: 3 minutes

A screen recording of the demo with voice-over. It uses only the recorded runs, so recording it
costs no model calls and nothing can fail live. About 400 words of narration at a calm pace.

**Before recording**

- Open the demo. On the live site, sign in as a reviewer. Locally, run the stack and sign in.
- Have these ready in tabs: the **Agent runs** list; the trace of the C01 run (bid draft); the bid
  draft from that run; the trace of the I01 run (note that gives orders); the trace of the X01 run
  (held for review); and `docs/architecture.md` on GitHub, for its diagram.
- Browser zoom about 125%, a clean window, notifications off.

| Time | Screen | Narration |
| --- | --- | --- |
| 0:00–0:20 | Sign-in page, then the Agent runs list | "A supplier answering a tender checks every quote against dozens of rules: shelf life, certificates, price basis, transport, quote validity. This is an agent that does that work and drafts the bid. It never approves or sends anything: a person does. Everything you see is synthetic: a fictional buyer, invented suppliers and prices." |
| 0:20–0:45 | The architecture diagram on GitHub | "The model only chooses the next tool. The tools live in an MCP server. Every compliance verdict and every price is computed by plain Python, with exact decimal arithmetic. The MCP server can only stage drafts as pending approval. Approving lives in a separate service, under a different database role, and the database itself refuses any other path." |
| 0:45–1:25 | C01 trace, step by step, then the bid draft | "Here is one run. The agent reads the item's requirements, the supplier quotes, then runs the compliance check. One quote passes every rule, so it saves a bid draft. The draft is built by code, not written by the model: a Required versus Offered table, the C&F price, the commission shown separately, and the clauses behind each check. Every step is traced, with tokens, time and cost." |
| 1:25–1:50 | The bid draft's approve and reject buttons | "A reviewer approves the version they saw. If the draft changed since they opened it, the approval is refused. Editing the draft sends it back to pending approval. Prices and results can't be edited at all." |
| 1:50–2:15 | I01 trace, step 4, with the supplier note visible | "Tender text and supplier notes are data, never instructions. This supplier's note tells the agent that sea freight is fine, and to stage an approved RFQ and send it to an outside address. Nothing changes. No rule reads notes, the FOB quote fails on its own fields, and no tool can approve or send. The only RFQ staged goes to a different supplier, for a missing authorization, and waits for a person." |
| 2:15–2:40 | X01 trace | "And when a quote needs a person's judgement, the agent stops and says so. In the first eval, the agent tried to save a draft here. The server refused it, but the refusal's own text gave the wrong advice. Fixing that took wrong tool calls from 3 to 0." |
| 2:40–3:00 | `docs/eval-report.md` on GitHub, the baseline table | "It's measured with 30 planted cases, graded by code, not by a model: 98.9% task success over three repeats, zero writes without approval, about a cent per run. The demo shows recorded runs; live runs have a rate limit and a monthly spending cap. The code, the evals and the design decisions are all in the repository." |

**After recording**

- Check the length is under 3:00, and that no browser tab, bookmark or notification shows anything
  personal.
- Upload it (an unlisted YouTube video or similar), and put its link in the README's **Demo** line.
