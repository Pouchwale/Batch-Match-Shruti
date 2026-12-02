import { Bars } from '../components/charts'
import { ArrowRight } from 'lucide-react'
import { Card, Collapse, ErrorBox, HowTo, Loading, PageHeader, Rule, Stat } from '../components/ui'
import { int, kg, pct, useApi } from '../lib'

export function Stage1Rules() {
  return (
    <ul className="space-y-1.5">
      <Rule color="blue">Only a baby roll <b>narrower than 200 mm</b> after slitting is waste. Nothing else counts.</Rule>
      <Rule color="blue">Waste kg = input kg × width of the baby rolls under 200 mm ÷ jumbo width. Example: 970 → 450 + 350 + 150 → the 150 mm roll is waste → 15.5% of the input kg.</Rule>
    </ul>
  )
}

export function Stage2Rules({ minB2b = 50, gap = 18 }) {
  return (
    <ul className="space-y-1.5">
      <Rule color="orange">Printing layer = B2B rounded up to the next 10 mm. Barrier and sealant layers = Inside B2B rounded up to the next 10 mm, + 10 mm.</Rule>
      <Rule color="orange">Per roll issue: required kg = issued kg × required width ÷ issued width (issued kg if the roll is narrower); extra kg = issued kg − required kg.</Rule>
      <Rule color="orange">Inside B2B blank or below {minB2b} mm is taken as B2B − {gap} mm. A B2B below {minB2b} mm is treated as missing.</Rule>
    </ul>
  )
}

export default function Overview({ go }) {
  const { data, error, loading } = useApi('/api/summary')
  return (
    <>
      <PageHeader color="pink" eyebrow="Home" title="How much film do we lose?"
        sub="Film is lost in two ways: small rolls under 200 mm left over when big rolls are cut, and rolls given to orders wider than needed." />
      <div className="px-6 md:px-10 py-8 space-y-10">
        <HowTo steps={[
          'The two big numbers below show how much film we lose. Lower is better.',
          'Click “See details” under a number to find out which films and orders cause it.',
          'Use the menu on the left to plan stock for open jobs or to download everything in Excel.',
          'Not sure what a word means? Press “What do the words mean?” at the bottom of the menu.',
        ]} />
        {loading ? <Loading /> : error ? <ErrorBox error={error} /> : <Body d={data} go={go} />}
      </div>
    </>
  )
}

function Big({ i, color, label, value, sub, onClick }) {
  return (
    <Card className="p-6 flex flex-col gap-3">
      <div className="flex items-center gap-2 pw-micro text-fg2">
        <span className={`h-3 w-3 rounded-full border-2 border-ink ${color}`} />{label}
      </div>
      <div className="font-display font-black tnum text-[64px] leading-none">{value}</div>
      <div className="text-[15px] font-semibold text-fg2 leading-snug">{sub}</div>
      <button className="pw-btn pw-btn-outline pw-btn-sm self-start mt-1" onClick={onClick}>See details <ArrowRight size={15} strokeWidth={2.6} /></button>
    </Card>
  )
}

function Body({ d, go }) {
  const H = d.H
  return (
    <>
      <div className="grid xl:grid-cols-2 gap-8">
        <Big i={0} color="bg-blue" label="1 · Lost when cutting big rolls" value={pct(H.sc_pct)}
          sub={`${kg(H.sc_kg)} of ${kg(H.sc_in_kg)} became rolls narrower than 200 mm, which cannot be used.`}
          onClick={() => go('slitting')} />
        <Big i={1} color="bg-orange" label="2 · Lost because rolls were too wide" value={pct(H.ly_pct)}
          sub={`${kg(H.ly_extra_kg)} of ${kg(H.ly_kg)} given to orders was wider than the job needed.`}
          onClick={() => go('layer')} />
      </div>
      <p className="text-[13px] font-semibold text-fg2 -mt-4">These two are measured on different totals, so they are shown side by side and not added together.</p>
      <div className="grid xl:grid-cols-2 gap-8">
        <Card className="p-5">
          <h3 className="pw-display text-[22px] mb-1">Cutting loss, month by month</h3>
          <p className="text-[13px] font-semibold text-fg2 mb-4">Is it going down? Shorter bars are better.</p>
          <Bars data={d.sc_month} x="po_month" y="scrap_pct" fmt={v => pct(v, 1)} color="#149EDA" />
        </Card>
        <Card className="p-5">
          <h3 className="pw-display text-[22px] mb-1">Too-wide loss, month by month</h3>
          <p className="text-[13px] font-semibold text-fg2 mb-4">Is it going down? Shorter bars are better.</p>
          <Bars data={d.ly_month} x="po_month" y="extra_pct" fmt={v => pct(v, 1)} color="#FF561D" />
        </Card>
      </div>
      <Collapse title="How are these numbers worked out?" sub="The exact rules, for anyone who wants to check.">
        <div className="grid xl:grid-cols-2 gap-8">
          <div><h3 className="pw-display text-[18px] mb-3">1 · Cutting big rolls</h3><Stage1Rules /></div>
          <div>
            <h3 className="pw-display text-[18px] mb-3">2 · Rolls too wide</h3><Stage2Rules minB2b={d.min_b2b} gap={d.inside_gap} />
            <div className="grid grid-cols-2 gap-4 mt-5">
              {d.layers.map((l, i) => (
                <Stat key={l.name} i={i} accent="orange" label={`Extra — ${l.name}`} value={kg(l.extra_kg)} note={`${pct(l.extra_pct)} of its kg`} />
              ))}
            </div>
            <p className="text-[13px] font-semibold text-fg2 mt-3">{int(H.ly_narrow_lines)} rolls were narrower than the rule; they count as 0 extra.</p>
          </div>
        </div>
      </Collapse>
    </>
  )
}
