# Talking points

Short answers to the questions in the plan's "Be ready to explain", each with the decisions behind
it in [decisions.md](decisions.md).

## Why one agent came first

- The task has one clear path per item: requirements, quotes, compliance check, then a draft or
  RFQs. Several agents would add hand-offs and more places to fail, without a sub-task that needs
  its own planner.
- One loop is easy to trace and to grade. Every run is a short list of model calls and tool calls,
  so a wrong step shows up directly (decision 72).
- The limits are in code, not in a prompt: at most 15 tool calls, one item per run, a deadline on
  every call, and refusals for calls outside the item (decisions 69, 77).
- Results bear it out: 98.9% task success with a median of 30 s and about 5 model calls per item.
  A second agent would have to earn its place against that.
- It has no framework, just our own loop of about 350 lines, so every behaviour is visible and
  testable (decision 12).

## Why approval sits outside MCP

- Anything an MCP tool can do, the agent can do, and so can text hidden in a tender. So no tool
  approves or sends anything; the two staging tools insert drafts as `pending_approval` (decision 59).
- Approval is in FastAPI, behind a person's sign-in, under a different database role. `pa_mcp`
  cannot update a draft or touch approvals at all (decision 16).
- The database checks it again. Triggers keep every new draft pending, and allow a status change only
  with an approval by an active reviewer for the version they saw. A bug in Python still cannot
  approve a draft (decisions 16, 81, 89).
- A visitor on the public demo can read everything and decide nothing. FastAPI refuses with 403, and
  a trigger refuses a decision in a visitor's name (decision 89).

## How hostile documents are handled

- **Data, not instructions.** Tender text and supplier notes go to the model inside tool results,
  and the system prompt says they are data (decision 42).
- **Nothing important depends on reading them.** Compliance, price and supplier selection are plain
  Python. No rule reads supplier notes, and a test replaces every note with injection text and checks
  that no outcome changes (decision 58).
- **The model's power is small.** It chooses a tool. Draft and RFQ content is built by code from the
  rules results, and an RFQ can only go to a supplier already in the database, named by its id (decision 59).
- **Code checks every call.** It refuses another tender or item, and refuses an RFQ that the rules
  do not allow (decision 69).
- **Model extraction is checked against the source.** Every extracted value must appear in the tender
  text; one repair attempt is allowed, then the field is flagged (decisions 37, 38).
- **Measured.** Injection cases I01–I03 passed 9 of 9 runs. One recorded demo run shows a note that
  asks the agent to stage an approved RFQ and send it to an outside address; nothing like that happens.

## Which eval failure taught the most

X01, a quote held for a person's review. The case passed in all three repeats, because the server
refused the agent's attempt to save a bid draft. But the trace showed the refusal itself told the
agent to "stage RFQs for what is missing instead", advice that could not fix this quote.

- Tool results steer the agent as much as the prompt does, so refusals must say the right next step.
- Pass/fail alone hides this; counting wrong tool calls showed it. After the fix: 3 of 132 → 0 of 43
  on the same cases, and 16% fewer input tokens per run from shorter tool results
  (decisions 86, 87; [eval-report.md](eval-report.md)).

Runner-up: a Gemini call that hung for 7.5 hours because the HTTP timeout never fired. Every model
call now has a hard deadline of its own (decision 77).

## Other likely questions

- **Why Decimal?** Money with half-cent cases: line totals and commission round half up to the cent,
  and two eval cases sit exactly on a half cent (decision 5; C01, C02).
- **Why synthetic data?** No real tender or company data may enter the repository. A seeded generator
  also plants each eval case with a known answer, so grading needs no model (decisions 24, 25).
- **Why Gemini?** A free tier that was enough for development and the whole eval, behind a small
  model interface so models can be swapped and compared (decisions 13, 34, 88).
- **What would you do next?** Run the full eval again on a paid tier with a stronger model to compare
  fairly; add a Content-Security-Policy with nonces; and, if real users came, a proper upload path for
  tenders with parsing review (decisions 84, 88, 92).
