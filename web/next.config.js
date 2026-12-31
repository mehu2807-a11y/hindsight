// API_PROXY_TARGET / NEXT_OUTPUT are set only by the root single-container Dockerfile.
const apiTarget = process.env.API_PROXY_TARGET

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  ...(process.env.NEXT_OUTPUT === "standalone" ? { output: "standalone" } : {}),
  async rewrites() {
    return apiTarget ? [{ source: "/api/:path*", destination: `${apiTarget}/:path*` }] : []
  },
}

module.exports = nextConfig
