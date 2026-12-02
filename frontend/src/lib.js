// API calls and number formatting shared by every page.
import { useCallback, useEffect, useRef, useState } from 'react'

// ---------------------------------------------------------------- login
// The login token is kept in this browser (localStorage) until "Log out" or until it expires on the server.
const TK = 'pw_token'
export const session = {
  token: () => { try { return localStorage.getItem(TK) || '' } catch { return '' } },
  set: t => { try { t ? localStorage.setItem(TK, t) : localStorage.removeItem(TK) } catch { /* storage blocked */ } },
}
export const authHeaders = () => (session.token() ? { Authorization: `Bearer ${session.token()}` } : {})
/** A GET link (file download) that carries the login: links cannot send headers. */
export const withAuth = url => (session.token() ? `${url}${url.includes('?') ? '&' : '?'}auth=${encodeURIComponent(session.token())}` : url)

export async function api(path, opts = {}) {
  const r = await fetch(path, {
    ...opts,
    headers: {
      ...authHeaders(),
      ...(opts.body && !(opts.body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}),
      ...(opts.headers || {}),
    },
  })
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`
    try { const j = await r.json(); msg = j.detail || j.message || msg } catch { /* not JSON */ }
    if (r.status === 401 && !path.startsWith('/api/auth/')) window.dispatchEvent(new Event('pw-logged-out'))
    const e = new Error(msg); e.status = r.status; throw e
  }
  const ct = r.headers.get('content-type') || ''
  return ct.includes('json') ? r.json() : r
}

export const post = (path, body) => api(path, { method: 'POST', body: body instanceof FormData ? body : JSON.stringify(body || {}) })
/** POST / DELETE with an optional JSON body. */
export const send = (path, method = 'POST', body) => api(path, { method, ...(body !== undefined ? { body: JSON.stringify(body) } : {}) })

/** Fetch JSON for a URL (null = skip). Returns {data, error, loading, reload}. */
export function useApi(url, deps = []) {
  const [state, set] = useState({ data: null, error: null, loading: !!url })
  const seq = useRef(0)
  const load = useCallback(() => {
    if (!url) { set({ data: null, error: null, loading: false }); return }
    const n = ++seq.current
    set(s => ({ ...s, loading: true, error: null }))
    api(url).then(d => n === seq.current && set({ data: d, error: null, loading: false }))
      .catch(e => n === seq.current && set({ data: null, error: e, loading: false }))
  }, [url])  // eslint-disable-line
  useEffect(() => { load() }, [load, ...deps])  // eslint-disable-line
  return { ...state, reload: load }
}

const nf = (d) => new Intl.NumberFormat('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
const N0 = nf(0), N1 = nf(1), N2 = nf(2)
const NUM = new Intl.NumberFormat('en-US', { maximumFractionDigits: 3 })
const isNum = v => typeof v === 'number' && Number.isFinite(v)

export const kg = (v, d = 0) => isNum(v) ? `${nf(d).format(v)} kg` : '—'
export const mm = v => isNum(v) ? `${N0.format(v)} mm` : '—'
export const pct = (v, d = 2) => isNum(v) ? `${(v * 100).toFixed(d)}%` : '—'
export const int = v => isNum(v) ? N0.format(v) : '—'
export const g = v => isNum(v) ? String(+v.toFixed(2)) : (v ?? '—')

export function date(v) {
  if (!v) return '—'
  const d = new Date(v)
  if (Number.isNaN(+d)) return String(v)
  const M = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
  return `${String(d.getDate()).padStart(2, '0')}-${M[d.getMonth()]}-${d.getFullYear()}`
}

/** Format one table cell by the column's fmt. Returns a string (rich formats are handled by the table). */
export function cell(v, fmt) {
  if (v === null || v === undefined || v === '') return '—'
  switch (fmt) {
    case 'kg': case 'mm': case 'int': return isNum(v) ? N0.format(v) : String(v)
    case 'kg1': case 'mm1': case 'num1': return isNum(v) ? N1.format(v) : String(v)
    case 'kg2': return isNum(v) ? N2.format(v) : String(v)
    case 'num': return isNum(v) ? NUM.format(v) : String(v)
    case 'pct': return isNum(v) ? `${(v * 100).toFixed(2)}%` : String(v)
    case 'date': return date(v)
    default: return String(v)
  }
}

export const NUMERIC = new Set(['kg', 'kg1', 'kg2', 'mm', 'mm1', 'int', 'num1', 'pct', 'num'])
