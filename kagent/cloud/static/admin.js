/* Kagent 云网关管理台（无构建依赖的 vanilla JS）。
 * 数据全部来自 /cloud/v1/admin/*，用 X-Kagent-Admin-Key 请求头鉴权。
 * 所有服务端文本都用 textContent 写入节点 —— 绝不拼 innerHTML。
 */
(() => {
  'use strict'

  const $ = (sel, root = document) => root.querySelector(sel)
  const KEY_STORAGE = 'kagent.admin.key'
  const state = {
    key: safeGet(KEY_STORAGE),
    timer: null,
    refreshing: false,
    overview: null,
    machines: [],
    codes: [],
    cliproxy: null,
    cliproxyError: '',
    machineQuery: '',
    lastErrorText: '',
    toastTimer: null,
  }

  // ------------------------------------------------------------------ utils

  function safeGet(k) { try { return sessionStorage.getItem(k) || '' } catch { return '' } }
  function safeSet(k, v) { try { sessionStorage.setItem(k, v) } catch { /* ignore */ } }
  function safeDel(k) { try { sessionStorage.removeItem(k) } catch { /* ignore */ } }

  const nf = new Intl.NumberFormat('zh-CN')
  const nf1 = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
  const nf2 = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

  function intOf(v) { const n = Number(v); return Number.isFinite(n) ? n : 0 }
  function fmtInt(v) {
    if (v === null || v === undefined || v === '') return '—'
    const n = Number(v)
    return Number.isFinite(n) ? nf.format(Math.round(n)) : '—'
  }
  function fmtPct(v, digits = 1) {
    if (v === null || v === undefined || v === '') return '—'
    const n = Number(v)
    if (!Number.isFinite(n)) return '—'
    return `${n.toFixed(digits)}%`
  }
  function fmtDecimal(v, digits = 1) {
    if (v === null || v === undefined || v === '') return '—'
    const n = Number(v)
    if (!Number.isFinite(n)) return '—'
    return (digits === 2 ? nf2 : nf1).format(n)
  }
  function fmtMb(v) {
    if (v === null || v === undefined || v === '') return '—'
    const n = Number(v)
    if (!Number.isFinite(n)) return '—'
    if (n >= 1024) return `${(n / 1024).toFixed(2)} GB`
    return `${n.toFixed(0)} MB`
  }
  function fmtDuration(seconds) {
    const s = Math.max(0, intOf(seconds))
    const d = Math.floor(s / 86400)
    const h = Math.floor((s % 86400) / 3600)
    const m = Math.floor((s % 3600) / 60)
    if (d > 0) return `${d} 天 ${h} 小时`
    if (h > 0) return `${h} 小时 ${m} 分`
    if (m > 0) return `${m} 分 ${Math.floor(s % 60)} 秒`
    return `${s} 秒`
  }
  function pad2(n) { return String(n).padStart(2, '0') }
  function validDate(iso) { if (!iso) return null; const d = new Date(iso); return Number.isNaN(d.getTime()) ? null : d }
  function fmtDate(iso) {
    const d = validDate(iso)
    if (!d) return '—'
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`
  }
  function fmtClock(iso) {
    const d = validDate(iso)
    if (!d) return '—'
    return `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`
  }
  function fmtAgo(iso) {
    const d = validDate(iso)
    if (!d) return '—'
    const s = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000))
    if (s < 10) return '刚刚'
    if (s < 60) return `${s} 秒前`
    if (s < 3600) return `${Math.floor(s / 60)} 分钟前`
    if (s < 86400) return `${Math.floor(s / 3600)} 小时前`
    return fmtDate(iso)
  }
  function fmtMs(ms) {
    if (ms === null || ms === undefined || ms === '') return '—'
    const n = Number(ms)
    if (!Number.isFinite(n) || n <= 0) return '—'
    if (n < 1000) return `${Math.round(n)} ms`
    return `${(n / 1000).toFixed(2)} s`
  }
  function setText(id, value) {
    const el = document.getElementById(id)
    if (el) el.textContent = value === null || value === undefined ? '—' : String(value)
  }
  function el(tag, className, text) {
    const n = document.createElement(tag)
    if (className) n.className = className
    if (text !== undefined) n.textContent = text
    return n
  }
  function td(text, label, cls) {
    const n = document.createElement('td')
    if (cls) n.className = cls
    n.textContent = text
    if (label) n.dataset.label = label
    return n
  }
  function emptyRow(tbody, cols, message) {
    tbody.textContent = ''
    const tr = document.createElement('tr')
    const cell = document.createElement('td')
    cell.colSpan = cols
    cell.className = 'empty-cell'
    cell.textContent = message
    tr.append(cell)
    tbody.append(tr)
  }
  function setMeter(id, pct) {
    const node = document.getElementById(id)
    if (!node) return
    const v = Math.max(0, Math.min(100, intOf(pct)))
    node.style.setProperty('--v', String(v))
    node.setAttribute('aria-valuenow', String(Math.round(v)))
  }
  function toast(message, tone = 'ok') {
    const box = document.getElementById('toast')
    if (!box) return
    box.textContent = message
    box.className = `toast ${tone === 'error' ? 'is-error' : 'is-ok'}`
    box.hidden = false
    if (state.toastTimer) clearTimeout(state.toastTimer)
    state.toastTimer = setTimeout(() => { box.hidden = true }, tone === 'error' ? 5200 : 2800)
  }

  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true } catch { /* fallthrough */ }
    try {
      const ta = document.createElement('textarea')
      ta.value = text
      ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0'
      document.body.append(ta)
      ta.select()
      const ok = document.execCommand('copy')
      ta.remove()
      return ok
    } catch { return false }
  }

  // --------------------------------------------------------------- API / auth

  class ApiError extends Error {
    constructor(message, status) { super(message); this.name = 'ApiError'; this.status = status }
  }

  async function api(path, options = {}) {
    const headers = { 'X-Kagent-Admin-Key': state.key }
    const init = { method: options.method || 'GET', headers, cache: 'no-store' }
    if (options.body !== undefined) {
      headers['Content-Type'] = 'application/json'
      init.body = JSON.stringify(options.body)
    }
    let res
    try { res = await fetch(path, init) } catch (err) { throw new ApiError('无法连接云网关：' + (err.message || err), 0) }
    let data = null
    try { data = await res.json() } catch { /* not JSON */ }
    if (!res.ok) {
      const msg = data && typeof data === 'object' && data.detail
        ? (typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail))
        : `请求失败（HTTP ${res.status}）`
      throw new ApiError(msg, res.status)
    }
    return data
  }

  function setLive(kind) {
    const pill = document.getElementById('liveState')
    if (!pill) return
    if (kind === 'ok') { pill.className = 'pill is-ok'; pill.textContent = '● 已连接' }
    else if (kind === 'bad') { pill.className = 'pill is-bad'; pill.textContent = '● 连接中断' }
    else { pill.className = 'pill is-idle'; pill.textContent = '● 未登录' }
  }

  function stopTimer() {
    if (state.timer) { clearInterval(state.timer); state.timer = null }
  }

  function startTimer() {
    stopTimer()
    state.timer = setInterval(() => {
      if (document.visibilityState === 'visible' && state.key) refreshAll().catch(() => {})
    }, 5000)
  }

  function handleAuthError(err) {
    if (err instanceof ApiError && (err.status === 401 || err.status === 403 || err.status === 503)) {
      state.key = ''
      safeDel(KEY_STORAGE)
      stopTimer()
      showLogin(err.status === 503 ? err.message : '管理员密钥无效或已失效，请重新输入。')
      return true
    }
    return false
  }

  function showLogin(message = '') {
    stopTimer()
    $('#dashboard').hidden = true
    $('#loginView').hidden = false
    $('#logoutBtn').hidden = true
    $('#refreshBtn').disabled = true
    setLive('idle')
    $('#loginError').textContent = message
    $('#adminKey').disabled = false
    $('#loginBtn').disabled = false
  }

  function showDashboard() {
    $('#loginView').hidden = true
    $('#dashboard').hidden = false
    $('#logoutBtn').hidden = false
    $('#refreshBtn').disabled = false
    setLive('ok')
    $('#loginError').textContent = ''
  }

  // ------------------------------------------------------------------- render

  function applyOverview(o) {
    state.overview = o
    const c = o.connections || {}
    const s = o.system || {}
    const l = o.llm || {}
    const sum = o.summary || {}
    const srv = o.server || {}

    setText('kpiOnline', fmtInt(c.online_machines))
    setText('kpiOnlineSub', `${fmtInt(c.active_sse)} 条 SSE 长连接`)
    setText('kpiReq', fmtInt(c.active_requests))
    setText('kpiReqSub', `累计 ${fmtInt(c.total_requests)} · ${fmtDecimal(c.requests_per_minute, 1)}/分`)
    setText('kpiCpu', fmtPct(s.cpu_percent))
    setText('kpiCpuSub', `${s.cpu_count || '—'} 核 · 进程 ${fmtPct(s.process_cpu_percent)}`)
    setText('kpiMem', fmtPct(s.memory_percent))
    setText('kpiMemSub', `${fmtMb(s.memory_used_mb)} / ${fmtMb(s.memory_total_mb)} · 进程 ${fmtMb(s.process_rss_mb)}`)
    setText('kpiLlm', l.max_concurrency > 0 ? `${intOf(l.active)} / ${intOf(l.max_concurrency)}` : String(intOf(l.active)))
    setText('kpiLlmSub', `累计 ${fmtInt(l.calls)} 次 · 成功 ${fmtInt(l.success)} · 失败 ${fmtInt(l.errors)}`)
    setText('kpiTokens', fmtInt(sum.total_tokens))
    setText('kpiTokensSub', `余额合计 ${fmtInt(sum.total_balance_tokens)} Token`)

    // 系统负载
    setMeter('meterCpu', s.cpu_percent)
    setMeter('meterMemory', s.memory_percent)
    setMeter('meterProcess', s.process_memory_percent)
    setText('sysCpuText', fmtPct(s.cpu_percent))
    const memParts = fmtPct(s.memory_percent)
    setText('sysMemText', `${memParts} · ${fmtMb(s.memory_used_mb)} / ${fmtMb(s.memory_total_mb)}`)
    setText('sysProcText', `${fmtMb(s.process_rss_mb)} · ${fmtPct(s.process_memory_percent, 2)}`)
    setText('kvUptime', fmtDuration(s.uptime_s ?? srv.uptime_s))
    setText('kvProcCpu', fmtPct(s.process_cpu_percent))
    setText('kvLoadAvg', Array.isArray(s.load_avg) && s.load_avg.length ? s.load_avg.map((x) => Number(x).toFixed(2)).join(' / ') : '—')
    setText('kvThreads', fmtInt(s.threads))
    setText('kvCpuCount', fmtInt(s.cpu_count))
    setText('kvPythonPid', `${srv.python || '—'} / ${srv.pid ?? '—'}`)

    // 连接
    setText('connOnline', fmtInt(c.online_machines))
    setText('connSse', fmtInt(c.active_sse))
    setText('connActive', fmtInt(c.active_requests))
    setText('connTotal', fmtInt(c.total_requests))
    setText('connRpm', `${fmtDecimal(c.requests_per_minute, 1)}/分`)

    const onlineList = $('#onlineList')
    onlineList.textContent = ''
    if (Array.isArray(c.online) && c.online.length) {
      c.online.forEach((m) => {
        const chip = el('span', 'chip' + (intOf(m.sse_connections) > 0 ? ' is-sse' : ''))
        const age = m.age_s !== null && m.age_s !== undefined ? fmtDuration(Math.round(Number(m.age_s))) + '前' : ''
        chip.textContent = `${m.machine_code}${intOf(m.sse_connections) > 0 ? ` · SSE ${m.sse_connections}` : ''}${age ? ` · ${age}` : ''}`
        onlineList.append(chip)
      })
    } else {
      onlineList.append(el('span', 'chip', '近 60 秒暂无机器请求'))
    }

    const labels = {
      page: '页面', static: '静态', api: '业务 API', stream: 'SSE', cloud: '账户',
      admin: '管理 API', admin_page: '管理页', health: '健康检查', other: '其他',
    }
    const breakdown = $('#requestBreakdown')
    breakdown.textContent = ''
    const cats = (o.requests && o.requests.by_category) || {}
    Object.keys(labels).forEach((key) => {
      const item = cats[key]
      if (!item || intOf(item.total) === 0) return
      const span = document.createElement('span')
      span.append(document.createTextNode(`${labels[key]} `))
      const b = el('b', '', fmtInt(item.total))
      span.append(b)
      if (intOf(item.active) > 0) span.append(document.createTextNode(` · 在途 ${item.active}`))
      breakdown.append(span)
    })
    if (!breakdown.childNodes.length) breakdown.append(el('span', '', '暂无请求'))

    renderCharts(Array.isArray(o.series) ? o.series : [])
    renderLlm(o)
    renderRecent(o)

    $('#lastRefresh').textContent = fmtClock(new Date().toISOString())
  }

  function paintBars(node, values) {
    if (!node) return
    node.textContent = ''
    const max = Math.max(1, ...values)
    values.forEach((v, i) => {
      const bar = el('span', 'bar' + (i === values.length - 1 ? ' is-tail' : ''))
      bar.style.setProperty('--h', String(Math.max(v > 0 ? 2 : 0, Math.round((v / max) * 100))))
      node.append(bar)
    })
  }

  function renderCharts(series) {
    const reqs = series.map((p) => intOf(p.requests))
    const toks = series.map((p) => intOf(p.tokens))
    const reqTotal = reqs.reduce((a, b) => a + b, 0)
    const tokTotal = toks.reduce((a, b) => a + b, 0)
    const reqMax = reqs.length ? Math.max(...reqs) : 0
    const tokMax = toks.length ? Math.max(...toks) : 0
    paintBars($('#chartRequests'), reqs)
    paintBars($('#chartTokens'), toks)
    const reqNode = $('#chartRequests')
    const tokNode = $('#chartTokens')
    if (reqNode) reqNode.setAttribute('aria-label', `最近 5 分钟 HTTP 请求柱状图：共 ${reqTotal} 次，10 秒峰值 ${reqMax}`)
    if (tokNode) tokNode.setAttribute('aria-label', `最近 5 分钟 LLM Token 柱状图：共 ${tokTotal} token，10 秒峰值 ${tokMax}`)
    setText('chartReqMeta', `合计 ${fmtInt(reqTotal)} · 峰值 ${fmtInt(reqMax)}/10s`)
    setText('chartTokenMeta', `合计 ${fmtInt(tokTotal)} · 峰值 ${fmtInt(tokMax)}/10s`)
  }

  function renderLlmSources(sources, legacy, llm) {
    const tbody = $('#llmSourcesBody')
    if (!tbody) return
    const hint = $('#llmLegacyHint')
    const addBtn = $('#addLlmSourceBtn')
    const importBtn = $('#importCliproxyBtn')
    const exportBtn = $('#exportCliproxyBtn')
    const tableWrap = tbody.closest('.table-wrap')
    const relay = llm && llm.relay_mode === 'cliproxy' ? (llm.cliproxy || {}) : null
    if (relay && relay.enabled) {
      const canManage = relay.management_configured !== false
      if (addBtn) addBtn.style.display = canManage ? '' : 'none'
      if (importBtn) { importBtn.hidden = !canManage; importBtn.style.display = canManage ? '' : 'none' }
      if (exportBtn) { exportBtn.hidden = !canManage; exportBtn.style.display = canManage ? '' : 'none' }
      if (!canManage) {
        if (tableWrap) tableWrap.style.display = 'none'
        if (hint) {
          hint.hidden = false
          hint.textContent = `当前 LLM 上游由 CLIProxyAPI 接管（${relay.base_url || '已配置'}，模型 ${relay.model || '自动'}）。未设置 KAGENT_CLIPROXY_MANAGEMENT_KEY，无法在管理台读写 CLIProxyAPI 配置；请管理员设置该环境变量。`
        }
        tbody.textContent = ''
        return
      }
      if (tableWrap) tableWrap.style.display = ''
      if (hint) {
        hint.hidden = false
        hint.textContent = `上游来源直接存放在 CLIProxyAPI（${relay.base_url || '已配置'}，模型 ${relay.model || '自动'}）。这里的修改立即写回并热更新；也可以直接在 CLIProxyAPI 的 /management.html 或 config.yaml 修改。`
      }
      tbody.textContent = ''
      const sourceRows = state.cliproxy && Array.isArray(state.cliproxy.sources)
        ? state.cliproxy.sources : []
      if (state.cliproxyError) {
        emptyRow(tbody, 7, `读取 CLIProxyAPI 上游失败：${state.cliproxyError}`)
        return
      }
      if (!sourceRows.length) {
        emptyRow(tbody, 7, 'CLIProxyAPI 还没有配置 openai-compatibility 上游。点右上角「添加上游来源」，或直接在 CLIProxyAPI 配置。')
        return
      }
      sourceRows.forEach((s) => {
        const tr = document.createElement('tr')
        tr.append(td(String(intOf(s.priority)), '优先级', 'num'))
        tr.append(td(s.name || '—', '名称'))
        const models = (Array.isArray(s.models) ? s.models : [])
          .map((m) => m.alias ? `${m.name || '—'} → ${m.alias}` : (m.name || '—'))
          .join('；') || '—'
        tr.append(td(models, '模型 → 别名', 'mono'))
        tr.append(td(s.base_url || '—', 'Base URL', 'mono'))
        let keyText = '未配置'
        if (s.has_api_key) {
          keyText = intOf(s.key_count) > 1
            ? `${intOf(s.key_count)} 个 · ${s.api_key_masked || '已配置'}`
            : (s.api_key_masked || '已配置')
        }
        tr.append(td(keyText, 'API Key', 'mono'))
        const statusTd = document.createElement('td')
        statusTd.dataset.label = '状态'
        const pill = el('span', `pill ${s.enabled ? 'is-ok' : 'is-bad'}`, s.enabled ? '启用' : '已停用')
        statusTd.append(pill)
        tr.append(statusTd)

        const op = document.createElement('td')
        op.dataset.label = '操作'
        op.className = 'llm-source-ops'
        const edit = el('button', 'btn btn-small', '编辑')
        edit.type = 'button'
        edit.dataset.action = 'edit-cp-source'
        edit.dataset.index = String(s.index)
        const toggle = el('button', 'btn btn-small', s.enabled ? '停用' : '启用')
        toggle.type = 'button'
        toggle.dataset.action = 'toggle-cp-source'
        toggle.dataset.index = String(s.index)
        const del = el('button', 'btn btn-small btn-danger', '删除')
        del.type = 'button'
        del.dataset.action = 'delete-cp-source'
        del.dataset.index = String(s.index)
        op.append(edit, toggle, del)
        tr.append(op)
        tbody.append(tr)
      })
      return
    }
    if (importBtn) { importBtn.hidden = true; importBtn.style.display = 'none' }
    if (exportBtn) { exportBtn.hidden = true; exportBtn.style.display = 'none' }
    if (tableWrap) tableWrap.style.display = ''
    if (addBtn) addBtn.style.display = ''
    tbody.textContent = ''
    if (!sources.length) {
      emptyRow(tbody, 7, '还没有配置上游 LLM 来源。点右上角「添加上游来源」开始。')
    } else {
      sources.forEach((s) => {
        const tr = document.createElement('tr')
        tr.append(td(String(intOf(s.priority)), '优先级', 'num'))
        tr.append(td(s.name || '—', '名称'))
        tr.append(td(`${s.provider || '—'} · ${s.model || '—'}`, 'Provider / 模型', 'mono'))
        const url = s.provider === 'gateway' ? (s.gateway_url || '—') : (s.base_url || '—')
        tr.append(td(url, 'Base URL', 'mono'))
        let keyText = '未配置'
        if (s.provider === 'gateway') {
          keyText = s.has_gateway_token ? (s.gateway_token_masked || '已配置') : '未配置'
        } else {
          keyText = s.has_api_key ? (s.api_key_masked || '已配置') : '未配置'
        }
        tr.append(td(keyText, 'API Key', 'mono'))
        const statusTd = document.createElement('td')
        statusTd.dataset.label = '状态'
        const pill = el('span', `pill ${s.enabled ? 'is-ok' : 'is-bad'}`, s.enabled ? '启用' : '已停用')
        statusTd.append(pill)
        tr.append(statusTd)

        const op = document.createElement('td')
        op.dataset.label = '操作'
        op.className = 'llm-source-ops'
        const edit = el('button', 'btn btn-small', '编辑')
        edit.type = 'button'
        edit.dataset.action = 'edit-llm-source'
        edit.dataset.id = String(s.id)
        const toggle = el('button', 'btn btn-small', s.enabled ? '停用' : '启用')
        toggle.type = 'button'
        toggle.dataset.action = 'toggle-llm-source'
        toggle.dataset.id = String(s.id)
        const del = el('button', 'btn btn-small btn-danger', '删除')
        del.type = 'button'
        del.dataset.action = 'delete-llm-source'
        del.dataset.id = String(s.id)
        op.append(edit, toggle, del)
        tr.append(op)
        tbody.append(tr)
      })
    }
    if (hint) {
      const hasLegacy = !sources.length && legacy && legacy.provider && legacy.provider !== 'offline'
      hint.hidden = !hasLegacy
      hint.textContent = hasLegacy
        ? `来源表为空：当前回退旧的单源配置 ${legacy.provider} · ${legacy.model || '—'}。添加一条来源后优先使用多源表。`
        : ''
    }
  }

  function renderLlm(o) {
    const l = o.llm || {}
    const up = o.upstream || {}
    setText('llmActive', String(intOf(l.active)))
    setText('llmCalls', fmtInt(l.calls))
    const completed = intOf(l.success) + intOf(l.errors)
    setText('llmSuccessRate', completed > 0 ? `${((intOf(l.success) / completed) * 100).toFixed(1)}%` : '—')
    setText('llmAvgLatency', fmtMs(l.avg_latency_ms))
    setText('llmP95', fmtMs(l.p95_latency_ms))
    setText('llmTokens', fmtInt(l.total_tokens))

    renderLlmSources(Array.isArray(l.sources) ? l.sources : [], up, l)

    const lastErr = l.last_error
    const llmError = $('#llmError')
    if (lastErr) {
      llmError.textContent = `最近错误 ${fmtDate(lastErr.ts)} · ${lastErr.provider || '—'}/${lastErr.model || '—'} · ${lastErr.message || ''}`
    } else {
      llmError.textContent = ''
    }

    const input = $('#concurrencyInput')
    if (input && document.activeElement !== input && !state.concurrencyBusy) {
      input.value = String(intOf(l.max_concurrency))
    }

    const tbody = $('#llmBody')
    tbody.textContent = ''
    const rows = Array.isArray(l.by_key) ? l.by_key : []
    if (!rows.length) {
      emptyRow(tbody, 9, '还没有 LLM 调用。添加上游来源并让工作台发起一次请求后，这里会出现负载数据。')
      return
    }
    rows.forEach((row) => {
      const tr = document.createElement('tr')
      tr.append(td(row.provider || '—', 'Provider', 'mono'))
      if (row.source) tr.firstChild.textContent = `${row.provider || '—'} · ${row.source}`
      tr.append(td(row.model || '—', '模型', 'mono'))
      tr.append(td(fmtInt(row.active), '在途', 'num'))
      tr.append(td(fmtInt(row.calls), '调用', 'num'))
      tr.append(td(`${fmtInt(row.success)} / ${fmtInt(row.errors)}`, '成功 / 失败', 'num'))
      tr.append(td(fmtInt(row.total_tokens), 'Tokens', 'num'))
      tr.append(td(fmtMs(row.avg_latency_ms), '平均延迟', 'num'))
      tr.append(td(fmtMs(row.p95_latency_ms), 'P95', 'num'))
      const errTd = td(row.last_error || '—', '最近错误')
      if (row.last_error) {
        const span = el('span', 'error-text', row.last_error)
        span.setAttribute('aria-label', row.last_error)
        errTd.textContent = ''
        errTd.append(span)
      }
      tr.append(errTd)
      tbody.append(tr)
    })
  }

  function renderRecent(o) {
    const tbody = $('#recentBody')
    if (!tbody) return
    tbody.textContent = ''
    const items = Array.isArray(o.recent_requests) ? o.recent_requests : []
    setText('recentCount', `${items.length} 条`)
    if (!items.length) { emptyRow(tbody, 6, '暂无请求'); return }
    items.forEach((r) => {
      const tr = document.createElement('tr')
      tr.append(td(fmtClock(r.ts), '时间', 'num'))
      tr.append(td(r.method || 'GET', '方法', 'mono'))
      tr.append(td(r.path || '—', '路径', 'mono'))
      tr.append(td(String(r.status ?? '—'), '状态', 'num'))
      tr.append(td(fmtMs(r.duration_ms), '耗时', 'num'))
      tr.append(td(r.machine_code || '—', '机器', 'mono'))
      tbody.append(tr)
    })
  }

  function renderMachines() {
    const tbody = $('#machinesBody')
    if (!tbody) return
    tbody.textContent = ''
    const q = state.machineQuery
    const shown = state.machines.filter((m) => {
      if (!q) return true
      const hay = `${m.machine_code || ''} ${m.hostname || ''} ${m.app_version || ''}`.toLowerCase()
      return hay.includes(q)
    })
    setText('machinesCount', `显示 ${shown.length} / ${state.machines.length} 台`)
    if (!shown.length) {
      emptyRow(tbody, 6, state.machines.length ? '没有匹配的机器。' : '还没有机器激活过。用桌面壳连上来后会自动在这里建档。')
      return
    }
    shown.forEach((m) => {
      const tr = document.createElement('tr')
      tr.append(td(m.machine_code || '—', '机器码', 'mono'))
      const host = m.hostname ? `${m.hostname}${m.app_version ? ` · v${m.app_version}` : ''}` : (m.app_version ? `v${m.app_version}` : '—')
      tr.append(td(host, '主机 / 版本'))
      tr.append(td(m.last_seen_at ? `${fmtDate(m.last_seen_at)} · ${fmtAgo(m.last_seen_at)}` : '—', '最近活动', 'num'))
      tr.append(td(fmtInt(m.balance_tokens), '余额 Token', 'num'))
      tr.append(td(fmtInt(m.used_tokens), '累计已用', 'num'))
      const actions = td('', '操作')
      const wrap = el('div', 'table-actions')
      const bRecharge = el('button', 'btn', '充值')
      bRecharge.type = 'button'
      bRecharge.dataset.action = 'recharge'
      bRecharge.dataset.machine = m.machine_code || ''
      const bLedger = el('button', 'btn', '流水')
      bLedger.type = 'button'
      bLedger.dataset.action = 'ledger'
      bLedger.dataset.machine = m.machine_code || ''
      wrap.append(bRecharge, bLedger)
      actions.append(wrap)
      tr.append(actions)
      tbody.append(tr)
    })
  }

  function renderCodes() {
    const tbody = $('#codesBody')
    if (!tbody) return
    tbody.textContent = ''
    const sum = (state.overview && state.overview.summary) || {}
    setText('codesSummary', `共 ${fmtInt(sum.codes_total)} 张 · 未使用 ${fmtInt(sum.codes_unused)} 张 · 未使用合计 ${fmtInt(sum.codes_unused_tokens)} Token`)
    const items = state.codes.slice(0, 20)
    if (!items.length) { emptyRow(tbody, 6, '还没有充值码。点右上角「生成充值码」创建。'); return }
    items.forEach((c) => {
      const tr = document.createElement('tr')
      tr.append(td(c.code || '—', '充值码', 'mono'))
      tr.append(td(fmtInt(c.tokens), 'Token', 'num'))
      const used = !!c.used_by
      tr.append(td(used ? '已使用' : '未使用', '状态', 'num'))
      tr.append(td(c.used_by || '—', '使用者', 'mono'))
      const when = c.used_at ? `${fmtDate(c.created_at)} → ${fmtDate(c.used_at)}` : fmtDate(c.created_at)
      tr.append(td(when, '生成 / 使用时间', 'num'))
      const action = td('', '操作')
      if (!used) {
        const btn = el('button', 'btn', '复制')
        btn.type = 'button'
        btn.dataset.action = 'copy-code'
        btn.dataset.code = c.code || ''
        action.append(btn)
      } else {
        action.textContent = '—'
      }
      tr.append(action)
      tbody.append(tr)
    })
  }

  function renderSummary(sum) {
    setText('sumMachines', fmtInt(sum.machines))
    setText('sumBalance', fmtInt(sum.total_balance_tokens))
    setText('sumUsed', fmtInt(sum.total_used_tokens))
    setText('sumCredits', `${fmtInt(sum.total_credited)} / ${fmtInt(sum.total_debited)}`)
  }

  // ---------------------------------------------------------------- refresh

  async function refreshAll() {
    if (state.refreshing) return
    state.refreshing = true
    try {
      const [overview, machinesRes, codesRes] = await Promise.all([
        api('/cloud/v1/admin/overview'),
        api('/cloud/v1/admin/machines'),
        api('/cloud/v1/admin/codes'),
      ])
      state.overview = overview
      if (overview.llm && overview.llm.relay_mode === 'cliproxy') {
        try {
          state.cliproxy = await api('/cloud/v1/admin/cliproxy/upstreams')
          state.cliproxyError = ''
        } catch (err) {
          state.cliproxy = null
          state.cliproxyError = err instanceof Error ? err.message : String(err)
          // 403 = 管理员密钥失效，沿用公共认证错误处理；502 等管理接口错误只展示在来源面板。
          if (err instanceof ApiError && (err.status === 403 || err.status === 401 || err.status === 503)) throw err
        }
      } else {
        state.cliproxy = null
        state.cliproxyError = ''
      }
      state.machines = Array.isArray(machinesRes.machines) ? machinesRes.machines : []
      state.codes = Array.isArray(codesRes.codes) ? codesRes.codes : []
      applyOverview(overview)
      renderSummary(overview.summary || {})
      renderMachines()
      renderCodes()
      state.lastErrorText = ''
      setLive('ok')
    } catch (err) {
      if (handleAuthError(err)) throw err
      setLive('bad')
      const msg = err instanceof Error ? err.message : String(err)
      if (msg !== state.lastErrorText) {
        state.lastErrorText = msg
        toast('刷新失败：' + msg, 'error')
      }
      throw err
    } finally {
      state.refreshing = false
    }
  }

  async function enterWithKey(key, fromForm) {
    state.key = key
    const loginBtn = $('#loginBtn')
    loginBtn.disabled = true
    loginBtn.textContent = '验证中…'
    try {
      await refreshAll()
      safeSet(KEY_STORAGE, key)
      showDashboard()
      startTimer()
      if (!fromForm) toast('已进入管理台')
    } catch (err) {
      if (!(err instanceof ApiError && (err.status === 401 || err.status === 403 || err.status === 503))) {
        // 网络错误：保留 key 的机会但不自动存；让用户看到原因重试
      }
      loginBtn.disabled = false
      loginBtn.textContent = '进入管理台'
      if (!(err instanceof ApiError && err.status === 503)) {
        $('#loginError').textContent = err instanceof Error ? err.message : String(err)
      }
    } finally {
      loginBtn.disabled = false
      loginBtn.textContent = '进入管理台'
    }
  }

  // ---------------------------------------------------------------- dialogs

  function closeOnBackdrop(dlg) {
    dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close() })
  }

  function openRecharge(machine = '') {
    const dlg = $('#rechargeDialog')
    $('#rechargeForm').reset()
    $('#rechargeError').textContent = ''
    $('#rechargeMachine').value = machine
    $('#rechargeTokens').value = ''
    $('#rechargeNote').value = ''
    $('#rechargeSubmit').disabled = false
    dlg.showModal()
    setTimeout(() => (machine ? $('#rechargeTokens') : $('#rechargeMachine')).focus(), 0)
  }

  async function submitRecharge(e) {
    e.preventDefault()
    const btn = $('#rechargeSubmit')
    $('#rechargeError').textContent = ''
    const mc = $('#rechargeMachine').value.trim().toUpperCase()
    const tokens = Number($('#rechargeTokens').value)
    const note = $('#rechargeNote').value.trim()
    if (!/^KAG(?:-[0-9A-F]{4}){4}$/.test(mc)) { $('#rechargeError').textContent = '机器码格式不正确（KAG-XXXX-XXXX-XXXX-XXXX）'; return }
    if (!Number.isInteger(tokens) || tokens <= 0) { $('#rechargeError').textContent = 'Token 数量必须是正整数'; return }
    btn.disabled = true
    btn.textContent = '充值中…'
    try {
      const res = await api('/cloud/v1/admin/recharge', { method: 'POST', body: { machine_code: mc, tokens, note } })
      const balance = res && res.machine ? res.machine.balance_tokens : null
      $('#rechargeDialog').close()
      toast(`已充值 ${fmtInt(tokens)} Token → ${mc}${balance !== null ? `（余额 ${fmtInt(balance)}）` : ''}`)
      await refreshAll()
    } catch (err) {
      if (!handleAuthError(err)) $('#rechargeError').textContent = err instanceof Error ? err.message : String(err)
    } finally {
      btn.disabled = false
      btn.textContent = '确认充值'
    }
  }

  function openCodes() {
    $('#codesError').textContent = ''
    $('#codesResult').hidden = true
    $('#codesResultList').textContent = ''
    $('#codesSubmit').disabled = false
    $('#codesDialog').showModal()
    setTimeout(() => $('#codesTokens').focus(), 0)
  }

  async function submitCodes(e) {
    e.preventDefault()
    const btn = $('#codesSubmit')
    $('#codesError').textContent = ''
    const tokens = Number($('#codesTokens').value)
    const count = Number($('#codesCount').value)
    if (!Number.isInteger(tokens) || tokens <= 0) { $('#codesError').textContent = '每张 Token 数必须是正整数'; return }
    if (!Number.isInteger(count) || count < 1 || count > 200) { $('#codesError').textContent = '张数需在 1–200 之间'; return }
    btn.disabled = true
    btn.textContent = '生成中…'
    try {
      const res = await api('/cloud/v1/admin/codes', { method: 'POST', body: { tokens, count } })
      const list = $('#codesResultList')
      list.textContent = ''
      ;(res.codes || []).forEach((c) => {
        const li = document.createElement('li')
        const code = el('code', '', c.code)
        const copy = el('button', 'btn', '复制')
        copy.type = 'button'
        copy.dataset.copyCode = c.code || ''
        li.append(code, copy)
        list.append(li)
      })
      $('#codesResult').hidden = false
      toast(`已生成 ${count} 张 · 每张 ${fmtInt(tokens)} Token`)
      await refreshAll()
    } catch (err) {
      if (!handleAuthError(err)) $('#codesError').textContent = err instanceof Error ? err.message : String(err)
    } finally {
      btn.disabled = false
      btn.textContent = '生成'
    }
  }

  function llmSources() {
    return (state.overview && state.overview.llm && Array.isArray(state.overview.llm.sources))
      ? state.overview.llm.sources : []
  }

  function nextSourcePriority() {
    const rows = llmSources()
    return rows.length ? Math.max(...rows.map((s) => intOf(s.priority))) + 10 : 100
  }

  function openLlmSourceDialog(source = null) {
    const isEdit = Boolean(source)
    $('#llmConfigTitle').textContent = isEdit ? '编辑上游 LLM 来源' : '添加上游 LLM 来源'
    $('#llmConfigSub').textContent = isEdit
      ? '修改后保存即生效。API key / gateway token 留空表示保持当前值。'
      : '多条来源按优先级从小到大依次尝试，失败自动切下一条。'
    $('#llmSourceId').value = isEdit ? String(source.id) : ''
    $('#llmSourceName').value = source ? (source.name || '') : ''
    $('#llmProvider').value = source && source.provider === 'gateway' ? 'gateway' : 'openai'
    $('#llmPriority').value = String(source ? intOf(source.priority) : nextSourcePriority())
    $('#llmModel').value = source ? (source.model || '') : ''
    $('#llmBaseUrl').value = source ? (source.base_url || '') : ''
    $('#llmGatewayUrl').value = source ? (source.gateway_url || '') : ''
    $('#llmApiKey').value = ''
    $('#llmGatewayToken').value = ''
    $('#llmClearKey').checked = false
    $('#llmClearGatewayToken').checked = false
    $('#llmEnabled').checked = source ? Boolean(source.enabled) : true
    $('#llmKeyHint').textContent = source && source.has_api_key
      ? `（当前 ${source.api_key_masked || '已配置'}；留空保持）` : '（未配置）'
    $('#llmConfigError').textContent = ''
    $('#llmConfigSubmit').disabled = false
    $('#llmConfigSubmit').textContent = isEdit ? '保存并热切换' : '添加并启用'
    $('#llmConfigDialog').showModal()
  }

  function llmSourcePayload(source, enabledOverride) {
    return {
      name: source.name, provider: source.provider, base_url: source.base_url || '',
      api_key: '', clear_api_key: false, model: source.model || '',
      gateway_url: source.gateway_url || '', gateway_token: '',
      clear_gateway_token: false, timeout_s: source.timeout_s,
      enabled: enabledOverride === undefined ? Boolean(source.enabled) : enabledOverride,
      priority: intOf(source.priority),
    }
  }

  async function toggleLlmSource(source) {
    await api(`/cloud/v1/admin/llm/sources/${encodeURIComponent(String(source.id))}`, {
      method: 'PUT', body: llmSourcePayload(source, !source.enabled),
    })
    toast(source.enabled ? `已停用 ${source.name}` : `已启用 ${source.name}`)
    await refreshAll()
  }

  async function deleteLlmSource(source) {
    if (!window.confirm(`删除上游来源「${source.name}」？`)) return
    await api(`/cloud/v1/admin/llm/sources/${encodeURIComponent(String(source.id))}`, { method: 'DELETE' })
    toast(`已删除 ${source.name}`)
    await refreshAll()
  }

  async function submitLlmConfig(e) {
    e.preventDefault()
    const btn = $('#llmConfigSubmit')
    $('#llmConfigError').textContent = ''
    const sourceId = $('#llmSourceId').value.trim()
    const name = $('#llmSourceName').value.trim()
    const provider = $('#llmProvider').value
    const priority = Number($('#llmPriority').value)
    const baseUrl = $('#llmBaseUrl').value.trim()
    const model = $('#llmModel').value.trim()
    const apiKey = $('#llmApiKey').value
    const clearKey = $('#llmClearKey').checked
    const gatewayUrl = $('#llmGatewayUrl').value.trim()
    const gatewayToken = $('#llmGatewayToken').value
    const clearGatewayToken = $('#llmClearGatewayToken').checked
    const enabled = $('#llmEnabled').checked
    if (!name) { $('#llmConfigError').textContent = '名称不能为空'; return }
    if (!model) { $('#llmConfigError').textContent = '模型不能为空'; return }
    if (!Number.isInteger(priority) || priority < 0 || priority > 10000) {
      $('#llmConfigError').textContent = '优先级需为 0–10000 的整数'; return
    }
    if (provider === 'openai' && !baseUrl) { $('#llmConfigError').textContent = 'provider=openai 需要 Base URL 和模型'; return }
    if (provider === 'gateway' && !gatewayUrl) { $('#llmConfigError').textContent = 'provider=gateway 需要 Gateway URL 和模型'; return }
    const prior = llmSources().find((s) => String(s.id) === sourceId)
    const body = {
      name, provider, base_url: baseUrl, api_key: apiKey, clear_api_key: clearKey,
      model, gateway_url: gatewayUrl, gateway_token: gatewayToken,
      clear_gateway_token: clearGatewayToken, timeout_s: prior ? prior.timeout_s : 20,
      enabled, priority,
    }
    btn.disabled = true
    btn.textContent = '保存中…'
    try {
      const url = sourceId
        ? `/cloud/v1/admin/llm/sources/${encodeURIComponent(sourceId)}`
        : '/cloud/v1/admin/llm/sources'
      await api(url, { method: sourceId ? 'PUT' : 'POST', body })
      $('#llmConfigDialog').close()
      toast(sourceId ? '上游来源已保存并热切换' : '已添加上游来源')
      await refreshAll()
    } catch (err) {
      if (!handleAuthError(err)) $('#llmConfigError').textContent = err instanceof Error ? err.message : String(err)
    } finally {
      btn.disabled = false
      btn.textContent = sourceId ? '保存并热切换' : '添加并启用'
    }
  }

  // ------------------------------------------------------ CLIProxyAPI 上游（直接走它的 v8 management）

  function isCliproxyRelay() {
    return Boolean(state.overview && state.overview.llm && state.overview.llm.relay_mode === 'cliproxy')
  }

  function cliproxyAlias() {
    const l = state.overview && state.overview.llm
    return (l && l.cliproxy && l.cliproxy.model) || (l && l.model) || 'kagent-chat'
  }

  function cliproxySourceList() {
    return (state.cliproxy && Array.isArray(state.cliproxy.sources)) ? state.cliproxy.sources : []
  }

  function newCliproxySource() {
    const alias = cliproxyAlias()
    return {
      name: '',
      'base-url': '',
      priority: 0,
      disabled: false,
      keys: [{ 'api-key': '' }],
      models: [{ name: '', alias }],
    }
  }

  async function openCliproxySourceDialog(index = null) {
    const isEdit = index !== null && index !== undefined
    $('#cpSourceTitle').textContent = isEdit ? '编辑 CLIProxyAPI 上游来源' : '添加 CLIProxyAPI 上游来源'
    $('#cpSourceIndex').value = isEdit ? String(index) : ''
    $('#cpSourceError').textContent = ''
    $('#cpSourceSubmit').disabled = false
    $('#cpSourceSubmit').textContent = isEdit ? '保存并写回 CLIProxyAPI' : '添加并写回 CLIProxyAPI'
    let value = newCliproxySource()
    if (isEdit) {
      try {
        const detail = await api(`/cloud/v1/admin/cliproxy/upstreams/${encodeURIComponent(String(index))}`)
        value = detail.source
        if (Array.isArray(value.keys)) {
          value.keys = value.keys.map((k) => {
            if (!k || typeof k !== 'object') return k
            const copy = { ...k }
            delete copy.auth_index
            return copy
          })
        }
      } catch (err) {
        if (!handleAuthError(err)) toast(err instanceof Error ? err.message : String(err), 'error')
        return
      }
    }
    $('#cpSourceJson').value = JSON.stringify(value, null, 2)
    $('#cliproxySourceDialog').showModal()
  }

  async function submitCliproxySource(e) {
    e.preventDefault()
    const errNode = $('#cpSourceError')
    const btn = $('#cpSourceSubmit')
    const index = $('#cpSourceIndex').value.trim()
    errNode.textContent = ''
    let body
    try {
      body = JSON.parse($('#cpSourceJson').value)
    } catch (err) {
      errNode.textContent = `JSON 格式错误：${err instanceof Error ? err.message : String(err)}`
      return
    }
    if (!body || typeof body !== 'object' || Array.isArray(body)) {
      errNode.textContent = '来源必须是 JSON 对象（不是数组）'
      return
    }
    btn.disabled = true
    try {
      const url = index
        ? `/cloud/v1/admin/cliproxy/upstreams/${encodeURIComponent(index)}`
        : '/cloud/v1/admin/cliproxy/upstreams'
      await api(url, { method: index ? 'PUT' : 'POST', body })
      $('#cliproxySourceDialog').close()
      toast(index ? 'CLIProxyAPI 上游已更新并热更新' : 'CLIProxyAPI 上游已添加并热更新')
      await refreshAll()
    } catch (err) {
      if (!handleAuthError(err)) errNode.textContent = err instanceof Error ? err.message : String(err)
    } finally {
      btn.disabled = false
    }
  }

  async function toggleCliproxySource(source) {
    const detail = await api(`/cloud/v1/admin/cliproxy/upstreams/${encodeURIComponent(String(source.index))}`)
    const raw = detail.source
    raw.disabled = !raw.disabled
    await api(`/cloud/v1/admin/cliproxy/upstreams/${encodeURIComponent(String(source.index))}`, {
      method: 'PUT', body: raw,
    })
    toast(raw.disabled ? `已停用 ${source.name}` : `已启用 ${source.name}`)
    await refreshAll()
  }

  async function deleteCliproxySource(source) {
    if (!window.confirm(`删除 CLIProxyAPI 上游来源「${source.name}」？此操作直接修改 CLIProxyAPI 配置。`)) return
    await api(`/cloud/v1/admin/cliproxy/upstreams/${encodeURIComponent(String(source.index))}`, { method: 'DELETE' })
    toast(`已删除 CLIProxyAPI 上游 ${source.name}`)
    await refreshAll()
  }

  function openCliproxyImportDialog() {
    $('#cliproxyImportText').value = ''
    $('#cliproxyImportFile').value = ''
    $('#cliproxyImportReplace').checked = false
    $('#cpImportError').textContent = ''
    $('#cliproxyImportDialog').showModal()
  }

  async function readCliproxyImportFile(e) {
    const file = e.target.files && e.target.files[0]
    if (!file) return
    try {
      $('#cliproxyImportText').value = await file.text()
      $('#cpImportError').textContent = ''
    } catch (err) {
      $('#cpImportError').textContent = `读文件失败：${err instanceof Error ? err.message : String(err)}`
    }
  }

  async function submitCliproxyImport(e) {
    e.preventDefault()
    const errNode = $('#cpImportError')
    const btn = $('#cpImportSubmit')
    const text = $('#cliproxyImportText').value.trim()
    errNode.textContent = ''
    if (!text) { errNode.textContent = '请先选择 JSON 文件或粘贴 JSON'; return }
    let body
    try {
      body = JSON.parse(text)
    } catch (err) {
      errNode.textContent = `JSON 格式错误：${err instanceof Error ? err.message : String(err)}`
      return
    }
    const replace = $('#cliproxyImportReplace').checked
    if (replace && !window.confirm('全量替换会删除 CLIProxyAPI 当前所有 openai-compatibility 上游，确定？')) return
    btn.disabled = true
    try {
      const res = await api(`/cloud/v1/admin/cliproxy/upstreams/import?mode=${replace ? 'replace' : 'merge'}`, {
        method: 'POST', body,
      })
      $('#cliproxyImportDialog').close()
      toast(`已导入 ${intOf(res.imported)} 条 CLIProxyAPI 上游（当前共 ${intOf(res.total)} 条）`)
      await refreshAll()
    } catch (err) {
      if (!handleAuthError(err)) errNode.textContent = err instanceof Error ? err.message : String(err)
    } finally {
      btn.disabled = false
    }
  }

  async function exportCliproxyUpstreams() {
    if (!window.confirm('导出文件包含上游 API key 明文，仅应保存在管理员本机。继续导出？')) return
    try {
      const res = await api('/cloud/v1/admin/cliproxy/upstreams/export?include_secrets=true')
      const blob = new Blob([JSON.stringify(res, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `kagent-cliproxy-upstreams-${new Date().toISOString().slice(0, 10)}.json`
      document.body.append(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      toast(`已导出 ${intOf(res.sources && res.sources.length)} 条 CLIProxyAPI 上游（含 key）`)
    } catch (err) {
      if (!handleAuthError(err)) toast(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const LEDGER_LABELS = { admin_topup: '管理员加额', topup: '充值', redeem: '充值码', llm: 'LLM 扣费' }

  async function openLedger(machine) {
    const dlg = $('#ledgerDialog')
    $('#ledgerDialogTitle').textContent = '充值 / 消费流水'
    $('#ledgerSub').textContent = `${machine} · 最近 200 条`
    $('#ledgerBody').textContent = ''
    const loading = document.createElement('tr')
    const loadingCell = el('td', 'empty-cell', '读取中…')
    loadingCell.colSpan = 4
    loading.append(loadingCell)
    $('#ledgerBody').append(loading)
    dlg.showModal()
    try {
      const res = await api(`/cloud/v1/admin/ledger?machine_code=${encodeURIComponent(machine)}&limit=200`)
      const tbody = $('#ledgerBody')
      tbody.textContent = ''
      const items = res.items || []
      if (!items.length) { emptyRow(tbody, 4, '还没有流水。'); return }
      items.forEach((row) => {
        const tr = document.createElement('tr')
        tr.append(td(fmtDate(row.ts), '时间', 'num'))
        tr.append(td(LEDGER_LABELS[row.kind] || row.kind || '—', '类型'))
        const delta = intOf(row.delta)
        tr.append(td(`${delta > 0 ? '+' : ''}${fmtInt(delta)}`, 'Token 变动', 'num'))
        tr.append(td(row.note || '—', '备注'))
        tbody.append(tr)
      })
    } catch (err) {
      if (!handleAuthError(err)) {
        const tbody = $('#ledgerBody')
        tbody.textContent = ''
        emptyRow(tbody, 4, err instanceof Error ? err.message : String(err))
      } else {
        dlg.close()
      }
    }
  }

  // ----------------------------------------------------------------- wiring

  async function boot() {
    document.querySelectorAll('.table-wrap table').forEach((t) => t.classList.add('stackable'))

    $('#loginForm').addEventListener('submit', (e) => {
      e.preventDefault()
      const key = $('#adminKey').value.trim()
      if (!key) { $('#loginError').textContent = '请输入管理员密钥'; return }
      $('#loginError').textContent = ''
      enterWithKey(key, true)
    })

    $('#logoutBtn').addEventListener('click', () => {
      state.key = ''
      safeDel(KEY_STORAGE)
      $('#adminKey').value = ''
      showLogin()
    })

    $('#refreshBtn').addEventListener('click', () => {
      refreshAll().then(() => toast('已刷新')).catch(() => {})
    })

    $('#machineSearch').addEventListener('input', (e) => {
      state.machineQuery = String(e.target.value || '').trim().toLowerCase()
      renderMachines()
    })

    $('#machinesBody').addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-action]')
      if (!btn) return
      if (btn.dataset.action === 'recharge') openRecharge(btn.dataset.machine || '')
      else if (btn.dataset.action === 'ledger') openLedger(btn.dataset.machine || '')
    })

    $('#codesBody').addEventListener('click', async (e) => {
      const btn = e.target.closest('button[data-action="copy-code"]')
      if (!btn) return
      const ok = await copyText(btn.dataset.code || '')
      toast(ok ? '充值码已复制' : '复制失败，请手动复制', ok ? 'ok' : 'error')
    })

    $('#codesResultList').addEventListener('click', async (e) => {
      const btn = e.target.closest('button[data-copy-code]')
      if (!btn) return
      const ok = await copyText(btn.dataset.copyCode || '')
      toast(ok ? '充值码已复制' : '复制失败，请手动复制', ok ? 'ok' : 'error')
    })

    $('#openRechargeBtn').addEventListener('click', () => openRecharge(''))
    $('#openCodesBtn').addEventListener('click', openCodes)
    $('#addLlmSourceBtn').addEventListener('click', () => {
      if (isCliproxyRelay()) openCliproxySourceDialog(null)
      else openLlmSourceDialog(null)
    })
    $('#importCliproxyBtn').addEventListener('click', openCliproxyImportDialog)
    $('#exportCliproxyBtn').addEventListener('click', exportCliproxyUpstreams)
    $('#llmSourcesBody').addEventListener('click', async (e) => {
      const target = e.target && typeof e.target.closest === 'function' ? e.target.closest('button[data-action]') : null
      if (!target) return
      const cpIndex = target.dataset.index
      if (target.dataset.action === 'edit-cp-source') {
        await openCliproxySourceDialog(cpIndex)
        return
      }
      if (target.dataset.action === 'toggle-cp-source' || target.dataset.action === 'delete-cp-source') {
        const cpSource = cliproxySourceList().find((s) => String(s.index) === String(cpIndex || ''))
        if (!cpSource) return
        try {
          if (target.dataset.action === 'toggle-cp-source') await toggleCliproxySource(cpSource)
          else await deleteCliproxySource(cpSource)
        } catch (err) {
          if (!handleAuthError(err)) toast(err instanceof Error ? err.message : String(err), 'error')
        }
        return
      }
      const source = llmSources().find((s) => String(s.id) === String(target.dataset.id || ''))
      if (!source) return
      try {
        if (target.dataset.action === 'edit-llm-source') openLlmSourceDialog(source)
        else if (target.dataset.action === 'toggle-llm-source') await toggleLlmSource(source)
        else if (target.dataset.action === 'delete-llm-source') await deleteLlmSource(source)
      } catch (err) {
        if (!handleAuthError(err)) toast(err instanceof Error ? err.message : String(err), 'error')
      }
    })
    $('#rechargeForm').addEventListener('submit', submitRecharge)
    $('#codesForm').addEventListener('submit', submitCodes)
    $('#llmConfigForm').addEventListener('submit', submitLlmConfig)
    $('#cliproxySourceForm').addEventListener('submit', submitCliproxySource)
    $('#cliproxyImportForm').addEventListener('submit', submitCliproxyImport)
    $('#cliproxyImportFile').addEventListener('change', readCliproxyImportFile)

    // 机器码输入转大写，避免小写输入过不了 HTML pattern
    $('#rechargeMachine').addEventListener('input', (e) => {
      const p = e.target.selectionStart
      e.target.value = e.target.value.toUpperCase()
      try { e.target.setSelectionRange(p, p) } catch { /* ignore */ }
    })

    $('#concurrencyForm').addEventListener('submit', async (e) => {
      e.preventDefault()
      const value = Number($('#concurrencyInput').value)
      if (!Number.isInteger(value) || value < 0 || value > 1000) { toast('并发上限需为 0–1000 的整数', 'error'); return }
      const btn = $('#concurrencyBtn')
      state.concurrencyBusy = true
      btn.disabled = true
      try {
        await api('/cloud/v1/admin/llm/concurrency', { method: 'POST', body: { max_concurrency: value } })
        toast(value === 0 ? '已取消并发上限（不限）' : `已把上游 LLM 并发上限设为 ${value}`)
        await refreshAll()
      } catch (err) {
        if (!handleAuthError(err)) toast(err instanceof Error ? err.message : String(err), 'error')
      } finally {
        state.concurrencyBusy = false
        btn.disabled = false
      }
    })

    document.querySelectorAll('dialog [data-close]').forEach((btn) => {
      btn.addEventListener('click', () => btn.closest('dialog')?.close())
    })
    document.querySelectorAll('dialog').forEach(closeOnBackdrop)

    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && state.key && !$('#dashboard').hidden) {
        refreshAll().catch(() => {})
      }
    })

    if (state.key) {
      // 已有 sessionStorage 密钥：静默验证并恢复仪表盘
      await enterWithKey(state.key, false)
    } else {
      showLogin()
    }
  }

  window.addEventListener('DOMContentLoaded', () => { boot().catch((err) => { showLogin(err instanceof Error ? err.message : String(err)) }) })
})()
