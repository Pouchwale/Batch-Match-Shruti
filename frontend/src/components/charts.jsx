import { motion } from 'framer-motion'
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { ease } from './ui'

// Single-series charts: one brand hue. Cut diagram: blue = to a PO, pink-shade = back to store, orange = waste
// (validated: lightness, chroma, CVD and normal-vision separation all pass; segments carry direct labels).
export const CUT = { po: '#149EDA', store: '#D52A6C', waste: '#FF561D' }
const INK = '#111111', MUTED = '#4A4A4A'

function Tip({ active, payload, label, fmt }) {
  if (!active || !payload?.length) return null
  return (
    <div className="pw-card !shadow-md px-3 py-2 text-[13px]">
      <div className="pw-micro mb-1">{label}</div>
      <div className="font-display font-black text-[20px] tnum">{fmt(payload[0].value)}</div>
    </div>
  )
}

/** Vertical bars by month / category. */
export function Bars({ data, x, y, fmt = v => v, color = '#149EDA', height = 260, tickFmt }) {
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 0 }} barCategoryGap="22%">
        <CartesianGrid vertical={false} stroke="#111" strokeOpacity={0.1} />
        <XAxis dataKey={x} tickLine={false} axisLine={{ stroke: INK, strokeWidth: 2 }} tick={{ fill: MUTED, fontSize: 11, fontWeight: 700 }}
          interval="preserveStartEnd" />
        <YAxis tickLine={false} axisLine={false} tick={{ fill: MUTED, fontSize: 11, fontWeight: 700 }} tickFormatter={tickFmt || fmt} width={52} />
        <Tooltip content={<Tip fmt={fmt} />} cursor={{ fill: '#FAF1A6', fillOpacity: 0.6 }} />
        <Bar dataKey={y} fill={color} radius={[4, 4, 0, 0]} animationDuration={600} animationEasing="ease-out" />
      </BarChart>
    </ResponsiveContainer>
  )
}

/** Horizontal bars, label on the left. */
export function HBars({ data, fmt = v => v, color = '#FE4587', height }) {
  const h = height || Math.max(180, data.length * 30 + 20)
  return (
    <ResponsiveContainer width="100%" height={h}>
      <BarChart data={data} layout="vertical" margin={{ top: 0, right: 24, bottom: 0, left: 0 }} barCategoryGap="24%">
        <CartesianGrid horizontal={false} stroke="#111" strokeOpacity={0.1} />
        <XAxis type="number" tickLine={false} axisLine={false} tick={{ fill: MUTED, fontSize: 11, fontWeight: 700 }} tickFormatter={fmt} />
        <YAxis type="category" dataKey="label" width={220} tickLine={false} axisLine={{ stroke: INK, strokeWidth: 2 }}
          tick={{ fill: INK, fontSize: 12, fontWeight: 700 }} />
        <Tooltip content={<Tip fmt={fmt} />} cursor={{ fill: '#FAF1A6', fillOpacity: 0.6 }} />
        <Bar dataKey="value" fill={color} radius={[0, 4, 4, 0]} animationDuration={600}>
          {data.map((_, i) => <Cell key={i} />)}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  )
}

/** One stock roll drawn to scale: each lane a block with its width and where it goes. */
export function CutDiagram({ segments, width }) {
  const cuts = [...new Set(segments.map(s => s.cut))]
  return (
    <div className="space-y-4">
      {cuts.map(c => (
        <div key={c}>
          {cuts.length > 1 && <div className="pw-micro mb-1.5">Cut {c}</div>}
          <div className="relative flex h-[76px] rounded-md border-2 border-ink overflow-hidden bg-white">
            {segments.filter(s => s.cut === c).map((s, i) => (
              <motion.div key={i} title={`${s.label} mm → ${s.to}`}
                initial={{ scaleY: 0 }} animate={{ scaleY: 1 }} transition={{ delay: 0.06 * i, duration: 0.36, ease }}
                style={{ width: `${(s.w / width) * 100}%`, background: CUT[s.kind], originY: 1 }}
                className="h-full border-r-2 border-ink last:border-r-0 flex flex-col items-center justify-center text-white px-1 min-w-0">
                <span className="font-display font-black text-[20px] leading-none tnum">{s.label}</span>
                <span className="text-[11px] font-extrabold uppercase tracking-caps truncate max-w-full">{s.w / width > 0.07 ? s.to : ''}</span>
              </motion.div>
            ))}
            {(() => {
              const used = segments.filter(s => s.cut === c).reduce((a, s) => a + s.w, 0)
              return used < width - 0.5 ? <div style={{ width: `${((width - used) / width) * 100}%` }} className="h-full bg-white" /> : null
            })()}
          </div>
          <div className="flex justify-between mt-1 text-[11px] font-bold text-fg2 tnum"><span>0 mm</span><span>{width} mm</span></div>
        </div>
      ))}
      <div className="flex flex-wrap gap-4 text-[12px] font-bold">
        {[['po', 'To a production order'], ['store', 'Back to store (reusable ≥ 200 mm)'], ['waste', 'Edge trim — waste']].map(([k, l]) => (
          <span key={k} className="inline-flex items-center gap-2">
            <span className="h-3.5 w-5 rounded-sm border-2 border-ink" style={{ background: CUT[k] }} />{l}
          </span>
        ))}
      </div>
    </div>
  )
}
