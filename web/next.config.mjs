/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  distDir: process.env.CHECKON_WEB_BUILD_DIR || process.env.PAPER_COMPANY_WEB_BUILD_DIR || ".next",
  allowedDevOrigins: ["*.trycloudflare.com", "127.0.0.1", "localhost"],
};

export default nextConfig;
