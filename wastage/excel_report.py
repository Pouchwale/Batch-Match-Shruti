"""Write the analysis workbook. Usage: python -I write_excel.py <workdir> <out.xlsx>"""
import numpy as np, pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter as CL
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.label import DataLabelList




def data_quality_table(T, R, raw):
    """Data-quality problems: Area, Problem, Extent, Handling."""
    H = R['H']
    bat, iss, conv, po = T['bat'], T['iss'], T['conv'], T['po']
    H = R['H']
    EXTRACT_END = max(raw['Batch Created On'].max(), raw['Last Issue Date'].max())
    GRN_MIN, GRN_MAX = raw['GRN Date'].min(), raw['GRN Date'].max()
    N_PCS = int((raw['UOM'] == 'PCS').sum()); N_UOM_BLANK = int(raw['UOM'].isna().sum() + (raw['UOM'] == '').sum())
    N_MISSING_IN = int((conv.n_in_found != conv.n_in_stated).sum())
    EXACT_SHARE = H['recon_exact'] / H['recon_orders'] if H['recon_orders'] else 0
    _wb = R['fam']['worst_bought_trim_pct'] if len(R['fam']) else pd.Series([0.0])
    NARROW_MAX = float(_wb.max()) if _wb.notna().any() else 0.0
    _f = R['fgi']; _fi = _f['inside_b2b'].dropna()
    INS390 = float((_fi % 390 == 0).mean()) if len(_fi) else 0.0
    INSGT = float(_f['inside_gt_b2b'].mean()) if len(_f) else 0.0
    _pl = po.dropna(subset=['b2b', 'file_L1'])
    L1MATCH = float((np.ceil(_pl.b2b / 10) * 10 == _pl.file_L1).mean()) if len(_pl) else 0.0
    N_GT1300 = int((bat['width'] > 1300).sum())
    chil = bat[bat.level > 0]
    ov = bat.set_index('bkey')[['created_qty']].join(iss.groupby('bkey').issued_kg.sum())
    nover = int((ov.issued_kg > ov.created_qty + 0.5).sum())
    b0 = bat[(bat.level == 0) & bat.is_film].set_index('bkey').join(iss.groupby('bkey').issued_kg.sum()).fillna({'issued_kg': 0})
    vanish = b0[(b0.created_qty - b0.issued_kg - b0.current_stock) > 1]
    fl = R['fgi']
    multi_line = int((iss.n_issue_lines > 1).sum())
    dq = [
        ('Units', f'UOM column says "PCS" on {N_PCS:,} rows and is blank on {N_UOM_BLANK:,}, but film quantities are kilograms (a 1250 mm jumbo of ~250 is KG, not pieces).', f'{len(raw):,} rows', 'Quantities treated as KG; spout/cap quantities (true pieces) excluded.'),
        ('Row repetition', 'The extract is flattened: each batch repeats once per production order × BOM/WO line × parent jumbo. ' + f'{len(raw):,} rows collapse to {len(bat):,} batches and {len(iss):,} batch-to-order issues.', f'{len(raw) - len(iss):,} redundant rows', 'De-duplicated before every sum; no issued quantity counted twice.'),
        ('Multi-input conversion orders', 'When a slitting/lamination order consumes several jumbos, every output roll is listed under every parent jumbo, so a roll cannot be tied to one specific jumbo.', f'{int((chil.n_roots > 1).sum()):,} child batches with >1 root jumbo', 'Analysis done at conversion-order level (inputs vs outputs of the order), not per parent row.'),
        ('Missing inputs', 'Conversion orders whose "Input Batches in Slitting PO" count differs from the input batches present in the extract (jumbos received before the extract window).', f"{int((conv.n_in_found != conv.n_in_stated).sum())} orders", 'Excluded from KG reconciliation.'),
        ('Open orders', 'Conversion orders still Released (outputs may still be booked).', f"{int((conv.po_status == 'Released').sum())} orders", 'Excluded from KG reconciliation; still listed in R4.'),
        ('Placeholder output qty', 'Output rolls booked with Batch Created Qty ≤ 1.', f"{int(bat[bat.conv_po.notna()].placeholder_qty.sum())} rolls / {int((conv.out_placeholder_n > 0).sum())} orders", 'Orders excluded from KG reconciliation.'),
        ('Backflushed output', 'Reconciled slitting orders where output KG equals input KG exactly — trim and scrap not weighed.', f"{H['recon_exact']:,} of {H['recon_orders']:,} orders", 'Kept; flagged. Measured loss on these is zero by construction.'),
        ('Output > input', 'Slitting output KG exceeds input KG (impossible physically).', f"{H['recon_over']:,} orders, {H['recon_over_kg']:,.0f} KG", 'Kept in net unaccounted; gross loss shown separately in R5.'),
        ('No scrap records', 'No scrap / waste transaction type exists in the file.', 'All orders', 'Scrap calculated by width rule (R4 AS–AU, R5 section D, R8); recorded kg difference reported as unaccounted, never as scrap.'),
        ('Lamination inputs incomplete', 'Lamination orders lack adhesive and often the second substrate in this GRN-rooted extract; output usually exceeds visible input.', f"{int(conv.type.str.startswith('Lamination').sum())} orders", 'Excluded from wastage %; listed in R4 for reference.'),
        ('Layer width columns', f'File columns "Layer 1/2/3 Width MM" match the stated Layer-1 rule on only {L1MATCH:.1%} of orders.', f"{len(po):,} orders", 'Recomputed: L1=CEILING(B2B,10); L2=L3=CEILING(Inside B2B,10)+10.'),
        ('Inside B2B width', f'Inside B2B is a multiple of 390 on {INS390:.0%} of FG issue lines and exceeds B2B on {INSGT:.0%} — looks like a placeholder, not a measured width.', f"{int((fl.inside_gt_b2b).sum()):,} of {len(fl):,} FG issue lines (inside > B2B)", 'Layer 2/3 extra width reported but marked low reliability.'),
        ('Layer not recorded', '"Used In Layer" is "Layer Not Set" on every FG issue.', f"{len(fl):,} FG issue lines", 'Layer inferred (least-excess match) and labelled inferred.'),
        ('4-layer structures', 'Laminate Layers = 4 but the rule defines only Layers 1–3.', f"{int(fl.layer4_rule_missing.sum()):,} FG issue lines", 'Layer 4 not calculated (rule needed).'),
        ('Empty columns', 'Customer Name, Exact Required Width MM, Extra Width MM, Extra Width Pct are 100% blank; Width Check is always "Width NA".', '4+1 columns', 'Required/extra width computed in FG_Issue_Detail.'),
        ('Rolls narrower than requirement', 'Baby roll narrower than every computed required width of the FG order.', f"{int(fl.inferred_layer.str.startswith('Roll narrower').sum()):,} FG issue lines", 'Flagged; suggests B2B or rule mismatch for those FG items.'),
        ('Rolls <200 mm used in production', 'Rolls below 200 mm (unusable by rule) were issued to FG orders.', f"{int((fl.width < 200).sum())} lines, {fl.loc[fl.width < 200, 'issued_kg'].sum():,.0f} KG", 'Still classified unusable per rule; flagged for review of the rule.'),
        ('Invalid width combinations', 'Booked baby-roll widths add up to more than the jumbo width.', f"{int((conv.pattern_confidence == 'Invalid').sum())} orders", 'Listed in R6d; excluded from width metrics.'),
        ('Ambiguous slit patterns', 'Uneven output sets could not be split into jumbo sets with certainty.', f"{int((conv.pattern_confidence == 'Low (inferred packing)').sum())} orders", 'Excluded from width headline; shown in R6e Part B.'),
        ('Batch number reuse', 'Same Batch No used for different item codes.', f"{int((bat.groupby('Batch No')['Batch Item Code'].nunique() > 1).sum())} batch nos", 'Batch key = Batch No + Item Code.'),
        ('Batch number case', 'Same batch written "j/…" and "J/…".', f"{bat['Batch No'].nunique() - bat['Batch No'].str.upper().nunique()} pairs", 'Treated as recorded; flagged.'),
        ('Disappearing jumbo stock', 'Level-0 film batches with no issue and zero current stock (returned, transferred or adjusted outside this extract).', f"{len(vanish)} batches, {(vanish.created_qty - vanish.issued_kg - vanish.current_stock).sum():,.0f} KG", 'Not counted as consumption or waste; needs stock-ledger check.'),
        ('Over-issued batches', 'Σ issued quantity exceeds batch created quantity.', f"{nover} batches", 'Kept as recorded; flagged.'),
        ('Split issue lines', 'Same batch issued to the same order in more than one line (e.g. 3.8 + 373.5 KG on one issue doc).', f"{multi_line} batch-order pairs", 'Summed. If any were true duplicates the input is overstated.'),
        ('Non-film GRN items', 'Inks, adhesives, solvents, spouts sit in the same RM-Laminates group.', f"{len(R['nonfilm'])} items", 'Excluded from jumbo analysis (R1 bottom).'),
        ('Length data', 'No length/metre column; GSM/density not in the file.', 'All batches', 'Theoretical length shown for mono films only (standard densities: LDPE 0.92, PET 1.40, BOPP 0.905, Al 2.71); never used in wastage.'),
    ]
    dqd = pd.DataFrame(dq, columns=['Area', 'Problem', 'Extent', 'Handling'])
    return dqd


def write_workbook(T, R, raw, OUT, source_name='uploaded file'):
    """Write the full analysis workbook (formulas live; Excel recalculates on open)."""
    bat, iss, conv, po = T['bat'], T['iss'], T['conv'], T['po']
    H = R['H']
    EXTRACT_END = max(raw['Batch Created On'].max(), raw['Last Issue Date'].max())
    GRN_MIN, GRN_MAX = raw['GRN Date'].min(), raw['GRN Date'].max()
    N_PCS = int((raw['UOM'] == 'PCS').sum()); N_UOM_BLANK = int(raw['UOM'].isna().sum() + (raw['UOM'] == '').sum())
    N_MISSING_IN = int((conv.n_in_found != conv.n_in_stated).sum())
    EXACT_SHARE = H['recon_exact'] / H['recon_orders'] if H['recon_orders'] else 0
    _wb = R['fam']['worst_bought_trim_pct'] if len(R['fam']) else pd.Series([0.0])
    NARROW_MAX = float(_wb.max()) if _wb.notna().any() else 0.0
    _f = R['fgi']; _fi = _f['inside_b2b'].dropna()
    INS390 = float((_fi % 390 == 0).mean()) if len(_fi) else 0.0
    INSGT = float(_f['inside_gt_b2b'].mean()) if len(_f) else 0.0
    _pl = po.dropna(subset=['b2b', 'file_L1'])
    L1MATCH = float((np.ceil(_pl.b2b / 10) * 10 == _pl.file_L1).mean()) if len(_pl) else 0.0
    N_GT1300 = int((bat['width'] > 1300).sum())
    F = 'Arial'
    HFILL = PatternFill('solid', fgColor='1F3864'); HFONT = Font(name=F, bold=True, color='FFFFFF', size=10)
    TFONT = Font(name=F, bold=True, size=14, color='1F3864'); SFONT = Font(name=F, italic=True, size=9, color='52514E')
    BFONT = Font(name=F, size=10); BOLD = Font(name=F, size=10, bold=True)
    INPUT = Font(name=F, size=10, color='0000FF'); LINK = Font(name=F, size=10, color='008000')
    KPI_FILL = PatternFill('solid', fgColor='EAF1FB'); WARN_FILL = PatternFill('solid', fgColor='FFF4E5')
    thin = Side(style='thin', color='D9D9D9'); BOX = Border(top=thin, bottom=thin, left=thin, right=thin)
    KG = '#,##0.0;(#,##0.0);-'; MM = '#,##0;(#,##0);-'; PCT = '0.00%;(0.00%);-'; INT = '#,##0;(#,##0);-'; DT = 'dd-mmm-yyyy'

    wb = Workbook(); wb.remove(wb.active)

    def title(ws, t, sub=None):
        ws['A1'] = t; ws['A1'].font = TFONT
        if sub:
            ws['A2'] = sub; ws['A2'].font = SFONT
        ws.sheet_view.showGridLines = False

    def table(ws, df, cols, r0=4, widths=None, filt=True, freeze=True):
        """cols: list of (header, source, fmt). source = df column name or callable(r)->formula string."""
        for j, (h, _, _) in enumerate(cols, 1):
            c = ws.cell(r0, j, h); c.font = HFONT; c.fill = HFILL
            c.alignment = Alignment(wrap_text=True, vertical='center'); c.border = BOX
        ws.row_dimensions[r0].height = 42
        vals = {h: df[src].tolist() for h, src, _ in cols if isinstance(src, str)}
        for i in range(len(df)):
            r = r0 + 1 + i
            for j, (h, src, fmt) in enumerate(cols, 1):
                if isinstance(src, str):
                    v = vals[h][i]
                    if isinstance(v, float) and np.isnan(v): v = None
                    elif v is pd.NaT: v = None
                    elif isinstance(v, (np.integer,)): v = int(v)
                    elif isinstance(v, (np.floating,)): v = float(v)
                    elif isinstance(v, (np.bool_, bool)): v = 'Yes' if v else 'No'
                    elif isinstance(v, pd.Timestamp): v = v.to_pydatetime()
                    c = ws.cell(r, j, v); c.font = BFONT
                else:
                    c = ws.cell(r, j, src(r)); c.font = BFONT
                if fmt: c.number_format = fmt
        for j, (h, _, _) in enumerate(cols, 1):
            ws.column_dimensions[CL(j)].width = (widths or {}).get(h, max(10, min(40, len(h) + 2)))
        if freeze: ws.freeze_panes = ws.cell(r0 + 1, 2)
        if filt and len(df): ws.auto_filter.ref = f'A{r0}:{CL(len(cols))}{r0 + len(df)}'
        return r0 + 1, r0 + len(df)

    def text_block(ws, r, lines, col=1, width=None):
        for ln in lines:
            c = ws.cell(r, col, ln)
            c.font = BOLD if ln.startswith('■') else BFONT
            c.alignment = Alignment(wrap_text=True, vertical='top')
            r += 1
        return r

    def bar(ws, anchor, title_, cats, vals, ytitle, w=18, h=8, pct=False):
        ch = BarChart(); ch.type = 'col'; ch.title = title_; ch.style = 10
        ch.add_data(vals, titles_from_data=True); ch.set_categories(cats)
        ch.y_axis.title = ytitle; ch.legend = None; ch.width = w; ch.height = h
        s = ch.series[0]; s.graphicalProperties.solidFill = '2A78D6'; s.graphicalProperties.line.solidFill = '2A78D6'
        ch.y_axis.majorGridlines.spPr = None
        if pct: ch.y_axis.numFmt = '0.0%'
        ch.y_axis.delete = False; ch.x_axis.delete = False
        ws.add_chart(ch, anchor)

    # ============ sheet order placeholders ============
    names = ['Summary', 'Column Mapping', 'Method & Assumptions', 'Data Quality', 'R1 Receipts', 'R2 Jumbo Consumption',
             'R3 Baby Roll Production', 'R4 Width Allocation', 'R4 Baby Roll Detail', 'R5 Wastage Analysis',
             'R6a By Jumbo Width', 'R6b Baby Width Frequency', 'R6c Best Combinations', 'R6d Sub-200 Remnants',
             'R6e Reusable Remnants', 'R6f Highest Loss Orders', 'R6g Item-wise Wastage', 'R6h FG Layer Width Check',
             'R7 Recommendations', 'R7 Jumbo Width Fit', 'R8 Scrap by Width Rule', 'Clean_Batches', 'Clean_Issues', 'FG_Issue_Detail']
    WS = {n: wb.create_sheet(n) for n in names}

    # ================= R4 Width Allocation (calculation core) =================
    c4 = conv.copy()
    order = {'Slitting': 0, 'Rewind / same width': 1, 'Lamination + slitting': 2, 'Lamination': 3}
    c4['o'] = c4['type'].map(order).fillna(9); c4 = c4.sort_values(['o', 'conv_po']).reset_index(drop=True)
    for col in ['sets', 'lane_mm_total', 'lt200_lane_mm', 'rem_unusable_mm', 'rem_reusable_mm']:
        c4[col] = c4[col].fillna(0)
    c4['recon'] = np.where(c4.kg_reconcilable, 'Yes', 'No'); c4['scrap'] = 0.0
    c4['pattern_confidence'] = c4['pattern_confidence'].fillna('n/a (not slitting / mixed widths)')
    c4['certainty'] = c4['certainty'].fillna('n/a')
    ws = WS['R4 Width Allocation']
    title(ws, 'Report 4 — Width Allocation & Slitting Analysis (one row per conversion/slitting order)',
          'Black = formula, blue = input you can override (confirmed scrap). Widths in mm, quantities in KG — never mixed. Source rows: see Clean_Issues / Clean_Batches.')
    cols4 = [
        ('Slitting / Conversion PO No', 'conv_po', '0'), ('PO Date', 'po_date', DT), ('PO Status', 'po_status', None),
        ('Order Type', 'type', None), ('Jumbo Batch No(s)', 'in_batches', None), ('Jumbo Item Code(s)', 'in_items', None),
        ('Jumbo Material', 'in_materials', None), ('Jumbo Width W (mm)', 'W', MM), ('Input Batches Stated', 'n_in_stated', INT),
        ('Input Batches Found', 'n_in_found', INT), ('Baby-Roll Batch Nos', 'out_batches', None),
        ('Individual Baby-Roll Widths (mm)', 'out_widths', None), ('Slitting Pattern per Jumbo Set', 'pattern', None),
        ('Pattern Basis', 'pattern_basis', None), ('Pattern Confidence', 'pattern_confidence', None),
        ('Jumbo Sets (k)', 'sets', INT),
        ('Total Jumbo Width (mm) =W×k', lambda r: f'=IF(P{r}>0,H{r}*P{r},0)', MM),
        ('Total Baby-Roll Width (mm)', 'lane_mm_total', MM),
        ('Remaining Width (mm)', lambda r: f'=IF(P{r}>0,Q{r}-R{r},0)', MM),
        ('Remaining per Set (mm)', 'remaining_per_set', None),
        ('Baby Rolls <200 mm (mm)', 'lt200_lane_mm', MM),
        ('Remaining <200 mm — Unusable (mm)', 'rem_unusable_mm', MM),
        ('Remaining ≥200 mm — Reusable Remnant (mm)', 'rem_reusable_mm', MM),
        ('Usable Baby-Roll Width (mm)', lambda r: f'=R{r}-U{r}', MM),
        ('Unusable Width (mm)', lambda r: f'=U{r}+V{r}', MM),
        ('Width Utilization %', lambda r: f'=IF(Q{r}>0,X{r}/Q{r},"")', PCT),
        ('Width Wastage %', lambda r: f'=IF(Q{r}>0,Y{r}/Q{r},"")', PCT),
        ('Width Combination Status', lambda r: f'=IF(P{r}=0,"n/a",IF(S{r}<-0.5,"INVALID - exceeds jumbo",IF(ABS(S{r})<=0.5,IF(U{r}>0,"Complete width - includes rolls <200 mm","Complete width utilization"),IF(V{r}>0,"Remainder <200 mm",IF(W{r}>0,"Reusable remnant","Rolls <200 mm")))))', None),
        ('Input KG Issued', 'in_kg', KG), ('Output KG (all baby rolls)', 'out_kg', KG),
        ('Output KG — Rolls <200 mm (unusable)', 'out_lt200_kg', KG),
        ('Usable Output KG', lambda r: f'=AD{r}-AE{r}', KG),
        ('Confirmed Scrap KG (none recorded)', 'scrap', KG),
        ('Unaccounted KG', lambda r: f'=AC{r}-AF{r}-AE{r}-AG{r}', KG),
        ('Material Utilization %', lambda r: f'=IF(AC{r}>0,AF{r}/AC{r},"")', PCT),
        ('Unaccounted %', lambda r: f'=IF(AC{r}>0,AH{r}/AC{r},"")', PCT),
        ('KG Reconcilable?', 'recon', None), ('Exclusion Reason', 'exclusion_reason', None),
        ('Baby-Roll Stock KG (current)', 'out_stock_kg', KG), ('Jumbo Issue Doc Nos', 'in_issue_nos', None),
        ('Output Item', 'output_item', None), ('Output Item Name', 'output_item_name', None),
        ('Scrap Rule Applies?', 'scrap_scope', None), ('Cut Plan Certainty', 'certainty', None),
        ('Scrap KG — Leftover Strip <200 mm', lambda r: f'=IF(AQ{r}="Yes",IF(O{r}="Invalid",0,(AC{r}-BA{r})*V{r}/Q{r}),0)', KG),
        ('Scrap KG — Baby Rolls <200 mm', lambda r: f'=IF(AQ{r}="Yes",IF(O{r}="Invalid",AE{r},(AC{r}-BA{r})*U{r}/Q{r}),0)', KG),
        ('Total Waste KG (strip + rolls <200 + extra issue)', lambda r: f'=AS{r}+AT{r}+BA{r}', KG),
        ('Wastage %', lambda r: f'=IF(AND(AQ{r}="Yes",AC{r}>0),AU{r}/AC{r},"")', PCT),
        ('Usable KG (width share)', lambda r: f'=IF(AQ{r}="Yes",IF(O{r}="Invalid",AD{r}-AE{r},(AC{r}-BA{r})*X{r}/Q{r}),0)', KG),
        ('Reusable Remnant KG ≥200 mm (width share)', lambda r: f'=IF(AQ{r}="Yes",IF(O{r}="Invalid",0,(AC{r}-BA{r})*W{r}/Q{r}),0)', KG),
        ('PO Month', 'po_month', None),
        ('Required KG (Prod Order Planned Qty)', 'planned_kg', KG),
        ('Extra Issue KG = Issued − MAX(Required, Rolls Made)', lambda r: f'=IF(AND(AQ{r}="Yes",AZ{r}<>""),MAX(0,AC{r}-MAX(AZ{r},AD{r})),0)', KG),
    ]
    assert len(cols4) == 53, len(cols4)
    w4 = {'Jumbo Batch No(s)': 30, 'Baby-Roll Batch Nos': 30, 'Individual Baby-Roll Widths (mm)': 26, 'Slitting Pattern per Jumbo Set': 28,
          'Pattern Basis': 26, 'Jumbo Material': 26, 'Exclusion Reason': 30, 'Width Combination Status': 22, 'Output Item Name': 34}
    f4, l4 = table(ws, c4, cols4, widths=w4)
    for r in range(f4, l4 + 1):
        ws.cell(r, 33).font = INPUT
    R4 = "'R4 Width Allocation'!"
    def rng(col): return f"{R4}${col}${f4}:${col}${l4}"
    CONF = ['"High"', '"Medium (KG disagrees)"']
    def sum_conf(col, extra=''):
        return '+'.join(f'SUMIFS({rng(col)},{rng("O")},{c}{extra})' for c in CONF)

    # ================= R5 Wastage Analysis =================
    ws = WS['R5 Wastage Analysis']
    title(ws, 'Report 5 — Wastage Analysis (all figures are live formulas over R4 Width Allocation)',
          'MAIN RESULT = section D (scrap by width rule, from row 35). A = recorded ERP kg check; B = width totals for exact cut plans; C = FG-stage extra width.')
    rows5 = [
        ('■ A. Quantity-based (KG) — reconciled slitting orders', None, None, None),
        ('Reconciled slitting orders (count)', f'=COUNTIFS({rng("AK")},"Yes")', INT, 'Closed slitting/rewind orders with all input batches present and no placeholder output qty'),
        ('Total jumbo material issued (KG)', f'=SUMIFS({rng("AC")},{rng("AK")},"Yes")', KG, 'Σ Issued Qty of jumbo batches to these orders'),
        ('Total usable baby-roll output (KG)', f'=SUMIFS({rng("AF")},{rng("AK")},"Yes")', KG, 'Σ Batch Created Qty of output rolls ≥200 mm'),
        ('Output rolls <200 mm — unusable (KG)', f'=SUMIFS({rng("AE")},{rng("AK")},"Yes")', KG, 'Recorded output, classified unusable per the 200 mm rule'),
        ('Total scrap recorded in ERP (KG)', f'=SUMIFS({rng("AG")},{rng("AK")},"Yes")', KG, 'NO scrap transactions exist in the file — width-rule scrap is in section D'),
        ('Total unaccounted quantity (KG)', f'=SUMIFS({rng("AH")},{rng("AK")},"Yes")', KG, 'Input − usable − <200 output − scrap (net; includes orders where output > input)'),
        ('   of which: orders with loss (KG)', f'=SUMIFS({rng("AH")},{rng("AK")},"Yes",{rng("AH")},">0")', KG, 'Gross loss on orders where output < input'),
        ('   of which: orders with gain (KG)', f'=SUMIFS({rng("AH")},{rng("AK")},"Yes",{rng("AH")},"<0")', KG, 'Output booked above input — physically impossible for slitting; a data error'),
        ('Recorded-scrap wastage %', '=IFERROR(B9/B6,0)', PCT, 'Recorded scrap ÷ input. 0% only because scrap is not recorded — see section D'),
        ('Unusable output % (<200 mm rolls)', '=IFERROR(B8/B6,0)', PCT, ''),
        ('Unaccounted % (net)', '=IFERROR(B10/B6,0)', PCT, 'NOT classified as scrap (rule 6B)'),
        ('Gross loss % (loss orders only)', '=IFERROR(B11/B6,0)', PCT, 'Upper-bound measured loss, ignoring orders with gains'),
        ('Material utilization % (usable output ÷ input)', '=IFERROR(B7/B6,0)', PCT, ''),
        ('Coverage: reconciled input ÷ all slitting input', f'=IFERROR(B6/(SUMIFS({rng("AC")},{rng("D")},"Slitting")+SUMIFS({rng("AC")},{rng("D")},"Rewind / same width")),0)', PCT, 'Share of slitting KG the KG method could verify'),
        ('Orders booked with output = input exactly', H['recon_exact'], INT, 'Backflushed bookings: trim/edge waste is not measured on these orders'),
        ('', None, None, None),
        ('■ B. Width-based (theoretical) — slitting patterns with High/Medium confidence', None, None, None),
        ('Slitting orders analysed (count)', '=' + '+'.join(f'COUNTIFS({rng("O")},{c})' for c in CONF), INT, 'Low-confidence (ambiguous) and invalid patterns excluded — see R6e/R6d'),
        ('Total jumbo width processed (mm × sets)', '=' + sum_conf('Q'), MM, ''),
        ('Usable baby-roll width (mm)', '=' + sum_conf('X'), MM, 'Baby rolls 200–1300 mm'),
        ('Baby rolls <200 mm (mm)', '=' + sum_conf('U'), MM, ''),
        ('Remaining width <200 mm — unusable (mm)', '=' + sum_conf('V'), MM, ''),
        ('Remaining width ≥200 mm — reusable (mm)', '=' + sum_conf('W'), MM, 'Not counted as waste'),
        ('Width-based wastage %', '=IFERROR((B25+B26)/B23,0)', PCT, '(Rolls <200 + remainder <200) ÷ total jumbo width'),
        ('Width utilization %', '=IFERROR(B24/B23,0)', PCT, ''),
        ('Reusable remnant %', '=IFERROR(B27/B23,0)', PCT, ''),
        ('', None, None, None),
        ('■ C. FG-stage extra width (theoretical, Layer 1 only — see R6h)', None, None, None),
        ('KG-weighted extra width over Layer-1 requirement', "='R6h FG Layer Width Check'!C7", PCT, 'Baby roll width − CEILING(B2B,10); the trim cut away at printing/lamination'),
        ('', None, None, None),
        ('■ D. WASTAGE — width rule + extra issue, all slitting orders (MAIN RESULT)', None, None, None),
        ('Slitting orders covered (count)', f'=COUNTIFS({rng("AQ")},"Yes")', INT, 'All slitting/rewind orders with a known jumbo width (lamination orders excluded)'),
        ('Slitting input (KG)', f'=SUMIFS({rng("AC")},{rng("AQ")},"Yes")', KG, 'Σ jumbo / parent-roll KG issued to these orders'),
        ('Usable baby rolls 200–1300 mm (KG)', f'=SUM({rng("AW")})', KG, '(Input − extra issue) × usable width ÷ jumbo width'),
        ('Reusable remnant strips ≥200 mm (KG)', f'=SUM({rng("AX")})', KG, 'Not scrap: can be used for another order'),
        ('Scrap — leftover strips <200 mm (KG)', f'=SUM({rng("AS")})', KG, 'Jumbo width − Σ baby widths, when below 200 mm'),
        ('Scrap — baby rolls <200 mm (KG)', f'=SUM({rng("AT")})', KG, 'Every baby roll narrower than 200 mm'),
        ('Waste — extra material issued over requirement (KG)', f'=SUM({rng("BA")})', KG, 'Issued − MAX(Prod Order Planned Qty, baby rolls made); extra made into rolls is not waste'),
        ('TOTAL WASTE (KG)', f'=SUM({rng("AU")})', KG, 'Strip scrap + narrow-roll scrap + extra issue'),
        ('WASTAGE % (waste ÷ slitting input)', '=IFERROR(B43/B37,0)', PCT, 'Main wastage figure'),
        ('MATERIAL UTILIZATION % (usable ÷ input)', '=IFERROR(B38/B37,0)', PCT, ''),
        ('Orders creating waste (count)', f'=COUNTIFS({rng("AU")},">0.001")', INT, ''),
        ('   of which scrap from inferred cut plans (KG)', f'=SUMIFS({rng("AU")},{rng("AR")},"Inferred cut plan")', KG, 'Rolls from several jumbos could not be split with certainty'),
        ('Lamination orders not covered (count)', f'=COUNTIFS({rng("AQ")},"No")', INT, 'Lamination inputs (adhesive, 2nd film) are incomplete in the file'),
    ]
    for i, (lab, f, fmt, note) in enumerate(rows5):
        r = 4 + i
        a = ws.cell(r, 1, lab); a.font = BOLD if lab.startswith('■') or not lab.startswith(' ') and f is not None and 'of which' not in lab else BFONT
        if lab.startswith('■'): a.font = Font(name=F, bold=True, size=11, color='1F3864')
        if f is not None:
            c = ws.cell(r, 2, f); c.number_format = fmt; c.font = BOLD; c.fill = KPI_FILL; c.border = BOX
            if isinstance(f, (int, float)): c.font = Font(name=F, size=10, bold=True, color='0000FF')
        if note: ws.cell(r, 3, note).font = SFONT
    ws.column_dimensions['A'].width = 52; ws.column_dimensions['B'].width = 18; ws.column_dimensions['C'].width = 90
    # sanity: verify label->row mapping used above
    LBL = {4 + i: x[0] for i, x in enumerate(rows5)}
    assert LBL[6].startswith('Total jumbo material') and LBL[9].startswith('Total scrap recorded') and LBL[37].startswith('Slitting input') and LBL[42].startswith('Waste — extra') and LBL[43].startswith('TOTAL WASTE') and LBL[44].startswith('WASTAGE') and LBL[23].startswith('Total jumbo width') and LBL[28].startswith('Width-based') and LBL[33].startswith('KG-weighted'), LBL

    # ================= R6a By Jumbo Width (formulas) =================
    bw = R['sc_width'][['W']].dropna().reset_index(drop=True)
    ws = WS['R6a By Jumbo Width']
    title(ws, 'Report 6a — Jumbo-width-wise wastage (live SUMIFS over R4)', 'Columns N–P = scrap by width rule (all slitting orders, main result). D–I: exact cut plans only. J–M: reconciled recorded kg. Sorted by slitting input kg.')
    colsA = [('Jumbo Width (mm)', 'W', MM),
             ('Slitting Orders', lambda r: '=' + '+'.join(f'COUNTIFS({rng("H")},A{r},{rng("O")},{c})' for c in CONF), INT),
             ('Jumbo Sets', lambda r: '=' + sum_conf('P', f',{rng("H")},A{r}'), INT),
             ('Total Jumbo Width (mm)', lambda r: '=' + sum_conf('Q', f',{rng("H")},A{r}'), MM),
             ('Usable Width (mm)', lambda r: '=' + sum_conf('X', f',{rng("H")},A{r}'), MM),
             ('Unusable Width (mm)', lambda r: '=' + sum_conf('Y', f',{rng("H")},A{r}'), MM),
             ('Reusable Remnant (mm)', lambda r: '=' + sum_conf('W', f',{rng("H")},A{r}'), MM),
             ('Width Wastage %', lambda r: f'=IFERROR(F{r}/D{r},0)', PCT),
             ('Width Utilization %', lambda r: f'=IFERROR(E{r}/D{r},0)', PCT),
             ('Reconciled Input KG', lambda r: f'=SUMIFS({rng("AC")},{rng("H")},A{r},{rng("AK")},"Yes")', KG),
             ('Reconciled Usable Output KG', lambda r: f'=SUMIFS({rng("AF")},{rng("H")},A{r},{rng("AK")},"Yes")', KG),
             ('Unaccounted KG', lambda r: f'=SUMIFS({rng("AH")},{rng("H")},A{r},{rng("AK")},"Yes")', KG),
             ('Unaccounted %', lambda r: f'=IFERROR(L{r}/J{r},0)', PCT),
             ('Slitting Input KG (all orders)', lambda r: f'=SUMIFS({rng("AC")},{rng("H")},A{r},{rng("AQ")},"Yes")', KG),
             ('Total Waste KG', lambda r: f'=SUMIFS({rng("AU")},{rng("H")},A{r},{rng("AQ")},"Yes")', KG),
             ('Wastage %', lambda r: f'=IFERROR(O{r}/N{r},0)', PCT)]
    fa, la = table(ws, bw, colsA)
    bar(ws, 'R4', 'Wastage % (width rule) by jumbo width (top 15 by KG)', Reference(ws, min_col=1, min_row=fa, max_row=fa + 14),
        Reference(ws, min_col=16, min_row=fa - 1, max_row=fa + 14), 'Wastage %', pct=True)
    bar(ws, 'R22', 'Unaccounted KG % by jumbo width (top 15 by KG)', Reference(ws, min_col=1, min_row=fa, max_row=fa + 14),
        Reference(ws, min_col=13, min_row=fa - 1, max_row=fa + 14), 'Unaccounted %', pct=True)

    # ================= R1 =================
    ws = WS['R1 Receipts']
    title(ws, 'Report 1 — Raw Material (RMPO jumbo) Receipt Summary', 'Level-0 GRN batches of film items only (inks, adhesives, solvents, spouts excluded — listed at bottom). Qty column labelled PCS in the ERP is treated as KG (see Data Quality).')
    r1 = R['r1']
    f1, l1 = table(ws, r1, [('RMPO Item Code', 'Batch Item Code', None), ('Item Description', 'item_name', None), ('Jumbo Width (mm)', 'jumbo_width_mm', MM),
                           ('Total GRN Qty (KG)', 'grn_kg', KG), ('Jumbo Batches Received', 'n_batches', INT), ('First GRN Date', 'first_grn', DT),
                           ('Last GRN Date', 'last_grn', DT), ('Supplier(s)', 'suppliers', None), ('GRN Nos', 'grn_nos', None), ('Current Jumbo Stock (KG)', 'current_stock_kg', KG)],
                    widths={'Item Description': 44, 'Supplier(s)': 44, 'GRN Nos': 40})
    r = l1 + 1
    ws.cell(r, 1, 'TOTAL').font = BOLD
    for col in 'DEJ':
        c = ws[f'{col}{r}']; c.value = f'=SUM({col}{f1}:{col}{l1})'; c.font = BOLD; c.number_format = KG if col != 'E' else INT
    R1TOT = r
    r += 3; ws.cell(r, 1, 'Excluded non-film GRN items (not jumbo rolls)').font = BOLD
    nf = R['nonfilm']
    table(ws, nf, [('Item Code', 'Batch Item Code', None), ('Item Name', 'item_name', None), ('Qty (unit as recorded)', 'qty', KG), ('Batches', 'n_batches', INT)],
          r0=r + 1, filt=False, freeze=False, widths={'Item Name': 44})
    ws.freeze_panes = 'B5'

    # ================= R2 =================
    ws = WS['R2 Jumbo Consumption']
    title(ws, 'Report 2 — Jumbo Roll Consumption Summary (level-0 film batches)', 'Each batch-to-order issue counted once (de-duplicated from the per-WO-line repetition in the source).')
    f2, l2 = table(ws, R['r2'], [('Item Code', 'Batch Item Code', None), ('Item Description', 'item_name', None), ('Jumbo Width (mm)', 'jumbo_width_mm', MM),
                                 ('Total Issued (KG)', 'issued_kg', KG), ('Issued to Slitting/Conversion (KG)', 'issued_to_conv_kg', KG),
                                 ('Issued Direct to FG/Other (KG)', 'issued_direct_kg', KG), ('Jumbo Batches Consumed', 'n_batches', INT),
                                 ('No. of Orders', 'n_orders', INT), ('Production Orders', 'production_orders', None),
                                 ('First Issue', 'first_issue', DT), ('Last Issue', 'last_issue', DT)],
                   widths={'Item Description': 44, 'Production Orders': 50})
    r = l2 + 1; ws.cell(r, 1, 'TOTAL').font = BOLD
    for col in 'DEFG':
        c = ws[f'{col}{r}']; c.value = f'=SUM({col}{f2}:{col}{l2})'; c.font = BOLD; c.number_format = KG if col != 'G' else INT
    R2TOT = r

    # ================= R3 =================
    ws = WS['R3 Baby Roll Production']
    title(ws, 'Report 3 — Baby Roll Production Summary (outputs of slitting orders)',
          'Layer widths: L1 = CEILING(B2B,10); L2 = L3 = CEILING(Inside B2B,10)+10; only for layers that exist. Shown as the most frequent value across consuming FG orders (detail: FG_Issue_Detail).')
    f3, l3 = table(ws, R['r3'], [('Baby-Roll Item Code', 'Batch Item Code', None), ('Item Name', 'item_name', None), ('Baby-Roll Width (mm)', 'baby_width_mm', MM),
                                 ('Width Class', 'roll_class', None), ('Produced (KG)', 'produced_kg', KG), ('Batches Produced', 'n_batches', INT),
                                 ('Current Stock (KG)', 'stock_kg', KG), ('FG Orders Consuming', 'fg_orders', INT), ('Issued to FG (KG)', 'fg_issued_kg', KG),
                                 ('Layer 1 Width (mm)', 'common_L1', MM), ('Layer 2 Width (mm)', 'common_L2', MM), ('Layer 3 Width (mm)', 'common_L3', MM),
                                 ('% Issues Roll ≥ Required', 'pct_roll_ge_required', PCT), ('Median Extra Width (mm)', 'median_extra_mm', MM),
                                 ('First Made', 'first_made', DT), ('Last Made', 'last_made', DT)], widths={'Item Name': 44})
    r = l3 + 1; ws.cell(r, 1, 'TOTAL').font = BOLD
    for col in 'EFG':
        c = ws[f'{col}{r}']; c.value = f'=SUM({col}{f3}:{col}{l3})'; c.font = BOLD; c.number_format = KG if col != 'F' else INT
    R3TOT = r

    # ================= R4 detail =================
    ws = WS['R4 Baby Roll Detail']
    title(ws, 'Report 4 detail — every baby roll with its slitting order and jumbo batch(es)', 'Source rows refer to the original Sheet1 row numbers.')
    d4 = R['r4d'].sort_values(['conv_po', 'Batch No'])
    table(ws, d4, [('Slitting PO', 'conv_po', '0'), ('PO Status', 'po_status', None), ('Order Type', 'type', None), ('Jumbo Batch No(s)', 'jumbo_batches', None),
                   ('Jumbo Width (mm)', 'W', MM), ('Jumbo KG Issued to PO', 'jumbo_kg', KG), ('Baby-Roll Batch No', 'Batch No', None),
                   ('Baby-Roll Item', 'Batch Item Code', None), ('Item Name', 'item_name', None), ('Baby-Roll Width (mm)', 'width', MM),
                   ('Width Class', 'roll_class', None), ('Created KG', 'created_qty', KG), ('Current Stock KG', 'current_stock', KG),
                   ('Created On', 'created_on', DT), ('Receipt No', 'receipt_no', '0'), ('Pattern', 'pattern', None),
                   ('Pattern Confidence', 'pattern_confidence', None), ('Theoretical Length m (mono film only)', 'est_length_m', INT), ('Source Rows', 'src_rows', None)],
          widths={'Jumbo Batch No(s)': 30, 'Item Name': 40, 'Pattern': 26, 'Source Rows': 30})

    # ================= R6b-g =================
    ws = WS['R6b Baby Width Frequency']
    title(ws, 'Report 6b — Most frequently produced baby-roll widths')
    fb, lb = table(ws, R['bw'], [('Baby-Roll Width (mm)', 'width', MM), ('Rolls Produced', 'n_rolls', INT), ('KG Produced', 'kg', KG),
                                 ('Slitting Orders', 'n_orders', INT), ('Distinct Items', 'items', INT), ('Width Class', 'roll_class', None)])
    bar(ws, 'H4', 'Top 20 baby-roll widths by number of rolls', Reference(ws, min_col=1, min_row=fb, max_row=fb + 19),
        Reference(ws, min_col=2, min_row=fb - 1, max_row=fb + 19), 'Rolls produced', w=22)

    combo_cols = [('Jumbo Width (mm)', 'W', MM), ('Slitting Combination (per set)', 'combo', None), ('Orders', 'orders', INT), ('Jumbo Sets', 'sets', INT),
                  ('Input KG', 'in_kg', KG), ('Remaining per Set (mm)', 'remaining_per_set', None), ('Width Utilization %', 'width_util_pct', PCT),
                  ('Width Wastage %', 'width_waste_pct', PCT), ('Unusable mm (total)', 'unusable_mm', MM), ('Remainder <200 mm (total)', 'rem_unusable_mm', MM),
                  ('Materials', 'materials', None), ('Sample Orders', 'sample_orders', None)]
    cw = {'Slitting Combination (per set)': 34, 'Materials': 40, 'Sample Orders': 40}
    ws = WS['R6c Best Combinations']
    title(ws, 'Report 6c — Best-utilization combinations (100% of jumbo width used), most frequent first', 'High/Medium-confidence patterns. Group these widths together when planning.')
    table(ws, R['best'], combo_cols, widths=cw)
    ws = WS['R6d Sub-200 Remnants']
    title(ws, 'Report 6d — Combinations that create unusable width (<200 mm rolls or remainders)', 'Highest width wastage % first. Below: invalid combinations (booked widths exceed jumbo).')
    fd, ld = table(ws, R['lt200'], combo_cols, widths=cw)
    inv = conv[conv.pattern_confidence == 'Invalid']
    r = ld + 3; ws.cell(r, 1, f'INVALID combinations — combined baby-roll width exceeds jumbo width ({len(inv)} orders)').font = BOLD
    table(ws, inv, [('Slitting PO', 'conv_po', '0'), ('Jumbo Width (mm)', 'W', MM), ('Baby-Roll Widths', 'out_widths', None), ('Total Baby Width (mm)', 'lane_mm_total', MM),
                    ('Excess (mm)', 'rem_negative_mm', MM), ('Input KG', 'in_kg', KG), ('Output KG', 'out_kg', KG), ('Jumbo Batches', 'in_batches', None)],
          r0=r + 1, filt=False, freeze=False)

    ws = WS['R6e Reusable Remnants']
    title(ws, 'Report 6e — Reusable remnants', 'Part A: recorded baby-roll stock (usable, not waste). Part B: low-confidence orders whose inferred pattern leaves ≥200 mm (verify on the floor).')
    st = R['stock'].copy(); st['aged'] = np.where(st.age_days > 90, 'Aged >90 days', '')
    fe, le = table(ws, st, [('Baby-Roll Batch No', 'Batch No', None), ('Item', 'Batch Item Code', None), ('Item Name', 'item_name', None), ('Width (mm)', 'width', MM),
                            ('Width Class', 'roll_class', None), ('Stock KG', 'current_stock', KG), ('Created On', 'created_on', DT), ('Age (days)', 'age_days', INT),
                            ('Ageing Flag', 'aged', None), ('From Slitting PO', 'conv_po', '0'), ('Jumbo Width (mm)', 'W', MM), ('Source Rows', 'src_rows', None)],
                    widths={'Item Name': 42, 'Source Rows': 26})
    lowc = conv[(conv.pattern_confidence == 'Low (inferred packing)') & (conv.rem_reusable_mm > 0)]
    r = le + 3; ws.cell(r, 1, f'Part B — inferred reusable remainders (≥200 mm), low confidence ({len(lowc)} orders, {lowc.rem_reusable_mm.sum():,.0f} mm)').font = BOLD
    table(ws, lowc, [('Slitting PO', 'conv_po', '0'), ('Jumbo Width (mm)', 'W', MM), ('Baby-Roll Widths', 'out_widths', None), ('Inferred Pattern', 'pattern', None),
                     ('Remaining per Set', 'remaining_per_set', None), ('Reusable mm', 'rem_reusable_mm', MM), ('Input KG', 'in_kg', KG), ('Output KG', 'out_kg', KG),
                     ('Material', 'in_materials', None)], r0=r + 1, filt=False, freeze=False, widths={'Baby-Roll Widths': 30, 'Inferred Pattern': 34})

    ws = WS['R6f Highest Loss Orders']
    title(ws, 'Report 6f — Highest-wastage production combinations', 'Part A: top 100 reconciled orders by unaccounted KG. Part B: top 100 by width wastage %.')
    wk = R['worst_kg']
    fk, lk = table(ws, wk, [('Slitting PO', 'conv_po', '0'), ('Jumbo Width (mm)', 'W', MM), ('Material', 'in_materials', None), ('Jumbo Batches', 'in_batches', None),
                            ('Baby-Roll Widths', 'out_widths', None), ('Input KG', 'in_kg', KG), ('Output KG', 'out_kg', KG), ('Unaccounted KG', 'unaccounted_kg', KG),
                            ('Unaccounted %', 'loss_pct', PCT), ('PO Date', 'po_date', DT)], widths={'Material': 30, 'Jumbo Batches': 30, 'Baby-Roll Widths': 26})
    ww = R['worst_width']
    r = lk + 3; ws.cell(r, 1, 'Part B — highest width wastage % (High/Medium confidence)').font = BOLD
    table(ws, ww, [('Slitting PO', 'conv_po', '0'), ('Jumbo Width (mm)', 'W', MM), ('Material', 'in_materials', None), ('Pattern', 'pattern', None),
                   ('Remaining per Set', 'remaining_per_set', None), ('Rolls <200 mm (mm)', 'lt200_lane_mm', MM), ('Remainder <200 mm', 'rem_unusable_mm', MM),
                   ('Width Wastage %', 'width_waste_pct', PCT), ('Input KG', 'in_kg', KG)], r0=r + 1, filt=False, freeze=False)

    ws = WS['R6g Item-wise Wastage']
    title(ws, 'Report 6g — Item-wise wastage (by jumbo input item)', 'KG columns: reconciled orders. Width columns: High/Medium-confidence patterns. Sorted by unaccounted KG.')
    table(ws, R['items'], [('Jumbo Item(s)', 'in_items', None), ('Item Name', 'item_name', None), ('Jumbo Width (mm)', 'W', MM), ('Reconciled Orders', 'orders', INT),
                           ('Input KG', 'in_kg', KG), ('Output KG', 'out_kg', KG), ('Unaccounted KG', 'unaccounted_kg', KG), ('Unaccounted %', 'unaccounted_pct', PCT),
                           ('Width Orders', 'w_orders', INT), ('Total Jumbo Width (mm)', 'total_W_mm', MM), ('Unusable mm', 'unusable_mm', MM),
                           ('Remainder <200 mm', 'rem_unusable_mm', MM), ('Width Wastage %', 'width_waste_pct', PCT)], widths={'Item Name': 44})

    # ---- R6h FG layer check summary ----
    fgi = R['fgi']
    ws = WS['R6h FG Layer Width Check']
    title(ws, 'Report 6h — FG-stage width check: baby-roll width vs required layer width',
          'Layer actually used is NOT recorded ("Layer Not Set"); it is inferred as the required width the roll covers with least excess. Detail: FG_Issue_Detail.')
    ws['A4'] = 'Measure'; ws['B4'] = 'Layer 1 (B2B based)'; ws['C4'] = 'Value'
    for c in ('A4', 'B4', 'C4'):
        ws[c].font = HFONT; ws[c].fill = HFILL
    FD = "FG_Issue_Detail!"
    nfg = len(fgi) + 4
    lines = [('FG issue lines analysed', f'=COUNTA({FD}A6:A{nfg})', INT),
             ('Issue lines matched to Layer 1', f'=COUNTIFS({FD}$Q$6:$Q${nfg},"L1")', INT),
             ('KG-weighted extra width over Layer 1 %', f'=IFERROR(SUMPRODUCT(({FD}$Q$6:$Q${nfg}="L1")*{FD}$H$6:$H${nfg}*{FD}$S$6:$S${nfg}/{FD}$F$6:$F${nfg})/SUMIFS({FD}$H$6:$H${nfg},{FD}$Q$6:$Q${nfg},"L1"),0)', PCT),
             ('Median extra width at Layer 1 (mm) — value', float(fgi.loc[fgi.inferred_layer == 'L1', 'extra_width_mm'].median()), MM),
             ('Issue lines where roll is NARROWER than every required width', f'=COUNTIFS({FD}$Q$6:$Q${nfg},"Roll narrower*")', INT),
             ('Issue lines with roll <200 mm (unusable rule breached)', f'=COUNTIFS({FD}$F$6:$F${nfg},"<200")', INT),
             ('Issue lines where Inside B2B > B2B (suspect master data)', f'=COUNTIFS({FD}$W$6:$W${nfg},"Yes")', INT),
             ('Issue lines on 4-layer structures (no rule for layer 4)', f'=COUNTIFS({FD}$X$6:$X${nfg},"Yes")', INT),
             ('Issue lines matched to L2/L3 (inside-B2B based — low reliability)', f'=COUNTIFS({FD}$Q$6:$Q${nfg},"L2*")', INT)]
    for i, (lab, f, fmt) in enumerate(lines):
        r = 5 + i
        ws.cell(r, 1, lab).font = BFONT; c = ws.cell(r, 3, f); c.number_format = fmt; c.font = BOLD; c.fill = KPI_FILL
        if not str(f).startswith('='): c.font = Font(name=F, bold=True, color='0000FF')
    ws.column_dimensions['A'].width = 62; ws.column_dimensions['B'].width = 20; ws.column_dimensions['C'].width = 16
    ex = fgi[fgi.inferred_layer == 'L1'].copy(); ex['band'] = pd.cut(ex.extra_width_mm, [-0.1, 0, 10, 20, 40, 80, 130, 10000], labels=['0', '1-10', '11-20', '21-40', '41-80', '81-130', '>130'])
    eb = ex.groupby('band', observed=False).agg(lines=('issued_kg', 'size'), kg=('issued_kg', 'sum')).reset_index(); eb['band'] = eb['band'].astype(str)
    ws.cell(16, 1, 'Distribution of Layer-1 extra width').font = BOLD
    fe2, le2 = table(ws, eb, [('Extra width band (mm)', 'band', None), ('Issue lines', 'lines', INT), ('Issued KG', 'kg', KG)], r0=17, filt=False, freeze=False)
    ws.column_dimensions['A'].width = 62
    bar(ws, 'E4', 'Layer-1 extra width: issue lines by band (mm)', Reference(ws, min_col=1, min_row=fe2, max_row=le2),
        Reference(ws, min_col=2, min_row=fe2 - 1, max_row=le2), 'Issue lines')

    ws = WS['FG_Issue_Detail']
    title(ws, 'FG issue detail — each baby-roll / jumbo issue to an FG production order with computed layer widths')
    fgi2 = fgi.copy(); fgi2['inside_gt_b2b'] = np.where(fgi2.inside_gt_b2b, 'Yes', 'No'); fgi2['layer4_rule_missing'] = np.where(fgi2.layer4_rule_missing, 'Yes', 'No')
    table(ws, fgi2, [('FG Production Order', 'Production Order No', '0'), ('FG Item', 'fg_code_po', None), ('FG Item Name', 'fg_name_po', None),
                     ('Batch No', 'Batch No', None), ('Roll Item', 'Batch Item Code', None), ('Roll Width (mm)', 'width', MM), ('Roll Width Class', 'roll_class', None),
                     ('Issued KG', 'issued_kg', KG), ('Laminate Layers', 'layers', INT), ('Structure', 'structure', None), ('B2B Width (mm)', 'b2b', MM),
                     ('Inside B2B Width (mm)', 'inside_b2b', MM), ('Layer 1 (calc) =CEILING(B2B,10)', 'calc_L1', MM),
                     ('Layer 2 (calc) =CEILING(Inside,10)+10', 'calc_L2', MM), ('Layer 3 (calc)', 'calc_L3', MM), ('File Layer 1 Width', 'file_L1', MM),
                     ('Inferred Layer Used', 'inferred_layer', None), ('Required Width (mm)', 'required_width', MM), ('Extra Width (mm)', 'extra_width_mm', MM),
                     ('File Layer 2 Width', 'file_L2', MM), ('File Layer 3 Width', 'file_L3', MM), ('PO Status', 'po_status', None),
                     ('Inside B2B > B2B?', 'inside_gt_b2b', None), ('4-Layer (no L4 rule)?', 'layer4_rule_missing', None), ('Issue Nos', 'issue_nos', None),
                     ('Source Rows', 'src_rows', None)], widths={'FG Item Name': 40, 'Structure': 36, 'Source Rows': 26})
    # FG_Issue_Detail header at row 4 -> data starts row 5; adjust formulas above expecting row 6 start -> use 5
    for i in range(len(lines)):
        c = WS['R6h FG Layer Width Check'].cell(5 + i, 3)
        if isinstance(c.value, str): c.value = c.value.replace('$6:', '$5:').replace('A6:', 'A5:')

    # ================= R7 =================
    fam = R['fam']; cand = R['cand']
    ws = WS['R7 Jumbo Width Fit']
    title(ws, 'Report 7 support — expected trim % by jumbo width for each material family',
          'Model: for each frequently demanded baby width (top widths covering 85% of KG, ≥200 mm), the best combination of demanded widths that fills the jumbo; trim weighted by KG demand. Widths 600–1300 step 10 plus widths actually bought.')
    f7, l7 = table(ws, fam, [('Material Family', 'material', None), ('Baby-Roll KG ≥200 mm', 'baby_kg_ge200', KG), ('Top Demanded Widths (mm)', 'top_widths_covering_85pct', None),
                             ('Jumbo Widths Bought', 'jumbo_widths_bought', None), ('Observed Width Wastage %', 'observed_width_waste_pct', PCT),
                             ('Best Bought Width', 'best_bought_width', MM), ('Expected Trim % (best bought)', 'best_bought_trim_pct', PCT),
                             ('Weakest Bought Width', 'worst_bought_width', MM), ('Expected Trim % (weakest bought)', 'worst_bought_trim_pct', PCT),
                             ('Best Widths 600–1300 (model)', 'best_any_width_600_1300', None), ('Expected Trim % (model best)', 'best_any_trim_pct', PCT)],
                     widths={'Material Family': 36, 'Top Demanded Widths (mm)': 50, 'Jumbo Widths Bought': 50})
    r = l7 + 3; ws.cell(r, 1, 'Full candidate table (bought widths flagged)').font = BOLD
    cb = cand[cand.currently_bought | cand.jumbo_width.isin([970, 1000, 1060, 1100, 1200, 1250, 1300])].copy()
    table(ws, cb, [('Material Family', 'material', None), ('Jumbo Width (mm)', 'jumbo_width', MM), ('Currently Bought?', 'currently_bought', None),
                   ('Expected Trim %', 'expected_trim_pct', PCT)], r0=r + 1, filt=True, freeze=False)
    ws.auto_filter.ref = f'A{r+1}:D{r+1+len(cb)}'

    ws = WS['R7 Recommendations']
    title(ws, 'Report 7 — Recommendations', 'Evidence references point to the report tabs. Recommendations are conditional on the data-quality fixes listed in Data Quality.')
    H_ = H
    byw = R['by_w']
    hiw = byw[byw.in_kg > 1000].sort_values('width_waste_pct', ascending=False).head(6)
    loww = byw[(byw.in_kg > 5000)].sort_values('width_waste_pct').head(6)
    hiu = byw[byw.recon_in_kg > 2000].sort_values('unaccounted_pct', ascending=False).head(5)
    best = R['best'].head(12)
    top_fam = fam.head(12)
    L = ['■ 1. Jumbo widths to buy more frequently']
    for _, x in top_fam.iterrows():
        L.append(f"   • {x.material}: prefer {int(x.best_bought_width) if pd.notna(x.best_bought_width) else '-'} mm (expected trim {x.best_bought_trim_pct:.2%} for this family's demand mix; "
                 f"model best widths {x.best_any_width_600_1300}). Weakest width currently bought: {int(x.worst_bought_width) if pd.notna(x.worst_bought_width) else '-'} mm "
                 f"({x.worst_bought_trim_pct:.1%} expected trim if used for the general mix).")
    L += ['', '■ 2. Jumbo widths to avoid or review (observed width wastage, R6a)']
    for _, x in hiw.iterrows():
        L.append(f"   • {int(x.W)} mm: width wastage {x.width_waste_pct:.2%} over {int(x.orders)} orders ({x.in_kg:,.0f} KG input); unaccounted KG {x.unaccounted_pct if pd.notna(x.unaccounted_pct) else 0:.2%}.")
    L.append('   Unaccounted-KG outliers (R6a): ' + '; '.join(f"{int(x.W)} mm {x.unaccounted_pct:.2%}" for _, x in hiu.iterrows()) + ' — check weighing and scrap recording on these widths first.')
    L.append(f'   Narrow jumbos (≤750 mm) bought for one specific slit (e.g. 660 → 330+330) are efficient only for that job; for the general mix they can leave up to {NARROW_MAX:.0%} trim (R7 Jumbo Width Fit). Buy them only against confirmed orders.')
    scc = R['sc_combo'].head(10)
    L += ['', f"■ 2b. Slitting combinations that create the most scrap (width rule, R8) — total scrap {H['sc_kg']:,.0f} KG = {H['sc_pct']:.2%} of slitting input"]
    for _, x in scc.iterrows():
        L.append(f"   • {int(x.W)} mm jumbo → {x.combo}: {x.scrap_kg:,.0f} KG scrap ({x.scrap_pct:.1%}) over {int(x.orders)} order(s). Add a baby width that fills the gap, or move these widths to a jumbo width they fill exactly.")
    L += ['', '■ 3. Baby-roll widths to group together (complete width utilization, R6c — most frequent)']
    for _, x in best.iterrows():
        L.append(f"   • {int(x.W)} mm jumbo → {x.combo}  ({int(x.orders)} orders, {x.in_kg:,.0f} KG)")
    st = R['stock']
    L += ['', '■ 4. Consuming reusable remnants (R6e)',
          f"   • {len(st):,} slit rolls hold {st.current_stock.sum():,.0f} KG of recorded stock; {int((st.age_days > 90).sum()):,} rolls ({st.loc[st.age_days > 90, 'current_stock'].sum():,.0f} KG) are older than 90 days.",
          '   • Before slitting a new jumbo, match the order\'s baby width against R6e stock of the same material (±10 mm, as Layer-1 extra width is typically 0–20 mm).',
          '   • Plan narrow widths (200–400 mm) onto remnant rolls instead of opening a new jumbo; keep a remnant register by material + width + length.',
          '   • Rolls below 200 mm have no use under the stated rule — stop producing them (R6d lists the combinations that create them).',
          '', '■ 5. Reducing material wastage',
          f"   • Record scrap and edge trim: the file contains no scrap transactions, and {H_['recon_exact']:,} of {H_['recon_orders']:,} reconciled slitting orders book output exactly equal to input (backflush). Without weighing, the true slitting loss cannot be measured.",
          f"   • Investigate {H_['recon_over']:,} reconciled orders whose output exceeds input by {H_['recon_over_kg']:,.0f} KG in total — usually missing input issues or mis-weighed rolls.",
          f'   • Check B2B master data: Inside B2B is a multiple of 390 on {INS390:.0%} of FG issue lines and exceeds B2B on {INSGT:.0%}; if it is a placeholder, Layer 2/3 requirements cannot be trusted. Populate "Exact Required Width" and "Used In Layer" at issue time.',
          '   • Layer-1 extra width (roll wider than CEILING(B2B,10)) costs about the KG-weighted % shown in R6h. Slitting to the exact required width, or rounding to 5 mm instead of 10 mm where machines allow, recovers part of it.',
          f'   • Close the {N_MISSING_IN} slitting orders whose input jumbos are missing from this extract (received before {GRN_MIN:%d-%b-%Y}) by re-running the extract from an earlier GRN date.',
          '', '■ 6. What this analysis does NOT claim',
          f"   • The wastage % ({H['sc_pct']:.2%}) is a width-rule calculation, not a weighed figure: the ERP records no scrap and {EXACT_SHARE:.0%} of reconciled orders are backflushed. Lamination orders and FG-stage extra width are not included.",
          '   • If the slitter also cuts a fixed edge trim from every jumbo, it is not visible in the data (baby widths usually add up exactly to the jumbo width); add it once known.']
    text_block(ws, 4, L); ws.column_dimensions['A'].width = 180

    # ================= R8 Scrap by Width Rule =================
    ws = WS['R8 Scrap by Width Rule']
    title(ws, 'Report 8 — Wastage: strips <200 mm + baby rolls <200 mm + extra material issued',
          'By material / month / cut-plan certainty = live SUMIFS over R4. Combinations and top orders = values (traceable to R4 by Slitting PO).')

    def sc_block(r0, df, key_col, key_lab, crit_col):
        cols = [(key_lab, key_col, None),
                ('Orders', lambda r: f'=COUNTIFS({rng(crit_col)},A{r},{rng("AQ")},"Yes")', INT),
                ('Slitting Input KG', lambda r: f'=SUMIFS({rng("AC")},{rng(crit_col)},A{r},{rng("AQ")},"Yes")', KG),
                ('Strip Scrap KG', lambda r: f'=SUMIFS({rng("AS")},{rng(crit_col)},A{r},{rng("AQ")},"Yes")', KG),
                ('Narrow-Roll Scrap KG', lambda r: f'=SUMIFS({rng("AT")},{rng(crit_col)},A{r},{rng("AQ")},"Yes")', KG),
                ('Extra Issue KG', lambda r: f'=SUMIFS({rng("BA")},{rng(crit_col)},A{r},{rng("AQ")},"Yes")', KG),
                ('Total Waste KG', lambda r: f'=D{r}+E{r}+F{r}', KG),
                ('Wastage %', lambda r: f'=IFERROR(G{r}/C{r},0)', PCT),
                ('Reusable Remnant KG', lambda r: f'=SUMIFS({rng("AX")},{rng(crit_col)},A{r},{rng("AQ")},"Yes")', KG)]
        return table(ws, df, cols, r0=r0, filt=False, freeze=False, widths={key_lab: 44})
    ws.cell(4, 1, 'By material').font = BOLD
    fm_, lm_ = sc_block(5, R['sc_mat'][['in_materials']].reset_index(drop=True), 'in_materials', 'Material', 'G')
    r = lm_ + 2; ws.cell(r, 1, 'By month (slitting order date)').font = BOLD
    fmo, lmo = sc_block(r + 1, R['sc_month'][['po_month']].dropna().reset_index(drop=True), 'po_month', 'Month', 'AY')
    r = lmo + 2; ws.cell(r, 1, 'By cut-plan certainty').font = BOLD
    fce, lce = sc_block(r + 1, R['sc_cert'][['certainty']].reset_index(drop=True), 'certainty', 'Cut Plan Certainty', 'AR')
    bar(ws, 'L4', 'Wastage % by month', Reference(ws, min_col=1, min_row=fmo, max_row=lmo),
        Reference(ws, min_col=8, min_row=fmo - 1, max_row=lmo), 'Wastage %', pct=True)
    r = lce + 2; ws.cell(r, 1, 'Slitting combinations that create scrap (worst first)').font = BOLD
    _, lco = table(ws, R['sc_combo'], [('Jumbo Width (mm)', 'W', MM), ('Combination per Jumbo', 'combo', None), ('Orders', 'orders', INT),
                                       ('Slitting Input KG', 'in_kg', KG), ('Strip Scrap KG', 'scrap_strip_kg', KG),
                                       ('Narrow-Roll Scrap KG', 'scrap_narrow_kg', KG), ('Extra Issue KG', 'excess_kg', KG), ('Total Waste KG', 'scrap_kg', KG),
                                       ('Wastage %', 'scrap_pct', PCT)], r0=r + 1, filt=False, freeze=False)
    r = lco + 2; ws.cell(r, 1, 'Orders creating scrap (largest first)').font = BOLD
    table(ws, R['sc_orders'], [('Slitting PO', 'conv_po', '0'), ('PO Date', 'po_date', DT), ('Jumbo Batch No(s)', 'in_batches', None),
                               ('Material', 'in_materials', None), ('Jumbo Width (mm)', 'W', MM), ('Baby-Roll Widths', 'out_widths', None),
                               ('Cut Plan per Jumbo', 'pattern', None), ('Leftover per Jumbo (mm)', 'remaining_per_set', None),
                               ('Cut Plan Certainty', 'certainty', None), ('Required KG', 'planned_kg', KG), ('Input KG', 'in_kg', KG),
                               ('Baby Rolls Made KG', 'out_kg', KG), ('Extra Issue KG', 'excess_kg', KG), ('Scrap Width (mm)', 'scrap_mm', MM),
                               ('Width Scrap KG', 'width_scrap_kg', KG), ('Total Waste KG', 'scrap_kg', KG), ('Wastage %', 'scrap_pct', PCT)], r0=r + 1, filt=False, freeze=False)
    fe_ = R['fg_excess']
    fe_ = fe_[fe_.excess_kg > 0.001]
    r = ws.max_row + 3
    ws.cell(r, 1, f"FG (pouch) orders — extra issue over Line Planned Qty (NOT in the slitting %): {H['fg_excess_kg']:,.1f} KG on {H['fg_excess_lines']} of {H['fg_lines']:,} lines. Line Planned Qty equals the issued kg on {H['fg_line_eq_issue_share']:.1%} of lines, so it is not an independent requirement.").font = BOLD
    table(ws, fe_, [('FG Production Order', 'Production Order No', '0'), ('WO Line', 'WO Line No', '0'), ('FG Item', 'fg_code', None),
                    ('FG Item Name', 'fg_name', None), ('Material', 'material', None), ('Line Planned KG', 'planned_kg', KG),
                    ('Issued KG', 'issued_kg', KG), ('Extra Issue KG', 'excess_kg', KG), ('Batches', 'batches', None)],
          r0=r + 1, filt=False, freeze=False)
    ws.column_dimensions['A'].width = 44; ws.column_dimensions['B'].width = 30
    ws.freeze_panes = 'A4'

    # ================= Clean data =================
    ws = WS['Clean_Batches']
    title(ws, 'Cleaned batch master — one row per (Batch No, Item Code); duplicates from the flattened extract removed')
    b = bat.copy(); b['is_film'] = np.where(b.is_film, 'Yes', 'No'); b['placeholder_qty'] = np.where(b.placeholder_qty, 'Yes', 'No')
    table(ws, b, [('Batch No', 'Batch No', None), ('Item Code', 'Batch Item Code', None), ('Item Name', 'item_name', None), ('Level', 'level', INT), ('Batch Type', 'batch_type', None),
                  ('Film?', 'is_film', None), ('Width (mm)', 'width', MM), ('Material', 'material', None), ('Created On', 'created_on', DT), ('Created Qty (KG)', 'created_qty', KG),
                  ('Current Stock (KG)', 'current_stock', KG), ('Utilization Type', 'util_type', None), ('Conversion/Slitting PO', 'conv_po', '0'), ('Receipt No', 'receipt_no', '0'),
                  ('Parent Batch(es)', 'parents', None), ('Root GRN Batch(es)', 'roots', None), ('GRN No', 'grn_no', '0'), ('GRN Date', 'grn_date', DT), ('Vendor', 'vendor', None),
                  ('Attribute 1', 'attr1', None), ('Attribute 2', 'attr2', None), ('UOM (as recorded)', 'uom', None), ('Placeholder Qty (≤1)?', 'placeholder_qty', None),
                  ('Theoretical GSM (mono film, std density)', 'gsm_theoretical', '0.0'), ('Theoretical Length m (NOT used in wastage)', 'est_length_m', INT),
                  ('Source Row Count', 'n_src_rows', INT), ('Source Rows', 'src_rows', None)],
          widths={'Item Name': 40, 'Material': 28, 'Parent Batch(es)': 26, 'Root GRN Batch(es)': 26, 'Vendor': 30, 'Source Rows': 30})
    ws = WS['Clean_Issues']
    title(ws, 'Cleaned issues — one row per (Batch, Item, Production Order); repeated WO-line rows collapsed, separate issue lines summed')
    i2 = iss.copy(); i2['is_conv'] = np.where(i2.is_conv, 'Slitting/Conversion', 'FG/Other')
    table(ws, i2, [('Batch No', 'Batch No', None), ('Item Code', 'Batch Item Code', None), ('Production Order', 'Production Order No', '0'), ('Order Kind', 'is_conv', None),
                   ('PO Status', 'po_status', None), ('Order Output Item', 'fg_code', None), ('Order Output Name', 'fg_name', None), ('Issued KG', 'issued_kg', KG),
                   ('Issue Lines', 'n_issue_lines', INT), ('Issue Doc Nos', 'issue_nos', None), ('First Issue', 'first_issue_date', DT), ('Last Issue', 'last_issue_date', DT),
                   ('Used In Layer (as recorded)', 'used_in_layer', None), ('WO Lines Repeated On', 'wo_lines', None), ('Source Rows', 'src_rows', None)],
          widths={'Order Output Name': 40, 'Source Rows': 30})

    # ================= Data Quality =================
    ws = WS['Data Quality']
    title(ws, 'Data-quality problems found during validation', 'Each problem: what, how many, impact, how it was handled.')
    dqd = data_quality_table(T, R, raw)
    table(ws, dqd, [('Area', 'Area', None), ('Problem', 'Problem', None), ('Extent', 'Extent', None), ('Handling in this analysis', 'Handling', None)],
          widths={'Area': 26, 'Problem': 90, 'Extent': 30, 'Handling in this analysis': 60})
    for r in range(5, 5 + len(dqd)):
        for c in range(1, 5): ws.cell(r, c).alignment = Alignment(wrap_text=True, vertical='top')

    # ================= Column Mapping =================
    ws = WS['Column Mapping']
    title(ws, f'Column mapping — source sheet ({len(raw):,} rows × {raw.shape[1]} columns) to analysis roles')
    cm = [
     ('GRN No / GRN Date / Vendor Code / Vendor Name / Vendor Ref No / Purchase Order No / GRN Warehouse', 'Receipt header', 'R1 supplier, GRN date range'),
     ('GRN Item Code / GRN Item Name / GRN Item Group / GRN Width MM', 'Root jumbo item (RMPO) and its width', 'R1; film filter'),
     ('GRN Batch No / GRN Batch Qty', 'Root jumbo batch and received qty (KG)', 'Lineage root; repeated on every descendant row'),
     ('UOM', 'Recorded unit ("PCS"/blank) — wrong for film', 'Data Quality'),
     ('Batch Level', '0 = GRN jumbo, 1 = slit/converted from jumbo, 2 = slit/converted from a level-1 roll', 'Batch role'),
     ('Batch Type', '"GRN Batch" or "New Batch Slit or Converted"', 'Batch role'),
     ('Parent Batch No', 'Immediate parent of a slit/converted batch', 'Lineage'),
     ('Slitting Prod Order No', 'Conversion order that CREATED this batch (slitting or lamination)', 'Key that groups baby rolls with their jumbo inputs'),
     ('Slitting Prod Order Item / Input Batches in Slitting PO', 'Output item and stated number of input batches of that order', 'Completeness check'),
     ('Receipt from Prod No', 'Production receipt document of the output roll', 'Traceability'),
     ('Batch Item Code / Batch Item Name / Batch No', 'The batch this row describes (jumbo or baby roll)', 'Batch master key = Batch No + Item Code'),
     ('Batch Attribute 1 / 2', 'Supplier roll no / lane or roll sequence', 'Reference only'),
     ('Batch Created On / Batch Created Qty / Batch Current Stock', 'Batch creation date, created qty (KG), remaining stock (KG)', 'Receipts (level 0), baby-roll output (level 1/2), remnant stock'),
     ('Utilization Type', 'Issued to Slitting or Conversion / Issued to Production / Not Issued Yet', 'Consumption classification'),
     ('Production Order No / Prod Order Date / Prod Order Status', 'Order the batch was ISSUED to', 'Issue grouping; Closed vs Released'),
     ('FG Item Code / FG Item Name / Prod Order Planned Qty / Customer Code / Sales Order No', 'Output of the consuming order (RMPO = conversion, FGPO = finished goods)', 'Order kind'),
     ('Laminate Layers / Structure', 'Number of layers and film structure of the FG', 'Which layer widths exist'),
     ('B2B Width MM', 'Back-to-back width of the FG', 'Layer 1 = CEILING(B2B,10)'),
     ('Inside B2B Width MM', 'Inside back-to-back width', 'Layer 2/3 = CEILING(Inside,10)+10 (data suspect)'),
     ('Layer 1/2/3 Width MM', 'ERP-stored layer widths', 'Compared only; do not follow the rule'),
     ('WO Line No / Used In Layer / Line Planned Qty', 'BOM line of the FG order; layer not set', 'Cause of row repetition'),
     ('Material Group / Used Material Width MM', 'Group; width of the batch item (mm)', 'Baby-roll / jumbo width'),
     ('Issued Qty This Batch', 'KG of this batch issued to the Production Order', 'Jumbo input KG and FG consumption'),
     ('First/Last Issue No & Date / No of Issue Docs', 'Issue documents', 'Traceability, consumption period'),
     ('Exact Required Width MM / Extra Width MM / Extra Width Pct / Width Check / Customer Name', 'Empty in the file', 'Computed in FG_Issue_Detail'),
    ]
    table(ws, pd.DataFrame(cm, columns=['a', 'b', 'c']), [('Source Column(s)', 'a', None), ('Meaning (as understood)', 'b', None), ('Used For', 'c', None)],
          widths={'Source Column(s)': 70, 'Meaning (as understood)': 70, 'Used For': 50})
    r = 6 + len(cm)
    text_block(ws, r, ['■ Record types identified',
        '   • Jumbo receipt = Batch Level 0, Batch Type "GRN Batch" (one per GRN batch; quantity = Batch Created Qty).',
        '   • Jumbo issue = a level-0 batch with Issued Qty This Batch to a Production Order. If that order number appears in "Slitting Prod Order No" anywhere, it is a conversion (slitting/lamination) order; otherwise an FG/direct issue.',
        '   • Baby-roll production = a level-1/2 batch (Batch Type "New Batch Slit or Converted") whose Slitting Prod Order No is a slitting order.',
        '   • Scrap = no record type exists in the file.'])

    # ================= Method & Assumptions =================
    ws = WS['Method & Assumptions']
    title(ws, 'Method, formulas and assumptions')
    M = ['■ Grouping (rule 7)',
         '   • A slitting/conversion order (Slitting Prod Order No) is the unit of combination: its inputs are the batches issued to that order number; its outputs are the batches it created. Unrelated orders are never grouped.',
         '   • Order type: Lamination if the output is a laminate ("+") or inputs are 2+ materials; Slitting if one material and outputs narrower than the jumbo; Rewind if the same width.',
         '■ Slitting pattern (width method)',
         '   • If all baby-roll widths fit in one jumbo width → one set.  If rolls repeat evenly (e.g. 4×370 from 740) → fewest identical sets that fit (2 sets of 370+370).',
         '   • If the widths over-run the jumbo but KG shows only ~one width was produced → INVALID (combined width exceeds jumbo).  Otherwise first-fit-decreasing packing → "Low (inferred)" confidence.',
         '   • Confidence High = pattern width fill agrees with KG fill within 5 percentage points; Medium = disagrees. Headline width figures use High + Medium only.',
         '   • Remaining width per set = W − Σ baby widths. <200 mm → unusable; ≥200 mm → reusable remnant (not waste); negative → invalid.',
         '   • Width wastage % = (baby rolls <200 mm + remainders <200 mm) ÷ (W × sets).   Width utilization % = baby rolls ≥200 mm ÷ (W × sets).',
         '■ Scrap by width rule (main wastage figure)',
         '   • Leftover strip per jumbo = W − Σ baby-roll widths. Strip <200 mm → scrap; strip ≥200 mm → reusable remnant (not scrap). Every baby roll <200 mm → scrap.',
         '   • Scrap KG = Input KG × scrap width ÷ (W × sets): every lane of one jumbo has the same length and GSM, so weight is proportional to width.',
         '   • Covers every slitting/rewind order with a known jumbo width, including inferred cut plans (flagged in R4 col AR). Orders whose booked widths exceed the jumbo count only their <200 mm rolls (recorded kg).',
         '   • Extra issue = Issued KG − MAX(Prod Order Planned Qty, baby-roll KG made), counted as waste. Extra that was made into baby rolls is output, not waste. Width scrap is applied to (Issued − extra issue) so no kg is counted twice.',
         '   • Wastage % = Σ (strip scrap + narrow-roll scrap + extra issue) ÷ Σ slitting input KG.  Material utilization % = Σ usable KG ÷ Σ slitting input KG.',
         '   • FG (pouch) orders: required kg is not in the file (Prod Order Planned Qty is pouches; Line Planned Qty equals the issued kg on almost every line), so their extra issue is shown separately in R8 and is not in the slitting %.',
         '■ Quantity method (KG)',
         '   • Input KG = Σ Issued Qty of input batches to the order.  Output KG = Σ Batch Created Qty of output rolls (≥200 mm usable, <200 mm unusable).',
         '   • Unaccounted KG = Input − Usable − Unusable output − Confirmed scrap.  Confirmed scrap = 0 because none is recorded (blue input cell in R4 col AG — overwrite if scrap data becomes available).',
         '   • KG reconciliation only on orders that are Slitting/Rewind, Closed, have all stated input batches in the file, no placeholder (≤1) output qty and no output shared with another order.',
         '■ Layer widths (rule 2)',
         '   • Layer 1 = CEILING(B2B,10).  Layer 2 = Layer 3 = CEILING(Inside B2B,10)+10.  Layer 2 only if Laminate Layers ≥ 2; Layer 3 only if ≥ 3. Layer 4 not computed (no rule given).',
         '   • Used layer is not recorded, so each issued roll is matched to the required width it covers with the least excess (labelled "inferred").',
         '■ Baby-roll width rules (rule 3)',
         f'   • <200 mm = unusable (excluded from usable production); 200–1300 mm usable; >1300 mm invalid ({N_GT1300} found).',
         '■ Units',
         '   • Widths in mm, quantities in KG; never combined. Theoretical length (metres) is shown for mono films only using standard densities and is NOT used in any wastage figure.',
         '■ Assumptions',
         '   • The ERP quantity column labelled PCS is kilograms for film items.',
         '   • Separate issue lines of the same batch to the same order are genuine and are summed.',
         f'   • Extract window: GRN {GRN_MIN:%d-%b-%Y} to {GRN_MAX:%d-%b-%Y}; batches/issues up to {EXTRACT_END:%d-%b-%Y}.',
         '■ Colour code',
         '   • Black = formula, Blue = input/hard-coded value, light-blue fill = headline KPI.']
    text_block(ws, 3, M); ws.column_dimensions['A'].width = 170

    # ================= Summary =================
    ws = WS['Summary']
    title(ws, 'Historical Jumbo Roll Consumption & Wastage — Summary',
          f'Source: {source_name} ({len(raw):,} rows). All KPI cells are formulas linked to the report tabs.')
    kp = [('■ Material flow (KG)', None, None),
          ('1. Raw material (film jumbos) received', f"='R1 Receipts'!D{R1TOT}", KG),
          ('   Jumbo batches received', f"='R1 Receipts'!E{R1TOT}", INT),
          ('2. Jumbo rolls issued / consumed', f"='R2 Jumbo Consumption'!D{R2TOT}", KG),
          ('   of which to slitting / conversion', f"='R2 Jumbo Consumption'!E{R2TOT}", KG),
          ('   of which direct to FG / other orders', f"='R2 Jumbo Consumption'!F{R2TOT}", KG),
          ('   Jumbo stock not yet issued', f"='R1 Receipts'!J{R1TOT}", KG),
          ('3. Baby-roll production (slitting outputs)', f"='R3 Baby Roll Production'!E{R3TOT}", KG),
          ('   Baby rolls produced (count)', f"='R3 Baby Roll Production'!F{R3TOT}", INT),
          ('■ Wastage — width rule + extra issue (all slitting orders)', None, None),
          ('4. Slitting input', "='R5 Wastage Analysis'!B37", KG),
          ('5. Total usable material (baby rolls 200–1300 mm)', "='R5 Wastage Analysis'!B38", KG),
          ('6. TOTAL WASTE', "='R5 Wastage Analysis'!B43", KG),
          ('   Leftover strips <200 mm', "='R5 Wastage Analysis'!B40", KG),
          ('   Baby rolls <200 mm', "='R5 Wastage Analysis'!B41", KG),
          ('   Extra material issued over requirement', "='R5 Wastage Analysis'!B42", KG),
          ('   Reusable remnant strips ≥200 mm (not scrap)', "='R5 Wastage Analysis'!B39", KG),
          ('7. WASTAGE %', "='R5 Wastage Analysis'!B44", PCT),
          ('8. MATERIAL UTILIZATION %', "='R5 Wastage Analysis'!B45", PCT),
          ('   Orders creating waste', "='R5 Wastage Analysis'!B46", INT),
          ('■ Recorded-kg check (reconciled slitting orders)', None, None),
          ('   Unaccounted kg (net, booked input − output)', "='R5 Wastage Analysis'!B10", KG),
          ('   Unaccounted % (net)', "='R5 Wastage Analysis'!B15", PCT),
          ('   Coverage of slitting input KG', "='R5 Wastage Analysis'!B18", PCT),
          ('■ Width method (theoretical)', None, None),
          ('   Width-based wastage % (exact cut plans only)', "='R5 Wastage Analysis'!B28", PCT),
          ('   Width utilization % (exact cut plans only)', "='R5 Wastage Analysis'!B29", PCT),
          ('   Extra width over Layer 1 at FG stage (not in scrap %)', "='R5 Wastage Analysis'!B33", PCT)]
    for i, (lab, f, fmt) in enumerate(kp):
        r = 4 + i
        a = ws.cell(r, 1, lab)
        a.font = Font(name=F, bold=True, size=11, color='1F3864') if lab.startswith('■') else BFONT
        if f:
            c = ws.cell(r, 2, f); c.number_format = fmt; c.font = LINK; c.fill = KPI_FILL; c.border = BOX
    ws.column_dimensions['A'].width = 56; ws.column_dimensions['B'].width = 18
    r = 4 + len(kp) + 1
    ws.cell(r, 1, 'Reading the numbers').font = BOLD
    text_block(ws, r + 1, [
        '• Scrap rule: jumbo width − Σ baby-roll widths = leftover strip; a strip below 200 mm is scrap, and every baby roll below 200 mm is scrap. Strips of 200 mm or more are reusable remnants.',
        '• Scrap KG = input KG × scrap width ÷ jumbo width (all lanes of a jumbo share length and thickness). Example: 970 → 450+450 leaves 70 mm = 7.2% of that jumbo.',
        f"• The ERP books no scrap and {H['recon_exact']:,} of {H['recon_orders']:,} reconciled orders book baby-roll kg = jumbo kg, so the cut-away strip is hidden in the baby-roll weights; the width rule recovers it.",
        '• Extra issue = jumbo kg issued − MAX(required kg [Prod Order Planned Qty], baby-roll kg made). The width rule is applied to the remaining kg, so nothing is counted twice.',
        '• Lamination orders and FG-stage extra width are outside this %. Per-order detail: R4 columns AQ–BA; breakdowns: R8.'])
    for col in 'A':
        for rr in range(r + 1, r + 5): ws.cell(rr, 1).alignment = Alignment(wrap_text=True)
    # flow chart data (values linked)
    ws['D4'] = 'Flow (KG)'; ws['E4'] = 'KG'
    for c in ('D4', 'E4'): ws[c].font = HFONT; ws[c].fill = HFILL
    flow = [('Received', '=B5'), ('Issued to slitting', '=B8'), ('Direct to FG', '=B9'), ('Jumbo stock', '=B10'), ('Baby rolls made', '=B11')]
    for i, (k, f) in enumerate(flow):
        ws.cell(5 + i, 4, k).font = BFONT; c = ws.cell(5 + i, 5, f); c.number_format = KG; c.font = BFONT
    ws.column_dimensions['D'].width = 20; ws.column_dimensions['E'].width = 14
    bar(ws, 'G4', 'Material flow (KG)', Reference(ws, min_col=4, min_row=5, max_row=9), Reference(ws, min_col=5, min_row=4, max_row=9), 'KG', w=16)

    for n in names:
        WS[n].sheet_properties.tabColor = {'S': '1F3864', 'C': '7F7F7F', 'M': '7F7F7F', 'D': 'C00000', 'F': '7F7F7F'}.get(n[0], '2A78D6')
    wb.calculation.fullCalcOnLoad = True
    wb.save(OUT)
    return OUT
