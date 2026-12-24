/** 桌面客户端的机器码会话（仅 cloud 版）。
 *
 * 桌面 exe 当前加载本地 agent：
 *   http://127.0.0.1:<port>/?kagent_machine=KAG-XXXX-XXXX-XXXX-XXXX
 *
 * local 无后端版没有 machine 参数；启动时 `syncAppMode()` 会清掉旧 profile 里
 * 残留的 cloud 标记，`cloudBootstrap()` 保持无操作。
 *
 * 机器码直接当 Sub2API 的 API Key 用（Bearer），没有激活交换、也没有会话
 * cookie。页面只把机器码记进 sessionStorage 并将它从地址栏去掉；本机 Python
 * 侧持有同一个机器码去调 Sub2API。
 */

export interface CloudMe {
  ok: boolean
  machine_code: string
  balance_usd: number
  used_tokens: number
  mode?: string
  unit?: string
}

export interface CloudUsageItem {
  id: number
  ts: string
  model: string
  provider: string
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  source: string
}

export interface AppMode {
  edition: 'local' | 'cloud'
  local_llm: boolean
  cloud_account: boolean
}

const ACTIVE_KEY = 'kagent.cloud.active'
const MACHINE_KEY = 'kagent.cloud.machine'

function storage(): Storage | null {
  try {
    return window.sessionStorage
  } catch {
    return null
  }
}

export function isCloudClient(): boolean {
  return storage()?.getItem(ACTIVE_KEY) === '1'
}

export function cloudMachineCode(): string {
  return storage()?.getItem(MACHINE_KEY) ?? ''
}

/** 后端是唯一事实源：local 版清掉旧 WebView profile 里可能残留的云端会话标记。 */
export async function syncAppMode(): Promise<AppMode | null> {
  try {
    const res = await fetch('/api/v2/app/mode', { cache: 'no-store' })
    if (!res.ok) return null
    const mode = (await res.json()) as AppMode
    if (!mode.cloud_account) {
      storage()?.removeItem(ACTIVE_KEY)
      storage()?.removeItem(MACHINE_KEY)
    }
    return mode
  } catch {
    return null
  }
}

function errorDetail(body: unknown, fallback: string): string {
  if (body && typeof body === 'object') {
    for (const key of ['detail', 'message', 'error'] as const) {
      const d = (body as Record<string, unknown>)[key]
      if (typeof d === 'string' && d) return d
    }
  }
  return fallback
}

/** 桌面端带 ?kagent_machine=... 进来时，记住机器码并移除地址栏参数。
 *  不请求激活接口（机器码直接是 Sub2API API Key）。
 *  浏览器开发模式（没有参数）什么都不做，返回 false。 */
export async function cloudBootstrap(): Promise<boolean> {
  const url = new URL(window.location.href)
  const machine = (url.searchParams.get('kagent_machine') || '').trim().toUpperCase()
  if (!machine) return isCloudClient()

  // 先校验格式，再去掉地址栏里的机器码（刷新/收藏不再重复带入）。
  if (!/^KAG(?:-[0-9A-F]{4}){4}$/.test(machine)) {
    storage()?.removeItem(ACTIVE_KEY)
    throw new Error('机器码格式不正确（应为 KAG-XXXX-XXXX-XXXX-XXXX）')
  }
  url.searchParams.delete('kagent_machine')
  window.history.replaceState(null, '', url.pathname + url.search + url.hash)
  storage()?.setItem(MACHINE_KEY, machine)
  storage()?.setItem(ACTIVE_KEY, '1')
  return true
}

export async function fetchCloudMe(): Promise<CloudMe> {
  const res = await fetch('/cloud/v1/me', { credentials: 'same-origin' })
  if (!res.ok) {
    let body: unknown = null
    try { body = await res.json() } catch { /* ignore */ }
    throw new Error(errorDetail(body, `读取账户失败（HTTP ${res.status}）`))
  }
  return (await res.json()) as CloudMe
}

export async function fetchCloudUsage(limit = 20): Promise<CloudUsageItem[]> {
  const res = await fetch(`/cloud/v1/usage?limit=${limit}`, { credentials: 'same-origin' })
  if (!res.ok) return []
  const data = (await res.json()) as { items?: CloudUsageItem[] }
  return data.items ?? []
}

export interface CloudRedeemResult {
  ok: boolean
  type: string
  value: number
  message?: string
}

export async function redeemCloudCode(code: string): Promise<CloudRedeemResult> {
  const res = await fetch('/cloud/v1/redeem', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code }),
  })
  let body: unknown = null
  try { body = await res.json() } catch { /* ignore */ }
  if (!res.ok) throw new Error(errorDetail(body, `兑换失败（HTTP ${res.status}）`))
  return body as CloudRedeemResult
}
