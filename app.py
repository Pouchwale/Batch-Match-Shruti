"""Jumbo Roll Consumption & Wastage Analysis — upload the ERP batch-lineage Excel and explore the results.
Run:  .venv\\Scripts\\streamlit run app.py   (or double-click start.bat)
"""
import hashlib, importlib, os, tempfile
from pathlib import Path

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from wastage import engine, excel_report

# A long-running app keeps old module code and old cached results in memory.
# Reload the calculation modules and key the cache on their content so code changes always take effect.
engine = importlib.reload(engine)
excel_report = importlib.reload(excel_report)
HERE = Path(__file__).parent
CODE_VERSION = hashlib.md5(b''.join((HERE / 'wastage' / f).read_bytes() for f in ('engine.py', 'excel_report.py'))).hexdigest()
SAMPLE = HERE / 'BATCH MATCH TEST 3 (1).xlsx'
BLUE = '#2a78d6'

st.set_page_config(page_title='Jumbo Roll Wastage Analysis', page_icon='📦', layout='wide')


# ------------------------------------------------------------------ helpers
@st.cache_data(show_spinner=False, max_entries=3)
def process(data: bytes, code_version: str):
    raw = engine.load_excel(data)
    miss = engine.missing_columns(raw)
    if miss:
        return raw, None, None, miss
    T, R = engine.run(raw)
    if 'sc_orders' not in R:
        T['conv'] = engine.add_scrap(T['conv'], T.get('po'))
        R = engine.scrap_reports(T, R)
    if 'fg_excess' not in R:
        R = engine.fg_excess(raw, R)
    return raw, T, R, []


def kg(x): return f'{x:,.0f} kg'
def pct(x, d=2): return '—' if x is None or pd.isna(x) else f'{x:.{d}%}'


def bar_chart(df, x, y, title, fmt=',.0f', sort='-y', horizontal=False, height=320):
    enc_x = alt.X(f'{x}:N', sort=sort, title=None)
    enc_y = alt.Y(f'{y}:Q', title=None, axis=alt.Axis(format=fmt, grid=True, gridOpacity=0.3))
    if horizontal:
        enc_x, enc_y = alt.X(f'{y}:Q', title=None, axis=alt.Axis(format=fmt, gridOpacity=0.3)), alt.Y(f'{x}:N', sort='-x', title=None)
    c = alt.Chart(df).mark_bar(color=BLUE, cornerRadiusEnd=3).encode(
        x=enc_x, y=enc_y, tooltip=[alt.Tooltip(f'{x}:N'), alt.Tooltip(f'{y}:Q', format=fmt)]
    ).properties(title=title, height=height)
    st.altair_chart(c, width='stretch')


def show(df, cols, fmt=None, height=420, key=None):
    """Display selected columns with friendly names. cols: {source: label}."""
    d = df[[c for c in cols if c in df.columns]].rename(columns=cols)
    cfg = {}
    for lab, f in (fmt or {}).items():
        if f == 'pct':
            d[lab] = d[lab] * 100
            cfg[lab] = st.column_config.NumberColumn(lab, format='%.2f%%')
        elif f == 'kg':
            cfg[lab] = st.column_config.NumberColumn(lab, format='localized')
        elif f == 'mm':
            cfg[lab] = st.column_config.NumberColumn(lab, format='localized')
        elif f == 'int':
            cfg[lab] = st.column_config.NumberColumn(lab, format='localized')
        elif f == 'date':
            cfg[lab] = st.column_config.DateColumn(lab, format='DD-MMM-YYYY')
    st.dataframe(d, column_config=cfg, hide_index=True, width='stretch', height=height, key=key)
    st.download_button('Download this table (CSV)', d.to_csv(index=False).encode('utf-8-sig'),
                       file_name=f'{key or "table"}.csv', mime='text/csv', key=f'dl_{key}')


# ------------------------------------------------------------------ sidebar: input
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
    st.title('Jumbo Roll Consumption & Wastage Analysis')
    st.info('Upload the ERP batch-lineage export (same layout as "BATCH MATCH TEST 3.xlsx") in the sidebar to start.')
    st.stop()

with st.spinner(f'Analysing {src_name} … (≈20 s for 50k rows; cached afterwards)'):
    raw, T, R, missing = process(data, CODE_VERSION)
    if R is not None and ('sc_orders' not in R or 'fg_excess' not in R):  # stale result from older code: recompute once
        st.cache_data.clear()
        raw, T, R, missing = process(data, CODE_VERSION)
    if R is not None:
        if 'sc_orders' not in R:
            T['conv'] = engine.add_scrap(T['conv'], T.get('po'))
            R = engine.scrap_reports(T, R)
        if 'fg_excess' not in R:
            R = engine.fg_excess(raw, R)

st.sidebar.success(f'{src_name}\n\n{len(raw):,} rows × {raw.shape[1]} columns')
st.sidebar.markdown('**Rules applied (fixed)**\n'
                    '- Usable baby roll: 200 – 1300 mm\n'
                    '- Layer 1 = CEILING(B2B, 10)\n'
                    '- Layer 2 = Layer 3 = CEILING(Inside B2B, 10) + 10\n'
                    '- Width (mm) and quantity (kg) never mixed')

if missing:
    st.error('The file is missing columns the analysis needs. Nothing was calculated.')
    st.write(pd.DataFrame({'Missing column': missing}))
    st.write('Columns found in the file:', list(raw.columns))
    st.stop()

H = R['H']
conv, bat, iss = T['conv'], T['bat'], T['iss']
fgi = R['fgi']
l1 = fgi[fgi.inferred_layer == 'L1']
fg_extra = float((l1.issued_kg * l1.extra_width_mm / l1.width).sum() / l1.issued_kg.sum()) if len(l1) else np.nan
recon = conv[conv.kg_reconcilable]
loss_kg = recon.unaccounted_kg.clip(lower=0).sum()
w_waste = (H['w_lt200'] + H['w_rem_unusable']) / H['w_total'] if H['w_total'] else np.nan

st.title('Jumbo Roll Consumption & Wastage Analysis')
tabs = st.tabs(['Overview', 'Wastage detail', 'Data check', 'Receipts & issues', 'Baby rolls', 'Slitting orders', 'Wastage',
                'Comparisons', 'FG layer check', 'Planner', 'Download report'])
SC = R['sc_orders']
RULE_TXT = ('**Scrap rule:** jumbo width − sum of baby-roll widths = leftover strip. A strip **below 200 mm** cannot be used → scrap. '
            'Any baby roll **below 200 mm** → scrap. A strip of 200 mm or more is a reusable remnant (not scrap). '
            'Scrap kg = input kg × scrap width ÷ jumbo width (all lanes of a jumbo have the same length and thickness). '
            'Example: 970 → 450 + 450 leaves 70 mm → 70/970 = 7.2% of that jumbo is scrap.\n\n'
            '**Extra issue:** if a slitting order needs x kg (Prod Order Planned Qty) and x + y kg of jumbo was issued, '
            'y is waste. Extra that was turned into baby rolls is output, not waste: extra = issued − MAX(required, baby rolls made). '
            'The width rule is applied only to the required part, so nothing is counted twice.')

# ================================================================== Overview
with tabs[0]:
    st.subheader('Material flow')
    c = st.columns(4)
    c[0].metric('Film jumbos received', kg(H['grn_film_kg']), f"{H['grn_film_batches']:,} batches", delta_color='off')
    c[1].metric('Jumbos issued', kg(H['jumbo_issued_kg']), f"{kg(H['jumbo_issued_conv_kg'])} to slitting", delta_color='off')
    c[2].metric('Jumbo stock not issued', kg(H['jumbo_stock_kg']))
    c[3].metric('Baby rolls produced', kg(H['baby_kg']), f"{H['baby_rolls']:,} rolls", delta_color='off')

    st.subheader('Wastage — width rule + extra issue (all slitting orders)')
    c = st.columns(5)
    c[0].metric('Slitting input', kg(H['sc_in_kg']), f"{H['sc_orders']:,} orders", delta_color='off')
    c[1].metric('Total waste', kg(H['sc_kg']), f"{H['sc_orders_with_scrap']:,} orders create waste", delta_color='off')
    c[2].metric('Wastage %', pct(H['sc_pct']))
    c[3].metric('Material utilization', pct(H['sc_usable_kg'] / H['sc_in_kg']), kg(H['sc_usable_kg']) + ' usable', delta_color='off')
    c[4].metric('Reusable remnant (≥200 mm)', kg(H['sc_reusable_kg']), pct(H['sc_reusable_kg'] / H['sc_in_kg']), delta_color='off')
    c = st.columns(5)
    c[0].metric('Leftover strips <200 mm', kg(H['sc_strip_kg']), pct(H['sc_strip_kg'] / H['sc_in_kg']), delta_color='off')
    c[1].metric('Baby rolls <200 mm', kg(H['sc_narrow_kg']), pct(H['sc_narrow_kg'] / H['sc_in_kg']), delta_color='off')
    c[2].metric('Extra material issued', kg(H['sc_excess_kg']), f"{pct(H['sc_excess_kg'] / H['sc_in_kg'])} · {H['sc_excess_orders']:,} orders", delta_color='off')
    c[3].metric('Waste from inferred cut plans', kg(H['sc_inferred_kg']), 'less certain', delta_color='off')
    c[4].metric('Orders not covered', f"{H['sc_excluded_orders']:,}", kg(H['sc_excluded_kg']) + ' (lamination)', delta_color='off')
    st.info(RULE_TXT)

    flow = pd.DataFrame({'Stage': ['Received', 'Issued to slitting', 'Direct to FG', 'Jumbo stock', 'Baby rolls made'],
                         'KG': [H['grn_film_kg'], H['jumbo_issued_conv_kg'], H['jumbo_issued_kg'] - H['jumbo_issued_conv_kg'],
                                H['jumbo_stock_kg'], H['baby_kg']]})
    a, b = st.columns([3, 2])
    with a:
        bar_chart(flow, 'Stage', 'KG', 'Material flow (kg)', sort=None)
    with b:
        sw = R['sc_width'][R['sc_width'].in_kg > H['sc_in_kg'] * 0.002].assign(Jumbo=lambda d: d.W.astype(int).astype(str))
        bar_chart(sw, 'Jumbo', 'scrap_pct', 'Wastage % by jumbo width', fmt='.1%')

# ================================================================== Scrap (width rule)
with tabs[1]:
    st.subheader('Wastage detail — strips <200 mm + rolls <200 mm + extra issue')
    st.info(RULE_TXT)
    c = st.columns(4)
    c[0].metric('Total waste', kg(H['sc_kg'])); c[1].metric('Wastage %', pct(H['sc_pct']))
    c[2].metric('Usable', kg(H['sc_usable_kg'])); c[3].metric('Reusable remnant', kg(H['sc_reusable_kg']))
    st.markdown('**How certain is the cut plan?**')
    show(R['sc_cert'], {'certainty': 'Cut plan', 'orders': 'Orders', 'in_kg': 'Input kg', 'scrap_strip_kg': 'Strip scrap kg',
                        'scrap_narrow_kg': 'Narrow-roll scrap kg', 'excess_kg': 'Extra issue kg', 'scrap_kg': 'Total waste kg', 'scrap_pct': 'Wastage %', 'reusable_kg': 'Remnant ≥200 kg'},
         {'Input kg': 'kg', 'Strip scrap kg': 'kg', 'Narrow-roll scrap kg': 'kg', 'Extra issue kg': 'kg', 'Total waste kg': 'kg', 'Wastage %': 'pct', 'Remnant ≥200 kg': 'kg'},
         height=200, key='sc_certainty')
    st.caption('Exact = all baby rolls fit one jumbo width or repeat evenly. Inferred = rolls from several jumbos could not be split with '
               'certainty, so the cut plan was reconstructed. Invalid = booked widths exceed the jumbo; only rolls <200 mm counted.')
    view = st.radio('Break down by', ['Jumbo width', 'Material', 'Jumbo item', 'Month', 'Slitting combination', 'Order', 'FG orders — extra issue'], horizontal=True)
    sc_cols = {'orders': 'Orders', 'orders_with_scrap': 'Orders with waste', 'in_kg': 'Input kg', 'scrap_strip_kg': 'Strip scrap kg',
               'scrap_narrow_kg': 'Narrow-roll scrap kg', 'excess_kg': 'Extra issue kg', 'scrap_kg': 'Total waste kg', 'scrap_pct': 'Wastage %', 'usable_kg': 'Usable kg',
               'reusable_kg': 'Remnant ≥200 kg'}
    sc_fmt = {'Input kg': 'kg', 'Strip scrap kg': 'kg', 'Narrow-roll scrap kg': 'kg', 'Extra issue kg': 'kg', 'Total waste kg': 'kg', 'Wastage %': 'pct',
              'Usable kg': 'kg', 'Remnant ≥200 kg': 'kg', 'Jumbo W (mm)': 'mm'}
    if view == 'Jumbo width':
        show(R['sc_width'], {'W': 'Jumbo W (mm)', **sc_cols}, sc_fmt, key='sc_by_width')
        d = R['sc_width'].head(15).assign(Jumbo=lambda x: x.W.astype(int).astype(str))
        bar_chart(d, 'Jumbo', 'scrap_kg', 'Waste kg — top 15 jumbo widths')
    elif view == 'Material':
        show(R['sc_mat'], {'in_materials': 'Material', **sc_cols}, sc_fmt, key='sc_by_material')
        bar_chart(R['sc_mat'].head(12), 'in_materials', 'scrap_kg', 'Waste kg by material', horizontal=True, height=380)
    elif view == 'Jumbo item':
        it = R['sc_item'].copy()
        nm = bat.drop_duplicates('Batch Item Code').set_index('Batch Item Code')['item_name']
        it['name'] = it['in_items'].map(lambda x: ' | '.join(nm.get(i.strip(), '') for i in str(x).split('|')))
        show(it, {'in_items': 'Jumbo item', 'name': 'Item name', **sc_cols}, sc_fmt, key='sc_by_item')
    elif view == 'Month':
        show(R['sc_month'], {'po_month': 'Month', **sc_cols}, sc_fmt, key='sc_by_month')
        bar_chart(R['sc_month'], 'po_month', 'scrap_pct', 'Wastage % by month (slitting order date)', fmt='.1%', sort=None)
    elif view == 'Slitting combination':
        st.caption('Combinations that create scrap, worst first. Pattern = baby-roll widths cut from one jumbo width.')
        show(R['sc_combo'], {'W': 'Jumbo W (mm)', 'combo': 'Combination per jumbo', **sc_cols}, sc_fmt, key='sc_by_combo')
    elif view == 'FG orders — extra issue':
        st.caption(f"Pouch (FG) orders have no required-kg figure in the file: Prod Order Planned Qty is in pouches, and Line Planned Qty "
                   f"equals the issued kg on {H['fg_line_eq_issue_share']:.1%} of lines. Extra issue over Line Planned Qty: "
                   f"{kg(H['fg_excess_kg'])} on {H['fg_excess_lines']} of {H['fg_lines']:,} lines. Shown here only — not in the slitting wastage %.")
        fe = R['fg_excess'][R['fg_excess'].excess_kg > 0.001]
        show(fe, {'Production Order No': 'FG order', 'WO Line No': 'WO line', 'fg_code': 'FG item', 'fg_name': 'FG item name',
                  'material': 'Material', 'planned_kg': 'Line planned kg', 'issued_kg': 'Issued kg', 'excess_kg': 'Extra issue kg', 'batches': 'Batches'},
             {'Line planned kg': 'kg', 'Issued kg': 'kg', 'Extra issue kg': 'kg'}, key='fg_excess')
    else:
        o = SC.copy()
        show(o, {'conv_po': 'Slitting PO', 'po_date': 'Date', 'in_batches': 'Jumbo batch(es)', 'in_materials': 'Material', 'W': 'Jumbo W (mm)',
                 'out_widths': 'Baby-roll widths', 'pattern': 'Cut plan per jumbo', 'remaining_per_set': 'Leftover per jumbo (mm)',
                 'certainty': 'Cut plan', 'planned_kg': 'Required kg', 'in_kg': 'Input kg', 'out_kg': 'Baby rolls made kg',
                 'excess_kg': 'Extra issue kg', 'scrap_mm': 'Scrap width (mm)', 'scrap_strip_kg': 'Strip scrap kg',
                 'scrap_narrow_kg': 'Narrow-roll scrap kg', 'scrap_kg': 'Total waste kg', 'scrap_pct': 'Wastage %', 'out_batches': 'Baby-roll batches'},
             {**sc_fmt, 'Date': 'date', 'Scrap width (mm)': 'mm', 'Required kg': 'kg', 'Baby rolls made kg': 'kg'}, key='sc_orders')

# ================================================================== Data check
with tabs[2]:
    st.subheader('Column check')
    st.success(f'All {len(engine.REQUIRED_COLUMNS)} required columns found.')
    prof = pd.DataFrame({'Column': raw.columns,
                         'Filled': [int(raw[c].notna().sum()) for c in raw.columns],
                         'Unique': [int(raw[c].nunique()) for c in raw.columns],
                         'Sample values': [', '.join(map(str, raw[c].dropna().unique()[:4]))[:120] for c in raw.columns]})
    prof['Filled %'] = prof.Filled / len(raw)
    prof['Used by analysis'] = np.where(prof.Column.isin(engine.REQUIRED_COLUMNS), 'Yes', '')
    show(prof, {'Column': 'Column', 'Used by analysis': 'Used', 'Filled': 'Filled rows', 'Filled %': 'Filled %',
                'Unique': 'Unique values', 'Sample values': 'Sample values'}, {'Filled %': 'pct', 'Filled rows': 'int'}, key='column_profile')
    st.subheader('Record types identified')
    rt = raw.groupby(['Batch Level', 'Batch Type', 'Utilization Type'], dropna=False).size().reset_index(name='Rows')
    st.dataframe(rt, hide_index=True, width='stretch')
    st.caption('Level 0 = jumbo GRN batch · Level 1/2 = rolls slit or laminated from it. Rows repeat per order × BOM line × parent, '
               f'so {len(raw):,} rows reduce to {len(bat):,} unique batches and {len(iss):,} batch-to-order issues.')
    st.subheader('Data-quality problems')
    dq = excel_report.data_quality_table(T, R, raw)
    st.dataframe(dq, hide_index=True, width='stretch', height=600,
                 column_config={'Problem': st.column_config.TextColumn(width='large'), 'Handling': st.column_config.TextColumn(width='large')})

# ================================================================== Receipts & issues
with tabs[3]:
    st.subheader('Report 1 — Raw material (jumbo) receipts')
    show(R['r1'], {'Batch Item Code': 'RMPO item', 'item_name': 'Description', 'jumbo_width_mm': 'Jumbo width (mm)', 'grn_kg': 'GRN kg',
                   'n_batches': 'Batches', 'first_grn': 'First GRN', 'last_grn': 'Last GRN', 'suppliers': 'Supplier(s)',
                   'current_stock_kg': 'Stock kg'},
         {'GRN kg': 'kg', 'Stock kg': 'kg', 'Jumbo width (mm)': 'mm', 'First GRN': 'date', 'Last GRN': 'date'}, key='r1_receipts')
    st.subheader('Report 2 — Jumbo consumption')
    show(R['r2'], {'Batch Item Code': 'Item', 'item_name': 'Description', 'jumbo_width_mm': 'Jumbo width (mm)', 'issued_kg': 'Issued kg',
                   'issued_to_conv_kg': 'To slitting kg', 'issued_direct_kg': 'Direct kg', 'n_batches': 'Batches', 'n_orders': 'Orders',
                   'production_orders': 'Production orders', 'first_issue': 'First issue', 'last_issue': 'Last issue'},
         {'Issued kg': 'kg', 'To slitting kg': 'kg', 'Direct kg': 'kg', 'Jumbo width (mm)': 'mm', 'First issue': 'date', 'Last issue': 'date'},
         key='r2_consumption')

# ================================================================== Baby rolls
with tabs[4]:
    st.subheader('Report 3 — Baby-roll production')
    show(R['r3'], {'Batch Item Code': 'Item', 'item_name': 'Item name', 'baby_width_mm': 'Width (mm)', 'roll_class': 'Class',
                   'produced_kg': 'Produced kg', 'n_batches': 'Batches', 'stock_kg': 'Stock kg', 'fg_orders': 'FG orders',
                   'common_L1': 'Layer 1 (mm)', 'common_L2': 'Layer 2 (mm)', 'common_L3': 'Layer 3 (mm)',
                   'pct_roll_ge_required': 'Roll ≥ required', 'median_extra_mm': 'Median extra (mm)'},
         {'Produced kg': 'kg', 'Stock kg': 'kg', 'Width (mm)': 'mm', 'Layer 1 (mm)': 'mm', 'Layer 2 (mm)': 'mm', 'Layer 3 (mm)': 'mm',
          'Roll ≥ required': 'pct'}, key='r3_baby')
    bw = R['bw'].head(25).assign(Width=lambda d: d.width.astype(int).astype(str))
    bar_chart(bw, 'Width', 'n_rolls', 'Most frequently produced baby-roll widths (rolls)')

# ================================================================== Slitting orders (R4 + drill-down)
with tabs[5]:
    st.subheader('Report 4 — Width allocation per slitting order')
    f1, f2, f3, f4 = st.columns(4)
    types = f1.multiselect('Order type', sorted(conv.type.unique()), default=['Slitting'])
    widths = f2.multiselect('Jumbo width (mm)', sorted(conv.W.dropna().unique().astype(int)))
    confs = f3.multiselect('Pattern confidence', sorted(conv.pattern_confidence.dropna().unique()))
    status = f4.selectbox('Width status', ['All', 'Complete width', 'Remainder <200 mm', 'Has rolls <200 mm', 'Invalid'])
    v = conv.copy()
    v['width_util'] = np.where(v.total_W_mm > 0, (v.lane_mm_total - v.lt200_lane_mm) / v.total_W_mm, np.nan)
    v['width_waste'] = np.where(v.total_W_mm > 0, (v.lt200_lane_mm + v.rem_unusable_mm) / v.total_W_mm, np.nan)
    if types: v = v[v.type.isin(types)]
    if widths: v = v[v.W.isin(widths)]
    if confs: v = v[v.pattern_confidence.isin(confs)]
    if status == 'Complete width': v = v[v.complete_sets == v.sets]
    elif status == 'Remainder <200 mm': v = v[v.rem_unusable_mm > 0]
    elif status == 'Has rolls <200 mm': v = v[v.lt200_lane_mm > 0]
    elif status == 'Invalid': v = v[v.pattern_confidence == 'Invalid']
    st.caption(f'{len(v):,} orders')
    show(v, {'conv_po': 'Slitting PO', 'po_date': 'Date', 'po_status': 'Status', 'type': 'Type', 'in_batches': 'Jumbo batch(es)',
             'in_materials': 'Material', 'W': 'Jumbo W (mm)', 'out_widths': 'Baby-roll widths', 'pattern': 'Pattern per set',
             'pattern_confidence': 'Confidence', 'sets': 'Sets', 'remaining_per_set': 'Remaining/set (mm)',
             'rem_unusable_mm': 'Unusable rem. (mm)', 'rem_reusable_mm': 'Reusable rem. (mm)', 'width_util': 'Width util',
             'width_waste': 'Width waste', 'in_kg': 'Input kg', 'out_kg': 'Output kg', 'unaccounted_kg': 'Unaccounted kg',
             'yield_pct': 'Yield', 'excess_kg': 'Extra issue kg', 'scrap_kg': 'Total waste kg', 'scrap_pct': 'Wastage %', 'kg_reconcilable': 'Reconciled', 'exclusion_reason': 'Why not reconciled'},
         {'Date': 'date', 'Jumbo W (mm)': 'mm', 'Width util': 'pct', 'Width waste': 'pct', 'Input kg': 'kg', 'Output kg': 'kg',
          'Unaccounted kg': 'kg', 'Yield': 'pct', 'Unusable rem. (mm)': 'mm', 'Reusable rem. (mm)': 'mm', 'Extra issue kg': 'kg', 'Total waste kg': 'kg', 'Wastage %': 'pct'}, key='r4_orders')

    st.subheader('Order drill-down')
    po_no = st.selectbox('Slitting / conversion PO', v.conv_po.tolist() or conv.conv_po.tolist())
    o = conv[conv.conv_po == po_no].iloc[0]
    m = st.columns(5)
    m[0].metric('Type', o.type); m[1].metric('Jumbo width', f"{o.W:,.0f} mm" if pd.notna(o.W) else '—')
    m[2].metric('Input kg', f'{o.in_kg:,.1f}'); m[3].metric('Output kg', f'{o.out_kg:,.1f}', f'{o.out_kg - o.in_kg:+,.1f}', delta_color='off')
    m[4].metric('Total waste', f'{o.scrap_kg:,.1f} kg', pct(o.scrap_pct) if o.scrap_scope == 'Yes' else 'not slitting', delta_color='off')
    st.caption(f'Cut plan: {o.certainty if isinstance(o.certainty, str) else "n/a"} · leftover per jumbo: {o.remaining_per_set} mm')
    if isinstance(o.pattern, str) and o.pattern and pd.notna(o.W):
        segs = []
        for si, s in enumerate(o.pattern.split(' / '), 1):
            x0 = 0
            for w in [float(t) for t in s.split('+')]:
                segs.append({'Set': f'Set {si}', 'x0': x0, 'x1': x0 + w, 'Width': w, 'Kind': 'Baby roll' if w >= 200 else 'Roll <200 mm'}); x0 += w
            if o.W - x0 > 0.5:
                segs.append({'Set': f'Set {si}', 'x0': x0, 'x1': o.W, 'Width': o.W - x0,
                             'Kind': 'Remainder ≥200 (reusable)' if o.W - x0 >= 200 else 'Remainder <200 (unusable)'})
        sd = pd.DataFrame(segs)
        base = alt.Chart(sd).encode(y=alt.Y('Set:N', title=None), x=alt.X('x0:Q', title='mm across jumbo width', scale=alt.Scale(domain=[0, max(o.W, sd.x1.max())])), x2='x1:Q')
        bars = base.mark_bar(stroke='white', strokeWidth=2).encode(
            color=alt.Color('Kind:N', scale=alt.Scale(domain=['Baby roll', 'Roll <200 mm', 'Remainder ≥200 (reusable)', 'Remainder <200 (unusable)'],
                                                      range=[BLUE, '#eda100', '#1baf7a', '#e34948']), legend=alt.Legend(orient='bottom', title=None)),
            tooltip=['Set', 'Kind', alt.Tooltip('Width:Q', format=',.0f')])
        txt = base.mark_text(color='white', fontWeight='bold').encode(x=alt.X('mid:Q'), text=alt.Text('Width:Q', format=',.0f')).transform_calculate(mid='(datum.x0+datum.x1)/2')
        st.altair_chart((bars + txt).properties(height=60 + 34 * sd.Set.nunique(), title=f'Slitting layout — {o.pattern_basis}'), width='stretch')
    a, b = st.columns(2)
    with a:
        st.markdown('**Jumbo inputs**')
        st.dataframe(T['cin'][T['cin']['Production Order No'] == po_no][['Batch No', 'Batch Item Code', 'item_name', 'width', 'created_qty', 'issued_kg', 'issue_nos', 'src_rows']]
                     .rename(columns={'item_name': 'Item', 'width': 'Width', 'created_qty': 'Jumbo kg', 'issued_kg': 'Issued kg', 'issue_nos': 'Issue docs', 'src_rows': 'Source rows'}),
                     hide_index=True, width='stretch')
    with b:
        st.markdown('**Baby-roll outputs**')
        st.dataframe(bat[bat.conv_po == po_no][['Batch No', 'Batch Item Code', 'width', 'created_qty', 'current_stock', 'util_type', 'src_rows']]
                     .rename(columns={'width': 'Width', 'created_qty': 'Created kg', 'current_stock': 'Stock kg', 'util_type': 'Status', 'src_rows': 'Source rows'}),
                     hide_index=True, width='stretch')
    if o.exclusion_reason:
        st.info(f'Not KG-reconciled: {o.exclusion_reason}')

# ================================================================== Wastage (R5)
with tabs[6]:
    st.subheader('Report 5 — Wastage analysis')
    st.markdown('#### A. Wastage — width rule + extra issue, all slitting orders (main result)')
    t = pd.DataFrame([
        ('Slitting orders', f"{H['sc_orders']:,}"),
        ('Slitting input', kg(H['sc_in_kg'])),
        ('Usable baby rolls (200–1300 mm)', kg(H['sc_usable_kg'])),
        ('Reusable remnant strips (≥200 mm)', kg(H['sc_reusable_kg'])),
        ('Scrap — leftover strips <200 mm', kg(H['sc_strip_kg'])),
        ('Scrap — baby rolls <200 mm', kg(H['sc_narrow_kg'])),
        ('Waste — extra material issued over requirement', f"{kg(H['sc_excess_kg'])} ({H['sc_excess_orders']:,} orders)"),
        ('Total waste', kg(H['sc_kg'])),
        ('Wastage % (waste ÷ input)', pct(H['sc_pct'])),
        ('Material utilization % (usable ÷ input)', pct(H['sc_usable_kg'] / H['sc_in_kg'])),
        ('Orders creating scrap', f"{H['sc_orders_with_scrap']:,}"),
        ('Lamination orders not covered', f"{H['sc_excluded_orders']:,} ({kg(H['sc_excluded_kg'])})")], columns=['Measure', 'Value'])
    st.table(t.set_index('Measure'))
    st.caption(RULE_TXT)
    a, b = st.columns(2)
    with a:
        st.markdown('#### B. Recorded kg check — reconciled slitting orders')
        t = pd.DataFrame([
            ('Reconciled orders', f"{H['recon_orders']:,}"),
            ('Jumbo input', kg(H['recon_in'])),
            ('Usable output (≥200 mm)', kg(H['recon_out'] - H['recon_lt200'])),
            ('Output rolls <200 mm (unusable)', kg(H['recon_lt200'])),
            ('Scrap transactions in ERP', '0 kg (not recorded)'),
            ('Unaccounted (net)', kg(H['recon_in'] - H['recon_out'])),
            ('  – loss on loss-making orders', kg(loss_kg)),
            ('  – gain on orders with output > input', kg(-H['recon_over_kg'])),
            ('Unaccounted % (net)', pct((H['recon_in'] - H['recon_out']) / H['recon_in'])),
            ('Gross loss %', pct(loss_kg / H['recon_in'])),
            ('Material utilization %', pct((H['recon_out'] - H['recon_lt200']) / H['recon_in'])),
            ('Coverage of slitting input', pct(H['recon_in'] / H['slit_in_total'], 1)),
            ('Orders with output = input exactly', f"{H['recon_exact']:,}")], columns=['Measure', 'Value'])
        st.table(t.set_index('Measure'))
    with b:
        st.markdown('#### C. Width totals (mm) — exact cut plans only')
        t = pd.DataFrame([
            ('Slitting orders analysed', f"{H['w_orders']:,}"),
            ('Jumbo width processed (mm × sets)', f"{H['w_total']:,.0f}"),
            ('Usable baby-roll width (mm)', f"{H['w_usable']:,.0f}"),
            ('Baby rolls <200 mm (mm)', f"{H['w_lt200']:,.0f}"),
            ('Remainder <200 mm (mm)', f"{H['w_rem_unusable']:,.0f}"),
            ('Remainder ≥200 mm, reusable (mm)', f"{H['w_rem_reusable']:,.0f}"),
            ('Width wastage %', pct(w_waste)),
            ('Width utilization %', pct(H['w_usable'] / H['w_total'])),
            ('Extra width over Layer 1 at FG (kg-weighted)', pct(fg_extra))], columns=['Measure', 'Value'])
        st.table(t.set_index('Measure'))
    st.caption('B compares the weights the ERP booked. In most orders the ERP books baby-roll weight = jumbo weight, so the strip '
               'that was cut away is hidden inside the baby-roll weights; A recovers it from the widths.')

# ================================================================== Comparisons (R6)
with tabs[7]:
    sub = st.radio('View', ['By jumbo width', 'Best combinations', 'Sub-200 mm remnants', 'Reusable remnant stock',
                            'Highest-loss orders', 'Item-wise'], horizontal=True)
    if sub == 'By jumbo width':
        bw = R['by_w'].copy()
        show(bw, {'W': 'Jumbo W (mm)', 'orders': 'Orders', 'jumbo_sets': 'Sets', 'in_kg': 'Input kg', 'width_waste_pct': 'Width waste',
                  'width_util_pct': 'Width util', 'complete_sets': 'Complete sets', 'recon_in_kg': 'Reconciled kg',
                  'unaccounted_pct': 'Unaccounted %'},
             {'Jumbo W (mm)': 'mm', 'Input kg': 'kg', 'Reconciled kg': 'kg', 'Width waste': 'pct', 'Width util': 'pct', 'Unaccounted %': 'pct'}, key='r6_by_width')
        top = bw[bw.in_kg > bw.in_kg.sum() * 0.002].assign(Jumbo=lambda d: d.W.astype(int).astype(str))
        a, b = st.columns(2)
        with a: bar_chart(top, 'Jumbo', 'width_waste_pct', 'Width wastage % by jumbo width', fmt='.1%')
        with b: bar_chart(top.dropna(subset=['unaccounted_pct']), 'Jumbo', 'unaccounted_pct', 'Unaccounted kg % by jumbo width', fmt='.1%')
    elif sub == 'Best combinations':
        st.caption('Combinations that use 100% of the jumbo width — group these baby widths together.')
        show(R['best'], {'W': 'Jumbo W (mm)', 'combo': 'Combination per set', 'orders': 'Orders', 'sets': 'Sets', 'in_kg': 'Input kg',
                         'materials': 'Materials', 'sample_orders': 'Sample orders'}, {'Input kg': 'kg', 'Jumbo W (mm)': 'mm'}, key='r6_best')
    elif sub == 'Sub-200 mm remnants':
        st.caption('Combinations that create unusable width (<200 mm rolls or remainders).')
        show(R['lt200'], {'W': 'Jumbo W (mm)', 'combo': 'Combination per set', 'orders': 'Orders', 'remaining_per_set': 'Remaining/set',
                          'width_waste_pct': 'Width waste', 'unusable_mm': 'Rolls <200 (mm)', 'rem_unusable_mm': 'Remainder <200 (mm)',
                          'sample_orders': 'Sample orders'}, {'Width waste': 'pct', 'Jumbo W (mm)': 'mm'}, key='r6_sub200')
    elif sub == 'Reusable remnant stock':
        st.caption('Slit rolls still in stock (recorded, usable — not waste).')
        show(R['stock'], {'Batch No': 'Batch', 'Batch Item Code': 'Item', 'item_name': 'Item name', 'width': 'Width (mm)', 'current_stock': 'Stock kg',
                          'created_on': 'Created', 'age_days': 'Age (days)', 'conv_po': 'From slitting PO'},
             {'Width (mm)': 'mm', 'Stock kg': 'kg', 'Created': 'date', 'Age (days)': 'int'}, key='r6_stock')
    elif sub == 'Highest-loss orders':
        show(R['worst_kg'], {'conv_po': 'Slitting PO', 'W': 'Jumbo W', 'in_materials': 'Material', 'out_widths': 'Baby widths',
                             'in_kg': 'Input kg', 'out_kg': 'Output kg', 'unaccounted_kg': 'Unaccounted kg', 'loss_pct': 'Loss %'},
             {'Input kg': 'kg', 'Output kg': 'kg', 'Unaccounted kg': 'kg', 'Loss %': 'pct'}, key='r6_worst_kg')
    else:
        show(R['items'], {'in_items': 'Jumbo item', 'item_name': 'Item name', 'W': 'Width', 'orders': 'Orders', 'in_kg': 'Input kg',
                          'unaccounted_kg': 'Unaccounted kg', 'unaccounted_pct': 'Unaccounted %', 'width_waste_pct': 'Width waste'},
             {'Input kg': 'kg', 'Unaccounted kg': 'kg', 'Unaccounted %': 'pct', 'Width waste': 'pct'}, key='r6_items')

# ================================================================== FG layer check
with tabs[8]:
    st.subheader('Baby-roll width vs required layer width (FG orders)')
    st.caption('"Used In Layer" is not recorded, so each roll is matched to the required width it covers with the least excess (inferred).')
    c = st.columns(4)
    c[0].metric('FG issue lines', f'{len(fgi):,}')
    c[1].metric('Matched to Layer 1', f'{len(l1):,}')
    c[2].metric('Extra width over L1 (kg-weighted)', pct(fg_extra))
    c[3].metric('Roll narrower than requirement', f"{int(fgi.inferred_layer.str.startswith('Roll narrower').sum()):,}")
    ex = l1.assign(Band=pd.cut(l1.extra_width_mm, [-0.1, 0, 10, 20, 40, 80, 130, 10000],
                               labels=['0', '1-10', '11-20', '21-40', '41-80', '81-130', '>130']).astype(str))
    bar_chart(ex.groupby('Band', as_index=False).issued_kg.sum(), 'Band', 'issued_kg', 'Issued kg by Layer-1 extra-width band (mm)', sort=None)
    show(fgi, {'Production Order No': 'FG order', 'fg_name_po': 'FG item', 'Batch No': 'Roll batch', 'width': 'Roll width',
               'issued_kg': 'Issued kg', 'layers': 'Layers', 'b2b': 'B2B', 'inside_b2b': 'Inside B2B', 'calc_L1': 'Layer 1',
               'calc_L2': 'Layer 2', 'calc_L3': 'Layer 3', 'inferred_layer': 'Inferred layer', 'extra_width_mm': 'Extra (mm)'},
         {'Issued kg': 'kg'}, key='fg_detail')

# ================================================================== Planner (R7)
with tabs[9]:
    st.subheader('Report 7 — Purchasing recommendations')
    fam = R['fam']
    show(fam, {'material': 'Material family', 'baby_kg_ge200': 'Baby kg', 'top_widths_covering_85pct': 'Most demanded widths',
               'jumbo_widths_bought': 'Widths bought', 'observed_width_waste_pct': 'Observed width waste',
               'best_bought_width': 'Best bought width', 'best_bought_trim_pct': 'Its expected trim',
               'worst_bought_width': 'Weakest bought width', 'worst_bought_trim_pct': 'Its expected trim ',
               'best_any_width_600_1300': 'Best widths (model)'},
         {'Baby kg': 'kg', 'Observed width waste': 'pct', 'Its expected trim': 'pct', 'Its expected trim ': 'pct'}, height=300, key='r7_family')

    st.subheader('Jumbo width planner')
    st.caption('Enter the baby widths you need; see which jumbo widths fill best (unlimited lanes of the chosen widths).')
    a, b = st.columns(2)
    fam_pick = a.selectbox('Pre-fill from material family (optional)', ['—'] + fam.material.tolist())
    default_w = fam.set_index('material').loc[fam_pick, 'top_widths_covering_85pct'] if fam_pick != '—' else '530, 490, 410'
    wtxt = a.text_input('Baby widths (mm, comma-separated)', value=default_w)
    jtxt = b.text_input('Jumbo widths to compare (mm)', value='970, 1000, 1060, 1100, 1200, 1250, 1300')
    try:
        bws = [float(x) for x in wtxt.replace(';', ',').split(',') if x.strip()]
        jws = [float(x) for x in jtxt.replace(';', ',').split(',') if x.strip()]
        pl = engine.plan_jumbo_widths(bws, jws)
        pl['Trim %'] *= 100; pl['Avg trim % when each width must be cut'] *= 100
        st.dataframe(pl, hide_index=True, width='stretch',
                     column_config={'Trim %': st.column_config.NumberColumn(format='%.2f%%'),
                                    'Avg trim % when each width must be cut': st.column_config.NumberColumn(format='%.2f%%')})
        if any(w < 200 for w in bws):
            st.warning('Widths below 200 mm are ignored (unusable by rule).')
    except ValueError:
        st.error('Use numbers separated by commas, e.g. 530, 490, 410')

    st.subheader('Remnant finder')
    st.caption('In-stock slit rolls that can serve a needed width (same width or up to the tolerance wider).')
    a, b, c = st.columns(3)
    need = a.number_input('Needed width (mm)', 200, 1300, 480, step=5)
    tol = b.number_input('Tolerance (mm wider)', 0, 100, 10, step=5)
    mats = ['Any'] + sorted(R['stock'].material.dropna().unique().tolist())
    mat = c.selectbox('Material', mats)
    fr = engine.find_remnants(R, need, tol, None if mat == 'Any' else mat)
    st.caption(f'{len(fr):,} rolls · {fr.current_stock.sum():,.0f} kg')
    show(fr, {'Batch No': 'Batch', 'item_name': 'Item', 'width': 'Width (mm)', 'current_stock': 'Stock kg', 'age_days': 'Age (days)',
              'created_on': 'Created'}, {'Stock kg': 'kg', 'Width (mm)': 'mm', 'Created': 'date'}, height=300, key='remnants')

# ================================================================== Download
with tabs[10]:
    st.subheader('Full Excel report')
    st.write('23 sheets: summary, column mapping, method, data quality, Reports 1–7 with live formulas, charts and cleaned data.')
    recalc = False
    try:
        import win32com.client  # noqa: F401
        recalc = st.checkbox('Recalculate with Microsoft Excel before download (shows values in any viewer)', value=True)
    except Exception:
        st.caption('Excel will calculate the formulas when the file is opened.')
    if st.button('Generate report', type='primary'):
        with st.spinner('Writing workbook … (about 1 minute)'):
            key = hashlib.md5(data).hexdigest()[:8]
            out = Path(tempfile.gettempdir()) / f'Jumbo_Roll_Wastage_{key}.xlsx'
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
