"""Jumbo Roll Wastage — upload the ERP batch-lineage Excel and see the wastage.
Run:  .venv\\Scripts\\streamlit run app.py   (or double-click start.bat)
"""
import gc, hashlib, importlib, pickle, tempfile
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from wastage import engine, excel_report

# Reload the calculation modules and key the cache on their content so code changes always take effect.
engine = importlib.reload(engine)
excel_report = importlib.reload(excel_report)
import phase2.config, phase2.live, phase2.inputs, phase2.store, phase2.api, phase2.optimizer, phase2.feedback, phase2.ui  # noqa: E401
for _m in (phase2.config, phase2.live, phase2.inputs, phase2.store, phase2.api, phase2.optimizer, phase2.feedback, phase2.ui):
    importlib.reload(_m)
HERE = Path(__file__).parent
CODE_FILES = [HERE / 'wastage' / f for f in ('engine.py', 'excel_report.py')]
CODE_VERSION = hashlib.md5(b''.join(p.read_bytes() for p in CODE_FILES)).hexdigest()
SAMPLE = HERE / 'BATCH MATCH TEST 3 (1).xlsx'
SAMPLE_CACHE = HERE / 'sample_processed.pkl'
BLUE = '#2a78d6'

st.set_page_config(page_title='Jumbo Roll Wastage', page_icon='📦', layout='wide')


# ------------------------------------------------------------------ helpers
@st.cache_resource(show_spinner=False, max_entries=2)  # shared, not copied on every click (saves memory)
def process(data: bytes, code_version: str):
    code_mtime = max(p.stat().st_mtime for p in CODE_FILES)
    if (SAMPLE_CACHE.exists() and SAMPLE.exists() and len(data) == SAMPLE.stat().st_size
            and SAMPLE_CACHE.stat().st_mtime > code_mtime):
        for attempt in range(2):  # low free RAM can make the load fail transiently: free memory, retry once
            try:
                with open(SAMPLE_CACHE, 'rb') as f:
                    raw, T, R = pickle.load(f)
                return raw, T, R, []
            except MemoryError:
                gc.collect()
            except Exception:  # corrupt/incompatible cache: rebuild it below
                break
    raw = engine.load_excel(data)
    miss = engine.missing_columns(raw)
    if miss:
        return raw, None, None, miss
    T, R = engine.run(raw)
    return raw, T, R, []


def kg(x): return f'{x:,.0f} kg'
def mm(x): return f'{x:,.0f} mm'
def pct(x, d=2): return '—' if x is None or pd.isna(x) else f'{x:.{d}%}'


def bar_chart(df, x, y, title, fmt=',.0f', sort='-y', horizontal=False, height=300):
    enc_x = alt.X(f'{x}:N', sort=sort, title=None)
    enc_y = alt.Y(f'{y}:Q', title=None, axis=alt.Axis(format=fmt, grid=True, gridOpacity=0.3))
    if horizontal:
        enc_x, enc_y = alt.X(f'{y}:Q', title=None, axis=alt.Axis(format=fmt, gridOpacity=0.3)), alt.Y(f'{x}:N', sort='-x', title=None)
    c = alt.Chart(df).mark_bar(color=BLUE, cornerRadiusEnd=3).encode(
        x=enc_x, y=enc_y, tooltip=[alt.Tooltip(f'{x}:N'), alt.Tooltip(f'{y}:Q', format=fmt)]
    ).properties(title=title, height=height)
    st.altair_chart(c, width='stretch')


def show(df, cols, fmt=None, height=420, key=None, select=False):
    """Display selected columns with friendly names. cols: {source: label}; fmt: {label: kg|pct|mm|int|date}."""
    d = df[[c for c in cols if c in df.columns]].rename(columns=cols)
    cfg = {}
    for lab, f in (fmt or {}).items():
        if lab not in d:
            continue
        if f == 'pct':
            d[lab] = d[lab] * 100
            cfg[lab] = st.column_config.NumberColumn(lab, format='%.2f%%')
        elif f == 'kg2':
            cfg[lab] = st.column_config.NumberColumn(lab, format='%.2f')
        elif f in ('kg', 'mm', 'int'):
            cfg[lab] = st.column_config.NumberColumn(lab, format='localized')
        elif f == 'date':
            cfg[lab] = st.column_config.DateColumn(lab, format='DD-MMM-YYYY')
    sel = {'on_select': 'rerun', 'selection_mode': 'single-row'} if select else {}
    ev = st.dataframe(d, column_config=cfg, hide_index=True, width='stretch', height=height, key=key, **sel)
    st.download_button('Download this table (CSV)', d.to_csv(index=False).encode('utf-8-sig'),
                       file_name=f'{key or "table"}.csv', mime='text/csv', key=f'dl_{key}')
    if select:  # positions of the clicked row(s) in df
        return list(ev.selection.rows) if ev is not None and hasattr(ev, 'selection') else []



def po_detail_view(clicked_po, clicked_row=None):
    """Detailed view of one FG production order: required mm, rolls issued, their parent batch and jumbo (GRN)."""
    st.divider()
    st.subheader('Detailed view — one production order')
    pos = R['ly_po_mat'].po_no.drop_duplicates().tolist()
    st.session_state.setdefault('po_pick', None)
    if clicked_po is not None and clicked_po != st.session_state.get('_po_clicked'):  # a new row click wins
        st.session_state['po_pick'] = clicked_po
    st.session_state['_po_clicked'] = clicked_po
    po = st.selectbox('PO number (click a row above, or type / pick here)', pos, key='po_pick',
                      placeholder='Select a PO number')
    if not po:
        return
    x, info = engine.po_detail(T, R, po)
    if x.empty:
        st.warning(f'No roll issues found for PO {po}.')
        return
    n = lambda v: '-' if pd.isna(v) else f'{v:g}'
    st.markdown(f"**PO {info['po_no']}** · {info['fg_name']} ({info['fg_code']}) · "
                f"{pd.Timestamp(info['po_date']):%d-%b-%Y} · {info['po_status']} · {n(info['layers'])} layers · {info['structure'] or ''}")
    c = st.columns(4)
    c[0].metric('B2B (mm)', n(info['b2b']))
    c[1].metric('Inside B2B (mm)', n(info['inside_b2b']))
    c[2].metric('Required — printing (mm)', n(info['req_print']))
    c[3].metric('Required — barrier/sealant (mm)', n(info['req_barrier']))
    k2 = lambda v: '-' if pd.isna(v) else f'{v:,.2f} kg'
    c = st.columns(4)
    c[0].metric('Rolls issued', f"{info['rolls']:,}")
    c[1].metric('Issued kg', k2(info['issued_kg']))
    c[2].metric('Required kg', k2(info['req_kg']))
    c[3].metric('Extra kg issued', k2(info['extra_kg']),
                f"{info['extra_kg'] / info['issued_kg']:.1%} of issued" if info['issued_kg'] and pd.notna(info['extra_kg']) else None,
                delta_color='off')
    st.caption(f"Jumbo rolls (GRN) behind these rolls: {info['jumbos']:,}. "
               'Required kg = Issued kg ÷ Issued width (mm) × Required width (mm). '
               'Extra kg issued = Issued kg − Required kg. A roll narrower than required counts at its own width (Required kg = Issued kg, extra 0). '
               'Blank when the required width is not known (B2B missing or a dummy value).')
    # which summary row each roll belongs to (summary = one row per PO + layer + material)
    x = x.copy()
    x['summary_row'] = x.layer_label.astype(str) + ' · ' + x.material.astype(str)
    sel = None
    if clicked_row is not None and str(clicked_row[0]) == str(po):
        sel = f'{clicked_row[1]} · {clicked_row[2]}'
        x['summary_row'] = x.summary_row.where(x.summary_row != sel, '★ ' + x.summary_row)
    rs = x.groupby('summary_row', sort=False).agg(rolls=('Batch No', 'size'), req=('required_width', lambda v: ', '.join(sorted({f'{w:g}' for w in v.dropna()})) or '-'),
                                                  iss=('width', lambda v: ', '.join(sorted({f'{w:g}' for w in v.dropna()}))),
                                                  extra_mm=('extra_mm', 'sum'), issued_kg=('issued_kg', 'sum'),
                                                  req_kg=('req_kg', lambda v: v.sum(min_count=1)), extra_kg=('extra_kg_iss', lambda v: v.sum(min_count=1))).reset_index()
    st.markdown('###### This PO in the summarised table (one row per layer + material)')
    st.caption('The summarised table splits a PO into one row per layer and material; the roll table below lists every roll of the PO. '
               + (f'★ = the row you clicked ({sel}). ' if sel else '') + 'Totals here equal the summarised table.')
    show(rs, {'summary_row': 'Summary row (layer · material)', 'rolls': 'Roll issues', 'req': 'Required width (mm)',
              'iss': 'Issued width (mm)', 'extra_mm': 'Extra mm', 'issued_kg': 'Issued kg', 'req_kg': 'Required kg', 'extra_kg': 'Extra kg issued'},
         {'Extra mm': 'mm', 'Issued kg': 'kg2', 'Required kg': 'kg2', 'Extra kg issued': 'kg2'}, height=min(80 + 35 * len(rs), 260), key=f'po_rs_{po}')
    if sel and st.checkbox('Show only the rolls of the clicked row (★)', key=f'po_only_{po}'):
        x = x[x.summary_row.str.startswith('★')]
    st.caption('Required mm: printing = CEILING(B2B,10); barrier/sealant = CEILING(Inside B2B,10) + 10 '
               f'(blank when the B2B value is missing or below {engine.MIN_B2B} mm). '
               'Lineage: roll issued → parent batch (Parent Batch No) → jumbo roll received on the GRN (GRN Batch No). '
               'A roll made from several jumbos (e.g. a laminate) lists all of them, separated by " | ".')
    show(x, {'summary_row': 'Summary row', 'Batch No': 'Roll batch (issued)', 'item_name': 'Roll item', 'layer_label': 'Layer', 'layer_in_structure': 'Layer in Structure',
             'width': 'Roll width (mm)', 'required_width': 'Required (mm)', 'extra_mm': 'Extra (mm)',
             'issued_kg': 'Issued kg', 'req_kg': 'Required kg', 'extra_kg_iss': 'Extra kg issued',
             'created_on': 'Roll created on', 'made_by': 'Made by slitting order',
             'parents': 'Parent batch', 'parent_width': 'Parent width (mm)', 'parent_item': 'Parent item',
             'roots': 'Jumbo batch (GRN)', 'jumbo_width': 'Jumbo width (mm)', 'jumbo_item': 'Jumbo item',
             'jumbo_kg': 'Jumbo kg (GRN)', 'grn_no': 'GRN No', 'grn_date': 'GRN date', 'supplier': 'Supplier'},
         {'Issued kg': 'kg2', 'Required kg': 'kg2', 'Extra kg issued': 'kg2', 'Roll created on': 'date',
          'Extra (mm)': 'mm'}, height=380, key=f'po_detail_{po}')
    jumbo_trace_view(x, po)


def jumbo_trace_view(x, po):
    """Where the rest of each jumbo used by this PO went: every roll cut from it and the order each roll was issued to."""
    js = list(dict.fromkeys(j.strip() for s in x.roots.dropna() for j in str(s).split('|') if j.strip() not in ('', 'nan')))
    if not js:
        return
    st.markdown('##### Where the rest of the jumbo went')
    j = st.selectbox('Jumbo batch (GRN) used by this PO', js, key=f'jt_pick_{po}')
    rows, cuts, info = engine.jumbo_trace(T, j, po)
    if rows.empty:
        st.info(f'Jumbo {j} is not in the file as a batch.')
        return
    n = lambda v: '-' if pd.isna(v) else f'{v:g}'
    gd = f"{pd.Timestamp(info['grn_date']):%d-%b-%Y}" if pd.notna(info['grn_date']) else '-'
    st.markdown(f"**{info['jumbo']}** · {info['item']} · GRN {n(info['grn_no'])} dated {gd} · {info['vendor']}")
    c = st.columns(5)
    c[0].metric('Jumbo width (mm)', n(info['width']))
    c[1].metric('Jumbo kg (GRN)', kg(info['grn_kg']))
    c[2].metric('Issued in this file', kg(info['issued_kg']))
    c[3].metric('Rolls cut from it', f"{info['rolls']:,}")
    c[4].metric('FG orders it reached', f"{info['fg_orders']:,}")
    if info['not_seen_kg'] > 0.05:
        st.caption(f"{kg(info['not_seen_kg'])} of the GRN quantity is not issued anywhere in this file. It was either issued "
                   'to orders outside this export, or is still in stock (see the "Not issued in this file" rows).')
    st.caption('Each roll is indented under the batch it was cut from (Parent Batch No). One row per order the roll was '
               'issued to (Issued Qty This Batch). ★ = the PO you selected above. Slitting rows show the widths the roll was cut into.')
    v = rows.copy()
    v['roll'] = v.roll.where(~v.this_po.astype(bool), v.roll + '  ★')
    show(v, {'roll': 'Roll (cut from the row above)', 'width': 'Width (mm)', 'item': 'Item',
             'made_by': 'Made by (order / GRN)', 'made_kg': 'Made kg', 'to_order': 'Issued to order',
             'to_type': 'Order type', 'to_what': 'FG item / cut into', 'issued_kg': 'Issued kg'},
         {'Made kg': 'kg', 'Issued kg': 'kg'}, height=min(80 + 35 * len(v), 520), key=f'jt_{po}_{j}')
    if not cuts.empty:
        st.markdown('###### Slitting orders on this jumbo')
        show(cuts, {'conv_po': 'Slitting order', 'in_batches': 'Input batch', 'W': 'Input width (mm)',
                    'out_widths': 'Cut into (mm)', 'out_batches': 'Output batches', 'trim_mm': 'Trim left over (mm)',
                    'in_kg': 'Input kg', 'out_kg': 'Output kg', 'po_status': 'Status'},
             {'Input kg': 'kg', 'Output kg': 'kg', 'Trim left over (mm)': 'mm'}, height=min(80 + 35 * len(cuts), 300),
             key=f'jtc_{po}_{j}')

# ------------------------------------------------------------------ input
st.sidebar.title('📦 Jumbo Roll Wastage')
up = st.sidebar.file_uploader('Upload ERP batch-lineage Excel (.xlsx)', type=['xlsx'])
use_sample = False
if up is None and SAMPLE.exists():
    use_sample = st.sidebar.checkbox(f'Use bundled file: {SAMPLE.name}', value=True)
if up is not None:
    data, src_name = up.getvalue(), up.name
elif use_sample:
    data, src_name = SAMPLE.read_bytes(), SAMPLE.name
else:
    st.title('Jumbo Roll Wastage')
    st.info('Upload the ERP batch-lineage export (same layout as "BATCH MATCH TEST 3.xlsx") in the sidebar to start.')
    st.stop()

with st.spinner(f'Analysing {src_name} … (about 30 s, cached afterwards)'):
    raw, T, R, missing = process(data, CODE_VERSION)
    if R is not None and 'excl_rows' not in R['H']:  # result from older code: recompute once
        process.clear()
        raw, T, R, missing = process(data, CODE_VERSION)

st.sidebar.success(f'{src_name}\n\n{len(raw):,} rows')
st.sidebar.markdown('**Rules**\n'
                    '- Any leftover strip = waste; baby roll **< 200 mm** = waste\n'
                    '- Printing layer = B2B rounded up to 10\n'
                    '- Barrier / sealant layer = Inside B2B rounded up to 10, + 10\n'
                    f"- Left out: **{', '.join(engine.EXCLUDE_MATERIALS)}**")

if missing:
    st.error('The file is missing columns the analysis needs. Nothing was calculated.')
    st.write(pd.DataFrame({'Missing column': missing}))
    st.write('Columns found in the file:', list(raw.columns))
    st.stop()

H = R['H']
STAGE1_RULE = ('**Stage 1 — slitting waste.** Jumbo width − baby-roll widths = leftover strip. **Any leftover strip is waste**, whatever its width; '
               'a baby roll **below 200 mm** is also waste. '
               'Waste kg = input kg × waste width ÷ jumbo width. Example: 970 → 450 + 450 leaves 70 mm → 7.2% waste.')
STAGE2_RULE = ('**Stage 2 — roll wider than the layer needs.** Printing layer = B2B rounded up to the next 10 mm; '
               'barrier and sealant layers = Inside B2B rounded up to the next 10 mm, + 10 mm. Only RMPO items count. Layer from the Excel: **Used In Layer** when filled, '
               'otherwise the roll film found in the FG **Structure** column (layer 1 = outermost = printing; layer 2 and below = barrier/sealant; '
               'a laminate such as METPET + LDPE takes the outermost layer it covers). '
               'Issued kg = **Issued Qty This Batch** from the Excel. Per roll issue: required kg = issued kg × required width ÷ issued width '
               '(issued kg if the roll is narrower); extra kg = issued kg − required kg. Extra % = Σ extra kg ÷ Σ issued kg. Where Inside B2B is blank or '
               f'below {engine.MIN_B2B} mm (e.g. the dummy value 1), it is taken as **B2B − {engine.INSIDE_GAP} mm**. '
               f'A B2B below {engine.MIN_B2B} mm is treated as missing.')

st.title('Jumbo Roll Wastage')
tabs = st.tabs(['Summary', 'Slitting waste', 'Layer width', 'Ideal sizes', 'Download report',
                'Phase 2 — Purchase plan'])

# ================================================================== Summary
with tabs[0]:
    a, b = st.columns(2, gap='large')
    with a:
        st.subheader('Stage 1 — Slitting waste')
        st.caption('Jumbo rolls in vs baby rolls made')
        c = st.columns(2)
        c[0].metric('Wastage %', pct(H['sc_pct']))
        c[1].metric('Waste', kg(H['sc_kg']), f"of {kg(H['sc_in_kg'])} jumbo input", delta_color='off')
        c = st.columns(2)
        c[0].metric('Leftover strips', kg(H['sc_strip_kg']))
        c[1].metric('Baby rolls < 200 mm', kg(H['sc_narrow_kg']))
        st.caption(f"{H['sc_orders']:,} slitting orders · {H['sc_orders_with_scrap']:,} create waste")
    with b:
        st.subheader('Stage 2 — Roll wider than the layer needs')
        st.caption('Baby roll issued vs width the layer needs (FG orders)')
        c = st.columns(2)
        c[0].metric('Extra width %', pct(H['ly_pct']))
        c[1].metric('Extra width', kg(H['ly_extra_kg']), f"of {kg(H['ly_kg'])} issued to FG orders", delta_color='off')
        lay = R['ly_layer'].set_index('inferred_layer')
        c = st.columns(2)
        for i, name in enumerate(engine.LAYER_OK):
            if name in lay.index:
                c[i].metric(name, kg(lay.loc[name, 'extra_kg']), pct(lay.loc[name, 'extra_pct']) + ' of its kg', delta_color='off')
        st.caption(f"{H['ly_lines']:,} roll issues with the layer identified · {H['ly_exact_lines']:,} exactly the right width · "
                   f"{H['ly_narrow_lines']:,} narrower than the rule (0 extra; {H['ly_narrow_b']:,} of them barrier/sealant)")
    st.info('The two figures are measured on different totals (jumbo input vs film issued to FG orders), so they are shown side by side, not added.')
    a, b = st.columns(2, gap='large')
    with a:
        bar_chart(R['sc_month'], 'po_month', 'scrap_pct', 'Slitting wastage % by month', fmt='.1%', sort=None)
    with b:
        bar_chart(R['ly_month'], 'po_month', 'extra_pct', 'Extra width % by month', fmt='.1%', sort=None)
    st.markdown(STAGE1_RULE)
    st.markdown(STAGE2_RULE)

# ================================================================== Slitting waste
with tabs[1]:
    st.markdown(STAGE1_RULE)
    view = st.radio('Show by', ['Material', 'Slitting combination', 'Order'], horizontal=True, key='v1')
    cols = {'orders': 'Orders', 'orders_with_scrap': 'Orders with waste', 'in_kg': 'Input kg', 'scrap_strip_kg': 'Leftover strips kg',
            'scrap_narrow_kg': 'Rolls <200 kg', 'scrap_kg': 'Total waste kg', 'scrap_pct': 'Wastage %'}
    fmt = {'Input kg': 'kg', 'Leftover strips kg': 'kg', 'Rolls <200 kg': 'kg', 'Total waste kg': 'kg', 'Wastage %': 'pct', 'Jumbo width (mm)': 'mm'}
    if view == 'Material':
        st.caption('Widths in mm are per jumbo roll, averaged over all jumbos of that material. '
                   'Waste % of width = waste width ÷ jumbo width (the kg-based Wastage % is on the Summary tab).')
        bar_chart(R['sc_mat'].sort_values('waste_mm', ascending=False).head(12), 'in_materials', 'waste_mm',
                  'Waste per jumbo (mm) by material', fmt=',.1f', horizontal=True, height=360)
        show(R['sc_mat'], {'in_materials': 'Material', 'orders': 'Orders', 'orders_with_scrap': 'Orders with waste', 'jumbos': 'Jumbos slit',
                           'jumbo_widths': 'Jumbo widths used (mm)', 'avg_jumbo_mm': 'Avg jumbo width (mm)',
                           'strip_mm': 'Leftover strips (mm)', 'narrow_mm': 'Rolls <200 (mm)', 'waste_mm': 'Total waste (mm)',
                           'waste_pct_w': 'Waste % of width'},
             {'Orders': 'int', 'Orders with waste': 'int', 'Jumbos slit': 'int', 'Avg jumbo width (mm)': 'mm', 'Leftover strips (mm)': 'mm',
              'Rolls <200 (mm)': 'mm', 'Total waste (mm)': 'mm', 'Waste % of width': 'pct'}, key='s1_material')
    elif view == 'Slitting combination':
        st.caption('Cut plans that leave waste, worst first. Combination = baby-roll widths cut from one jumbo width.')
        st.caption('Waste in mm is per jumbo roll (average when the order slit several jumbos side by side).')
        show(R['sc_combo'], {'W': 'Jumbo width (mm)', 'combo': 'Combination per jumbo', 'materials': 'Material',
                             'strip_mm': 'Leftover strip (mm)', 'narrow_mm': 'Baby rolls <200 (mm)', 'waste_mm': 'Total waste (mm)',
                             'waste_pct_w': 'Waste % of width', 'orders': 'Orders', 'in_kg': 'Input kg', 'scrap_kg': 'Total waste kg'},
             {'Jumbo width (mm)': 'mm', 'Leftover strip (mm)': 'mm', 'Baby rolls <200 (mm)': 'mm', 'Total waste (mm)': 'mm',
              'Waste % of width': 'pct', 'Orders': 'int', 'Input kg': 'kg', 'Total waste kg': 'kg'}, key='s1_combo')
    else:
        st.caption('Orders that create waste, worst first. "Sets" = jumbos slit side by side when more rolls were made than fit one width.')
        show(R['sc_orders'], {'conv_po': 'Slitting order', 'po_date': 'Date', 'in_batches': 'Jumbo batch(es)', 'in_materials': 'Material',
                              'W': 'Jumbo width (mm)', 'out_widths': 'Baby-roll widths', 'pattern': 'Cut plan per jumbo', 'sets': 'Sets',
                              'remaining_per_set': 'Leftover per jumbo (mm)', 'certainty': 'Cut plan', 'in_kg': 'Input kg',
                              'out_kg': 'Baby rolls made kg', 'scrap_strip_kg': 'Leftover strips kg', 'scrap_narrow_kg': 'Rolls <200 kg',
                              'scrap_kg': 'Total waste kg', 'scrap_pct': 'Wastage %'},
             {**fmt, 'Date': 'date', 'Baby rolls made kg': 'kg'}, key='s1_orders')
    with st.expander('How certain is the cut plan?'):
        show(R['sc_cert'], {'certainty': 'Cut plan', **cols}, fmt, height=200, key='s1_cert')
        st.caption('Exact = baby rolls fit one jumbo width or repeat evenly. Inferred = rolls from several jumbos could not be split with '
                   'certainty, so the cut plan was reconstructed. Invalid = booked widths add up to more than the jumbo; only rolls <200 mm counted.')

# ================================================================== Layer width
with tabs[2]:
    st.markdown(STAGE2_RULE)
    view = st.radio('Show by', ['Layer', 'Material', 'FG item', 'Roll issues'], horizontal=True, key='v2')
    if H.get('ly_inside_est_orders'):
        st.caption(f"{H['ly_inside_est_orders']:,} FG orders ({H['ly_inside_est_lines']:,} barrier/sealant roll issues) have Inside B2B "
                   f"blank or below {engine.MIN_B2B} mm in the file; Inside B2B is taken as B2B − {engine.INSIDE_GAP} mm for them.")
    if H.get('ly_dummy_lines'):
        st.caption(f"{H['ly_dummy_lines']:,} roll issues ({H['ly_dummy_orders']:,} FG orders) have a B2B below "
                   f"{engine.MIN_B2B} mm in the file (e.g. 1). They are shown as 'No B2B data' and left out of the extra-width figures.")
    cols = {'lines': 'Roll issues', 'orders': 'FG orders', 'issued_kg': 'Issued kg', 'required_kg': 'Required kg',
            'extra_kg': 'Extra kg', 'extra_pct': 'Extra %', 'exact_lines': 'Exact width issues',
            'narrow_lines': 'Narrower than rule', 'avg_extra_mm': 'Avg extra (mm)'}
    fmt = {'Issued kg': 'kg', 'Required kg': 'kg', 'Extra kg': 'kg', 'Extra %': 'pct',
           'Roll issues': 'int', 'Exact width issues': 'int'}
    if view == 'Layer':
        show(R['ly_layer'], {'inferred_layer': 'Layer', **cols}, fmt, height=150, key='s2_layer')
    elif view == 'Month':
        show(R['ly_month'], {'po_month': 'Month', **cols}, fmt, key='s2_month')
    elif view == 'Material':
        bar_chart(R['ly_mat'].head(12), 'item_name', 'extra_kg', 'Extra kg by material', horizontal=True, height=360)
        show(R['ly_mat'], {'item_name': 'Material', **cols}, fmt, key='s2_material')
    elif view == 'FG item':
        st.caption('One row per production order (Production Order No in the Excel) and material — in layer order (L1 printing first). '
                   'Layer = position of the roll film in the FG Structure column (Used In Layer is "Layer Not Set" in this file). Sorted by PO number. '
                   'Required width: printing = CEILING(B2B,10); barrier/sealant = CEILING(Inside B2B,10) + 10. '
                   'Issued kg = Issued Qty This Batch (Excel). Per roll issue: extra mm = issued width − required width '
                   '(0 if narrower); Extra mm adds that up over the roll issues of the row. Extra % = Σ extra mm ÷ Σ issued width. '
                   'Required kg = Σ (Issued kg ÷ issued width × required width) per roll issue (= issued kg if the roll is narrower).')
        fgc = {'po_no': 'PO number', 'po_date': 'PO date', 'fg_code_po': 'FG code', 'fg_name_po': 'FG item',
               'layer_label': 'Layer', 'material': 'Material', 'lines': 'Roll issues',
               'req_width': 'Required width (mm)', 'iss_width': 'Issued width (mm)',
               'issued_kg': 'Issued kg', 'required_kg': 'Required kg', 'extra_mm': 'Extra mm', 'extra_mm_pct': 'Extra %',
               'exact_lines': 'Exact width issues', 'narrow_lines': 'Narrower than rule', 'avg_extra_mm': 'Avg extra (mm)'}
        st.caption('👉 Click a row (the box at its left edge) to open the detailed view of that PO below.')
        clicked = show(R['ly_po_mat'], fgc, {**fmt, 'Required kg': 'kg2', 'Issued kg': 'kg2', 'Extra mm': 'mm', 'PO date': 'date'}, key='s2_fg', select=True)
        cr = R['ly_po_mat'].iloc[clicked[0]] if clicked else None
        po_detail_view(cr.po_no if cr is not None else None,
                       (cr.po_no, cr.layer_label, cr.material) if cr is not None else None)
    elif view == 'Material summary':
        st.caption('One row per material and layer. Layer from the Structure column of each FG order (L1 = printing, L2+ = barrier/sealant).')
        ms = R['ly_mat_sum']
        show(ms, {'layer': 'Layer', 'material': 'Material', 'roll_widths': 'Roll widths used (mm)', 'orders': 'Jobs',
                  **{c: v for c, v in cols.items() if c not in ('orders',)}},
             {**fmt, 'Jobs': 'int'}, height=420, key='s2_matsum')
        with st.expander('Jobs for one material'):
            pick = st.selectbox('Material', ms.material.dropna().unique().tolist(), key='s2_matpick')
            mj = R['ly_mat_jobs'][R['ly_mat_jobs'].material == pick]
            show(mj, {'job': 'Job (FG order)', 'po_date': 'Date', 'roll_widths': 'Roll width (mm)', 'required': 'Required (mm)',
                      'lines': 'Roll issues', 'issued_kg': 'Issued kg', 'required_kg': 'Required kg', 'extra_kg': 'Extra kg', 'extra_pct': 'Extra %'},
                 {**fmt, 'Date': 'date'}, height=320, key='s2_matjobs')
    elif view == 'Extra width (mm)':
        w = R['ly_width'].assign(band=lambda d: pd.cut(d.extra_width_mm, [-1, 0.5, 5, 10, 20, 50, 100, 10000],
                                                       labels=['0', '1–5', '6–10', '11–20', '21–50', '51–100', '>100']).astype(str))
        wb_ = w.groupby('band', sort=False, as_index=False)[['lines', 'issued_kg', 'required_kg', 'extra_kg']].sum()
        bar_chart(wb_, 'band', 'issued_kg', 'Issued kg by extra width (mm)', sort=None)
        show(wb_, {'band': 'Extra width (mm)', 'lines': 'Roll issues', 'issued_kg': 'Issued kg', 'required_kg': 'Required kg', 'extra_kg': 'Extra kg'},
             fmt, height=300, key='s2_band')
    else:
        pick = st.selectbox('Matched layer', ['All'] + list(engine.LAYER_OK) + ['Roll narrower than required', 'No B2B data'])
        f = R['fgi'] if pick == 'All' else R['fgi'][R['fgi'].inferred_layer == pick]
        show(f.sort_values('extra_kg', ascending=False),
             {'Production Order No': 'FG order', 'po_date': 'Date', 'fg_name_po': 'FG item', 'Batch No': 'Roll batch', 'item_name': 'Material',
              'layers': 'Layers', 'b2b': 'B2B (mm)', 'inside_b2b': 'Inside B2B (mm)', 'calc_L1': 'Printing L1 (mm)', 'calc_L2': 'Barrier/Sealant (mm)',
              'Batch Item Code': 'Item code', 'layer_label': 'Layer (from Structure)', 'structure': 'Structure', 'inferred_layer': 'Matched layer',
              'width': 'Issued width (mm)', 'required_width': 'Required width (mm)', 'extra_width_mm': 'Extra (mm)',
              'issued_kg': 'Issued kg (Issued Qty)', 'extra_kg': 'Extra kg'},
             {'Date': 'date', 'Issued kg (Issued Qty)': 'kg', 'Extra kg': 'kg'}, key='s2_lines')

# ================================================================== Ideal sizes
with tabs[3]:
    st.markdown(f"**Ideal jumbo and baby-roll sizes for each material**, worked out from the file you provided "
                f"({H['id_from']:%d-%b-%Y} to {H['id_to']:%d-%b-%Y}, {H['id_orders']:,} slitting orders). "
                "The material is the film of the jumbo roll; the baby rolls cut from it are the same film.")
    st.caption(f"Ideal jumbo width = used in at least {engine.IDEAL_MIN_ORDERS_MAT} slitting orders of that material, with waste at or below "
               f"the overall {pct(H['id_overall_pct'])}. Ideal baby-roll width = at least {engine.IDEAL_MIN_ROLLS_MAT} rolls of that material, "
               f"cut in zero-waste orders at least as often as the average roll ({H['id_baby_bench']:.0%}). Widths listed most-used first.")
    bm = R['id_by_mat']
    show(bm, {'in_materials': 'Material', 'ideal_jumbo': 'Ideal jumbo widths (mm)', 'ideal_baby': 'Ideal baby-roll widths (mm)',
              'best_plans': 'Best zero-waste cut plans (jumbo → baby rolls)', 'orders': 'Slitting orders', 'in_kg': 'Jumbo input kg',
              'scrap_pct': 'Wastage %', 'jumbo_used': 'All jumbo widths used (mm)'},
         {'Slitting orders': 'int', 'Jumbo input kg': 'kg', 'Wastage %': 'pct'}, height=420, key='id_by_mat')

    st.subheader('Details for one material')
    mat = st.selectbox('Material', R['id_materials'], key='id_mat')
    ij = R['id_jumbo_mat'][R['id_jumbo_mat'].in_materials == mat]
    ib = R['id_baby_mat'][R['id_baby_mat'].in_materials == mat]
    ip = R['id_plans_mat'][R['id_plans_mat'].in_materials == mat]
    row = bm[bm.in_materials == mat].iloc[0]
    c = st.columns(3)
    c[0].metric('Ideal jumbo widths (mm)', row.ideal_jumbo)
    c[1].metric('Ideal baby-roll widths (mm)', row.ideal_baby if len(row.ideal_baby) < 40 else f"{row.ideal_baby.count(',') + 1} widths")
    c[2].metric('Wastage %', pct(row.scrap_pct), f"{row.orders:,} orders · {kg(row.in_kg)}", delta_color='off')
    a, b = st.columns(2, gap='large')
    with a:
        st.markdown('**Jumbo roll widths**')
        show(ij, {'W': 'Jumbo width (mm)', 'verdict': 'Verdict', 'orders': 'Orders', 'in_kg': 'Input kg', 'scrap_pct': 'Wastage %',
                  'best_plan': 'Best cut plan (zero waste)'},
             {'Jumbo width (mm)': 'mm', 'Orders': 'int', 'Input kg': 'kg', 'Wastage %': 'pct'}, height=320, key='id_jumbo')
    with b:
        st.markdown('**Baby roll widths (200 mm and above)**')
        show(ib, {'width': 'Baby-roll width (mm)', 'verdict': 'Verdict', 'rolls': 'Rolls', 'kg': 'Kg made',
                  'zero_waste_pct': 'Cut with zero waste', 'main_jumbo': 'Cut from jumbo (mm)'},
             {'Baby-roll width (mm)': 'mm', 'Rolls': 'int', 'Kg made': 'kg', 'Cut with zero waste': 'pct'}, height=320, key='id_baby')
    st.markdown('**Zero-waste cut plans for this material**')
    show(ip, {'W': 'Jumbo width (mm)', 'combo': 'Baby-roll widths per jumbo', 'orders': 'Orders', 'in_kg': 'Input kg'},
         {'Jumbo width (mm)': 'mm', 'Orders': 'int', 'Input kg': 'kg'}, height=260, key='id_plans')

# ================================================================== Download
with tabs[4]:
    st.subheader('Excel report')
    st.write('8 sheets: Summary, Slitting Orders, Slitting Breakdown, Layer Check, Layer Breakdown, Ideal Sizes, Data Issues, Method. '
             'Waste and extra-width columns are live formulas.')
    recalc = False
    try:
        import win32com.client  # noqa: F401
        recalc = st.checkbox('Recalculate with Microsoft Excel before download (shows values in any viewer)', value=True)
    except Exception:
        st.caption('Excel will calculate the formulas when the file is opened.')
    if st.button('Generate report', type='primary'):
        with st.spinner('Writing workbook …'):
            out = Path(tempfile.gettempdir()) / f'Jumbo_Roll_Wastage_{hashlib.md5(data).hexdigest()[:8]}.xlsx'
            excel_report.write_workbook(T, R, raw, str(out), source_name=src_name)
            if recalc:
                import pythoncom, win32com.client as w
                pythoncom.CoInitialize()
                xl = w.DispatchEx('Excel.Application'); xl.Visible = False; xl.DisplayAlerts = False
                try:
                    wb = xl.Workbooks.Open(str(out)); xl.CalculateFull(); wb.Save(); wb.Close(False)
                finally:
                    xl.Quit()
            st.session_state['report'] = out.read_bytes()
            st.session_state['report_name'] = f"Wastage_Analysis_{Path(src_name).stem}.xlsx"
    if 'report' in st.session_state:
        st.download_button('⬇ Download Excel report', st.session_state['report'], file_name=st.session_state['report_name'],
                           mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', type='primary')

with tabs[5]:
    phase2.ui.render(raw, T, R)
