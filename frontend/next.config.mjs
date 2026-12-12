import path from "path";
import { fileURLToPath } from "url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // 用 127.0.0.1 打开 dev 时，动态地图包和 HMR 会被当成跨源拦住，地图一直停在「加载中」。
  allowedDevOrigins: ["127.0.0.1"],
  // GOAL-20261129-04：显式 pin Turbopack workspace root 到本 app 目录
  //（官方 monorepo 修复）。缺省自动探测在 worktree checkout（同仓多
  // worktree）下解析歧义导致 next 包解析失败；显式 root 对常规 checkout
  // 零行为变化（探测结果本就是本目录）。
  turbopack: {
    root: __dirname,
  },
  transpilePackages: ["react-map-gl"],
  output: "standalone",
  experimental: {
    optimizePackageImports: ["lucide-react", "recharts", "framer-motion"],
  },
  // audit ISSUE-021（#1348）：此前应用层零安全响应头。
  // CSP is generated per request in proxy.ts; one nonce protects Next and the theme bootstrap.
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          ...(process.env.ENABLE_HSTS === "true" ? [{ key: "Strict-Transport-Security", value: "max-age=31536000; includeSubDomains" }] : []),
          {
            key: "Permissions-Policy",
            value: "camera=(), microphone=(), geolocation=(self)",
          },
        ],
      },
    ]
  },
}

export default nextConfig
