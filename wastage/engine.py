"""Jumbo-roll consumption & wastage engine.

Rules (fixed, from the analysis brief): usable baby roll 200-1300 mm; Layer 1 = CEILING(B2B,10);
Layer 2 = Layer 3 = CEILING(Inside B2B,10)+10; width and KG methods kept separate.
"""
import re, math, io
from functools import reduce
import numpy as np, pandas as pd

REQUIRED_COLUMNS = [
    'GRN No', 'GRN Date', 'Vendor Name', 'GRN Item Code', 'GRN Item Name', 'GRN Width MM', 'GRN Batch No', 'GRN Batch Qty',
    'UOM', 'Batch Level', 'Batch Type', 'Parent Batch No', 'Slitting Prod Order No', 'Input Batches in Slitting PO',
    'Receipt from Prod No', 'Batch Item Code', 'Batch Item Name', 'Batch No', 'Batch Attribute 1', 'Batch Attribute 2',
    'Batch Created On', 'Batch Created Qty', 'Batch Current Stock', 'Utilization Type', 'Production Order No',
    'Prod Order Date', 'Prod Order Status', 'FG Item Code', 'FG Item Name', 'Prod Order Planned Qty', 'Customer Code',
    'Laminate Layers', 'Structure', 'B2B Width MM', 'Inside B2B Width MM', 'Layer 1 Width MM', 'Layer 2 Width MM',
    'Layer 3 Width MM', 'WO Line No', 'Used In Layer', 'Used Material Width MM', 'Issued Qty This Batch',
    'First Issue No', 'First Issue Date', 'Last Issue No', 'Last Issue Date', 'No of Issue Docs', 'Purchase Order No']


def load_excel(src, sheet=0):
    """Read the lineage export. src = path or bytes. 'NULL' text is treated as missing."""
    if isinstance(src, (bytes, bytearray)):
        src = io.BytesIO(src)
    try:
        df = pd.read_excel(src, sheet_name=sheet, na_values=['NULL'], keep_default_na=False, engine='calamine')
    except Exception:
        if hasattr(src, 'seek'): src.seek(0)
        df = pd.read_excel(src, sheet_name=sheet, na_values=['NULL'], keep_default_na=False)
    df.columns = [str(c).strip() for c in df.columns]
    for c in ['GRN Date', 'Batch Created On', 'Prod Order Date', 'First Issue Date', 'Last Issue Date']:
        if c in df: df[c] = pd.to_datetime(df[c], errors='coerce')
    num = ['GRN No', 'Purchase Order No', 'GRN Width MM', 'GRN Batch Qty', 'Batch Level', 'Slitting Prod Order No',
           'Input Batches in Slitting PO', 'Receipt from Prod No', 'Batch Created Qty', 'Batch Current Stock',
           'Production Order No', 'Prod Order Planned Qty', 'Laminate Layers', 'B2B Width MM', 'Inside B2B Width MM',
           'Layer 1 Width MM', 'Layer 2 Width MM', 'Layer 3 Width MM', 'WO Line No', 'Used Material Width MM',
           'Issued Qty This Batch', 'First Issue No', 'Last Issue No', 'No of Issue Docs']
    for c in num:
        if c in df: df[c] = pd.to_numeric(df[c], errors='coerce')
    for c in ['Batch No', 'Batch Item Code', 'Parent Batch No', 'GRN Batch No', 'GRN Item Code', 'Utilization Type',
              'Batch Type', 'Prod Order Status', 'FG Item Code', 'UOM', 'Used In Layer']:
        if c in df: df[c] = df[c].astype('string').str.strip().astype(object).where(df[c].notna(), np.nan)
    return df


def missing_columns(df):
    return [c for c in REQUIRED_COLUMNS if c not in df.columns]


def run(df):
    T = build(df)
    T['conv'] = add_scrap(T['conv'], T['po'])
    R = analyze(T, df)
    R = scrap_reports(T, R)
    R = fg_excess(df, R)
    return T, R


def build(df):
    """Normalize the flattened lineage extract into batch, issue, PO and conversion-order tables."""
    df = df.copy()
    # blank text -> missing, so groupby 'first' returns the first non-blank value
    for _c in df.columns:
        if df[_c].dtype == object or str(df[_c].dtype).startswith('str'):
            df[_c] = df[_c].where(~df[_c].astype(str).str.strip().eq(''), np.nan)
    df['SrcRow'] = df.index + 2  # Excel row number in the source sheet (header = row 1)

    def rows_ref(s, cap=15):
        v = sorted(set(int(x) for x in s))
        t = ','.join(map(str, v[:cap]))
        return t + (f',…(+{len(v)-cap})' if len(v) > cap else '')

    def first_valid(s):
        s = s.dropna()
        s = s[s.astype(str).str.strip() != '']
        return s.iloc[0] if len(s) else np.nan

    # ---------- material parsing ----------
    DENS = [('allu', 2.71), ('foil', 2.71), ('alu', 2.71), ('metpet', 1.40), ('met pet', 1.40), ('polyester', 1.40),
            ('pet', 1.40), ('bopp', 0.905), ('cpp', 0.90), ('ldpe', 0.92), ('lldpe', 0.92), ('pe ', 0.92)]

    def width_from_name(n):
        m = re.findall(r'(\d+(?:\.\d+)?)\s*mm', str(n), flags=re.I)
        return float(m[-1]) if m else np.nan

    def material_of(n):
        s = str(n).lower()
        s = re.sub(r'(\d+(?:\.\d+)?)\s*mm', ' ', s)
        s = re.sub(r'\(setting\)|biaxially oriented|\bnew\b|\bx\b', ' ', s)
        s = re.sub(r'\s+', ' ', s).strip(' -')
        return s

    def mono_gsm(n):
        """Theoretical GSM for a single-layer film from micron x standard density. NaN if laminate/unknown."""
        s = str(n).lower()
        if '+' in s:
            return np.nan
        g = re.search(r'(\d+(?:\.\d+)?)\s*gsm', s)
        if g:
            return float(g.group(1))
        m = re.search(r'(\d+(?:\.\d+)?)\s*mic', s)
        if not m:
            return np.nan
        for key, d in DENS:
            if key in s + ' ':
                return float(m.group(1)) * d
        return np.nan

    # ---------- 1. batch master ----------
    bkey = ['Batch No', 'Batch Item Code']
    bat = df.groupby(bkey, sort=False).agg(
        level=('Batch Level', 'max'), level_n=('Batch Level', 'nunique'),
        batch_type=('Batch Type', 'first'), item_name=('Batch Item Name', 'first'),
        created_on=('Batch Created On', 'first'),
        created_qty=('Batch Created Qty', 'first'), created_qty_n=('Batch Created Qty', 'nunique'),
        current_stock=('Batch Current Stock', 'first'),
        conv_po=('Slitting Prod Order No', 'first'), conv_po_n=('Slitting Prod Order No', 'nunique'),
        receipt_no=('Receipt from Prod No', 'first'),
        width=('Used Material Width MM', 'first'),
        attr1=('Batch Attribute 1', 'first'), attr2=('Batch Attribute 2', 'first'),
        util_type=('Utilization Type', 'first'), util_type_n=('Utilization Type', 'nunique'),
        uom=('UOM', 'first'),
        parents=('Parent Batch No', lambda s: ' | '.join(sorted(set(s.dropna().astype(str))))),
        n_parents=('Parent Batch No', 'nunique'),
        roots=('GRN Batch No', lambda s: ' | '.join(sorted(set(s.astype(str))))),
        n_roots=('GRN Batch No', 'nunique'),
        grn_no=('GRN No', 'first'), grn_date=('GRN Date', 'first'),
        vendor=('Vendor Name', 'first'), po_no=('Purchase Order No', 'first'),
        src_rows=('SrcRow', rows_ref), n_src_rows=('SrcRow', 'size'),
    ).reset_index()
    bat['width_from_name'] = bat['item_name'].map(width_from_name)
    bat['material'] = bat['item_name'].map(material_of)
    bat['is_film'] = bat['width'].notna() & bat['item_name'].str.lower().str.contains(r'mic|gsm|ldpe|pet|bopp|foil|paper|film|cpp', regex=True)
    bat['gsm_theoretical'] = bat['item_name'].map(mono_gsm)
    bat['est_length_m'] = np.where(bat['gsm_theoretical'].notna() & bat['width'].gt(0),
                                   bat['created_qty'] * 1e6 / (bat['gsm_theoretical'] * bat['width']), np.nan)
    bat['placeholder_qty'] = bat['created_qty'] <= 1.0
    bat['bkey'] = bat['Batch No'].astype(str) + '§' + bat['Batch Item Code'].astype(str)

    # ---------- 2. issues ----------
    icols = ['Batch No', 'Batch Item Code', 'Production Order No', 'Issued Qty This Batch', 'First Issue No',
             'First Issue Date', 'Last Issue No', 'Last Issue Date', 'No of Issue Docs', 'Used In Layer']
    iraw = df[df['Production Order No'].notna()]
    iss_lines = iraw.groupby(icols[:5] + ['Last Issue No'], dropna=False, sort=False).agg(
        first_issue_date=('First Issue Date', 'first'), last_issue_date=('Last Issue Date', 'first'),
        n_issue_docs=('No of Issue Docs', 'first'), used_in_layer=('Used In Layer', 'first'),
        src_rows=('SrcRow', rows_ref), wo_lines=('WO Line No', lambda s: ','.join(str(int(x)) for x in sorted(set(s.dropna()))))
    ).reset_index()
    iss = iss_lines.groupby(['Batch No', 'Batch Item Code', 'Production Order No'], sort=False).agg(
        issued_kg=('Issued Qty This Batch', 'sum'), n_issue_lines=('Issued Qty This Batch', 'size'),
        issue_nos=('First Issue No', lambda s: ','.join(str(int(x)) for x in sorted(set(s)))),
        first_issue_date=('first_issue_date', 'min'), last_issue_date=('last_issue_date', 'max'),
        used_in_layer=('used_in_layer', 'first'), wo_lines=('wo_lines', 'first'),
        src_rows=('src_rows', lambda s: ','.join(s)[:200]),
    ).reset_index()
    iss['bkey'] = iss['Batch No'].astype(str) + '§' + iss['Batch Item Code'].astype(str)

    # ---------- 3. production orders ----------
    pcols = {'Prod Order Date': 'po_date', 'Prod Order Status': 'po_status', 'FG Item Code': 'fg_code', 'FG Item Name': 'fg_name',
             'Prod Order Planned Qty': 'po_planned_qty', 'Customer Code': 'customer', 'Laminate Layers': 'layers',
             'Structure': 'structure', 'B2B Width MM': 'b2b', 'Inside B2B Width MM': 'inside_b2b',
             'Layer 1 Width MM': 'file_L1', 'Layer 2 Width MM': 'file_L2', 'Layer 3 Width MM': 'file_L3'}
    po = iraw.groupby('Production Order No').agg(**{v: (k, 'first') for k, v in pcols.items()},
                                                 b2b_n=('B2B Width MM', 'nunique'),
                                                 src_rows=('SrcRow', rows_ref)).reset_index()
    conv_set = set(df['Slitting Prod Order No'].dropna())
    po['is_conv'] = po['Production Order No'].isin(conv_set)
    po['calc_L1'] = np.ceil(po['b2b'] / 10) * 10
    po['calc_L23'] = np.ceil(po['inside_b2b'] / 10) * 10 + 10
    iss = iss.merge(po[['Production Order No', 'is_conv', 'po_status', 'fg_code', 'fg_name']], on='Production Order No', how='left')

    # ---------- 4. conversion orders ----------
    stated = df[df['Slitting Prod Order No'].notna()].groupby('Slitting Prod Order No')['Input Batches in Slitting PO'].first()
    bmap = bat.set_index('bkey')
    cin = iss[iss['is_conv']].merge(bat[['bkey', 'level', 'width', 'material', 'item_name', 'created_qty', 'is_film']], on='bkey', how='left')
    cout = bat[bat['conv_po'].notna()].copy()

    def pattern_sets(widths, W, kg_fill=np.nan):
        """Infer slitting sets. Returns (k, list_of_sets, basis)."""
        ws = sorted(widths, reverse=True)
        if not ws or not W or W <= 0:
            return 0, [], 'no width'
        if max(ws) > W + 0.5:
            return 1, [ws], 'INVALID: a baby roll is wider than the jumbo'
        if sum(ws) <= W + 0.5:
            return 1, [ws], 'single set (all outputs fit one jumbo width)'
        # KG says only ~one jumbo width was produced -> booked widths over-run the jumbo
        if pd.notna(kg_fill) and kg_fill > 0 and sum(ws) / (W * kg_fill) < 1.5:
            return 1, [ws], 'INVALID: combined width exceeds jumbo width'
        cnt = pd.Series(ws).value_counts()
        g = reduce(math.gcd, [int(c) for c in cnt.values])
        if g > 1:
            # fewest identical sets that fit the jumbo width (k must divide every width count)
            for k in [x for x in range(2, g + 1) if g % x == 0]:
                pat = sorted([w for w, c in cnt.items() for _ in range(int(c) // k)], reverse=True)
                if sum(pat) <= W + 0.5:
                    return k, [pat] * k, f'repeated pattern x{k}'
        bins = []
        for w in ws:  # first-fit decreasing
            for b in bins:
                if sum(b) + w <= W + 0.5:
                    b.append(w); break
            else:
                bins.append([w])
        return len(bins), bins, 'inferred by first-fit packing (ambiguous)'

    rows = []
    cin_g = dict(tuple(cin.groupby('Production Order No')))
    cout_g = dict(tuple(cout.groupby('conv_po')))
    po_i = po.set_index('Production Order No')
    for p in sorted(conv_set):
        I = cin_g.get(p, cin.iloc[0:0]); O = cout_g.get(p, cout.iloc[0:0])
        r = {'conv_po': int(p)}
        pr = po_i.loc[p] if p in po_i.index else None
        r['po_date'] = pr['po_date'] if pr is not None else pd.NaT
        r['po_status'] = pr['po_status'] if pr is not None else 'NOT IN FILE'
        r['output_item'] = O['Batch Item Code'].iloc[0] if len(O) else np.nan
        r['output_item_name'] = O['item_name'].iloc[0] if len(O) else np.nan
        r['n_in_stated'] = stated.get(p, np.nan)
        r['n_in_found'] = I['Batch No'].nunique()
        r['in_kg'] = I['issued_kg'].sum()
        r['in_levels'] = ','.join(str(int(x)) for x in sorted(I['level'].dropna().unique()))
        r['in_batches'] = ' | '.join(I['Batch No'].astype(str))
        r['in_issue_nos'] = ' | '.join(I['issue_nos'].astype(str))
        r['in_items'] = ' | '.join(sorted(set(I['Batch Item Code'].astype(str))))
        in_w = sorted(set(I['width'].dropna()))
        r['in_widths'] = '+'.join(f'{w:g}' for w in in_w) if in_w else ''
        r['W'] = in_w[0] if len(in_w) == 1 else np.nan
        in_mat = sorted(set(I['material'].dropna()))
        r['in_materials'] = ' | '.join(in_mat)
        r['n_out'] = len(O)
        r['out_kg'] = O['created_qty'].sum()
        r['out_stock_kg'] = O['current_stock'].sum()
        r['out_batches'] = ' | '.join(O['Batch No'].astype(str))
        ow = O['width'].dropna().tolist()
        r['out_widths'] = '+'.join(f'{w:g}' for w in sorted(ow, reverse=True))
        r['out_lt200_n'] = int((O['width'] < 200).sum())
        r['out_lt200_kg'] = O.loc[O['width'] < 200, 'created_qty'].sum()
        r['out_gt1300_n'] = int((O['width'] > 1300).sum())
        r['out_placeholder_n'] = int(O['placeholder_qty'].sum())
        r['out_multi_conv_n'] = int((O['conv_po_n'] > 1).sum())
        out_mat = sorted(set(O['material'].dropna()))
        r['out_material'] = ' | '.join(out_mat)
        lam = any('+' in m for m in out_mat) and not any('+' in m for m in in_mat)
        if not len(O):
            t = 'No output recorded'
        elif not len(I):
            t = 'No input in file'
        elif lam or len(in_mat) >= 2:
            t = 'Lamination' + (' + slitting' if (in_w and ow and max(ow) < max(in_w) - 0.5) else '')
        elif in_mat == out_mat or len(in_mat) == 1:
            if in_w and ow and max(ow) < max(in_w) - 0.5:
                t = 'Slitting'
            elif in_w and ow and abs(max(ow) - max(in_w)) <= 0.5:
                t = 'Rewind / same width'
            else:
                t = 'Other'
        else:
            t = 'Other'
        if t in ('Slitting', 'Rewind / same width') and in_mat != out_mat:
            r['material_note'] = 'output name differs from input name'
        else:
            r['material_note'] = ''
        r['type'] = t
        # width pattern (only for single-width slitting/rewind)
        k, sets, basis = (0, [], '')
        if t in ('Slitting', 'Rewind / same width') and not np.isnan(r['W']):
            kgf = r['out_kg'] / r['in_kg'] if r['in_kg'] > 0 else np.nan
            k, sets, basis = pattern_sets(ow, r['W'], kgf)
        r['sets'] = k; r['pattern_basis'] = basis
        r['pattern'] = ' / '.join('+'.join(f'{w:g}' for w in s) for s in sets)
        W = r['W']
        if k:
            rem = [W - sum(s) for s in sets]
            r['total_W_mm'] = k * W
            r['lane_mm_total'] = sum(sum(s) for s in sets)
            r['usable_lane_mm'] = sum(w for s in sets for w in s if w >= 200)
            r['lt200_lane_mm'] = sum(w for s in sets for w in s if w < 200)
            r['remaining_mm'] = sum(rem)
            r['remaining_per_set'] = '+'.join(f'{x:g}' for x in rem)
            r['rem_unusable_mm'] = sum(x for x in rem if 0.5 < x < 200)
            r['rem_reusable_mm'] = sum(x for x in rem if x >= 200)
            r['rem_negative_mm'] = sum(x for x in rem if x < -0.5)
            r['complete_sets'] = sum(1 for x in rem if abs(x) <= 0.5)
            r['k_kg_est'] = (r['lane_mm_total'] / (W * kgf)) if pd.notna(kgf) and kgf > 0 else np.nan
            # KG cross-check: width share implied by KG vs pattern width share
            r['kg_implied_fill'] = r['out_kg'] / r['in_kg'] if r['in_kg'] > 0 else np.nan
            r['pattern_fill'] = (r['lane_mm_total'] / r['total_W_mm'])
            kk = r['k_kg_est']
            if basis.startswith('INVALID'):
                conf = 'Invalid'
            elif basis.startswith('single'):
                conf = 'High' if pd.notna(kgf) and abs(r['pattern_fill'] - kgf) <= 0.05 else 'Medium (KG disagrees)'
            elif basis.startswith('repeated'):
                conf = 'High' if pd.notna(kk) and abs(k - kk) < 0.5 else 'Medium (KG disagrees)'
            else:
                conf = 'Low (inferred packing)'
            r['pattern_confidence'] = conf
        rows.append(r)
    conv = pd.DataFrame(rows)

    # reconciliation eligibility (KG method)
    reasons = []
    for _, r in conv.iterrows():
        why = []
        if r['type'] not in ('Slitting', 'Rewind / same width'):
            why.append(f"type={r['type']}")
        if r['n_in_found'] != r['n_in_stated']:
            why.append(f"inputs found {r['n_in_found']} of {int(r['n_in_stated']) if pd.notna(r['n_in_stated']) else '?'}")
        if r['out_placeholder_n'] > 0:
            why.append('placeholder output qty (<=1)')
        if r['po_status'] != 'Closed':
            why.append(f"order {r['po_status']}")
        if r['out_multi_conv_n'] > 0:
            why.append('output batch linked to 2 conversion orders')
        if r['in_kg'] <= 0:
            why.append('no input kg')
        reasons.append('; '.join(why))
    conv['exclusion_reason'] = reasons
    conv['kg_reconcilable'] = conv['exclusion_reason'] == ''
    conv['out_kg_ge200'] = conv['out_kg'] - conv['out_lt200_kg']
    conv['unaccounted_kg'] = conv['in_kg'] - conv['out_kg']
    conv['yield_pct'] = np.where(conv['in_kg'] > 0, conv['out_kg'] / conv['in_kg'], np.nan)

    return {'bat': bat, 'iss': iss, 'po': po, 'conv': conv, 'cin': cin, 'iss_lines': iss_lines}


def analyze(T, raw):
    """Build report tables (R1-R7 + headline numbers) from build() output."""
    bat, iss, po, conv = T['bat'], T['iss'], T['po'], T['conv']
    EXTRACT_END = max(raw['Batch Created On'].max(), raw['Last Issue Date'].max())
    R = {}

    def plist(s, cap=10):
        v = sorted(set(int(x) for x in s.dropna()))
        return ', '.join(map(str, v[:cap])) + (f' …(+{len(v)-cap})' if len(v) > cap else '')

    # ---------------- Report 1: receipts ----------------
    g0 = bat[(bat.level == 0) & bat.is_film]
    grn_lines = raw[raw['Batch Level'] == 0].drop_duplicates(['GRN Batch No', 'GRN Item Code'])
    r1 = g0.groupby('Batch Item Code').agg(
        item_name=('item_name', 'first'), jumbo_width_mm=('width', 'first'),
        grn_kg=('created_qty', 'sum'), n_batches=('bkey', 'size'),
        first_grn=('grn_date', 'min'), last_grn=('grn_date', 'max'),
        suppliers=('vendor', lambda s: ' | '.join(sorted(set(s)))),
        grn_nos=('grn_no', plist), current_stock_kg=('current_stock', 'sum'),
    ).reset_index().sort_values('grn_kg', ascending=False)
    R['r1'] = r1
    nonfilm = bat[(bat.level == 0) & ~bat.is_film].groupby('Batch Item Code').agg(
        item_name=('item_name', 'first'), qty=('created_qty', 'sum'), n_batches=('bkey', 'size')).reset_index()
    R['nonfilm'] = nonfilm

    # ---------------- Report 2: jumbo consumption ----------------
    li = iss.merge(bat[['bkey', 'level', 'is_film', 'width', 'item_name', 'created_qty']], on='bkey')
    j = li[(li.level == 0) & li.is_film].copy()
    j['dest'] = np.where(j.is_conv, 'Slitting/Conversion', 'Direct to FG/other order')
    r2 = j.groupby('Batch Item Code').agg(
        item_name=('item_name', 'first'), jumbo_width_mm=('width', 'first'),
        issued_kg=('issued_kg', 'sum'),
        issued_to_conv_kg=('issued_kg', lambda s: s[j.loc[s.index, 'is_conv']].sum()),
        issued_direct_kg=('issued_kg', lambda s: s[~j.loc[s.index, 'is_conv']].sum()),
        n_batches=('bkey', 'nunique'), n_orders=('Production Order No', 'nunique'),
        production_orders=('Production Order No', plist),
        first_issue=('first_issue_date', 'min'), last_issue=('last_issue_date', 'max'),
    ).reset_index().sort_values('issued_kg', ascending=False)
    R['r2'] = r2

    # ---------------- FG layer width check ----------------
    fgi = li[~li.is_conv & li.is_film].merge(
        po[['Production Order No', 'po_date', 'po_status', 'fg_code', 'fg_name', 'layers', 'structure', 'b2b', 'inside_b2b',
            'file_L1', 'file_L2', 'file_L3', 'b2b_n']], on='Production Order No', how='left', suffixes=('', '_po'))
    fgi = fgi[fgi['fg_code_po'].astype(str).str.startswith('FG')].copy()
    fgi['calc_L1'] = np.ceil(fgi.b2b / 10) * 10
    base23 = np.ceil(fgi.inside_b2b / 10) * 10 + 10
    fgi['calc_L2'] = np.where(fgi.layers >= 2, base23, np.nan)
    fgi['calc_L3'] = np.where(fgi.layers >= 3, base23, np.nan)

    def infer_layer(r):
        w = r['width']; c = {}
        if pd.notna(r['calc_L1']): c['L1'] = r['calc_L1']
        if pd.notna(r['calc_L2']): c['L2/L3' if pd.notna(r['calc_L3']) else 'L2'] = r['calc_L2']
        if not c or pd.isna(w):
            return pd.Series(['No B2B data', np.nan, np.nan])
        ok = {k: v for k, v in c.items() if v <= w + 0.5}
        if not ok:
            k = min(c, key=lambda k: abs(c[k] - w))
            return pd.Series([f'Roll narrower than required ({k})', c[k], w - c[k]])
        k = min(ok, key=lambda k: w - ok[k])
        return pd.Series([k, ok[k], w - ok[k]])
    fgi[['inferred_layer', 'required_width', 'extra_width_mm']] = fgi.apply(infer_layer, axis=1)
    fgi['roll_class'] = np.select([fgi.width < 200, fgi.width > 1300], ['Unusable (<200 mm)', 'INVALID (>1300 mm)'], 'Usable 200-1300 mm')
    fgi['inside_gt_b2b'] = fgi.inside_b2b > fgi.b2b
    fgi['layer4_rule_missing'] = fgi.layers >= 4
    R['fgi'] = fgi

    # ---------------- Report 3: baby rolls ----------------
    slit_po = set(conv.loc[conv.type.isin(['Slitting', 'Rewind / same width']), 'conv_po'])
    baby = bat[bat.conv_po.isin(slit_po)].copy()
    baby['roll_class'] = np.select([baby.width < 200, baby.width > 1300], ['Unusable (<200 mm)', 'INVALID (>1300 mm)'], 'Usable 200-1300 mm')
    cons = fgi.groupby('Batch Item Code').agg(
        fg_orders=('Production Order No', 'nunique'), fg_issued_kg=('issued_kg', 'sum'),
        common_L1=('calc_L1', lambda s: s.mode().iloc[0] if s.notna().any() else np.nan),
        common_L2=('calc_L2', lambda s: s.mode().iloc[0] if s.notna().any() else np.nan),
        common_L3=('calc_L3', lambda s: s.mode().iloc[0] if s.notna().any() else np.nan),
        pct_roll_ge_required=('extra_width_mm', lambda s: (s >= 0).mean() if s.notna().any() else np.nan),
        median_extra_mm=('extra_width_mm', 'median'),
    ).reset_index()
    r3 = baby.groupby('Batch Item Code').agg(
        item_name=('item_name', 'first'), baby_width_mm=('width', 'first'), roll_class=('roll_class', 'first'),
        produced_kg=('created_qty', 'sum'), n_batches=('bkey', 'size'), stock_kg=('current_stock', 'sum'),
        first_made=('created_on', 'min'), last_made=('created_on', 'max'),
    ).reset_index().merge(cons, on='Batch Item Code', how='left').sort_values('produced_kg', ascending=False)
    R['r3'] = r3; R['baby'] = baby

    # ---------------- Report 4 detail: per baby roll with its jumbo ----------------
    cin = T['cin']
    inp = cin.groupby('Production Order No').agg(jumbo_batches=('Batch No', lambda s: ' | '.join(s.astype(str))),
                                                 jumbo_kg=('issued_kg', 'sum')).reset_index()
    r4d = baby.merge(conv[['conv_po', 'W', 'type', 'pattern', 'pattern_confidence', 'po_status']], on='conv_po', how='left') \
              .merge(inp, left_on='conv_po', right_on='Production Order No', how='left')
    R['r4d'] = r4d

    # ---------------- Report 6 ----------------
    s = conv[conv.sets > 0].copy()
    s['conf_ok'] = s.pattern_confidence.isin(['High', 'Medium (KG disagrees)'])
    s['combo'] = s.pattern.str.split(' / ').apply(lambda L: ' / '.join(sorted(set(L))))
    by_w = s[s.conf_ok].groupby('W').agg(
        orders=('conv_po', 'size'), jumbo_sets=('sets', 'sum'), total_W_mm=('total_W_mm', 'sum'),
        usable_mm=('usable_lane_mm', 'sum'), lt200_lane_mm=('lt200_lane_mm', 'sum'),
        rem_unusable_mm=('rem_unusable_mm', 'sum'), rem_reusable_mm=('rem_reusable_mm', 'sum'),
        complete_sets=('complete_sets', 'sum'), in_kg=('in_kg', 'sum')).reset_index()
    recon = conv[conv.kg_reconcilable]
    kgw = recon.groupby('W').agg(recon_orders=('conv_po', 'size'), recon_in_kg=('in_kg', 'sum'), recon_out_kg=('out_kg', 'sum'),
                                 recon_out_lt200_kg=('out_lt200_kg', 'sum')).reset_index()
    by_w = by_w.merge(kgw, on='W', how='left')
    by_w['width_waste_pct'] = (by_w.lt200_lane_mm + by_w.rem_unusable_mm) / by_w.total_W_mm
    by_w['width_util_pct'] = by_w.usable_mm / by_w.total_W_mm
    by_w['unaccounted_pct'] = (by_w.recon_in_kg - by_w.recon_out_kg) / by_w.recon_in_kg
    R['by_w'] = by_w.sort_values('in_kg', ascending=False)

    bw = baby.groupby('width').agg(n_rolls=('bkey', 'size'), kg=('created_qty', 'sum'), n_orders=('conv_po', 'nunique'),
                                   items=('Batch Item Code', 'nunique')).reset_index().sort_values('n_rolls', ascending=False)
    bw['roll_class'] = np.select([bw.width < 200, bw.width > 1300], ['Unusable (<200 mm)', 'INVALID (>1300 mm)'], 'Usable')
    R['bw'] = bw

    combo = s[s.conf_ok].groupby(['W', 'combo']).agg(
        orders=('conv_po', 'size'), sets=('sets', 'sum'), in_kg=('in_kg', 'sum'),
        remaining_per_set=('remaining_per_set', 'first'), total_W_mm=('total_W_mm', 'sum'),
        usable_mm=('usable_lane_mm', 'sum'), unusable_mm=('lt200_lane_mm', 'sum'), rem_unusable_mm=('rem_unusable_mm', 'sum'),
        rem_reusable_mm=('rem_reusable_mm', 'sum'), sample_orders=('conv_po', plist),
        materials=('in_materials', lambda x: ' | '.join(sorted(set(x)))[:120])).reset_index()
    combo['width_util_pct'] = combo.usable_mm / combo.total_W_mm
    combo['width_waste_pct'] = (combo.unusable_mm + combo.rem_unusable_mm) / combo.total_W_mm
    R['combo'] = combo
    R['best'] = combo[(combo.width_util_pct >= 0.999)].sort_values(['orders', 'in_kg'], ascending=False).head(60)
    R['lt200'] = combo[(combo.rem_unusable_mm > 0) | (combo.unusable_mm > 0)].sort_values('width_waste_pct', ascending=False)
    R['reuse'] = combo[combo.rem_reusable_mm > 0].sort_values('rem_reusable_mm', ascending=False)
    # worst individual orders (width + kg)
    R['worst_width'] = s[s.conf_ok].assign(width_waste_pct=lambda x: (x.lt200_lane_mm + x.rem_unusable_mm) / x.total_W_mm) \
        .sort_values(['width_waste_pct', 'in_kg'], ascending=False).head(100)
    R['worst_kg'] = recon.assign(loss_pct=lambda x: x.unaccounted_kg / x.in_kg).sort_values('unaccounted_kg', ascending=False).head(100)

    # items with unusual loss
    it = recon.groupby('in_items').agg(orders=('conv_po', 'size'), in_kg=('in_kg', 'sum'), out_kg=('out_kg', 'sum'),
                                       materials=('in_materials', 'first'), W=('W', 'first')).reset_index()
    it['unaccounted_kg'] = it.in_kg - it.out_kg; it['unaccounted_pct'] = it.unaccounted_kg / it.in_kg
    wi = s[s.conf_ok].groupby('in_items').agg(w_orders=('conv_po', 'size'), total_W_mm=('total_W_mm', 'sum'),
            usable_mm=('usable_lane_mm', 'sum'), unusable_mm=('lt200_lane_mm', 'sum'), rem_unusable_mm=('rem_unusable_mm', 'sum')).reset_index()
    wi['width_waste_pct'] = (wi.unusable_mm + wi.rem_unusable_mm) / wi.total_W_mm
    it = it.merge(wi, on='in_items', how='outer')
    nm = bat.drop_duplicates('Batch Item Code').set_index('Batch Item Code')['item_name']
    it['item_name'] = it['in_items'].map(lambda x: nm.get(x, ''))
    R['items'] = it.sort_values('unaccounted_kg', ascending=False)

    # recorded slit-roll stock (reusable remnants recorded as stock)
    st = baby[baby.current_stock > 0].copy()
    st['age_days'] = (EXTRACT_END - st.created_on).dt.days
    st = st.merge(conv[['conv_po', 'W', 'pattern']], on='conv_po', how='left')
    R['stock'] = st.sort_values('current_stock', ascending=False)

    # ---------------- Report 7: cutting-pattern fit model ----------------
    fam_rows, cand_rows = [], []
    sl = s[s.conf_ok & (s.in_materials.str.count(r'\|') == 0)]
    bb = baby.merge(conv[['conv_po', 'in_materials']], on='conv_po')
    bb = bb[bb.width >= 200]
    for fam, grp in bb.groupby('in_materials'):
        dem = grp.groupby('width').created_qty.sum().sort_values(ascending=False)
        if dem.sum() < 3000:
            continue
        cum = dem.cumsum() / dem.sum()
        top = dem[cum.shift(fill_value=0) < 0.85].head(15)
        widths = sorted(set(int(round(w)) for w in top.index))
        reach = np.zeros(1301, bool); reach[0] = True
        for t in range(1, 1301):
            reach[t] = any(t >= w and reach[t - w] for w in widths)
        best_le = np.maximum.accumulate(np.where(reach, np.arange(1301), 0))
        bought = sorted(set(sl.loc[sl.in_materials == fam, 'W'].dropna().astype(int)))
        cands = sorted(set(bought) | set(range(600, 1301, 10)))
        for Wc in cands:
            tw = 0.0
            for w, kg in top.items():
                w = int(round(w))
                if w > Wc:
                    tw = np.nan; break
                trim = Wc - w - best_le[Wc - w]
                tw += kg * trim / Wc
            cand_rows.append({'material': fam, 'jumbo_width': Wc, 'currently_bought': Wc in bought,
                              'expected_trim_pct': tw / top.sum() if pd.notna(tw) else np.nan})
        obs = sl[sl.in_materials == fam]
        fam_rows.append({'material': fam, 'baby_kg_ge200': dem.sum(), 'top_widths_covering_85pct': ', '.join(f'{int(w)}' for w in top.index),
                         'jumbo_widths_bought': ', '.join(map(str, bought)),
                         'observed_width_waste_pct': (obs.lt200_lane_mm.sum() + obs.rem_unusable_mm.sum()) / obs.total_W_mm.sum() if len(obs) else np.nan,
                         'observed_reusable_rem_pct': obs.rem_reusable_mm.sum() / obs.total_W_mm.sum() if len(obs) else np.nan})
    cand = pd.DataFrame(cand_rows); fam = pd.DataFrame(fam_rows).sort_values('baby_kg_ge200', ascending=False)
    rec = []
    for f, g in cand.groupby('material'):
        g = g.dropna(subset=['expected_trim_pct'])
        b_now = g[g.currently_bought].sort_values('expected_trim_pct')
        b_all = g.sort_values(['expected_trim_pct', 'jumbo_width'], ascending=[True, False])
        rec.append({'material': f,
                    'best_bought_width': b_now.jumbo_width.iloc[0] if len(b_now) else np.nan,
                    'best_bought_trim_pct': b_now.expected_trim_pct.iloc[0] if len(b_now) else np.nan,
                    'worst_bought_width': b_now.jumbo_width.iloc[-1] if len(b_now) else np.nan,
                    'worst_bought_trim_pct': b_now.expected_trim_pct.iloc[-1] if len(b_now) else np.nan,
                    'best_any_width_600_1300': ', '.join(map(str, b_all.jumbo_width.head(3))),
                    'best_any_trim_pct': b_all.expected_trim_pct.iloc[0]})
    fam = fam.merge(pd.DataFrame(rec), on='material', how='left')
    R['fam'] = fam; R['cand'] = cand

    # ---------- headline numbers ----------
    H = {}
    H['grn_film_kg'] = g0.created_qty.sum(); H['grn_film_batches'] = len(g0)
    H['jumbo_issued_kg'] = j.issued_kg.sum(); H['jumbo_issued_conv_kg'] = j[j.is_conv].issued_kg.sum()
    H['jumbo_stock_kg'] = g0.current_stock.sum()
    H['baby_kg'] = baby.created_qty.sum(); H['baby_rolls'] = len(baby)
    H['recon_orders'] = len(recon); H['recon_in'] = recon.in_kg.sum(); H['recon_out'] = recon.out_kg.sum(); H['recon_lt200'] = recon.out_lt200_kg.sum()
    H['recon_exact'] = int(((recon.out_kg - recon.in_kg).abs() < 0.05).sum())
    H['recon_over'] = int((recon.out_kg > recon.in_kg + 0.05).sum()); H['recon_over_kg'] = (recon.out_kg - recon.in_kg).clip(lower=0).sum()
    H['recon_loss_kg'] = (recon.in_kg - recon.out_kg).clip(lower=0).sum()
    ok = s[s.conf_ok]
    H['w_orders'] = len(ok); H['w_total'] = ok.total_W_mm.sum(); H['w_usable'] = ok.usable_lane_mm.sum()
    H['w_lt200'] = ok.lt200_lane_mm.sum(); H['w_rem_unusable'] = ok.rem_unusable_mm.sum(); H['w_rem_reusable'] = ok.rem_reusable_mm.sum()
    H['slit_in_total'] = conv[conv.type.isin(['Slitting', 'Rewind / same width'])].in_kg.sum()
    R['H'] = H
    return R


# ---------------------------------------------------------------- planning tools
def best_fill(widths, space):
    """Max total width <= space using unlimited lanes of the given widths (ints). Returns (lanes, used)."""
    space = int(space)
    ws = sorted({int(round(w)) for w in widths if w and w > 0})
    if space <= 0 or not ws:
        return [], 0
    back = [-1] * (space + 1)
    back[0] = 0
    for t in range(1, space + 1):
        for w in ws:
            if w <= t and back[t - w] != -1:
                back[t] = w
                break
    t = max(i for i in range(space + 1) if back[i] != -1)
    used, lanes = t, []
    while t > 0:
        lanes.append(back[t]); t -= back[t]
    return sorted(lanes, reverse=True), used


def plan_jumbo_widths(baby_widths, jumbo_widths, min_width=200):
    """For each jumbo width: best pattern overall, and the average trim when each baby width must be included."""
    bw = [int(round(w)) for w in baby_widths if w >= min_width]
    rows = []
    for W in sorted({int(w) for w in jumbo_widths}):
        lanes, used = best_fill(bw, W)
        per = []
        for w in bw:
            if w > W:
                continue
            l2, u2 = best_fill(bw, W - w)
            per.append((w, [w] + l2, W - w - u2))
        rows.append({'Jumbo width (mm)': W,
                     'Best pattern': '+'.join(map(str, lanes)) if lanes else '-',
                     'Trim (mm)': W - used, 'Trim %': (W - used) / W,
                     'Avg trim % when each width must be cut': (np.mean([t for _, _, t in per]) / W) if per else np.nan,
                     'Widths that cannot be cut': ', '.join(str(w) for w in bw if w > W)})
    return pd.DataFrame(rows).sort_values(['Trim %', 'Avg trim % when each width must be cut'])


def find_remnants(R, width, tol=10, material=None):
    """In-stock slit rolls whose width is within [width, width+tol] (wider can be trimmed, narrower cannot)."""
    st_ = R['stock']
    m = (st_['width'] >= width) & (st_['width'] <= width + tol)
    if material:
        m &= st_['material'] == material
    return st_[m].sort_values(['width', 'current_stock'], ascending=[True, False])


# ---------------------------------------------------------------- scrap by width rule
SCRAP_WIDTH = 200  # mm: any strip or baby roll narrower than this is scrap


def add_scrap(conv, po=None):
    """Waste per slitting order = extra issue + width-rule scrap.

    Extra issue = jumbo kg issued - max(required kg, baby-roll kg made); required kg = Prod Order Planned Qty.
                  (Extra that was made into baby rolls is output, not waste.)

    Edge strip  = jumbo width - sum of baby-roll widths, when < 200 mm  -> scrap
    Narrow roll = any baby roll < 200 mm                                -> scrap
    Strip >= 200 mm                                                     -> reusable remnant (not scrap)
    KG = input KG x (width / total jumbo width): every lane of one jumbo has the same length and GSM.
    """
    c = conv.copy()
    slit = c['type'].isin(['Slitting', 'Rewind / same width'])
    has = slit & (c['sets'].fillna(0) > 0) & (c['in_kg'] > 0)
    if po is not None:
        c['planned_kg'] = c['conv_po'].map(po.set_index('Production Order No')['po_planned_qty'])
    else:
        c['planned_kg'] = np.nan
    c['excess_kg'] = (c['in_kg'] - np.maximum(c['planned_kg'], c['out_kg'])).clip(lower=0).where(has & c['planned_kg'].notna(), 0.0).fillna(0.0)
    used = c['in_kg'] - c['excess_kg']   # material actually needed for the order; width rule applies to this
    inv = c['pattern_confidence'].eq('Invalid')
    c['scrap_scope'] = np.where(has, 'Yes', 'No')
    c['scrap_scope_note'] = np.select(
        [~slit, slit & ~has, has & inv],
        ['Not slitting (' + c['type'].astype(str) + ')', 'No jumbo width / input kg', 'Baby widths exceed jumbo: only narrow rolls counted'], '')
    tw = c['total_W_mm'].where(c['total_W_mm'] > 0)
    share = lambda col: (used * c[col].fillna(0) / tw).where(has, 0.0).fillna(0.0)
    c['scrap_strip_kg'] = share('rem_unusable_mm').where(~inv, 0.0)
    c['scrap_narrow_kg'] = share('lt200_lane_mm').where(~inv, c['out_lt200_kg'].where(has, 0.0))
    c['width_scrap_kg'] = c['scrap_strip_kg'] + c['scrap_narrow_kg']
    c['scrap_kg'] = c['width_scrap_kg'] + c['excess_kg']
    c['usable_kg_w'] = share('usable_lane_mm').where(~inv, (c['out_kg'] - c['out_lt200_kg']).where(has, 0.0))
    c['reusable_kg_w'] = share('rem_reusable_mm').where(~inv, 0.0)
    c['scrap_mm'] = (c['rem_unusable_mm'].fillna(0) + c['lt200_lane_mm'].fillna(0)).where(has, 0.0)
    c['scrap_pct'] = np.where(has, c['scrap_kg'] / c['in_kg'], np.nan)
    c['booked_above_rule_kg'] = np.where(has, (c['out_kg'] - c['out_lt200_kg']) - c['usable_kg_w'], np.nan)
    c['po_month'] = pd.to_datetime(c['po_date']).dt.strftime('%Y-%m')
    c['certainty'] = c['pattern_confidence'].map({'High': 'Exact', 'Medium (KG disagrees)': 'Exact widths, kg differs',
                                                   'Low (inferred packing)': 'Inferred cut plan', 'Invalid': 'Invalid widths'})
    return c


def scrap_reports(T, R):
    c = T['conv']
    s = c[c.scrap_scope == 'Yes'].copy()
    s['combo'] = s['pattern'].fillna('').str.split(' / ').apply(lambda L: ' / '.join(sorted(set(L))))
    agg = dict(orders=('conv_po', 'size'), in_kg=('in_kg', 'sum'), scrap_strip_kg=('scrap_strip_kg', 'sum'),
               scrap_narrow_kg=('scrap_narrow_kg', 'sum'), excess_kg=('excess_kg', 'sum'), scrap_kg=('scrap_kg', 'sum'), usable_kg=('usable_kg_w', 'sum'),
               reusable_kg=('reusable_kg_w', 'sum'), orders_with_scrap=('scrap_kg', lambda x: int((x > 0.001).sum())))
    def grp(keys):
        g = s.groupby(keys, dropna=False).agg(**agg).reset_index()
        g['scrap_pct'] = g.scrap_kg / g.in_kg
        return g.sort_values('scrap_kg', ascending=False)
    R['sc_width'] = grp('W')
    R['sc_mat'] = grp('in_materials')
    R['sc_item'] = grp(['in_items'])
    R['sc_month'] = grp('po_month').sort_values('po_month')
    R['sc_combo'] = grp(['W', 'combo']).query('scrap_kg > 0')
    R['sc_cert'] = grp('certainty')
    R['sc_orders'] = s[s.scrap_kg > 0].sort_values('scrap_kg', ascending=False)
    H = R['H']
    H.update({'sc_orders': len(s), 'sc_in_kg': s.in_kg.sum(), 'sc_strip_kg': s.scrap_strip_kg.sum(),
              'sc_narrow_kg': s.scrap_narrow_kg.sum(), 'sc_excess_kg': s.excess_kg.sum(),
              'sc_excess_orders': int((s.excess_kg > 0.001).sum()), 'sc_kg': s.scrap_kg.sum(), 'sc_usable_kg': s.usable_kg_w.sum(),
              'sc_reusable_kg': s.reusable_kg_w.sum(), 'sc_orders_with_scrap': int((s.scrap_kg > 0.001).sum()),
              'sc_inferred_kg': s.loc[s.certainty == 'Inferred cut plan', 'scrap_kg'].sum(),
              'sc_excluded_orders': int((c.scrap_scope == 'No').sum()), 'sc_excluded_kg': c.loc[c.scrap_scope == 'No', 'in_kg'].sum()})
    H['sc_pct'] = H['sc_kg'] / H['sc_in_kg'] if H['sc_in_kg'] else np.nan
    return R


def fg_excess(raw, R):
    """Extra issue on FG (pouch) orders per work-order line: issued kg - Line Planned Qty (kg)."""
    d = raw[raw['WO Line No'].notna() & raw['Production Order No'].notna()]
    d = d[d['FG Item Code'].astype(str).str.startswith('FG')]
    u = d.drop_duplicates(['Production Order No', 'WO Line No', 'Batch No', 'Issued Qty This Batch', 'First Issue No'])
    g = u.groupby(['Production Order No', 'WO Line No']).agg(
        fg_code=('FG Item Code', 'first'), fg_name=('FG Item Name', 'first'), planned_kg=('Line Planned Qty', 'first'),
        issued_kg=('Issued Qty This Batch', 'sum'), batches=('Batch No', lambda x: ' | '.join(sorted(set(map(str, x))))),
        material=('Batch Item Name', 'first'), po_date=('Prod Order Date', 'first')).reset_index()
    g['excess_kg'] = (g.issued_kg - g.planned_kg).clip(lower=0).fillna(0.0)
    R['fg_excess'] = g.sort_values('excess_kg', ascending=False)
    H = R['H']
    H.update({'fg_lines': len(g), 'fg_planned_kg': g.planned_kg.sum(), 'fg_issued_kg': g.issued_kg.sum(),
              'fg_excess_kg': g.excess_kg.sum(), 'fg_excess_lines': int((g.excess_kg > 0.001).sum()),
              'fg_line_eq_issue_share': float(((g.issued_kg - g.planned_kg).abs() < 0.01).mean()) if len(g) else np.nan})
    return R
