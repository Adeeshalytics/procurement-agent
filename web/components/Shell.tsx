"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { useMe } from "@/lib/useMe";

const NAV = [
  { href: "/", label: "Review" },
  { href: "/tenders", label: "Tenders" },
  { href: "/runs", label: "Agent runs" },
];

export function Shell({ children }: { children: React.ReactNode }) {
  const { me, isVisitor } = useMe();
  const path = usePathname();
  const router = useRouter();

  async function signOut() {
    await api("/auth/logout", { method: "POST" }).catch(() => undefined);
    router.replace("/login");
  }

  return (
    <div className="flex min-h-screen flex-col">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center gap-6 px-6 py-3">
          <span className="font-semibold">Procurement agent</span>
          <nav className="flex gap-4 text-sm">
            {NAV.map((n) => {
              const active = n.href === "/" ? path === "/" : path.startsWith(n.href);
              return (
                <Link
                  key={n.href}
                  href={n.href}
                  className={active ? "font-medium text-slate-900" : "text-slate-500 hover:text-slate-900"}
                >
                  {n.label}
                </Link>
              );
            })}
          </nav>
          <span className="ml-auto text-sm text-slate-600">{me?.display_name}</span>
          <button onClick={signOut} className="text-sm text-sky-700 hover:underline">
            {isVisitor ? "Sign in as a reviewer" : "Sign out"}
          </button>
        </div>
      </header>
      <div className="bg-slate-800 px-6 py-1 text-center text-xs text-slate-200">
        Synthetic data: a fictional buyer, invented suppliers and prices. Nothing here is sent anywhere.
      </div>
      {isVisitor && (
        <div className="bg-amber-50 px-6 py-2 text-center text-sm text-amber-900">
          You are looking around as a visitor. The recorded agent runs show every step; you can read everything,
          start a few live runs, but not approve, reject or edit.
        </div>
      )}
      {children}
    </div>
  );
}
