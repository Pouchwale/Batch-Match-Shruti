import { useState } from 'react'
import DataTable from '../components/DataTable'
import { Collapse, ErrorBox, Field, HowTo, Loading, PageHeader, SectionTitle, Stat } from '../components/ui'
import { date, int, kg, pct, useApi } from '../lib'

export default function IdealSizes() {
  const [mat, setMat] = useState('')
  const { data: d, error, loading } = useApi(`/api/ideal?material=${encodeURIComponent(mat)}`)
  return (
    <>
      <PageHeader color="yellow" eyebrow="Look back — what works best" title="Best roll sizes"
        sub="For each film, the roll widths that were cut with the least waste in the past. Use these when buying or planning." />
      <div className="px-6 md:px-10 py-8 space-y-8">
        {loading && !d ? <Loading /> : error ? <ErrorBox error={error} /> : (
          <>
            <HowTo steps={[
              'Pick a film from the list below (or click it in the table further down).',
              'Read the best big-roll width and the best small-roll widths for that film.',
              'Prefer these widths when you buy film or plan a cut.',
            ]} />
            <div className="space-y-6">
              <SectionTitle>Choose a film</SectionTitle>
              <Field label="Film (material)" className="max-w-md">
                <select className="pw-field" value={mat || d.material} onChange={e => setMat(e.target.value)}>
                  {d.materials.map(m => <option key={m}>{m}</option>)}
                </select>
              </Field>
              {d.row && (
                <div className="grid md:grid-cols-3 gap-4">
                  <Stat i={0} accent="pink" label="Best jumbo (big roll) width, mm" value={d.row.ideal_jumbo || '—'} />
                  <Stat i={1} accent="blue" label="Best baby (small roll) widths, mm"
                    value={(d.row.ideal_baby || '').length < 40 ? (d.row.ideal_baby || '—') : `${d.row.ideal_baby.split(',').length} widths`}
                    note={(d.row.ideal_baby || '').length >= 40 ? d.row.ideal_baby : null} />
                  <Stat i={2} accent="orange" label="Waste for this film" value={pct(d.row.scrap_pct)} note={`${int(d.row.orders)} orders · ${kg(d.row.in_kg)}`} />
                </div>
              )}
            </div>
            <DataTable tableKey="id_by_mat" title="All films — click one to choose it" onRowClick={r => setMat(r.in_materials)}
              isSelected={r => r.in_materials === (mat || d.material)} />
            <Collapse title="More details for this film" sub="Every roll width used, and cut plans that wasted nothing.">
              <div className="grid xl:grid-cols-2 gap-6">
                <DataTable tableKey="id_jumbo" params={{ material: d.material }} title="Jumbo roll widths" compact />
                <DataTable tableKey="id_baby" params={{ material: d.material }} title="Baby roll widths (≥ 200 mm)" compact />
              </div>
              <DataTable tableKey="id_plans" params={{ material: d.material }} title="Zero-waste cut plans" compact />
            </Collapse>
            <Collapse title="How is “best” decided?">
              <p className="text-[14px] font-semibold leading-relaxed">
                Worked out from {date(d.from)} to {date(d.to)}, {int(d.orders)} slitting orders. <b>Best jumbo width</b> = used in at least {d.min_orders} slitting
                orders of that film, with waste at or below the overall {pct(d.overall_pct)}. <b>Best baby-roll width</b> = at least {d.min_rolls} rolls of that
                film, cut in zero-waste orders at least as often as the average roll ({pct(d.baby_bench, 0)}). Widths listed most-used first.
              </p>
            </Collapse>
          </>
        )}
      </div>
    </>
  )
}
