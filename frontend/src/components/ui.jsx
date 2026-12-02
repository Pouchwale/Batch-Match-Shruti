import { AnimatePresence, motion } from 'framer-motion'
import { AlertTriangle, ChevronDown, Info, Lightbulb, Loader2, X } from 'lucide-react'
import { useEffect, useState } from 'react'

export const ease = [0.2, 0.8, 0.2, 1]
export const bounce = [0.34, 1.56, 0.64, 1]

const BAND = {
  pink: 'bg-pink text-white', blue: 'bg-blue text-white', orange: 'bg-orange text-white', yellow: 'bg-yellow text-ink',
}
const ZIG = { pink: 'text-pink', blue: 'text-blue', orange: 'text-orange', yellow: 'text-yellow' }

/** Full-bleed colour band with the page title; the band wipes in from the left. */
export function PageHeader({ eyebrow, title, sub, color = 'pink', right }) {
  return (
    <header className="relative">
      <motion.div
        initial={{ clipPath: 'inset(0 100% 0 0)' }} animate={{ clipPath: 'inset(0 0% 0 0)' }}
        transition={{ duration: 0.36, ease }}
        className={`${BAND[color]} px-6 md:px-10 pt-8 pb-7`}>
        <div className="flex flex-wrap items-end justify-between gap-6">
          <div className="max-w-4xl">
            {eyebrow && <div className={`pw-eyebrow mb-3 ${color === 'yellow' ? 'text-ink' : 'text-white'}`}>{eyebrow}</div>}
            <motion.h1 initial={{ y: 14, opacity: 0 }} animate={{ y: 0, opacity: 1 }} transition={{ delay: 0.12, duration: 0.36, ease: bounce }}
              className="pw-display text-[40px] md:text-[56px]">{title}</motion.h1>
            {sub && <p className={`mt-4 max-w-3xl text-[17px] font-bold leading-snug ${color === 'yellow' ? 'text-ink' : 'text-white'}`}>{sub}</p>}
          </div>
          {right}
        </div>
      </motion.div>
      <div className={`pw-zigzag ${ZIG[color]} rotate-180`} />
    </header>
  )
}

export function Card({ children, className = '', as: As = 'div', ...p }) {
  return <As className={`pw-card ${className}`} {...p}>{children}</As>
}

export function SectionTitle({ children, sub, right, className = '' }) {
  return (
    <div className={`flex flex-wrap items-end justify-between gap-3 mb-4 ${className}`}>
      <div>
        <h2 className="pw-display text-[26px] md:text-[30px]">{children}</h2>
        {sub && <p className="mt-2 text-[14px] text-fg2 font-semibold max-w-4xl leading-relaxed">{sub}</p>}
      </div>
      {right}
    </div>
  )
}

const ACC = { pink: 'bg-pink', blue: 'bg-blue', orange: 'bg-orange', yellow: 'bg-yellow' }

/** KPI tile: label, big value, small note. accent = colour of the marker dot. */
export function Stat({ label, value, note, accent = 'pink', i = 0, big, small }) {
  return (
    <motion.div initial={{ y: 16, opacity: 0 }} animate={{ y: 0, opacity: 1 }}
      transition={{ delay: 0.05 * i, duration: 0.36, ease: bounce }}
      className="pw-card p-4 flex flex-col gap-2 min-w-0">
      <div className="flex items-center gap-2 pw-micro text-fg2">
        <span className={`h-2.5 w-2.5 rounded-full border-2 border-ink ${ACC[accent]}`} />
        <span className="truncate" title={label}>{label}</span>
      </div>
      <div className={`font-display font-black tnum ${small ? 'text-[19px] leading-tight' : `leading-none truncate ${big ? 'text-[40px]' : 'text-[28px]'}`}`} title={String(value)}>{value}</div>
      {note && <div className="text-[13px] font-semibold text-fg2 leading-snug">{note}</div>}
    </motion.div>
  )
}

/** Segmented control (pill tabs). */
export function Segmented({ options, value, onChange, size = 'md' }) {
  return (
    <div className="inline-flex flex-wrap gap-1 p-1 rounded-full border-2 border-ink bg-white shadow-sm">
      {options.map(o => {
        const v = typeof o === 'string' ? o : o.value
        const l = typeof o === 'string' ? o : o.label
        const on = v === value
        return (
          <button key={v} onClick={() => onChange(v)}
            className={`relative rounded-full font-extrabold uppercase tracking-caps transition-colors duration-fast
              ${size === 'sm' ? 'text-[11px] px-3 py-1.5' : 'text-[12px] px-4 py-2'} ${on ? 'text-white' : 'text-ink hover:bg-yellow-tint'}`}>
            {on && <motion.span layoutId={`seg-${options.map(x => (typeof x === 'string' ? x : x.value)).join('|')}`}
              className="absolute inset-0 rounded-full bg-ink" transition={{ duration: 0.22, ease }} />}
            <span className="relative">{l}</span>
          </button>
        )
      })}
    </div>
  )
}

export function Toggle({ checked, onChange, label, help, disabled }) {
  return (
    <label className={`flex items-start gap-3 ${disabled ? 'opacity-60' : 'cursor-pointer'}`}>
      <button type="button" role="switch" aria-checked={checked} disabled={disabled} onClick={() => onChange(!checked)}
        className={`mt-0.5 relative h-7 w-12 shrink-0 rounded-full border-2 border-ink transition-colors duration-base ${checked ? 'bg-pink' : 'bg-white'}`}>
        <motion.span animate={{ x: checked ? 20 : 0 }} transition={{ duration: 0.22, ease: bounce }}
          className="absolute top-[2px] left-[2px] h-5 w-5 rounded-full border-2 border-ink bg-white" />
      </button>
      <span>
        <span className="block text-[14px] font-extrabold">{label}</span>
        {help && <span className="block text-[12.5px] text-fg2 font-semibold leading-snug mt-0.5">{help}</span>}
      </span>
    </label>
  )
}

export function Note({ children, tone = 'info', className = '' }) {
  const t = { info: 'bg-yellow-tint', warn: 'bg-orange-tint', error: 'bg-pink-tint', ok: 'bg-blue-tint' }[tone]
  const Icon = tone === 'info' || tone === 'ok' ? Info : AlertTriangle
  return (
    <div className={`flex gap-3 rounded-md border-2 border-ink ${t} px-4 py-3 text-[14px] font-semibold leading-relaxed ${className}`}>
      <Icon size={18} strokeWidth={2.4} className="mt-0.5 shrink-0" />
      <div className="min-w-0">{children}</div>
    </div>
  )
}

export function Loading({ label = 'Loading', className = '' }) {
  return (
    <div className={`flex items-center gap-3 py-10 justify-center text-[14px] font-extrabold uppercase tracking-caps ${className}`}>
      <Loader2 size={20} strokeWidth={2.6} className="animate-spin text-pink" /> {label}
    </div>
  )
}

export function ErrorBox({ error }) {
  if (!error) return null
  return <Note tone="error">{String(error.message || error)}</Note>
}

export function Chip({ children, color = 'white', className = '' }) {
  const c = { white: 'bg-white text-ink', yellow: 'bg-yellow text-ink', pink: 'bg-pink text-white', blue: 'bg-blue text-white',
    orange: 'bg-orange text-white', ink: 'bg-ink text-white', pinkTint: 'bg-pink-tint text-ink', blueTint: 'bg-blue-tint text-ink',
    yellowTint: 'bg-yellow-tint text-ink', orangeTint: 'bg-orange-tint text-ink' }[color]
  return <span className={`pw-chip ${c} ${className}`}>{children}</span>
}

/** Right-hand drawer used for the PO and roll detail views. */
export function Drawer({ open, onClose, title, eyebrow, children, color = 'yellow' }) {
  useEffect(() => {
    if (!open) return
    const k = e => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', k)
    document.body.style.overflow = 'hidden'
    return () => { window.removeEventListener('keydown', k); document.body.style.overflow = '' }
  }, [open, onClose])
  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-50">
          <motion.div className="absolute inset-0 bg-ink/50" onClick={onClose}
            initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.22 }} />
          <motion.aside initial={{ x: '100%' }} animate={{ x: 0 }} exit={{ x: '100%' }} transition={{ duration: 0.36, ease }}
            className="absolute right-0 top-0 h-full w-full xl:w-[86%] bg-white border-l-[3px] border-ink flex flex-col">
            <div className={`${color === 'yellow' ? 'bg-yellow text-ink' : 'bg-blue text-white'} border-b-[3px] border-ink px-6 py-5 flex items-start justify-between gap-4`}>
              <div className="min-w-0">
                {eyebrow && <div className="pw-eyebrow mb-2">{eyebrow}</div>}
                <h2 className="pw-display text-[30px] md:text-[36px] truncate">{title}</h2>
              </div>
              <button onClick={onClose} aria-label="Close" className="pw-btn pw-btn-outline pw-btn-sm !px-2.5"><X size={18} strokeWidth={2.6} /></button>
            </div>
            <div className="flex-1 overflow-y-auto pw-scroll px-6 py-6">{children}</div>
          </motion.aside>
        </div>
      )}
    </AnimatePresence>
  )
}

export function Field({ label, children, className = '' }) {
  return (
    <label className={`block ${className}`}>
      <span className="pw-micro block mb-1.5">{label}</span>
      {children}
    </label>
  )
}

export function Rule({ children, color = 'pink' }) {
  return (
    <li className="flex gap-2.5 text-[14px] font-semibold leading-relaxed">
      <span className={`mt-[9px] h-2 w-2 shrink-0 rounded-full ${ACC[color]}`} />
      <span>{children}</span>
    </li>
  )
}

/** Section that stays closed until the user asks for it — keeps technical detail out of the way. */
export function Collapse({ title, sub, children, defaultOpen = false }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="pw-card overflow-hidden">
      <button onClick={() => setOpen(o => !o)} aria-expanded={open}
        className="w-full flex items-center justify-between gap-4 px-5 py-4 text-left hover:bg-yellow-tint transition-colors duration-fast">
        <span>
          <span className="block pw-display text-[20px]">{title}</span>
          {sub && <span className="block text-[13px] font-semibold text-fg2 mt-1">{sub}</span>}
        </span>
        <span className="flex items-center gap-2 shrink-0 pw-micro">
          {open ? 'Hide' : 'Show'}
          <motion.span animate={{ rotate: open ? 180 : 0 }} transition={{ duration: 0.22, ease }}><ChevronDown size={22} strokeWidth={2.6} /></motion.span>
        </span>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div initial={{ height: 0 }} animate={{ height: 'auto' }} exit={{ height: 0 }} transition={{ duration: 0.28, ease }} className="overflow-hidden">
            <div className="border-t-2 border-ink p-5 space-y-5">{children}</div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}

/** "How to use this page" — short numbered steps at the top of a page. */
export function HowTo({ steps }) {
  return (
    <div className="rounded-md border-2 border-ink bg-yellow-tint px-5 py-4">
      <div className="pw-micro mb-2 flex items-center gap-1.5"><Lightbulb size={14} strokeWidth={2.6} /> How to use this page</div>
      <ol className="space-y-1.5">
        {steps.map((s, i) => (
          <li key={i} className="flex gap-3 text-[14.5px] font-semibold leading-snug">
            <span className="h-6 w-6 shrink-0 rounded-full bg-ink text-white text-[12px] font-extrabold flex items-center justify-center">{i + 1}</span>
            <span className="pt-0.5">{s}</span>
          </li>
        ))}
      </ol>
    </div>
  )
}

export const GLOSSARY = [
  ['Jumbo roll', 'The big, wide roll of film bought from the supplier.'],
  ['Baby roll', 'A narrower roll cut from a jumbo roll. Baby rolls are what go to the printing and lamination machines.'],
  ['Slitting', 'Cutting a jumbo roll along its length into baby rolls.'],
  ['Wastage %', 'Waste kg ÷ total kg × 100. Example: 7 kg waste out of 100 kg = 7%.'],
  ['Layer', 'A pouch is made of films stuck together: the printing layer (outside), the barrier layer (middle) and the sealant layer (inside).'],
  ['B2B width', 'The width of the job as written in the ERP. The printing layer needs this width, rounded up to the next 10 mm.'],
  ['Inside B2B width', 'The inner width of the job in the ERP. Barrier and sealant layers need this rounded up to the next 10 mm, plus 10 mm. Taken from the live SAP file; if SAP has none, from earlier orders of the same item, else B2B − 18 mm.'],
  ['Extra width', 'When a roll issued to an order is wider than the layer needs. The extra film is paid for and then trimmed away.'],
  ['Production order (PO) / FG order', 'The order to make a finished good (a pouch, label or sleeve).'],
  ['Stock allocation', 'Deciding which roll already in the store goes to which open job, so that little film is cut away.'],
  ['Remnant', 'A piece 200 mm or wider left over after cutting a stock roll. It goes back to the store and can be used again.'],
  ['GRN', 'Goods Received Note — the record of when a jumbo roll arrived from the supplier.'],
]

/** Plain-language word list, opened from the menu. */
export function Glossary({ open, onClose }) {
  return (
    <Drawer open={open} onClose={onClose} eyebrow="Help" title="What the words mean">
      <dl className="max-w-3xl divide-y-2 divide-ink/10">
        {GLOSSARY.map(([t, d]) => (
          <div key={t} className="py-4 grid md:grid-cols-[220px_1fr] gap-1 md:gap-6">
            <dt className="font-extrabold text-[16px]">{t}</dt>
            <dd className="text-[15px] font-semibold text-fg2 leading-relaxed">{d}</dd>
          </div>
        ))}
      </dl>
    </Drawer>
  )
}
