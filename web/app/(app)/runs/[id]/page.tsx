"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect } from "react";
import type { Run, RunStep } from "@/lib/api";
import { useData } from "@/lib/useData";
import { Badge, Loading, Page, Section, when } from "@/components/ui";

const LIVE = new Set(["starting", "running"]);

function StepLine({ s }: { s: RunStep }) {
  if (s.kind === "model_call") {
    const out = (s.output ?? {}) as { text?: string; calls?: { name: string }[]; input_tokens?: number; output_tokens?: number };
    const calls = out.calls?.map((c) => c.name).join(", ");
    return (
      <div>
        <span className="font-medium">Model</span>{" "}
        {calls ? <>calls {calls}</> : <span className="whitespace-pre-wrap">{out.text}</span>}
        <span className="ml-2 text-xs text-slate-500">
          {out.input_tokens ?? 0} in / {out.output_tokens ?? 0} out tokens
        </span>
        {s.error && <div className="text-rose-700">{s.error}</div>}
      </div>
    );
  }
  const args = Object.entries(s.input ?? {})
    .filter(([k]) => k !== "run_id")
    .map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`)
    .join(", ");
  return (
    <div>
      <span className="font-medium">Tool</span> <span className="font-mono">{s.tool_name}</span>
      <span className="text-slate-500">({args})</span>
      {s.error ? (
        <div className="text-rose-700">refused or failed: {s.error}</div>
      ) : (
        <details className="mt-1">
          <summary className="cursor-pointer text-xs text-slate-500">result</summary>
          <pre className="mt-1 max-h-80 overflow-auto rounded bg-slate-50 p-2 text-xs">
            {JSON.stringify(s.output, null, 2)}
          </pre>
        </details>
      )}
    </div>
  );
}

export default function RunPage() {
  const { id } = useParams<{ id: string }>();
  const { data, error, reload } = useData<Run>(`/runs/${encodeURIComponent(id)}`);
  const live = !data || LIVE.has(data.status);

  // While the run is going, check for new steps every 2 seconds
  useEffect(() => {
    if (!live) return;
    const timer = setInterval(reload, 2000);
    return () => clearInterval(timer);
  }, [live, reload]);

  return (
    <Page
      title={
        <>
          Agent run {data?.item_id ?? ""} {data && <Badge value={data.status} />}{" "}
          {data?.recorded && <span className="text-sm font-normal text-slate-500">recorded</span>}
        </>
      }
      back={data?.item_id ? { href: `/items/${data.item_id}`, label: data.item_id } : undefined}
    >
      {!data ? (
        <Loading error={error} />
      ) : (
        <>
          <p className="mb-4 text-sm text-slate-600">
            {data.model} · started {when(data.started_at)}
            {data.finished_at && <> · finished {when(data.finished_at)}</>} · {data.input_tokens ?? 0} in /{" "}
            {data.output_tokens ?? 0} out tokens · estimated cost {data.cost_usd ?? "0"} USD at list price
          </p>
          {data.error && (
            <p className="mb-4 rounded border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800">
              {data.error}
            </p>
          )}
          {(data.bid_drafts?.length || data.rfqs?.length) ? (
            <Section title="Staged by this run">
              <ul className="space-y-1 text-sm">
                {data.bid_drafts?.map((d) => (
                  <li key={d.draft_id}>
                    <Link className="text-sky-700 hover:underline" href={`/bid-drafts/${d.draft_id}`}>
                      Bid draft {d.draft_id}
                    </Link>{" "}
                    <Badge value={d.status} />
                  </li>
                ))}
                {data.rfqs?.map((r) => (
                  <li key={r.rfq_id}>
                    <Link className="text-sky-700 hover:underline" href={`/rfqs/${r.rfq_id}`}>
                      RFQ {r.rfq_id}
                    </Link>{" "}
                    to {r.supplier_id} <Badge value={r.status} />
                  </li>
                ))}
              </ul>
            </Section>
          ) : null}
          <Section title={`Steps (${data.steps.length})`} aside={live ? <span className="text-xs text-sky-700">updating…</span> : null}>
            {data.steps.length === 0 ? (
              <p className="text-sm text-slate-500">{live ? "Waiting for the first step…" : "No steps."}</p>
            ) : (
              <ol className="space-y-3 text-sm">
                {data.steps.map((s) => (
                  <li key={s.step_no} className="flex gap-3">
                    <span className="w-6 shrink-0 text-right text-slate-400">{s.step_no}</span>
                    <div className="min-w-0 flex-1">
                      <StepLine s={s} />
                    </div>
                    <span className="shrink-0 text-xs text-slate-400">{s.latency_ms ?? 0} ms</span>
                  </li>
                ))}
              </ol>
            )}
          </Section>
        </>
      )}
    </Page>
  );
}
