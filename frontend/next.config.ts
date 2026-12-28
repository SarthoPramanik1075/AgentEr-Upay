import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // End-to-end tests build into their own folder (NEXT_DIST_DIR=.next-e2e), so their API URL is never baked into .next.
  distDir: process.env.NEXT_DIST_DIR || ".next",
};

export default nextConfig;
