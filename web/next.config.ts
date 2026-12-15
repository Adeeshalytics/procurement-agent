import type { NextConfig } from "next";

// FastAPI serves /api/*. The browser only talks to this site, so the session cookie stays
// first-party (SameSite=Strict) and no CORS is needed. API_URL is read at build time.
const apiUrl = process.env.API_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  // Every screen shows live, per-user data, so nothing is cached or prerendered (decision 82)
  cacheComponents: false,
  output: "standalone",
  poweredByHeader: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiUrl}/api/:path*` }];
  },
};

export default nextConfig;
