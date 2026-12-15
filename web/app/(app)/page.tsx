"use client";

import Link from "next/link";
import type { Queue } from "@/lib/api";
import { useData } from "@/lib/useData";
import { Loading, Page, Section, td, th, when } from "@/components/ui";

export default function ReviewPage() {
  const { data, error } = useData<Queue>("/queue");
  return (
    <Page title="Waiting for your decision">
      {!data ? (
        <Loading error={error} />
      ) : (
        <>
          <Section title={`Bid drafts (${data.bid_drafts.length})`}>
            {data.bid_drafts.length === 0 ? (
              <p className="text-sm text-slate-500">No bid drafts are waiting.</p>
            ) : (
              <table className="w-full">
                <thead>
                  <tr>
                    <th className={th}>Draft</th>
                    <th className={th}>Item</th>
                    <th className={th}>Supplier</th>
                    <th className={`${th} text-right`}>C&amp;F total (USD)</th>
                    <th className={th}>Version</th>
                    <th className={th}>Staged</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.bid_drafts.map((d) => (
                    <tr key={d.draft_id}>
                      <td className={td}>
                        <Link className="text-sky-700 hover:underline" href={`/bid-drafts/${d.draft_id}`}>
                          Draft {d.draft_id}
                        </Link>
                      </td>
                      <td className={td}>
                        {d.item_id} · {d.material_name}
                      </td>
                      <td className={td}>
                        {d.supplier_name} ({d.quote_id})
                      </td>
                      <td className={`${td} text-right font-mono`}>{d.total_usd ?? "—"}</td>
                      <td className={td}>{d.version}</td>
                      <td className={`${td} text-slate-500`}>{when(d.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Section>
          <Section title={`Supplier RFQs (${data.rfqs.length})`}>
            {data.rfqs.length === 0 ? (
              <p className="text-sm text-slate-500">No RFQs are waiting.</p>
            ) : (
              <table className="w-full">
                <thead>
                  <tr>
                    <th className={th}>RFQ</th>
                    <th className={th}>Item</th>
                    <th className={th}>Supplier</th>
                    <th className={th}>Asks for</th>
                    <th className={th}>Version</th>
                    <th className={th}>Staged</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.rfqs.map((r) => (
                    <tr key={r.rfq_id}>
                      <td className={td}>
                        <Link className="text-sky-700 hover:underline" href={`/rfqs/${r.rfq_id}`}>
                          RFQ {r.rfq_id}
                        </Link>
                      </td>
                      <td className={td}>
                        {r.item_id} · {r.material_name}
                      </td>
                      <td className={td}>{r.supplier_name}</td>
                      <td className={td}>{r.requested_docs.join(", ")}</td>
                      <td className={td}>{r.version}</td>
                      <td className={`${td} text-slate-500`}>{when(r.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Section>
        </>
      )}
    </Page>
  );
}
