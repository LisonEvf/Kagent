/** 云端网关（远程后端）的桌面壳握手。
 *
 * 拆分后桌面 exe 只加载远程页面：
 *   https://<云端网关>/?kagent_machine=KAG-XXXX-XXXX-XXXX-XXXX
 *
 * 页面启动时把 machine_code POST 给 /cloud/v1/activate，服务端校验后下发
 * HttpOnly 会话 cookie —— 之后所有 /api/v2/* 与 /sse 请求自动带同源 cookie，
 * 不需要逐个接口改 fetch。URL 里的机器码用完会从地址栏移除，cookie 负责后续。
 */

export interface CloudMe {
  ok: boolean
  machine_code: string
  created_at?: string
  last_seen_at?: string
  hostname?: string
  app_version?: string
  balance_tokens: number
  used_tokens: number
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

function errorDetail(body: unknown, fallback: string): string {
  if (body && typeof body === 'object' && 'detail' in body) {
    const d = (body as { detail?: unknown }).detail
    if (typeof d === 'string' && d) return d
  }
  return fallback
}

/** 桌面壳带 ?kagent_machine=... 进来时，用它换云端的 HttpOnly 会话 cookie。
 *  浏览器开发模式（没有参数）什么都不做，返回 false。 */
export async function cloudBootstrap(): Promise<boolean> {
  const url = new URL(window.location.href)
  const machine = (url.searchParams.get('kagent_machine') || '').trim()
  if (!machine) return isCloudClient()

  // 先去掉地址栏里的机器码（刷新/收藏不再重复激活），再 POST。
  url.searchParams.delete('kagent_machine')
  window.history.replaceState(null, '', url.pathname + url.search + url.hash)
  storage()?.setItem(MACHINE_KEY, machine)

  const res = await fetch('/cloud/v1/activate', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ machine_code: machine }),
  })
  if (!res.ok) {
    let body: unknown = null
    try { body = await res.json() } catch { /* 非 JSON 错误体 */ }
    storage()?.removeItem(ACTIVE_KEY)
    throw new Error(errorDetail(body, `云端激活失败（HTTP ${res.status}）`))
  }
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

export async function redeemCloudCode(code: string): Promise<{ added_tokens: number; balance_tokens: number }> {
  const res = await fetch('/cloud/v1/redeem', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code }),
  })
  let body: unknown = null
  try { body = await res.json() } catch { /* ignore */ }
  if (!res.ok) throw new Error(errorDetail(body, `兑换失败（HTTP ${res.status}）`))
  return body as { added_tokens: number; balance_tokens: number }
}
