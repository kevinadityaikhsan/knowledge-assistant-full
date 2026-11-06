import type { NextConfig } from "next";

const apiOrigin = process.env.API_ORIGIN ?? "http://localhost:8000";
// Hostnames besides localhost that may use the dev server, comma-separated.
const devOrigins = process.env.ALLOWED_DEV_ORIGINS?.split(",").map((host) => host.trim()).filter(Boolean);

const nextConfig: NextConfig = {
  output: "standalone",
  allowedDevOrigins: devOrigins,
  cacheComponents: true,
  partialPrefetching: true,
  experimental: {
    agentUpgrade: "security",
    // Uploads of up to 20 MB pass through the /api rewrite.
    proxyClientMaxBodySize: "21mb",
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async redirects() {
    return [{ source: "/", destination: "/chat", permanent: false }];
  },
  // The browser only talks to this origin; API calls are forwarded to the backend.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiOrigin}/api/:path*` }];
  },
};

export default nextConfig;
