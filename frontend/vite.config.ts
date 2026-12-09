import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
export default defineConfig({
  plugins: [react()],
  server: {
    port: 3020,
    strictPort: true,
    proxy: {
      '/api': { target: process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:3021', changeOrigin: true },
      '/health': { target: process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:3021', changeOrigin: true },
    },
  },
  test: { environment: 'jsdom', exclude: ['e2e/**', 'node_modules/**'] },
})
