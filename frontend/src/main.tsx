import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'
import './board.css'
import './board-v4.css'
import './theme-v5.css'
import './theme-v6.css'
import './minute-review.css'
import './volume-structure.css'
import './watch-archive.css'
import './follow-watch.css'
import './desktop.css'
import './cloud.css'
import './conclusion-first.css'
import './ingest-banner.css'
import App from './board/BoardApp.tsx'
import { cloudBootstrap, syncAppMode } from './cloud'
import { initTransport } from './transport'

function showCloudBootError(message: string): void {
  const root = document.getElementById('root')
  if (!root) return
  root.innerHTML = ''
  const box = document.createElement('div')
  box.setAttribute('role', 'alert')
  box.style.cssText =
    'max-width:560px;margin:18vh auto;padding:24px 28px;border:1px solid #365566;' +
    'border-radius:14px;background:#0d1a22;color:#edf3ef;font:14px/1.7 system-ui;'
  const title = document.createElement('h1')
  title.textContent = '无法连接 Kagent 云端'
  title.style.cssText = 'margin:0 0 8px;font-size:22px;'
  const body = document.createElement('p')
  body.textContent = message
  body.style.cssText = 'margin:0;color:#b8c7c5;'
  const hint = document.createElement('p')
  hint.textContent = '请从 Kagent 桌面端启动；或检查远程后端地址是否可达。'
  hint.style.cssText = 'margin:10px 0 0;color:#91a6a8;'
  box.append(title, body, hint)
  root.append(box)
}

async function boot(): Promise<void> {
  try {
    // Electron preload bridge（桌面）优先；浏览器/开发态回退 HTTP。必须在第一次 api 调用前确定。
    await initTransport()
    // 先确认后端 edition：local 清掉旧云端标记，cloud 再记住机器码。
    await syncAppMode()
    await cloudBootstrap()
  } catch (err) {
    console.error('[cloud] boot failed:', err)
    showCloudBootError(err instanceof Error ? err.message : String(err))
    return
  }
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
}

void boot()
