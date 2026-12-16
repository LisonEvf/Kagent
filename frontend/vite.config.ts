import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // Windows 上 localhost 可能先解析成 127.0.0.1，也可能解析成 ::1。
    // 默认只监听 ::1 时，Chrome 偶尔会落到 ERR_CONNECTION_REFUSED（本机实测）；
    // 监听全部地址后 http://localhost:5173 与 http://127.0.0.1:5173 都能进。
    host: true,
    port: 5173,
    strictPort: false,
    // Windows：编辑器原子写会生成 .xxx.tmpdir 临时目录，Vite 的 fs watcher 会 EBUSY 崩掉
    watch: {
      // Windows 上 fs watcher 会因 EBUSY 静默失效（表现为改了代码页面不更新），
      // 用轮询保证 HMR 可靠。
      usePolling: true,
      interval: 400,
      ignored: ['**/*.tmpdir/**', '**/node_modules/**', '**/.git/**', '**/dist/**'],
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
