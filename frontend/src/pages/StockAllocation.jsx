import { AnimatePresence, motion } from 'framer-motion'
import { ArrowRight, CheckCircle2, ChevronDown, Loader2, MousePointerClick, Package, RefreshCw, Tag, Wine, XCircle } from 'lucide-react'
import { useEffect, useState } from 'react'
import { CutDiagram } from '../components/charts'
import DataTable from '../components/DataTable'
import JobCards from '../components/JobCards'
import BuyList from '../components/BuyList'
import MakeStructures from '../components/MakeStructures'
import MaterialRules from '../components/MaterialRules'
import OpenWidths from './OpenWidths'
import { Card, Chip, Collapse, Drawer, ErrorBox, Field, HowTo, Loading, Note, PageHeader, Segmented, SectionTitle, Stat, Toggle, bounce, ease } from '../components/ui'
import { api, int, kg, mm, pct, post, useApi } from '../lib'

const VIEWS = [
  { value: 'cards', label: 'Job by job' }, { value: 'rolls', label: 'Cutting list' },
  { value: 'nc', label: 'Jobs without stock' },
]

export default function StockAllocation() {
  const [s, setS] = useState(null)
  const [err, setErr] = useState(null)
  const [source, setSource] = useState('api')
  const [nDemo, setNDemo] = useState(150)
  const [settings, setSettings] = useState(null)
  const [stamp, setStamp] = useState(0)        // bumps when a run finishes -> tables reload
  const load = () => api('/api/p2/state').then(d => { setS(d); setSettings(x => x || d.settings) }).catch(setErr)
  useEffect(() => { load() }, [])
  useEffect(() => {
    if (s?.status !== 'running') return
    const t = setTimeout(() => api('/api/p2/state').then(d => { setS(d); if (d.status !== 'running') setStamp(x => x + 1) }), 1000)
    return () => clearTimeout(t)
  }, [s])

  const sync = async () => { setErr(null); try { await post('/api/p2/sync', { source, n_demo: nDemo, settings }); load() } catch (e) { setErr(e) } }
  const rerun = async () => { setErr(null); try { await post('/api/p2/run', { settings }); load() } catch (e) { setErr(e) } }
  const running = s?.status === 'running'
  const [tab, setTabState] = useState(() => (window.location.hash.startsWith('#/open') || window.location.hash.includes('tab=widths') ? 'widths'
    : window.location.hash.includes('tab=buy') ? 'buy' : window.location.hash.includes('tab=structures') ? 'structures' : 'plan'))
  const setTab = t => { setTabState(t); window.history.replaceState(null, '', t === 'plan' ? '#/stock' : `#/stock?tab=${t}`) }

  return (
    <>
      <PageHeader color="pink" eyebrow="Plan ahead" title="Plan stock for jobs"
        sub="Step 1: the width every open job needs, from SAP. Step 2: which roll already in the store goes to which job, with as little film cut away as possible. Step 3: what to buy, and in which roll size. Step 4: which structures to make in bulk and keep in the store."
        right={tab !== 'widths' &&
          <div className="flex flex-col items-start gap-3">
            <Segmented size="sm" value={source} onChange={setSource} options={[{ value: 'api', label: 'Real data' }, { value: 'demo', label: 'Practice data' }]} />
            <motion.button whileTap={{ scale: 0.97 }} className="pw-btn pw-btn-yellow !text-[16px]" disabled={running || (source === 'api' && s && !s.api_configured)} onClick={sync}>
              {running ? <Loader2 size={18} className="animate-spin" /> : <RefreshCw size={18} strokeWidth={2.6} />}
              {running ? 'Working…' : 'Make the plan'}
            </motion.button>
          </div>
        } />
      <div className="px-6 md:px-10 pt-8">
        <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3 max-w-7xl">
          {[['widths', '1', 'Widths each job needs', 'B2B & Inside B2B from SAP'], ['plan', '2', 'Stock plan', 'Which stock roll goes to which job'],
            ['buy', '3', 'What to buy', 'Film and roll size, from past use'],
            ['structures', '4', 'Make structures', 'Laminates to make in bulk and keep in the store']].map(([v, n, t, h]) => (
            <button key={v} onClick={() => setTab(v)}
              className={`relative text-left rounded-md border-2 border-ink px-4 py-3 transition-all duration-fast ${tab === v ? 'bg-ink text-white shadow-pop' : 'bg-white hover:bg-yellow-tint shadow-md'}`}>
              <span className="flex items-center gap-3">
                <span className={`h-9 w-9 shrink-0 rounded-full border-2 flex items-center justify-center font-display font-black text-[18px] ${tab === v ? 'bg-yellow text-ink border-yellow' : 'bg-yellow border-ink'}`}>{n}</span>
                <span>
                  <span className="block font-extrabold text-[15px] leading-tight">{t}</span>
                  <span className={`block text-[12.5px] font-semibold ${tab === v ? 'text-white/80' : 'text-fg2'}`}>{h}</span>
                </span>
              </span>
            </button>
          ))}
        </div>
      </div>
      <AnimatePresence mode="wait">
      <motion.div key={tab} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.22, ease }}
        className="px-6 md:px-10 py-8 space-y-10">
        {tab === 'widths' ? <OpenWidths /> : tab === 'buy' ? <BuyTab s={s} err={err} running={running} stamp={stamp} />
          : tab === 'structures' ? <StructuresTab s={s} err={err} running={running} stamp={stamp} /> : <>
        <HowTo steps={[
          'Press the yellow “Make the plan” button at the top. It fetches today’s open jobs and the stock in the store.',
          'Open “Job by job” and click a job: for every layer you see the film it needs, the width and kg worked out, and the stock roll it gets.',
          'Open the “Cutting list” to see each stock roll, how to cut it and which job each piece goes to. Click a roll for a picture of the cut.',
          'Happy with it? Type your name at the bottom and press “Save this plan” so a manager can approve it.',
        ]} />
        {!s ? (err ? <ErrorBox error={err} /> : <Loading />) : (
          <>
            <StatusLine s={s} source={source} nDemo={nDemo} setNDemo={setNDemo} />
            <ErrorBox error={err} />
            {s.overview && <OverviewBlock ov={s.overview} ids={s.report_ids} />}

            {s.metrics && !running && <Results s={s} stamp={stamp} />}
            {s.metrics && running && <Loading label={s.step || 'Working'} />}
            {s.metrics && <Plans stamp={stamp} />}
            {s.synced && settings && <Settings settings={settings} setSettings={setSettings} onRun={rerun} running={running} />}
            <MaterialRules onRun={rerun} running={running} canRun={!!s.synced} />
            <Extras s={s} stamp={stamp} />
          </>
        )}
        </>}
      </motion.div>
      </AnimatePresence>
    </>
  )
}

function BuyTab({ s, err, running, stamp }) {
  return (
    <>
      <HowTo steps={[
        'Press the yellow “Make the plan” button at the top first: it reads today’s stock in the store.',
        'Each card is one film: how many rolls of which width to order from IMS, and the reasons in plain words. It is worked out from past use only, not from the open jobs.',
        'Change the number of days to keep stock for, then press “Work it out again”. Download the full list as CSV at the bottom.',
      ]} />
      {!s ? (err ? <ErrorBox error={err} /> : <Loading />)
        : running ? <Loading label={s.step || 'Working'} />
          : s.status === 'error' ? <Note tone="error">{s.message}</Note>
            : !s.synced ? (
              <Card className="p-8 text-center">
                <div className="pw-display text-[28px]">Press “Make the plan” first</div>
                <p className="mt-2 text-[15px] font-semibold text-fg2">The buy list compares past use with the stock the store holds today.</p>
              </Card>
            ) : <BuyList stamp={stamp} />}
    </>
  )
}

function StructuresTab({ s, err, running, stamp }) {
  return (
    <>
      <HowTo steps={[
        'Press the yellow “Make the plan” button at the top first: it reads today’s stock in the store.',
        'Each card is one structure (ready-made laminate): how many kg to laminate, at which jumbo width, and which films go into it.',
        'The list comes from how jobs used each structure before and how it was laminated before — not from the open jobs. Make it ahead and keep it in the store.',
        'Then press “Re-run the plan” on step 2: the open jobs take the structure from the store.',
      ]} />
      {!s ? (err ? <ErrorBox error={err} /> : <Loading />)
        : running ? <Loading label={s.step || 'Working'} />
          : s.status === 'error' ? <Note tone="error">{s.message}</Note>
            : !s.synced ? (
              <Card className="p-8 text-center">
                <div className="pw-display text-[28px]">Press “Make the plan” first</div>
                <p className="mt-2 text-[15px] font-semibold text-fg2">The structure list compares past use with the structures the store holds today.</p>
              </Card>
            ) : <MakeStructures stamp={stamp} />}
    </>
  )
}

function StatusLine({ s, source, nDemo, setNDemo }) {
  const sy = s.last_sync || {}
  return (
    <div className="space-y-4">
      {source === 'api' && !s.api_configured && (
        <Note tone="warn">Real data is not connected yet — ask the person who set up this system to add the API details. Until then, choose <b>Practice data</b> at the top to try it out.</Note>
      )}
      {source === 'demo' && (
        <div className="flex flex-wrap items-end gap-4">
          <Field label="How many recent orders to treat as open jobs" className="w-72">
            <input type="number" min={20} max={400} step={10} className="pw-field" value={nDemo} onChange={e => setNDemo(+e.target.value)} />
          </Field>
          <Note tone="warn" className="flex-1 min-w-[280px]">PRACTICE DATA — made from old orders in the data file. Use it to learn the screen, not to issue real rolls.</Note>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2 text-[13px] font-bold">
        <span className="pw-micro mr-1">Data last fetched</span>
        {Object.keys(sy).length ? Object.entries(sy).map(([k, v]) => <Chip key={k} color="white">{k.replace('_', ' & ')}: {v.at.replace('T', ' ')} · {int(v.records)}</Chip>)
          : <span className="text-fg2">not yet</span>}
        {s.source && <Chip color="yellow">Showing: {s.source === 'api' ? 'Real data' : 'Practice data'}</Chip>}
      </div>
      <AnimatePresence>
        {s.status === 'running' && (
          <motion.div initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} className="pw-card p-4 flex items-center gap-4">
            <motion.img src="/spark-yellow.svg" alt="" className="h-9 w-9" animate={{ rotate: 360 }} transition={{ duration: 2, repeat: Infinity, ease: 'linear' }} />
            <div className="flex-1">
              <div className="font-extrabold text-[15px]">{s.step || 'Working'}…</div>
              <div className="mt-2 h-2.5 rounded-full border-2 border-ink overflow-hidden">
                <motion.div className="h-full bg-pink w-1/3" animate={{ x: ['-100%', '300%'] }} transition={{ duration: 1.4, repeat: Infinity, ease: 'easeInOut' }} />
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
      {s.status === 'error' && <Note tone="error">{s.message}</Note>}
      {!s.synced && s.status !== 'running' && (
        <Card className="p-8 text-center">
          <div className="pw-display text-[28px]">Press “Make the plan” to start</div>
          <p className="mt-2 text-[15px] font-semibold text-fg2">It takes under a minute. Nothing is issued or ordered — it only shows a suggestion.</p>
        </Card>
      )}
    </div>
  )
}

const PART_ICON = { Pouch: Package, Label: Tag, Sleeve: Wine }
const PART_BG = { Pouch: 'bg-pink', Label: 'bg-blue', Sleeve: 'bg-orange' }

function OverviewBlock({ ov, ids }) {
  return (
    <section>
      <SectionTitle sub="Film in the store and open jobs, per product line. Only pouch film is planned below.">What we have and what we need</SectionTitle>
      <div className="grid md:grid-cols-3 gap-5">
        {ov.cards.map((c, i) => {
          const Icon = PART_ICON[c.part]
          return (
            <motion.div key={c.part} initial={{ y: 16, opacity: 0 }} animate={{ y: 0, opacity: 1 }} transition={{ delay: i * 0.06, duration: 0.36, ease: bounce }}
              className="pw-card p-5 flex items-center gap-5">
              <span className={`h-[72px] w-[72px] shrink-0 rounded-full border-2 border-ink ${PART_BG[c.part]} text-white flex items-center justify-center`}>
                <Icon size={32} strokeWidth={2.4} />
              </span>
              <div className="min-w-0">
                <div className="pw-display text-[22px]">{c.part}</div>
                <div className="font-display font-black text-[30px] leading-none tnum mt-1">{kg(c.stock_kg)}</div>
                <div className="text-[13px] font-bold text-fg2 mt-1">{c.open_jobs == null ? 'open jobs not fetched' : `${int(c.open_jobs)} open jobs`}</div>
              </div>
            </motion.div>
          )
        })}
      </div>
      <div className="mt-6">
        <Collapse title="See the full stock and job lists">
          <div className="grid xl:grid-cols-2 gap-6">
            <DataTable data={ov.stock} title={`Stock — ${ids.stock} (quantity > 0)`} compact />
            <DataTable data={ov.jobs} title={`Open jobs — ${ids.jobs} & ${ids.label_sleeve}`} compact />
          </div>
        </Collapse>
      </div>
    </section>
  )
}

function Settings({ settings, setSettings, onRun, running }) {
  const set = (k, v) => setSettings(x => ({ ...x, [k]: v }))
  const [adv, setAdv] = useState(false)
  return (
    <Collapse title="Change the planning rules (optional)" sub="Most people never need this. Change a rule, then press “Re-run the plan”.">
      <div className="flex flex-wrap items-start justify-between gap-6">
        <div className="grid md:grid-cols-2 gap-x-10 gap-y-5 flex-1 min-w-[300px]">
          <Toggle checked={settings.no_waste} onChange={v => set('no_waste', v)} label="Issue rolls close to the required width"
            help="1st choice: a roll at most the limit wider than needed. 2nd choice: a cut that leaves a reusable roll ≥ 200 mm. Never a 16–199 mm strip." />
          <Toggle checked={settings.one_cut} onChange={v => set('one_cut', v)} label="One knife setting per roll"
            help="Each roll is slit one way across its full width. If a job needs only part of the roll, the rest stays a full-width roll." />
          <Field label="Max wider than required (mm)">
            <input type="number" min={0} max={50} className="pw-field max-w-[140px]" value={settings.edge_mm} disabled={!settings.no_waste}
              onChange={e => set('edge_mm', +e.target.value)} />
          </Field>
          <Field label="Max lanes per roll (knives)">
            <input type="number" min={1} max={20} className="pw-field max-w-[140px]" value={settings.max_lanes} onChange={e => set('max_lanes', +e.target.value)} />
          </Field>
        </div>
        <motion.button whileTap={{ scale: 0.97 }} className="pw-btn pw-btn-pink" disabled={running} onClick={onRun}>
          <RefreshCw size={16} strokeWidth={2.6} /> Re-run the plan
        </motion.button>
      </div>
      <button className="mt-5 pw-micro inline-flex items-center gap-1 hover:text-pink-shade" onClick={() => setAdv(a => !a)}>
        Advanced: priorities (managers only) <motion.span animate={{ rotate: adv ? 180 : 0 }}><ChevronDown size={14} strokeWidth={3} /></motion.span>
      </button>
      <AnimatePresence initial={false}>
        {adv && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
            <div className="grid grid-cols-2 md:grid-cols-6 gap-4 pt-4">
              {[['unmet', 'Unmet demand'], ['waste', 'Unusable trim'], ['purchase', 'New purchase'], ['remnant', 'Reusable remnant'], ['surplus', 'Surplus lanes'], ['roll', 'Fewer rolls per job']].map(([k, l]) => (
                <Field key={k} label={l}>
                  <input type="number" min={0} step={0.1} className="pw-field" value={settings.weights[k]}
                    onChange={e => set('weights', { ...settings.weights, [k]: +e.target.value })} />
                </Field>
              ))}
            </div>
            <p className="text-[12.5px] font-semibold text-fg2 mt-3">Cost per kg in the optimiser: fulfil jobs ≫ avoid unusable trim &gt; avoid unused remnants &gt; avoid surplus rolls. “Fewer rolls per job”: cost of each extra stock roll used — 0.01 = only when the waste is equal; 1 ≈ accept 0.2 kg more waste to save one roll; 5 ≈ 1 kg.</p>
          </motion.div>
        )}
      </AnimatePresence>
    </Collapse>
  )
}

function Results({ s, stamp }) {
  const m = s.metrics, p = s.position
  const [view, setView] = useState('cards')
  const [roll, setRoll] = useState(null)
  const better = m.hist_pct != null && m.now_pct != null ? m.hist_pct - m.now_pct : null
  return (
    <section className="space-y-8">
      <SectionTitle>The plan</SectionTitle>
      <div className="grid sm:grid-cols-3 gap-4">
        <Stat i={0} accent="yellow" label="Film the open jobs need" value={kg(m.required_kg)} note={`${int(m.jobs)} jobs`} />
        <Stat i={1} accent="blue" label="Can come from the store" value={pct(m.covered_pct, 0)} note={`${kg(m.covered_kg)} from ${int(m.rolls)} stock rolls`} />
        <Stat i={2} accent="pink" label="Not in the store" value={kg(m.not_covered_kg)} note={`${int(m.not_covered_layers)} job layers — the reason is on each job card`} />
      </div>

      <div className="grid lg:grid-cols-[1fr_1.4fr] gap-6">
        <motion.div initial={{ scale: 0.96, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} transition={{ duration: 0.36, ease: bounce }}
          className="rounded-md border-2 border-ink bg-pink text-white p-6 shadow-yel">
          <div className="pw-eyebrow text-white">Film wasted with this plan</div>
          <div className="font-display font-black text-[72px] leading-none tnum mt-3">{pct(m.waste_pct)}</div>
          <div className="text-[19px] font-bold mt-3">{kg(m.waste_kg, 1)} cut away out of {kg(m.issue_kg)} taken from the store</div>
          {m.all_materials != null && <div className="text-[14px] font-bold mt-2 text-white/90">All {m.all_materials} films in this plan</div>}
        </motion.div>
        <Card className="p-6 flex flex-col justify-between gap-5">
          <div>
            <div className="pw-micro text-fg2">Before (past orders) → with this plan · only the {m.hist_materials} films that were cut before</div>
            <div className="mt-3 flex items-center gap-4 flex-wrap">
              <span className="font-display font-black text-[44px] leading-none tnum text-fg2 line-through decoration-[3px] decoration-orange">{pct(m.hist_pct)}</span>
              <ArrowRight size={34} strokeWidth={2.6} />
              <span className="font-display font-black text-[56px] leading-none tnum">{pct(m.now_pct)}</span>
              {better != null && <Chip color={better >= 0 ? 'yellow' : 'pinkTint'}>{better >= 0 ? '−' : '+'}{Math.abs(better * 100).toFixed(2)} pp</Chip>}
            </div>
          </div>
          <p className="text-[13px] font-semibold text-fg2 leading-relaxed">
            Lower is better. Pieces 200 mm or wider go back to the store and are not counted as waste.
            {m.new_materials > 0 && <> Why {pct(m.now_pct)} here and {pct(m.waste_pct)} on the left: {m.new_materials} film{m.new_materials > 1 ? 's' : ''} in
              this plan ({m.new_names.join(', ')} — {kg(m.new_issue_kg)}) {m.new_materials > 1 ? 'were' : 'was'} never cut before, so there is no past figure to
              compare {m.new_materials > 1 ? 'them' : 'it'} with. {m.new_materials > 1 ? 'They are' : 'It is'} left out here; {m.new_materials > 1 ? 'their' : 'its'} waste
              is {pct(m.new_pct)} ({kg(m.new_waste_kg, 1)}). All films together = {pct(m.waste_pct)}.</>}
          </p>
        </Card>
      </div>

      <div className="space-y-5">
        <Segmented options={VIEWS} value={view} onChange={setView} />
        {view === 'cards' && (
          <>
            <div className="flex items-center gap-2 text-[13px] font-extrabold">
              <MousePointerClick size={16} strokeWidth={2.6} className="text-pink" /> One card per open job, earliest due first. Click a job to see each layer: film needed → width → kg → stock roll.
            </div>
            <JobCards stamp={stamp} />
          </>
        )}
        {view === 'rolls' && (
          <>
            <div className="flex items-center gap-2 text-[13px] font-extrabold">
              <MousePointerClick size={16} strokeWidth={2.6} className="text-pink" /> One line per stock roll. Click a roll to see a picture of the cut and where every piece goes.
            </div>
            <DataTable key={stamp} tableKey="p2_rolls" title="Stock rolls used" onRowClick={r => setRoll(r.batch_no)} isSelected={r => r.batch_no === roll} />
          </>
        )}
        {view === 'nc' && (
          <>
            <p className="text-[13px] font-semibold text-fg2">These jobs could not be covered from the store: no roll of the right film is wide enough, or more than 2 rolls would be needed. The reason is on each job card. Film is bought ahead from past use (step 3) and structures are made ahead (step 4), not for these jobs.</p>
            <DataTable key={stamp} tableKey="p2_notcovered" title="Not covered by stock" emptyText="Every open job layer is covered by stock." />
          </>
        )}
      </div>
      <Drawer open={!!roll} onClose={() => setRoll(null)} eyebrow="How to cut this stock roll" title={roll || ''} color="blue">
        {roll && <RollDetail key={roll} batch={roll} />}
      </Drawer>
    </section>
  )
}

const FLOW_COLS = [
  { key: 'cut', label: 'Cut', fmt: 'int' }, { key: 'piece', label: 'Piece (mm)', fmt: 'mm' }, { key: 'goes_to', label: 'Goes to', fmt: 'text' }, { key: 'due', label: 'Due', fmt: 'date' },
  { key: 'fg_name', label: 'FG item', fmt: 'text' }, { key: 'layer_name', label: 'Layer', fmt: 'layer' }, { key: 'material', label: 'Material', fmt: 'text' },
  { key: 'job_needs', label: 'Job needs (mm)', fmt: 'mm' }, { key: 'required_kg', label: 'Required kg', fmt: 'kg2' },
  { key: 'issue_kg', label: 'Kg to issue', fmt: 'kg2' }, { key: 'note', label: 'Note', fmt: 'wide' },
]
const KIND_ROW = { po: 'bg-blue-tint/40', store: 'bg-pink-tint/50', waste: 'bg-orange-tint/60', unslit: 'bg-yellow-tint/70' }

function RollDetail({ batch }) {
  const { data: d, error, loading } = useApi(`/api/p2/roll?batch=${encodeURIComponent(batch)}`)
  if (loading) return <Loading />
  if (error) return <ErrorBox error={error} />
  const r = d.info
  return (
    <div className="space-y-8">
      <div className="flex flex-wrap gap-2">
        <Chip color="yellow">{r.roll_type} roll</Chip><Chip>{r.material}</Chip><Chip>{mm(r.roll_width)}</Chip><Chip>{kg(r.free_kg, 1)} in stock</Chip>
      </div>
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
        <Stat i={0} accent="yellow" label="Roll width" value={mm(r.roll_width)} />
        <Stat i={1} accent="yellow" label="Kg in stock" value={kg(r.free_kg, 1)} />
        <Stat i={2} accent="blue" label="Kg to issue" value={kg(r.issue_kg, 1)} />
        <Stat i={3} accent="blue" label="Production orders served" value={int(r.jobs)} />
        <Stat i={4} small accent="pink" label="Left after slitting" value={(r.leftover || '—').split(';')[0]} />
      </div>
      <Card className="p-5">
        <div className="pw-micro mb-1">The cut, to scale</div>
        <h3 className="pw-display text-[22px] mb-5">{r.flow}</h3>
        <CutDiagram segments={d.segments} width={r.roll_width} />
      </Card>
      {d.info.n_cuts > 1 && <Note>This roll is slit in {d.info.n_cuts} parts along its length with different knife settings: the first part one way, the next part another way, until each job's kg is reached.</Note>}
      <div>
        <SectionTitle sub="Kg to issue for a piece = its required kg plus its share of the trim (each piece runs the full roll length). A leftover of 200 mm or more goes back to the store.">Where every piece goes</SectionTitle>
        <DataTable data={{ columns: FLOW_COLS, rows: d.flow }} title="Flow" rowClass={x => KIND_ROW[x.kind]} pageSize={50} />
      </div>
      {r.where_next && r.where_next !== '-' && (
        <Card className="p-5">
          <div className="pw-micro mb-2">Where to use the leftover</div>
          <ul className="space-y-1.5">{r.where_next.split(' | ').map((w, i) => (
            <li key={i} className="flex gap-2.5 text-[14px] font-semibold"><span className="mt-[9px] h-2 w-2 shrink-0 rounded-full bg-pink" />{w}</li>
          ))}</ul>
        </Card>
      )}
    </div>
  )
}

function Extras({ s, stamp }) {
  const n = s.notes || {}
  return (
    <section className="space-y-4">
      <SectionTitle sub="Extra tables for checking the numbers. You don't need these for everyday use.">More details (optional)</SectionTitle>
      {s.metrics && (
        <Collapse title="Totals per stock roll and per film">
          <DataTable key={stamp} tableKey="p2_perroll" title="Per stock roll" />
          <DataTable key={stamp} tableKey="p2_permat" title="Per film (material)" />
        </Collapse>
      )}
      {s.metrics && (
        <Collapse title="Before vs with this plan, per film" sub="Today's waste against each film's own past figures.">
          <DataTable key={stamp} tableKey="p2_hist_now" title="History vs now" compact />
        </Collapse>
      )}
      <Collapse title="How much film we lost in the past year" sub="By weight and by width.">
        <DataTable data={{ columns: [{ key: 'measure', label: 'Measure', fmt: 'text' }, { key: 'kg', label: 'By weight (kg %)', fmt: 'pct' },
          { key: 'mm', label: 'By width (mm %)', fmt: 'pct' }, { key: 'how', label: 'How', fmt: 'wide' }], rows: s.history }} title="Baseline" compact />
        <DataTable tableKey="p2_hist_materials" title="Highest-waste materials" compact pageSize={15} />
      </Collapse>
      {s.synced && (
        <Collapse title="How each job's width and kg are worked out"
          sub={n.layer_rows != null ? `${int(n.open_pos)} open POs → ${int(n.jobs_need_film)} still need film (${int(n.layer_rows)} layer rows) · ${int(n.film_rows)} film stock rows of ${int(n.stock_rows)}` : undefined}>
          <ul className="space-y-2 text-[14px] font-semibold leading-relaxed">
            <li><b>Film needed (RM):</b> the Layer 1–4 Material and Thick (mic) of the job in the ERP open-jobs report.</li>
            <li><b>Layer name:</b> layer 1 = Printing, layer 2 = Barrier, layer 3 and after = Sealant. A pre-laminated film covering two layers shows both names.</li>
            <li><b>Required width:</b> printing layer = CEILING(B2B, 10); barrier and sealant layers = CEILING(Inside B2B, 10) + 10. The report has no Inside B2B:
              it is taken from past orders of the same FG, otherwise estimated as B2B − 18 mm.
              {n.layer_rows != null && ` ${int(n.rule_rows)} of ${int(n.layer_rows)} layer rows use these formulas.`}</li>
            <li><b>Required kg</b> = Layer N Weight × Open Order Qty %. All stock with quantity &gt; 0 is free (the stock report has no reserved quantities).</li>
          </ul>
          {s.skipped && <DataTable data={{ columns: [{ key: 'reason', label: 'Left out because', fmt: 'text' }, { key: 'rows', label: 'Rows', fmt: 'int' },
            { key: 'jobs', label: 'Jobs (first 15)', fmt: 'wide' }], rows: s.skipped }} title="Jobs / layers left out" compact />}
        </Collapse>
      )}
      {s.data_check && (
        <Collapse title="Data check" sub={`${int(s.data_check.jobs_used)} of ${int(s.data_check.jobs_rows)} job rows and ${int(s.data_check.stock_used)} of ${int(s.data_check.stock_rows)} stock rows usable — nothing filled in or guessed.`}>
          <div className="grid xl:grid-cols-2 gap-5">
            <DataTable data={{ columns: [{ key: 'problem', label: 'Job problem', fmt: 'text' }, { key: 'rows', label: 'Rows', fmt: 'int' }], rows: s.data_check.job_problems }} title="Jobs" compact emptyText="No problems." />
            <DataTable data={{ columns: [{ key: 'problem', label: 'Stock problem', fmt: 'text' }, { key: 'rows', label: 'Rows', fmt: 'int' }], rows: s.data_check.stock_problems }} title="Stock" compact emptyText="No problems." />
          </div>
        </Collapse>
      )}
      {s.position && s.position.short_sizes > 0 && (
        <Collapse title="Shortage by film and width" sub={`${kg(s.position.short_kg)} the free stock cannot cover, over ${s.position.short_sizes} width sizes.`}>
          <DataTable key={stamp} tableKey="p2_short" title="Shortage" compact />
        </Collapse>
      )}
      <Collapse title="History of changes" sub="Every data fetch, plan and approval, newest first.">
        <DataTable key={stamp} tableKey="p2_audit" title="Audit log" compact />
      </Collapse>
    </section>
  )
}

function Plans({ stamp }) {
  const [who, setWho] = useState('')
  const [appr, setAppr] = useState('')
  const [pick, setPick] = useState(null)
  const [msg, setMsg] = useState(null)
  const [n, setN] = useState(0)
  const plans = useApi(`/api/table/p2_plans?size=200&_=${n}-${stamp}`)
  const rows = plans.data?.rows || []
  const save = async () => {
    try { const r = await post('/api/p2/plans', { who }); setMsg({ tone: 'ok', t: `Saved as plan ${r.plan_id} — awaiting approval. Nothing is issued or ordered automatically.` }); setN(x => x + 1) }
    catch (e) { setMsg({ tone: 'error', t: e.message }) }
  }
  const decide = async status => {
    try { await post(`/api/p2/plans/${pick}/status`, { status, who: appr }); setN(x => x + 1); setMsg({ tone: 'ok', t: `Plan ${pick} ${status.toLowerCase()} by ${appr}.` }) }
    catch (e) { setMsg({ tone: 'error', t: e.message }) }
  }
  const picked = rows.find(r => r.plan_id === pick)
  return (
    <section className="space-y-5">
      <SectionTitle sub="Save this plan so a manager can approve it. Nothing is issued or ordered automatically.">Save the plan</SectionTitle>
      <Card className="p-5 flex flex-wrap items-end gap-4">
        <Field label="Your name" className="w-72"><input className="pw-field" value={who} onChange={e => setWho(e.target.value)} placeholder="Name" /></Field>
        <button className="pw-btn pw-btn-pink" disabled={!who.trim()} onClick={save}>Save this plan</button>
      </Card>
      {msg && <Note tone={msg.tone}>{msg.t}</Note>}
      {rows.length > 0 && (
        <>
          <DataTable data={plans.data} title="Saved plans — click one to decide" onRowClick={r => setPick(r.plan_id)} isSelected={r => r.plan_id === pick} compact />
          {picked && (
            <Card className="p-5 flex flex-wrap items-end gap-4">
              <div className="mr-4"><div className="pw-micro">Plan</div><div className="font-extrabold text-[15px]">{picked.plan_id}</div></div>
              <Field label="Approver name" className="w-64"><input className="pw-field" value={appr} onChange={e => setAppr(e.target.value)} /></Field>
              <button className="pw-btn pw-btn-yellow" disabled={!appr.trim()} onClick={() => decide('Approved')}><CheckCircle2 size={16} strokeWidth={2.6} /> Approve</button>
              <button className="pw-btn pw-btn-outline" disabled={!appr.trim()} onClick={() => decide('Rejected')}><XCircle size={16} strokeWidth={2.6} /> Reject</button>
            </Card>
          )}
          {picked?.status === 'Approved' && <Feedback pid={picked.plan_id} />}
        </>
      )}
    </section>
  )
}

function Feedback({ pid }) {
  const { data, error, loading } = useApi(`/api/p2/plans/${pid}/feedback`)
  if (loading) return <Loading />
  if (error) return <ErrorBox error={error} />
  return (
    <div className="space-y-3">
      <p className="text-[13px] font-semibold text-fg2">Actual = slitting orders and FG issues dated on or after {data.since} in the loaded ERP file, for the plan's materials. Load a newer export to see the result.</p>
      <DataTable data={data} title="Actual vs predicted" compact />
    </div>
  )
}
