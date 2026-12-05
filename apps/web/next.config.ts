import type { NextConfig } from "next";

const apiOrigin = process.env.API_ORIGIN ?? "http://localhost:8000";
// Hostnames besides localhost that may use the dev server, comma-separated.
const devOrigins = process.env.ALLOWED_DEV_ORIGINS?.split(",").map((host) => host.trim()).filter(Boolean);

const nextConfig: NextConfig = {
  output: "standalone",
  serverExternalPackages: ["@copilotkit/runtime", "@ag-ui/client"],
  env: { COPILOTKIT_TELEMETRY_DISABLED: "true" },
  allowedDevOrigins: devOrigins,
  cacheComponents: true,
  partialPrefetching: true,
  experimental: {
    agentUpgrade: "security",
    // Uploads of up to 20 MB pass through the /api rewrite.
    proxyClientMaxBodySize: "21mb",
  },
  turbopack: {
    resolveAlias: {
      "@jetbrains/websandbox": "./src/lib/generative-ui/sandbox.ts",
      "websandbox-native": "./node_modules/@jetbrains/websandbox/dist/websandbox.js",
    },
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async redirects() {
    return [
      { source: "/", destination: "/chat", permanent: false },
      { source: "/explore", destination: "/explore/search", permanent: false },
    ];
  },
  async headers() {
    return [{ source: "/:path*", headers: [
      // Only this app may frame its pages, which keeps other sites from overlaying them.
      { key: "Content-Security-Policy", value: "frame-src 'self' blob:; img-src 'self' data: blob:; frame-ancestors 'self'" },
      { key: "Referrer-Policy", value: "same-origin" },
      { key: "X-DNS-Prefetch-Control", value: "off" },
    ] }];
  },
  // The browser only talks to this origin, which forwards API calls to the backend.
  async rewrites() {
    return { fallback: [{ source: "/api/:path*", destination: `${apiOrigin}/api/:path*` }] };
  },
};

export default nextConfig;
