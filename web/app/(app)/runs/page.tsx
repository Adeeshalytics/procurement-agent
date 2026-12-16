"use client";

import Link from "next/link";
import type { RunRow } from "@/lib/api";
import { useData } from "@/lib/useData";
import { Badge, Loading, Page, Section, td, th, when } from "@/components/ui";

export default function RunsPage() {
  const { data, error } = useData<RunRow[]>("/runs");
  if (!data) {
    return (
      <Page title="Agent runs">
        <Loading error={error} />
      </Page>
    );
  }
  const recorded = data.filter((r) => r.recorded);
  const live = data.filter((r) => !r.recorded);
  return (
    <Page title="Agent runs">
      <p className="mb-4 text-sm text-slate-600">
        Each run is one item: the agent reads the requirements and quotes, runs the compliance rules, and stages a bid
        draft or RFQs for a person to approve. Open a run to see every model call and tool call.
      </p>
      <RunTable title="Recorded runs" runs={recorded} empty="No recorded runs are loaded." />
      <RunTable title="Live runs" runs={live} empty="No live runs yet. Open an item and run the agent on it." />
    </Page>
  );
}

function RunTable({ title, runs, empty }: { title: string; runs: RunRow[]; empty: string }) {
  return (
    <Section title={title}>
      {runs.length === 0 ? (
        <p className="text-sm text-slate-500">{empty}</p>
      ) : (
        <table className="w-full border-collapse">
          <thead>
            <tr className="border-b border-slate-200">
              <th className={th}>Item</th>
              <th className={th}>Material</th>
              <th className={th}>Status</th>
              <th className={th}>Model</th>
              <th className={th}>Started</th>
              <th className={th}>Est. cost (USD)</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.run_id} className="border-b border-slate-100">
                <td className={td}>
                  <Link className="text-sky-700 hover:underline" href={`/runs/${r.run_id}`}>
                    {r.item_id ?? r.tender_id}
                  </Link>
                </td>
                <td className={td}>{r.material_name ?? ""}</td>
                <td className={td}>
                  <Badge value={r.status} />
                </td>
                <td className={td}>{r.model}</td>
                <td className={td}>{when(r.started_at)}</td>
                <td className={td}>{r.cost_usd}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Section>
  );
}
