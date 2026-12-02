import { AnimatePresence, motion } from 'framer-motion'
import { AlertTriangle, ArrowRight, CheckCircle2, ChevronDown, CircleSlash, Factory, Info, Layers, Package, Ruler, Scale, Search, ShoppingCart } from 'lucide-react'
import { useMemo, useState } from 'react'
import { date, int, kg, mm, useApi } from '../lib'
import { Chip, ErrorBox, Loading, ease } from './ui'

const STATE = {
  'Ready from stock': { chip: 'yellow', bar: 'bg-blue', icon: CheckCircle2, label: 'Ready from stock' },
  'Partly from stock': { chip: 'orangeTint', bar: 'bg-orange', icon: AlertTriangle, label: 'Partly from stock' },
  'Nothing in stock': { chip: 'pinkTint', bar: 'bg-pink', icon: CircleSlash, label: 'Nothing in stock' },
}
const LAYER_BG = { Printing: 'bg-blue text-white', Barrier: 'bg-orange text-white', Sealant: 'bg-pink text-white' }
const layerBg = n => LAYER_BG[String(n).split(' + ')[0]] || 'bg-ink text-white'
const shortName = s => String(s || '').replace(/\s*\(.*?\)\s*/g, ' ').trim()
const isNum = v => typeof v === 'number' && Number.isFinite(v)
const metres = v => (isNum(v) ? `${int(v)} m` : '— m')

/** Job by job: for each open job, the film every layer needs, the width and kg worked out by the rules, and the stock roll
 *  it gets. One card per job; click a card to open the layer-by-layer steps. */
export default function JobCards({ stamp }) {
  const { data, error, loading } = useApi(`/api/p2/jobs?_=${stamp}`)
  const [q, setQ] = useState('')
  const [f, setF] = useState('All')
  const [open, setOpen] = useState(null)
  const [n, setN] = useState(12)
  const list = useMemo(() => {
    if (!data) return []
    const s = q.trim().toLowerCase()
    return data.jobs.filter(j => (f === 'All' || j.state === f) &&
      (!s || [j.job_no, j.fg_name, j.customer, j.fg_code, ...j.layers.map(l => l.material)].some(x => String(x || '').toLowerCase().includes(s))))
  }, [data, q, f])
  if (loading && !data) return <Loading />
  if (error) return <ErrorBox error={error} />
  const c = data.counts
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative">
          <Search size={15} strokeWidth={2.6} className="absolute left-3 top-1/2 -translate-y-1/2" />
          <input value={q} onChange={e => { setQ(e.target.value); setN(12) }} placeholder="Search PO, job, customer or film" className="pw-field !py-2 !pl-8 w-72" />
        </div>
        {[['All', data.jobs.length], ...Object.keys(STATE).map(k => [k, c[k] || 0])].map(([k, v]) => (
          <button key={k} onClick={() => { setF(k); setN(12) }}
            className={`pw-chip transition-colors duration-fast ${f === k ? 'bg-ink text-white' : 'bg-white text-ink hover:bg-yellow-tint'}`}>
            {k} · {v}
          </button>
        ))}
      </div>
      <div className="space-y-3">
        {list.slice(0, n).map((j, i) => <JobCard key={j.job_no} j={j} i={i} open={open === j.job_no} toggle={() => setOpen(o => (o === j.job_no ? null : j.job_no))} />)}
        {list.length === 0 && <div className="pw-card p-6 text-center font-bold text-fg2">No job matches.</div>}
      </div>
      {list.length > n && (
        <div className="flex justify-center">
          <button className="pw-btn pw-btn-outline" onClick={() => setN(x => x + 12)}>Show more jobs ({list.length - n} left)</button>
        </div>
      )}
    </div>
  )
}

function JobCard({ j, i, open, toggle }) {
  const st = STATE[j.state]
  const share = j.required_kg ? Math.min(1, j.covered_kg / j.required_kg) : 0
  const Icon = st.icon
  return (
    <motion.div initial={{ y: 12, opacity: 0 }} animate={{ y: 0, opacity: 1 }} transition={{ delay: Math.min(i, 10) * 0.03, duration: 0.3, ease }}
      className={`pw-card overflow-hidden ${open ? '!shadow-pop' : ''}`}>
      <button onClick={toggle} className="w-full text-left px-5 py-4 hover:bg-yellow-tint/60 transition-colors duration-fast">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <div className="w-[92px] shrink-0">
            <div className="pw-micro text-fg2">Due</div>
            <div className="font-extrabold text-[14px] tnum">{date(j.due)}</div>
          </div>
          <div className="min-w-0 flex-1 basis-[300px]">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="font-display font-black text-[20px] leading-none">PO {j.job_no}</span>
              <Chip color={st.chip}><Icon size={12} strokeWidth={3} /> {st.label}</Chip>
            </div>
            <div className="text-[14px] font-bold mt-1 truncate" title={j.fg_name}>{j.fg_name}</div>
            <div className="text-[12.5px] font-semibold text-fg2 truncate">{j.customer}</div>
          </div>
          <div className="flex gap-1.5 flex-wrap basis-[220px]">
            {(j.skipped || []).filter(s => s.material && /already used/i.test(s.reason)).map(s => (
              <span key={`u${s.layer_no}`} title={`${s.layer_name}: ${s.material} — already used (${s.stage})`}
                className="rounded-full border-2 border-dashed border-ink px-2 py-0.5 text-[11px] font-extrabold bg-white text-fg2">
                L{s.layer_no} {s.layer_name} · used
              </span>
            ))}
            {j.layers.map(l => (
              <span key={l.layer_no} title={`${l.layer_name}: ${l.material}`}
                className={`rounded-full border-2 border-ink px-2 py-0.5 text-[11px] font-extrabold ${l.state === 'Covered' ? layerBg(l.layer_name) : 'bg-white text-ink border-dashed'}`}>
                L{l.covers} {l.layer_name}
              </span>
            ))}
          </div>
          <div className="w-[190px] shrink-0">
            <div className="flex justify-between text-[12px] font-extrabold tnum"><span>{kg(j.covered_kg, 1)} of {kg(j.required_kg, 1)}</span><span>{Math.round(share * 100)}%</span></div>
            <div className="mt-1 h-3 rounded-full border-2 border-ink overflow-hidden bg-white">
              <motion.div className={`h-full ${st.bar}`} initial={{ width: 0 }} animate={{ width: `${share * 100}%` }} transition={{ duration: 0.5, ease }} />
            </div>
            <div className="text-[11px] font-bold text-fg2 mt-0.5">film from the store</div>
          </div>
          <motion.span animate={{ rotate: open ? 180 : 0 }} transition={{ duration: 0.22, ease }}><ChevronDown size={22} strokeWidth={2.6} /></motion.span>
        </div>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div initial={{ height: 0 }} animate={{ height: 'auto' }} exit={{ height: 0 }} transition={{ duration: 0.3, ease }} className="overflow-hidden">
            <JobBody j={j} />
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  )
}

function Step({ icon: Icon, title, children, tone = 'white' }) {
  return (
    <div className={`rounded-md border-2 border-ink p-3 min-w-0 ${tone === 'pink' ? 'bg-pink-tint' : tone === 'yellow' ? 'bg-yellow-tint' : 'bg-white'}`}>
      <div className="flex items-center gap-1.5 pw-micro text-fg2 mb-1"><Icon size={13} strokeWidth={2.8} />{title}</div>
      {children}
    </div>
  )
}

/** A layer of the job's BOM whose film was already used (the job is past that step): shown greyed, nothing to take from the store. */
function UsedRow({ s, sap }) {
  const kind = /print/i.test(s.layer_name) ? 'printing' : /barrier/i.test(s.layer_name) ? 'barrier' : 'sealant'
  const issued = sap && isNum(sap[kind]) && sap[kind] > 0 ? sap[kind] : null
  return (
    <div className="grid lg:grid-cols-[150px_1.1fr_3.8fr] gap-3 items-stretch opacity-90">
      <div className={`rounded-md border-2 border-dashed border-ink px-3 py-2 flex flex-col justify-center bg-white`}>
        <span className="pw-micro text-fg2">Layer {s.layer_no}</span>
        <span className="font-display font-black text-[18px] leading-tight uppercase">{s.layer_name}</span>
      </div>
      <Step icon={Layers} title="Film in the recipe (BOM)">
        <div className="font-extrabold text-[14px] leading-snug">{s.material}</div>
      </Step>
      <div className="rounded-md border-2 border-dashed border-ink bg-yellow-tint/60 p-3 min-w-0">
        <div className="flex items-center gap-1.5 pw-micro text-fg2 mb-1"><CheckCircle2 size={13} strokeWidth={2.8} />Already used — nothing to take from the store</div>
        <div className="text-[13.5px] font-bold leading-snug">
          The job is already at <b>{s.stage || 'a later step'}</b>, so the {s.layer_name.toLowerCase()} film has been issued and used.
        </div>
        {issued != null && (
          <div className="text-[13px] font-semibold text-fg2 mt-1 leading-snug">
            SAP confirms: {kg(issued, 1)} of {kind} film issued to this job{sap.last ? ` (last issue ${date(sap.last)})` : ''}.
          </div>
        )}
      </div>
    </div>
  )
}

function JobBody({ j }) {
  const used = (j.skipped || []).filter(s => s.material && /already used/i.test(s.reason)).map(s => ({ ...s, used: true, layer_no: +s.layer_no }))
  const other = (j.skipped || []).filter(s => !(s.material && /already used/i.test(s.reason)))
  const rows = [...used, ...j.layers].sort((a, b) => a.layer_no - b.layer_no)
  return (
    <div className="border-t-2 border-ink bg-white px-5 py-5 space-y-5">
      <div className="flex flex-wrap gap-2 text-[12.5px] font-bold">
        <Chip>FG {j.fg_code}</Chip>
        <Chip>B2B {int(j.b2b)} mm</Chip>
        <Chip>Order {int(j.order_qty)} pcs · {int(j.open_pct)}% still open</Chip>
        {j.rm_ready && <Chip color={j.rm_ready === 'Yes' ? 'blueTint' : 'white'}>RM ready in ERP: {j.rm_ready}</Chip>}
        {j.status && <Chip>Stage: {String(j.status).split('|')[0]}</Chip>}
      </div>
      <div className="hidden lg:grid grid-cols-[150px_1.1fr_1.2fr_1fr_1.6fr] gap-3 px-1 pw-micro text-fg2">
        <span>Layer</span><span>1 · Film needed (RM)</span><span>2 · Width needed</span><span>3 · Kg / metres needed</span><span>4 · From the store</span>
      </div>
      <div className="space-y-3">
        {rows.map((l, i) => l.used ? <UsedRow key={`u${l.layer_no}`} s={l} sap={j.sap_issued} /> : (
          <motion.div key={l.layer_no} initial={{ x: -10, opacity: 0 }} animate={{ x: 0, opacity: 1 }} transition={{ delay: 0.05 * i, duration: 0.28, ease }}
            className="grid lg:grid-cols-[150px_1.1fr_1.2fr_1fr_1.6fr] gap-3 items-stretch">
            <div className={`rounded-md border-2 border-ink px-3 py-2 flex flex-col justify-center ${layerBg(l.layer_name)}`}>
              <span className="pw-micro !text-white/90">Layer {l.covers}</span>
              <span className="font-display font-black text-[18px] leading-tight uppercase">{l.layer_name}</span>
            </div>
            <Step icon={Layers} title={l.structure ? 'Structure needed' : 'Film needed'}>
              <div className="font-extrabold text-[14px] leading-snug">{l.material}</div>
              {l.structure && <div className="text-[12px] font-semibold text-fg2 mt-1 leading-snug">
                {l.make ? 'Structure (laminate): not enough in the store, so it is made from its films — see the right' : 'Ready-made laminate, issued as one roll from the store'}</div>}
              {l.notes?.map((n, k) => <div key={k} className="mt-1.5 flex gap-1 text-[12px] font-bold text-blue-shade leading-snug"><Info size={13} strokeWidth={2.8} className="mt-px shrink-0" />{n}</div>)}
            </Step>
            <Step icon={Ruler} title="Width needed">
              <div className="font-display font-black text-[22px] leading-none tnum">{mm(l.required_width)}</div>
              <div className="text-[12px] font-semibold text-fg2 mt-1 leading-snug">{l.width_how}</div>
            </Step>
            <Step icon={Scale} title="Kg / metres needed">
              <div className="flex items-baseline gap-2 flex-wrap">
                <span className="font-display font-black text-[22px] leading-none tnum">{kg(l.required_kg, 1)}</span>
                <span className="font-display font-black text-[17px] leading-none tnum text-blue-shade">{metres(l.required_m)}</span>
              </div>
              <div className="text-[12px] font-semibold text-fg2 mt-1 leading-snug">{l.kg_how}</div>
              {isNum(l.required_m) && (
                <div className="text-[11.5px] font-semibold text-fg2 mt-1 leading-snug">
                  Metres = {kg(l.required_kg, 1)} × 1,000,000 ÷ ({mm(l.required_width)} × {l.gsm?.toFixed(1)} GSM)
                </div>
              )}
            </Step>
            <Store l={l} />
          </motion.div>
        ))}
      </div>
      {other.length > 0 && (
        <div className="text-[12.5px] font-semibold text-fg2">Not planned: {other.map(s => `layer ${s.layer_no} — ${s.reason}`).join(' · ')}</div>
      )}
    </div>
  )
}

function AllocLine({ a, width, relaxed }) {
  const slit = a.roll_width - width > 0.5
  return (
    <div className="text-[13px] leading-snug">
      <div className="font-extrabold">{a.batch_no.split(' @ ')[0]} <span className="font-semibold text-fg2">({a.roll_type}, {a.batch_no.split(' @ ')[1] || ''})</span></div>
      <div className="flex items-center gap-1.5 flex-wrap font-bold mt-0.5">
        <span>{mm(a.roll_width)} roll</span>
        <ArrowRight size={13} strokeWidth={3} />
        <span>{slit ? <>cut <b>{mm(width)}</b> from it</> : 'use as it is'}</span>
        <ArrowRight size={13} strokeWidth={3} />
        <span className="bg-white border-2 border-ink rounded-full px-2 tnum">issue {kg(a.issue_kg, 1)} · {metres(a.issue_m)}</span>
        <span className="bg-ink text-white border-2 border-ink rounded-full px-2 tnum" title="Total kg of this roll in the store">in stock {kg(a.stock_kg, 1)}</span>
      </div>
      {slit && a.strip_kg != null && a.strip_kg < a.stock_kg - 0.5 && (
        <div className="text-[12px] font-extrabold text-blue-shade mt-0.5">
          The {kg(a.stock_kg, 1)} is the whole {mm(a.roll_width)} roll — the {mm(width)} strip{a.lanes > 1 ? `s (${a.lanes})` : ''} hold{a.lanes > 1 ? '' : 's'} only {kg(a.strip_kg, 1)} of it
        </div>
      )}
      {slit && <div className="text-[12px] font-semibold text-fg2 mt-0.5">Cut plan: {a.pattern}{a.rest ? ` · rest: ${a.rest}` : ''}</div>}
      {relaxed && String(a.trim_type || '').startsWith('Waste') && (
        <div className="text-[12px] font-extrabold text-orange-shade mt-0.5">Urgent job: China PET cut with more edge waste than usual ({kg(a.trim_kg, 1)})</div>)}
    </div>
  )
}

function MakePart({ p, width }) {
  return (
    <div className="rounded-md border-2 border-ink bg-white p-2.5 space-y-1.5">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <span className="font-extrabold text-[13px]">L{p.covers} · {p.material}</span>
        <span className="pw-chip bg-yellow-tint text-ink tnum">{mm(width)} · {kg(p.need_kg, 1)} · {metres(p.need_m)}</span>
      </div>
      {p.notes?.map((n, k) => <div key={k} className="text-[11.5px] font-bold text-blue-shade">{n}</div>)}
      {p.allocs.map((a, k) => <AllocLine key={k} a={a} width={width} relaxed={p.relaxed} />)}
      {p.parts?.length > 0 && (
        <div className="pl-3 border-l-2 border-dashed border-ink space-y-1.5">
          <div className="text-[11.5px] font-extrabold text-fg2">{p.allocs.length ? 'Rest made from:' : 'Made from:'}</div>
          {p.parts.map((q, k) => <MakePart key={k} p={q} width={width} />)}
        </div>
      )}
      {p.short_kg > 0.05 && <div className="text-[12px] font-extrabold text-pink-shade">Not in the store: {kg(p.short_kg, 1)} of {shortName(p.material)}, {mm(width)} wide</div>}
    </div>
  )
}

function Store({ l }) {
  if (l.state === 'Problem') {
    return (
      <Step icon={AlertTriangle} title="Cannot plan" tone="pink">
        <div className="text-[13px] font-bold leading-snug">{l.problem}</div>
      </Step>
    )
  }
  const has = l.allocs.length || l.make
  return (
    <Step icon={l.make ? Factory : l.allocs.length ? Package : ShoppingCart}
      title={l.make ? (l.allocs.length ? 'From the store + make the rest' : 'Make the structure') : l.allocs.length ? 'From the store' : 'Not in the store'}
      tone={has ? 'yellow' : 'pink'}>
      <div className="space-y-2">
        {l.allocs.map((a, k) => <AllocLine key={k} a={a} width={l.required_width} relaxed={l.relaxed} />)}
        {l.make && (
          <div className="space-y-2">
            <div className="text-[12.5px] font-extrabold leading-snug">
              Make {kg(l.make.kg, 1)} of this structure: cut each film at {mm(l.required_width)}, laminate them, issue against PO.
            </div>
            {l.make.parts.map((p, k) => <MakePart key={k} p={p} width={l.required_width} />)}
          </div>
        )}
        {l.allocs.length > 1 && (
          <div className="text-[12px] font-bold text-fg2 leading-snug">{l.allocs.length} rolls are slit and joined for this layer (at most {l.max_rolls} are used: every extra join wastes film).</div>
        )}
        {l.short_kg > 0.05 && (
          <div className="text-[13px] font-extrabold text-pink-shade leading-snug">
            {has ? 'Still short' : 'Not in the store'}: {kg(l.short_kg, 1)} of {shortName(l.material)}, at least {mm(l.required_width)} wide
            {l.not_covered_why && <span className="block text-[12px] font-bold text-fg2 mt-0.5">{l.not_covered_why}</span>}
          </div>
        )}
      </div>
    </Step>
  )
}
