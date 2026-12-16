// Calls to FastAPI (proxied at /api by next.config.ts). The session cookie is httpOnly, so
// this code never sees it; the browser sends it with each same-origin request.

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

function detail(body: unknown, status: number): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return d.map((x) => x?.msg ?? String(x)).join("; ");
  }
  return `Request failed (${status})`;
}

export async function api<T>(path: string, init?: { method?: string; body?: unknown }): Promise<T> {
  const res = await fetch(`/api${path}`, {
    method: init?.method ?? "GET",
    headers: init?.body === undefined ? undefined : { "Content-Type": "application/json" },
    body: init?.body === undefined ? undefined : JSON.stringify(init.body),
    credentials: "same-origin",
    cache: "no-store",
  });
  const body = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (res.status === 401 && path !== "/auth/login") {
    const next = window.location.pathname + window.location.search;
    // A full page load on purpose: an expired session drops all client state
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign(`/login?next=${encodeURIComponent(next)}`);
  }
  if (!res.ok) throw new ApiError(res.status, detail(body, res.status));
  return body as T;
}

// ---------------------------------------------------------------- shapes returned by FastAPI
// Money is a decimal string from the server and is shown as is, never parsed into a float.

export type Status = "pending_approval" | "approved" | "rejected";

export type Me = { username: string; display_name: string; role: "reviewer" | "visitor" };

export type RunRow = {
  run_id: string;
  tender_id: string;
  item_id: string | null;
  material_name: string | null;
  model: string;
  status: string;
  started_at: string;
  finished_at: string | null;
  cost_usd: string;
  recorded: boolean;
};

export type Allowance = {
  enabled: boolean;
  left_today: number;
  left_for_you: number | null;
  spent_this_month_usd: string;
  monthly_cap_usd: string;
  reason: string | null;
};

export type TenderRow = {
  tender_id: string;
  reference: string;
  buyer_name: string;
  closing_date: string;
  status: string;
  items: number;
  quoted_items: number;
  pending_drafts: number;
  pending_rfqs: number;
};

export type TenderDetail = {
  tender_id: string;
  reference: string;
  buyer_name: string;
  closing_date: string;
  status: string;
  items: {
    item_id: string;
    item_no: number;
    material_name: string;
    pharmacopoeia_grade: string;
    quantity_kg: string;
    transport_mode: string;
    validation_status: string;
    quotes: number;
    draft_status: Status | null;
    pending_rfqs: number;
  }[];
};

export type Citation = { section: string; clause_no: string; page: number | null };

export type Check = {
  check: string;
  result: "pass" | "fail" | "needs_review";
  reason: string;
  citations: Citation[];
};

export type QuoteAssessment = {
  quote_id: string;
  supplier_id: string;
  manufacturer_id: string;
  verdict: "compliant" | "non_compliant" | "needs_review";
  reason: string;
  checks: Check[];
  rfq_documents: string[];
  gaps: { document_type: string; due_stage: string }[];
  samples: { required: boolean; waived: boolean; reason: string };
  price: { unit_price_usd: string; quantity_kg: string; total_usd: string; commission_usd: string } | null;
};

export type ItemDetail = {
  item: {
    item_id: string;
    tender_id: string;
    item_no: number;
    material_name: string;
    pharmacopoeia_grade: string;
    quantity_kg: string;
    pack_size: string;
    transport_mode: string;
    min_shelf_life_years: number;
    validation_status: string;
  };
  quotes: {
    quote_id: string;
    supplier_id: string;
    supplier_name: string | null;
    manufacturer_name: string | null;
    unit_price_usd: string;
    price_basis: string;
    transport_mode: string;
    valid_until: string;
  }[];
  assessment: {
    quotes: QuoteAssessment[];
    selection: { result: string; reason: string; selected_quote_id: string | null; tied_quote_ids: string[] };
  } | null;
  bid_drafts: { draft_id: number; version: number; status: Status; quote_id: string; created_at: string }[];
  rfqs: {
    rfq_id: number;
    supplier_id: string;
    supplier_name: string | null;
    requested_docs: string[];
    version: number;
    status: Status;
  }[];
  runs: { run_id: string; status: string; model: string; started_at: string; error: string | null }[];
  run_in_progress: boolean;
};

export type Queue = {
  bid_drafts: {
    draft_id: number;
    tender_id: string;
    item_id: string;
    item_no: number;
    material_name: string;
    quote_id: string;
    total_usd: string | null;
    supplier_name: string | null;
    version: number;
    created_at: string;
  }[];
  rfqs: {
    rfq_id: number;
    tender_id: string;
    item_id: string;
    item_no: number;
    material_name: string;
    supplier_name: string;
    requested_docs: string[];
    version: number;
    created_at: string;
  }[];
};

export type ApprovalRecord = {
  approval_id: number;
  draft_version: number;
  decision: "approved" | "rejected";
  decided_by: string;
  decided_by_name: string;
  decided_at: string;
  comment: string | null;
};

export type Row = {
  requirement: string;
  required: string;
  offered: string;
  result: string;
  citations: Citation[];
};

export type BidDraft = {
  draft_id: number;
  tender_id: string;
  item_id: string;
  version: number;
  status: Status;
  reviewer_note: string | null;
  updated_by: string | null;
  created_by_run_id: string | null;
  created_at: string;
  updated_at: string;
  approvals: ApprovalRecord[];
  content: {
    tender: { reference: string; buyer_name: string; closing_date: string };
    item: { item_no: number; material_name: string; pharmacopoeia_grade: string; quantity_kg: string; pack_size: string };
    quote_id: string;
    supplier: { supplier_id: string; name?: string };
    manufacturer: { manufacturer_id: string; name?: string; country?: string };
    required_vs_offered: Row[];
    price: { unit_price_usd: string; quantity_kg: string; total_usd: string; commission_rate: string; commission_usd: string } | null;
    commission_note: string;
    gaps: { document_type: string; due_stage: string; gap_stage: string | null }[];
    attention: string[];
    generated_by: string;
  };
};

export type Rfq = {
  rfq_id: number;
  tender_id: string;
  item_id: string;
  supplier_id: string;
  supplier_name: string;
  email: string;
  requested_docs: string[];
  subject: string;
  body: string;
  version: number;
  status: Status;
  updated_by: string | null;
  created_by_run_id: string | null;
  created_at: string;
  approvals: ApprovalRecord[];
};

export type RunStep = {
  step_no: number;
  kind: "model_call" | "tool_call";
  tool_name: string | null;
  input: Record<string, unknown> | null;
  output: Record<string, unknown> | null;
  error: string | null;
  latency_ms: number | null;
  created_at: string;
};

export type Run = {
  run_id: string;
  status: "starting" | "running" | "succeeded" | "failed" | "stopped";
  tender_id?: string;
  item_id?: string;
  model?: string;
  started_at?: string;
  finished_at?: string | null;
  input_tokens?: number;
  output_tokens?: number;
  cost_usd?: string;
  error?: string | null;
  recorded?: boolean;
  steps: RunStep[];
  bid_drafts?: { draft_id: number; status: Status }[];
  rfqs?: { rfq_id: number; supplier_id: string; status: Status }[];
};
