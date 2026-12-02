import { AlertTriangle, ArrowDownRight, ArrowRight, ArrowUpRight, CheckCircle2, Factory, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import DataTable from './DataTable'
import { Chip, Collapse, ErrorBox, Field, Loading, SectionTitle, Stat } from './ui'
import { date, int, kg, mm, pct, useApi } from '../lib'

const m = v => (typeof v === 'number' && Number.isFinite(v) ? `${int(v)} m` : '—')

/** Make structures — simple view.
 *  1. Make these: per structure, the films to laminate (kg · metres · mm) and the open jobs waiting for it.
 *  2. Most used structures: past use, trend, expected use next month, days the store lasts. */
export default function MakeStructures({ stamp }) {
  const [days, setDays] = useState(30)
  const [q, setQ] = useState(30)
  const { data, error, loading } = useApi(`/api/p2/structures?cover_days=${q}&months=3&_=${stamp}`)
  if (loading && !data) return <Loading label="Working out which structures to make" />
  if (error) return <ErrorBox error={error} />
  const t = data.totals
  const soon = data.items.filter(i => i.days != null && i.days < 7).length
  return (
    <div className="space-y-8">
      <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Stat i={0} accent="pink" label="Structures to make" value={int(t.structures)} note={`${int(soon)} run out within a week`} />
        <Stat i={1} accent="yellow" label="Total to laminate" value={kg(t.make_kg)} note={`${data.cover_days} days of use · ${int(t.rolls)} jumbo rolls`} />
        <Stat i={2} accent="orange" label="Open jobs short of a structure" value={int(t.open_jobs)} note={`${kg(t.open_short_kg)} not in the store`} />
        <Stat i={3} accent="blue" label="Films to buy first" value={int(t.films_short)} note={t.films_short ? `${kg(t.films_short_kg)} — see What to buy` : 'all films are in the store'} />
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <Field label="Make enough for (days)" className="w-48">
          <input type="number" min={0} max={180} step={5} className="pw-field" value={days} onChange={e => setDays(Math.max(0, +e.target.value))} />
        </Field>
        <button className="pw-btn pw-btn-pink pw-btn-sm" disabled={days === q || loading} onClick={() => setQ(days)}>
          <RefreshCw size={14} strokeWidth={2.6} className={loading ? 'animate-spin' : ''} /> Update
        </button>
        <span className="text-[12.5px] font-semibold text-fg2 pb-2">Amount = how much jobs used per month (last 3 months) for the days chosen, minus what the store has.</span>
      </div>

      <section>
        <SectionTitle sub="Runs out first = on top. Every film is cut to the same width and the same length, then laminated.">Make these</SectionTitle>
        {data.items.length === 0
          ? <div className="pw-card p-6 text-center font-bold"><CheckCircle2 className="inline mr-2 text-blue" size={20} />The store has enough of every structure for {data.cover_days} days.</div>
          : <div className="space-y-3">{data.items.map(it => <MakeCard key={it.material} it={it} />)}</div>}
      </section>

      <section>
        <SectionTitle sub="Every structure jobs have used. Past = how often it was used in all the data. Next month = recent use × trend (last 3 months vs the 3 before).">
          Most used structures — past and next month
        </SectionTitle>
        <DataTable data={{
          columns: [
            { key: 'rank_past', label: '# past', fmt: 'int' }, { key: 'name', label: 'Structure', fmt: 'text' },
            { key: 'orders', label: 'Jobs (all data)', fmt: 'int' }, { key: 'per_month', label: 'Kg / month now', fmt: 'kg' },
            { key: 'trend_txt', label: 'Trend', fmt: 'text' }, { key: 'next_month', label: 'Expected next month (kg)', fmt: 'kg' },
            { key: 'rank_future', label: '# next month', fmt: 'int' }, { key: 'stock_kg', label: 'In store (kg)', fmt: 'kg' },
            { key: 'days_left', label: 'Store lasts (days)', fmt: 'int' }, { key: 'open_jobs', label: 'Open jobs', fmt: 'int' },
            { key: 'open_short_kg', label: 'Open jobs short (kg)', fmt: 'kg' }, { key: 'widths', label: 'Usual job widths (mm)', fmt: 'text' },
            { key: 'last_used', label: 'Last used', fmt: 'date' }],
          rows: data.ranking.map(r => ({ ...r, widths: r.usual_widths.join(', '),
            trend_txt: r.prev_per_month <= 0 && r.per_month <= 0 ? '—' : r.trend >= 1.15 ? `▲ up ${pct(r.trend - 1, 0)}` : r.trend <= 0.85 ? `▼ down ${pct(1 - r.trend, 0)}` : '● steady' })),
        }} title="Structures by use" compact pageSize={15} />
      </section>
    </div>
  )
}

function MakeCard({ it }) {
  const L0 = it.lines[0]
  const urgent = it.days != null && it.days < 7
  const oj = it.open_jobs?.list || []
  const short = oj.filter(j => j.short_kg > 0.05)
  const Trend = it.trend == null ? null : it.trend >= 1.15 ? ArrowUpRight : it.trend <= 0.85 ? ArrowDownRight : ArrowRight
  return (
    <div className="pw-card overflow-hidden">
      <div className={`px-5 py-3 border-b-2 border-ink flex flex-wrap items-center gap-x-4 gap-y-1 ${urgent ? 'bg-pink text-white' : 'bg-yellow'}`}>
        <Factory size={18} strokeWidth={2.6} />
        <span className="font-display font-black text-[18px] leading-tight">{it.name}</span>
        <span className="font-display font-black text-[18px] tnum">{kg(it.make_kg)}</span>
        <span className={`text-[12.5px] font-bold ${urgent ? 'text-white/90' : 'text-fg2'}`}>
          store has {kg(it.stock_kg)} · lasts {it.days != null ? `${int(it.days)} days` : '—'}
        </span>
        <span className="flex-1" />
        {it.rank_past && <Chip color="white">#{it.rank_past} most used</Chip>}
        {it.rank_future && <Chip color="white">{Trend && <Trend size={12} strokeWidth={3} />} #{it.rank_future} next month</Chip>}
      </div>
      <div className="p-5 grid lg:grid-cols-[1.4fr_1fr] gap-5">
        <div className="space-y-3">
          {it.lines.length === 0 && <div className="text-[13px] font-bold text-pink-shade">No width can be laminated for the usual job widths without waste — check with the planner.</div>}
          {it.lines.map((L, k) => (
            <div key={k}>
              <div className="text-[13px] font-extrabold mb-1.5">
                {it.lines.length > 1 ? `Part ${k + 1}: ` : ''}Laminate {kg(L.kg)} at {mm(L.width)} · {m(L.metres)} long
                {L.rolls ? <span className="text-fg2 font-semibold"> · about {int(L.rolls)} jumbo roll{L.rolls > 1 ? 's' : ''}</span> : null}
              </div>
              <table className="w-full text-[13px] font-semibold tnum">
                <thead><tr className="text-left text-fg2 text-[11.5px]"><th className="pb-1">Film</th><th>Width</th><th>Kg</th><th>Metres</th><th>In store at this width</th></tr></thead>
                <tbody>
                  {L.films.map(f => (
                    <tr key={f.film} className="border-t border-ink/10">
                      <td className="py-1 font-extrabold">{f.name}</td><td>{mm(f.width)}</td><td>{kg(f.kg)}</td><td>{m(f.metres)}</td>
                      <td>{f.short_kg > 0.5
                        ? <span className="text-pink-shade font-extrabold"><AlertTriangle size={12} className="inline -mt-0.5" /> {kg(f.in_store_kg)} — buy {kg(f.short_kg)}</span>
                        : <span className="text-blue-shade font-extrabold"><CheckCircle2 size={12} className="inline -mt-0.5" /> {kg(f.in_store_kg)}</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {L.cut?.[0] && <div className="text-[12px] font-semibold text-fg2 mt-1">Then slit for jobs as {L.cut[0]} · waste {pct(L.waste_pct, 1)}</div>}
            </div>
          ))}
          {it.made?.last && <div className="text-[12px] font-semibold text-fg2">Made {int(it.made.orders)} times before, last on {date(it.made.last)}, usually {kg(it.made.median_kg)} each.</div>}
        </div>
        <div>
          <div className="pw-micro text-fg2 mb-1.5">Open jobs that need it {oj.length ? `(${oj.length})` : ''}</div>
          {oj.length === 0 ? <div className="text-[13px] font-semibold text-fg2">None right now — this is stock for the next jobs.</div> : (
            <ul className="space-y-1 text-[13px] font-semibold">
              {oj.slice(0, 8).map(j => (
                <li key={j.job_no} className={j.short_kg > 0.05 ? 'text-pink-shade font-extrabold' : ''}>
                  PO {j.job_no} · {mm(j.width)} · {kg(j.kg)} · due {date(j.due)}
                  {j.short_kg > 0.05 ? ` · waiting for ${kg(j.short_kg)}` : ' · covered'}
                </li>
              ))}
              {oj.length > 8 && <li className="text-fg2">+ {oj.length - 8} more</li>}
            </ul>
          )}
          {short.length > 0 && <div className="mt-2 text-[12px] font-bold text-pink-shade">{short.length} job{short.length > 1 ? 's wait' : ' waits'} for this structure.</div>}
        </div>
      </div>
    </div>
  )
}
