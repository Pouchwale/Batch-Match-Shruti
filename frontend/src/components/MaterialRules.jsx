import { Plus, RefreshCw, Save, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, post } from '../lib'
import { Collapse, ErrorBox, Field, Note, Toggle } from './ui'

/** Plant material rules: ideal microns per film, China PET in layer 2, foil structure in 4-layer jobs, making structures.
 *  Saved on the server; they apply the next time the plan is made or re-run. */
export default function MaterialRules({ onRun, running, canRun }) {
  const [r, setR] = useState(null)
  const [rows, setRows] = useState([])
  const [err, setErr] = useState(null)
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  const fill = d => { setR(d); setRows(Object.entries(d.ideal_mic || {}).map(([film, sizes]) => ({ film, sizes: sizes.join(', ') }))) }
  useEffect(() => { api('/api/p2/rules').then(fill).catch(setErr) }, [])
  if (!r) return err ? <ErrorBox error={err} /> : null
  const set = (k, v) => setR(x => ({ ...x, [k]: v }))
  const save = async (andRun) => {
    setBusy(true); setErr(null); setMsg(null)
    try {
      const ideal_mic = Object.fromEntries(rows.filter(x => x.film.trim()).map(x => [x.film.trim(), x.sizes]))
      const d = await post('/api/p2/rules', { ...r, ideal_mic })
      fill(d)
      setMsg(andRun ? 'Saved — re-running the plan with these rules.' : 'Saved. They apply the next time you make or re-run the plan.')
      if (andRun) onRun()
    } catch (e) { setErr(e) } finally { setBusy(false) }
  }
  return (
    <Collapse title="Material rules (ideal microns, China PET, foil, structures)" sub="Plant rules for which film is issued. Change them here, save, and re-run the plan.">
      <div className="space-y-6">
        <div>
          <div className="pw-micro mb-2">Ideal thickness — a job asking for another micron gets the nearest ideal one</div>
          <div className="space-y-2 max-w-2xl">
            {rows.map((x, i) => (
              <div key={i} className="flex flex-wrap items-center gap-2">
                <input className="pw-field !py-2 w-56" placeholder="Film, e.g. natural ldpe" value={x.film}
                  onChange={e => setRows(rs => rs.map((y, j) => (j === i ? { ...y, film: e.target.value } : y)))} />
                <input className="pw-field !py-2 flex-1 min-w-[200px]" placeholder="Ideal microns, e.g. 30, 55, 75, 85, 110" value={x.sizes}
                  onChange={e => setRows(rs => rs.map((y, j) => (j === i ? { ...y, sizes: e.target.value } : y)))} />
                <button className="pw-btn pw-btn-outline pw-btn-sm !px-2" aria-label="Remove" onClick={() => setRows(rs => rs.filter((_, j) => j !== i))}><Trash2 size={14} /></button>
              </div>
            ))}
            <button className="pw-btn pw-btn-outline pw-btn-sm" onClick={() => setRows(rs => [...rs, { film: '', sizes: '' }])}><Plus size={14} /> Add a film</button>
          </div>
          <p className="text-[12.5px] font-semibold text-fg2 mt-2 max-w-3xl">
            Film name as the plan writes it without the micron: <b>natural ldpe</b>, <b>milky ldpe</b>, <b>metpet</b>, <b>pet</b>, <b>matte bopp</b>…
            Example: Natural LDPE 30, 55, 75, 85, 110 → a job asking 60 mic gets 55 mic; the kg is adjusted to the thickness (same metres).
          </p>
          <Field label="Never change the micron by more than" className="mt-3 w-72">
            <div className="flex items-center gap-2">
              <input type="number" min={0} max={100} className="pw-field max-w-[110px]" value={r.max_mic_change} onChange={e => set('max_mic_change', +e.target.value)} />
              <span className="font-bold text-[13px]">mic</span>
            </div>
          </Field>
        </div>
        <div>
          <div className="pw-micro mb-2">Extra metres issued on top of what the job needs</div>
          <div className="flex flex-wrap gap-6">
            <Field label="Printing layer (layer 1): after every">
              <div className="flex items-center gap-2">
                <input type="number" min={1} step={50} className="pw-field max-w-[110px]" value={r.printing_extra_every_m} onChange={e => set('printing_extra_every_m', +e.target.value)} />
                <span className="font-bold text-[13px]">m needed, add</span>
                <input type="number" min={0} step={10} className="pw-field max-w-[90px]" value={r.printing_extra_add_m} onChange={e => set('printing_extra_add_m', +e.target.value)} />
                <span className="font-bold text-[13px]">m more</span>
              </div>
            </Field>
            <Field label="Every other layer">
              <div className="flex items-center gap-2">
                <input type="number" min={0} step={10} className="pw-field max-w-[130px]" value={r.extra_m_other} onChange={e => set('extra_m_other', +e.target.value)} />
                <span className="font-bold text-[13px]">m</span>
              </div>
            </Field>
          </div>
          <p className="text-[12.5px] font-semibold text-fg2 mt-2">Printing layer: every full {r.printing_extra_every_m} m the job needs adds {r.printing_extra_add_m} m (a job needing {r.printing_extra_every_m * 5} m gets +{r.printing_extra_add_m * 5} m; one needing {r.printing_extra_every_m - 1} m gets nothing). Other layers: a flat extra. Extra kg = metres × width (mm) × GSM ÷ 1,000,000. A structure (laminated roll) gets the extra once.</p>
        </div>
        <div className="grid md:grid-cols-2 gap-x-10 gap-y-5">
          <Toggle checked={r.china_pet_layer2} onChange={v => set('china_pet_layer2', v)} label="Layer 2 PET is always China PET"
            help="Plain PET in layer 2 is issued only from China PET stock." />
          <Field label="Urgent = due within (days)">
            <input type="number" min={0} max={60} className="pw-field max-w-[110px]" value={r.urgent_days} onChange={e => set('urgent_days', +e.target.value)} />
            <span className="block text-[12px] font-semibold text-fg2 mt-1">An urgent job may get China PET cut with more edge waste when no roll fits without waste.</span>
          </Field>
          <Toggle checked={r.foil_structure_4layer} onChange={v => set('foil_structure_4layer', v)} label="4-layer jobs: foil only as a foil structure"
            help="Foil in layer 2 or 3 is issued as a foil structure (laminated with its neighbour), never as plain foil." />
        </div>
        <ErrorBox error={err} />
        {msg && <Note tone="ok">{msg}</Note>}
        <div className="flex flex-wrap gap-3">
          <button className="pw-btn pw-btn-outline" disabled={busy} onClick={() => save(false)}><Save size={16} strokeWidth={2.6} /> Save rules</button>
          {canRun && <button className="pw-btn pw-btn-pink" disabled={busy || running} onClick={() => save(true)}><RefreshCw size={16} strokeWidth={2.6} /> Save and re-run the plan</button>}
        </div>
      </div>
    </Collapse>
  )
}
