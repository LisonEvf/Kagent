import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Electron 生产包需要严格的 CSP；普通浏览器开发/预览不注入，否则 Vite HMR
// 和同源 HTTP 代理会被 `connect-src 'none'` 拦住。打包脚本在构建前设置
// KAGENT_ELECTRON_BUILD=1。
const ELECTRON_CSP =
  "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; " +
  "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'none'; " +
  "media-src 'none'; object-src 'none'; base-uri 'self'; form-action 'none'"

function electronCspPlugin() {
  return {
    name: 'kagent-electron-csp',
    apply: 'build' as const,
    transformIndexHtml(html: string) {
      if (process.env.KAGENT_ELECTRON_BUILD !== '1') return html
      return html.replace(
        '</head>',
        `    <meta http-equiv="Content-Security-Policy" content="${ELECTRON_CSP}" />\n  </head>`,
      )
    },
  }
}

// https://vitejs.dev/config/
export default defineConfig({
  // 打包后的 Electron 用 file:// loadFile(); 资源必须用相对路径。
  base: './',
  plugins: [react(), electronCspPlugin()],
  server: {
    // 纯客户端工作台只在本机使用，不需要也不应监听局域网。
    // 统一用 127.0.0.1（start.ps1 / README 同址），避免 Windows 上 localhost 落到 ::1。
    host: '127.0.0.1',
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
