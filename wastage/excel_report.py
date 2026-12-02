"""Write the wastage workbook (8 sheets, live formulas).

Summary · Slitting Orders · Slitting Breakdown · Layer Check · Layer Breakdown · Ideal Sizes · Data Issues · Method
"""
import numpy as np, pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter as CL
from .engine import IDEAL_MIN_ORDERS_MAT, IDEAL_MIN_ROLLS_MAT

F = 'Arial'
HFILL = PatternFill('solid', fgColor='1F3864'); HFONT = Font(name=F, bold=True, color='FFFFFF', size=10)
TFONT = Font(name=F, bold=True, size=14, color='1F3864'); SFONT = Font(name=F, italic=True, size=9, color='52514E')
BFONT = Font(name=F, size=10); BOLD = Font(name=F, size=10, bold=True); SEC = Font(name=F, bold=True, size=11, color='1F3864')
KEYFILL = PatternFill('solid', fgColor='FFF2CC')
KG, PCT, MM, INT, DATE = '#,##0.0', '0.00%', '#,##0', '#,##0', 'dd-mmm-yy'
OKL = ('Printing (L1)', 'Barrier/Sealant (L2+)')
OKS = ('Printing', 'Barrier/Sealant')  # Layer Check column S


def _clean(v):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return float(v)
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.to_pydatetime()
    if v is pd.NaT:
        return None
    return v


def data_quality_table(T, R, raw):
    """Data-quality problems: Area, Problem, Extent, Handling."""
    H = R['H']
    bat, iss, conv, po = T['bat'], T['iss'], T['conv'], T['po']
    fl = R['fgi']
    N_PCS = int((raw['UOM'] == 'PCS').sum()); N_UOM_BLANK = int(raw['UOM'].isna().sum() + (raw['UOM'] == '').sum())
    _fi = fl['inside_b2b'].dropna()
    INS390 = float((_fi % 390 == 0).mean()) if len(_fi) else 0.0
    _pl = po.dropna(subset=['b2b', 'file_L1'])
    L1MATCH = float((np.ceil(_pl.b2b / 10) * 10 == _pl.file_L1).mean()) if len(_pl) else 0.0
    chil = bat[bat.level > 0]
    ov = bat.set_index('bkey')[['created_qty']].join(iss.groupby('bkey').issued_kg.sum())
    nover = int((ov.issued_kg > ov.created_qty + 0.5).sum())
    dq = [
        ('Excluded material', f"{H['excl_materials']} is left out of every figure (paper, not film).", f"{H['excl_rows']:,} rows", 'Removed before the analysis.'),
        ('Units', f'UOM says "PCS" on {N_PCS:,} rows and is blank on {N_UOM_BLANK:,}, but film quantities are kilograms.', f'{len(raw):,} rows', 'Film quantities treated as kg; spouts/caps excluded.'),
        ('Row repetition', f'Each batch repeats once per order × WO line × parent. {len(raw):,} rows reduce to {len(bat):,} batches and {len(iss):,} batch-to-order issues.', f'{len(raw) - len(iss):,} repeated rows', 'De-duplicated before every sum; nothing counted twice.'),
        ('Multi-jumbo slitting orders', 'When an order slits several jumbos, every baby roll is listed under every jumbo.', f'{int((chil.n_roots > 1).sum()):,} rolls', 'Analysed per slitting order (all jumbos in vs all baby rolls out).'),
        ('No scrap records', 'The file has no scrap / waste transactions.', 'All orders', 'Waste calculated by the width rule.'),
        ('Lamination orders', 'Lamination orders have incomplete inputs (adhesive, second film missing).', f"{H['sc_excluded_orders']:,} orders", 'Not in the slitting wastage %.'),
        ('Invalid width combinations', 'Booked baby-roll widths add up to more than the jumbo width.', f"{int((conv.pattern_confidence == 'Invalid').sum())} orders", 'Only baby rolls <200 mm counted as waste for these.'),
        ('Inferred cut plans', 'Uneven baby rolls from several jumbos — cut plan reconstructed, not certain.', f"{int((conv.pattern_confidence == 'Low (inferred packing)').sum())} orders", f"Kept; their waste ({H['sc_inferred_kg']:,.0f} kg) shown separately."),
        ('Layer width columns', f'"Layer 1/2/3 Width MM" in the file match the layer rule on only {L1MATCH:.1%} of orders.', f'{len(po):,} orders', 'Ignored; layer widths recalculated from B2B and Inside B2B.'),
        ('Inside B2B width', f'Inside B2B is 390 or a multiple of 390 on {INS390:.0%} of FG lines — a default value, not a real width.', f'{len(fl):,} FG lines', 'Used as the rule says: barrier/sealant = CEILING(Inside B2B,10) + 10. Where Inside B2B is a 390 default, barrier/sealant extra width is overstated. Please confirm the real inside widths.'),
        ('Layer not recorded', '"Used In Layer" is "Layer Not Set" on FG issues.', f'{len(fl):,} FG lines', 'Layer taken from the FG Structure column: the roll film position (layer 1 = printing; 2+ = barrier/sealant). Only RMPO items counted.'),
        ('Layer rolls missing from the file', 'Some jobs have rolls for only one layer in the export (e.g. the BOPP printing rolls of a job are not in the file).', f"{H['ly_jobs_no_print']:,} jobs without printing rolls, {H['ly_jobs_no_barrier']:,} with printing rolls only (of {H['ly_jobs_total']:,})", 'Shown blank for that layer, not 0. A fuller ERP export is needed to measure those rolls.'),
        ('4-layer products', 'The rule names layers 1–3 only.', f"{int((fl.layers >= 4).sum()):,} FG lines", 'Layer 4 treated like barrier/sealant.'),
        ('Rolls narrower than the layer rule', f"Roll issued is narrower than its layer's required width ({H['ly_narrow_p']:,} printing, {H['ly_narrow_b']:,} barrier/sealant). Barrier/sealant rolls are usually issued at the printing width, not printing + 10.", f"{H['ly_narrow_lines']:,} FG lines, {H['ly_narrow_kg']:,.0f} kg", 'Not counted as extra width.'),
        ('Rolls <200 mm used in production', 'Rolls below 200 mm were issued to FG orders.', f"{int((fl.width < 200).sum())} lines", 'Flagged only.'),
        ('Batch number reuse', 'Same Batch No used for different item codes.', f"{int((bat.groupby('Batch No')['Batch Item Code'].nunique() > 1).sum())} batch nos", 'Batch key = Batch No + Item Code.'),
        ('Over-issued batches', 'Issued quantity exceeds the batch created quantity.', f'{nover} batches', 'Kept as recorded; flagged.'),
    ]
    return pd.DataFrame(dq, columns=['Area', 'Problem', 'Extent', 'Handling'])


def _title(ws, title, sub):
    ws['A1'] = title; ws['A1'].font = TFONT
    ws['A2'] = sub; ws['A2'].font = SFONT


def _header(ws, row, labels, widths=None):
    for j, lab in enumerate(labels, 1):
        c = ws.cell(row, j, lab); c.font = HFONT; c.fill = HFILL
        c.alignment = Alignment(wrap_text=True, vertical='center')
    ws.row_dimensions[row].height = 30
    for j, w in enumerate(widths or [], 1):
        ws.column_dimensions[CL(j)].width = w


def _table(ws, row, df, spec):
    """spec: list of (label, column-or-callable, fmt). callable(r, row) -> value/formula."""
    _header(ws, row, [s[0] for s in spec])
    for i, rec in enumerate(df.itertuples(index=False), row + 1):
        d = rec._asdict()
        for j, (_, src, fmt) in enumerate(spec, 1):
            v = src(d, i) if callable(src) else _clean(d.get(src))
            c = ws.cell(i, j, v); c.font = BFONT
            if fmt: c.number_format = fmt
    return row + len(df)


def write_workbook(T, R, raw, OUT, source_name='uploaded file'):
    conv = T['conv']
    H = R['H']
    wb = Workbook()

    # ------------------------------------------------------------ Slitting Orders
    so = wb.active; so.title = 'Slitting Orders'
    s = conv[conv.scrap_scope == 'Yes'].sort_values('conv_po').reset_index(drop=True)
    s = s.rename(columns=lambda c: c.replace(' ', '_'))
    _title(so, 'Slitting orders — jumbo in vs baby rolls out',
           'One row per slitting order. Waste = baby rolls narrower than 200 mm only. Waste kg = input kg × width of rolls <200 mm ÷ total jumbo width. Yellow columns are formulas.')
    hr = 4
    spec = [('Slitting PO', 'conv_po', None), ('Date', 'po_date', DATE), ('Status', 'po_status', None),
            ('Jumbo batch(es)', 'in_batches', None), ('Material', 'in_materials', None), ('Jumbo width (mm)', 'W', MM),
            ('Baby-roll widths', 'out_widths', None), ('Cut plan per jumbo', 'pattern', None), ('Jumbos side by side (sets)', 'sets', INT),
            ('Cut plan certainty', 'certainty', None),
            ('Input kg', 'in_kg', KG), ('Baby rolls made kg', 'out_kg', KG),
            ('Total jumbo width (mm)', lambda d, i: f'=F{i}*I{i}', MM),
            ('Baby rolls <200 mm (mm)', 'lt200_lane_mm', MM), ('Booked kg of rolls <200 mm', 'out_lt200_kg', KG),
            ('Waste kg (baby rolls <200 mm)', lambda d, i: f'=IF(J{i}="Invalid widths",O{i},K{i}*N{i}/M{i})', KG),
            ('Wastage %', lambda d, i: f'=IF(K{i}>0,P{i}/K{i},0)', PCT),
            ('Month', 'po_month', None)]
    last = _table(so, hr, s, spec)
    for j, w in enumerate([10, 10, 10, 22, 30, 9, 18, 20, 8, 14, 11, 11, 10, 11, 11, 12, 9, 9], 1):
        so.column_dimensions[CL(j)].width = w
    for col in 'MPQ':
        for i in range(hr + 1, last + 1):
            so[f'{col}{i}'].fill = KEYFILL
    so.freeze_panes = so.cell(hr + 1, 2); so.auto_filter.ref = f'A{hr}:R{last}'
    SO = lambda col: f"'Slitting Orders'!${col}${hr + 1}:${col}${last}"

    # ------------------------------------------------------------ Layer Check
    lc = wb.create_sheet('Layer Check')
    f = R['fgi'].sort_values(['Production Order No', 'Batch No']).reset_index(drop=True).copy()
    f['po_month'] = pd.to_datetime(f['po_date']).dt.strftime('%Y-%m')
    _title(lc, 'Layer check — roll width issued vs width the layer needs',
           'Printing (L1) = CEILING(B2B,10). Barrier/Sealant = CEILING(Inside B2B,10) + 10. '
           'Layer (column S) from the Excel: Used In Layer when filled, else the roll film found in the FG Structure (layer 1 = printing; 2+ = barrier/sealant). Only RMPO items.')
    spec = [('FG order', 'Production_Order_No', None), ('Date', 'po_date', DATE), ('FG item', 'fg_name_po', None),
            ('Roll batch', 'Batch_No', None), ('Material', 'item_name', None), ('Roll width (mm)', 'width', MM),
            ('Issued kg', 'issued_kg', KG), ('Laminate layers', 'layers', INT), ('B2B (mm)', 'b2b', MM), ('Inside B2B (mm)', 'inside_b2b', MM),
            ('Printing L1 (mm)', lambda d, i: f'=IF(I{i}="","",CEILING(I{i},10))', MM),
            ('Barrier/Sealant L2+ (mm)', lambda d, i: f'=IF(J{i}="","",CEILING(J{i},10)+10)', MM),
            ('Matched layer', lambda d, i: f'=IF(AND(S{i}<>"Printing",S{i}<>"Barrier/Sealant"),"Layer not identified",IF(OR(F{i}="",IF(S{i}="Printing",K{i},L{i})=""),"No B2B data",IF(F{i}>=IF(S{i}="Printing",K{i},L{i})-0.5,IF(S{i}="Printing","Printing (L1)","Barrier/Sealant (L2+)"),"Roll narrower than required")))', None),
            ('Required width (mm)', lambda d, i: f'=IF(M{i}="No B2B data","",IF(S{i}="Printing",K{i},L{i}))', MM),
            ('Extra width (mm)', lambda d, i: f'=IF(N{i}="","",F{i}-N{i})', MM),
            ('Extra kg', lambda d, i: f'=IF(OR(M{i}="Printing (L1)",M{i}="Barrier/Sealant (L2+)"),G{i}*O{i}/F{i},0)', KG),
            ('Month', 'po_month', None), ('Item code', 'Batch_Item_Code', None),
            ('Layer (from Structure: L1 = Printing, L2+ = Barrier/Sealant)', 'material_layer', None)]
    f = f.rename(columns=lambda c: c.replace(' ', '_'))
    llast = _table(lc, hr, f, spec)
    for j, w in enumerate([10, 10, 34, 18, 30, 9, 10, 8, 8, 9, 9, 10, 20, 10, 9, 10, 9, 11, 18], 1):
        lc.column_dimensions[CL(j)].width = w
    for col in 'KLMNOP':
        for i in range(hr + 1, llast + 1):
            lc[f'{col}{i}'].fill = KEYFILL
    lc.freeze_panes = lc.cell(hr + 1, 2); lc.auto_filter.ref = f'A{hr}:S{llast}'
    LC = lambda col: f"'Layer Check'!${col}${hr + 1}:${col}${llast}"

    # ------------------------------------------------------------ Slitting Breakdown
    sb = wb.create_sheet('Slitting Breakdown', 1)
    _title(sb, 'Slitting waste — breakdown', 'All figures are formulas over Slitting Orders.')
    r = 4

    def sblock(r, title, key_col, keys, fmt=None):
        sb.cell(r, 1, title).font = SEC
        r += 1
        _header(sb, r, ['Value', 'Orders', 'Input kg', 'Waste kg (baby rolls <200 mm)', 'Wastage %'])
        for k in keys:
            r += 1
            c = sb.cell(r, 1, _clean(k)); c.font = BFONT
            if fmt: c.number_format = fmt
            sb.cell(r, 2, f'=COUNTIFS({SO(key_col)},A{r})').number_format = INT
            for j, col in zip(range(3, 5), 'KP'):
                sb.cell(r, j, f'=SUMIFS({SO(col)},{SO(key_col)},A{r})').number_format = KG
            sb.cell(r, 5, f'=IF(C{r}>0,D{r}/C{r},0)').number_format = PCT
        return r + 2
    r = sblock(r, 'By jumbo width (mm)', 'F', R['sc_width'].W.tolist(), MM)
    r = sblock(r, 'By month', 'R', R['sc_month'].po_month.tolist())
    r = sblock(r, 'By material', 'E', R['sc_mat'].in_materials.tolist())
    sb.cell(r, 1, 'Slitting combinations that create waste (top 40)').font = SEC
    cmb = R['sc_combo'].head(40).copy()
    _table(sb, r + 1, cmb, [('Jumbo width (mm)', 'W', MM), ('Combination per jumbo', 'combo', None), ('Material', 'materials', None),
                            ('Baby rolls <200 mm per jumbo (mm)', 'waste_mm', '#,##0.0'), ('Waste % of width', 'waste_pct_w', PCT),
                            ('Orders', 'orders', INT), ('Input kg', 'in_kg', KG), ('Waste kg', 'scrap_kg', KG)])
    for j, w in enumerate([32, 30, 30, 16, 11, 9, 12, 12], 1):
        sb.column_dimensions[CL(j)].width = w

    # ------------------------------------------------------------ Layer Breakdown
    lb = wb.create_sheet('Layer Breakdown')
    _title(lb, 'Extra roll width over the layer rule — breakdown', 'Formulas over Layer Check. Only rolls matched to a layer are counted.')
    r = 4

    def ok_sum(col, key_col, a):
        return '+'.join(f'SUMIFS({LC(col)},{LC(key_col)},{a},{LC("S")},"{x}",{LC("M")},"<>No B2B data")' for x in OKS)

    def ok_cnt(key_col, a):
        return '+'.join(f'COUNTIFS({LC(key_col)},{a},{LC("S")},"{x}",{LC("M")},"<>No B2B data")' for x in OKS)

    def lblock(r, title, key_col, keys):
        lb.cell(r, 1, title).font = SEC
        r += 1
        _header(lb, r, ['Value', 'Roll issues', 'Issued kg', 'Extra kg', 'Extra %'])
        for k in keys:
            r += 1
            lb.cell(r, 1, _clean(k)).font = BFONT
            if key_col == 'S':
                lb.cell(r, 2, f'=COUNTIFS({LC("S")},A{r},{LC("M")},"<>No B2B data")').number_format = INT
                lb.cell(r, 3, f'=SUMIFS({LC("G")},{LC("S")},A{r},{LC("M")},"<>No B2B data")').number_format = KG
                lb.cell(r, 4, f'=SUMIFS({LC("P")},{LC("S")},A{r})').number_format = KG
            else:
                lb.cell(r, 2, '=' + ok_cnt(key_col, f'A{r}')).number_format = INT
                lb.cell(r, 3, '=' + ok_sum('G', key_col, f'A{r}')).number_format = KG
                lb.cell(r, 4, f'=SUMIFS({LC("P")},{LC(key_col)},A{r})').number_format = KG
            lb.cell(r, 5, f'=IF(C{r}>0,D{r}/C{r},0)').number_format = PCT
        return r + 2
    r = lblock(r, 'By layer (from roll material)', 'S', list(OKS))
    r = lblock(r, 'By month', 'Q', R['ly_month'].po_month.tolist())
    r = lblock(r, 'By material', 'E', R['ly_mat'].item_name.tolist())
    ms = R['ly_mat_sum']
    lb.cell(r, 1, 'SUMMARY BY MATERIAL — printing (L1) and barrier/sealant (L2+)').font = SEC
    _table(lb, r + 1, ms, [('Layer', 'layer', None), ('Material', 'material', None), ('Roll widths used (mm)', 'roll_widths', None),
                           ('Jobs', 'orders', INT), ('Issued kg', 'issued_kg', KG), ('Extra kg', 'extra_kg', KG), ('Extra %', 'extra_pct', PCT),
                           ('Avg extra (mm)', 'avg_extra_mm', '0.0')])
    for j, w in enumerate([40, 40, 30, 10, 13, 12, 10, 12], 1):
        lb.column_dimensions[CL(j)].width = w

    # ------------------------------------------------------------ Ideal Sizes
    isz = wb.create_sheet('Ideal Sizes')
    _title(isz, 'Ideal jumbo and baby-roll sizes — by material',
           f"Worked out from the file provided ({H['id_from']:%d-%b-%Y} to {H['id_to']:%d-%b-%Y}). The material is the film of the jumbo; its baby rolls are the same film.")
    isz['A3'] = 'Minimum slitting orders to judge a jumbo width (per material)'; isz['A3'].font = BOLD
    isz['D3'] = IDEAL_MIN_ORDERS_MAT; isz['D3'].font = BOLD; isz['D3'].fill = KEYFILL
    isz['E3'] = 'Ideal = enough orders AND wastage % at or below the overall slitting wastage % (Summary B10).'; isz['E3'].font = SFONT
    isz['A5'] = 'IDEAL SIZES BY MATERIAL'; isz['A5'].font = SEC
    bm = R['id_by_mat']
    r = _table(isz, 6, bm, [('Material', 'in_materials', None), ('Ideal jumbo widths (mm)', 'ideal_jumbo', None),
                            ('Ideal baby-roll widths (mm)', 'ideal_baby', None), ('Best zero-waste cut plans (jumbo → baby rolls)', 'best_plans', None),
                            ('Slitting orders', 'orders', INT), ('Jumbo input kg', 'in_kg', KG), ('Wastage %', 'scrap_pct', PCT),
                            ('All jumbo widths used (mm)', 'jumbo_used', None)]) + 3
    isz.cell(r, 1, 'JUMBO WIDTHS PER MATERIAL — formulas over Slitting Orders').font = SEC
    jm = R['id_jumbo_mat'].reset_index(drop=True)
    jspec = [('Material', 'in_materials', None), ('Jumbo width (mm)', 'W', MM),
             ('Orders', lambda d, i: f'=COUNTIFS({SO("E")},A{i},{SO("F")},B{i})', INT),
             ('Input kg', lambda d, i: f'=SUMIFS({SO("K")},{SO("E")},A{i},{SO("F")},B{i})', KG),
             ('Total waste kg', lambda d, i: f'=SUMIFS({SO("P")},{SO("E")},A{i},{SO("F")},B{i})', KG),
             ('Wastage %', lambda d, i: f'=IF(D{i}>0,E{i}/D{i},0)', PCT),
             ('Verdict', lambda d, i: f'=IF(C{i}<$D$3,"Too few orders to judge",IF(F{i}<=Summary!$B$10,"Ideal","Review"))', None),
             ('Best cut plan (zero waste, most kg)', 'best_plan', None)]
    jl = _table(isz, r + 1, jm, jspec)
    for i in range(r + 2, jl + 1):
        isz[f'F{i}'].fill = KEYFILL; isz[f'G{i}'].fill = KEYFILL
    r = jl + 3
    isz.cell(r, 1, f"BABY-ROLL WIDTHS PER MATERIAL (≥200 mm) — Ideal = at least {IDEAL_MIN_ROLLS_MAT} rolls and cut in zero-waste orders at least as often as the average roll ({H['id_baby_bench']:.0%})").font = SEC
    bl = _table(isz, r + 1, R['id_baby_mat'], [('Material', 'in_materials', None), ('Baby-roll width (mm)', 'width', MM), ('Rolls', 'rolls', INT),
                                               ('Kg made', 'kg', KG), ('Rolls cut with zero waste', 'zero_waste_pct', PCT), ('Verdict', 'verdict', None),
                                               ('Cut from jumbo (mm)', 'main_jumbo', None)])
    r = bl + 3
    isz.cell(r, 1, 'ZERO-WASTE CUT PLANS PER MATERIAL (widths known exactly)').font = SEC
    _table(isz, r + 1, R['id_plans_mat'].sort_values(['in_materials', 'in_kg'], ascending=[True, False]),
           [('Material', 'in_materials', None), ('Jumbo width (mm)', 'W', MM), ('Baby-roll widths per jumbo', 'combo', None),
            ('Orders', 'orders', INT), ('Input kg', 'in_kg', KG)])
    for j, w in enumerate([38, 30, 40, 50, 14, 14, 22, 40], 1):
        isz.column_dimensions[CL(j)].width = w
    isz.freeze_panes = 'B7'

    # ------------------------------------------------------------ Summary
    sm = wb.create_sheet('Summary', 0)
    _title(sm, 'Jumbo Roll Wastage — Summary', f'Source: {source_name} · {len(raw):,} rows. All numbers are formulas over the detail sheets.')
    sm.column_dimensions['A'].width = 58; sm.column_dimensions['B'].width = 18; sm.column_dimensions['C'].width = 60
    rows = [
        ('STAGE 1 — SLITTING WASTE (jumbo in vs baby rolls out)', None, None, None),
        ('Slitting orders', f'=COUNT({SO("A")})', INT, ''),
        ('Jumbo input kg', f'=SUM({SO("K")})', KG, ''),
        ('Rule', 'See note', None, 'Only baby rolls narrower than 200 mm are waste'),
        ('Waste — baby rolls <200 mm (kg)', f'=SUM({SO("P")})', KG, 'Input kg × width of rolls <200 mm ÷ jumbo width'),
        ('TOTAL SLITTING WASTE (kg)', '=B8', KG, ''),
        ('SLITTING WASTAGE %', '=IF(B6>0,B9/B6,0)', PCT, 'Slitting waste ÷ jumbo input'),
        ('Orders creating waste', f'=COUNTIF({SO("P")},">0.001")', INT, ''),
        ('Lamination orders not covered', H['sc_excluded_orders'], INT, 'Inputs incomplete in the file'),
        (None, None, None, None),
        (None, None, None, None),
        ('STAGE 2 — ROLL WIDER THAN THE LAYER NEEDS (FG orders)', None, None, None),
        ('Rule', 'See note', None, 'Printing L1 = CEILING(B2B,10); Barrier/Sealant = CEILING(Inside B2B,10) + 10'),
        ('Roll issues with the layer identified', '=' + '+'.join(f'COUNTIFS({LC("S")},"{x}",{LC("M")},"<>No B2B data")' for x in OKS), INT, 'Layer from the Structure column: L1 = printing; L2+ = barrier/sealant'),
        ('Film kg issued to FG orders (layer identified)', '=' + '+'.join(f'SUMIFS({LC("G")},{LC("S")},"{x}",{LC("M")},"<>No B2B data")' for x in OKS), KG, 'Includes rolls narrower than the rule (0 extra)'),
        ('Extra width kg', f'=SUM({LC("P")})', KG, 'Issued kg × extra width ÷ roll width'),
        ('EXTRA WIDTH %', '=IF(B18>0,B19/B18,0)', PCT, 'Extra width kg ÷ film kg issued to FG orders'),
        ('Rolls exactly the required width', '=' + '+'.join(f'COUNTIFS({LC("O")},">=-0.5",{LC("O")},"<=0.5",{LC("M")},"{x}")' for x in OKL), INT, ''),
        ('Rolls narrower than the rule (0 extra)', f'=COUNTIF({LC("M")},"Roll narrower than required")', INT, 'See Data Issues'),
        (None, None, None, None),
        ('Stage 1 and Stage 2 are measured on different totals (jumbo input vs film issued to FG orders), so they are shown side by side and not added.', None, None, None),
    ]
    for i, (lab, val, fmt, note) in enumerate(rows, 4):
        if lab is None:
            continue
        a = sm.cell(i, 1, lab)
        a.font = SEC if val is None else (BOLD if lab.isupper() or lab.startswith(('TOTAL', 'SLITTING W', 'EXTRA W')) else BFONT)
        if val is not None:
            b = sm.cell(i, 2, val); b.font = BOLD if lab.startswith(('TOTAL', 'SLITTING W', 'EXTRA W')) else BFONT
            if fmt: b.number_format = fmt
            if lab.startswith(('SLITTING W', 'EXTRA W')): b.fill = KEYFILL
        if note:
            sm.cell(i, 3, note).font = SFONT
    assert sm['A10'].value == 'SLITTING WASTAGE %' and sm['A20'].value == 'EXTRA WIDTH %'

    # ------------------------------------------------------------ Data Issues + Method
    dq = wb.create_sheet('Data Issues')
    _title(dq, 'Data issues found in the file', 'What looks wrong in the export and how the analysis handles it.')
    _table(dq, 4, data_quality_table(T, R, raw), [('Area', 'Area', None), ('Problem', 'Problem', None), ('Extent', 'Extent', None), ('Handling', 'Handling', None)])
    for col, w in zip('ABCD', [28, 70, 26, 50]):
        dq.column_dimensions[col].width = w
    for row in dq.iter_rows(min_row=5):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical='top')

    me = wb.create_sheet('Method')
    _title(me, 'Method', 'Rules and columns used.')
    lines = [
        'STAGE 1 — SLITTING WASTE',
        '• A slitting order = rows with the same "Slitting Prod Order No". Jumbo in = batches issued to that order ("Issued Qty This Batch"); baby rolls out = batches created by it ("Batch Created Qty").',
        '• Widths come from "Used Material Width MM".',
        '• Only a baby roll narrower than 200 mm is waste. Nothing else counts as slitting waste.',
        '• Waste kg = input kg × width of the baby rolls <200 mm ÷ total jumbo width (every lane of a jumbo has the same length and thickness).',
        '• If more baby rolls were made than fit one jumbo width, they are grouped into jumbos side by side (sets). Uneven groups are reconstructed and marked "Inferred cut plan".',
        '• Example: 970 → 450 + 350 + 150 → the 150 mm roll is waste → 150/970 = 15.5% of the input kg.',
        '',
        'STAGE 2 — ROLL WIDER THAN THE LAYER NEEDS',
        '• Printing layer (L1) = CEILING(B2B Width MM, 10). Barrier and sealant layers (L2, L3, L4) = CEILING(Inside B2B Width MM, 10) + 10.',
        '• Only RMPO items are counted (MAC machine resources are not). Layer = position of the roll film in the FG Structure column (layer 1 = printing; 2+ = barrier/sealant; a laminate such as METPET + LDPE takes the outermost layer it covers).',
        '• Extra kg = issued kg × (roll width − required width) ÷ roll width. Rolls narrower than every required width are flagged, not counted.',
        '• The file\'s own "Layer 1/2/3 Width MM" columns are not used (see Data Issues).',
        '',
        'NOT INCLUDED',
        f"• {H['excl_materials']} ({H['excl_rows']:,} rows) — removed from every figure.",
        '• Extra issue over planned quantity, edge trim at printing/lamination beyond the layer rule, weight differences between booked input and output.',
    ]
    for i, t in enumerate(lines, 4):
        me.cell(i, 1, t).font = SEC if t.isupper() else BFONT
        me.cell(i, 1).alignment = Alignment(wrap_text=True, vertical='top')
    me.column_dimensions['A'].width = 140

    for ws in wb.worksheets:
        ws.sheet_view.showGridLines = False
    wb.save(OUT)
