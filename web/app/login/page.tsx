"use client";

import { useState } from "react";
import { api, ApiError } from "@/lib/api";

function safeNext(): string {
  const next = new URLSearchParams(window.location.search).get("next") ?? "/";
  // Only same-site paths: never redirect to another origin after sign-in
  return next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

export default function LoginPage() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/auth/login", { method: "POST", body: { username, password } });
      window.location.assign(safeNext());
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not reach the server.");
      setBusy(false);
    }
  }

  async function visit() {
    setBusy(true);
    setError(null);
    try {
      await api("/auth/visit", { method: "POST" });
      // A full page load on purpose, so every screen starts with the new session
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/runs");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not reach the server.");
      setBusy(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center px-4">
      <form onSubmit={submit} className="w-full max-w-sm rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="text-lg font-semibold">Procurement agent</h1>
        <p className="mb-5 text-sm text-slate-500">Sign in to review drafts and RFQs.</p>
        <label className="mb-1 block text-sm font-medium" htmlFor="username">
          Username
        </label>
        <input
          id="username"
          autoComplete="username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          className="mb-4 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          required
        />
        <label className="mb-1 block text-sm font-medium" htmlFor="password">
          Password
        </label>
        <input
          id="password"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className="mb-4 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          required
        />
        {error && (
          <p role="alert" className="mb-4 text-sm text-rose-700">
            {error}
          </p>
        )}
        <button
          disabled={busy}
          className="w-full rounded bg-slate-900 px-3 py-2 text-sm font-medium text-white disabled:opacity-50"
        >
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <button
          type="button"
          onClick={visit}
          disabled={busy}
          className="mt-3 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
        >
          Look around without an account
        </button>
        <p className="mt-4 text-xs text-slate-500">
          Synthetic data only. Visitors can read everything and watch recorded agent runs. Reviewer accounts are
          created by an administrator.
        </p>
      </form>
    </main>
  );
}
