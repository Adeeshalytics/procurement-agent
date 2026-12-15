import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

// Sends visitors without a session cookie to the sign-in page. This is a convenience only:
// FastAPI checks the session on every request and is what actually protects the data.
export function proxy(request: NextRequest) {
  if (!request.cookies.has("pa_session")) {
    const url = new URL("/login", request.url);
    const next = request.nextUrl.pathname + request.nextUrl.search;
    if (next !== "/") url.searchParams.set("next", next);
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!login|api|_next/static|_next/image|favicon.ico).*)"],
};
