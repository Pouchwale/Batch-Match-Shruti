import { motion } from 'framer-motion'
import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Download, Search } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { NUMERIC, api, cell, withAuth } from '../lib'
import { Chip, ErrorBox, Loading } from './ui'

/** Pager: first / previous / next / last, and a box to type the page number to jump to (Enter or Go). */
function Pager({ page, pages, setPage }) {
  const [txt, setTxt] = useState('')
  const go = () => {
    const n = parseInt(txt, 10)
    if (Number.isNaN(n)) return
    setPage(Math.min(pages, Math.max(1, n)) - 1)   // out-of-range numbers land on the first / last page
    setTxt('')
  }
  const btn = 'pw-btn pw-btn-outline pw-btn-sm !px-2'
  return (
    <div className="flex flex-wrap items-center justify-end gap-2 border-t-2 border-ink px-3 py-2 bg-white">
      <span className="text-[12px] font-bold text-fg2 tnum mr-1">Page {(page + 1).toLocaleString('en-US')} of {pages.toLocaleString('en-US')}</span>
      <form className="flex items-center gap-1.5" onSubmit={e => { e.preventDefault(); go() }}>
        <input value={txt} onChange={e => setTxt(e.target.value.replace(/\D/g, ''))} inputMode="numeric" placeholder="Go to page"
          aria-label="Go to page number" className="pw-field !py-1 !px-3 !text-[13px] w-[116px] tnum" />
        <button type="submit" className="pw-btn pw-btn-yellow pw-btn-sm" disabled={!txt}>Go</button>
      </form>
      <button className={btn} disabled={page === 0} onClick={() => setPage(0)} aria-label="First page" title="First page"><ChevronsLeft size={16} strokeWidth={2.6} /></button>
      <button className={btn} disabled={page === 0} onClick={() => setPage(p => p - 1)} aria-label="Previous page" title="Previous page"><ChevronLeft size={16} strokeWidth={2.6} /></button>
      <button className={btn} disabled={page >= pages - 1} onClick={() => setPage(p => p + 1)} aria-label="Next page" title="Next page"><ChevronRight size={16} strokeWidth={2.6} /></button>
      <button className={btn} disabled={page >= pages - 1} onClick={() => setPage(pages - 1)} aria-label="Last page" title="Last page"><ChevronsRight size={16} strokeWidth={2.6} /></button>
    </div>
  )
}

function Rich({ v, fmt }) {
  if (v === null || v === undefined || v === '' || v === '-') return <span className="text-fg2">—</span>
  const s = String(v)
  if (fmt === 'layer') {
    const c = /print/i.test(s) ? 'blueTint' : /sealant/i.test(s) && !/barrier/i.test(s) ? 'pinkTint' : 'orangeTint'
    return <Chip color={c}>{s}</Chip>
  }
  if (fmt === 'choice') return <Chip color={s.startsWith('1st') ? 'yellow' : 'blueTint'}>{s}</Chip>
  if (fmt === 'covered') return <Chip color={s === 'From stock' ? 'yellowTint' : 'pinkTint'}>{s}</Chip>
  if (fmt === 'idxstate') return <Chip color={s === 'Indexed' ? 'blueTint' : 'white'}>{s}</Chip>
  if (fmt === 'memstate') return <Chip color={s === 'Yes' ? 'pink' : 'white'}>{s}</Chip>
  if (fmt === 'status') return <Chip color={s === 'Approved' ? 'yellow' : s === 'Rejected' ? 'pinkTint' : 'white'}>{s}</Chip>
  if (fmt === 'flow') {
    return (
      <div className="flex flex-col gap-1 min-w-[280px]">
        {s.split(' | ').map((cut, i) => (
          <div key={i} className="flex flex-wrap gap-1">
            {cut.split(' · ').map((p, j) => {
              const waste = /trim \(waste\)/.test(p), store = /store/.test(p)
              return <span key={j} className={`rounded-sm border-2 border-ink px-1.5 py-0.5 text-[12px] font-bold leading-tight
                ${waste ? 'bg-orange-tint' : store ? 'bg-pink-tint' : 'bg-blue-tint'}`}>{p}</span>
            })}
          </div>
        ))}
      </div>
    )
  }
  if (fmt === 'tree') return <span className="whitespace-pre font-semibold">{s}</span>
  if (fmt === 'wide') return <span className="block min-w-[260px] max-w-[440px] whitespace-normal leading-snug">{s}</span>
  return cell(v, fmt)
}

/**
 * Table with search, sort, paging and CSV download.
 * Remote:  <DataTable tableKey="s1_material" params={{...}} />      (server pages / sorts / filters)
 * Local:   <DataTable data={{columns, rows}} />
 */
export default function DataTable({ tableKey, endpoint, params = {}, data, onRowClick, isSelected, rowClass, pageSize = 25,
  maxHeight = 560, title, actions, emptyText = 'Nothing to show.', compact, lead, cellClass, reloadKey = 0, noCsv, searchHint }) {
  // endpoint: any URL that pages like /api/table (used by the Data index browser); lead = {label, render(row)}: a first
  // column of buttons; cellClass(row, key): extra classes for one cell; reloadKey: change it to fetch the page again
  const [q, setQ] = useState('')
  const [dq, setDq] = useState('')
  const [sort, setSort] = useState(null)
  const [desc, setDesc] = useState(false)
  const [page, setPage] = useState(0)
  const isRemote = !!(tableKey || endpoint)
  const [remote, setRemote] = useState({ data: null, error: null, loading: isRemote })
  const pkey = JSON.stringify(params)

  useEffect(() => { const t = setTimeout(() => { setDq(q); setPage(0) }, 250); return () => clearTimeout(t) }, [q])
  useEffect(() => { setPage(0) }, [pkey, tableKey, endpoint])

  const qs = useMemo(() => {
    const u = new URLSearchParams({ ...params, page, size: pageSize })
    if (dq) u.set('q', dq)
    if (sort) { u.set('sort', sort); u.set('desc', desc ? '1' : '0') }
    return u.toString()
  }, [pkey, page, pageSize, dq, sort, desc])  // eslint-disable-line

  useEffect(() => {
    if (!isRemote) return
    let live = true
    setRemote(r => ({ ...r, loading: true, error: null }))
    api(`${endpoint || `/api/table/${tableKey}`}?${qs}`).then(d => live && setRemote({ data: d, error: null, loading: false }))
      .catch(e => live && setRemote({ data: null, error: e, loading: false }))
    return () => { live = false }
  }, [tableKey, endpoint, qs, reloadKey])  // eslint-disable-line

  // local mode: filter / sort / page in the browser
  const local = useMemo(() => {
    if (!data) return null
    let rows = data.rows || []
    if (dq) {
      const s = dq.toLowerCase()
      rows = rows.filter(r => data.columns.some(c => String(r[c.key] ?? '').toLowerCase().includes(s)))
    }
    if (sort) {
      rows = [...rows].sort((a, b) => {
        const x = a[sort], y = b[sort]
        if (x == null) return 1
        if (y == null) return -1
        const r = typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true })
        return desc ? -r : r
      })
    }
    return { columns: data.columns, rows: rows.slice(page * pageSize, (page + 1) * pageSize), total: rows.length }
  }, [data, dq, sort, desc, page, pageSize])

  const d = data ? local : remote.data
  const columns = d?.columns || []
  const total = d?.total ?? 0
  const pages = Math.max(1, Math.ceil(total / pageSize))

  const clickSort = (k) => {
    if (sort === k) { if (desc) { setSort(null); setDesc(false) } else setDesc(true) } else { setSort(k); setDesc(false) }
    setPage(0)
  }
  const csvHref = tableKey && !noCsv ? withAuth(`/api/table/${tableKey}.csv?${new URLSearchParams({ ...params, ...(dq ? { q: dq } : {}), ...(sort ? { sort, desc: desc ? '1' : '0' } : {}) })}`) : null
  const localCsv = () => {
    const esc = v => `"${String(v ?? '').replace(/"/g, '""')}"`
    const lines = [data.columns.map(c => esc(c.label)).join(',')]
    for (const r of data.rows) lines.push(data.columns.map(c => esc(c.fmt === 'pct' && typeof r[c.key] === 'number' ? (r[c.key] * 100).toFixed(4) : r[c.key])).join(','))
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob(['﻿' + lines.join('\n')], { type: 'text/csv' }))
    a.download = `${title || 'table'}.csv`; a.click()
  }

  return (
    <div className="pw-card overflow-hidden">
      <div className="flex flex-wrap items-center gap-3 justify-between border-b-2 border-ink bg-white px-3 py-2.5">
        <div className="flex items-center gap-3 min-w-0">
          {title && <div className="pw-micro truncate">{title}</div>}
          <div className="relative">
            <Search size={15} strokeWidth={2.6} className="absolute left-3 top-1/2 -translate-y-1/2" />
            <input value={q} onChange={e => setQ(e.target.value)} placeholder={searchHint || "Search this table"}
              className="pw-field !py-1.5 !pl-8 !text-[13px] w-56" />
          </div>
        </div>
        <div className="flex items-center gap-2">
          {actions}
          <span className="text-[12px] font-bold text-fg2 tnum">{total.toLocaleString('en-US')} rows</span>
          {(csvHref || (data && !noCsv)) && (
            csvHref
              ? <a className="pw-btn pw-btn-outline pw-btn-sm" href={csvHref}><Download size={14} strokeWidth={2.6} /> CSV</a>
              : <button className="pw-btn pw-btn-outline pw-btn-sm" onClick={localCsv}><Download size={14} strokeWidth={2.6} /> CSV</button>
          )}
        </div>
      </div>
      {remote.error && !data ? <div className="p-4"><ErrorBox error={remote.error} /></div> : (
        <div className="overflow-auto pw-scroll relative" style={{ maxHeight }}>
          {remote.loading && !data && !remote.data ? <Loading /> : (
            <table className={`w-full border-collapse text-[13px] ${remote.loading && !data ? 'opacity-50' : ''} transition-opacity`}>
              <thead className="sticky top-0 z-10">
                <tr className="bg-yellow">
                  {lead && <th className="border-b-2 border-ink px-3 py-2.5 pw-micro text-ink text-left whitespace-nowrap sticky left-0 bg-yellow z-[1]">{lead.label}</th>}
                  {columns.map(c => (
                    <th key={c.key} onClick={() => clickSort(c.key)}
                      className={`border-b-2 border-ink px-3 py-2.5 pw-micro text-ink cursor-pointer select-none whitespace-nowrap hover:bg-yellow-shade
                        ${NUMERIC.has(c.fmt) ? 'text-right' : 'text-left'}`}>
                      <span className="inline-flex items-center gap-1">
                        {c.label}
                        {sort === c.key && (desc ? <ArrowDown size={13} strokeWidth={3} /> : <ArrowUp size={13} strokeWidth={3} />)}
                      </span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {(d?.rows || []).map((r, i) => {
                  const sel = isSelected?.(r)
                  return (
                    <motion.tr key={`${page}-${i}`} initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.14, delay: Math.min(i, 20) * 0.008 }}
                      onClick={onRowClick ? () => onRowClick(r) : undefined}
                      className={`border-b border-ink/15 ${onRowClick ? 'cursor-pointer' : ''} ${sel ? 'bg-pink-tint' : rowClass?.(r) || (onRowClick ? 'hover:bg-yellow-tint' : 'hover:bg-yellow-tint/50')}`}>
                      {lead && <td className={`px-2 ${compact ? 'py-1' : 'py-1.5'} align-top whitespace-nowrap sticky left-0 z-[1] ${sel ? 'bg-pink-tint' : 'bg-white'}`}
                        onClick={e => e.stopPropagation()}>{lead.render(r)}</td>}
                      {columns.map((c, j) => (
                        <td key={c.key} className={`px-3 ${compact ? 'py-1.5' : 'py-2'} align-top ${cellClass?.(r, c.key) || ''} ${NUMERIC.has(c.fmt) ? 'text-right tnum whitespace-nowrap' : ''}
                          ${j === 0 ? 'font-bold' : 'font-medium'} ${['text', 'date'].includes(c.fmt) ? 'whitespace-nowrap' : ''} ${c.fmt === 'text' ? 'max-w-[420px] truncate' : ''}`}
                          title={c.fmt === 'text' && r[c.key] != null ? String(r[c.key]) : undefined}>
                          <Rich v={r[c.key]} fmt={c.fmt} />
                        </td>
                      ))}
                    </motion.tr>
                  )
                })}
              </tbody>
            </table>
          )}
          {!remote.loading && d && d.rows.length === 0 && <div className="p-6 text-center text-[14px] font-bold text-fg2">{emptyText}</div>}
        </div>
      )}
      {pages > 1 && <Pager page={page} pages={pages} setPage={setPage} />}
    </div>
  )
}
