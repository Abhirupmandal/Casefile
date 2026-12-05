import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react()],
  base: './',
  server: {
    port: 3000,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/health': 'http://127.0.0.1:8000',
      '/ready': 'http://127.0.0.1:8000'
    }
  },
  // @ts-ignore
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
    // Coverage is measured over shipped console code only: tests, the Vite
    // bootstrap and the type-only modules are excluded so the number tracks
    // what a regression in a view would actually break.
    coverage: {
      provider: 'v8',
      reporter: ['text'],
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/test/**', 'src/main.tsx', 'src/types/**'],
      // Floors sit a few points under the measured baseline (85.5% lines /
      // 83.4% statements) so an untested view fails CI instead of quietly
      // lowering the number.
      thresholds: {
        statements: 78,
        branches: 72,
        functions: 70,
        lines: 80
      }
    }
  }
})
