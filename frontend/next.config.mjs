/** @type {import('next').NextConfig} */
const backendOrigin = (process.env.HAVEN_BACKEND_ORIGIN || 'http://127.0.0.1:8000').replace(/\/+$/, '');
const nextConfig = {
  async rewrites() {
    return ['/capabilities', '/api/v3/trade/calculate', '/api/v3/trade/scenarios', '/api/v3/trade/policies'].map(source => ({
      source, destination: backendOrigin + source,
    })).concat({ source: '/api/v3/trade/workspace/:path*', destination: '/api/local-workspace/:path*' });
  },
  distDir: process.env.HAVEN_VERIFY_BUILD === '1' ? '.next-verification' : '.next',
  webpack: (config) => {
    config.resolve = config.resolve || {};
    config.resolve.fallback = {
      ...(config.resolve.fallback || {}),
      canvas: false,
    };
    return config;
  },
};

export default nextConfig;
