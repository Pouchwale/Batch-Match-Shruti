import { useState } from 'react'
import { HBars } from '../components/charts'
import DataTable from '../components/DataTable'
import { Card, Collapse, HowTo, PageHeader, Segmented, SectionTitle } from '../components/ui'
import { useApi } from '../lib'
import { Stage1Rules } from './Overview'

const VIEWS = [
  { value: 'material', label: 'By film' },
  { value: 'combo', label: 'By cut plan' },
  { value: 'order', label: 'By order' },
]

export default function Slitting() {
  const [view, setView] = useState('material')
  const chart = useApi(view === 'material' ? '/api/chart/slit_material' : null)
  return (
    <>
      <PageHeader color="blue" eyebrow="Look back — past orders" title="Cutting waste"
        sub="Only one thing counts as waste here: a small roll narrower than 200 mm left over when a big roll is cut." />
      <div className="px-6 md:px-10 py-8 space-y-8">
        <HowTo steps={[
          'When a big (jumbo) roll is cut into smaller (baby) rolls, any baby roll narrower than 200 mm cannot be used — that is the waste.',
          'Choose how to look at it: by film, by cut plan (the widths cut from one big roll) or by single order.',
          'The worst cases are at the top of each list.',
        ]} />
        <Collapse title="How is this worked out?"><Stage1Rules /></Collapse>
        <Segmented options={VIEWS} value={view} onChange={setView} />
        {view === 'material' && (
          <>
            <Card className="p-5">
              <h3 className="pw-display text-[22px] mb-1">Which films waste the most?</h3>
              <p className="text-[13px] font-semibold text-fg2 mb-4">Top 12 films. Average width of unusable rolls (under 200 mm) per big roll — longer bar = more waste.</p>
              {chart.data && <HBars data={chart.data} fmt={v => `${Math.round(v)} mm`} color="#149EDA" />}
            </Card>
            <DataTable tableKey="s1_material" title="All films" />
          </>
        )}
        {view === 'combo' && (
          <>
            <SectionTitle sub="The roll widths cut from one big roll, worst first. Avoid these cut plans.">Cut plans that leave a roll under 200 mm</SectionTitle>
            <DataTable tableKey="s1_combo" title="Slitting combinations" />
          </>
        )}
        {view === 'order' && (
          <>
            <SectionTitle sub="Single cutting orders that left a roll under 200 mm, worst first.">Orders with waste</SectionTitle>
            <DataTable tableKey="s1_orders" title="Slitting orders" />
          </>
        )}
        <Collapse title="How sure are we about each cut plan?" sub="For checking only — some orders had to be pieced together from several big rolls.">
          <p className="text-[13px] font-semibold text-fg2">Exact = the small rolls fit one big roll exactly. Inferred = pieced together from rolls of several big rolls. Invalid = the widths booked add up to more than the big roll; only rolls under 200 mm are counted.</p>
          <DataTable tableKey="s1_cert" title="Cut plan certainty" compact />
        </Collapse>
      </div>
    </>
  )
}
