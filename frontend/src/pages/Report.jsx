import { motion } from 'framer-motion'
import { Download, FileSpreadsheet, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { Card, HowTo, Note, PageHeader, Rule, Toggle } from '../components/ui'
import { bounce } from '../components/ui'
import { authHeaders } from '../lib'

const SHEETS = ['Summary', 'Slitting Orders', 'Slitting Breakdown', 'Layer Check', 'Layer Breakdown', 'Ideal Sizes', 'Data Issues', 'Method']

export default function Report({ status }) {
  const [recalc, setRecalc] = useState(true)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [done, setDone] = useState(false)
  const go = async () => {
    setBusy(true); setErr(null); setDone(false)
    try {
      const r = await fetch(`/api/report?recalc=${recalc}`, { method: 'POST', headers: authHeaders() })
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText)
      const blob = await r.blob()
      const name = (r.headers.get('content-disposition') || '').match(/filename="?([^"]+)"?/)?.[1] || 'Wastage_Analysis.xlsx'
      const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name; a.click()
      setDone(true)
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  return (
    <>
      <PageHeader color="blue" eyebrow="Share" title="Download Excel" sub="Get all the numbers in one Excel file to share with the plant and purchase teams." />
      <div className="px-6 md:px-10 pt-8">
        <HowTo steps={['Press the pink “Download Excel” button.', 'Wait a few seconds — the file appears in your browser’s downloads.',
          'Open it in Excel. The first sheet, “Summary”, has the main numbers.']} />
      </div>
      <div className="px-6 md:px-10 py-8 grid xl:grid-cols-[1.2fr_1fr] gap-8 items-start">
        <Card className="p-6 space-y-6">
          <div className="flex items-center gap-4">
            <span className="h-16 w-16 rounded-full bg-yellow border-2 border-ink flex items-center justify-center"><FileSpreadsheet size={30} strokeWidth={2.4} /></span>
            <div>
              <div className="pw-display text-[26px]">8 sheets, one file</div>
              <div className="text-[14px] font-semibold text-fg2">Ready to share with the plant and purchase teams.</div>
            </div>
          </div>
          <Toggle checked={recalc} onChange={setRecalc} label="Fill in all numbers before downloading (recommended)"
            help="Makes the numbers show even on a phone or in Google Sheets. Needs Microsoft Excel on this computer. Leave it on if unsure." />
          <motion.button whileTap={{ scale: 0.98 }} className="pw-btn pw-btn-pink !shadow-pop" disabled={busy} onClick={go}>
            {busy ? <Loader2 size={16} className="animate-spin" /> : <Download size={16} strokeWidth={2.6} />}
            {busy ? 'Preparing the file…' : 'Download Excel'}
          </motion.button>
          {done && <motion.div initial={{ scale: 0.9, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} transition={{ ease: bounce, duration: 0.36 }}>
            <Note tone="ok">Done! Look in your browser’s downloads for the file.</Note></motion.div>}
          {err && <Note tone="error">{err}</Note>}
        </Card>
        <Card className="p-6">
          <div className="pw-micro mb-3">What is inside the file</div>
          <ul className="space-y-2">{SHEETS.map(s => <Rule key={s} color="blue">{s}</Rule>)}</ul>
        </Card>
      </div>
    </>
  )
}
