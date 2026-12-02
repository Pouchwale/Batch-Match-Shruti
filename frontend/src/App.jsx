import { AnimatePresence, motion } from 'framer-motion'
import { BarChart3, CircleHelp, Crown, Database, FileSpreadsheet, KeyRound, Layers, Loader2, LogOut, Menu, RefreshCw, Ruler, Scissors, Sparkles, UsersRound, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, int, post, session } from './lib'
import { ErrorBox, Field, Glossary, ease } from './components/ui'
import { AuthContext, useMe } from './auth'
import Login from './pages/Login'
import Users from './pages/Users'
import Overview from './pages/Overview'
import Slitting from './pages/Slitting'
import LayerWidth from './pages/LayerWidth'
import IdealSizes from './pages/IdealSizes'
import StockAllocation from './pages/StockAllocation'
import Report from './pages/Report'
import DataIndex from './pages/DataIndex'

const PAGES = [
  { id: 'overview', label: 'Home', hint: 'How much film we lose', icon: BarChart3, el: Overview, group: 'Look back — past orders' },
  { id: 'slitting', label: 'Cutting waste', hint: 'Unusable rolls under 200 mm', icon: Scissors, el: Slitting, group: 'Look back — past orders' },
  { id: 'layer', label: 'Rolls too wide', hint: 'Rolls issued wider than needed', icon: Layers, el: LayerWidth, group: 'Look back — past orders' },
  { id: 'ideal', label: 'Best roll sizes', hint: 'Widths that waste the least', icon: Ruler, el: IdealSizes, group: 'Look back — past orders' },
  { id: 'stock', label: 'Plan stock for jobs', hint: 'Widths from SAP · which stock roll goes where', icon: Sparkles, el: StockAllocation, group: 'Plan ahead' },
  { id: 'report', label: 'Download Excel', hint: 'Everything in one file', icon: FileSpreadsheet, el: Report, group: 'Share' },
  { id: 'index', label: 'Data index', hint: 'What is loaded, what stays on disk', icon: Database, el: DataIndex, group: 'Data' },
  { id: 'users', label: 'Users & access', hint: 'Who can open and change what', icon: UsersRound, el: Users, group: 'Admin' },
]

function useHashPage() {
  const get = () => (window.location.hash.startsWith('#/open') ? 'stock'   // old link: widths page is now a tab of Plan stock
    : (PAGES.find(p => `#/${p.id}` === window.location.hash.split('?')[0]) || PAGES[0]).id)
  const [page, setPage] = useState(get)
  useEffect(() => { const f = () => setPage(get()); window.addEventListener('hashchange', f); return () => window.removeEventListener('hashchange', f) }, [])
  return [page, id => { window.location.hash = `#/${id}` }]
}

const when = t => {
  if (!t) return '—'
  const d = new Date(t * 1000)
  return `${String(d.getDate()).padStart(2, '0')}-${['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getMonth()]} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function SourceBox({ status, reload }) {
  const { can } = useMe()
  const [busy, setBusy] = useState(false)
  const loading = status?.status === 'loading' || status?.refreshing
  const refresh = async () => { setBusy(true); try { await post('/api/reload'); reload() } finally { setBusy(false) } }
  const rf = status?.sap_refresh
  const [pulling, setPulling] = useState(false)
  const pull = async () => { setPulling(true); try { await post('/api/refresh-sap'); reload() } catch { /* shown by status */ } finally { setPulling(false) } }
  const res = String(rf?.last_result || '')
  // short reason only — never the file path
  const why = res.startsWith('OPEN') ? 'File is open in Excel — close it' : res.startsWith('ERROR') ? 'Last pull failed' : null
  return (
    <div className="rounded-md border-2 border-ink bg-white px-3 py-2.5 text-[12px] font-semibold leading-snug">
      <div className="flex items-center justify-between gap-2">
        <span className="font-extrabold text-[13px] truncate" title={status?.file}>{status?.file || '—'}</span>
        <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${loading ? 'bg-orange animate-pulse' : status?.status === 'ready' ? 'bg-blue' : 'bg-pink'}`}
          title={loading ? 'Reading' : status?.status === 'ready' ? 'Up to date' : 'Problem'} />
      </div>
      <div className="text-fg2 mt-0.5">
        {loading ? <span className="inline-flex items-center gap-1"><Loader2 size={11} className="animate-spin" /> Analysing… {Math.round(status.elapsed || 0)} s</span>
          : status?.status === 'ready' ? <>{int(status.rows)} rows · {when(status.file_mtime)}</> : status?.message}
      </div>
      {status?.memory && !loading && can('index') && (
        <a href="#/index" className="block text-fg2 hover:text-ink underline decoration-dotted" title={`The file is indexed on disk (${status.memory.indexed_tables} indexed tables, ${Math.round(status.memory.all_mb)} MB). `
          + `Only the parts a screen opens are read into memory (at most ${Math.round(status.memory.budget_mb)} MB).`}>
          In memory: {status.memory.loaded_mb < 1 ? 'under 1' : Math.round(status.memory.loaded_mb)} MB of {Math.round(status.memory.all_mb)} MB · see index
        </a>
      )}
      {rf?.hours > 0 && (
        <div className="text-fg2" title={`Excel pulls new data from SAP every ${rf.hours} h`}>
          {rf.running ? <span className="inline-flex items-center gap-1 text-ink font-bold"><Loader2 size={11} className="animate-spin" /> Pulling from SAP…</span>
            : <>SAP: {rf.last_ok_at ? when(rf.last_ok_at) : 'not yet'}{rf.next_at ? ` · next ${when(rf.next_at)}` : ''}</>}
        </div>
      )}
      {why && !rf?.running && <div className="font-bold text-pink-shade" title={res}>{why}</div>}
      {status?.status === 'ready' && status.message && <div className="font-bold text-pink-shade" title={status.message}>Last read failed</div>}
      {can('index_settings') && <div className="grid grid-cols-2 gap-1.5 mt-2">
        {rf?.hours > 0 && (
          <button className="pw-btn pw-btn-yellow pw-btn-sm !px-2 !text-[11px] justify-center" disabled={pulling || rf.running} onClick={pull} title="Get new data from SAP now">
            <RefreshCw size={12} strokeWidth={2.6} className={rf.running ? 'animate-spin' : ''} /> SAP now
          </button>
        )}
        <button className={`pw-btn pw-btn-outline pw-btn-sm !px-2 !text-[11px] justify-center ${rf?.hours > 0 ? '' : 'col-span-2'}`} disabled={busy || loading} onClick={refresh} title="Read the file again">
          <RefreshCw size={12} strokeWidth={2.6} /> Re-read
        </button>
      </div>}
    </div>
  )
}

function Password({ onClose }) {
  const [old, setOld] = useState('')
  const [nw, setNw] = useState('')
  const [err, setErr] = useState(null)
  const [ok, setOk] = useState(false)
  const go = async e => {
    e.preventDefault(); setErr(null)
    try { await post('/api/auth/password', { old, new: nw }); setOk(true) } catch (x) { setErr(x) }
  }
  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-ink/50" onClick={onClose} />
      <form onSubmit={go} className="relative w-full max-w-[400px] bg-white border-[3px] border-ink rounded-lg shadow-[6px_6px_0_0_#111] p-5 space-y-4">
        <div className="flex items-center justify-between"><div className="pw-display text-[22px]">Change my password</div>
          <button type="button" onClick={onClose} aria-label="Close" className="pw-btn pw-btn-outline pw-btn-sm !px-2"><X size={16} /></button></div>
        {ok ? <div className="text-[14px] font-bold">Done. Use the new password next time you sign in.</div> : <>
          <Field label="Current password"><input className="pw-field !py-1.5" type="password" value={old} onChange={e => setOld(e.target.value)} autoComplete="current-password" /></Field>
          <Field label="New password (8+ characters)"><input className="pw-field !py-1.5" type="password" value={nw} onChange={e => setNw(e.target.value)} autoComplete="new-password" /></Field>
          {err && <ErrorBox error={err} />}
          <button className="pw-btn pw-btn-pink pw-btn-sm w-full justify-center" disabled={!old || nw.length < 8}>Save new password</button>
        </>}
      </form>
    </div>
  )
}

function UserBox({ onLogout }) {
  const { enabled, user } = useMe()
  const [pw, setPw] = useState(false)
  if (!enabled || !user) return null
  return (
    <div className="rounded-md border-2 border-ink bg-white px-3 py-2.5">
      <div className="flex items-center gap-2">
        <span className={`h-8 w-8 shrink-0 rounded-full border-2 border-ink flex items-center justify-center text-[13px] font-extrabold ${user.super ? 'bg-yellow' : 'bg-blue-tint'}`}>
          {user.super ? <Crown size={14} strokeWidth={2.6} /> : user.name.slice(0, 1).toUpperCase()}</span>
        <span className="min-w-0 leading-tight">
          <span className="block text-[13px] font-extrabold truncate">{user.name}</span>
          <span className="block text-[11.5px] font-semibold text-fg2 truncate">{user.super ? 'Super admin · ' : ''}@{user.username}</span>
        </span>
      </div>
      <div className="grid grid-cols-2 gap-1.5 mt-2">
        {user.source === 'local' && <button className="pw-btn pw-btn-outline pw-btn-sm !px-2 !text-[11px] justify-center" onClick={() => setPw(true)}><KeyRound size={12} strokeWidth={2.6} /> Password</button>}
        <button className={`pw-btn pw-btn-outline pw-btn-sm !px-2 !text-[11px] justify-center ${user.source === 'local' ? '' : 'col-span-2'}`} onClick={onLogout}><LogOut size={12} strokeWidth={2.6} /> Log out</button>
      </div>
      {pw && <Password onClose={() => setPw(false)} />}
    </div>
  )
}

function Sidebar({ page, go, status, reload, onClose, onHelp, pages, onLogout }) {
  let last = null
  return (
    <div className="h-full flex flex-col bg-yellow border-r-[3px] border-ink">
      <div className="px-5 pt-6 pb-5 flex items-start justify-between">
        <div>
          <img src="/logo-pink.png" alt="PouchWale" className="h-12 w-auto" />
          <div className="mt-3 pw-display text-[19px]">BATCH-MATCH</div>
        </div>
        {onClose && <button onClick={onClose} className="lg:hidden pw-btn pw-btn-outline pw-btn-sm !px-2" aria-label="Close menu"><X size={16} /></button>}
      </div>
      <nav className="flex-1 overflow-y-auto pw-scroll px-3">
        {pages.map(p => {
          const head = p.group !== last ? (last = p.group) : null
          const on = p.id === page
          const Icon = p.icon
          return (
            <div key={p.id}>
              {head && <div className="pw-micro px-3 mt-4 mb-2 text-ink/70">{head}</div>}
              <button onClick={() => { go(p.id); onClose?.() }}
                className={`relative w-full flex items-center gap-3 rounded-[22px] px-4 py-2 mb-1 text-left text-[14px] font-extrabold transition-colors duration-fast
                  ${on ? 'text-white' : 'text-ink hover:bg-yellow-shade'}`}>
                {on && <motion.span layoutId="nav-pill" className="absolute inset-0 rounded-full bg-ink" transition={{ duration: 0.22, ease }} />}
                <Icon size={18} strokeWidth={2.4} className="relative shrink-0" />
                <span className="relative leading-tight">
                  <span className="block">{p.label}</span>
                  <span className={`block text-[11.5px] font-semibold ${on ? 'text-white/80' : 'text-ink/65'}`}>{p.hint}</span>
                </span>
              </button>
            </div>
          )
        })}
      </nav>
      <div className="p-4 space-y-3">
        <button onClick={() => { onHelp(); onClose?.() }} className="pw-btn pw-btn-outline pw-btn-sm w-full justify-center bg-white">
          <CircleHelp size={15} strokeWidth={2.6} /> What do the words mean?
        </button>
        <SourceBox status={status} reload={reload} />
        <UserBox onLogout={onLogout} />
      </div>
    </div>
  )
}

function Waiting({ status }) {
  return (
    <div className="min-h-[70vh] flex items-center justify-center p-8">
      <div className="pw-card max-w-xl w-full p-8 text-center">
        {status?.status === 'loading' ? (
          <>
            <motion.img src="/spark-yellow.svg" alt="" className="mx-auto h-16 w-16" animate={{ rotate: 360 }} transition={{ duration: 2.4, repeat: Infinity, ease: 'linear' }} />
            <h2 className="pw-display text-[32px] mt-5">Reading your data…</h2>
            <p className="mt-3 text-[15px] font-semibold text-fg2">Please wait — this takes about 1½ minutes the first time and is instant after that. {Math.round(status.elapsed || 0)} seconds so far.</p>
            <div className="mt-6 h-3 rounded-full border-2 border-ink overflow-hidden bg-white">
              <motion.div className="h-full bg-pink" initial={{ width: '4%' }} animate={{ width: `${Math.min(96, 4 + (status.elapsed || 0) / 1.0)}%` }} transition={{ duration: 0.8, ease }} />
            </div>
          </>
        ) : (
          <>
            <h2 className="pw-display text-[32px]">Could not read the file</h2>
            <p className="mt-3 text-[15px] font-semibold text-fg2">{status?.message || 'The source file is set by P1_SOURCE_FILE in the .env file (default Decal-Match.xlsm in the project folder).'}</p>
          </>
        )}
      </div>
    </div>
  )
}

export default function App() {
  const [me, setMe] = useState(null)          // {enabled, user, modules, actions}
  const [expired, setExpired] = useState(false)
  useEffect(() => {
    api('/api/auth/me').then(setMe).catch(() => setMe({ enabled: false, user: null, error: true }))
    const out = () => { setMe(m => (m ? { ...m, user: null } : m)); setExpired(true) }
    window.addEventListener('pw-logged-out', out)
    return () => window.removeEventListener('pw-logged-out', out)
  }, [])
  if (!me) return null
  if (me.enabled && !me.user) return <Login expired={expired} onIn={u => { setExpired(false); setMe(m => ({ ...m, user: u })) }} />
  const logout = async () => {
    try { await post('/api/auth/logout') } catch { /* already out */ }
    session.set(''); setExpired(false); setMe(m => ({ ...m, user: null }))
  }
  return (
    <AuthContext.Provider value={me}>
      <Shell key={me.user?.username || 'open'} onLogout={logout} />
    </AuthContext.Provider>
  )
}

function NoPages() {
  return (
    <div className="min-h-[70vh] flex items-center justify-center p-8">
      <div className="pw-card max-w-xl w-full p-8 text-center">
        <h2 className="pw-display text-[30px]">No pages yet</h2>
        <p className="mt-3 text-[15px] font-semibold text-fg2">Your user has no pages to open. Ask the super admin to give you access.</p>
      </div>
    </div>
  )
}

function Shell({ onLogout }) {
  const { can } = useMe()
  const [page, go] = useHashPage()
  const [status, setStatus] = useState(null)
  const [menu, setMenu] = useState(false)
  const [help, setHelp] = useState(false)
  const load = () => api('/api/status').then(setStatus).catch(e => e.status !== 401 && setStatus({ status: 'error', message: 'The server is not reachable. Start it with start.bat.' }))
  useEffect(() => { load() }, [])
  useEffect(() => {
    // fast polling while the file is being (re)analysed, otherwise every 20 s to notice an automatic refresh
    const busy = status?.status === 'loading' || status?.status === 'idle' || status?.refreshing
    const t = setTimeout(load, busy ? 1500 : 20000); return () => clearTimeout(t)
  }, [status])
  const pages = PAGES.filter(p => can(p.id))
  const P = pages.find(p => p.id === page) || pages[0]
  const ready = status?.status === 'ready'
  const Page = P?.el
  const side = { page: P?.id, go, status, reload: load, onHelp: () => setHelp(true), pages, onLogout }
  return (
    <div className="min-h-screen lg:pl-[264px]">
      <aside className="hidden lg:block fixed left-0 top-0 h-screen w-[264px] z-30">
        <Sidebar {...side} />
      </aside>
      <AnimatePresence>
        {menu && (
          <motion.aside initial={{ x: -300 }} animate={{ x: 0 }} exit={{ x: -300 }} transition={{ duration: 0.22, ease }}
            className="lg:hidden fixed left-0 top-0 h-screen w-[264px] z-40">
            <Sidebar {...side} onClose={() => setMenu(false)} />
          </motion.aside>
        )}
      </AnimatePresence>
      <div className="lg:hidden sticky top-0 z-20 flex items-center justify-between bg-yellow border-b-[3px] border-ink px-4 py-3">
        <img src="/logo-pink.png" alt="PouchWale" className="h-8" />
        <button onClick={() => setMenu(true)} className="pw-btn pw-btn-outline pw-btn-sm !px-2" aria-label="Open menu"><Menu size={18} /></button>
      </div>
      <main>
        <motion.div key={ready ? `${P?.id}-${status.loaded_at}` : 'wait'} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.22, ease }}>
          {!P ? <NoPages /> : ready || P.id === 'users' ? <Page status={status} go={go} /> : status ? <Waiting status={status} /> : null}
        </motion.div>
      </main>
      <Glossary open={help} onClose={() => setHelp(false)} />
    </div>
  )
}
