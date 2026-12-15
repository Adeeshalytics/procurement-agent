import Link from "next/link";
import type { Citation, Status } from "@/lib/api";

const STATUS: Record<string, string> = {
  pending_approval: "bg-amber-100 text-amber-900 ring-amber-300",
  approved: "bg-emerald-100 text-emerald-900 ring-emerald-300",
  rejected: "bg-rose-100 text-rose-900 ring-rose-300",
  succeeded: "bg-emerald-100 text-emerald-900 ring-emerald-300",
  running: "bg-sky-100 text-sky-900 ring-sky-300",
  starting: "bg-sky-100 text-sky-900 ring-sky-300",
  failed: "bg-rose-100 text-rose-900 ring-rose-300",
  stopped: "bg-orange-100 text-orange-900 ring-orange-300",
  pass: "bg-emerald-50 text-emerald-800 ring-emerald-200",
  fail: "bg-rose-50 text-rose-800 ring-rose-200",
  needs_review: "bg-amber-50 text-amber-900 ring-amber-200",
  gap: "bg-amber-50 text-amber-900 ring-amber-200",
  not_checked: "bg-slate-100 text-slate-700 ring-slate-200",
  compliant: "bg-emerald-50 text-emerald-800 ring-emerald-200",
  non_compliant: "bg-rose-50 text-rose-800 ring-rose-200",
};

export function Badge({ value }: { value: Status | string }) {
  return (
    <span
      className={`inline-flex items-center rounded px-1.5 py-0.5 text-xs font-medium ring-1 ring-inset whitespace-nowrap ${
        STATUS[value] ?? "bg-slate-100 text-slate-700 ring-slate-200"
      }`}
    >
      {value.replace(/_/g, " ")}
    </span>
  );
}

export function Cites({ citations }: { citations: Citation[] }) {
  if (!citations.length) return null;
  return (
    <span className="text-xs text-slate-500">
      {citations.map((c) => `${c.section} ${c.clause_no}${c.page ? ` (p. ${c.page})` : ""}`).join("; ")}
    </span>
  );
}

export function Page({
  title,
  back,
  children,
}: {
  title: React.ReactNode;
  back?: { href: string; label: string };
  children: React.ReactNode;
}) {
  return (
    <main className="mx-auto w-full max-w-6xl px-6 py-6">
      {back && (
        <Link href={back.href} className="text-sm text-sky-700 hover:underline">
          ← {back.label}
        </Link>
      )}
      <h1 className="mb-4 mt-1 text-xl font-semibold">{title}</h1>
      {children}
    </main>
  );
}

export function Section({ title, children, aside }: { title: string; children: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <section className="mb-6 rounded-lg border border-slate-200 bg-white">
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-2">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-600">{title}</h2>
        {aside}
      </div>
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Loading({ error }: { error: string | null }) {
  return error ? <ErrorBox message={error} /> : <p className="text-sm text-slate-500">Loading…</p>;
}

export function ErrorBox({ message }: { message: string }) {
  return (
    <p role="alert" className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800">
      {message}
    </p>
  );
}

export function when(iso: string | null | undefined) {
  return iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "";
}

export const th = "px-3 py-2 text-left text-xs font-semibold uppercase tracking-wide text-slate-500";
export const td = "px-3 py-2 align-top text-sm";
