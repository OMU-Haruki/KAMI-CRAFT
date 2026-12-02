import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  experimental: {
    agentUpgrade: "security",
  },
  // 3D preview libraries ship untranspiled ESM
  transpilePackages: ["three"],
};

export default nextConfig;
