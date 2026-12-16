"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type BidDraft } from "@/lib/api";
import { useData } from "@/lib/useData";
import { useMe } from "@/lib/useMe";
import { Decision, History } from "@/components/Decision";
import { Badge, Cites, ErrorBox, Loading, Page, Section, td, th, when } from "@/components/ui";

export default function BidDraftPage() {
  const { id } = useParams<{ id: string }>();
  const { data, error, reload } = useData<BidDraft>(`/bid-drafts/${encodeURIComponent(id)}`);

  if (!data) {
    return (
      <Page title={`Bid draft ${id}`}>
        <Loading error={error} />
      </Page>
    );
  }
  const c = data.content;

  return (
    <Page
      title={
        <>
          Bid draft {data.draft_id}: {c.item.material_name} <Badge value={data.status} />
        </>
      }
      back={{ href: `/items/${data.item_id}`, label: data.item_id }}
    >
      <p className="mb-4 text-sm text-slate-600">
        {c.tender.reference} for {c.tender.buyer_name}, closing {c.tender.closing_date} · item {c.item.item_no},{" "}
        {c.item.quantity_kg} kg · quote {c.quote_id} from {c.supplier.name} (maker {c.manufacturer.name},{" "}
        {c.manufacturer.country}) · version {data.version}
        {data.created_by_run_id && (
          <>
            {" "}
            · staged by{" "}
            <Link className="text-sky-700 hover:underline" href={`/runs/${data.created_by_run_id}`}>
              agent run
            </Link>
          </>
        )}
      </p>

      {c.attention.length > 0 && (
        <div className="mb-6 rounded border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          {c.attention.map((a) => (
            <p key={a}>{a}</p>
          ))}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Section title="Price (C&F)">
            {c.price ? (
              <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-4">
                <dt className="text-slate-500">Unit price (USD/kg)</dt>
                <dt className="text-slate-500">Quantity (kg)</dt>
                <dt className="text-slate-500">C&amp;F total (USD)</dt>
                <dt className="text-slate-500">Commission (USD)</dt>
                <dd className="font-mono">{c.price.unit_price_usd}</dd>
                <dd className="font-mono">{c.price.quantity_kg}</dd>
                <dd className="font-mono font-semibold">{c.price.total_usd}</dd>
                <dd className="font-mono">
                  {c.price.commission_usd}{" "}
                  <span className="font-sans text-xs text-slate-500">at {c.price.commission_rate}</span>
                </dd>
              </dl>
            ) : (
              <p className="text-sm text-slate-500">No C&amp;F price on this quote.</p>
            )}
            <p className="mt-2 text-xs text-slate-500">{c.commission_note}</p>
          </Section>

          <Section title="Statement of compliance: required vs offered">
            <table className="w-full">
              <thead>
                <tr>
                  <th className={th}>Requirement</th>
                  <th className={th}>Required</th>
                  <th className={th}>Offered</th>
                  <th className={th}>Result</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {c.required_vs_offered.map((r, i) => (
                  <tr key={i}>
                    <td className={`${td} font-medium`}>
                      {r.requirement}
                      <div>
                        <Cites citations={r.citations} />
                      </div>
                    </td>
                    <td className={td}>{r.required}</td>
                    <td className={td}>{r.offered}</td>
                    <td className={td}>
                      <Badge value={r.result} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-3 text-xs text-slate-500">Built by {c.generated_by}.</p>
          </Section>
        </div>

        <div>
          <Section title="Decision">
            <Decision
              path={`/bid-drafts/${data.draft_id}`}
              version={data.version}
              status={data.status}
              onDone={reload}
            />
          </Section>
          <Section title="Reviewer note">
            <NoteEditor key={data.version} draft={data} onSaved={reload} />
          </Section>
          <Section title="History">
            <History approvals={data.approvals} />
          </Section>
        </div>
      </div>
    </Page>
  );
}

/** Keyed by version, so it starts again from the saved note whenever the draft changes. */
function NoteEditor({ draft, onSaved }: { draft: BidDraft; onSaved: () => void }) {
  const [note, setNote] = useState(draft.reviewer_note ?? "");
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const { isVisitor } = useMe();

  async function saveNote() {
    setSaving(true);
    setSaveError(null);
    try {
      await api(`/bid-drafts/${draft.draft_id}`, {
        method: "PATCH",
        body: { version: draft.version, reviewer_note: note || null },
      });
      onSaved();
    } catch (e) {
      setSaveError(e instanceof ApiError ? e.message : "Could not reach the server.");
      setSaving(false);
    }
  }

  if (isVisitor) {
    return <p className="text-sm text-slate-600">{draft.reviewer_note || "No reviewer note."}</p>;
  }
  return (
    <>
      <textarea
        aria-label="Reviewer note"
        value={note}
        onChange={(e) => setNote(e.target.value)}
        rows={3}
        maxLength={2000}
        className="mb-2 w-full rounded border border-slate-300 px-3 py-2 text-sm"
      />
      {saveError && <ErrorBox message={saveError} />}
      <button
        onClick={saveNote}
        disabled={saving || note === (draft.reviewer_note ?? "")}
        className="mt-2 rounded border border-slate-300 px-3 py-1.5 text-sm disabled:opacity-40"
      >
        Save note
      </button>
      <p className="mt-2 text-xs text-slate-500">
        Saving makes a new version and returns the draft to pending approval. Prices, results and citations cannot
        be edited.
        {draft.updated_by && ` Last edited by ${draft.updated_by} on ${when(draft.updated_at)}.`}
      </p>
    </>
  );
}
