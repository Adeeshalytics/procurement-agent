"use client";

import type { Me } from "./api";
import { useData } from "./useData";

/** The signed-in person. Visitors (the public demo) can read but not decide or edit. */
export function useMe() {
  const { data } = useData<Me>("/auth/me");
  return { me: data, isVisitor: data?.role === "visitor" };
}
