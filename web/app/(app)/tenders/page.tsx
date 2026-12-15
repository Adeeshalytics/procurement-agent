"use client";

import Link from "next/link";
import type { TenderRow } from "@/lib/api";
import { useData } from "@/lib/useData";
import { Loading, Page, Section, td, th } from "@/components/ui";

export default function TendersPage() {
  const { data, error } = useData<TenderRow[]>("/tenders");
  return (
    <Page title="Tenders">
      {!data ? (
        <Loading error={error} />
      ) : (
        <Section title={`${data.length} tenders`}>
          <table className="w-full">
            <thead>
              <tr>
                <th className={th}>Tender</th>
                <th className={th}>Buyer</th>
                <th className={th}>Closes</th>
                <th className={`${th} text-right`}>Items</th>
                <th className={`${th} text-right`}>Quoted</th>
                <th className={`${th} text-right`}>Pending drafts</th>
                <th className={`${th} text-right`}>Pending RFQs</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.map((t) => (
                <tr key={t.tender_id}>
                  <td className={td}>
                    <Link className="text-sky-700 hover:underline" href={`/tenders/${t.tender_id}`}>
                      {t.tender_id}
                    </Link>{" "}
                    <span className="text-slate-500">{t.reference}</span>
                  </td>
                  <td className={td}>{t.buyer_name}</td>
                  <td className={td}>{t.closing_date}</td>
                  <td className={`${td} text-right`}>{t.items}</td>
                  <td className={`${td} text-right`}>{t.quoted_items}</td>
                  <td className={`${td} text-right`}>{t.pending_drafts || ""}</td>
                  <td className={`${td} text-right`}>{t.pending_rfqs || ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}
    </Page>
  );
}
