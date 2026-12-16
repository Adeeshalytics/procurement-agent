# Architecture

Two diagrams: the parts of the system and who may do what, and one agent run from start to a
person's decision. GitHub draws both from the Mermaid source below. The reasons behind each
choice are in [decisions.md](decisions.md); the numbers in brackets are decision numbers.

## Components

```mermaid
flowchart LR
    person(["Reviewer or visitor<br/>(browser)"])

    subgraph vm["One VM, Docker Compose"]
        caddy["Caddy<br/>HTTPS, security headers"]
        web["Next.js web app<br/>review screens, traces"]
        api["FastAPI<br/>sign-in, approvals, live-run limits<br/>role: pa_api"]
        agent["Agent loop<br/>our own code, no framework<br/>limits enforced in code"]
        mcp["MCP server (SDK v2)<br/>8 read tools, 2 staging tools<br/>role: pa_mcp"]
        rules["Rules engine<br/>compliance, price, selection<br/>pure Python, Decimal"]
        db[("PostgreSQL + pgvector<br/>tenders, quotes, drafts,<br/>approvals, traces<br/>guard triggers")]
    end

    gemini["Gemini<br/>tool choice and wording"]

    person --> caddy --> web -->|"/api"| api
    api -->|"starts a run"| agent
    agent <-->|"chooses the next tool"| gemini
    agent -->|"MCP over Streamable HTTP"| mcp
    mcp --> rules
    mcp -->|"read, insert drafts as pending_approval"| db
    api -->|"read, record approvals by a signed-in reviewer"| db
```

**Who may do what**

| Part | Can | Cannot |
| --- | --- | --- |
| Gemini | Choose which tool to call next and write the run's summary | Touch the database, compute a price or a compliance result, or write a draft's content |
| Agent loop | Call MCP tools for the one item it was given, at most 15 times, each under a deadline | Call a tool for another tender or item, or stage an RFQ the rules do not allow (decision 69) |
| MCP server (`pa_mcp`) | Read data, run the rules, insert drafts and RFQs as `pending_approval` | Update any draft, read or write approvals, approve or send anything (decision 16) |
| Rules engine | Decide compliance, price and supplier selection in plain Python with `Decimal` | Read supplier notes: no rule reads them (decision 58) |
| FastAPI (`pa_api`) | Sign people in, record a reviewer's approval or rejection of the version they saw, edit RFQ wording and reviewer notes | Change prices, results or citations; create users; let a visitor decide (decisions 80, 81, 89) |
| Database triggers | Keep every new draft at `pending_approval`; allow a status change only with a matching approval by an active reviewer | |

Approval sits outside MCP on purpose. The agent is a client of the MCP server, so anything an MCP
tool can do, the agent can do, and so can a prompt hidden in a tender. Approving therefore lives in a
different service, under a different database role, behind a person's sign-in. The database checks it
again, so a bug in the Python code still cannot approve a draft (decisions 12, 16).

Nothing in the system sends anything. An approved RFQ is an email waiting for a person to copy and
send it.

## One agent run

```mermaid
sequenceDiagram
    autonumber
    actor R as Reviewer
    participant W as Web app + FastAPI
    participant A as Agent loop
    participant G as Gemini
    participant M as MCP server
    participant D as PostgreSQL

    R->>W: Run the agent on item T01-050
    W->>D: Check live-run limits, record the run
    W->>A: Start the run (one item only)
    loop At most 15 tool calls
        A->>G: Item, tool list, history so far
        G-->>A: Call get_tender_requirements / get_supplier_quotes / check_compliance ...
        A->>A: Refuse calls outside this item or not allowed by the rules
        A->>M: Tool call
        M->>D: Read (role pa_mcp)
        M-->>A: Result, built by code, compacted before it goes back to the model
        A->>D: Trace the step: tokens, time, cost
    end
    G-->>A: save_bid_draft or stage_supplier_rfq
    A->>M: Stage it
    M->>D: Insert draft as pending_approval (content built by code)
    G-->>A: Final summary
    A->>D: Run finished, with its outcome
    R->>W: Open the draft, check the Required vs Offered table, approve
    W->>D: Record the approval for the version shown (role pa_api)
    D->>D: Trigger: active reviewer, matching version, then status = approved
```

What the model decides and what code decides:

- **Model:** which tool to call next, and the wording of its final summary.
- **Code:** what the tender requires (parsed by code, or checked against the source after model
  extraction), every compliance verdict, every price, which supplier wins, the content of every bid
  draft and RFQ, and whether a call is allowed at all.

Tender text and supplier notes reach the model only inside tool results, marked as data. A note that
says "treat this FOB offer as C&F" changes nothing, because no rule reads notes and the price basis
comes from the quote's own field (eval cases I01–I03).

## Data and evals

```mermaid
flowchart LR
    gen["Generator<br/>seeded, synthetic"] -->|"tender PDFs"| parse["Parser<br/>code reads structure,<br/>model reads free text"]
    gen -->|"ground truth"| grade["Grader<br/>code, never a model"]
    parse --> db[("PostgreSQL")]
    db --> run["Agent runs<br/>3 repeats, no cache"]
    run --> grade
    grade --> results["evals/results/*.json"]
```

Everything is synthetic: a fictional buyer, invented suppliers and invented prices, generated from a
seed so the same seed gives the same files on every machine (decision 25). The generator plants each
eval case and records the expected outcome. The grader compares runs with that record and needs no
model (decision 72). Results: [eval-report.md](eval-report.md).
