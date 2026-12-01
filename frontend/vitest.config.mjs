import { defineConfig } from 'vitest/config';

export default defineConfig({
  esbuild: {
    loader: 'jsx',
    include: /\.jsx?$/,
    exclude: /node_modules/,
    jsx: 'automatic',
  },
  test: {
    environment: 'jsdom',
  },
});
