"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { api, ApiError, type Rfq } from "@/lib/api";
import { useData } from "@/lib/useData";
import { useMe } from "@/lib/useMe";
import { Decision, History } from "@/components/Decision";
import { Badge, ErrorBox, Loading, Page, Section, when } from "@/components/ui";

export default function RfqPage() {
  const { id } = useParams<{ id: string }>();
  const { data, error, reload } = useData<Rfq>(`/rfqs/${encodeURIComponent(id)}`);

  if (!data) {
    return (
      <Page title={`RFQ ${id}`}>
        <Loading error={error} />
      </Page>
    );
  }
  return (
    <Page
      title={
        <>
          RFQ {data.rfq_id} to {data.supplier_name} <Badge value={data.status} />
        </>
      }
      back={{ href: `/items/${data.item_id}`, label: data.item_id }}
    >
      <p className="mb-4 text-sm text-slate-600">
        {data.item_id} · asks for {data.requested_docs.join(", ")} · to {data.email} · version {data.version}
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
      <RfqEditor key={data.version} rfq={data} onSaved={reload} />
    </Page>
  );
}

/** The email and the decision. Keyed by version, so edits start from the saved text. */
function RfqEditor({ rfq, onSaved }: { rfq: Rfq; onSaved: () => void }) {
  const [subject, setSubject] = useState(rfq.subject);
  const [body, setBody] = useState(rfq.body);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const changed = subject !== rfq.subject || body !== rfq.body;
  const { isVisitor } = useMe();

  async function save() {
    setSaving(true);
    setSaveError(null);
    try {
      await api(`/rfqs/${rfq.rfq_id}`, { method: "PATCH", body: { version: rfq.version, subject, body } });
      onSaved();
    } catch (e) {
      setSaveError(e instanceof ApiError ? e.message : "Could not reach the server.");
      setSaving(false);
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <div className="lg:col-span-2">
        <Section title="Email (not sent)">
          <label htmlFor="subject" className="mb-1 block text-sm font-medium">
            Subject
          </label>
          <input
            id="subject"
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
            readOnly={isVisitor}
            maxLength={300}
            className="mb-3 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <label htmlFor="body" className="mb-1 block text-sm font-medium">
            Body
          </label>
          <textarea
            id="body"
            value={body}
            onChange={(e) => setBody(e.target.value)}
            readOnly={isVisitor}
            rows={16}
            maxLength={10000}
            className="w-full rounded border border-slate-300 px-3 py-2 font-mono text-sm"
          />
          {saveError && <ErrorBox message={saveError} />}
          <div className={isVisitor ? "hidden" : "mt-2 flex items-center gap-3"}>
            <button
              onClick={save}
              disabled={saving || !changed || !subject.trim() || !body.trim()}
              className="rounded border border-slate-300 px-3 py-1.5 text-sm disabled:opacity-40"
            >
              Save changes
            </button>
            {changed && (
              <button
                onClick={() => {
                  setSubject(rfq.subject);
                  setBody(rfq.body);
                }}
                className="text-sm text-slate-500 hover:underline"
              >
                Discard
              </button>
            )}
          </div>
          <p className="mt-2 text-xs text-slate-500">
            Saving makes a new version and returns the RFQ to pending approval. The supplier and the documents asked
            for cannot be changed here.
            {rfq.updated_by && ` Last edited by ${rfq.updated_by}.`}
          </p>
        </Section>
      </div>
      <div>
        <Section title="Decision">
          {changed ? (
            <p className="text-sm text-amber-800">Save or discard your changes before deciding.</p>
          ) : (
            <Decision path={`/rfqs/${rfq.rfq_id}`} version={rfq.version} status={rfq.status} onDone={onSaved} />
          )}
        </Section>
        <Section title="History">
          <p className="mb-2 text-xs text-slate-500">Staged {when(rfq.created_at)}</p>
          <History approvals={rfq.approvals} />
        </Section>
      </div>
    </div>
  );
}
