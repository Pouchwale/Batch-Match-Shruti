import { AnimatePresence, motion } from 'framer-motion'
import { AlertTriangle, CheckCircle2, ChevronDown, Hourglass, RefreshCw, Scissors, ShoppingCart, Truck } from 'lucide-react'
import { useState } from 'react'
import DataTable from './DataTable'
import { Chip, Collapse, ErrorBox, Field, Loading, Note, SectionTitle, Stat, ease } from './ui'
import { date, int, kg, mm, pct, useApi } from '../lib'

/** What to buy: one card per film — how many rolls of which width, and why, in plain words.
 *  Worked out from PAST USE ONLY (film is ordered ahead, before any job is open): how much we use, what the store holds,
 *  and the roll width that wastes the least for the widths jobs usually need. Open jobs play no part. */
export default function BuyList({ stamp }) {
  const MONTHS = 3          // past use = average of the last 3 months (fixed)
  const [days, setDays] = useState(30)
  const [q, setQ] = useState({ days: 30, months: MONTHS })
  const { data, error, loading } = useApi(`/api/p2/buy?cover_days=${q.days}&months=${q.months}&_=${stamp}`)
  const changed = days !== q.days
  if (loading && !data) return <Loading label="Working out what to buy" />
  if (error) return <ErrorBox error={error} />
  const t = data.totals, w = data.window
  const low = data.items.filter(i => i.days != null && i.days < 7)
  return (
    <div className="space-y-8">
      <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Stat i={0} accent="pink" label="Films to buy" value={int(t.films)} note={`${int(low.length)} will run out within a week`} />
        <Stat i={1} accent="yellow" label={`Film to buy — ${data.cover_days} days of use`} value={kg(t.future_kg)} note="from how much we used before" />
        <Stat i={2} accent="blue" label="Rolls to order" value={int(t.rolls)} note={`about ${kg(t.whole_kg)} in whole rolls`} />
        <Stat i={3} accent="orange" label="New sizes to ask for" value={int(t.new_options)}
          note={t.new_saves_kg >= 1 ? `about ${kg(t.new_saves_kg)} less waste` : 'sizes we do not buy yet'} />
      </div>

      <div className="pw-card p-5 flex flex-wrap items-end gap-5">
        <Field label="Keep enough for new orders for (days)" className="w-64">
          <input type="number" min={0} max={180} step={5} className="pw-field" value={days} onChange={e => setDays(Math.max(0, +e.target.value))} />
        </Field>
        <button className="pw-btn pw-btn-pink" disabled={!changed || loading} onClick={() => setQ({ days, months: MONTHS })}>
          <RefreshCw size={16} strokeWidth={2.6} className={loading ? 'animate-spin' : ''} /> Work it out again
        </button>
        <p className="text-[13px] font-semibold text-fg2 flex-1 min-w-[260px] leading-snug">
          Worked out only from past use: how much of each film we used in the last 3 months ({date(w.from)} to {date(w.to)}), on average per month,
          less what the store holds today. Open jobs are not used here, because film must be ordered before a job opens.
        </p>
      </div>

      <Note>Suggestions only — nothing is ordered. <b>Option A</b> is always a size we already buy (the one that wastes the least).
        <b> Option B</b> is a new size, shown when it wastes less or leaves less film over — ask the supplier first.
        Each card also shows the best sizes <b>learned from all past jobs</b>; this is worked out again every time new data comes in
        (newer jobs count more), so the advice follows how orders change.</Note>

      {data.items.length > 0 && (
        <section>
          <SectionTitle sub="Films that run out first are on top. Order these from IMS before the jobs arrive.">What to buy</SectionTitle>
          <div className="space-y-3">{data.items.map((it, i) => <BuyCard key={it.material} it={it} i={i} />)}</div>
        </section>
      )}
      {data.items.length === 0 && (
        <div className="pw-card p-6 text-center font-bold"><CheckCircle2 className="inline mr-2 text-blue" size={20} />Nothing to buy — the store already holds {data.cover_days} days of the film we usually use.</div>
      )}

      {data.learning?.films?.length > 0 && (
        <Collapse title={`Best roll sizes learned from past data (${data.learning.films.length} films)`}
          sub={`Each film's usual job widths over all past jobs, newer jobs counting more (a job ${data.learning.half_life_days} days old counts half). Worked out again with every data refresh.`}>
          <DataTable data={{
            columns: [{ key: 'name', label: 'Film', fmt: 'text' }, { key: 'orders', label: 'Past jobs', fmt: 'int' },
              { key: 'best', label: 'Best size overall (mm)', fmt: 'mm' }, { key: 'best_bought', label: 'Best size we buy (mm)', fmt: 'mm' },
              { key: 'best_bought_waste', label: 'Its waste', fmt: 'pct' }, { key: 'best_new', label: 'Best new size (mm)', fmt: 'mm' },
              { key: 'best_new_waste', label: 'Its waste', fmt: 'pct' }, { key: 'advice', label: 'Advice', fmt: 'text' }],
            rows: data.learning.films.map(f => ({ ...f, name: (data.items.find(i => i.material === f.material) || {}).name || f.material,
              advice: f.new_better ? `Ask for ${f.best_new} mm — beats every size we buy` : 'Keep buying the sizes we buy' })),
          }} title="Learned sizes" compact pageSize={20} />
        </Collapse>
      )}

      <Collapse title="The full buy list as a table" sub="One line per roll size, with every reason — download it as CSV for the purchase team.">
        <DataTable key={`${stamp}-${q.days}-${q.months}`} tableKey="p2_buy" params={{ cover_days: q.days, months: q.months }} title="What to buy" pageSize={30} />
      </Collapse>
    </div>
  )
}

function NewOption({ b }) {
  const lessWaste = b.saves_kg >= 0.05
  return (
    <div className="rounded-md border-2 border-dashed border-ink bg-orange-tint/50 p-3">
      <div className="pw-micro text-fg2">Option B — new size for less waste</div>
      <div className="flex flex-wrap items-center gap-2.5 mt-1.5">
        <span className="inline-flex items-center gap-1.5 rounded-full border-2 border-ink bg-white px-3 py-1 font-display font-black text-[18px] tnum">
          <ShoppingCart size={16} strokeWidth={2.6} />
          {b.rolls ? `${int(b.rolls)} roll${b.rolls > 1 ? 's' : ''}` : ''} × {mm(b.width)}
        </span>
        <span className="text-[13px] font-bold">
          waste {pct(b.waste_pct, 1)}
          {lessWaste ? <span className="text-blue-shade"> · about {kg(b.saves_kg, 1)} less waste</span>
            : b.less_left_pct > 0 ? <span className="text-blue-shade"> · {pct(b.less_left_pct, 0)} less film left over</span> : null}
          {b.whole_kg ? <span className="text-fg2"> · about {kg(b.whole_kg)}</span> : null}
        </span>
        <Chip color="orangeTint"><AlertTriangle size={12} strokeWidth={3} /> New size — ask supplier</Chip>
        {b.learned_rank && <Chip color="yellowTint">also a top-{b.learned_rank} size in past data</Chip>}
      </div>
      {b.cut?.length > 0 && <div className="text-[12px] font-semibold text-fg2 mt-1.5">Cut as {b.cut.join(' · ')}</div>}
    </div>
  )
}

const KIND = t => (t === 2 ? 'new size' : t === 1 ? 'bought for another thickness' : 'we already buy')

function Learned({ l, trend }) {
  const b = l.best[0]
  const moved = (trend || []).map(t => t.best_new).filter(Boolean)
  return (
    <div className="rounded-md border-2 border-ink/25 bg-blue-tint/30 px-3 py-2 text-[12.5px] font-semibold leading-snug">
      <span className="font-extrabold">Learned from {int(l.orders)} past jobs</span>
      <span className="text-fg2"> ({date(l.from)} – {date(l.to)}, newer jobs count more)</span>: best roll for this film's usual widths
      is <b>{mm(b.width)}</b> ({KIND(b.tier)}, {pct(b.waste_pct, 2)} waste)
      {l.best.slice(1).length > 0 && <span className="text-fg2">; next {l.best.slice(1).map(o => `${o.width} mm (${KIND(o.tier)}, ${pct(o.waste_pct, 2)})`).join(', ')}</span>}.
      {l.new_better && b.tier < 2 && l.new[0] && <> A new <b>{mm(l.new[0].width)}</b> would waste {pct(l.new[0].waste_pct, 2)}.</>}
      {moved.length > 1 && <span className="text-fg2"> Best new size on earlier checks: {moved.join(' → ')} mm.</span>}
    </div>
  )
}

function BuyCard({ it, i }) {
  const [open, setOpen] = useState(false)
  return (
    <motion.div initial={{ y: 12, opacity: 0 }} animate={{ y: 0, opacity: 1 }} transition={{ delay: Math.min(i, 10) * 0.03, duration: 0.3, ease }}
      className={`pw-card overflow-hidden ${open ? '!shadow-pop' : ''}`}>
      <div className="grid lg:grid-cols-[260px_1fr] gap-0">
        <div className={`p-5 border-b-2 lg:border-b-0 lg:border-r-2 border-ink ${it.days != null && it.days < 7 ? 'bg-pink text-white' : 'bg-yellow'}`}>
          <div className={`pw-micro ${it.days != null && it.days < 7 ? '!text-white/90' : ''}`}>Buy</div>
          <div className="font-display font-black text-[20px] leading-tight mt-1">{it.name}</div>
          <div className="font-display font-black text-[34px] leading-none tnum mt-3">{kg(it.need_kg)}</div>
          <div className={`text-[12.5px] font-bold mt-1 ${it.days != null && it.days < 7 ? 'text-white/90' : 'text-fg2'}`}>
            we use about {kg(it.per_month)} a month
          </div>
          {it.days != null && <div className="mt-3"><Chip color="white"><Hourglass size={12} strokeWidth={3} /> store lasts about {int(it.days)} days</Chip></div>}
        </div>
        <div className="p-5 space-y-4 min-w-0">
          <div className="space-y-2">
            {it.new_option && <div className="pw-micro text-fg2">Option A — size we already buy</div>}
            {it.lines.map((L, k) => (
              <div key={k} className="flex flex-wrap items-center gap-2.5">
                <span className="inline-flex items-center gap-1.5 rounded-full border-2 border-ink bg-ink text-white px-3 py-1 font-display font-black text-[18px] tnum">
                  <ShoppingCart size={16} strokeWidth={2.6} />
                  {L.rolls ? `${int(L.rolls)} roll${L.rolls > 1 ? 's' : ''}` : kg(L.kg)} × {L.width ? mm(L.width) : 'width?'}
                </span>
                <span className="text-[13px] font-bold">
                  {L.kind === 'cut' ? <><Scissors size={13} strokeWidth={2.8} className="inline -mt-0.5" /> to cut for jobs</> : 'whole rolls, used uncut (lamination)'}
                  {L.whole_kg ? <span className="text-fg2"> · about {kg(L.whole_kg)}</span> : null}
                  {L.kind === 'cut' && L.waste_pct != null && <span className="text-fg2"> · waste {pct(L.waste_pct, 1)}</span>}
                </span>
                {L.new_size ? <Chip color="orangeTint"><AlertTriangle size={12} strokeWidth={3} /> New size — ask supplier</Chip>
                  : L.tier === 1 ? <Chip color="yellowTint"><Truck size={12} strokeWidth={3} /> size we buy for another thickness</Chip>
                    : <Chip color="blueTint"><Truck size={12} strokeWidth={3} /> size we already buy</Chip>}
              </div>
            ))}
          </div>
          {it.new_option && <NewOption b={it.new_option} />}
          {it.learned?.best?.length > 0 && <Learned l={it.learned} trend={it.learn_trend} />}
          <ul className="space-y-1.5">
            {it.why.filter(w => !w.startsWith('Option B') && !w.startsWith('Learned from')).map((w, k) => (
              <li key={k} className="flex gap-2 text-[13.5px] font-semibold leading-snug">
                <span className="mt-[7px] h-1.5 w-1.5 rounded-full bg-ink shrink-0" />{w}
              </li>
            ))}
          </ul>
          <button className="pw-micro inline-flex items-center gap-1 hover:text-pink-shade" onClick={() => setOpen(o => !o)}>
            {open ? 'Hide' : 'Show'} details: other widths, last purchase
            <motion.span animate={{ rotate: open ? 180 : 0 }}><ChevronDown size={14} strokeWidth={3} /></motion.span>
          </button>
        </div>
      </div>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div initial={{ height: 0 }} animate={{ height: 'auto' }} exit={{ height: 0 }} transition={{ duration: 0.25, ease }} className="overflow-hidden">
            <Details it={it} />
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  )
}

function Details({ it }) {
  const cut = it.lines.find(L => L.kind === 'cut' && L.options?.length)
  return (
    <div className="border-t-2 border-ink bg-white px-5 py-5 grid lg:grid-cols-2 gap-6 text-[13px]">
      <div>
        <div className="pw-micro text-fg2 mb-2">Widths compared (rolls to cut)</div>
        {cut ? (
          <table className="w-full font-semibold tnum">
            <thead><tr className="text-left text-fg2 text-[11.5px]"><th className="pb-1">Width</th><th>Waste</th><th>Back to store</th><th>Size</th></tr></thead>
            <tbody>
              {cut.options.map((o, k) => (
                <tr key={o.label} className={k === 0 ? 'font-extrabold' : ''}>
                  <td className="py-0.5">{o.label || mm(o.width)}{k === 0 ? ' ✓' : ''}</td><td>{pct(o.waste_pct, 1)}</td>
                  <td>{pct(o.extra_pct, 0)}</td><td>{['We buy it', 'Other thickness', 'New'][o.tier] ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <div className="font-semibold text-fg2">Only whole rolls are suggested for this film.</div>}
        {cut?.cut?.length > 0 && <div className="mt-2 font-semibold text-fg2">How it will be cut: {cut.cut.join(' · ')}</div>}
      </div>
      <div>
        <div className="pw-micro text-fg2 mb-2">Last purchase</div>
        {it.last_buy ? (
          <div className="font-semibold space-y-1">
            <div>{date(it.last_buy.date)} from <b>{it.last_buy.vendor}</b></div>
            <div className="text-fg2">Widths bought before: {it.last_buy.widths.map(x => `${x}`).join(', ')} mm</div>
          </div>
        ) : <div className="font-semibold text-fg2">Never bought before (no GRN in the data file).</div>}
        <div className="mt-3 text-fg2 font-semibold">
          Roll weight: {it.lines.map(L => `${mm(L.width)} ≈ ${kg(L.roll_kg)} (${L.roll_kg_from || '—'})`).join(' · ')}
        </div>
      </div>
    </div>
  )
}
