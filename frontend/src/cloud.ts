/** 桌面客户端的机器码会话（仅 cloud 版）。
 *
 * Electron main 在本地页面 URL 上带 `?kagent_machine=KAG-...`；页面启动时记住
 * 机器码并把它从地址栏移除。机器码同时由 Electron main 转给本地 Python 后端。
 *
 * local 无后端版没有 machine 参数；启动时 `syncAppMode()` 会清掉旧 profile 里
 * 残留的 cloud 标记，`cloudBootstrap()` 保持无操作。
 *
 * 机器码直接当 Sub2API 的 API Key 用（Bearer），没有激活交换、也没有会话
 * cookie。页面只把机器码记进 sessionStorage 并将它从地址栏去掉；本机 Python
 * 后端持有同一个机器码去调 Sub2API。账户/兑换请求也统一走 ApiTransport：
 * Electron 里是 IPC bridge，浏览器里是 HTTP。
 */

import { getTransport } from './transport/index.ts'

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

/** 后端是唯一事实源：local 版清掉旧桌面 profile 里可能残留的云端会话标记。 */
export async function syncAppMode(): Promise<AppMode | null> {
  try {
    const mode = await getTransport().invoke<AppMode>('app.get_mode', undefined, { timeoutMs: 5000 })
    if (!mode.cloud_account) {
      storage()?.removeItem(ACTIVE_KEY)
      storage()?.removeItem(MACHINE_KEY)
    }
    return mode
  } catch {
    return null
  }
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
  try {
    return await getTransport().request<CloudMe>('/cloud/v1/me', undefined, 30_000)
  } catch (err) {
    throw new Error(err instanceof Error ? err.message : '读取账户失败')
  }
}

export async function fetchCloudUsage(limit = 20): Promise<CloudUsageItem[]> {
  try {
    const data = await getTransport().request<{ items?: CloudUsageItem[] }>(
      `/cloud/v1/usage?limit=${limit}`, undefined, 30_000,
    )
    return data.items ?? []
  } catch {
    return []
  }
}

export interface CloudRedeemResult {
  ok: boolean
  type: string
  value: number
  message?: string
}

export async function redeemCloudCode(code: string): Promise<CloudRedeemResult> {
  try {
    return await getTransport().request<CloudRedeemResult>('/cloud/v1/redeem', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code }),
    }, 30_000)
  } catch (err) {
    throw new Error(err instanceof Error ? err.message : '兑换失败')
  }
}
