"""Jumbo-roll consumption & wastage engine.

Rules: usable baby roll 200-1300 mm.
Layer widths for an FG order: printing layer (L1) = CEILING(B2B,10);
barrier and sealant layers (L2, L3, and L4 if present) = CEILING(Inside B2B,10) + 10.
"""
import re, math, io
from functools import reduce
import numpy as np, pandas as pd


# ---------------------------------------------------------------- fast group helpers
# A Python lambda in groupby().agg() runs once per group through pandas (~0.3 ms each); with 100k+ groups that was
# most of the analysis time. These do the same work for all groups in one pass and give the same text.
_fg = lambda v: f'{v:g}'                   # 1060.0 -> '1060' (float as written)
_fi = lambda v: str(int(v))                # 1060.0 -> '1060' (whole number)


class Join:
    """Text of each group's values, for gagg(). dropna: leave out blanks; as_str: values compared as text
    (like s.astype(str)); unique / sort: like sorted(set(...)) (unique without sort keeps the first-seen order);
    cap: keep the first `cap` values and add ',…(+N)'; cut: cut the text to this many characters."""
    def __init__(self, fmt=str, sep=', ', dropna=True, as_str=False, unique=True, sort=True, empty='', cap=None, cut=None):
        self.__dict__.update(fmt=fmt, sep=sep, dropna=dropna, as_str=as_str, unique=unique, sort=sort, empty=empty,
                             cap=cap, cut=cut)

    def texts(self, gid, vals, n):
        d = pd.DataFrame({'g': np.asarray(gid, dtype=float), 'v': pd.Series(vals).to_numpy(dtype=object)})
        d = d[d.g.notna()]                          # rows of a blank key are in no group (groupby dropna=True)
        if self.dropna:
            d = d[pd.notna(d.v)]
        if self.as_str:
            d['v'] = [str(x) for x in d.v]
        if self.unique:
            d = d.drop_duplicates(['g', 'v'])
        d = d.sort_values(['g', 'v'] if self.sort else ['g'], kind='stable')
        out = [[] for _ in range(n)]
        fmt = self.fmt
        for g, v in zip(d.g.to_numpy().astype(np.int64), d.v.to_numpy()):
            out[g].append(fmt(v))
        res = []
        for o in out:
            if not o:
                res.append(self.empty); continue
            t = self.sep.join(o if self.cap is None else o[:self.cap])
            if self.cap is not None and len(o) > self.cap:
                t += f',…(+{len(o) - self.cap})'
            res.append(t if self.cut is None else t[:self.cut])
        return res


def gagg(frame, keys, dropna=True, sort=True, **spec):
    """frame.groupby(keys, dropna, sort).agg(**spec) where a spec may be (column, Join(...)) as well as any pandas
    aggregation. Same rows, same order, same columns as pandas gives."""
    gb = frame.groupby(keys, dropna=dropna, sort=sort)
    fast = {k: v for k, v in spec.items() if not isinstance(v[1], Join)}
    out = gb.agg(**fast) if fast else gb.size().to_frame('_n')
    slow = {k: v for k, v in spec.items() if isinstance(v[1], Join)}
    if slow:
        gid = gb.ngroup()
        for k, (col, j) in slow.items():
            out[k] = j.texts(gid, frame[col], len(out))
    return out[list(spec)]


def split_groups(frame, key, cols):
    """{key value: {column: numpy array}} for each group (rows in file order), without building a DataFrame per
    group; blank keys are left out, like groupby."""
    f = frame[frame[key].notna()]
    k = f[key].to_numpy()
    order = np.argsort(k, kind='stable')
    ks = k[order]
    cut = np.flatnonzero(ks[1:] != ks[:-1]) + 1
    starts = np.r_[0, cut]
    ends = np.r_[cut, len(ks)]
    arrs = {c: f[c].to_numpy()[order] for c in cols}
    return {ks[a]: {c: arrs[c][a:b] for c in cols} for a, b in zip(starts, ends) if b > a}


def _gmode(frame, key, col):
    """Per group of `key`: the most common value of `col` (smallest on a tie, as Series.mode().iloc[0]); NaN when the
    group has no value."""
    d = frame[[key, col]].dropna()
    n = d.groupby([key, col]).size().reset_index(name='n').sort_values([key, 'n', col], ascending=[True, False, True],
                                                                         kind='stable')
    return n.drop_duplicates(key).set_index(key)[col].reindex(frame[key].dropna().unique())


def _nn(a):
    """Values of an array that are not blank."""
    return [x for x in a if not pd.isna(x)]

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
    return complete_columns(df)


def complete_columns(df):
    """The SAP query export (Decal-Match.xlsm, sheet Decal_Match) has 6 columns fewer than the BM export. Fill them:
    Batch Level = blank for a GRN batch, 1 when the parent is the GRN batch itself, else 2 (the same rule BM uses:
    checked on all 46,670 BM batch rows, 100% equal). Batch Current Stock is blank here; the server fills it from the
    live stock API (fill_current_stock). UOM, Batch Attribute 1/2 and No of Issue Docs are only carried along."""
    if 'Batch Level' not in df.columns and {'Batch Type', 'Parent Batch No', 'GRN Batch No'} <= set(df.columns):
        grn = df['Batch Type'].astype(str).str.strip().eq('GRN Batch')
        first = df['Parent Batch No'].astype(str) == df['GRN Batch No'].astype(str)
        df['Batch Level'] = np.where(grn, np.nan, np.where(first, 1.0, 2.0))
    for c in ('UOM', 'Batch Attribute 1', 'Batch Attribute 2', 'Batch Current Stock', 'No of Issue Docs'):
        if c not in df.columns:
            df[c] = np.nan
    return df


def fill_current_stock(df, stock):
    """Batch Current Stock from a live stock list {(batch no, item code): kg}, only where the file has no figure."""
    if not stock:
        return df
    key = list(zip(df['Batch No'].astype(str), df['Batch Item Code'].astype(str)))
    live = pd.Series([stock.get(k, 0.0) for k in key], index=df.index, dtype=float)
    df['Batch Current Stock'] = pd.to_numeric(df['Batch Current Stock'], errors='coerce').fillna(live)
    return df


def missing_columns(df):
    return [c for c in REQUIRED_COLUMNS if c not in df.columns]


EXCLUDE_MATERIALS = ['80 gsm cromo paper']  # left out of every figure (paper, not film)


def drop_excluded(df):
    """Rows whose GRN or batch item is an excluded material. Returns (kept rows, number dropped)."""
    pat = '|'.join(EXCLUDE_MATERIALS)
    m = pd.Series(False, index=df.index)
    for col in ('GRN Item Name', 'Batch Item Name'):
        if col in df.columns:
            m |= df[col].astype(str).str.lower().str.contains(pat, regex=True, na=False)
    return df[~m].copy(), int(m.sum())


def run(df):
    df, n_excl = drop_excluded(df)
    T = build(df)
    T['conv'] = add_scrap(T['conv'])
    R = analyze(T, df)
    R = scrap_reports(T, R)
    R = layer_reports(R)
    R = ideal_reports(T, R)
    R['H'].update({'excl_rows': n_excl, 'excl_materials': ', '.join(EXCLUDE_MATERIALS)})
    return T, R


def build(df):
    """Normalize the flattened lineage extract into batch, issue, PO and conversion-order tables."""
    df = df.copy()
    # blank text -> missing, so groupby 'first' returns the first non-blank value
    for _c in df.columns:
        if df[_c].dtype == object or str(df[_c].dtype).startswith('str'):
            df[_c] = df[_c].where(~df[_c].astype(str).str.strip().eq(''), np.nan)
    df['SrcRow'] = df.index + 2  # Excel row number in the source sheet (header = row 1)

    ROWS_REF = Join(_fi, ',', cap=15)      # sorted source rows, first 15 then ',…(+N)'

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
    bat = gagg(df, bkey, sort=False,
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
        parents=('Parent Batch No', Join(sep=' | ', as_str=True)),
        n_parents=('Parent Batch No', 'nunique'),
        roots=('GRN Batch No', Join(sep=' | ', as_str=True, dropna=False)),
        n_roots=('GRN Batch No', 'nunique'),
        grn_no=('GRN No', 'first'), grn_date=('GRN Date', 'first'),
        vendor=('Vendor Name', 'first'), po_no=('Purchase Order No', 'first'),
        src_rows=('SrcRow', ROWS_REF), n_src_rows=('SrcRow', 'size'),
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
    iss_lines = gagg(iraw, icols[:5] + ['Last Issue No'], dropna=False, sort=False,
        first_issue_date=('First Issue Date', 'first'), last_issue_date=('Last Issue Date', 'first'),
        n_issue_docs=('No of Issue Docs', 'first'), used_in_layer=('Used In Layer', 'first'),
        src_rows=('SrcRow', ROWS_REF), wo_lines=('WO Line No', Join(_fi, ','))
    ).reset_index()
    iss = gagg(iss_lines, ['Batch No', 'Batch Item Code', 'Production Order No'], sort=False,
        issued_kg=('Issued Qty This Batch', 'sum'), n_issue_lines=('Issued Qty This Batch', 'size'),
        issue_nos=('First Issue No', Join(_fi, ',', dropna=False)),
        first_issue_date=('first_issue_date', 'min'), last_issue_date=('last_issue_date', 'max'),
        used_in_layer=('used_in_layer', 'first'), wo_lines=('wo_lines', 'first'),
        src_rows=('src_rows', Join(sep=',', dropna=False, unique=False, sort=False, cut=200)),
    ).reset_index()
    iss['bkey'] = iss['Batch No'].astype(str) + '§' + iss['Batch Item Code'].astype(str)

    # ---------- 3. production orders ----------
    pcols = {'Prod Order Date': 'po_date', 'Prod Order Status': 'po_status', 'FG Item Code': 'fg_code', 'FG Item Name': 'fg_name',
             'Prod Order Planned Qty': 'po_planned_qty', 'Customer Code': 'customer', 'Laminate Layers': 'layers',
             'Structure': 'structure', 'B2B Width MM': 'b2b', 'Inside B2B Width MM': 'inside_b2b',
             'Layer 1 Width MM': 'file_L1', 'Layer 2 Width MM': 'file_L2', 'Layer 3 Width MM': 'file_L3'}
    po = gagg(iraw, 'Production Order No', **{v: (k, 'first') for k, v in pcols.items()},
              b2b_n=('B2B Width MM', 'nunique'), src_rows=('SrcRow', ROWS_REF)).reset_index()
    conv_set = set(df['Slitting Prod Order No'].dropna())
    po['is_conv'] = po['Production Order No'].isin(conv_set)
    # Inside B2B blank or a dummy value (e.g. 1) -> estimate it as B2B - INSIDE_GAP (when B2B itself is real)
    po['inside_b2b_file'] = po['inside_b2b']
    po['inside_estimated'] = ~(po['inside_b2b'] >= MIN_B2B) & (po['b2b'] >= MIN_B2B)
    po.loc[po['inside_estimated'], 'inside_b2b'] = po.loc[po['inside_estimated'], 'b2b'] - INSIDE_GAP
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
    # one dict of plain arrays per order (a pandas frame per order cost ~5 ms each, over 7,000+ orders)
    ic = ['Batch No', 'issued_kg', 'level', 'issue_nos', 'Batch Item Code', 'width', 'material']
    oc = ['Batch Item Code', 'item_name', 'created_qty', 'current_stock', 'Batch No', 'width', 'placeholder_qty',
          'conv_po_n', 'material']
    cin_g, cout_g = split_groups(cin, 'Production Order No', ic), split_groups(cout, 'conv_po', oc)
    I0 = {c: cin[c].to_numpy()[:0] for c in ic}
    O0 = {c: cout[c].to_numpy()[:0] for c in oc}
    po_date = dict(zip(po['Production Order No'], po['po_date']))
    po_status = dict(zip(po['Production Order No'], po['po_status']))
    for p in sorted(conv_set):
        I = cin_g.get(p, I0); O = cout_g.get(p, O0)
        n_i, n_o = len(I['Batch No']), len(O['Batch No'])
        r = {'conv_po': int(p)}
        r['po_date'] = po_date.get(p, pd.NaT)
        r['po_status'] = po_status.get(p, 'NOT IN FILE')
        r['output_item'] = O['Batch Item Code'][0] if n_o else np.nan
        r['output_item_name'] = O['item_name'][0] if n_o else np.nan
        r['n_in_stated'] = stated.get(p, np.nan)
        r['n_in_found'] = len(set(_nn(I['Batch No'])))
        r['in_kg'] = np.nansum(I['issued_kg'].astype(float))
        r['in_levels'] = ','.join(str(int(x)) for x in sorted(set(_nn(I['level']))))
        r['in_batches'] = ' | '.join(str(x) for x in I['Batch No'])
        r['in_issue_nos'] = ' | '.join(str(x) for x in I['issue_nos'])
        r['in_items'] = ' | '.join(sorted(set(str(x) for x in I['Batch Item Code'])))
        in_w = sorted(set(_nn(I['width'])))
        r['in_widths'] = '+'.join(f'{w:g}' for w in in_w) if in_w else ''
        r['W'] = in_w[0] if len(in_w) == 1 else np.nan
        in_mat = sorted(set(_nn(I['material'])))
        r['in_materials'] = ' | '.join(in_mat)
        r['n_out'] = n_o
        oq, ow_a = O['created_qty'].astype(float), O['width'].astype(float)
        r['out_kg'] = np.nansum(oq)
        r['out_stock_kg'] = np.nansum(O['current_stock'].astype(float))
        r['out_batches'] = ' | '.join(str(x) for x in O['Batch No'])
        ow = [x for x in ow_a.tolist() if x == x]
        r['out_widths'] = '+'.join(f'{w:g}' for w in sorted(ow, reverse=True))
        r['out_lt200_n'] = int((ow_a < 200).sum())
        r['out_lt200_kg'] = np.nansum(oq[ow_a < 200])
        r['out_gt1300_n'] = int((ow_a > 1300).sum())
        r['out_placeholder_n'] = int(O['placeholder_qty'].astype(bool).sum())
        r['out_multi_conv_n'] = int((O['conv_po_n'].astype(float) > 1).sum())
        out_mat = sorted(set(_nn(O['material'])))
        r['out_material'] = ' | '.join(out_mat)
        lam = any('+' in m for m in out_mat) and not any('+' in m for m in in_mat)
        if not n_o:
            t = 'No output recorded'
        elif not n_i:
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

    # GRN (jumbo) master straight from the GRN columns of the export, one row per GRN Batch No
    grn = df[df['GRN Batch No'].notna()].groupby(df['GRN Batch No'].astype(str)).agg(
        grn_no=('GRN No', 'first'), grn_date=('GRN Date', 'first'), vendor=('Vendor Name', 'first'),
        item_name=('GRN Item Name', 'first'), width=('GRN Width MM', 'first'), qty=('GRN Batch Qty', 'first'))
    return {'bat': bat, 'iss': iss, 'po': po, 'conv': conv, 'cin': cin, 'iss_lines': iss_lines, 'grn': grn}


INSIDE_DEFAULT = 390  # Inside B2B equal to 390 or a multiple is treated as a default value
MIN_B2B = 50          # B2B / Inside B2B below this (mm) is a dummy ERP value -> treated as missing
INSIDE_GAP = 18       # Inside B2B missing / dummy -> taken as B2B - 18 mm


def layer_by_item(item_name):
    """Old rule (no longer used for the layer): no '+' in the item name = printing; '+' = barrier/sealant."""
    return 'Barrier/Sealant' if '+' in str(item_name) else 'Printing'


_FILM_RE = re.compile(r'(met(?:alli[sz]|ali[sz])?(?:ed)?\s*(?:pet|polyester))|(met(?:alli[sz]|ali[sz])?(?:ed)?\s*bopp)|(foil)'
                      r'|(bopa|nylon)|(bopp)|(cpp)|(pet|polyester)|(l?ldpe|natural|milky|\bpe\b)|(paper|kraft|chromo)', re.I)
_FILM_KEYS = ['METPET', 'METBOPP', 'FOIL', 'NY', 'BOPP', 'CPP', 'PET', 'LDPE', 'PAPER']
_MIC_RE = re.compile(r'(\d+(?:\.\d+)?)\s*mic', re.I)


def _film_keys(text):
    """Film types named in a text, in order, consecutive duplicates removed (e.g. 'LDPE(NaturalGeneral)' -> [LDPE])."""
    out = []
    for m in _FILM_RE.finditer(str(text)):
        k = _FILM_KEYS[m.lastindex - 1]
        if not out or out[-1] != k:
            out.append(k)
    return out


def structure_layers(structure):
    """Excel 'Structure' (e.g. 'Matte BOPP 25mic / METPET 12mic / LDPE 90mic') -> list of layers, outermost first.
    Each layer = (text, film keys, micron). Parts are split on '/'; a part naming several films without '+'
    (e.g. 'METPET 12mic LDPE') is split into one layer per film; 'Allu Foil + PET' stays one layer."""
    layers = []
    for part in str(structure or '').split('/'):
        part = part.strip()
        keys = _film_keys(part)
        if not keys:
            continue
        if '+' in part or len(keys) == 1:
            mic = _MIC_RE.findall(part)
            layers.append((part, set(keys), float(mic[-1]) if mic else np.nan))
        else:
            for k in keys:
                layers.append((part, {k}, np.nan))
    return layers


def layer_from_structure(material, structure):
    """Layer number (1 = outermost = printing) of a roll in the FG's Structure column; 0 = not found.
    The roll's film types (each part of a '+' laminate) are looked up in the structure; a laminate covers
    several layers and gets the outermost one. If a film appears twice (e.g. PET / PET / LDPE) the layer with the
    same micron is taken, else the first."""
    lay = structure_layers(structure)
    if not lay:
        return 0, ''
    found = []
    for part in str(material).split('+'):
        ks = _film_keys(part)
        if not ks:
            continue
        mic = _MIC_RE.findall(part)
        mic = float(mic[0]) if mic else np.nan
        cand = [i for i, (_, k, _m) in enumerate(lay) if ks[0] in k]
        if not cand:
            continue
        same = [i for i in cand if pd.notna(mic) and abs(lay[i][2] - mic) < 0.6]
        found.append((same or cand)[0])
    if not found:
        return 0, ''
    i = min(found)
    return i + 1, lay[i][0]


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
            'inside_b2b_file', 'inside_estimated', 'file_L1', 'file_L2', 'file_L3', 'b2b_n']], on='Production Order No', how='left', suffixes=('', '_po'))
    fgi = fgi[fgi['fg_code_po'].astype(str).str.startswith('FG')].copy()
    fgi = fgi[fgi['Batch Item Code'].astype(str).str.upper().str.startswith('RMPO')].copy()  # material items only (not MAC resources)
    fgi['material'] = fgi['bkey'].map(bat.drop_duplicates('bkey').set_index('bkey')['material'])
    # Layer rule: printing (L1) = CEILING(B2B,10); barrier/sealant (L2, L3, L4) = CEILING(Inside B2B,10) + 10
    nl = fgi.layers.fillna(1)
    # B2B / Inside B2B below MIN_B2B (e.g. the dummy value 1 in the ERP) is treated as missing -> 'No B2B data'
    fgi['b2b_dummy'] = fgi.b2b < MIN_B2B
    fgi['inside_dummy'] = fgi.inside_b2b < MIN_B2B
    L1 = np.ceil(fgi.b2b.where(~fgi.b2b_dummy) / 10) * 10
    L2 = np.ceil(fgi.inside_b2b.where(~fgi.inside_dummy) / 10) * 10 + 10
    fgi['inside_default'] = fgi.inside_b2b.isna() | (fgi.inside_b2b % INSIDE_DEFAULT == 0)
    fgi['calc_L1'] = L1
    fgi['calc_L2'] = L2.where(nl >= 2)
    fgi['calc_L3'] = L2.where(nl >= 3)
    fgi['calc_L4'] = L2.where(nl >= 4)
    # Layer from the Excel: 'Used In Layer' when the ERP filled it; otherwise the roll's film found in the FG's
    # 'Structure' column (layer 1 = outermost = printing; layer 2+ = barrier/sealant).
    pairs = fgi[['material', 'structure']].astype(str).drop_duplicates()
    lmap = {(m, s): layer_from_structure(m, s) for m, s in pairs.itertuples(index=False)}
    ls = [lmap[(m, s)] for m, s in zip(fgi.material.astype(str), fgi.structure.astype(str))]
    fgi['layer_no'] = [l[0] for l in ls]
    fgi['layer_in_structure'] = [l[1] for l in ls]
    uil = pd.to_numeric(fgi.used_in_layer.astype(str).str.extract(r'(\d+)')[0], errors='coerce')
    fgi['layer_no'] = uil.fillna(fgi.layer_no).astype(int)
    fgi['layer_source'] = np.where(uil.notna(), 'Used In Layer', np.where(fgi.layer_no > 0, 'Structure', 'Not found'))
    fgi['material_layer'] = np.select([fgi.layer_no.eq(1), fgi.layer_no.ge(2)], ['Printing', 'Barrier/Sealant'],
                                      'Not in structure')
    fgi['layer_label'] = np.where(fgi.layer_no > 0, 'L' + fgi.layer_no.astype(str) + ' ' + fgi.material_layer, fgi.material_layer)
    w = fgi.width
    isp = fgi.material_layer.eq('Printing')
    isb = fgi.material_layer.eq('Barrier/Sealant')
    nodata = w.isna() | (isp & L1.isna()) | (isb & L2.isna())
    req = pd.Series(np.where(isp, L1, np.where(isb, L2, np.nan)), index=fgi.index)
    fits = w >= req - 0.5
    fgi['inferred_layer'] = np.select(
        [nodata, ~(isp | isb), fits & isp, fits & isb],
        ['No B2B data', 'Layer not identified', 'Printing (L1)', 'Barrier/Sealant (L2+)'], 'Roll narrower than required')
    fgi['required_width'] = np.where(nodata, np.nan, req)
    fgi['extra_width_mm'] = w - fgi['required_width']
    ok = fgi.inferred_layer.isin(['Printing (L1)', 'Barrier/Sealant (L2+)'])
    fgi['extra_kg'] = np.where(ok, fgi.issued_kg * fgi.extra_width_mm / w, 0.0)
    fgi['roll_class'] = np.select([fgi.width < 200, fgi.width > 1300], ['Unusable (<200 mm)', 'INVALID (>1300 mm)'], 'Usable 200-1300 mm')
    fgi['inside_gt_b2b'] = fgi.inside_b2b > fgi.b2b
    fgi['layer4_rule_missing'] = fgi.layers >= 4
    R['fgi'] = fgi

    # ---------------- Report 3: baby rolls ----------------
    slit_po = set(conv.loc[conv.type.isin(['Slitting', 'Rewind / same width']), 'conv_po'])
    baby = bat[bat.conv_po.isin(slit_po)].copy()
    baby['roll_class'] = np.select([baby.width < 200, baby.width > 1300], ['Unusable (<200 mm)', 'INVALID (>1300 mm)'], 'Usable 200-1300 mm')
    cg = fgi.groupby('Batch Item Code')
    cons = cg.agg(fg_orders=('Production Order No', 'nunique'), fg_issued_kg=('issued_kg', 'sum'),
                  median_extra_mm=('extra_width_mm', 'median'))
    for c in ('calc_L1', 'calc_L2', 'calc_L3'):     # most common value (the smallest on a tie), like Series.mode()
        cons['common_' + c[-2:]] = _gmode(fgi, 'Batch Item Code', c)
    ew = fgi.extra_width_mm
    cons['pct_roll_ge_required'] = (ew >= 0).groupby(fgi['Batch Item Code']).mean().where(cg.extra_width_mm.count() > 0)
    cons = cons[['fg_orders', 'fg_issued_kg', 'common_L1', 'common_L2', 'common_L3', 'pct_roll_ge_required',
                 'median_extra_mm']].reset_index()
    r3 = baby.groupby('Batch Item Code').agg(
        item_name=('item_name', 'first'), baby_width_mm=('width', 'first'), roll_class=('roll_class', 'first'),
        produced_kg=('created_qty', 'sum'), n_batches=('bkey', 'size'), stock_kg=('current_stock', 'sum'),
        first_made=('created_on', 'min'), last_made=('created_on', 'max'),
    ).reset_index().merge(cons, on='Batch Item Code', how='left').sort_values('produced_kg', ascending=False)
    R['r3'] = r3; R['baby'] = baby

    # ---------------- Report 4 detail: per baby roll with its jumbo ----------------
    cin = T['cin']
    inp = gagg(cin, 'Production Order No', jumbo_batches=('Batch No', Join(sep=' | ', as_str=True, dropna=False,
                                                                         unique=False, sort=False)),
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
        complete_sets=('complete_sets', 'sum'), in_kg=('in_kg', 'sum')).reset_index()
    recon = conv[conv.kg_reconcilable]
    kgw = recon.groupby('W').agg(recon_orders=('conv_po', 'size'), recon_in_kg=('in_kg', 'sum'), recon_out_kg=('out_kg', 'sum'),
                                 recon_out_lt200_kg=('out_lt200_kg', 'sum')).reset_index()
    by_w = by_w.merge(kgw, on='W', how='left')
    by_w['width_waste_pct'] = by_w.lt200_lane_mm / by_w.total_W_mm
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
        usable_mm=('usable_lane_mm', 'sum'), unusable_mm=('lt200_lane_mm', 'sum'), sample_orders=('conv_po', plist),
        materials=('in_materials', lambda x: ' | '.join(sorted(set(x)))[:120])).reset_index()
    combo['width_util_pct'] = combo.usable_mm / combo.total_W_mm
    combo['width_waste_pct'] = combo.unusable_mm / combo.total_W_mm
    R['combo'] = combo
    R['best'] = combo[(combo.width_util_pct >= 0.999)].sort_values(['orders', 'in_kg'], ascending=False).head(60)
    R['lt200'] = combo[combo.unusable_mm > 0].sort_values('width_waste_pct', ascending=False)
    # worst individual orders (width + kg)
    R['worst_width'] = s[s.conf_ok].assign(width_waste_pct=lambda x: x.lt200_lane_mm / x.total_W_mm) \
        .sort_values(['width_waste_pct', 'in_kg'], ascending=False).head(100)
    R['worst_kg'] = recon.assign(loss_pct=lambda x: x.unaccounted_kg / x.in_kg).sort_values('unaccounted_kg', ascending=False).head(100)

    # items with unusual loss
    it = recon.groupby('in_items').agg(orders=('conv_po', 'size'), in_kg=('in_kg', 'sum'), out_kg=('out_kg', 'sum'),
                                       materials=('in_materials', 'first'), W=('W', 'first')).reset_index()
    it['unaccounted_kg'] = it.in_kg - it.out_kg; it['unaccounted_pct'] = it.unaccounted_kg / it.in_kg
    wi = s[s.conf_ok].groupby('in_items').agg(w_orders=('conv_po', 'size'), total_W_mm=('total_W_mm', 'sum'),
            usable_mm=('usable_lane_mm', 'sum'), unusable_mm=('lt200_lane_mm', 'sum')).reset_index()
    wi['width_waste_pct'] = wi.unusable_mm / wi.total_W_mm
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
                         'observed_width_waste_pct': obs.lt200_lane_mm.sum() / obs.total_W_mm.sum() if len(obs) else np.nan})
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
    H['w_lt200'] = ok.lt200_lane_mm.sum()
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
SCRAP_WIDTH = 200  # mm: a baby roll narrower than this is scrap; nothing else counts as slitting waste


def add_scrap(conv):
    """Width-rule scrap per slitting order.

    Waste = baby rolls narrower than 200 mm, and nothing else.
    KG = input KG x (width of rolls < 200 mm / total jumbo width): every lane of one jumbo has the same length and GSM.
    """
    c = conv.copy()
    slit = c['type'].isin(['Slitting', 'Rewind / same width'])
    has = slit & (c['sets'].fillna(0) > 0) & (c['in_kg'] > 0)
    inv = c['pattern_confidence'].eq('Invalid')
    c['scrap_scope'] = np.where(has, 'Yes', 'No')
    c['scrap_scope_note'] = np.select(
        [~slit, slit & ~has, has & inv],
        ['Not slitting (' + c['type'].astype(str) + ')', 'No jumbo width / input kg', 'Baby widths exceed jumbo: only narrow rolls counted'], '')
    tw = c['total_W_mm'].where(c['total_W_mm'] > 0)
    share = lambda col: (c['in_kg'] * c[col].fillna(0) / tw).where(has, 0.0).fillna(0.0)
    c['scrap_kg'] = share('lt200_lane_mm').where(~inv, c['out_lt200_kg'].where(has, 0.0))
    c['usable_kg_w'] = share('usable_lane_mm').where(~inv, (c['out_kg'] - c['out_lt200_kg']).where(has, 0.0))
    c['scrap_mm'] = c['lt200_lane_mm'].fillna(0).where(has, 0.0)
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
    agg = dict(orders=('conv_po', 'size'), in_kg=('in_kg', 'sum'), scrap_kg=('scrap_kg', 'sum'), usable_kg=('usable_kg_w', 'sum'),
               orders_with_scrap=('scrap_kg', lambda x: int((x > 0.001).sum())))
    def grp(keys):
        g = s.groupby(keys, dropna=False).agg(**agg).reset_index()
        g['scrap_pct'] = g.scrap_kg / g.in_kg
        return g.sort_values('scrap_kg', ascending=False)
    R['sc_width'] = grp('W')
    R['sc_mat'] = grp('in_materials')
    R['sc_item'] = grp(['in_items'])
    R['sc_month'] = grp('po_month').sort_values('po_month')
    R['sc_combo'] = grp(['W', 'combo']).query('scrap_kg > 0')
    mm = s.assign(narrow_x=s.lt200_lane_mm.fillna(0)).groupby(['W', 'combo']).agg(
        sets_=('sets', 'sum'), narrow_=('narrow_x', 'sum'), tw_=('total_W_mm', 'sum'),
        materials=('in_materials', lambda x: ', '.join(sorted(set(x.dropna().astype(str)))))).reset_index()
    mm['waste_mm'] = mm.narrow_ / mm.sets_          # width of baby rolls < 200 mm per jumbo
    mm['waste_pct_w'] = mm.narrow_ / mm.tw_
    R['sc_combo'] = R['sc_combo'].merge(mm[['W', 'combo', 'materials', 'waste_mm', 'waste_pct_w']], on=['W', 'combo'], how='left')
    # material view in mm: width of baby rolls < 200 mm per jumbo roll (average over all jumbos of that material)
    mt = s.assign(narrow_x=s.lt200_lane_mm.fillna(0)).groupby('in_materials', dropna=False).agg(
        jumbos=('sets', 'sum'), narrow_=('narrow_x', 'sum'), tw_=('total_W_mm', 'sum'),
        jumbo_widths=('W', lambda x: ', '.join(f'{v:g}' for v in x.value_counts().index[:4]) + (f' (+{x.nunique() - 4} more)' if x.nunique() > 4 else ''))
    ).reset_index()
    mt['avg_jumbo_mm'] = mt.tw_ / mt.jumbos
    mt['waste_mm'] = mt.narrow_ / mt.jumbos
    mt['waste_pct_w'] = mt.narrow_ / mt.tw_
    R['sc_mat'] = R['sc_mat'].merge(mt[['in_materials', 'jumbos', 'jumbo_widths', 'avg_jumbo_mm', 'waste_mm', 'waste_pct_w']],
                                    on='in_materials', how='left')
    R['sc_cert'] = grp('certainty')
    R['sc_orders'] = s[s.scrap_kg > 0].sort_values('scrap_kg', ascending=False)
    H = R['H']
    H.update({'sc_orders': len(s), 'sc_in_kg': s.in_kg.sum(), 'sc_kg': s.scrap_kg.sum(), 'sc_usable_kg': s.usable_kg_w.sum(),
              'sc_orders_with_scrap': int((s.scrap_kg > 0.001).sum()),
              'sc_inferred_kg': s.loc[s.certainty == 'Inferred cut plan', 'scrap_kg'].sum(),
              'sc_excluded_orders': int((c.scrap_scope == 'No').sum()), 'sc_excluded_kg': c.loc[c.scrap_scope == 'No', 'in_kg'].sum()})
    H['sc_pct'] = H['sc_kg'] / H['sc_in_kg'] if H['sc_in_kg'] else np.nan
    return R


# ---------------------------------------------------------------- stage 2: roll wider than the layer needs
LAYER_OK = ['Printing (L1)', 'Barrier/Sealant (L2+)']


def _wide(df, keys, extra=()):
    """One row per key with Printing (p_*) and Barrier/Sealant (b_*) figures side by side, plus totals."""
    out = None
    for lay, pre in (('Printing (L1)', 'p_'), ('Barrier/Sealant (L2+)', 'b_')):
        cols = ['lines', 'issued_kg', 'extra_kg'] + list(extra)
        d = df[df.inferred_layer == lay][list(keys) + cols].rename(columns={c: pre + c for c in cols})
        out = d if out is None else out.merge(d, on=list(keys), how='outer')
    for pre in ('p_', 'b_'):
        out[pre + 'extra_pct'] = out[pre + 'extra_kg'] / out[pre + 'issued_kg']
    out['issued_kg'] = out[['p_issued_kg', 'b_issued_kg']].sum(axis=1, min_count=1)
    out['extra_kg'] = out[['p_extra_kg', 'b_extra_kg']].sum(axis=1, min_count=1).fillna(0)
    out['extra_pct'] = out.extra_kg / out.issued_kg
    hp, hb = out.p_issued_kg.notna(), out.b_issued_kg.notna()
    out['layers_found'] = np.select([hp & hb, hb], ['Both layers', 'Barrier/Sealant only (no printing rolls in file)'],
                                    'Printing only (no barrier/sealant rolls in file)')
    return out.sort_values('extra_kg', ascending=False).reset_index(drop=True)


def layer_reports(R):
    """Extra width of rolls issued to FG orders over the layer rule.

    Base = all film kg issued to FG orders whose layer is identified (rolls narrower than the rule are in the
    base with 0 extra), so each layer's % is extra kg / all film issued to that layer.
    """
    f = R['fgi']
    s = f[f.material_layer.isin(['Printing', 'Barrier/Sealant']) & (f.inferred_layer != 'No B2B data')].copy()
    s['status'] = s.inferred_layer
    s['inferred_layer'] = s.material_layer.map({'Printing': LAYER_OK[0], 'Barrier/Sealant': LAYER_OK[1]})
    s['po_month'] = pd.to_datetime(s['po_date']).dt.strftime('%Y-%m')
    s['exact'] = s.extra_width_mm.abs() <= 0.5
    s['narrow'] = s.status.eq('Roll narrower than required')
    s['extra_fit'] = s.extra_width_mm.where(~s.narrow)
    # mm measures (no kg): per roll issue, issued mm = roll width, required mm = layer rule, extra mm = issued - required
    # (0 when the roll is narrower than required). Extra % (mm) = sum extra mm / sum issued mm.
    s['extra_mm'] = s.extra_width_mm.clip(lower=0).where(~s.narrow, 0.0)
    s['required_kg'] = s.issued_kg - s.extra_kg   # = Issued Qty x required mm / issued mm (issued kg if narrower)
    agg = dict(lines=('issued_kg', 'size'), orders=('Production Order No', 'nunique'), issued_kg=('issued_kg', 'sum'),
               extra_kg=('extra_kg', 'sum'), exact_lines=('exact', 'sum'), narrow_lines=('narrow', 'sum'),
               avg_extra_mm=('extra_fit', 'mean'),
               issued_mm=('width', 'sum'), required_mm=('required_width', 'sum'), extra_mm=('extra_mm', 'sum'),
               required_kg=('required_kg', 'sum'))

    def mmpct(g):
        g['extra_mm_pct'] = g.extra_mm / g.issued_mm
        return g

    def grp(keys):
        g = mmpct(s.groupby(keys, dropna=False).agg(**agg).reset_index())
        g['extra_pct'] = g.extra_kg / g.issued_kg
        return g.sort_values('extra_kg', ascending=False)
    R['ly_layer'] = grp('inferred_layer')
    R['ly_mat'] = grp('item_name')
    R['ly_fg'] = grp(['fg_code_po', 'fg_name_po'])
    k = ['fg_code_po', 'fg_name_po']
    isp_, isb_ = s.inferred_layer.eq(LAYER_OK[0]), s.inferred_layer.eq(LAYER_OK[1])
    req_kg = s.issued_kg - s.extra_kg   # kg at the width the layer needs (issued kg minus the extra-width kg)
    used_kg = s.issued_kg / s.required_width * s.width   # user rule: issued kg / required mm x issued mm, per roll issue
    wlist = Join(_fg, empty='-')      # sorted widths, e.g. '640, 650'; '-' when none
    sp = s.assign(p_issued_kg=s.issued_kg.where(isp_, 0.0), b_issued_kg=s.issued_kg.where(isb_, 0.0),
                  p_required_kg=req_kg.where(isp_, 0.0), b_required_kg=req_kg.where(isb_, 0.0),
                  p_used_kg=used_kg.where(isp_, 0.0), b_used_kg=used_kg.where(isb_, 0.0),
                  p_req_w=s.required_width.where(isp_), b_req_w=s.required_width.where(isb_),
                  p_iss_w=s.width.where(isp_), b_iss_w=s.width.where(isb_))
    sp = gagg(sp, k, dropna=False,
        p_issued_kg=('p_issued_kg', 'sum'), p_required_kg=('p_required_kg', 'sum'), p_used_kg=('p_used_kg', 'sum'),
        b_issued_kg=('b_issued_kg', 'sum'), b_required_kg=('b_required_kg', 'sum'), b_used_kg=('b_used_kg', 'sum'),
        p_req_width=('p_req_w', wlist), b_req_width=('b_req_w', wlist),
        p_iss_width=('p_iss_w', wlist), b_iss_width=('b_iss_w', wlist))
    sp['used_kg'] = sp.p_used_kg + sp.b_used_kg
    mats = gagg(s.assign(o=s.inferred_layer.eq(LAYER_OK[1])).sort_values(['o', 'material']), k, dropna=False,
                materials=('material', Join(sep=' / ', as_str=True, sort=False)))
    R['ly_fg'] = R['ly_fg'].merge(sp.reset_index(), on=k, how='left').merge(mats.reset_index(), on=k, how='left')
    # FG item view: one row per FG item + material (materials are not merged into one cell)
    km = k + ['material_layer', 'material']
    fm = gagg(s.assign(used_kg=used_kg), km, dropna=False,
        **agg, used_kg=('used_kg', 'sum'),
        req_width=('required_width', wlist), iss_width=('width', wlist)).reset_index()
    fm['extra_pct'] = fm.extra_kg / fm.issued_kg
    fm = mmpct(fm)
    fm['fg_extra'] = fm.groupby(k, dropna=False).extra_kg.transform('sum')
    fm['lay_o'] = fm.material_layer.ne('Printing')
    R['ly_fg_mat'] = fm.sort_values(['fg_extra', 'fg_code_po', 'lay_o', 'extra_kg'], ascending=[False, True, True, False]) \
                       .drop(columns=['fg_extra', 'lay_o']).reset_index(drop=True)
    # same, one row per production order (Production Order No in the Excel) + material
    kp = ['Production Order No', 'po_date'] + k + ['layer_no', 'layer_label', 'material_layer', 'material']
    pm = gagg(s, kp, dropna=False, **agg, req_width=('required_width', wlist), iss_width=('width', wlist),
                                         structure=('structure', 'first')).reset_index()
    pm = mmpct(pm)
    pm['po_no'] = pd.to_numeric(pm['Production Order No'], errors='coerce').astype('Int64').astype(str)
    R['ly_po_mat'] = pm.sort_values(['Production Order No', 'layer_no', 'extra_mm'], ascending=[True, True, False]) \
                       .reset_index(drop=True)
    R['ly_month'] = grp('po_month').sort_values('po_month')
    R['ly_width'] = mmpct(s[~s.narrow].groupby('extra_width_mm').agg(**agg).reset_index().assign(
        extra_pct=lambda g: g.extra_kg / g.issued_kg)).sort_values('extra_width_mm')
    R['ly_lines'] = s.sort_values('extra_kg', ascending=False)
    R['ly_fg_layer'] = grp(['inferred_layer', 'fg_code_po', 'fg_name_po'])
    ws = Join(_fg)                    # sorted widths, '' when none
    ms = s.groupby(['inferred_layer', 'material'], dropna=False).agg(**agg).reset_index()
    tw = s.groupby(['inferred_layer', 'material', 'width'], dropna=False).issued_kg.sum().reset_index().sort_values('issued_kg', ascending=False)
    tw = tw.groupby(['inferred_layer', 'material'], dropna=False).width.apply(
        lambda x: ', '.join(f'{v:g}' for v in x.head(4)) + (f' (+{len(x) - 4} more)' if len(x) > 4 else '')).rename('roll_widths')
    ms = ms.merge(tw.reset_index(), on=['inferred_layer', 'material'], how='left')
    ms['extra_pct'] = ms.extra_kg / ms.issued_kg
    ms = mmpct(ms)
    ms['layer'] = ms.inferred_layer.map({LAYER_OK[0]: 'Printing', LAYER_OK[1]: 'Barrier/Sealant'})
    R['ly_mat_sum'] = ms.sort_values(['layer', 'extra_kg'], ascending=[False, False]).reset_index(drop=True)
    mj = gagg(s, ['material', 'Production Order No', 'po_date', 'fg_name_po'], dropna=False,
        **agg, roll_widths=('width', ws), required=('required_width', ws)).reset_index()
    mj['extra_pct'] = mj.extra_kg / mj.issued_kg
    mj = mmpct(mj)
    mj['job'] = pd.to_numeric(mj['Production Order No'], errors='coerce').astype('Int64').astype(str)
    R['ly_mat_jobs'] = mj.sort_values('extra_kg', ascending=False).reset_index(drop=True)
    j = gagg(s, ['inferred_layer', 'Production Order No', 'po_date', 'fg_code_po', 'fg_name_po'], dropna=False,
        **agg, roll_widths=('width', ws), required=('required_width', ws),
        materials=('item_name', Join(as_str=True))).reset_index()
    j['extra_pct'] = j.extra_kg / j.issued_kg
    j['job'] = pd.to_numeric(j['Production Order No'], errors='coerce').astype('Int64').astype(str)
    R['ly_jobs'] = j.sort_values('extra_kg', ascending=False)
    R['ly_fg_wide'] = _wide(R['ly_fg_layer'], ['fg_code_po', 'fg_name_po'])
    R['ly_jobs_wide'] = _wide(j, ['job', 'po_date', 'fg_code_po', 'fg_name_po'], extra=['roll_widths', 'required', 'materials'])
    nar = f[f.inferred_layer == 'Roll narrower than required']
    H = R['H']
    H.update({'ly_lines': len(s), 'ly_orders': int(s['Production Order No'].nunique()), 'ly_kg': s.issued_kg.sum(),
              'ly_extra_kg': s.extra_kg.sum(), 'ly_exact_lines': int(s.exact.sum()),
              'ly_narrow_lines': len(nar), 'ly_narrow_kg': nar.issued_kg.sum(),
              'ly_nodata_lines': int((f.inferred_layer == 'No B2B data').sum()), 'ly_all_lines': len(f),
              'ly_unknown_lines': int((f.inferred_layer == 'Layer not identified').sum()),
              'ly_unknown_kg': f.loc[f.inferred_layer == 'Layer not identified', 'issued_kg'].sum(),
              'ly_narrow_p': int((nar.material_layer == 'Printing').sum()), 'ly_narrow_b': int((nar.material_layer == 'Barrier/Sealant').sum()),
              'ly_inside_default_pct': float(f.inside_default.mean()) if len(f) else 0.0,
              'ly_jobs_no_print': int(R['ly_jobs_wide'].layers_found.str.startswith('Barrier').sum()),
              'ly_jobs_no_barrier': int(R['ly_jobs_wide'].layers_found.str.startswith('Printing only').sum()),
              'ly_jobs_total': len(R['ly_jobs_wide']),
              'ly_issued_mm': s.width.sum(), 'ly_required_mm': s.required_width.sum(), 'ly_extra_mm': s.extra_mm.sum(),
              'ly_dummy_lines': int(((f.material_layer == 'Printing') & f.b2b_dummy | (f.material_layer == 'Barrier/Sealant') & f.inside_dummy).sum()),
              'ly_dummy_orders': int(f.loc[f.b2b_dummy | f.inside_dummy, 'Production Order No'].nunique()),
              'ly_inside_est_lines': int(((f.material_layer == 'Barrier/Sealant') & f.inside_estimated.fillna(False).astype(bool)).sum()),
              'ly_inside_est_orders': int(f.loc[f.inside_estimated.fillna(False).astype(bool), 'Production Order No'].nunique())})
    H['ly_pct'] = H['ly_extra_kg'] / H['ly_kg'] if H['ly_kg'] else np.nan
    H['ly_mm_pct'] = H['ly_extra_mm'] / H['ly_issued_mm'] if H['ly_issued_mm'] else np.nan
    return R


# ---------------------------------------------------------------- ideal jumbo and baby-roll sizes (from the history in the file)
IDEAL_MIN_ORDERS = 20   # a jumbo width needs at least this many slitting orders to be judged
IDEAL_MIN_ROLLS = 20    # a baby-roll width needs at least this many rolls to be judged
IDEAL_MIN_ORDERS_MAT = 5   # same, within one material
IDEAL_MIN_ROLLS_MAT = 10


def _top_share(df, key, col, w, n=3):
    """key -> 'material (share%)' for the n materials with the most weight w."""
    g = df.groupby([key, col])[w].sum().reset_index()
    g['sh'] = g[w] / g.groupby(key)[w].transform('sum')
    g = g.sort_values([key, 'sh'], ascending=[True, False])
    return g.groupby(key).apply(lambda x: ', '.join(f'{m} ({p:.0%})' for m, p in zip(x[col].head(n), x.sh.head(n))), include_groups=False)


def ideal_reports(T, R):
    """Which jumbo widths and baby-roll widths worked best in the data provided.

    Jumbo width   : Ideal = used in >= IDEAL_MIN_ORDERS slitting orders AND waste % at or below the overall slitting waste %.
    Baby-roll width: Ideal = >= IDEAL_MIN_ROLLS rolls AND cut in zero-waste orders at least as often as the average roll.
    Best cut plans: jumbo width + baby widths that left no waste (exact cut plans only), most kg first.
    """
    c = T['conv']
    s = c[c.scrap_scope == 'Yes'].copy()
    s['combo'] = s['pattern'].fillna('').str.split(' / ').apply(lambda L: ' / '.join(sorted(set(L))))
    s['clean'] = s.scrap_kg < 0.001
    overall = s.scrap_kg.sum() / s.in_kg.sum() if s.in_kg.sum() else np.nan

    plans = (s[s.clean & (s.certainty == 'Exact')].groupby(['W', 'combo'])
             .agg(orders=('conv_po', 'size'), in_kg=('in_kg', 'sum')).reset_index().sort_values('in_kg', ascending=False))
    best = plans.drop_duplicates('W').set_index('W').combo

    j = s.groupby('W').agg(orders=('conv_po', 'size'), in_kg=('in_kg', 'sum'), scrap_kg=('scrap_kg', 'sum'),
                           zero_waste_orders=('clean', 'sum')).reset_index()
    j['scrap_pct'] = j.scrap_kg / j.in_kg
    j['zero_waste_pct'] = j.zero_waste_orders / j.orders
    j['share_kg'] = j.in_kg / j.in_kg.sum()
    j['best_plan'] = j.W.map(best).fillna('-')
    j['verdict'] = np.select([j.orders < IDEAL_MIN_ORDERS, j.scrap_pct <= overall + 1e-12],
                             ['Too few orders to judge', 'Ideal'], 'Review')
    j['materials'] = j.W.map(_top_share(s, 'W', 'in_materials', 'in_kg'))
    R['id_jumbo'] = j.sort_values('in_kg', ascending=False)

    # same table per material (jumbo material = material slit)
    best_m = plans_m = (s[s.clean & (s.certainty == 'Exact')].groupby(['in_materials', 'W', 'combo'])
                        .agg(orders=('conv_po', 'size'), in_kg=('in_kg', 'sum')).reset_index().sort_values('in_kg', ascending=False))
    best_m = plans_m.drop_duplicates(['in_materials', 'W']).set_index(['in_materials', 'W']).combo
    jm = s.groupby(['in_materials', 'W']).agg(orders=('conv_po', 'size'), in_kg=('in_kg', 'sum'), scrap_kg=('scrap_kg', 'sum'),
                                              zero_waste_orders=('clean', 'sum')).reset_index()
    jm['scrap_pct'] = jm.scrap_kg / jm.in_kg
    jm['zero_waste_pct'] = jm.zero_waste_orders / jm.orders
    jm['share_kg'] = jm.in_kg / jm.groupby('in_materials').in_kg.transform('sum')
    jm['best_plan'] = pd.Series(list(zip(jm.in_materials, jm.W))).map(best_m).fillna('-').values
    jm['verdict'] = np.select([jm.orders < IDEAL_MIN_ORDERS_MAT, jm.scrap_pct <= overall + 1e-12],
                              ['Too few orders to judge', 'Ideal'], 'Review')
    R['id_jumbo_mat'] = jm.sort_values(['in_materials', 'in_kg'], ascending=[True, False])

    b = R['baby'].copy()
    b['k'] = pd.to_numeric(b.conv_po, errors='coerce')
    b['kg'] = pd.to_numeric(b.created_qty, errors='coerce').fillna(0)
    m = b.merge(s[['conv_po', 'W', 'clean', 'in_materials']].assign(k=lambda x: pd.to_numeric(x.conv_po)).drop(columns='conv_po'), on='k', how='inner')
    m = m[m.width >= SCRAP_WIDTH]
    bench = m.clean.mean() if len(m) else np.nan

    def main_jumbo(g):
        sh = g.groupby('W').size().sort_values(ascending=False)
        return ', '.join(f'{int(w)} ({n / len(g):.0%})' for w, n in sh.head(3).items())
    g = m.groupby('width')
    t = g.agg(rolls=('kg', 'size'), kg=('kg', 'sum'), orders=('k', 'nunique'), zero_waste_pct=('clean', 'mean')).reset_index()
    t['main_jumbo'] = t.width.map(g.apply(main_jumbo, include_groups=False))
    t['verdict'] = np.select([t.rolls < IDEAL_MIN_ROLLS, t.zero_waste_pct >= bench - 1e-12],
                             ['Rarely used', 'Ideal'], 'Review')
    t['materials'] = t.width.map(_top_share(m, 'width', 'material', 'kg'))
    R['id_baby'] = t.sort_values('kg', ascending=False)
    gm = m.groupby(['in_materials', 'width'])   # material of the jumbo slit (the baby roll is the same film)
    tm = gm.agg(rolls=('kg', 'size'), kg=('kg', 'sum'), orders=('k', 'nunique'), zero_waste_pct=('clean', 'mean')).reset_index()
    tm['main_jumbo'] = pd.Series(list(zip(tm.in_materials, tm.width))).map(gm.apply(main_jumbo, include_groups=False)).values
    tm['verdict'] = np.select([tm.rolls < IDEAL_MIN_ROLLS_MAT, tm.zero_waste_pct >= bench - 1e-12], ['Rarely used', 'Ideal'], 'Review')
    R['id_baby_mat'] = tm.sort_values(['in_materials', 'kg'], ascending=[True, False])
    R['id_plans'] = plans
    R['id_plans_mat'] = plans_m
    R['id_materials'] = s.groupby('in_materials').in_kg.sum().sort_values(ascending=False).index.tolist()

    # one row per material: its ideal jumbo widths, ideal baby-roll widths and best zero-waste cut plans
    def widths(df, col, key):
        d = df[df.verdict == 'Ideal'].sort_values('in_kg' if 'in_kg' in df else 'kg', ascending=False)
        return d.groupby(key)[col].apply(lambda x: ', '.join(f'{v:g}' for v in x))
    top_plans = plans_m.groupby('in_materials').apply(
        lambda x: '; '.join(f'{w:g} → {c}' for w, c in zip(x.W.head(3), x.combo.head(3))), include_groups=False)
    used_j = jm.sort_values('in_kg', ascending=False).groupby('in_materials').W.apply(lambda x: ', '.join(f'{v:g}' for v in x))
    bm = s.groupby('in_materials').agg(orders=('conv_po', 'size'), in_kg=('in_kg', 'sum'), scrap_kg=('scrap_kg', 'sum')).reset_index()
    bm['scrap_pct'] = bm.scrap_kg / bm.in_kg
    bm['ideal_jumbo'] = bm.in_materials.map(widths(jm, 'W', 'in_materials')).fillna('— not enough orders')
    bm['ideal_baby'] = bm.in_materials.map(widths(tm, 'width', 'in_materials')).fillna('— not enough rolls')
    bm['best_plans'] = bm.in_materials.map(top_plans).fillna('-')
    bm['jumbo_used'] = bm.in_materials.map(used_j).fillna('-')
    R['id_by_mat'] = bm.sort_values('in_kg', ascending=False).reset_index(drop=True)

    H = R['H']
    ij = R['id_jumbo']
    H.update({'id_overall_pct': overall, 'id_from': s.po_date.min(), 'id_to': s.po_date.max(), 'id_orders': len(s),
              'id_baby_bench': bench, 'id_jumbo_ideal': ij[ij.verdict == 'Ideal'].W.tolist(),
              'id_baby_ideal': R['id_baby'][R['id_baby'].verdict == 'Ideal'].width.tolist()})
    return R


# ---------------------------------------------------------------- detailed view for one FG production order
def po_detail(T, R, po_no):
    """Every roll issued to one FG production order with its lineage: roll -> parent batch -> jumbo (GRN batch).

    Sources (ERP Excel columns): roll = Batch No / Batch Item Name / Used Material Width MM / Issued Qty This Batch;
    made by = Slitting Prod Order No; parent = Parent Batch No; jumbo = GRN Batch No (level-0 batch) with its
    width, item, GRN No, GRN Date and Vendor Name. Several parents/jumbos (e.g. laminates) are joined with ' | '.
    """
    f = R['fgi']
    x = f[pd.to_numeric(f['Production Order No'], errors='coerce') == float(po_no)].copy()
    if x.empty:
        return x, {}
    bat = T['bat']
    x = x.merge(bat[['bkey', 'parents', 'roots', 'conv_po', 'created_on', 'created_qty']].rename(
        columns={'created_qty': 'roll_created_kg'}), on='bkey', how='left')
    by_no = bat.drop_duplicates('Batch No').set_index(bat.drop_duplicates('Batch No')['Batch No'].astype(str))
    g0 = T['grn']

    def look(ids, table, col, fmt=str):
        out = []
        for b in [s.strip() for s in str(ids).split('|') if s.strip() and s.strip() != 'nan']:
            v = table[col].get(b, np.nan) if b in table.index else np.nan
            out.append('-' if pd.isna(v) else fmt(v))
        return ' | '.join(out) if out else '-'

    num = lambda v: f'{v:g}'
    day = lambda v: pd.Timestamp(v).strftime('%d-%b-%Y')
    x['parent_width'] = x.parents.map(lambda s: look(s, by_no, 'width', num))
    x['parent_item'] = x.parents.map(lambda s: look(s, by_no, 'item_name'))
    x['jumbo_width'] = x.roots.map(lambda s: look(s, g0, 'width', num))
    x['jumbo_item'] = x.roots.map(lambda s: look(s, g0, 'item_name'))
    x['jumbo_kg'] = x.roots.map(lambda s: look(s, g0, 'qty', num))
    x['grn_no'] = x.roots.map(lambda s: look(s, g0, 'grn_no', lambda v: f'{int(v)}'))
    x['grn_date'] = x.roots.map(lambda s: look(s, g0, 'grn_date', day))
    x['supplier'] = x.roots.map(lambda s: look(s, g0, 'vendor'))
    x['made_by'] = pd.to_numeric(x.conv_po, errors='coerce').astype('Int64').astype(str).replace('<NA>', '-')
    x['extra_mm'] = x.extra_width_mm.clip(lower=0).where(x.inferred_layer != 'Roll narrower than required', 0.0)
    # required kg = issued kg / issued mm * required mm (kg per mm of roll width x width the job needs)
    # a roll narrower than required counts at its own width (required kg = issued kg), same as the summarised table
    x['req_kg'] = x.issued_kg / x.width.where(x.width > 0) * np.minimum(x.required_width, x.width)
    x['extra_kg_iss'] = x.issued_kg - x.req_kg
    x = x.sort_values(['layer_no', 'material', 'Batch No']).reset_index(drop=True)
    h = x.iloc[0]
    info = {'po_no': int(po_no), 'po_date': h.po_date, 'fg_code': h.fg_code_po, 'fg_name': h.fg_name_po,
            'po_status': h.po_status_po, 'layers': h.layers, 'structure': h.structure, 'b2b': h.b2b, 'inside_b2b': h.inside_b2b,
            'req_print': h.calc_L1, 'req_barrier': np.ceil(h.inside_b2b / 10) * 10 + 10 if h.inside_b2b >= MIN_B2B else np.nan,
            'rolls': len(x), 'issued_kg': x.issued_kg.sum(), 'req_kg': x.req_kg.sum(min_count=1),
            'extra_kg': x.extra_kg_iss.sum(min_count=1), 'jumbos': len({r for s in x.roots.dropna() for r in str(s).split(' | ')})}
    return x, info


def jumbo_trace(T, jumbo, po_no=None):
    """Everything cut from one jumbo (GRN batch), as a tree: jumbo -> slitting order -> rolls -> where each roll was issued.

    Rows: one per issue of each roll (Batch No x Production Order No, kg = Issued Qty This Batch), plus a
    'not issued in this file' row when a roll's made kg (Batch Created Qty; GRN Batch Qty for the jumbo) is larger
    than what the file shows issued. Descendants = batches whose GRN Batch No is this jumbo, linked by Parent Batch No.
    Returns (rows, cuts, info); cuts = the slitting/conversion orders in the tree with input width, outputs and trim.
    """
    bat, iss, conv, g0 = T['bat'], T['iss'], T['conv'], T['grn']
    jumbo = str(jumbo).strip()
    d = bat[bat.roots.astype(str).str.split(' | ', regex=False).map(lambda r: jumbo in r)].copy()
    d['bno'] = d['Batch No'].astype(str)
    if jumbo not in set(d.bno):
        return pd.DataFrame(), pd.DataFrame(), {}
    kids = {}
    for b in d.itertuples():
        for p in str(b.parents).split(' | '):
            if p and p != 'nan' and p != b.bno:
                kids.setdefault(p, []).append(b.bkey)
    rec = d.set_index('bkey')
    order, seen = [], set()

    def walk(bkey, depth):
        if bkey in seen:
            return
        seen.add(bkey)
        order.append((bkey, depth))
        for k in sorted(kids.get(rec.at[bkey, 'bno'], []), key=lambda k: (-(rec.at[k, 'width'] or 0), k)):
            walk(k, depth + 1)

    for k in d.loc[d.bno == jumbo, 'bkey']:
        walk(k, 0)
    for k in d.sort_values('level').bkey:          # rolls whose parent chain is not in the file
        if k not in seen:
            walk(k, int(rec.at[k, 'level']) if pd.notna(rec.at[k, 'level']) else 1)

    ci = conv.set_index('conv_po')
    gi = g0.loc[jumbo] if jumbo in g0.index else None
    ib = iss[iss.bkey.isin(d.bkey)]
    ib = {k: v for k, v in ib.groupby('bkey')}
    this = float(po_no) if po_no is not None else None
    num = lambda v: f'{v:g}' if pd.notna(v) else '-'
    rows = []
    for bkey, depth in order:
        b = rec.loc[bkey]
        root = depth == 0 and b.bno == jumbo
        made = float(gi['qty']) if root and gi is not None else b.created_qty
        base = {'depth': depth, 'roll': ('\u2003' * 2 * depth) + ('' if depth == 0 else '\u21b3 ') + b.bno,
                'batch': b.bno, 'width': b.width, 'item': b.item_name,
                'made_by': f"GRN {int(gi['grn_no'])}" if root and gi is not None and pd.notna(gi['grn_no'])
                else (str(int(b.conv_po)) if pd.notna(b.conv_po) else '-'),
                'cut_from': '-' if root else (b.parents or '-'), 'made_kg': made, 'stock_kg': b.current_stock}
        used = 0.0
        for r in (ib[bkey].rename(columns={'Production Order No': 'pon'}).itertuples() if bkey in ib else []):
            p = r.pon
            is_c = bool(r.is_conv)
            c = ci.loc[p] if is_c and p in ci.index else None
            if c is not None:
                c = c.iloc[0] if isinstance(c, pd.DataFrame) else c
            rows.append({**base, 'to_order': str(int(p)), 'to_type': f"{c['type']} order" if c is not None else
                         ('Conversion order' if is_c else 'FG order'),
                         'to_what': f"cut into {c['out_widths']} mm" if c is not None and pd.notna(c['out_widths']) else r.fg_name,
                         'issued_kg': r.issued_kg, 'this_po': this is not None and float(p) == this})
            used += r.issued_kg
        left = (made if pd.notna(made) else 0) - used
        if left > 0.05 or bkey not in ib:
            rows.append({**base, 'to_order': '-', 'to_type': 'Not issued in this file',
                         'to_what': f"stock {num(b.current_stock)} kg" if pd.notna(b.current_stock) else '-',
                         'issued_kg': max(left, 0.0), 'this_po': False})
    rows = pd.DataFrame(rows)

    cps = sorted({float(r) for r in rows.loc[rows.to_type.ne('FG order') & rows.to_order.ne('-'), 'to_order']})
    cuts = conv[conv.conv_po.isin(cps)][['conv_po', 'type', 'in_batches', 'W', 'out_batches', 'out_widths', 'n_out',
                                         'in_kg', 'out_kg', 'scrap_mm', 'unaccounted_kg', 'po_status']].copy()
    cuts['trim_mm'] = cuts.scrap_mm
    cuts['conv_po'] = cuts.conv_po.astype(int).astype(str)
    jr = rows[rows.depth.eq(0) & rows.batch.eq(jumbo)]
    issued = jr.loc[jr.to_order.ne('-'), 'issued_kg'].sum()
    info = {'jumbo': jumbo, 'width': gi['width'] if gi is not None else d.loc[d.bno == jumbo, 'width'].iloc[0],
            'item': gi['item_name'] if gi is not None else d.loc[d.bno == jumbo, 'item_name'].iloc[0],
            'grn_no': gi['grn_no'] if gi is not None else np.nan, 'grn_date': gi['grn_date'] if gi is not None else pd.NaT,
            'vendor': gi['vendor'] if gi is not None else '-', 'grn_kg': gi['qty'] if gi is not None else np.nan,
            'issued_kg': issued, 'not_seen_kg': max((gi['qty'] if gi is not None else issued) - issued, 0.0),
            'rolls': int((d.bno != jumbo).sum()),
            'fg_orders': int(rows.loc[rows.to_type.eq('FG order'), 'to_order'].nunique())}
    return rows, cuts, info
