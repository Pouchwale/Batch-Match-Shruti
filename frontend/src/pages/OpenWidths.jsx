import { Loader2, RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import DataTable from '../components/DataTable'
import { Card, Collapse, ErrorBox, HowTo, Loading, Rule, Segmented, Stat, Toggle } from '../components/ui'
import { int, post, useApi } from '../lib'

const STATUS = [
  { value: 'All', label: 'All open' },
  { value: 'Released', label: 'Released' },
  { value: 'Planned', label: 'Planned' },
]

const when = t => {
  if (!t) return '—'
  const d = new Date(t * 1000)
  return d.toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })
}

/** Widths each open job needs, straight from the SAP file. Shown as a tab on “Plan stock for jobs”. */
export default function OpenWidths() {
  const st = useApi('/api/sap/status')
  const [status, setStatus] = useState('All')
  const [recent, setRecent] = useState(true)
  const [missing, setMissing] = useState(false)
  const [busy, setBusy] = useState(false)
  const s = st.data
  const loading = !s || s.loading || s.status === 'loading'

  // while the SAP file is being read, check again every few seconds
  useEffect(() => {
    if (!loading) return
    const t = setInterval(st.reload, 4000)
    return () => clearInterval(t)
  }, [loading])  // eslint-disable-line

  const reread = async () => { setBusy(true); try { await post('/api/sap/reload'); st.reload() } finally { setBusy(false) } }

  return (
    <>
      <div className="space-y-8">
        <HowTo steps={[
          'Each row is one open job (production order) from SAP.',
          'Read the two width columns: “Printing width” and “Barrier / sealant width”. Issue film of exactly that width.',
          'Use the search box to find a job by order number, item or customer.',
          'When SAP is updated and the Excel file is saved, this page updates by itself within a minute.',
        ]} />

        <Card className="p-4 flex flex-wrap items-center gap-x-6 gap-y-2">
          <div className="text-[14px] font-semibold">
            <span className="pw-micro text-fg2 mr-2">SAP file</span><b>{s?.file || 'Decal-Match.xlsm'}</b>
            <span className="text-fg2"> · last read {when(s?.loaded_at)}</span>
          </div>
          <div className="text-[14px] font-extrabold">
            {loading ? <span className="inline-flex items-center gap-2"><Loader2 size={15} className="animate-spin" /> Reading the file (about a minute)…</span>
              : s?.status === 'error' ? <span className="text-pink">Problem</span> : <span>Up to date</span>}
          </div>
          <button className="pw-btn pw-btn-outline pw-btn-sm ml-auto" onClick={reread} disabled={busy}>
            <RefreshCw size={14} strokeWidth={2.6} /> Read the file again
          </button>
          {s?.message && <p className="w-full text-[13px] font-semibold text-fg2">{s.message}</p>}
        </Card>

        {st.error ? <ErrorBox error={st.error} /> : loading && !s?.open_orders ? <Loading label="Reading the SAP file" /> : s?.status === 'error' ? null : (
          <>
            <div>
              <p className="pw-micro text-fg2 mb-3">Number of jobs — the width of each job is in the table below</p>
              <div className="grid sm:grid-cols-2 xl:grid-cols-4 gap-4">
                <Stat i={0} accent="pink" label="Open jobs in SAP" value={`${int(s.open_orders)} jobs`}
                  note={`${int(s.released)} released · ${int(s.planned)} planned · ${int(s.not_issued)} with no film issued yet`} />
                <Stat i={1} accent="blue" label="Inside B2B given in SAP" value={`${int(s.inside_sap)} jobs`} note="SAP gives the exact Inside B2B for these" />
                <Stat i={2} accent="yellow" label="Inside B2B worked out" value={`${int(s.inside_other)} jobs`} note="SAP has none: taken from earlier orders of the same item, or B2B − 18 mm" />
                <Stat i={3} accent="orange" label="No width possible" value={`${int(s.missing)} jobs`} note="SAP has neither B2B nor Inside B2B — fill these in SAP" />
              </div>
              <p className="text-[13px] font-semibold text-fg2 mt-3">
                The last three add up to all open jobs: {int(s.inside_sap)} + {int(s.inside_other)} + {int(s.missing)} = {int(s.inside_sap + s.inside_other + s.missing)}.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-6">
              <Segmented options={STATUS} value={status} onChange={setStatus} />
              <Toggle checked={recent} onChange={setRecent} label="Only current jobs"
                help="Jobs ordered in the last 90 days, plus every job in the stock planner. Turn off to see old jobs still open in SAP." />
              <Toggle checked={missing} onChange={setMissing} label="Only jobs where SAP has no Inside B2B"
                help="Use this list to fill in the Inside B2B in SAP." />
            </div>

            <DataTable tableKey="sap_open" title="Open jobs and the film widths they need"
              params={{ status, recent: recent ? '1' : '0', need: missing ? 'missing' : '' }} />

            <Collapse title="How are the widths worked out?">
              <div>
              <ul className="space-y-3">
                <Rule color="pink"><b>Printing film (layer 1)</b> = B2B rounded up to the next 10 mm. Example: B2B 396 → 400 mm.</Rule>
                <Rule color="blue"><b>Barrier and sealant film (layer 2 and after)</b> = Inside B2B rounded up to the next 10 mm, plus 10 mm. Example: Inside B2B 382 → 390 + 10 = 400 mm.</Rule>
                <Rule color="yellow"><b>Where Inside B2B comes from</b>, in this order: the value in SAP for this job → the latest SAP value for the same item → past orders of the same item in the BM file → B2B − 18 mm. A value under 50 mm (for example 1) is a dummy and is ignored.</Rule>
                <Rule color="orange"><b>Film issued so far</b> = kg already issued to the job in SAP (printing + barrier + sealant). “Nothing issued yet” means no film has gone to the job.</Rule>
              </ul>
                <p className="text-[13px] font-semibold text-fg2 mt-3">“In stock planner” = the job is also in the live open-jobs list used on the “Stock plan” tab. The stock plan uses this same SAP Inside B2B.</p>
              </div>
            </Collapse>
          </>
        )}
      </div>
    </>
  )
}
