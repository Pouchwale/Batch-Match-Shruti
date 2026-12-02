"""Actual vs predicted: after a plan is used, load the new ERP export in Phase 1 and compare.
Actual figures come only from the Phase 1 engine on the real export; predictions are read from the saved plan
and never edited."""
import numpy as np
import pandas as pd

from .live import canon


def actual_since(T, R, materials, since):
    """Actual waste per material for slitting orders / FG issues dated on or after `since`:
    slitting scrap kg / kg slit (Stage 1) and kg issued wider than needed / kg issued (Stage 2)."""
    since = pd.Timestamp(since).normalize()
    c = T['conv']
    c = c[c.type.isin(['Slitting', 'Rewind / same width']) & (pd.to_datetime(c.po_date) >= since)
          & c.scrap_kg.notna()]
    c = c.assign(in_materials=c.in_materials.map(canon), W_mm=c.W * 1.0, scrap_mm_w=c.scrap_mm / (c.W * pd.to_numeric(c.sets, errors='coerce').fillna(1).clip(lower=1)) * c.in_kg)
    c = c[c.in_materials.isin(materials)]
    s1 = c.groupby('in_materials').agg(slit_orders=('conv_po', 'size'), slit_kg=('in_kg', 'sum'), scrap_kg=('scrap_kg', 'sum'),
                                       slit_mm=('W_mm', 'sum'), scrap_mm=('scrap_mm', 'sum'), scrap_mm_w=('scrap_mm_w', 'sum'))
    f = R['fgi']
    f = f.assign(material=f.material.map(canon))
    f = f[(pd.to_datetime(f.po_date) >= since) & f.material.isin(materials)
          & f.inferred_layer.isin(['Printing (L1)', 'Barrier/Sealant (L2+)', 'Roll narrower than required'])]
    f = f.assign(extra_mm_=f.extra_width_mm.clip(lower=0).where(f.inferred_layer != 'Roll narrower than required', 0.0), width_mm_=f.width * 1.0)
    f = f.assign(ex_w=f.extra_mm_.fillna(0) / f.width * f.issued_kg)
    s2 = f.groupby('material').agg(issue_lines=('issued_kg', 'size'), issued_kg=('issued_kg', 'sum'), extra_kg=('extra_kg', 'sum'),
                                   issued_mm=('width_mm_', 'sum'), extra_mm=('extra_mm_', 'sum'), ex_w=('ex_w', 'sum'))
    a = pd.DataFrame(index=pd.Index(sorted(materials), name='material')).join(s1).join(s2)
    a['actual_slit_pct'] = a.scrap_kg / a.slit_kg
    a['actual_extra_pct'] = a.extra_kg / a.issued_kg
    a['actual_pct'] = a[['actual_slit_pct', 'actual_extra_pct']].sum(axis=1, min_count=1)
    a['actual_slit_width_pct'] = a.scrap_mm_w / a.slit_kg       # mm / mm per roll, weighted by kg
    a['actual_extra_mm_pct'] = a.ex_w / a.issued_kg
    a['actual_width_pct'] = a[['actual_slit_width_pct', 'actual_extra_mm_pct']].sum(axis=1, min_count=1)
    return a.reset_index()


def compare_plan(plan, T, R):
    """Predicted (from the saved plan) next to actual (from the loaded export) per material."""
    p = pd.DataFrame(plan['summary'])
    p = p[p.input_kg.fillna(0) > 0]
    a = actual_since(T, R, p.material.tolist(), plan['created_at'][:10])
    for c in ('pred_width_pct', 'hist_width_total_pct'):
        if c not in p:
            p[c] = np.nan
    m = p[['material', 'buy_width', 'input_kg', 'pred_qty_pct', 'hist_qty_pct', 'pred_width_pct', 'hist_width_total_pct']].merge(
        a, on='material', how='left')
    m['error_pp'] = m.actual_pct - m.pred_qty_pct
    m['error_mm_pp'] = m.actual_width_pct - m.pred_width_pct
    m['verdict'] = np.select([m.actual_pct.isna(), m.actual_pct <= m.hist_qty_pct, m.actual_pct > m.hist_qty_pct],
                             ['No production yet', 'Worked (below history)', 'Worse than history'], 'No history')
    return m
