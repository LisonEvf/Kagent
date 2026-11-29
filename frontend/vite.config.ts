import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: false,
    // Windows：编辑器原子写会生成 .xxx.tmpdir 临时目录，Vite 的 fs watcher 会 EBUSY 崩掉
    watch: {
      ignored: ['**/*.tmpdir/**', '**/node_modules/**', '**/.git/**'],
    },
    // Proxy agent SSE + REST to the Python backend once built.
    // Until then the frontend serves a demo SSE stream (see src/store/demoSse.ts).
    proxy: {
      '/sse': 'http://127.0.0.1:8000',
      '/api': 'http://127.0.0.1:8000',
    },
  },
  preview: {
    port: 4173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
    },
  },
  build: {
    target: 'es2020',
    sourcemap: false,
    chunkSizeWarningLimit: 1500,
  },
})
