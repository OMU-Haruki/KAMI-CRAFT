import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // plain files for a static host (render.yaml sets this); `next start` is used otherwise
  output: process.env.STATIC_EXPORT === "1" ? "export" : undefined,
  experimental: {
    agentUpgrade: "security",
  },
  // 3D preview libraries ship untranspiled ESM
  transpilePackages: ["three"],
};

export default nextConfig;
