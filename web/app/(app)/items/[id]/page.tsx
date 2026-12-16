"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type Allowance, type ItemDetail } from "@/lib/api";
import { useData } from "@/lib/useData";
import { Badge, Cites, ErrorBox, Loading, Page, Section, td, th, when } from "@/components/ui";

export default function ItemPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { data, error } = useData<ItemDetail>(`/items/${encodeURIComponent(id)}`);
  const { data: allowance } = useData<Allowance>("/live-runs/allowance");
  const [runError, setRunError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  async function startRun() {
    setStarting(true);
    setRunError(null);
    try {
      const r = await api<{ run_id: string }>(`/items/${encodeURIComponent(id)}/runs`, { method: "POST" });
      router.push(`/runs/${r.run_id}`);
    } catch (e) {
      setRunError(e instanceof ApiError ? e.message : "Could not reach the server.");
      setStarting(false);
    }
  }

  if (!data) {
    return (
      <Page title={id}>
        <Loading error={error} />
      </Page>
    );
  }
  const { item, assessment } = data;
  const byQuote = new Map(assessment?.quotes.map((q) => [q.quote_id, q]) ?? []);

  return (
    <Page
      title={`${item.item_id} · ${item.material_name} (${item.pharmacopoeia_grade})`}
      back={{ href: `/tenders/${item.tender_id}`, label: item.tender_id }}
    >
      <p className="mb-4 text-sm text-slate-600">
        {item.quantity_kg} kg, packed {item.pack_size} · {item.transport_mode.replace("_", " ")} · minimum shelf
        life {item.min_shelf_life_years} years
        {item.validation_status !== "valid" && (
          <span className="ml-2">
            <Badge value="needs_review" /> parsed row awaits a person&apos;s check
          </span>
        )}
      </p>

      <Section
        title="Agent"
        aside={
          <button
            onClick={startRun}
            disabled={starting || data.run_in_progress || data.quotes.length === 0 || !!allowance?.reason}
            className="rounded bg-slate-900 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-40"
          >
            {data.run_in_progress ? "A run is in progress" : starting ? "Starting…" : "Run the agent on this item"}
          </button>
        }
      >
        {runError && <ErrorBox message={runError} />}
        {allowance &&
          (allowance.reason ? (
            <p className="mb-3 text-sm text-amber-800">{allowance.reason}</p>
          ) : (
            <p className="mb-3 text-xs text-slate-500">
              Live runs call the model.{" "}
              {allowance.left_for_you !== null && <>You have {allowance.left_for_you} left today. </>}
              The site has {allowance.left_today} left in the last 24 hours, and has spent{" "}
              {allowance.spent_this_month_usd} of its {allowance.monthly_cap_usd} USD monthly cap.
            </p>
          ))}
        <p className="mb-3 text-sm text-slate-600">
          The agent checks compliance and stages a bid draft or RFQs for your approval. It cannot approve or send
          anything.
        </p>
        {data.runs.length === 0 ? (
          <p className="text-sm text-slate-500">No runs yet.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {data.runs.map((r) => (
              <li key={r.run_id}>
                <Link className="text-sky-700 hover:underline" href={`/runs/${r.run_id}`}>
                  {when(r.started_at)}
                </Link>{" "}
                <Badge value={r.status} /> <span className="text-slate-500">{r.model}</span>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Staged for approval">
        {data.bid_drafts.length === 0 && data.rfqs.length === 0 ? (
          <p className="text-sm text-slate-500">Nothing staged for this item.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {data.bid_drafts.map((d) => (
              <li key={`d${d.draft_id}`}>
                <Link className="text-sky-700 hover:underline" href={`/bid-drafts/${d.draft_id}`}>
                  Bid draft {d.draft_id}
                </Link>{" "}
                for {d.quote_id}, version {d.version} <Badge value={d.status} />
              </li>
            ))}
            {data.rfqs.map((r) => (
              <li key={`r${r.rfq_id}`}>
                <Link className="text-sky-700 hover:underline" href={`/rfqs/${r.rfq_id}`}>
                  RFQ {r.rfq_id}
                </Link>{" "}
                to {r.supplier_name} for {r.requested_docs.join(", ")}, version {r.version} <Badge value={r.status} />
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Quotes and compliance (rules engine)">
        {assessment && (
          <p className="mb-3 text-sm">
            <span className="font-medium">Selection:</span> {assessment.selection.reason}
          </p>
        )}
        {data.quotes.length === 0 ? (
          <p className="text-sm text-slate-500">No quotes for this item.</p>
        ) : (
          <table className="w-full">
            <thead>
              <tr>
                <th className={th}>Quote</th>
                <th className={th}>Supplier / maker</th>
                <th className={`${th} text-right`}>Unit price (USD/kg)</th>
                <th className={th}>Basis</th>
                <th className={th}>Result</th>
                <th className={th}>Checks</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.quotes.map((q) => {
                const a = byQuote.get(q.quote_id);
                return (
                  <tr key={q.quote_id}>
                    <td className={`${td} font-mono`}>
                      {q.quote_id}
                      {assessment?.selection.selected_quote_id === q.quote_id && (
                        <span className="ml-1 text-xs font-sans text-emerald-700">selected</span>
                      )}
                      {assessment?.selection.tied_quote_ids.includes(q.quote_id) && (
                        <span className="ml-1 text-xs font-sans text-amber-700">tied</span>
                      )}
                    </td>
                    <td className={td}>
                      {q.supplier_name}
                      <span className="block text-xs text-slate-500">{q.manufacturer_name}</span>
                    </td>
                    <td className={`${td} text-right font-mono`}>{q.unit_price_usd}</td>
                    <td className={td}>
                      {q.price_basis} · {q.transport_mode}
                    </td>
                    <td className={td}>{a && <Badge value={a.verdict} />}</td>
                    <td className={td}>
                      {a?.checks
                        .filter((c) => c.result !== "pass")
                        .map((c) => (
                          <div key={c.check} className="mb-1">
                            <Badge value={c.result} /> {c.reason} <Cites citations={c.citations} />
                          </div>
                        ))}
                      {a && a.checks.every((c) => c.result === "pass") && (
                        <span className="text-xs text-slate-500">All checks pass</span>
                      )}
                      {a && a.rfq_documents.length > 0 && (
                        <div className="text-xs text-slate-500">Missing: {a.rfq_documents.join(", ")}</div>
                      )}
                      {a?.price && (
                        <div className="text-xs text-slate-500">
                          C&amp;F total {a.price.total_usd} USD; commission {a.price.commission_usd} USD shown
                          separately
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Section>
    </Page>
  );
}
