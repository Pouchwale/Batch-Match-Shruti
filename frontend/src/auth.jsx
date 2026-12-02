// Who is logged in, and what they may open and change. App.jsx fills it from /api/auth/me.
import { createContext, useContext } from 'react'

export const AuthContext = createContext({ enabled: false, user: null, modules: [], actions: [] })

export function useMe() {
  const ctx = useContext(AuthContext)
  /** perm: a page id (overview, stock, index …), an action (data_edit, index_settings, stock_plan, stock_approve) or 'users'.
   *  With logins switched off everyone may view and run the plan, but not change data, settings or users. */
  const can = perm => {
    if (!ctx.enabled) return !['data_edit', 'index_settings', 'users'].includes(perm)
    const u = ctx.user
    if (!u) return false
    return u.super || u.modules.includes(perm) || u.actions.includes(perm)
  }
  return { ...ctx, can }
}
