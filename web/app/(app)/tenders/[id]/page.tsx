"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import type { TenderDetail } from "@/lib/api";
import { useData } from "@/lib/useData";
import { Badge, Loading, Page, Section, td, th } from "@/components/ui";

export default function TenderPage() {
  const { id } = useParams<{ id: string }>();
  const { data, error } = useData<TenderDetail>(`/tenders/${encodeURIComponent(id)}`);
  return (
    <Page title={data ? `${data.tender_id} · ${data.reference}` : id} back={{ href: "/tenders", label: "Tenders" }}>
      {!data ? (
        <Loading error={error} />
      ) : (
        <>
          <p className="mb-4 text-sm text-slate-600">
            {data.buyer_name} · closes {data.closing_date}
          </p>
          <Section title={`${data.items.length} items`}>
            <table className="w-full">
              <thead>
                <tr>
                  <th className={th}>Item</th>
                  <th className={th}>Material</th>
                  <th className={`${th} text-right`}>Quantity (kg)</th>
                  <th className={th}>Transport</th>
                  <th className={`${th} text-right`}>Quotes</th>
                  <th className={th}>Bid draft</th>
                  <th className={`${th} text-right`}>Pending RFQs</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((i) => (
                  <tr key={i.item_id}>
                    <td className={td}>
                      <Link className="text-sky-700 hover:underline" href={`/items/${i.item_id}`}>
                        {i.item_id}
                      </Link>
                      {i.validation_status !== "valid" && (
                        <span className="ml-2">
                          <Badge value="needs_review" />
                        </span>
                      )}
                    </td>
                    <td className={td}>
                      {i.material_name} <span className="text-slate-500">({i.pharmacopoeia_grade})</span>
                    </td>
                    <td className={`${td} text-right font-mono`}>{i.quantity_kg}</td>
                    <td className={td}>{i.transport_mode.replace("_", " ")}</td>
                    <td className={`${td} text-right`}>{i.quotes || ""}</td>
                    <td className={td}>{i.draft_status && <Badge value={i.draft_status} />}</td>
                    <td className={`${td} text-right`}>{i.pending_rfqs || ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Section>
        </>
      )}
    </Page>
  );
}
