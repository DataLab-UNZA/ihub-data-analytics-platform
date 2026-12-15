/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // A self-contained server in .next/standalone, copied into the image by web/Dockerfile.
  output: 'standalone',
  experimental: {
    // The proxy (src/proxy.js) buffers request bodies; a publication's PDF may be 20 MB
    // (ADR-027). Nginx still limits every other path to 5 MB.
    proxyClientMaxBodySize: '21mb',
  },
};

export default nextConfig;
