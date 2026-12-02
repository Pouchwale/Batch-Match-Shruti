import { motion } from 'framer-motion'
import { LogIn } from 'lucide-react'
import { useState } from 'react'
import { ErrorBox, Field, ease } from '../components/ui'
import { post, session } from '../lib'

/** The sign-in screen, shown when logins are on and nobody is logged in on this browser. */
export default function Login({ onIn, expired }) {
  const [u, setU] = useState('')
  const [p, setP] = useState('')
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const go = async e => {
    e.preventDefault()
    setBusy(true); setErr(null)
    try {
      const r = await post('/api/auth/login', { username: u, password: p })
      session.set(r.token)
      onIn(r.user)
    } catch (x) { setErr(x) } finally { setBusy(false) }
  }
  return (
    <div className="min-h-screen bg-yellow flex items-center justify-center p-4">
      <motion.form onSubmit={go} initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3, ease }}
        className="w-full max-w-[420px] bg-white border-[3px] border-ink rounded-lg shadow-[6px_6px_0_0_#111] overflow-hidden">
        <div className="bg-blue border-b-[3px] border-ink px-6 py-6">
          <img src="/logo-pink.png" alt="PouchWale" className="h-9 mb-3" />
          <h1 className="pw-display text-[34px] text-white leading-none">BATCH-MATCH</h1>
          <div className="text-[14px] font-semibold text-white/90 mt-2">Sign in with your GP3 Home user name and password</div>
        </div>
        <div className="px-6 py-6 space-y-4">
          {expired && !err && <div className="text-[13.5px] font-bold text-fg2">You were signed out. Please sign in again.</div>}
          <Field label="GP3 Home user name">
            <input className="pw-field" value={u} onChange={e => setU(e.target.value)} autoComplete="username" autoFocus autoCapitalize="none" />
          </Field>
          <Field label="Password">
            <input className="pw-field" type="password" value={p} onChange={e => setP(e.target.value)} autoComplete="current-password" />
          </Field>
          {err && <ErrorBox error={err} />}
          <button className="pw-btn pw-btn-pink w-full justify-center" disabled={busy || !u || !p}>
            <LogIn size={16} strokeWidth={2.6} /> {busy ? 'Signing in…' : 'Sign in'}
          </button>
          <div className="text-[12.5px] font-semibold text-fg2">No access yet? Ask the super admin to add you.</div>
        </div>
      </motion.form>
    </div>
  )
}
