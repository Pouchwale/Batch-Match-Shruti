import { AnimatePresence, motion } from 'framer-motion'
import { Check, Crown, KeyRound, Pencil, Power, Shuffle, Trash2, UserPlus, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Card, Chip, ErrorBox, Field, HowTo, Loading, Note, PageHeader, SectionTitle, Stat, ease } from '../components/ui'
import { send, useApi } from '../lib'

const when = t => (t ? new Date(t * 1000).toLocaleString('en-GB', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : 'never')
const PRESETS = [
  { label: 'View everything', modules: ['overview', 'slitting', 'layer', 'ideal', 'stock', 'report', 'index'], actions: [] },
  { label: 'Planner', modules: ['overview', 'stock', 'report'], actions: ['stock_plan'] },
  { label: 'Plan approver', modules: ['overview', 'stock', 'report'], actions: ['stock_plan', 'stock_approve'] },
  { label: 'Plant (past orders)', modules: ['overview', 'slitting', 'layer', 'ideal', 'report'], actions: [] },
  { label: 'Data editor', modules: ['overview', 'index'], actions: ['data_edit'] },
  { label: 'Everything (no users)', modules: ['overview', 'slitting', 'layer', 'ideal', 'stock', 'report', 'index'], actions: ['stock_plan', 'stock_approve', 'data_edit', 'index_settings'] },
]
const genPw = () => {
  const a = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'
  const r = crypto.getRandomValues(new Uint32Array(12))
  return Array.from(r, x => a[x % a.length]).join('')
}

/** Tick boxes for the pages and actions a user gets. An action switches on its page; a page switched off drops its actions. */
function Access({ cat, modules, actions, set }) {
  const toggleM = id => {
    const on = modules.includes(id)
    set(on ? modules.filter(x => x !== id) : [...modules, id], on ? actions.filter(a => cat.actions.find(x => x.id === a)?.needs !== id) : actions)
  }
  const toggleA = a => {
    const on = actions.includes(a.id)
    set(on || modules.includes(a.needs) ? modules : [...modules, a.needs], on ? actions.filter(x => x !== a.id) : [...actions, a.id])
  }
  const Box = ({ on, onClick, label, help, tone }) => (
    <button type="button" onClick={onClick}
      className={`flex items-start gap-2.5 text-left rounded-md border-2 border-ink px-3 py-2 transition-colors ${on ? tone : 'bg-white hover:bg-yellow-tint'}`}>
      <span className={`mt-0.5 h-5 w-5 shrink-0 rounded-sm border-2 border-ink flex items-center justify-center ${on ? 'bg-ink text-white' : 'bg-white'}`}>{on && <Check size={13} strokeWidth={3.4} />}</span>
      <span><span className="block text-[13.5px] font-extrabold leading-tight">{label}</span><span className="block text-[12px] font-semibold text-fg2 leading-snug">{help}</span></span>
    </button>
  )
  return (
    <div className="space-y-4">
      <div>
        <div className="pw-micro mb-1.5">Quick start</div>
        <div className="flex flex-wrap gap-2">{PRESETS.map(p => (
          <button key={p.label} type="button" className="pw-btn pw-btn-outline pw-btn-sm" onClick={() => set(p.modules, p.actions)}>{p.label}</button>))}
        </div>
      </div>
      <div>
        <div className="pw-micro mb-1.5">Pages they can open</div>
        <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-2">{cat.modules.map(m => (
          <Box key={m.id} on={modules.includes(m.id)} onClick={() => toggleM(m.id)} label={m.label} help={m.help} tone="bg-blue-tint" />))}
        </div>
      </div>
      <div>
        <div className="pw-micro mb-1.5">What they can change</div>
        <div className="grid sm:grid-cols-2 gap-2">{cat.actions.map(a => (
          <Box key={a.id} on={actions.includes(a.id)} onClick={() => toggleA(a)} label={a.label}
            help={`${a.help}. Needs: ${cat.modules.find(m => m.id === a.needs)?.label}.`} tone="bg-pink-tint" />))}
        </div>
      </div>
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

function UserForm({ cat, user, onDone, onClose }) {
  const isNew = !user
  const [username, setUsername] = useState('')
  const [name, setName] = useState(user?.name || '')
  const [pw, setPw] = useState('')
  const [show, setShow] = useState(false)
  const [modules, setModules] = useState(user?.modules || [])
  const [actions, setActions] = useState(user?.actions || [])
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const save = async e => {
    e.preventDefault()
    setBusy(true); setErr(null)
    try {
      const r = isNew
        ? await send('/api/users', 'POST', { username, name, password: pw, modules, actions })
        : await send(`/api/users/${encodeURIComponent(user.username)}`, 'POST', { name, modules, actions, ...(pw ? { password: pw } : {}) })
      onDone(r.users, isNew ? `User “${username.toLowerCase()}” created.${pw ? ' Give them the password you set.' : ''}` : `Saved ${user.username}.${pw ? ' New password set; they were signed out everywhere.' : ''}`)
    } catch (x) { setErr(x) } finally { setBusy(false) }
  }
  return (
    <Modal title={isNew ? 'Create a user' : `Change ${user.username}`} eyebrow="Users & access" onClose={onClose}>
      <form onSubmit={save} className="space-y-5">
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
        <Access cat={cat} modules={modules} actions={actions} set={(m, a) => { setModules(m); setActions(a) }} />
        {err && <ErrorBox error={err} />}
        <div className="flex flex-wrap items-center gap-3 border-t-2 border-ink/10 pt-4">
          <span className="text-[13px] font-bold text-fg2">{modules.length} page{modules.length === 1 ? '' : 's'} · {actions.length} action{actions.length === 1 ? '' : 's'}</span>
          <span className="ml-auto" />
          <button type="button" className="pw-btn pw-btn-outline pw-btn-sm" onClick={onClose}>Cancel</button>
          <button className="pw-btn pw-btn-pink pw-btn-sm" disabled={busy || !modules.length || (isNew && (!username || pw.length < 8)) || (!!pw && pw.length < 8)}>
            {isNew ? <UserPlus size={14} strokeWidth={2.6} /> : <Check size={14} strokeWidth={2.6} />} {busy ? 'Saving…' : isNew ? 'Create user' : 'Save'}
          </button>
        </div>
      </form>
    </Modal>
  )
}

/** Users & access — only the super admin sees this page. */
export default function Users() {
  const { data, error, loading } = useApi('/api/users')
  const [users, setUsers] = useState(null)
  const [form, setForm] = useState(null)      // 'new' or a user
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
    if (!window.confirm(`Remove ${u.username}? They can no longer sign in. (To pause them instead, use “Switch off”.)`)) return
    setErr(null); setMsg(null)
    try { const r = await send(`/api/users/${encodeURIComponent(u.username)}`, 'DELETE'); setUsers(r.users); setMsg(`${u.username} removed.`) } catch (x) { setErr(x) }
  }
  const others = users.filter(u => !u.super)
  return (
    <>
      <PageHeader color="pink" eyebrow="Admin" title="Users & access"
        sub="Create users and choose which pages each one can open and what they can change. Only you, the super admin, can see this page."
        right={<button className="pw-btn pw-btn-yellow" onClick={() => setForm('new')}><UserPlus size={16} strokeWidth={2.6} /> Create a user</button>} />
      <div className="px-6 md:px-10 py-8 space-y-8">
        <HowTo steps={[
          'Press “Create a user”, give a user name and a password, and tick the pages they may open and what they may change.',
          'Tell them their user name and password. They sign in on the same address; the menu shows only their pages.',
          'Change access, reset a password, switch someone off or remove them below. Changes apply straight away.',
        ]} />
        <div className="grid sm:grid-cols-3 gap-4">
          <Stat i={0} accent="pink" label="Users" value={others.length} note="plus you, the super admin" />
          <Stat i={1} accent="blue" label="Active" value={others.filter(u => u.active).length} note="can sign in" />
          <Stat i={2} accent="orange" label="Switched off" value={others.filter(u => !u.active).length} note="cannot sign in" />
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
                    {u.super ? <Chip color="yellow">Super admin · everything</Chip> : u.active ? <Chip color="blueTint">Active</Chip> : <Chip color="white">Switched off</Chip>}
                  </div>
                  {u.super ? (
                    <div className="text-[13px] font-semibold text-fg2">All pages, every action, and managing users. The password is set in the <code>.env</code> file (SUPERADMIN_PASSWORD).</div>
                  ) : (
                    <>
                      <div className="flex flex-wrap gap-1.5">{u.modules.map(m => <Chip key={m} color="blueTint">{label(cat.modules, m)}</Chip>)}</div>
                      {!!u.actions.length && <div className="flex flex-wrap gap-1.5">{u.actions.map(a => <Chip key={a} color="pinkTint">{label(cat.actions, a)}</Chip>)}</div>}
                    </>
                  )}
                  <div className="text-[12px] font-bold text-fg2">Last sign-in: {when(u.last_login)}{u.created_by ? ` · created by ${u.created_by} ${when(u.created_at)}` : ''}</div>
                </div>
                {!u.super && (
                  <div className="flex flex-wrap gap-2">
                    <button className="pw-btn pw-btn-outline pw-btn-sm" onClick={() => setForm(u)}><Pencil size={14} strokeWidth={2.6} /> Access</button>
                    <button className="pw-btn pw-btn-outline pw-btn-sm" onClick={() => setForm(u)} title="Set a new password in the form"><KeyRound size={14} strokeWidth={2.6} /> Password</button>
                    <button className="pw-btn pw-btn-outline pw-btn-sm" onClick={() => act(u, { active: !u.active }, u.active ? `${u.username} switched off and signed out.` : `${u.username} can sign in again.`)}>
                      <Power size={14} strokeWidth={2.6} /> {u.active ? 'Switch off' : 'Switch on'}</button>
                    <button className="pw-btn pw-btn-outline pw-btn-sm" onClick={() => remove(u)}><Trash2 size={14} strokeWidth={2.6} /> Remove</button>
                  </div>
                )}
              </div>
            ))}
            {!others.length && <div className="px-4 py-5 text-[14px] font-semibold text-fg2">No users yet. Press “Create a user”.</div>}
          </Card>
        </div>
      </div>
      <AnimatePresence>
        {form && <UserForm cat={cat} user={form === 'new' ? null : form} onClose={() => setForm(null)}
          onDone={(list, text) => { setUsers(list); setMsg(text); setForm(null) }} />}
      </AnimatePresence>
    </>
  )
}
