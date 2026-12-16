"use client";

import { useState } from "react";
import { api, ApiError, type ApprovalRecord, type Status } from "@/lib/api";
import { useMe } from "@/lib/useMe";
import { Badge, ErrorBox, when } from "./ui";

/** Approve or reject one version of a draft. The version shown is the version decided. */
export function Decision({
  path,
  version,
  status,
  onDone,
}: {
  path: string;
  version: number;
  status: Status;
  onDone: () => void;
}) {
  const [comment, setComment] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { isVisitor } = useMe();

  async function decide(decision: "approved" | "rejected") {
    setBusy(true);
    setError(null);
    try {
      await api(`${path}/decision`, { method: "POST", body: { version, decision, comment: comment || null } });
      setComment("");
      onDone();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }

  if (status !== "pending_approval") {
    return (
      <p className="text-sm text-slate-600">
        Version {version} is <Badge value={status} />. Editing it returns it to pending approval.
      </p>
    );
  }
  if (isVisitor) {
    return (
      <p className="text-sm text-slate-600">
        Version {version} waits for a reviewer. Visitors can look but not approve or reject.
      </p>
    );
  }
  return (
    <div>
      <label htmlFor="comment" className="mb-1 block text-sm font-medium">
        Comment <span className="font-normal text-slate-500">(required to reject)</span>
      </label>
      <textarea
        id="comment"
        value={comment}
        onChange={(e) => setComment(e.target.value)}
        rows={2}
        maxLength={2000}
        className="mb-3 w-full rounded border border-slate-300 px-3 py-2 text-sm"
      />
      {error && <ErrorBox message={error} />}
      <div className="mt-3 flex gap-3">
        <button
          disabled={busy}
          onClick={() => decide("approved")}
          className="rounded bg-emerald-700 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
        >
          Approve version {version}
        </button>
        <button
          disabled={busy || !comment.trim()}
          onClick={() => decide("rejected")}
          className="rounded border border-rose-300 bg-white px-4 py-2 text-sm font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-50"
        >
          Reject
        </button>
      </div>
      <p className="mt-2 text-xs text-slate-500">
        Approving records your name and this version. Nothing is sent: approved items are ready for you to use.
      </p>
    </div>
  );
}

export function History({ approvals }: { approvals: ApprovalRecord[] }) {
  if (!approvals.length) return <p className="text-sm text-slate-500">No decisions yet.</p>;
  return (
    <ul className="space-y-2">
      {approvals.map((a) => (
        <li key={a.approval_id} className="text-sm">
          <Badge value={a.decision} /> version {a.draft_version} by {a.decided_by_name} on {when(a.decided_at)}
          {a.comment && <span className="block pl-1 text-slate-600">“{a.comment}”</span>}
        </li>
      ))}
    </ul>
  );
}
