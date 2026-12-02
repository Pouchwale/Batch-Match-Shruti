"""Open jobs and stock: one standard layout whatever the source (live API, uploaded Excel, or a test snapshot).

Open jobs: one row per job layer.  Stock: one row per roll batch.  All quantities in kg, all widths in mm.
Nothing is invented: a row missing what a calculation needs is kept out of that calculation and listed in the
validation report with the reason.
"""
import math
import re

import numpy as np
import pandas as pd

from . import config as C
from .live import canon

JOB_COLS = {  # field: (required?, meaning)
    'job_no': (True, 'Production / job order number'),
    'fg_name': (False, 'FG item name'),
    'delivery_date': (False, 'Date the job must be delivered'),
    'priority': (False, 'Job priority (1 = most urgent, or text)'),
    'layer_no': (True, 'Layer number in the structure (1 = printing, 2+ = barrier/sealant)'),
    'material': (True, 'Film of that layer incl. micron, e.g. "12 mic METPET" or "12 mic METPET + 85 mic natural LDPE"'),
    'structure': (False, 'Full structure text'),
    'b2b': (False, 'B2B width mm (needed for layer 1 unless required_width is given)'),
    'inside_b2b': (False, 'Inside B2B width mm (needed for layer 2+ unless required_width is given)'),
    'required_width': (False, 'Width the layer needs, mm (if blank it is calculated from B2B / Inside B2B)'),
    'required_kg': (True, 'Film still needed for this layer, kg'),
}
STOCK_COLS = {
    'batch_no': (True, 'Batch number'),
    'material': (True, 'Film incl. micron, same naming as the jobs'),
    'width': (True, 'Roll width mm'),
    'qty_kg': (True, 'Quantity in stock, kg'),
    'reserved_kg': (False, 'Already reserved for other work, kg (blank = 0)'),
    'status': (False, 'Stock status (blocked / rejected / hold are left out)'),
    'warehouse': (False, 'Warehouse'),
    'roll_type': (False, '"Jumbo" or "Baby" (blank = worked out from width)'),
    'length_m': (False, 'Roll length, metres, if known'),
}


def material_key(name):
    """Same normalisation as Phase 1 (wastage.engine material_of), so live data joins the history."""
    s = str(name).lower()
    s = re.sub(r'(\d+(?:\.\d+)?)\s*mm', ' ', s)
    s = re.sub(r'\(setting\)|biaxially oriented|\bnew\b|\bx\b', ' ', s)
    s = re.sub(r'\s+', ' ', s).strip(' -')
    return s


_DENS = [('allu', 2.71), ('foil', 2.71), ('alu', 2.71), ('metpet', 1.40), ('met pet', 1.40), ('polyester', 1.40),
         ('pet', 1.40), ('bopp', 0.905), ('bopa', 1.14), ('nylon', 1.14), ('cpp', 0.90), ('ldpe', 0.92), ('lldpe', 0.92),
         ('pe ', 0.92)]


def metres(kg, width_mm, gsm):
    """KG -> metre: Length (m) = Weight (kg) x 1,000,000 / (Width (mm) x GSM). NaN when a figure is missing."""
    try:
        kg, width_mm, gsm = float(kg), float(width_mm), float(gsm)
    except (TypeError, ValueError):
        return np.nan
    if not (width_mm > 0 and gsm > 0) or np.isnan(kg):
        return np.nan
    return kg * 1_000_000 / (width_mm * gsm)


def kg_from_metres(m, width_mm, gsm):
    """Metre -> KG: Weight (kg) = Length (m) x Width (mm) x GSM / 1,000,000."""
    return float(m) * float(width_mm) * float(gsm) / 1_000_000


def gsm_of(material):
    """GSM from micron x film density, summed over the parts of a laminate. NaN when any part is unknown."""
    total = 0.0
    for part in str(material).lower().split('+'):
        g = re.search(r'(\d+(?:\.\d+)?)\s*gsm', part)
        if g:
            total += float(g.group(1)); continue
        m = re.search(r'(\d+(?:\.\d+)?)\s*mic', part)
        d = next((d for k, d in _DENS if k in part + ' '), None)
        if not m or d is None:
            return np.nan
        total += float(m.group(1)) * d
    return total or np.nan


def required_width(layer_no, b2b, inside_b2b):
    """Company layer rule. Layer 1 = CEILING(B2B,10); layer 2+ = CEILING(Inside B2B,10) + 10."""
    if pd.isna(layer_no):
        return np.nan
    if int(layer_no) <= 1:
        return math.ceil(b2b / 10) * 10 if pd.notna(b2b) and b2b >= C.MIN_B2B_MM else np.nan
    if not (pd.notna(inside_b2b) and inside_b2b >= C.MIN_B2B_MM):  # blank / dummy Inside B2B -> B2B - 18
        inside_b2b = b2b - 18 if pd.notna(b2b) and b2b >= C.MIN_B2B_MM else np.nan
    return math.ceil(inside_b2b / 10) * 10 + 10 if pd.notna(inside_b2b) else np.nan


def _num(s):
    return pd.to_numeric(s, errors='coerce')


def prepare_jobs(df):
    """Standardise open jobs. Returns (usable jobs, issues table)."""
    issues = []
    d = df.copy()
    for c in JOB_COLS:
        if c not in d.columns:
            d[c] = np.nan
    miss = [c for c, (req, _) in JOB_COLS.items() if req and df.get(c) is None]
    if miss:
        return d.iloc[0:0], pd.DataFrame([{'row': '-', 'job_no': '-', 'problem': f'Column missing: {", ".join(miss)}'}])
    d['job_no'] = d.job_no.astype(str).str.replace(r'\.0$', '', regex=True)
    for c in ('layer_no', 'b2b', 'inside_b2b', 'required_width', 'required_kg'):
        d[c] = _num(d[c])
    d['delivery_date'] = pd.to_datetime(d.delivery_date, errors='coerce')
    d['mat_key'] = d.material.map(canon)
    d['req_w'] = d.required_width.where(d.required_width.notna(),
                                        [required_width(l, b, i) for l, b, i in zip(d.layer_no, d.b2b, d.inside_b2b)])
    d['req_w'] = d.req_w.where(d.req_w.isna(), np.ceil(d.req_w))
    d['width_source'] = (d['width_note'] if 'width_note' in d and d['width_note'].notna().any()
                         else pd.Series(np.where(d.required_width.notna(), 'Given', 'Layer rule'), index=d.index))
    ok = pd.Series(True, index=d.index)

    def flag(mask, why):
        nonlocal ok
        for i in d.index[mask & ok]:
            issues.append({'row': int(i) + 1, 'job_no': d.at[i, 'job_no'], 'problem': why})
        ok &= ~mask

    flag(d.material.isna() | d.mat_key.eq('') | d.mat_key.eq('nan'), 'Material missing')
    flag(d.layer_no.isna(), 'Layer number missing')
    flag(d.req_w.isna(), f'Required width unknown (B2B / Inside B2B missing or below {C.MIN_B2B_MM} mm)')
    # a job narrower than 200 mm is planned too: the lane goes into the job, so it is not waste (e.g. 190 mm from a 200 mm baby roll)
    flag(d.req_w > C.MAX_WIDTH_MM, f'Required width above {C.MAX_WIDTH_MM} mm — invalid, please check')
    flag(d.required_kg.isna() | (d.required_kg <= 0), 'Required kg missing or zero')
    dup = d.duplicated(['job_no', 'layer_no', 'mat_key'], keep='first')
    flag(dup, 'Duplicate job + layer + material row (counted once)')
    d['prio_n'] = _num(d.priority).fillna(999)
    return d[ok].reset_index(drop=True), pd.DataFrame(issues, columns=['row', 'job_no', 'problem'])


def prepare_stock(df):
    """Standardise stock. Free kg = qty - reserved. Blocked / rejected / other warehouses are left out."""
    issues = []
    d = df.copy()
    for c in STOCK_COLS:
        if c not in d.columns:
            d[c] = np.nan
    miss = [c for c, (req, _) in STOCK_COLS.items() if req and df.get(c) is None]
    if miss:
        return d.iloc[0:0], pd.DataFrame([{'row': '-', 'batch_no': '-', 'problem': f'Column missing: {", ".join(miss)}'}])
    d['batch_no'] = d.batch_no.astype(str)
    for c in ('width', 'qty_kg', 'reserved_kg', 'length_m'):
        d[c] = _num(d[c])
    d['reserved_kg'] = d.reserved_kg.fillna(0)
    d['free_kg'] = (d.qty_kg - d.reserved_kg).clip(lower=0)
    d['mat_key'] = d.material.map(canon)
    rt = d.roll_type.astype(str).str.lower()
    d['roll_type'] = np.where(rt.str.contains('jumbo'), 'Jumbo', np.where(rt.str.contains('baby'), 'Baby',
                              np.where(d.width >= 800, 'Jumbo', 'Baby')))
    ok = pd.Series(True, index=d.index)

    def flag(mask, why):
        nonlocal ok
        for i in d.index[mask & ok]:
            issues.append({'row': int(i) + 1, 'batch_no': d.at[i, 'batch_no'], 'problem': why})
        ok &= ~mask

    flag(d.material.isna() | d.mat_key.isin(['', 'nan']), 'Material missing')
    flag(d.width.isna(), 'Width missing')
    flag(d.width > C.MAX_WIDTH_MM, f'Width above {C.MAX_WIDTH_MM} mm — invalid, please check')
    # rolls narrower than 200 mm are kept: they fit narrow jobs (a roll is only offered to jobs it is wide enough for)
    flag(d.qty_kg.isna(), 'Quantity missing (not treated as zero)')
    flag(d.status.astype(str).str.strip().str.lower().isin(C.EXCLUDED_STATUSES), 'Blocked / rejected / on hold')
    if C.ALLOWED_WAREHOUSES:
        flag(d.warehouse.notna() & ~d.warehouse.astype(str).isin(C.ALLOWED_WAREHOUSES), 'Warehouse not allowed for production')
    flag(d.free_kg <= 0, 'Zero quantity (or fully reserved)')
    flag(d.duplicated('batch_no', keep='first'), 'Duplicate batch (counted once)')
    return d[ok].reset_index(drop=True), pd.DataFrame(issues, columns=['row', 'batch_no', 'problem'])


# ---------------------------------------------------------------- test snapshot built from the Phase 1 Excel
def demo_from_phase1(raw, T, max_jobs=150):
    """TEST DATA ONLY. Open jobs = the latest 'Released' FG orders in the loaded Excel, one row per layer line,
    required kg = Line Planned Qty. Stock = film batches with Batch Current Stock > 0 (no reservation info in the file)."""
    from wastage import engine
    r = raw[(raw['Prod Order Status'].astype(str).str.strip() == 'Released')
            & raw['FG Item Code'].astype(str).str.startswith('FG')
            & raw['Batch Item Code'].astype(str).str.upper().str.startswith('RMPO')]
    g = (r.groupby(['Production Order No', 'WO Line No'])
          .agg(fg_name=('FG Item Name', 'first'), po_date=('Prod Order Date', 'first'), item=('Batch Item Name', 'first'),
               required_kg=('Line Planned Qty', 'first'), structure=('Structure', 'first'),
               b2b=('B2B Width MM', 'first'), inside_b2b=('Inside B2B Width MM', 'first')).reset_index())
    keep = g['Production Order No'].drop_duplicates().sort_values().tail(max_jobs)
    g = g[g['Production Order No'].isin(keep)]
    g['material'] = g['item'].map(material_key)
    g['layer_no'] = [engine.layer_from_structure(m, s)[0] or np.nan for m, s in zip(g.material, g.structure)]
    g = (g.groupby(['Production Order No', 'layer_no', 'material'], dropna=False)
          .agg(fg_name=('fg_name', 'first'), po_date=('po_date', 'first'), required_kg=('required_kg', 'sum'),
               structure=('structure', 'first'), b2b=('b2b', 'first'), inside_b2b=('inside_b2b', 'first')).reset_index())
    jobs = pd.DataFrame({'job_no': g['Production Order No'].astype('Int64').astype(str), 'fg_name': g.fg_name,
                         'delivery_date': pd.to_datetime(g.po_date, errors='coerce') + pd.Timedelta(days=10),
                         'priority': 'Normal', 'layer_no': g.layer_no, 'material': g.material, 'structure': g.structure,
                         'b2b': g.b2b, 'inside_b2b': g.inside_b2b, 'required_width': np.nan, 'required_kg': g.required_kg})
    b = T['bat']
    s = b[(b.current_stock > 0) & b.is_film]
    stock = pd.DataFrame({'batch_no': s['Batch No'].astype(str), 'material': s.material, 'width': s.width,
                          'qty_kg': s.current_stock, 'reserved_kg': 0.0, 'status': 'Available', 'warehouse': '',
                          'roll_type': np.where(s.level.fillna(0) == 0, 'Jumbo', 'Baby'), 'length_m': np.nan})
    return jobs.reset_index(drop=True), stock.reset_index(drop=True)


def template_workbook():
    """Blank Excel with the two sheets the upload expects, plus a field guide."""
    import io
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine='openpyxl') as w:
        pd.DataFrame(columns=list(JOB_COLS)).to_excel(w, sheet_name='Open jobs', index=False)
        pd.DataFrame(columns=list(STOCK_COLS)).to_excel(w, sheet_name='Stock', index=False)
        guide = [('Open jobs', c, 'Yes' if r else '', m) for c, (r, m) in JOB_COLS.items()] + \
                [('Stock', c, 'Yes' if r else '', m) for c, (r, m) in STOCK_COLS.items()]
        pd.DataFrame(guide, columns=['Sheet', 'Column', 'Required', 'Meaning']).to_excel(w, sheet_name='Field guide', index=False)
    return buf.getvalue()
