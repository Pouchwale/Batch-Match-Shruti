import { AnimatePresence, motion } from 'framer-motion'
import { Check, Crown, KeyRound, Pencil, Power, Search, Shuffle, Trash2, UserPlus, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useMe } from '../auth'
import { Card, Chip, ErrorBox, Field, HowTo, Loading, Note, PageHeader, SectionTitle, Stat, ease } from '../components/ui'
import { send, useApi } from '../lib'

const when = t => (t ? new Date(t * 1000).toLocaleString('en-GB', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : 'never')
const ALL = ['overview', 'slitting', 'layer', 'ideal', 'stock', 'report', 'index']
const PRESETS = [
  { label: 'View everything', modules: ALL, actions: [] },
  { label: 'Planner', modules: ['overview', 'stock', 'report'], actions: ['stock_plan'] },
  { label: 'Plan approver', modules: ['overview', 'stock', 'report'], actions: ['stock_plan', 'stock_approve'] },
  { label: 'Plant (past orders)', modules: ['overview', 'slitting', 'layer', 'ideal', 'report'], actions: [] },
  { label: 'Data editor', modules: ['overview', 'index'], actions: ['data_edit'] },
  { label: 'Everything (no users)', modules: ALL, actions: ['stock_plan', 'stock_approve', 'data_edit', 'index_settings'] },
]
const genPw = () => {
  const a = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'
  return Array.from(crypto.getRandomValues(new Uint32Array(12)), x => a[x % a.length]).join('')
}

function Tick({ on, onClick, label, help, tone, disabled }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled}
      className={`flex items-start gap-2.5 text-left rounded-md border-2 border-ink px-3 py-2 transition-colors disabled:opacity-50 ${on ? tone : 'bg-white hover:bg-yellow-tint'}`}>
      <span className={`mt-0.5 h-5 w-5 shrink-0 rounded-sm border-2 border-ink flex items-center justify-center ${on ? 'bg-ink text-white' : 'bg-white'}`}>{on && <Check size={13} strokeWidth={3.4} />}</span>
      <span><span className="block text-[13.5px] font-extrabold leading-tight">{label}</span><span className="block text-[12px] font-semibold text-fg2 leading-snug">{help}</span></span>
    </button>
  )
}

/** Super admin switch, then tick boxes for pages and actions. An action switches on its page; a page switched off drops its actions. */
function Access({ cat, modules, actions, set, sup, setSup, self }) {
  const toggleM = id => {
    const on = modules.includes(id)
    set(on ? modules.filter(x => x !== id) : [...modules, id], on ? actions.filter(a => cat.actions.find(x => x.id === a)?.needs !== id) : actions)
  }
  const toggleA = a => {
    const on = actions.includes(a.id)
    set(on || modules.includes(a.needs) ? modules : [...modules, a.needs], on ? actions.filter(x => x !== a.id) : [...actions, a.id])
  }
  return (
    <div className="space-y-4">
      <Tick on={sup} onClick={() => setSup(!sup)} disabled={self} tone="bg-yellow" label="Super admin"
        help={self ? 'This is you: you cannot take away your own super admin rights.' : 'Every page and every action, and can add, change and remove users.'} />
      {!sup && (
        <>
          <div>
            <div className="pw-micro mb-1.5">Quick start</div>
            <div className="flex flex-wrap gap-2">{PRESETS.map(p => (
              <button key={p.label} type="button" className="pw-btn pw-btn-outline pw-btn-sm" onClick={() => set(p.modules, p.actions)}>{p.label}</button>))}
            </div>
          </div>
          <div>
            <div className="pw-micro mb-1.5">Pages they can open</div>
            <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-2">{cat.modules.map(m => (
              <Tick key={m.id} on={modules.includes(m.id)} onClick={() => toggleM(m.id)} label={m.label} help={m.help} tone="bg-blue-tint" />))}
            </div>
          </div>
          <div>
            <div className="pw-micro mb-1.5">What they can change</div>
            <div className="grid sm:grid-cols-2 gap-2">{cat.actions.map(a => (
              <Tick key={a.id} on={actions.includes(a.id)} onClick={() => toggleA(a)} label={a.label}
                help={`${a.help}. Needs: ${cat.modules.find(m => m.id === a.needs)?.label}.`} tone="bg-pink-tint" />))}
            </div>
          </div>
        </>
      )}
    </div>
  )
}

function Modal({ title, eyebrow, onClose, children }) {
  useEffect(() => { const k = e => e.key === 'Escape' && onClose(); window.addEventListener('keydown', k); return () => window.removeEventListener('keydown', k) }, [onClose])
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <motion.div className="absolute inset-0 bg-ink/50" onClick={onClose} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.18 }} />
      <motion.div initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 16 }} transition={{ duration: 0.24, ease }}
        className="relative w-full max-w-[920px] max-h-[90vh] flex flex-col bg-white border-[3px] border-ink rounded-lg shadow-[6px_6px_0_0_#111]">
        <div className="flex items-start justify-between gap-4 border-b-[3px] border-ink bg-yellow px-5 py-4 rounded-t-md">
          <div>{eyebrow && <div className="pw-eyebrow mb-1">{eyebrow}</div>}<h3 className="pw-display text-[26px]">{title}</h3></div>
          <button onClick={onClose} aria-label="Close" className="pw-btn pw-btn-outline pw-btn-sm !px-2.5"><X size={18} strokeWidth={2.6} /></button>
        </div>
        <div className="overflow-y-auto pw-scroll px-5 py-5">{children}</div>
      </motion.div>
    </div>
  )
}

/** Pick a GP3 Home employee to add. */
function Gp3Picker({ pick, setPick }) {
  const { data, error, loading } = useApi('/api/users/gp3')
  const [q, setQ] = useState('')
  const list = useMemo(() => {
    const s = q.trim().toLowerCase()
    const all = data?.employees || []
    return (s ? all.filter(e => `${e.fullName} ${e.username} ${e.department} ${e.designation} ${e.employeeCode}`.toLowerCase().includes(s)) : all).slice(0, 60)
  }, [data, q])
  if (error) return <ErrorBox error={error} />
  if (loading) return <Loading label="Reading GP3 Home" />
  return (
    <div className="space-y-2">
      <div className="relative">
        <Search size={15} strokeWidth={2.6} className="absolute left-3 top-1/2 -translate-y-1/2" />
        <input className="pw-field !py-1.5 !pl-8" autoFocus placeholder={`Search ${data.employees.length} GP3 Home employees by name, user name or department`} value={q} onChange={e => setQ(e.target.value)} />
      </div>
      <div className="max-h-[260px] overflow-y-auto pw-scroll rounded-md border-2 border-ink divide-y divide-ink/10">
        {list.map(e => (
          <button key={e.id} type="button" disabled={e.added} onClick={() => setPick(e)}
            className={`w-full flex flex-wrap items-center gap-x-3 gap-y-0.5 px-3 py-2 text-left ${pick?.id === e.id ? 'bg-pink-tint' : 'hover:bg-yellow-tint'} disabled:opacity-50`}>
            <span className="text-[14px] font-extrabold">{e.fullName}</span>
            <span className="text-[12.5px] font-bold text-fg2">@{e.username}</span>
            <span className="text-[12.5px] font-semibold text-fg2">{e.department} · {e.designation} · {e.employeeCode}</span>
            {e.added && <Chip color="white">already added</Chip>}
          </button>
        ))}
        {!list.length && <div className="px-3 py-3 text-[13px] font-semibold text-fg2">Nobody matches.</div>}
      </div>
    </div>
  )
}

function UserForm({ cat, user, mode, me, onDone, onClose }) {
  const isNew = !user
  const gp3 = isNew ? mode === 'gp3' : user.source === 'gp3'
  const [pick, setPick] = useState(null)
  const [username, setUsername] = useState('')
  const [name, setName] = useState(user?.name || '')
  const [pw, setPw] = useState('')
  const [show, setShow] = useState(false)
  const [sup, setSup] = useState(!!user?.super)
  const [modules, setModules] = useState(user?.modules?.length ? user.modules : isNew ? ALL : [])
  const [actions, setActions] = useState(user?.actions || [])
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const access = { modules: sup ? [] : modules, actions: sup ? [] : actions, super: sup }
  const save = async e => {
    e.preventDefault()
    setBusy(true); setErr(null)
    try {
      const r = !isNew ? await send(`/api/users/${encodeURIComponent(user.username)}`, 'POST', { ...access, ...(gp3 ? {} : { name }), ...(pw ? { password: pw } : {}) })
        : gp3 ? await send('/api/users', 'POST', { source: 'gp3', username: pick.username, ...access })
          : await send('/api/users', 'POST', { username, name, password: pw, ...access })
      const who = isNew ? (gp3 ? pick.fullName : username.toLowerCase()) : user.name
      onDone(r.users, isNew ? (gp3 ? `${who} added. They sign in with their GP3 Home user name (${pick.username}) and password.` : `User “${who}” created. Give them the password you set.`)
        : `Saved ${who}.${pw ? ' New password set; they were signed out everywhere.' : ''}`)
    } catch (x) { setErr(x) } finally { setBusy(false) }
  }
  const ok = (sup || modules.length) && (isNew ? (gp3 ? !!pick : username && pw.length >= 8) : (!pw || pw.length >= 8))
  return (
    <Modal title={isNew ? (gp3 ? 'Add from GP3 Home' : 'Create a local user') : `Change ${user.name}`} eyebrow="Users & access" onClose={onClose}>
      <form onSubmit={save} className="space-y-5">
        {isNew && gp3 && <Gp3Picker pick={pick} setPick={setPick} />}
        {!isNew && gp3 && (
          <Note tone="info"><b>{user.name}</b> (@{user.username}{user.department ? `, ${user.department} · ${user.designation}` : ''}) signs in with their <b>GP3 Home</b> user name and password. Their password is managed in GP3 Home, not here.</Note>
        )}
        {!gp3 && (
          <div className="grid md:grid-cols-3 gap-4">
            {isNew && <Field label="User name (to sign in)"><input className="pw-field !py-1.5" value={username} onChange={e => setUsername(e.target.value.replace(/\s/g, ''))} autoCapitalize="none" placeholder="e.g. rahul.p" /></Field>}
            <Field label="Full name"><input className="pw-field !py-1.5" value={name} onChange={e => setName(e.target.value)} placeholder="e.g. Rahul Patel" /></Field>
            <Field label={isNew ? 'Password (8+ characters)' : 'New password (leave empty to keep)'}>
              <div className="flex gap-2">
                <input className="pw-field !py-1.5" type={show ? 'text' : 'password'} value={pw} onChange={e => setPw(e.target.value)} autoComplete="new-password" />
                <button type="button" className="pw-btn pw-btn-outline pw-btn-sm !px-2" title="Make a random password" onClick={() => { setPw(genPw()); setShow(true) }}><Shuffle size={14} strokeWidth={2.6} /></button>
              </div>
            </Field>
          </div>
        )}
        {(!isNew || !gp3 || pick) && (
          <>
            {isNew && gp3 && <div className="text-[14px] font-extrabold">Access for {pick.fullName}</div>}
            <Access cat={cat} modules={modules} actions={actions} set={(m, a) => { setModules(m); setActions(a) }} sup={sup} setSup={setSup} self={user?.username === me} />
          </>
        )}
        {err && <ErrorBox error={err} />}
        <div className="flex flex-wrap items-center gap-3 border-t-2 border-ink/10 pt-4">
          <span className="text-[13px] font-bold text-fg2">{sup ? 'Super admin: everything' : `${modules.length} page${modules.length === 1 ? '' : 's'} · ${actions.length} action${actions.length === 1 ? '' : 's'}`}</span>
          <span className="ml-auto" />
          <button type="button" className="pw-btn pw-btn-outline pw-btn-sm" onClick={onClose}>Cancel</button>
          <button className="pw-btn pw-btn-pink pw-btn-sm" disabled={busy || !ok}>
            {isNew ? <UserPlus size={14} strokeWidth={2.6} /> : <Check size={14} strokeWidth={2.6} />} {busy ? 'Saving…' : isNew ? 'Add user' : 'Save'}
          </button>
        </div>
      </form>
    </Modal>
  )
}

/** Users & access — only super admins see this page. */
export default function Users() {
  const { user: meUser } = useMe()
  const me = meUser?.username
  const { data, error, loading } = useApi('/api/users')
  const [users, setUsers] = useState(null)
  const [form, setForm] = useState(null)      // {mode: 'gp3' | 'local'} or {user}
  const [msg, setMsg] = useState(null)
  const [err, setErr] = useState(null)
  useEffect(() => { if (data) setUsers(data.users) }, [data])
  const head = <PageHeader color="pink" eyebrow="Admin" title="Users & access" />
  if (loading && !users) return <>{head}<div className="p-10"><Loading /></div></>
  if (error) return <>{head}<div className="p-10"><ErrorBox error={error} /></div></>
  if (!users) return null
  const cat = { modules: data.modules, actions: data.actions }
  const label = (list, id) => list.find(x => x.id === id)?.label || id
  const act = async (u, body, text) => {
    setErr(null); setMsg(null)
    try { const r = await send(`/api/users/${encodeURIComponent(u.username)}`, 'POST', body); setUsers(r.users); setMsg(text) } catch (x) { setErr(x) }
  }
  const remove = async u => {
    if (!window.confirm(`Remove ${u.name}? They can no longer sign in here. (To pause them instead, use “Switch off”.)`)) return
    setErr(null); setMsg(null)
    try { const r = await send(`/api/users/${encodeURIComponent(u.username)}`, 'DELETE'); setUsers(r.users); setMsg(`${u.name} removed.`) } catch (x) { setErr(x) }
  }
  const people = users.filter(u => !u.env)
  return (
    <>
      <PageHeader color="pink" eyebrow="Admin" title="Users & access"
        sub="Add people from GP3 Home and choose which pages each one can open and what they can change. Only super admins see this page."
        right={<div className="flex flex-wrap gap-2">
          {data.gp3 && <button className="pw-btn pw-btn-yellow" onClick={() => setForm({ mode: 'gp3' })}><UserPlus size={16} strokeWidth={2.6} /> Add from GP3 Home</button>}
          <button className="pw-btn pw-btn-outline bg-white" onClick={() => setForm({ mode: 'local' })}><UserPlus size={16} strokeWidth={2.6} /> Local user</button>
        </div>} />
      <div className="px-6 md:px-10 py-8 space-y-8">
        <HowTo steps={[
          'Press “Add from GP3 Home”, find the person, and tick the pages they may open and what they may change (or make them super admin).',
          'They sign in here with their usual GP3 Home user name and password. Only people added here get in.',
          'Change access, switch someone off or remove them below. Changes apply straight away.',
        ]} />
        {!data.gp3 && <Note tone="warn">GP3 Home is not connected (MASTER_URL, MASTER_API_KEY, MASTER_APP_CODE in .env), so only local users can be made.</Note>}
        <div className="grid sm:grid-cols-3 gap-4">
          <Stat i={0} accent="pink" label="People" value={people.length} note={`${people.filter(u => u.super).length} super admin`} />
          <Stat i={1} accent="blue" label="Active" value={people.filter(u => u.active).length} note="can sign in" />
          <Stat i={2} accent="orange" label="Switched off" value={people.filter(u => !u.active).length} note="cannot sign in" />
        </div>
        {msg && <Note tone="ok">{msg}</Note>}
        {err && <ErrorBox error={err} />}
        <div className="space-y-4">
          <SectionTitle sub="Everyone who can sign in.">All users</SectionTitle>
          <Card className="divide-y-2 divide-ink/10">
            {users.map(u => (
              <div key={u.username} className={`px-4 py-4 flex flex-wrap items-start gap-4 ${u.active ? '' : 'bg-ink/5'}`}>
                <div className={`h-11 w-11 shrink-0 rounded-full border-2 border-ink flex items-center justify-center font-extrabold text-[16px] ${u.super ? 'bg-yellow' : u.active ? 'bg-blue-tint' : 'bg-white text-fg2'}`}>
                  {u.super ? <Crown size={18} strokeWidth={2.6} /> : (u.name || u.username).slice(0, 1).toUpperCase()}
                </div>
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[16px] font-extrabold">{u.name}</span>
                    <span className="text-[13px] font-bold text-fg2">@{u.username}</span>
                    {u.username === me && <Chip color="ink">You</Chip>}
                    {u.super && <Chip color="yellow">Super admin · everything</Chip>}
                    {!u.active && <Chip color="white">Switched off</Chip>}
                    <Chip color="white">{u.source === 'gp3' ? 'GP3 Home login' : u.env ? 'Emergency (.env)' : 'Local password'}</Chip>
                  </div>
                  {u.department && <div className="text-[12.5px] font-semibold text-fg2">{u.department} · {u.designation}{u.employee_code ? ` · ${u.employee_code}` : ''}</div>}
                  {u.env ? (
                    <div className="text-[13px] font-semibold text-fg2">Emergency sign-in from the .env file (SUPERADMIN_PASSWORD), for when GP3 Home cannot be reached. Remove that line to switch it off.</div>
                  ) : !u.super && (
                    <>
                      <div className="flex flex-wrap gap-1.5">{u.modules.map(m => <Chip key={m} color="blueTint">{label(cat.modules, m)}</Chip>)}</div>
                      {!!u.actions.length && <div className="flex flex-wrap gap-1.5">{u.actions.map(a => <Chip key={a} color="pinkTint">{label(cat.actions, a)}</Chip>)}</div>}
                    </>
                  )}
                  <div className="text-[12px] font-bold text-fg2">Last sign-in: {when(u.last_login)}{u.created_by ? ` · added by ${u.created_by} ${when(u.created_at)}` : ''}</div>
                </div>
                {!u.env && (
                  <div className="flex flex-wrap gap-2">
                    <button className="pw-btn pw-btn-outline pw-btn-sm" onClick={() => setForm({ user: u })}><Pencil size={14} strokeWidth={2.6} /> Access</button>
                    {u.source !== 'gp3' && <button className="pw-btn pw-btn-outline pw-btn-sm" onClick={() => setForm({ user: u })} title="Set a new password in the form"><KeyRound size={14} strokeWidth={2.6} /> Password</button>}
                    {u.username !== me && <>
                      <button className="pw-btn pw-btn-outline pw-btn-sm" onClick={() => act(u, { active: !u.active }, u.active ? `${u.name} switched off and signed out.` : `${u.name} can sign in again.`)}>
                        <Power size={14} strokeWidth={2.6} /> {u.active ? 'Switch off' : 'Switch on'}</button>
                      <button className="pw-btn pw-btn-outline pw-btn-sm" onClick={() => remove(u)}><Trash2 size={14} strokeWidth={2.6} /> Remove</button>
                    </>}
                  </div>
                )}
              </div>
            ))}
            {!people.length && <div className="px-4 py-5 text-[14px] font-semibold text-fg2">No users yet. Press “Add from GP3 Home”.</div>}
          </Card>
        </div>
      </div>
      <AnimatePresence>
        {form && <UserForm cat={cat} user={form.user || null} mode={form.mode} me={me} onClose={() => setForm(null)}
          onDone={(list, text) => { setUsers(list); setMsg(text); setForm(null) }} />}
      </AnimatePresence>
    </>
  )
}
