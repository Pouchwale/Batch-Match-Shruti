import { AnimatePresence, motion } from 'framer-motion'
import { HardDrive, Lock, MemoryStick, Pencil, Plus, RefreshCw, RotateCcw, Save, Settings2, Trash2, Undo2, Unlock, X, Zap } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import DataTable from '../components/DataTable'
import { Card, Chip, Collapse, Drawer, ErrorBox, Field, HowTo, Loading, Note, PageHeader, Segmented, SectionTitle, Stat, ease } from '../components/ui'
import { useMe } from '../auth'
import { api, date, int, send, useApi } from '../lib'

const KIND = {
  Result: 'The tables the screens show, worked out from the Excel rows. Indexed: a screen reads only the rows on its page.',
  Lineage: 'Batch, issue and order records behind PO detail and the jumbo trace. Indexed: a PO reads only its own rows.',
  'Excel rows': 'The rows of the Excel file itself, as read from SAP. Indexed, so you can search and change them here.',
}
const mb = v => (v < 1 ? '< 1 MB' : `${v >= 100 ? Math.round(v) : v.toFixed(1)} MB`)
const tableName = k => (k === 'raw' ? 'Excel rows' : k?.startsWith('R/') ? `${k.slice(2)} (result)` : `${k?.slice(2)} (lineage)`)
const when = t => (t ? new Date(t * 1000).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—')
/** A stored value as it is typed in a box: dates without a midnight time, nothing for empty. */
const asText = (v, fmt) => {
  if (v === null || v === undefined) return ''
  if (fmt === 'date' && typeof v === 'string') return v.endsWith('T00:00:00') ? v.slice(0, 10) : v.replace('T', ' ')
  return String(v)
}
const show = v => (v === null || v === undefined || v === '' ? '(empty)' : String(v).replace('T00:00:00', ''))

// ---------------------------------------------------------------- what this user may do here
function AccessBar() {
  const { enabled, user, can } = useMe()
  if (!enabled) {
    return (
      <Note tone="warn">
        <b>Changing data is switched off.</b> It needs logins: add a line <code>SUPERADMIN_PASSWORD=your-password</code> to the <code>.env</code> file
        in the project folder and restart the app (<code>start.bat</code>). Then sign in as the super admin, who can do everything and create users with their own access.
      </Note>
    )
  }
  const edit = can('data_edit'), sett = can('index_settings')
  return (
    <div className={`flex flex-wrap items-center gap-3 rounded-md border-2 border-ink px-4 py-3 ${edit || sett ? 'bg-blue-tint' : 'bg-white'}`}>
      {edit || sett ? <Unlock size={18} strokeWidth={2.6} /> : <Lock size={18} strokeWidth={2.6} />}
      <span className="text-[14px] font-extrabold">{user.super ? 'Super admin' : user.name}: </span>
      <span className="text-[13.5px] font-semibold">
        {edit && sett ? 'you can change rows and the index settings. Every change is logged with your name.'
          : edit ? 'you can change rows (not the index settings). Every change is logged with your name.'
            : sett ? 'you can change the index settings (not the rows).' : 'view only. Ask the super admin if you need to change data.'}
      </span>
    </div>
  )
}

// ---------------------------------------------------------------- the list of changes
function Changes({ state, reload, onOpen }) {
  const unlocked = useMe().can('data_edit')
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  if (!state) return null
  const list = state.edits
  const waiting = list.filter(e => e.status === 'waiting').length
  const undo = async id => { setErr(null); try { await send(`/api/edits/${id}`, 'DELETE'); reload() } catch (x) { setErr(x) } }
  const apply = async () => { setBusy(true); setErr(null); try { await send('/api/edits/apply'); reload() } catch (x) { setErr(x) } finally { setBusy(false) } }
  const statusChip = s => s === 'applied' ? <Chip color="blueTint">In the results</Chip> : s === 'waiting' ? <Chip color="yellow">Waiting to apply</Chip>
    : <Chip color="pinkTint" title={s}>{s === 'row not found' ? 'Row not found' : 'Not applied'}</Chip>
  return (
    <div className="space-y-4">
      <SectionTitle sub="Your changes are kept apart from the Excel file and applied every time it is read again, so a SAP refresh never loses them. The Excel file itself is never changed.">
        Changes to the data
      </SectionTitle>
      {state.busy && <Note tone="info"><b>Re-analysing with your changes…</b> This takes about a minute. The screens keep showing the previous results until it is done.</Note>}
      {!state.busy && state.pending && (
        <div className="flex flex-wrap items-center gap-3 rounded-md border-2 border-ink bg-yellow px-4 py-3">
          <span className="text-[14px] font-extrabold">{waiting ? `${waiting} change${waiting > 1 ? 's are' : ' is'} saved but not in the results yet.` : 'Some changes were undone; the results still include them.'}</span>
          <span className="text-[13px] font-semibold">Apply them to re-run the analysis, so every screen and suggestion uses them.</span>
          {unlocked && <button className="pw-btn pw-btn-pink pw-btn-sm ml-auto" disabled={busy} onClick={apply}><Zap size={14} strokeWidth={2.6} /> {busy ? 'Starting…' : 'Apply changes & re-analyse'}</button>}
        </div>
      )}
      {err && <ErrorBox error={err} />}
      {!list.length ? <Card className="p-5 text-[14px] font-semibold text-fg2">No changes yet.{unlocked ? ' Open a table below and press the pencil on a row.' : ''}</Card> : (
        <Card className="divide-y-2 divide-ink/10">
          {list.map(e => (
            <div key={e.id} className="px-4 py-3 flex flex-wrap items-start gap-3">
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Chip color={e.op === 'delete' ? 'pink' : e.op === 'add' ? 'blue' : 'white'}>{e.op === 'edit' ? 'Changed' : e.op === 'add' ? 'Added row' : 'Deleted row'}</Chip>
                  <button className="text-[13px] font-extrabold underline decoration-dotted" onClick={() => onOpen(e.table)}>{tableName(e.table)}</button>
                  {statusChip(e.status)}
                  <span className="text-[12px] font-bold text-fg2">#{e.id} · {e.by || 'admin'} · {when(e.at)}</span>
                </div>
                {e.label && <div className="text-[12.5px] font-semibold text-fg2 truncate" title={e.label}>Row: {e.label}</div>}
                {e.op === 'edit' && (
                  <div className="flex flex-wrap gap-1.5">{Object.entries(e.changes || {}).map(([c, v]) => (
                    <span key={c} className="rounded-sm border-2 border-ink bg-white px-1.5 py-0.5 text-[12.5px] font-bold">
                      {c}: <span className="line-through text-fg2">{show(e.before?.[c])}</span> → <span className="text-pink">{show(v)}</span>
                    </span>))}
                  </div>
                )}
                {e.op === 'add' && <div className="text-[12.5px] font-semibold">{Object.entries(e.values || {}).filter(([, v]) => v !== '' && v != null).map(([c, v]) => `${c} = ${v}`).join(' · ')}</div>}
                {e.note && <div className="text-[12.5px] font-semibold italic">“{e.note}”</div>}
                {e.status === 'row not found' && <div className="text-[12.5px] font-semibold text-fg2">This row is no longer in the data as it was when you changed it (it changed in SAP, or it is a calculated row that another change altered). Undo this change and make it again on the row as it is now.</div>}
              </div>
              {unlocked && <button className="pw-btn pw-btn-outline pw-btn-sm" onClick={() => undo(e.id)} title="Remove this change"><Undo2 size={14} strokeWidth={2.6} /> Undo</button>}
            </div>
          ))}
        </Card>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- one row: change / add / delete
function RowEditor({ table, columns, row, onClose, onSaved }) {
  const adding = !row
  const start = useMemo(() => Object.fromEntries(columns.map(c => [c.key, adding ? '' : asText(row[c.key], c.fmt)])), [columns, row, adding])
  const [vals, setVals] = useState(start)
  const [note, setNote] = useState('')
  const [find, setFind] = useState('')
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const changed = columns.filter(c => vals[c.key] !== start[c.key]).map(c => c.key)
  const shown = columns.filter(c => !find || c.key.toLowerCase().includes(find.toLowerCase()))
  useEffect(() => { const k = e => e.key === 'Escape' && onClose(); window.addEventListener('keydown', k); return () => window.removeEventListener('keydown', k) }, [onClose])
  const send = async body => {
    setBusy(true); setErr(null)
    try { await send('/api/edits', 'POST', { table, note, ...body }); onSaved() } catch (x) { setErr(x) } finally { setBusy(false) }
  }
  const save = () => adding
    ? send({ op: 'add', values: Object.fromEntries(columns.filter(c => vals[c.key] !== '').map(c => [c.key, vals[c.key]])) })
    : send({ op: 'edit', rowid: row._rowid, changes: Object.fromEntries(changed.map(k => [k, vals[k]])) })
  const del = () => window.confirm('Delete this row from the data? (You can undo it later from the list of changes.)') && send({ op: 'delete', rowid: row._rowid })
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <motion.div className="absolute inset-0 bg-ink/50" onClick={onClose} initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.18 }} />
      <motion.div initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.24, ease }}
        className="relative w-full max-w-[980px] max-h-[90vh] flex flex-col bg-white border-[3px] border-ink rounded-lg shadow-[6px_6px_0_0_#111]">
        <div className="flex items-start justify-between gap-4 border-b-[3px] border-ink bg-yellow px-5 py-4 rounded-t-md">
          <div>
            <div className="pw-eyebrow mb-1">{tableName(table)}</div>
            <h3 className="pw-display text-[26px]">{adding ? 'Add a row' : `Change row ${int(row._rowid)}`}</h3>
          </div>
          <button onClick={onClose} aria-label="Close" className="pw-btn pw-btn-outline pw-btn-sm !px-2.5"><X size={18} strokeWidth={2.6} /></button>
        </div>
        <div className="overflow-y-auto pw-scroll px-5 py-4 space-y-4">
          <Note tone={table === 'raw' ? 'info' : 'warn'}>
            {table === 'raw'
              ? <>This changes the Excel row <b>before</b> the analysis runs, so every result and suggestion follows it. The Excel file itself is not changed; your change is applied again after every SAP refresh.</>
              : <>This is a <b>calculated</b> table. Your value replaces the calculated one after each re-analysis. If the calculated row itself changes later (because the Excel data changed), your change can no longer be matched and shows as “Row not found”. To change the source, edit the Excel rows instead.</>}
          </Note>
          <div className="flex flex-wrap items-center gap-3">
            <input className="pw-field !py-1.5 !text-[13px] max-w-[260px]" placeholder="Find a column" value={find} onChange={e => setFind(e.target.value)} />
            {!adding && <span className="text-[13px] font-bold text-fg2">{changed.length ? `${changed.length} value${changed.length > 1 ? 's' : ''} changed` : 'Change any value below'}</span>}
          </div>
          <div className="grid sm:grid-cols-2 gap-x-4 gap-y-3">
            {shown.map(c => {
              const ch = vals[c.key] !== start[c.key]
              return (
                <label key={c.key} className="block">
                  <span className="flex items-center gap-2 mb-1"><span className="pw-micro truncate" title={c.key}>{c.key}</span>
                    <span className="text-[11px] font-bold text-fg2">{c.fmt === 'num' ? 'number' : c.fmt === 'date' ? 'date YYYY-MM-DD' : c.fmt === 'bool' ? 'yes / no' : 'text'}</span></span>
                  <input className={`pw-field !py-1.5 !text-[13px] ${ch ? '!bg-pink-tint' : ''}`} value={vals[c.key]} inputMode={c.fmt === 'num' ? 'decimal' : undefined}
                    placeholder={adding ? '' : '(empty)'} onChange={e => setVals(v => ({ ...v, [c.key]: e.target.value }))} />
                  {ch && !adding && <span className="block text-[11.5px] font-bold text-fg2 mt-0.5">was: {start[c.key] || '(empty)'}</span>}
                </label>
              )
            })}
          </div>
          <Field label="Why (optional, saved in the change log)"><input className="pw-field !py-1.5 !text-[13px]" value={note} onChange={e => setNote(e.target.value)} /></Field>
          {err && <ErrorBox error={err} />}
        </div>
        <div className="flex flex-wrap items-center gap-3 border-t-[3px] border-ink px-5 py-3">
          {!adding && <button className="pw-btn pw-btn-outline pw-btn-sm" disabled={busy} onClick={del}><Trash2 size={14} strokeWidth={2.6} /> Delete row</button>}
          <span className="ml-auto" />
          <button className="pw-btn pw-btn-outline pw-btn-sm" onClick={onClose}>Cancel</button>
          <button className="pw-btn pw-btn-pink pw-btn-sm" disabled={busy || (!adding && !changed.length) || (adding && !Object.values(vals).some(Boolean))} onClick={save}>
            <Save size={14} strokeWidth={2.6} /> {busy ? 'Saving…' : adding ? 'Add row' : 'Save change'}
          </button>
        </div>
      </motion.div>
    </div>
  )
}

// ---------------------------------------------------------------- one table, every column
function TableBrowser({ table, onChanged, reloadKey }) {
  const unlocked = useMe().can('data_edit')
  const [col, setCol] = useState('')
  const [edit, setEdit] = useState(null)      // a row, or 'add'
  const [cols, setCols] = useState([])
  const [tick, setTick] = useState(0)
  useEffect(() => { api(`/api/index/rows?${new URLSearchParams({ name: table, size: 1 })}`).then(d => setCols(d.columns)).catch(() => {}) }, [table])
  const saved = () => { setEdit(null); setTick(t => t + 1); onChanged() }
  const lead = unlocked ? {
    label: 'Edit',
    render: r => <button className="pw-btn pw-btn-outline pw-btn-sm !px-2" title="Change or delete this row" onClick={() => setEdit(r)}><Pencil size={14} strokeWidth={2.6} /></button>,
  } : null
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Search in" className="w-[260px]">
          <select className="pw-field !py-1.5 !text-[13px]" value={col} onChange={e => setCol(e.target.value)}>
            <option value="">Every column (slower on big tables)</option>
            {cols.map(c => <option key={c.key} value={c.key}>{c.key}</option>)}
          </select>
        </Field>
        {unlocked && <button className="pw-btn pw-btn-blue pw-btn-sm" onClick={() => setEdit('add')}><Plus size={14} strokeWidth={2.6} /> Add a row</button>}
        <div className="flex flex-wrap items-center gap-2 text-[12.5px] font-bold text-fg2">
          <span className="inline-block w-3.5 h-3.5 rounded-sm border-2 border-ink bg-pink-tint" /> changed by you
          <span className="inline-block w-3.5 h-3.5 rounded-sm border-2 border-ink bg-blue-tint ml-2" /> added by you
        </div>
      </div>
      <DataTable endpoint="/api/index/rows" params={{ name: table, ...(col ? { col } : {}) }} pageSize={25} maxHeight={600} compact noCsv
        reloadKey={reloadKey + tick} lead={lead} searchHint={col ? `Search ${col}` : 'Search every column'}
        rowClass={r => (r._edit?.op === 'add' ? 'bg-blue-tint/60' : r._edit ? 'bg-pink-tint/50' : 'hover:bg-yellow-tint/50')}
        cellClass={(r, k) => (r._edit?.cols?.includes(k) && r._edit.op === 'edit' ? '!font-extrabold text-pink' : '')}
        emptyText="No rows match." />
      <AnimatePresence>{edit && cols.length > 0 && <RowEditor table={table} columns={cols} row={edit === 'add' ? null : edit} onClose={() => setEdit(null)} onSaved={saved} />}</AnimatePresence>
    </div>
  )
}

// ---------------------------------------------------------------- index settings
function SettingsPanel({ onSaved }) {
  const unlocked = useMe().can('index_settings')
  const { data, error, reload } = useApi('/api/index/settings')
  const [vals, setVals] = useState(null)
  const [msg, setMsg] = useState(null)
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const [pick, setPick] = useState('')
  useEffect(() => {
    if (data) setVals(Object.fromEntries(Object.entries(data.settings).filter(([k]) => k !== '_meta').map(([k, v]) => [k, v.value])))
  }, [data])
  if (error) return <ErrorBox error={error} />
  if (!data || !vals) return <Loading />
  const S = data.settings
  const save = async (body, what) => {
    setBusy(true); setErr(null); setMsg(null)
    try {
      const r = await send('/api/index/settings', 'POST', body)
      setMsg(r.changed.length ? `${what || 'Saved'}${r.rebuild ? ' The index is being built again (about a minute).' : ''}` : 'Nothing changed.')
      reload(); onSaved()
    } catch (x) { setErr(x) } finally { setBusy(false) }
  }
  const rebuild = async () => {
    if (!window.confirm('Read the Excel file and build the whole index again? It takes about a minute; the screens keep working meanwhile.')) return
    setBusy(true); setErr(null)
    try { await send('/api/index/rebuild'); setMsg('Building the index again…'); onSaved() } catch (x) { setErr(x) } finally { setBusy(false) }
  }
  const numField = k => (
    <Field key={k} label={S[k].label}>
      <input className="pw-field !py-1.5" inputMode="decimal" disabled={!unlocked} value={vals[k] ?? ''} onChange={e => setVals(v => ({ ...v, [k]: e.target.value }))} />
      <span className="block text-[12px] font-semibold text-fg2 mt-1">{S[k].help} {S[k].saved ? <b className="text-ink">Changed here.</b> : S[k].env ? `From .env (${S[k].env}).` : ''}</span>
    </Field>
  )
  const extra = vals.extra_index_cols || []
  const options = data.all_columns.filter(c => !data.base_index_cols.includes(c) && !extra.includes(c))
  return (
    <Card className="p-5 space-y-5">
      <div className="flex items-center gap-3"><Settings2 size={20} strokeWidth={2.6} /><div className="pw-display text-[20px]">Index settings</div>
        {!unlocked && <Chip color="white">View only</Chip>}</div>
      <div className="grid md:grid-cols-3 gap-4">{['memory_mb', 'refresh_hours', 'watch_seconds'].map(numField)}</div>
      <Field label={S.source_file.label}>
        <input className="pw-field !py-1.5" disabled={!unlocked} value={vals.source_file ?? ''} onChange={e => setVals(v => ({ ...v, source_file: e.target.value }))} />
        <span className="block text-[12px] font-semibold text-fg2 mt-1">{S.source_file.help} Now reading: <code>{data.source_path}</code>. Changing it reads and indexes the new file.</span>
      </Field>
      <div>
        <div className="pw-micro mb-1.5">{S.extra_index_cols.label}</div>
        <div className="text-[12px] font-semibold text-fg2 mb-2">Always indexed: {data.base_index_cols.join(', ')}. {S.extra_index_cols.help} Adding one builds the index again.</div>
        <div className="flex flex-wrap items-center gap-2">
          {extra.map(c => (
            <span key={c} className="pw-chip bg-blue-tint text-ink">{c}
              {unlocked && <button className="ml-1" aria-label={`Remove ${c}`} onClick={() => setVals(v => ({ ...v, extra_index_cols: extra.filter(x => x !== c) }))}><X size={12} strokeWidth={3} /></button>}
            </span>))}
          {!extra.length && <span className="text-[13px] font-semibold text-fg2">None.</span>}
          {unlocked && (
            <>
              <select className="pw-field !py-1 !text-[13px] !w-[240px]" value={pick} onChange={e => setPick(e.target.value)}>
                <option value="">Choose a column…</option>
                {options.map(c => <option key={c} value={c}>{c}</option>)}
              </select>
              <button className="pw-btn pw-btn-outline pw-btn-sm" disabled={!pick} onClick={() => { setVals(v => ({ ...v, extra_index_cols: [...extra, pick] })); setPick('') }}><Plus size={14} strokeWidth={2.6} /> Add</button>
            </>
          )}
        </div>
      </div>
      {err && <ErrorBox error={err} />}
      {msg && <Note tone="ok">{msg}</Note>}
      {unlocked && (
        <div className="flex flex-wrap gap-3 border-t-2 border-ink/10 pt-4">
          <button className="pw-btn pw-btn-pink pw-btn-sm" disabled={busy} onClick={() => save(vals, 'Settings saved.')}><Save size={14} strokeWidth={2.6} /> Save settings</button>
          <button className="pw-btn pw-btn-outline pw-btn-sm" disabled={busy}
            onClick={() => save({ memory_mb: '', refresh_hours: '', watch_seconds: '', source_file: '', extra_index_cols: [] }, 'Back to the .env values.')}>
            <RotateCcw size={14} strokeWidth={2.6} /> Back to .env values</button>
          <button className="pw-btn pw-btn-yellow pw-btn-sm ml-auto" disabled={busy} onClick={rebuild}><RefreshCw size={14} strokeWidth={2.6} /> Rebuild index now</button>
        </div>
      )}
      {S._meta?.changed_at && <div className="text-[12px] font-bold text-fg2">Last changed {when(S._meta.changed_at)} by {S._meta.changed_by || 'admin'}.</div>}
    </Card>
  )
}

/** Data index: what the Excel file was turned into, how little of it is in memory, and (with the admin password)
 *  changing the data and the index settings. */
export default function DataIndex() {
  const { data: d, error, loading, reload } = useApi('/api/index')
  const unlocked = useMe().can('data_edit')
  const [edits, setEdits] = useState(null)
  const [view, setView] = useState('all')
  const [open, setOpen] = useState(null)
  const [rk, setRk] = useState(0)
  const loadEdits = useCallback(() => api('/api/edits').then(setEdits).catch(() => {}), [])
  useEffect(() => { loadEdits() }, [loadEdits])
  useEffect(() => {      // while re-analysing: follow it, then show the new data
    if (!edits?.busy) return
    const t = setInterval(() => api('/api/edits').then(s => { setEdits(s); if (!s.busy) { reload(); setRk(k => k + 1) } }).catch(() => {}), 3000)
    return () => clearInterval(t)
  }, [edits?.busy, reload])
  const changed = () => { loadEdits(); setRk(k => k + 1) }
  const head = <PageHeader color="blue" eyebrow="Data" title="Data index" />
  if (loading && !d) return <>{head}<div className="p-10"><Loading /></div></>
  if (error) return <>{head}<div className="p-10"><ErrorBox error={error} /></div></>
  const t = d.tables
  const idxN = t.filter(x => x.indexed).length
  const rowsIdx = t.filter(x => x.indexed).reduce((a, x) => a + x.rows, 0)
  const nEd = Object.fromEntries((edits?.edits || []).reduce((m, e) => m.set(e.table, (m.get(e.table) || 0) + 1), new Map()))
  const keep = view === 'all' ? t : view === 'memory' ? t.filter(x => x.in_memory) : view === 'changed' ? t.filter(x => nEd[x.key]) : t.filter(x => x.kind === view)
  const sorted = [...keep].sort((a, b) => (a.key === 'raw' ? -1 : b.key === 'raw' ? 1 : b.mb - a.mb))
  const table = {
    columns: [
      { key: 'name', label: 'Table', fmt: 'text' }, { key: 'kind', label: 'Kind', fmt: 'text' }, { key: 'rows', label: 'Rows', fmt: 'int' },
      { key: 'columns', label: 'Columns', fmt: 'int' }, { key: 'mb', label: 'Size (MB)', fmt: 'kg1' }, { key: 'state', label: 'Index', fmt: 'idxstate' },
      { key: 'where', label: 'In memory now', fmt: 'memstate' }, { key: 'nch', label: 'Your changes', fmt: 'int' }, { key: 'cols_txt', label: 'Indexed on', fmt: 'wide' },
    ],
    rows: sorted.map(x => ({ ...x, name: x.key === 'raw' ? 'Excel rows (raw)' : x.name, state: x.indexed ? 'Indexed' : 'Not indexed', where: x.in_memory ? 'Yes' : 'No',
      nch: nEd[x.key] || null, cols_txt: x.index_columns.join(', ') || '—' })),
  }
  const nChanges = edits?.edits?.length || 0
  return (
    <>
      <PageHeader color="blue" eyebrow="Data" title="Data index"
        sub="The Excel file is read once and saved as an indexed copy on disk. Open any table to see every row; users with access can change rows and the index settings."
        right={<button className="pw-btn pw-btn-yellow" onClick={() => { reload(); loadEdits(); setRk(k => k + 1) }}><RefreshCw size={16} strokeWidth={2.6} /> Refresh</button>} />
      <div className="px-6 md:px-10 py-8 space-y-8">
        <HowTo steps={[
          'Click a table below to open it: every row and column, with search, sort and “Go to page”.',
          'To change something (if your user may), open the table and press the pencil on a row (or “Add a row”).',
          'Changes wait in “Changes to the data” until you press “Apply changes & re-analyse”; then every screen and suggestion uses them. Undo any change there.',
        ]} />
        <AccessBar />
        <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <Stat i={0} accent="pink" label="In memory now" value={mb(d.loaded_mb)} note={`${d.tables_loaded} of ${d.tables_all} tables · limit ${Math.round(d.budget_mb)} MB`} />
          <Stat i={1} accent="blue" label="Whole file, analysed" value={mb(d.all_mb)} note={`${int(d.file_rows)} Excel rows → ${d.tables_all} tables`} />
          <Stat i={2} accent="yellow" label="Indexed tables" value={`${idxN} of ${d.tables_all}`} note={`${int(rowsIdx)} rows you can search and sort fast`} />
          <Stat i={3} accent="orange" label="Your changes" value={int(nChanges)} note={edits?.pending ? 'some not applied yet' : nChanges ? 'all in the results' : `built ${d.built_at ? date(new Date(d.built_at * 1000).toISOString()) : ''}`} />
        </div>
        <Changes state={edits} reload={changed} onOpen={setOpen} />
        <div className="space-y-4">
          <SectionTitle sub="Every table the app holds. Click one to open it.">Tables in the index</SectionTitle>
          <Segmented size="sm" value={view} onChange={setView} options={[
            { value: 'all', label: `All · ${t.length}` }, { value: 'memory', label: `In memory · ${d.tables_loaded}` },
            { value: 'Excel rows', label: 'Excel rows' }, { value: 'Result', label: 'Result tables' }, { value: 'Lineage', label: 'Lineage tables' },
            ...(nChanges ? [{ value: 'changed', label: 'Changed by you' }] : [])]} />
          <DataTable data={table} title="Index" pageSize={30} maxHeight={640} compact onRowClick={r => setOpen(r.key)}
            rowClass={r => (r.in_memory ? 'bg-pink-tint/40 hover:bg-pink-tint' : 'hover:bg-yellow-tint')} />
        </div>
        <SettingsPanel onSaved={() => { loadEdits(); setTimeout(() => { reload(); loadEdits() }, 1500) }} />
        <Collapse title="How it works" sub="Why the app stays light, and how changes are kept.">
          <ul className="space-y-2 text-[14px] font-semibold leading-relaxed">
            <li className="flex gap-2"><Zap size={16} strokeWidth={2.6} className="mt-1 shrink-0" /><span><b>Read once.</b> When the Excel file changes, it is read and analysed in a separate program and saved as {d.tables_all} tables plus an index (<code>{d.folder}</code>). That program then closes and gives its memory back.</span></li>
            <li className="flex gap-2"><HardDrive size={16} strokeWidth={2.6} className="mt-1 shrink-0" /><span><b>Indexed.</b> {idxN} tables are indexed on the columns screens look things up by (PO number, material, batch, layer…). Search, sort and “Go to page” run in the index.</span></li>
            <li className="flex gap-2"><MemoryStick size={16} strokeWidth={2.6} className="mt-1 shrink-0" /><span><b>Opened on demand.</b> Starting the app loads nothing. A screen reads its page or its table; the most recently used tables stay up to {Math.round(d.budget_mb)} MB, the least recently used are dropped.</span></li>
            <li className="flex gap-2"><Pencil size={16} strokeWidth={2.6} className="mt-1 shrink-0" /><span><b>Your changes.</b> Kept in a separate list (never written into the Excel file) and applied every time the file is read: Excel-row changes before the analysis, so all results follow; changes to result tables after it. Each row is recognised by a fingerprint of its values, so a change is never applied to a different row.</span></li>
          </ul>
          <div className="flex flex-wrap gap-2 mt-4">{Object.keys(KIND).map(k => <Chip key={k} color="white">{k}</Chip>)}</div>
          <div className="mt-3 space-y-1 text-[13px] font-semibold text-fg2">{Object.entries(KIND).map(([k, v]) => <div key={k}><b className="text-ink">{k}:</b> {v}</div>)}</div>
        </Collapse>
      </div>
      <Drawer open={!!open} onClose={() => setOpen(null)} eyebrow={unlocked ? 'Browse and change' : 'Browse'} title={open ? tableName(open) : ''} color="blue">
        {open && <TableBrowser table={open} onChanged={changed} reloadKey={rk} />}
      </Drawer>
    </>
  )
}
