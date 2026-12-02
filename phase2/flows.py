"""Roll-by-roll flow of a stock allocation: what each stock roll is cut into, which PO each piece goes to,
and what is left over. Pure pandas (no UI), shared by the web API and the old Streamlit page."""
import re

import pandas as pd

from . import config as C


def po_due(job_no, due):
    """'PO 92349 (due 04-Dec)' — the PO with its due date, wherever a PO is named in the stock plan."""
    d = pd.to_datetime(due, errors='coerce')
    return f"PO {job_no}" + (f" (due {d:%d-%b})" if pd.notna(d) else '')


def due_map(al):
    """{job no: earliest due date} from an allocation table."""
    if al is None or not len(al) or 'delivery_date' not in al:
        return {}
    return al.groupby(al.job_no.astype(str)).delivery_date.min().to_dict()


def _lanes(pattern):
    """'255 + 223  (trim 7 mm waste)' -> [255.0, 223.0]"""
    return [float(x) for x in re.split(r'\s*\(', str(pattern))[0].split('+') if x.strip()]


def _roll_flows(al, back, fs):
    """One record per stock roll: what it is cut into, which PO each lane goes to, and what is left over."""
    nc = al[al.covered != 'From stock']
    due = due_map(al)

    def where_next(mat, w, future):
        c = nc[(nc.material == mat) & (nc.required_width <= w)]
        if len(c):
            c = c.assign(gap=w - c.required_width).sort_values(['gap', 'delivery_date']).iloc[0]
            return (f"Open job {po_due(c.job_no, c.delivery_date)} needs {c.required_width:g} mm ({c.required_kg:,.1f} kg not covered by stock) — "
                    f"cut to {c.required_width:g} mm, {c.gap:g} mm left")
        return f'Keep in store for future jobs — {future}' if future else 'Keep in store for future jobs'

    out = []
    for bno, g in fs.groupby('batch_no', sort=False):
        h = g.iloc[0]
        cuts, flow, left_txt, where, trim_kg = [], [], [], [], 0.0
        for pat, gp in g.groupby('pattern', sort=False):
            lanes = _lanes(pat)
            bk = back[(back.batch_no == bno) & (back.pattern == pat)] if len(back) else back
            seg = []
            for w in sorted(set(lanes), reverse=True):
                n = lanes.count(w)
                jobs = list(dict.fromkeys(gp.loc[gp.required_width == w, 'job_no'].astype(str)))
                to = ', '.join(po_due(j, due.get(j)) for j in jobs) if jobs else 'store (extra lane)'
                seg.append(f"{'%d× ' % n if n > 1 else ''}{w:g} → {to}")
            t = float(gp.trim_mm.iloc[0] or 0)
            trim_kg += gp.trim_kg.sum() + (bk.issue_kg.sum() - bk.kg.sum() if len(bk) else 0.0)
            if t > 0:
                seg.append(f"{t:g} mm " + ('trim (waste)' if t < C.MIN_USABLE_MM else 'roll → store'))
                if t < C.MIN_USABLE_MM:
                    left_txt.append(f'{t:g} mm edge trim — waste')
                else:
                    left_txt.append(f'{t:g} mm roll — reusable')
                    where.append(f"{t:g} mm: " + where_next(h.material, t, gp.remnant_future.iloc[0]))
            for b in (bk.itertuples() if len(bk) else []):
                left_txt.append(f'{b.width:g} mm extra lane — reusable')
                where.append(f"{b.width:g} mm: " + where_next(h.material, b.width, b.future))
            flow.append(' · '.join(seg))
            cuts.append({'pattern': pat, 'lanes': lanes, 'trim': t, 'rows': gp, 'back': bk})
        issued_b = g.issue_kg.sum() + (back[back.batch_no == bno].issue_kg.sum() if len(back) else 0)
        unslit = h.roll_free_kg - issued_b
        if unslit > 0.05:
            left_txt.append(f'{unslit:,.1f} kg not slit — stays a {h.roll_width:g} mm roll')
            where.append(f'{h.roll_width:g} mm × {unslit:,.1f} kg: stays in store at full width for other jobs')
        out.append({'batch_no': bno, 'material': h.material, 'roll_type': h.roll_type, 'roll_width': h.roll_width, 'unslit_kg': max(unslit, 0.0),
                    'free_kg': h.roll_free_kg, 'issue_kg': g.issue_kg.sum() + (back[back.batch_no == bno].issue_kg.sum() if len(back) else 0),
                    'jobs': g.job_no.nunique(), 'flow': ' | '.join(flow),
                    'leftover': '; '.join(left_txt) if left_txt else 'Nothing — whole width used',
                    'where_next': ' | '.join(where) if where else ('-' if not left_txt else 'Waste — cannot be reused'),
                    'trim_kg': trim_kg, 'cuts': cuts})
    return out
