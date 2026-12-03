import type { NextConfig } from "next";

// Dev-only backend for the `/api/*` rewrite. Electron dev spawns the embedded
// backend on 18788; web development against the standalone server should set
// `YULEOSH_DEV_BACKEND_URL=http://localhost:8080`.
const devBackendUrl =
  process.env.YULEOSH_DEV_BACKEND_URL?.replace(/\/+$/, "") || "http://localhost:18788";

const nextConfig: NextConfig = {
  output: "export",
  images: { unoptimized: true },
  assetPrefix: "/yuleOSH",
  trailingSlash: true,
  // Dev-only proxy: when running `npm run dev`, pages use relative /api/*
  // paths. Without this they hit the Next.js dev server (:3000) instead of the
  // Python backend. In production the static export ignores rewrites (Electron
  // and the Python server both serve/proxy API traffic themselves).
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${devBackendUrl}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
