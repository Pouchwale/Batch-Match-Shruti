import { ArrowRight, MousePointerClick, Package, Scissors } from 'lucide-react'
import { useEffect, useState } from 'react'
import { HBars } from '../components/charts'
import DataTable from '../components/DataTable'
import { Card, Collapse, Drawer, ErrorBox, Field, HowTo, Loading, Note, PageHeader, Segmented, SectionTitle, Stat, Toggle } from '../components/ui'
import { date, g, int, kg, pct, useApi } from '../lib'
import { Stage2Rules } from './Overview'

const VIEWS = [
  { value: 'fg', label: 'By order' }, { value: 'material', label: 'By material' },
  { value: 'layer', label: 'By layer' }, { value: 'lines', label: 'Every roll' },
]
const MATCHED = ['All', 'Printing (L1)', 'Barrier/Sealant (L2+)', 'Roll narrower than required', 'No B2B data']

export default function LayerWidth() {
  const [view, setView] = useState('fg')
  const [matched, setMatched] = useState('All')
  const [po, setPo] = useState(null)
  const sum = useApi('/api/summary')
  const chart = useApi(view === 'material' ? '/api/chart/layer_material' : null)
  const H = sum.data?.H
  return (
    <>
      <PageHeader color="orange" eyebrow="Look back — past orders" title="Rolls too wide"
        sub="Was each roll given to an order exactly as wide as needed, or wider? Every extra millimetre is film we paid for and then cut away." />
      <div className="px-6 md:px-10 py-8 space-y-8">
        <HowTo steps={[
          'The big number below is the share of film that was wider than needed.',
          'Choose how to look at it: by order, by material, by layer, or every single roll.',
          'Click any order in the list to see every roll it used and where that roll came from.',
        ]} />
        {H && (
          <div className="grid sm:grid-cols-3 gap-4">
            <Stat i={0} big accent="orange" label="Extra width" value={pct(H.ly_pct)} note="of all film given to orders" />
            <Stat i={1} accent="orange" label="Extra film (kg)" value={kg(H.ly_extra_kg)} note={`out of ${kg(H.ly_kg)} given to orders`} />
            <Stat i={2} accent="blue" label="Rolls exactly right" value={int(H.ly_exact_lines)} note={`out of ${int(H.ly_lines)} rolls`} />
          </div>
        )}
        <Collapse title="How is this worked out?" sub="The width each layer needs, and how the extra is counted.">
          <Stage2Rules minB2b={sum.data?.min_b2b} gap={sum.data?.inside_gap} />
          {H?.ly_inside_est_orders > 0 && (
            <Note>{int(H.ly_inside_est_orders)} orders had no real Inside B2B width in the ERP, so B2B − {sum.data.inside_gap} mm was used for them.</Note>
          )}
        </Collapse>
        <Segmented options={VIEWS} value={view} onChange={setView} />
        {view === 'layer' && <DataTable tableKey="s2_layer" title="By layer" compact />}
        {view === 'material' && (
          <>
            <Card className="p-5">
              <h3 className="pw-display text-[22px] mb-4">Extra kg by material</h3>
              {chart.data && <HBars data={chart.data} fmt={v => kg(v)} color="#FF561D" />}
            </Card>
            <DataTable tableKey="s2_material" title="By material" />
          </>
        )}
        {view === 'fg' && (
          <>
            <div className="flex items-center gap-2 text-[14px] font-extrabold">
              <MousePointerClick size={16} strokeWidth={2.6} className="text-pink" /> One line per order and film. Click a line to see the details.
            </div>
            <DataTable tableKey="s2_fg" title="FG item · per PO and material" onRowClick={r => setPo({ po: r.po_no, layer: r.layer_label, material: r.material })}
              isSelected={r => po && r.po_no === po.po && r.layer_label === po.layer && r.material === po.material} />
          </>
        )}
        {view === 'lines' && (
          <>
            <Field label="Show only" className="max-w-xs">
              <select className="pw-field" value={matched} onChange={e => setMatched(e.target.value)}>
                {MATCHED.map(m => <option key={m}>{m}</option>)}
              </select>
            </Field>
            <DataTable tableKey="s2_lines" params={{ matched }} title="Roll issues, largest extra kg first" />
          </>
        )}
      </div>
      <Drawer open={!!po} onClose={() => setPo(null)} eyebrow="One order in detail" title={po ? `Order ${po.po}` : ''}>
        {po && <PoDetail key={`${po.po}|${po.layer}|${po.material}`} {...po} />}
      </Drawer>
    </>
  )
}

function PoDetail({ po, layer, material }) {
  const { data: d, error, loading } = useApi(`/api/po/${encodeURIComponent(po)}?layer=${encodeURIComponent(layer || '')}&material=${encodeURIComponent(material || '')}`)
  const [only, setOnly] = useState(false)
  if (loading) return <Loading />
  if (error) return <ErrorBox error={error} />
  const i = d.info
  const rolls = only ? { ...d.rolls, rows: d.rolls.rows.filter(r => r.picked) } : d.rolls
  return (
    <div className="space-y-8">
      <div className="flex flex-wrap gap-x-6 gap-y-1 text-[15px] font-bold">
        <span>{i.fg_name} <span className="text-fg2">({i.fg_code})</span></span>
        <span>{date(i.po_date)}</span><span>{i.po_status}</span><span>{g(i.layers)} layers</span>
        {i.structure && <span className="text-fg2">{i.structure}</span>}
      </div>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <Stat i={0} accent="yellow" label="B2B" value={`${g(i.b2b)} mm`} />
        <Stat i={1} accent="yellow" label="Inside B2B" value={`${g(i.inside_b2b)} mm`} />
        <Stat i={2} accent="blue" label="Required — printing" value={`${g(i.req_print)} mm`} />
        <Stat i={3} accent="orange" label="Required — barrier/sealant" value={`${g(i.req_barrier)} mm`} />
        <Stat i={4} accent="pink" label="Rolls issued" value={int(i.rolls)} note={`${int(i.jumbos)} jumbo rolls (GRN) behind them`} />
        <Stat i={5} accent="pink" label="Issued kg" value={kg(i.issued_kg, 2)} />
        <Stat i={6} accent="pink" label="Required kg" value={kg(i.req_kg, 2)} />
        <Stat i={7} accent="pink" label="Extra kg issued" value={kg(i.extra_kg, 2)} note={i.issued_kg && i.extra_kg != null ? `${pct(i.extra_kg / i.issued_kg, 1)} of issued` : null} />
      </div>
      <p className="text-[13px] font-semibold text-fg2">Required kg = Issued kg ÷ Issued width × Required width. Extra kg = Issued kg − Required kg. A roll narrower than required counts at its own width.</p>
      <div>
        <SectionTitle sub={`One row per layer and material — the totals equal the summarised table.${d.selected ? ' Highlighted = the row you clicked.' : ''}`}>This PO in the summary</SectionTitle>
        <DataTable data={d.summary} title="Summary rows" isSelected={r => r.picked} compact pageSize={50} />
      </div>
      <div>
        <SectionTitle sub="Lineage: roll issued → parent batch → jumbo roll received on the GRN. A roll made from several jumbos lists all of them, separated by “|”."
          right={d.selected && <Toggle checked={only} onChange={setOnly} label="Only the clicked row" />}>Every roll issued</SectionTitle>
        <DataTable data={rolls} title="Rolls" isSelected={r => r.picked} pageSize={50} />
      </div>
      {d.jumbos.length > 0 && <JumboTrace jumbos={d.jumbos} po={po} />}
    </div>
  )
}

function JumboTrace({ jumbos, po }) {
  const [j, setJ] = useState(jumbos[0])
  useEffect(() => setJ(jumbos[0]), [jumbos])
  const { data: d, error, loading } = useApi(`/api/jumbo?jumbo=${encodeURIComponent(j)}&po=${encodeURIComponent(po)}`)
  return (
    <div className="space-y-5">
      <SectionTitle sub="Every roll cut from the jumbo, indented under the batch it was cut from, and the order each roll was issued to. Highlighted = this PO.">
        Where the rest of the jumbo went
      </SectionTitle>
      <Field label="Jumbo batch (GRN) used by this PO" className="max-w-md">
        <select className="pw-field" value={j} onChange={e => setJ(e.target.value)}>{jumbos.map(x => <option key={x}>{x}</option>)}</select>
      </Field>
      {loading ? <Loading /> : error ? <ErrorBox error={error} /> : (
        <>
          <div className="text-[15px] font-bold">{d.info.jumbo} · {d.info.item} · GRN {g(d.info.grn_no)} {d.info.grn_date ? `dated ${date(d.info.grn_date)}` : ''} · {d.info.vendor}</div>
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
            <Stat i={0} accent="yellow" label="Jumbo width" value={`${g(d.info.width)} mm`} />
            <Stat i={1} accent="yellow" label="Jumbo kg (GRN)" value={kg(d.info.grn_kg)} />
            <Stat i={2} accent="blue" label="Issued in this file" value={kg(d.info.issued_kg)} />
            <Stat i={3} accent="blue" label="Rolls cut from it" value={int(d.info.rolls)} />
            <Stat i={4} accent="pink" label="FG orders reached" value={int(d.info.fg_orders)} />
          </div>
          {d.info.not_seen_kg > 0.05 && <Note>{kg(d.info.not_seen_kg)} of the GRN quantity is not issued anywhere in this file — issued to orders outside this export, or still in stock.</Note>}
          <JumboCuts cuts={d.cuts_simple || []} jumboWidth={d.info.width} />
          <Collapse title="Show every row (detailed tables)" sub="The same information, one row per roll and order — for checking.">
            <div className="space-y-5">
              <DataTable data={d.rows} title="Rolls from this jumbo" isSelected={r => r.this_po} pageSize={100} compact />
              {d.cuts.rows.length > 0 && <DataTable data={d.cuts} title="Slitting orders on this jumbo" compact />}
            </div>
          </Collapse>
        </>
      )}
    </div>
  )
}

const LANE = ['bg-blue', 'bg-orange', 'bg-yellow', 'bg-pink']

/** One card per slitting order: a bar of the cut, then each roll it made and where that roll went. This PO in pink. */
function JumboCuts({ cuts }) {
  if (!cuts.length) return <Note>This jumbo was not slit in this file — it was issued as it is.</Note>
  return (
    <div className="space-y-4">
      {cuts.map((c, ci) => {
        const sets = (c.sets?.length ? c.sets : [{ cut: c.cut_into, times: 1 }]).map(x => ({ ...x, ws: String(x.cut || '').split('+').map(Number).filter(Boolean) }))
        const W = c.from_width || Math.max(...sets.map(x => x.ws.reduce((a, b) => a + b, 0)))
        return (
          <div key={c.conv_po} className={`rounded-md border-2 border-ink p-4 ${c.this_po ? 'bg-pink-tint/40 shadow-pop' : 'bg-white'}`}>
            <div className="flex flex-wrap items-center gap-2 text-[14px] font-extrabold">
              <Scissors size={16} strokeWidth={2.6} />
              <span>Cut {ci + 1}: {c.from_batch} ({g(W)} mm, {kg(c.in_kg)})</span>
              <span className="text-fg2 font-semibold">· slitting order {c.conv_po}</span>
              {c.this_po && <span className="pw-chip bg-pink text-white">this order's roll</span>}
            </div>
            <div className="mt-2 space-y-1.5">
              {sets.map((x, si) => (
                <div key={si} className="flex items-center gap-2">
                  <div className="flex-1 flex h-7 rounded-md border-2 border-ink overflow-hidden text-[11px] font-extrabold">
                    {x.ws.map((w, k) => (
                      <div key={k} className={`${LANE[k % 4]} ${k % 4 === 2 ? 'text-ink' : 'text-white'} flex items-center justify-center border-r-2 border-ink last:border-r-0`}
                        style={{ width: `${(w / W) * 100}%` }}>{g(w)}</div>
                    ))}
                    {W - x.ws.reduce((a, b) => a + b, 0) > 0.5 && <div className="flex-1 bg-white flex items-center justify-center text-fg2" title="trim">trim</div>}
                  </div>
                  {x.times > 1 && <span className="text-[12px] font-extrabold w-10">× {x.times}</span>}
                </div>
              ))}
            </div>
            <div className="mt-3 grid md:grid-cols-2 gap-2">
              {c.rolls.map(r => (
                <div key={r.batch} className={`rounded-md border-2 px-3 py-2 text-[13px] leading-snug ${r.this_po ? 'border-pink bg-pink-tint' : 'border-ink/30 bg-white'}`}>
                  <div className="font-extrabold">{r.batch} <span className="text-fg2 font-semibold">· {g(r.width)} mm · {kg(r.made_kg)}</span></div>
                  <ul className="mt-1 space-y-0.5 font-semibold">
                    {r.uses.map((u, k) => (
                      <li key={k} className={u.this_po ? 'font-extrabold text-pink-shade' : ''}>
                        → {u.type === 'FG order' ? <>PO {u.po}</> : <>re-cut (order {u.po})</>} · {kg(u.kg)}
                        {u.type === 'FG order' && <span className="text-fg2 font-semibold"> · {String(u.what || '').slice(0, 40)}</span>}
                        {u.this_po && ' ← this order'}
                      </li>
                    ))}
                    {r.store_kg > 0.05 && <li className="text-fg2"><Package size={12} className="inline -mt-0.5" /> {kg(r.store_kg)} not used / in the store</li>}
                  </ul>
                </div>
              ))}
            </div>
          </div>
        )
      })}
    </div>
  )
}
