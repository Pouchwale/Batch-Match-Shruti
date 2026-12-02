"""Phase 2 dashboard tab: purchase planning and wastage reduction."""
import re

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from . import api, config as C, feedback, inputs, live, optimizer as O, store

SCEN = {'C': 'C — Best balance (recommended)', 'A': 'A — Lowest predicted waste', 'B': 'B — Lowest purchase'}


def _tbl(df, cols, pct=(), kg=(), mm=(), date=(), height=None, key=None):
    if df is None or len(df) == 0:
        st.caption('Nothing to show.')
        return
    d = df[[c for c in cols if c in df.columns]].rename(columns=cols)
    cfg = {}
    for c in cols:
        lab = cols[c]
        if lab not in d.columns:      # column not produced for this data: skip it instead of failing
            continue
        if c in pct:
            d[lab] = pd.to_numeric(d[lab], errors='coerce') * 100
            cfg[lab] = st.column_config.NumberColumn(lab, format='%.2f%%')
        elif c in kg:
            cfg[lab] = st.column_config.NumberColumn(lab, format='%.1f')
        elif c in mm:
            cfg[lab] = st.column_config.NumberColumn(lab, format='%.0f')
        elif c in date:
            cfg[lab] = st.column_config.DateColumn(lab, format='DD-MMM-YYYY')
    st.dataframe(d, hide_index=True, width='stretch', column_config=cfg, height=height or 'auto', key=key)


def _code_version():
    """Changes whenever the Phase 2 calculation code changes, so cached optimiser results are never reused
    across code versions."""
    import hashlib
    from pathlib import Path
    here = Path(__file__).parent
    return hashlib.md5(b''.join((here / f).read_bytes() for f in ('optimizer.py', 'inputs.py', 'live.py'))).hexdigest()


def _audit_once(event, detail):
    """Write an audit event only when its content changed (Streamlit reruns the page on every click)."""
    k = f'p2_audit_{event}'
    sig = repr(sorted(detail.items()))
    if st.session_state.get(k) != sig:
        st.session_state[k] = sig
        store.audit(event, detail)


def _p(v):
    return '-' if v is None or pd.isna(v) else f'{v:.2%}'


def _kg(v):
    return '-' if v is None or pd.isna(v) else f'{v:,.0f} kg'


@st.cache_data(show_spinner=False, max_entries=4)
def _optimise(jobs, stock, weights, supplier_widths, max_lanes, _base, base_key, buy=False, edge_trim=15, one_cut=True):
    C.SUPPLIER_WIDTHS[:] = list(supplier_widths)
    C.EDGE_TRIM_MM = edge_trim
    C.ONE_CUT_PER_ROLL = one_cut
    C.MAX_LANES = max_lanes
    return O.run(jobs, stock, _base, dict(weights), buy=buy)


CATS = {'RM- Laminates': 'Pouch (film / laminates)', 'RM - Label': 'Label', 'RM - Sleeves': 'Sleeve'}


def _overview(jr, lsr, sr):
    """Stock and open jobs of all three businesses, straight from the API (no calculation, nothing left out)."""
    st.markdown('#### Overview — stock and open jobs: Pouch, Label, Sleeve')
    q = pd.to_numeric(sr['quantity'], errors='coerce')
    s = sr.assign(q=q, part=sr['category'].astype(str).str.strip().map(CATS).fillna('Other / unsynced'))
    s = s[s.q > 0.001]
    stock = (s.groupby('part').agg(rows=('q', 'size'), batches=('batchCode', 'nunique'), items=('itemCode', 'nunique'),
                                   kg=('q', 'sum'),
                                   store_kg=('q', lambda v: v[s.loc[v.index, 'location'] == 'Store'].sum()),
                                   plant_kg=('q', lambda v: v[s.loc[v.index, 'location'] == 'Plant'].sum()))
             .reindex(list(CATS.values()) + ['Other / unsynced']).dropna(how='all').reset_index())

    def jobs_row(name, d, status_col, qty_col):
        rs = d['Real Status (PPC)'].fillna('').astype(str).str.split('|').str[0]
        stt = d[status_col].astype(str)
        return {'part': name, 'pos': d['PO No.'].nunique(), 'released': int((stt == 'Released').sum()),
                'planned': int((stt == 'Planned').sum()), 'hold': int((rs == 'HOLD').sum()),
                'waiting': int(rs.isin(['WAITING', 'WAIT', 'QUEUED']).sum() + rs.str.startswith(('WAIT_', 'QUEUED_')).sum()),
                'in_progress': int((rs == 'DONE').sum() + rs.str.contains('_DONE').sum()),
                'open_qty': pd.to_numeric(d[qty_col], errors='coerce').sum()}

    jobs = [jobs_row('Pouch (film / laminates)', jr, 'PO Status', 'Sale Qty - Receipt Qty')]
    if lsr is not None and len(lsr):
        it = lsr['Item Type'].astype(str).str.strip()
        jobs += [jobs_row('Label', lsr[it == 'Label'], 'Status', 'Open Order Quantity'),
                 jobs_row('Sleeve', lsr[it == 'Sleeve'], 'Status', 'Open Order Quantity')]
    jobs = pd.DataFrame(jobs)
    c = st.columns(3)
    for i, name in enumerate(CATS.values()):
        k = stock.loc[stock.part == name, 'kg'].sum()
        jrow = jobs[jobs.part == name]
        c[i].metric(name, f'{k:,.0f} kg in stock',
                    f"{int(jrow.pos.iloc[0]):,} open jobs" if len(jrow) else 'open jobs not fetched', delta_color='off')
    cc = st.columns(2)
    with cc[0]:
        st.caption(f"Stock — report {C.STOCK_REPORT_ID} (quantity > 0)")
        _tbl(stock, {'part': 'Type', 'rows': 'Rows', 'batches': 'Batches', 'items': 'Items', 'kg': 'Total kg',
                     'store_kg': 'Store kg', 'plant_kg': 'Plant kg'},
             kg=('kg', 'store_kg', 'plant_kg'), mm=('rows', 'batches', 'items'), key='p2_ov_stock')
    with cc[1]:
        st.caption(f"Open jobs — reports {C.JOBS_REPORT_ID} (pouch) and {C.LABEL_SLEEVE_REPORT_ID} (label / sleeve by Item Type)")
        _tbl(jobs, {'part': 'Type', 'pos': 'Open POs', 'released': 'Released', 'planned': 'Planned', 'waiting': 'Waiting / queued',
                    'in_progress': 'Stage done (in progress)', 'hold': 'On hold', 'open_qty': 'Open qty (pcs)'},
             mm=('pos', 'released', 'planned', 'waiting', 'in_progress', 'hold', 'open_qty'), key='p2_ov_jobs')
    st.caption('Only the pouch film is planned below (stock allocation). Label and sleeve are shown here for the overview; '
               'their material (label stock, sleeve PET) is not slit-planned yet.')


def _load_source(raw, T):
    """Returns (jobs_raw, stock_raw, label) or (None, None, msg)."""
    src = st.radio('Where do the open jobs and stock come from?',
                   ['Live API', 'Upload Excel', 'Test snapshot from the loaded ERP file'], horizontal=True, key='p2_src')
    if src == 'Live API':
        sy = store.last_sync()
        if not C.api_configured():
            st.warning('The API is not set up yet. Add **P2_API_BASE_URL** and **P2_API_KEY** to the `.env` file in the '
                       'project folder (see `.env.example`), then restart the app.')
            return None, None, None
        st.caption('Last successful sync — ' + ', '.join(f"{k}: {v['at']} ({v['records']:,} records)" for k, v in sy.items())
                   if sy else 'No successful sync yet.')
        if st.button('Sync now', type='primary', key='p2_sync'):
            try:
                with st.spinner('Fetching open jobs and stock from the API …'):
                    st.session_state['p2_api'] = (api.fetch_raw('jobs'), api.fetch_raw('stock'))
                    try:
                        st.session_state['p2_api_ls'] = api.fetch_raw('label_sleeve')
                    except api.ApiError as e:
                        st.session_state['p2_api_ls'] = None
                        st.warning(f'Label & sleeve jobs could not be fetched: {e}')
            except api.ApiError as e:
                st.error(f'Sync failed: {e}. Nothing was calculated — a failed sync is never treated as zero stock or zero demand.')
                return None, None, None
        if 'p2_api' not in st.session_state:
            st.info('Press **Sync now** to fetch the open jobs and stock.')
            return None, None, None
        jr, sr = st.session_state['p2_api']
        _overview(jr, st.session_state.get('p2_api_ls'), sr)
        s = live.stock_from_api(sr)
        lams = {k for k in s.material.map(live.canon) if '+' in k}
        po = T['po']
        po = po[po.inside_b2b >= C.MIN_B2B_MM].sort_values('po_date')
        inside_map = po.groupby('fg_code').inside_b2b.last().to_dict()
        j, skipped = live.jobs_from_api(jr, lams, inside_map)
        st.caption(f"Report {C.JOBS_REPORT_ID}: {len(jr):,} open POs → {j.job_no.nunique() if len(j) else 0:,} still need film "
                   f"({len(j):,} layer rows). Report {C.STOCK_REPORT_ID}: {len(sr):,} rows → {len(s):,} film rows (category RM- Laminates).")
        if len(j):
            ws = j.width_note.fillna('')
            n_rule = int(ws.str.startswith(('Printing rule', 'Barrier/sealant rule')).sum())
            st.info(f'Required width: printing layer = CEILING(B2B,10); barrier/sealant layer = CEILING(Inside B2B,10) + 10. '
                    f'{n_rule:,} of {len(j):,} layer rows use these formulas. The API has no Inside B2B, so it is taken from the Phase 1 '
                    f'history of the same FG code; {len(j) - n_rule:,} barrier/sealant rows of FG codes never made before keep the '
                    'API "Layer N Width (mm)" (shown as such in the "Width from" column). Adding Inside B2B to the API report would '
                    'remove this gap.')
        st.caption('Required kg = Layer N Weight × Open Order Qty %. The stock report has no reserved or '
                'blocked quantities, so all stock with quantity > 0 is treated as free. Pre-laminated films in stock (e.g. METPET + LDPE) '
                'cover two layers of a job.')
        if len(skipped):
            with st.expander(f'{skipped.job_no.nunique():,} jobs / layers left out (film already used, on hold, not film)'):
                st.dataframe(skipped.groupby('reason').job_no.agg(['count', lambda v: ', '.join(v.astype(str).unique()[:15])])
                             .set_axis(['Rows', 'Jobs (first 15)'], axis=1).reset_index(), hide_index=True, width='stretch')
        return j, s, 'Live API'
    if src == 'Upload Excel':
        st.download_button('Download the upload template', inputs.template_workbook(), 'phase2_open_jobs_stock_template.xlsx',
                           key='p2_tpl')
        up = st.file_uploader('Excel with sheets "Open jobs" and "Stock"', type=['xlsx'], key='p2_up')
        if up is None:
            return None, None, None
        try:
            x = pd.read_excel(up, sheet_name=None)
            return x['Open jobs'], x['Stock'], f'Upload: {up.name}'
        except Exception as e:
            st.error(f'Could not read the file: {e}')
            return None, None, None
    n = st.slider('Latest released FG orders to treat as open jobs', 20, 400, 150, 10, key='p2_demo_n')
    st.warning('TEST DATA — open jobs are the latest "Released" FG orders in the loaded Excel (required kg = Line Planned Qty, '
               'delivery = PO date + 10 days) and stock is Batch Current Stock > 0 (the file has no reservation data). '
               'Use it to try the system, not to buy material.')
    j, s = inputs.demo_from_phase1(raw, T, n)
    return j, s, 'Test snapshot'


from .flows import _lanes, _roll_flows  # noqa: E402,F401  (moved to flows.py)


def _roll_view(al, back, fs):
    """Like the PO detailed view: one line per stock roll, click a roll to see its full flow."""
    rolls = _roll_flows(al, back, fs)
    if not rolls:
        st.info('No stock roll is allocated.')
        return
    rs = pd.DataFrame([{k: v for k, v in r.items() if k != 'cuts'} for r in rolls]).sort_values(['material', 'roll_width', 'batch_no'])
    rs = rs.reset_index(drop=True)
    st.caption('One line per stock roll: what it is cut into and which production order (PO) each piece goes to, then what is '
               'left over and where that can be used. 👉 Click a roll (the box at its left edge) to open its detailed flow below.')
    show = rs.rename(columns={'material': 'Material', 'batch_no': 'Stock roll', 'roll_type': 'Jumbo / Baby', 'roll_width': 'Roll width (mm)',
                              'free_kg': 'Kg in stock', 'flow': 'Cut into (mm) → goes to', 'issue_kg': 'Kg to issue',
                              'leftover': 'Left after slitting', 'where_next': 'Where to use the leftover'})
    show = show[['Material', 'Stock roll', 'Jumbo / Baby', 'Roll width (mm)', 'Kg in stock', 'Cut into (mm) → goes to', 'Kg to issue',
                 'Left after slitting', 'Where to use the leftover']]
    ev = st.dataframe(show, hide_index=True, width='stretch', height=420, key='p2_rolls', on_select='rerun',
                      selection_mode='single-row',
                      column_config={'Kg in stock': st.column_config.NumberColumn(format='%.1f'),
                                     'Kg to issue': st.column_config.NumberColumn(format='%.1f'),
                                     'Roll width (mm)': st.column_config.NumberColumn(format='%.0f'),
                                     'Cut into (mm) → goes to': st.column_config.TextColumn(width='large'),
                                     'Where to use the leftover': st.column_config.TextColumn(width='large')})
    clicked = rs.batch_no.iloc[ev.selection.rows[0]] if ev.selection.rows else None
    st.session_state.setdefault('p2_roll_pick', None)
    if clicked is not None and clicked != st.session_state.get('_p2_roll_clicked'):
        st.session_state['p2_roll_pick'] = clicked
    st.session_state['_p2_roll_clicked'] = clicked
    if st.session_state['p2_roll_pick'] not in set(rs.batch_no):
        st.session_state['p2_roll_pick'] = None
    pick = st.selectbox('Stock roll (click a line above, or type / pick here)', rs.batch_no.tolist(), key='p2_roll_pick',
                        placeholder='Select a stock roll')
    if not pick:
        return
    r = next(x for x in rolls if x['batch_no'] == pick)
    st.divider()
    st.markdown(f"**{r['batch_no']}** · {r['roll_type']} roll · {r['material']} · {r['roll_width']:g} mm · {r['free_kg']:,.1f} kg in stock")
    c = st.columns(5)
    c[0].metric('Roll width', f"{r['roll_width']:g} mm")
    c[1].metric('Kg in stock', f"{r['free_kg']:,.1f} kg")
    c[2].metric('Kg to issue', f"{r['issue_kg']:,.1f} kg")
    c[3].metric('Production orders served', f"{r['jobs']}")
    c[4].metric('Left after slitting', r['leftover'].split(';')[0] if r['leftover'] else '-')

    # picture of the cut: one bar per slitting pattern used on this roll
    seg = []
    for i, cu in enumerate(r['cuts'], 1):
        x = 0.0
        jobs_w = cu['rows'].groupby('required_width').job_no.apply(lambda v: ', '.join(dict.fromkeys(v.astype(str)))).to_dict()
        for w in cu['lanes']:
            lab = f"{w:g} mm → PO {jobs_w[w]}" if w in jobs_w else f'{w:g} mm → store'
            seg.append({'cut': f'Cut {i}', 'x': x, 'x2': x + w, 'label': lab,
                        'kind': 'For a production order' if w in jobs_w else 'Extra lane → store'})
            x += w
        if cu['trim'] > 0:
            seg.append({'cut': f'Cut {i}', 'x': x, 'x2': x + cu['trim'], 'label': f"{cu['trim']:g} mm",
                        'kind': 'Edge trim (waste)' if cu['trim'] < C.MIN_USABLE_MM else 'Reusable roll → store'})
    sd = pd.DataFrame(seg)
    col = alt.Color('kind:N', title=None, scale=alt.Scale(
        domain=['For a production order', 'Extra lane → store', 'Reusable roll → store', 'Edge trim (waste)'],
        range=['#2a78d6', '#7fb2ec', '#3aa76d', '#d64545']), legend=alt.Legend(orient='bottom'))
    base_ = alt.Chart(sd).encode(y=alt.Y('cut:N', title=None), x=alt.X('x:Q', title='Roll width (mm)', scale=alt.Scale(domain=[0, r['roll_width']])), x2='x2:Q')
    chart = base_.mark_bar(stroke='white', strokeWidth=2, height=34).encode(color=col, tooltip=['label:N', 'kind:N']) + \
        base_.mark_text(color='white', fontSize=11).encode(x=alt.X('xm:Q'), text='label:N').transform_calculate(xm='(datum.x + datum.x2) / 2')
    st.altair_chart(chart.properties(height=60 * len(r['cuts']) + 40), use_container_width=True)

    # flow table
    rows = []
    for i, cu in enumerate(r['cuts'], 1):
        for t in cu['rows'].itertuples():
            rows.append({'Cut': f'Cut {i}', 'Piece (mm)': t.required_width, 'Goes to': f'PO {t.job_no}', 'FG item': t.fg_name,
                         'Layer': t.layer_name, 'Material': t.material, 'Job needs (mm)': t.required_width,
                         'Required kg': t.required_kg, 'Kg to issue': t.issue_kg,
                         'Note': f"Roll {t.roll_width:g} mm cut as {cu['pattern']}"})
        for b in (cu['back'].itertuples() if len(cu['back']) else []):
            rows.append({'Cut': f'Cut {i}', 'Piece (mm)': b.width, 'Goes to': 'Store (extra lane)', 'FG item': '-', 'Layer': '-',
                         'Material': r['material'], 'Job needs (mm)': np.nan, 'Required kg': np.nan, 'Kg to issue': b.issue_kg,
                         'Note': next((w.split(': ', 1)[1] for w in r['where_next'].split(' | ') if w.startswith(f'{b.width:g} mm')), '')})
        if cu['trim'] > 0:
            rem = cu['trim'] >= C.MIN_USABLE_MM
            rows.append({'Cut': f'Cut {i}', 'Piece (mm)': cu['trim'], 'Goes to': 'Store (reusable roll)' if rem else 'Waste (edge trim)',
                         'FG item': '-', 'Layer': '-', 'Material': r['material'], 'Job needs (mm)': np.nan,
                         'Required kg': np.nan, 'Kg to issue': cu['rows'].trim_kg.sum(),
                         'Note': (next((w.split(': ', 1)[1] for w in r['where_next'].split(' | ') if w.startswith(f"{cu['trim']:g} mm")), '')
                                  if rem else f"Below {C.MIN_USABLE_MM} mm — cannot be reused")})
    if r.get('unslit_kg', 0) > 0.05:
        rows.append({'Cut': '-', 'Piece (mm)': r['roll_width'], 'Goes to': 'Store (rest of the roll, not slit)', 'FG item': '-',
                     'Layer': '-', 'Material': r['material'], 'Job needs (mm)': np.nan, 'Required kg': np.nan,
                     'Kg to issue': r['unslit_kg'], 'Note': f"Only part of the roll's length is needed; the rest stays a "
                                                           f"{r['roll_width']:g} mm roll"})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width='stretch', key=f'p2_roll_flow_{pick}',
                 column_config={'Piece (mm)': st.column_config.NumberColumn(format='%.0f'),
                                'Job needs (mm)': st.column_config.NumberColumn(format='%.0f'),
                                'Required kg': st.column_config.NumberColumn(format='%.2f'),
                                'Kg to issue': st.column_config.NumberColumn(format='%.2f'),
                                'Note': st.column_config.TextColumn(width='large')})
    if len(r['cuts']) > 1:
        st.info(f"This roll is slit in {len(r['cuts'])} parts along its length with different knife settings (Cut 1, Cut 2 …): "
                'the first part of the roll is cut one way, the next part another way, until the kg each job needs is reached.')
    st.caption('Kg to issue for a piece = its required kg plus its share of the trim (each piece runs the full roll length). '
               'A leftover piece of 200 mm or more goes back to the store; "Where to use the leftover" names the open job of the same '
               'material it could serve, or how often past jobs needed that size.')


def _stock_section(res, jobs, base):
    """Stock only: distribute the free stock over the open jobs with the least trim. Returns (summary, comparison,
    allocation rows, allocation rows) for saving."""
    sm = O.scenario_summary(res, 'S', base)
    cmp_ = O.compare(sm)
    al, back = O.stock_allocation(res, jobs)
    st.markdown('#### C. Stock allocation — which stock roll goes to which job')
    st.caption('Only the stock on hand is used (no purchase). For every job layer: the stock roll and its width, the width the job '
               'needs, how to slit the roll, the kg the job needs and the kg of the roll to issue. Rolls are chosen so the trim '
               'left over is as small as possible; jobs with the earliest delivery get stock first. '
               'Past allocation is used for the jobs still to come: a remnant (≥ 200 mm) or extra lane of a size that past jobs '
               'needed often (Phase 1 history of required widths, and Phase 1 ideal baby-roll sizes) is preferred over an odd size, '
               'and stock rolls of often-needed sizes are kept when another roll serves the job equally well.')
    if al.empty:
        st.info('Nothing to allocate.')
        return sm, cmp_, al, al
    fs = al[al.covered == 'From stock']
    ns = al[al.covered != 'From stock']
    waste = fs[fs.trim_type.str.startswith('Waste')]
    rem = fs[fs.trim_type.str.startswith('Reusable')]
    ch = fs.groupby(fs.choice.str[:3]).agg(kg=('required_kg', 'sum'), rows=('required_kg', 'size'), rolls=('batch_no', 'nunique'))
    k1 = ch.kg.get('1st', 0.0); k2 = ch.kg.get('2nd', 0.0)
    st.caption(f"1st choice (roll at most {C.EDGE_TRIM_MM} mm wider than needed): {k1:,.0f} kg, {int(ch.rolls.get('1st', 0))} rolls · "
               f"2nd choice (slitting leaves a roll ≥ 200 mm in store): {k2:,.0f} kg, {int(ch.rolls.get('2nd', 0))} rolls, "
               f"{rem.trim_kg.sum():,.0f} kg left in store as remnants.")
    c = st.columns(6)
    c[0].metric('Required (all open job layers)', _kg(al.required_kg.sum()), f'{jobs.job_no.nunique():,} jobs', delta_color='off')
    c[1].metric('Covered from stock', _kg(fs.required_kg.sum()),
                f'{fs.required_kg.sum() / al.required_kg.sum():.0%} of required' if al.required_kg.sum() else None, delta_color='off')
    c[2].metric('Kg to issue from stock', _kg(fs.issue_kg.sum()), f'{fs.batch_no.nunique():,} stock rolls', delta_color='off')
    c[3].metric('Trim waste (< 200 mm)', _kg(waste.trim_kg.sum()),
                f'{waste.trim_kg.sum() / fs.issue_kg.sum():.2%} of kg issued' if fs.issue_kg.sum() else None, delta_color='off')
    c[4].metric('Reusable remnants (≥ 200 mm)', _kg(rem.trim_kg.sum()), 'back to stock, not waste', delta_color='off')
    c[5].metric('Not covered by stock', _kg(ns.required_kg.sum()), f'{ns.job_no.nunique():,} job layers', delta_color='off')
    # ---- one wastage % after the allocation, and against history on the same materials
    st.markdown('##### Wastage after stock allocation')
    issued = fs.issue_kg.sum()
    w_kg = waste.trim_kg.sum()
    pct = w_kg / issued if issued else np.nan
    # like-for-like: only materials with history, each weighted by the kg issued from stock
    hm = sm.set_index('material')
    per = fs.groupby('material').agg(issue=('issue_kg', 'sum'))
    per['waste'] = waste.groupby('material').trim_kg.sum().reindex(per.index).fillna(0)
    per['h'] = hm.hist_qty_pct.reindex(per.index)
    per = per[per.h.notna()]
    h_kg = (per.issue * per.h).sum() / per.issue.sum() if per.issue.sum() else np.nan
    a_kg = per.waste.sum() / per.issue.sum() if per.issue.sum() else np.nan
    pp = lambda a, b: '-' if pd.isna(a) or pd.isna(b) else f'{(b - a) * 100:+.2f} pp vs history'
    c = st.columns(2)
    c[0].metric('Wastage %', _p(pct), f'{w_kg:,.1f} kg trim of {issued:,.0f} kg issued', delta_color='off')
    c[1].metric('Wastage %: history → now (same materials)', f'{_p(h_kg)} → {_p(a_kg)}', pp(h_kg, a_kg), delta_color='inverse')
    st.caption('Wastage % = trim narrower than 200 mm ÷ total issued from stock. Leftover pieces of 200 mm or more go back to '
               f'stock and are not waste. "History → now" compares only the {len(per)} materials issued here that have past data.')
    with st.expander('History vs now, per material'):
        pt = per.assign(slit=hm.hist_slit_pct.reindex(per.index), wider=hm.hist_extra_pct.reindex(per.index),
                        now=per.waste / per.issue, share=per.issue / per.issue.sum()).reset_index().sort_values('issue', ascending=False)
        _tbl(pt, {'material': 'Material', 'issue': 'Kg issued today', 'share': 'Share of kg', 'slit': 'History: slitting %',
                  'wider': 'History: issued wider %', 'h': 'History total %', 'now': 'Now %'},
             pct=('share', 'slit', 'wider', 'h', 'now'), kg=('issue',), key='p2_hist_mat')
        st.caption(f'History total weighted by "Share of kg" = {_p(h_kg)}; now = {_p(a_kg)}.')

    view = st.radio('Show', ['Roll by roll (simple)', 'Job-wise (stock roll → job)', 'Per stock roll', 'Per material',
                             'Not covered by stock'],
                    horizontal=True, key='p2_sv')
    if view.startswith('Roll by roll'):
        _roll_view(al, back, fs)
    elif view.startswith('Job-wise'):
        d = al[al.covered == 'From stock'] if st.checkbox('Hide rows not covered by stock', value=False, key='p2_hide_nc') else al
        # what the rest of each slit roll is used for (other lanes -> their jobs, leftover strip)
        lane_jobs = (fs.groupby(['batch_no', 'pattern', 'required_width']).job_no
                       .agg(lambda v: ', '.join(dict.fromkeys(v.astype(str)))).to_dict())

        def rest(r):
            if r.covered != 'From stock':
                return ''
            others = [f"{w:g} mm → job {jb}" for (b_, p_, w), jb in lane_jobs.items()
                      if b_ == r.batch_no and p_ == r.pattern and w != r.required_width]
            if r.lanes_of_job_width and r.lanes_of_job_width > 1:
                others.insert(0, f"{int(r.lanes_of_job_width) - 1} more lane(s) of {r.required_width:g} mm for this width")
            if r.trim_mm and r.trim_mm > 0:
                others.append(f"{r.trim_mm:g} mm " + ('edge trim (waste)' if r.trim_mm < 200 else 'roll back to store'))
            return ' · '.join(others) if others else 'nothing — whole roll used'
        d = d.assign(rest_of_roll=d.apply(rest, axis=1))
        _tbl(d, {'job_no': 'Job', 'fg_name': 'FG item', 'delivery_date': 'Delivery', 'layer_no': 'Layer', 'layer_name': 'Layer name', 'material': 'Material',
                 'batch_no': 'Stock roll (batch)', 'roll_type': 'Roll type', 'roll_width': 'Stock roll width (mm)',
                 'required_width': 'Job needs width (mm)', 'wider_by_mm': 'Roll wider than job (mm)', 'rest_of_roll': 'Rest of this roll goes to', 'action': 'Action',
                 'pattern': 'Slit roll into (mm)', 'lanes_of_job_width': 'Lanes of job width', 'trim_mm': 'Trim per roll (mm)',
                 'choice': 'Choice', 'trim_type': 'Trim is', 'remnant_future': 'Remnant future use (history)', 'width_source': 'Width from',
                 'job_required_kg': 'Job required kg (total)', 'required_kg': 'Required kg from this roll',
                 'issue_kg': 'Kg to issue from this roll', 'trim_kg': 'Trim kg', 'covered': 'Covered'},
             kg=('job_required_kg', 'required_kg', 'issue_kg', 'trim_kg'),
             mm=('roll_width', 'required_width', 'wider_by_mm', 'trim_mm', 'lanes_of_job_width'), date=('delivery_date',),
             height=520, key='p2_alloc_s')
        st.caption('Kg to issue = required kg × stock roll width ÷ width of all lanes cut from it (the job\'s lane plus its share of '
                   'the trim). Example: a 1000 mm roll slit 480 + 480 (trim 40 mm) — a job needing 96 kg of 480 mm gets '
                   '96 × 1000 ÷ 960 = 100 kg issued, of which 4 kg is trim. A job split over several rolls has one row per roll.')
    elif view == 'Per stock roll':
        g = fs.groupby(['material', 'batch_no', 'roll_type', 'roll_width', 'pattern', 'trim_mm', 'trim_type'], dropna=False).agg(
            free_kg=('roll_free_kg', 'first'), jobs=('job_no', lambda v: ', '.join(dict.fromkeys(v.astype(str)))),
            widths=('required_width', lambda v: ', '.join(f'{x:g}' for x in dict.fromkeys(v))),
            required_kg=('required_kg', 'sum'), issue_kg=('issue_kg', 'sum'), trim_kg=('trim_kg', 'sum')).reset_index()
        if len(back):
            bk = back.groupby(['batch_no', 'pattern']).agg(back_kg=('issue_kg', 'sum'),
                                                         back_w=('width', lambda v: ', '.join(f'{x:g}' for x in dict.fromkeys(v))),
                                                         back_future=('future', 'first')).reset_index()
            g = g.merge(bk, on=['batch_no', 'pattern'], how='left')
        g = g.sort_values(['material', 'roll_width', 'batch_no'])
        _tbl(g, {'material': 'Material', 'batch_no': 'Stock roll (batch)', 'roll_type': 'Roll type', 'roll_width': 'Roll width (mm)',
                 'free_kg': 'Roll kg in stock', 'pattern': 'Slit into (mm)', 'widths': 'Job widths (mm)', 'jobs': 'Jobs',
                 'required_kg': 'Required kg', 'issue_kg': 'Kg to issue', 'trim_kg': 'Trim kg', 'trim_type': 'Trim is',
                 'back_w': 'Extra lane back to stock (mm)', 'back_kg': 'Extra lane kg back to stock',
                 'back_future': 'Extra lane future use (history)'},
             kg=('free_kg', 'required_kg', 'issue_kg', 'trim_kg', 'back_kg'), mm=('roll_width', 'trim_mm'), height=520, key='p2_roll_s')
        st.caption('A lane the jobs do not need but that fills the roll (to avoid trim waste) goes back to stock as a roll of that width.')
    elif view == 'Per material':
        _tbl(sm, {'material': 'Material', 'req_widths': 'Job widths (mm)', 'demand_kg': 'Required kg', 'stock_kg': 'Kg to issue',
                  'stock_rolls': 'Stock rolls used', 'stock_width_mm': 'Stock width used (mm)',
                  'waste_kg': 'Trim waste kg', 'waste_mm': 'Trim waste mm', 'remnant_kg': 'Remnant kg', 'remnant_mm': 'Remnant mm',
                  'surplus_kg': 'Extra lanes kg', 'unmet_kg': 'Not covered kg',
                  'pred_qty_pct': 'Waste % (kg)', 'pred_width_pct': 'Waste % (mm)',
                  'hist_qty_pct': 'Historical % (kg)', 'hist_width_total_pct': 'Historical % (mm)'},
             pct=('pred_qty_pct', 'pred_width_pct', 'hist_qty_pct', 'hist_width_total_pct'),
             kg=('demand_kg', 'stock_kg', 'waste_kg', 'remnant_kg', 'surplus_kg', 'unmet_kg'),
             mm=('stock_width_mm', 'waste_mm', 'remnant_mm'), key='p2_mat_s')
    else:
        if ns.empty:
            st.success('Every open job layer is covered by stock.')
        else:
            _tbl(ns, {'job_no': 'Job', 'fg_name': 'FG item', 'delivery_date': 'Delivery', 'layer_no': 'Layer', 'layer_name': 'Layer name', 'material': 'Material',
                      'required_width': 'Job needs width (mm)', 'job_required_kg': 'Job required kg (total)',
                      'required_kg': 'Not covered kg'},
                 kg=('job_required_kg', 'required_kg'), mm=('required_width',), date=('delivery_date',), key='p2_nc_s')
            st.caption('No free stock of this material at this width or wider is left for these. Turn on "Show purchase '
                       'recommendations" above when you want advice on what to buy.')
    return sm, cmp_, al, al


def render(raw, T, R):
    st.subheader('Phase 2 — Purchase planning & wastage reduction')
    st.caption('Fulfil the open jobs from stock first, cut every roll to the width the layer needs, and buy only the jumbo '
               'width that leaves the least unusable trim. Optimiser: Google OR-Tools (linear programming). '
               'Recommendations only — no purchase order is ever placed by this system.')
    base = O.baseline(T, R)
    jraw, sraw, src = _load_source(raw, T)

    # ---------------------------------------------------------------- Section A: history (always shown)
    st.markdown('#### A. Historical baseline (Phase 1) — kg and mm')
    bm = base['by_material']
    hk, hm_ = base['extra_pct'], base['extra_mm_pct']
    st.dataframe(pd.DataFrame([
        {'Measure': 'Slitting scrap (strips & rolls < 200 mm)', 'kg %': base['qty_pct'], 'mm %': base['width_pct'],
         'How': 'kg: scrap kg ÷ kg slit · mm: unusable mm ÷ jumbo mm of each roll, rolls counted by kg'},
        {'Measure': 'Issued wider than the layer needs', 'kg %': hk, 'mm %': hm_,
         'How': 'kg: extra kg ÷ kg issued · mm: extra mm ÷ roll width mm of each roll, rolls counted by kg'},
        {'Measure': 'Total film lost', 'kg %': base['qty_pct'] + hk, 'mm %': base['width_pct'] + hm_,
         'How': 'slitting + issued wider'},
        {'Measure': 'Reusable remnants made (≥ 200 mm, not waste)', 'kg %': base['reusable_pct'], 'mm %': base['reusable_mm_pct'],
         'How': 'kg: reusable kg ÷ kg slit · mm: reusable mm ÷ jumbo mm of each roll, rolls counted by kg'},
    ]).assign(**{'kg %': lambda d: d['kg %'] * 100, 'mm %': lambda d: d['mm %'] * 100}),
        hide_index=True, width='stretch', key='p2_hist',
        column_config={'kg %': st.column_config.NumberColumn('By weight (kg %)', format='%.2f%%'),
                       'mm %': st.column_config.NumberColumn('By width (mm %)', format='%.2f%%')})
    st.caption('mm % = unusable (or extra) mm ÷ roll width mm of each roll, each roll counted by the kg of film run from it. On one '
               'roll a 5% width loss is a 5% kg loss, so the kg % and mm % agree; small differences come only from rounding in the ERP data.')
    with st.expander('Highest-waste materials and best historical cutting combinations'):
        b2 = bm.assign(total=bm.qty_pct.fillna(0) + bm.hist_extra_pct.fillna(0),
                       total_mm=bm.width_pct.fillna(0) + bm.hist_extra_mm_pct.fillna(0)).sort_values('total', ascending=False)
        _tbl(b2.head(15), {'material': 'Material', 'orders': 'Slitting orders', 'in_kg': 'Kg slit', 'W_mm': 'Jumbo mm slit',
                           'qty_pct': 'Slitting scrap % (kg)', 'width_pct': 'Slitting scrap % (mm)',
                           'hist_extra_pct': 'Issued wider % (kg)', 'hist_extra_mm_pct': 'Issued wider % (mm)',
                           'total': 'Total % (kg)', 'total_mm': 'Total % (mm)', 'jumbo_widths': 'Jumbo widths (mm)'},
             pct=('qty_pct', 'width_pct', 'hist_extra_pct', 'hist_extra_mm_pct', 'total', 'total_mm'), kg=('in_kg',), mm=('W_mm',), key='p2_hm')
        cb = base['combos']
        if len(cb) and 'scrap_pct' in cb:
            oc = 'orders' if 'orders' in cb else cb.columns[2]
            best = cb[cb[oc] >= 3].sort_values(['scrap_pct', oc], ascending=[True, False]).head(15)
            st.caption('Best combinations (used in 3+ slitting orders, lowest scrap):')
            st.dataframe(best, hide_index=True, width='stretch', key='p2_combo')

    if jraw is None:
        return
    jobs, ji = inputs.prepare_jobs(jraw)
    stock, si = inputs.prepare_stock(sraw)
    _audit_once('data_loaded', {'source': src, 'job_rows': len(jraw), 'jobs_used': len(jobs), 'stock_rows': len(sraw), 'stock_used': len(stock)})
    with st.expander(f'Data check — {len(jobs):,} of {len(jraw):,} job rows and {len(stock):,} of {len(sraw):,} stock rows usable'):
        st.caption('Rows left out are listed with the reason. Nothing is filled in or guessed.')
        cc = st.columns(2)
        with cc[0]:
            _tbl(ji.groupby('problem').size().rename('rows').reset_index() if len(ji) else ji, {'problem': 'Job problem', 'rows': 'Rows'}, key='p2_ji')
        with cc[1]:
            _tbl(si.groupby('problem').size().rename('rows').reset_index() if len(si) else si, {'problem': 'Stock problem', 'rows': 'Rows'}, key='p2_si')
    if jobs.empty:
        st.error('No usable open-job rows — see the data check above.')
        return

    with st.expander('Optimiser settings (management)'):
        cc = st.columns(5)
        w = {k: cc[i].number_input(lab, value=float(C.DEFAULT_WEIGHTS[k]), min_value=0.0, step=0.1, key=f'p2_w_{k}')
             for i, (k, lab) in enumerate([('unmet', 'Unmet demand'), ('waste', 'Unusable trim'), ('purchase', 'New purchase'),
                                           ('remnant', 'Reusable remnant'), ('surplus', 'Surplus lanes')])}
        cc = st.columns(2)
        sw = cc[0].text_input('Supplier widths (mm, comma separated; blank = test all likely widths)',
                              ','.join(map(str, C.SUPPLIER_WIDTHS)), key='p2_sw')
        lanes = cc[1].number_input('Max lanes per roll (knives)', 1, 20, C.MAX_LANES, key='p2_lanes')
        st.caption('Cost per kg in the optimiser. The defaults follow the priorities: fulfil jobs ≫ avoid unusable trim > '
                   'buy less > avoid unused remnants > avoid surplus rolls.')
    supplier = tuple(int(x) for x in sw.replace(';', ',').split(',') if x.strip().isdigit())
    show_buy = st.toggle('Show purchase recommendations', value=False, key='p2_buy_on',
                         help='Off: only the stock on hand is distributed over the open jobs (no purchase advice).')
    cc = st.columns([2, 1])
    no_waste = cc[0].toggle('Issue rolls close to the required width (no strip under 200 mm)', value=True, key='p2_nowaste',
                            help='On — 1st choice: a roll (or a slit lane) at most the limit on the right wider than the job needs; '
                                 'the small edge trim is the only waste. 2nd choice, only when no 1st-choice roll is left: a roll whose '
                                 'slitting leaves a reusable roll of 200 mm or more in store. Never: a cut that leaves 16-199 mm. '
                                 'Off: any roll may be used, the optimiser only keeps trim small.')
    one_cut = st.toggle('One knife setting per roll (each roll cut one way across its width)', value=True, key='p2_onecut',
                        help='On: every stock roll is slit with a single set of widths across its full width, e.g. 1000 mm → '
                             '335 + 255 + 203 + 203. If a job needs only part of the roll, the rest of the roll stays in store at its '
                             'full width. Off: the knives may be moved part-way along a roll to serve more jobs.')
    edge = cc[1].number_input('Max wider than required (mm)', 0, 50, C.EDGE_TRIM_MM or 15, 1, key='p2_edge2', disabled=not no_waste,
                              help='Past year: 80% of the kg issued to jobs was 0-15 mm wider than required.')
    with st.spinner('Optimising …'):
        res = _optimise(jobs, stock, tuple(sorted(w.items())), supplier, int(lanes), base,
                        str(R['H']['sc_in_kg']) + _code_version(), buy=show_buy,
                        edge_trim=int(edge) if no_waste else None, one_cut=one_cut)
    _audit_once('optimiser_run', {'source': src, 'materials': len(res), 'weights': w, 'supplier_widths': supplier})

    # ---------------------------------------------------------------- Section B: current position
    st.markdown('#### B. Current position — kg and mm')
    so = {m: r['stock_only'] for m, r in res.items() if r['stock_only'] is not None}
    short = sum(r['unmet_kg'] for r in so.values())
    jst, bst = stock[stock.roll_type == 'Jumbo'], stock[stock.roll_type == 'Baby']
    rw = jobs.req_w.dropna()
    sw_rows = [{'material': m, 'required_width': w_, 'short_kg': k} for m, r in so.items() for w_, k in r['unmet_by_w'].items() if k > 0.05]
    short_lanes = len(sw_rows)
    c = st.columns(6)
    c[0].metric('Open job layers', f'{len(jobs):,}', f"{jobs.job_no.nunique():,} jobs", delta_color='off')
    c[1].metric('Film required', _kg(jobs.required_kg.sum()), f'widths {rw.min():,.0f}–{rw.max():,.0f} mm · {rw.nunique()} sizes', delta_color='off')
    c[2].metric('Jumbo stock (free)', _kg(jst.free_kg.sum()), f'{len(jst):,} rolls · {jst.width.sum():,.0f} mm total width', delta_color='off')
    c[3].metric('Baby-roll stock (free)', _kg(bst.free_kg.sum()), f'{len(bst):,} rolls · {bst.width.sum():,.0f} mm total width', delta_color='off')
    c[4].metric('Reserved (left out)', _kg(pd.to_numeric(sraw.get('reserved_kg', pd.Series(dtype=float)), errors='coerce').sum()),
                '0 mm', delta_color='off')
    c[5].metric('Net shortage after stock', _kg(short), f'{short_lanes} width sizes short', delta_color='off',
                help='Demand the free stock cannot cover, even with the best cutting.')
    if sw_rows:
        with st.expander('Shortage by material and required width (kg and mm)'):
            _tbl(pd.DataFrame(sw_rows).sort_values(['material', 'required_width']),
                 {'material': 'Material', 'required_width': 'Required width (mm)', 'short_kg': 'Short (kg)'},
                 kg=('short_kg',), mm=('required_width',), key='p2_short')

    if show_buy:
        scen = st.radio('Scenario', list(SCEN), format_func=SCEN.get, horizontal=True, key='p2_scen')
        summ = {k: O.scenario_summary(res, k, base) for k in SCEN}
        sm, cmp_ = summ[scen], O.compare(summ[scen])

        # ---------------------------------------------------------------- Section C: the headline
        st.markdown('#### C. Wastage reduction — kg and mm (same materials, same quantities)')
        if cmp_.get('comparable_kg'):
            def mm_(v):
                return '-' if v is None or pd.isna(v) else f'{v:,.0f} mm'
            for unit, h, p_, hq, pq, pp, rel, hu, pu, note in [
                ('By weight (kg)', 'hist_pct', 'pred_pct', _kg(cmp_['hist_kg']), _kg(cmp_['pred_kg']), cmp_['pp_reduction'],
                 cmp_['rel_reduction'], cmp_['hist_util'], cmp_['pred_util'], f"on {_kg(cmp_['comparable_kg'])}"),
                ('By width (mm)', 'hist_width_pct', 'pred_width_pct', mm_(cmp_.get('hist_mm')), mm_(cmp_.get('pred_mm')),
                 cmp_.get('pp_reduction_mm'), cmp_.get('rel_reduction_mm'), cmp_.get('hist_util_mm'), cmp_.get('pred_util_mm'),
                 f"on {mm_(cmp_.get('comparable_mm'))} of roll width")]:
                st.markdown(f'**{unit}** — {note}')
                c = st.columns(5)
                c[0].metric('Historical film loss', _p(cmp_.get(h)), hq, delta_color='off')
                c[1].metric('Predicted with this plan', _p(cmp_.get(p_)), pq, delta_color='off')
                c[2].metric('Reduction (percentage points)', '-' if pp is None or pd.isna(pp) else f'{pp * 100:.2f} pp')
                c[3].metric('Relative reduction', _p(rel))
                c[4].metric('Utilisation', _p(pu), '-' if pu is None or pd.isna(pu) else f'{(pu - hu) * 100:+.2f} pp vs history')
            st.caption(f"{cmp_['materials_compared']} materials compared by kg and {cmp_.get('materials_compared_mm', 0)} by mm. Historical = each "
                       "material's own slitting scrap % + issued-wider %, applied to the kg (or roll mm) this plan cuts, so a different product "
                       "mix cannot fake an improvement. Predicted = unusable trim (< 200 mm) in the plan; every lane is cut to the exact required width. "
                       'mm totals = number of rolls × width; for new rolls the count comes from the typical roll weight (see "Roll weight from"). '
                       + (f"{cmp_['materials_no_history']} material(s) without history are left out. " if cmp_['materials_no_history'] else ''))
        else:
            st.info('No material in this plan has history to compare against.')
        ss = pd.DataFrame([{'Scenario': SCEN[k], **{kk: v for kk, v in O.compare(summ[k]).items()
                                                     if kk in ('pred_pct', 'pred_kg', 'hist_pct', 'pred_width_pct', 'pred_mm', 'hist_width_pct')},
                            'buy_kg': summ[k].buy_kg.sum(), 'buy_whole': summ[k].buy_kg_whole_rolls.sum(min_count=1),
                            'buy_rolls': summ[k].buy_rolls.sum(min_count=1), 'buy_mm': summ[k].buy_width_mm.sum(min_count=1),
                            'stock_kg': summ[k].stock_kg.sum(), 'stock_mm': summ[k].stock_width_mm.sum(min_count=1),
                            'rem_kg': summ[k].remnant_kg.sum(), 'rem_mm': summ[k].remnant_mm.sum(min_count=1),
                            'surplus_kg': summ[k].surplus_kg.sum()} for k in SCEN])
        _tbl(ss, {'Scenario': 'Scenario', 'hist_pct': 'Historical % (kg)', 'pred_pct': 'Predicted % (kg)', 'pred_kg': 'Predicted waste kg',
                  'hist_width_pct': 'Historical % (mm)', 'pred_width_pct': 'Predicted % (mm)', 'pred_mm': 'Predicted waste mm',
                  'buy_rolls': 'Rolls to buy/make', 'buy_kg': 'Buy kg', 'buy_whole': 'Buy kg (whole rolls)', 'buy_mm': 'Buy width mm',
                  'stock_kg': 'Stock used kg', 'stock_mm': 'Stock used mm', 'rem_kg': 'Remnant kg', 'rem_mm': 'Remnant mm',
                  'surplus_kg': 'Surplus lanes kg'},
             pct=('hist_pct', 'pred_pct', 'hist_width_pct', 'pred_width_pct'),
             kg=('pred_kg', 'buy_kg', 'buy_whole', 'stock_kg', 'rem_kg', 'surplus_kg'), mm=('pred_mm', 'buy_mm', 'stock_mm', 'rem_mm', 'buy_rolls'),
             key='p2_scen_t')
        st.caption('Cost is not shown: no reliable price data is available. Scenario C is recommended — it minimises the management-weighted '
                   'total (unusable trim, purchase, unused remnants, surplus) while covering every job.')

        # ---------------------------------------------------------------- Section D: purchase
        st.markdown('#### D. Purchase recommendations — kg and mm')
        buy = sm[sm.buy_width.astype(str) != 'No purchase']
        if buy.empty:
            st.success('No purchase needed: the free stock covers every open job.')
        else:
            b = buy.copy()
            b['reason'] = [f"Stock short by {r.buy_kg:,.0f} kg; {r.buy_width} mm gives {r.pred_qty_pct:.2%} (kg) / "
                           + ('-' if pd.isna(r.pred_width_pct) else f'{r.pred_width_pct:.2%}') + ' (mm) predicted unusable trim'
                           + (f" vs {r.hist_qty_pct:.2%} (kg) historical" if pd.notna(r.hist_qty_pct) else '') for r in b.itertuples()]
            _tbl(b, {'material': 'Material', 'supply': 'Buy or make', 'buy_width': 'Jumbo width (mm)', 'buy_rolls': 'Rolls',
                     'buy_width_mm': 'Total width (mm)', 'buy_kg': 'Kg needed', 'buy_kg_whole_rolls': 'Kg in whole rolls',
                     'req_widths': 'Cut to widths (mm)', 'waste_kg': 'Unusable kg', 'waste_mm': 'Unusable mm',
                     'remnant_kg': 'Remnant kg', 'remnant_mm': 'Remnant mm',
                     'pred_qty_pct': 'Predicted waste % (kg)', 'pred_width_pct': 'Predicted waste % (mm)',
                     'hist_qty_pct': 'Historical % (kg)', 'hist_width_total_pct': 'Historical % (mm)',
                     'roll_weight_from': 'Roll weight from', 'reason': 'Reason', 'note': 'Note'},
                 pct=('pred_qty_pct', 'pred_width_pct', 'hist_qty_pct', 'hist_width_total_pct'),
                 kg=('buy_kg', 'buy_kg_whole_rolls', 'waste_kg', 'remnant_kg'), mm=('buy_width_mm', 'waste_mm', 'remnant_mm'), key='p2_buy')
            st.caption('Widths are ' + ('from the supplier list. ' if supplier else 'theoretical and need supplier confirmation '
                       '(tested: widths bought before + widths the job widths fill exactly). ') +
                       'Rolls = kg needed ÷ typical roll weight (kg per mm of width × width): from GRN history, from rolls made in-house, '
                       'or estimated as GSM × typical jumbo length when the film has no history. Total width = rolls × width. '
                       'The extra kg of the last roll goes to stock, not waste. Unusable / remnant mm = trim mm × rolls cut with that pattern.')
            mat = st.selectbox('Compare every tested width for one material', buy.material.tolist(), key='p2_cmat')
            _tbl(res[mat]['candidates'].sort_values('objective'),
                 {'width': 'Width (mm)', 'rolls': 'Rolls', 'buy_width_mm': 'Bought width (mm)', 'buy_kg': 'Buy kg',
                  'stock_kg': 'Stock used kg', 'width_mm': 'All rolls width (mm)', 'used_mm': 'Usable width (mm)',
                  'waste_kg': 'Unusable kg', 'waste_mm': 'Unusable mm', 'remnant_kg': 'Remnant kg', 'remnant_mm': 'Remnant mm',
                  'surplus_kg': 'Surplus kg', 'qty_waste_pct': 'Waste % (kg)', 'width_waste_pct': 'Waste % (mm)',
                  'hist_qty_pct_this_width': 'History at this width (kg)', 'hist_width_pct_this_width': 'History at this width (mm)',
                  'hist_orders_this_width': 'Past orders at this width'},
                 pct=('qty_waste_pct', 'width_waste_pct', 'hist_qty_pct_this_width', 'hist_width_pct_this_width'),
                 kg=('buy_kg', 'stock_kg', 'waste_kg', 'remnant_kg', 'surplus_kg'),
                 mm=('buy_width_mm', 'width_mm', 'used_mm', 'waste_mm', 'remnant_mm'), height=300, key='p2_cand')

        adv = sm[sm.get('advice', pd.Series('', index=sm.index)).astype(str).str.len() > 0]
        if len(adv):
            st.markdown('###### Advice — stock covers these jobs, but badly')
            st.caption('No purchase is recommended for these (stock first). Shown so you can decide whether that stock is better kept for other jobs.')
            _tbl(adv, {'material': 'Material', 'advice': 'Advice', 'waste_kg': 'Unusable kg (stock plan)', 'waste_mm': 'Unusable mm (stock plan)'},
                 kg=('waste_kg',), mm=('waste_mm',), key='p2_adv')

        # ---------------------------------------------------------------- Section E: cutting plan
        st.markdown('#### E. Optimised cutting plan — kg and mm')
        cut, alloc, bat = O.cutting_plan(res, scen, jobs)
        v = st.radio('Show', ['Per material', 'Job-wise allocation', 'Rolls to slit', 'Stock batches used'], horizontal=True, key='p2_cv')
        if v == 'Per material':
            _tbl(sm, {'material': 'Material', 'req_widths': 'Required widths (mm)', 'demand_kg': 'Required kg',
                      'stock_rolls': 'Stock rolls used', 'stock_width_mm': 'Stock width used (mm)', 'stock_kg': 'From stock kg',
                      'buy_rolls': 'New rolls', 'buy_width_mm': 'New roll width (mm)', 'buy_kg': 'Bought kg',
                      'waste_kg': 'Unusable kg', 'waste_mm': 'Unusable mm', 'remnant_kg': 'Remnant kg', 'remnant_mm': 'Remnant mm',
                      'surplus_kg': 'Surplus lanes kg', 'unmet_kg': 'Not covered kg',
                      'pred_qty_pct': 'Predicted % (kg)', 'pred_width_pct': 'Predicted % (mm)',
                      'hist_qty_pct': 'Hist. total % (kg)', 'hist_width_total_pct': 'Hist. total % (mm)',
                      'hist_slit_pct': 'Hist. slitting % (kg)', 'hist_slit_width_pct': 'Hist. slitting % (mm)',
                      'hist_extra_pct': 'Hist. issued-wider % (kg)', 'hist_extra_mm_pct': 'Hist. issued-wider % (mm)'},
                 pct=('pred_qty_pct', 'pred_width_pct', 'hist_qty_pct', 'hist_width_total_pct', 'hist_slit_pct', 'hist_slit_width_pct',
                      'hist_extra_pct', 'hist_extra_mm_pct'),
                 kg=('demand_kg', 'stock_kg', 'buy_kg', 'waste_kg', 'remnant_kg', 'surplus_kg', 'unmet_kg'),
                 mm=('stock_width_mm', 'buy_width_mm', 'waste_mm', 'remnant_mm'), key='p2_pm')
            st.caption('Stock rolls are counted as roll equivalents: a batch used for half its kg counts as half a roll.')
        elif v == 'Job-wise allocation':
            st.caption('Stock goes to the earliest delivery first; the rest comes from the purchase. Every lane is cut to the required '
                       'width, so issued width = required width and extra = 0 mm.')
            _tbl(alloc, {'job_no': 'Job', 'fg_name': 'FG item', 'delivery_date': 'Delivery', 'layer_no': 'Layer', 'layer_name': 'Layer name', 'material': 'Material',
                         'required_width': 'Required width (mm)', 'issued_width': 'Issued width (mm)', 'extra_mm': 'Extra (mm)',
                         'width_source': 'Width from', 'required_kg': 'Required kg',
                         'from_stock_kg': 'From stock kg', 'from_purchase_kg': 'From purchase kg', 'unmet_kg': 'Not covered kg'},
                 kg=('required_kg', 'from_stock_kg', 'from_purchase_kg', 'unmet_kg'), mm=('required_width', 'issued_width', 'extra_mm'),
                 date=('delivery_date',), key='p2_alloc')
        elif v == 'Rolls to slit':
            st.caption('Each lane runs the full roll length (a 1000 mm × 4000 m roll slit 500 + 500 gives two 4000 m rolls). '
                       'Length = kg ÷ (GSM × width); blank where the GSM of the film is unknown. mm totals = rolls × mm per roll.')
            _tbl(cut, {'material': 'Material', 'roll': 'Roll', 'source': 'Source', 'roll_width': 'Width (mm)', 'pattern': 'Cut into (mm)',
                       'lanes': 'Lanes', 'used_per_roll_mm': 'Usable mm per roll', 'trim_mm': 'Trim mm per roll', 'rolls': 'Rolls',
                       'width_mm': 'Total width (mm)', 'used_mm': 'Usable (mm)', 'waste_mm': 'Unusable (mm)', 'remnant_mm': 'Remnant (mm)',
                       'kg_slit': 'Kg to slit', 'used_kg': 'Usable kg', 'waste_kg': 'Unusable kg', 'remnant_kg': 'Remnant kg',
                       'length_m': 'Length (m)'},
                 kg=('kg_slit', 'used_kg', 'waste_kg', 'remnant_kg'),
                 mm=('roll_width', 'used_per_roll_mm', 'trim_mm', 'width_mm', 'used_mm', 'waste_mm', 'remnant_mm', 'length_m'), key='p2_cut')
        else:
            st.caption('Every batch is given out once; allocated kg never exceeds its free kg. Roll share = allocated kg ÷ free kg.')
            _tbl(bat, {'material': 'Material', 'batch_no': 'Batch', 'roll_type': 'Type', 'width': 'Width (mm)', 'free_kg': 'Free kg',
                       'allocated_kg': 'Allocated kg', 'roll_share': 'Roll share', 'slit_as': 'Slit as (mm)', 'trim_mm': 'Trim mm',
                       'waste_mm': 'Unusable mm', 'waste_kg': 'Unusable kg', 'remnant_mm': 'Remnant mm', 'remnant_kg': 'Remnant kg'},
                 kg=('free_kg', 'allocated_kg', 'waste_kg', 'remnant_kg'), mm=('width', 'trim_mm', 'waste_mm', 'remnant_mm'), key='p2_bat')
    else:
        scen = 'S'
        sm, cmp_, cut, alloc = _stock_section(res, jobs, base)

    # ---------------------------------------------------------------- approval
    st.markdown('#### Save for management approval')
    cc = st.columns([2, 1])
    who = cc[0].text_input('Your name', key='p2_who')
    if cc[1].button('Save this plan', key='p2_save', disabled=not who):
        pid = store.save_plan({'scenario': SCEN.get(scen, 'Stock only (no purchase)'), 'source': src, 'weights': w, 'supplier_widths': list(supplier),
                               'comparison': cmp_, 'summary': sm.to_dict('records'), 'cutting': cut.to_dict('records'),
                               'allocation': alloc.to_dict('records')}, who)
        st.success(f'Saved as plan {pid} — awaiting approval. No purchase order has been placed.')
    pl = store.plans()
    if pl:
        pt = pd.DataFrame([{k: p.get(k) for k in ('plan_id', 'created_at', 'created_by', 'scenario', 'source', 'status', 'status_by')} for p in pl])
        st.dataframe(pt, hide_index=True, width='stretch', key='p2_plans')
        cc = st.columns([2, 2, 1, 1])
        pick = cc[0].selectbox('Plan', pt.plan_id, key='p2_pp')
        appr = cc[1].text_input('Approver name', key='p2_appr')
        if cc[2].button('Approve', disabled=not appr, key='p2_ok'):
            store.set_plan_status(pick, 'Approved', appr); st.rerun()
        if cc[3].button('Reject', disabled=not appr, key='p2_no'):
            store.set_plan_status(pick, 'Rejected', appr); st.rerun()

        # ------------------------------------------------------------ feedback
        st.markdown('#### Actual vs predicted')
        ap = [p for p in pl if p.get('status') == 'Approved']
        if not ap:
            st.caption('Approve a plan; after it has been used, load the new ERP export in the sidebar and compare here.')
        else:
            fp = st.selectbox('Approved plan', [p['plan_id'] for p in ap], key='p2_fp')
            plan = next(p for p in ap if p['plan_id'] == fp)
            fb = feedback.compare_plan(plan, T, R)
            st.caption(f"Actual = slitting orders and FG issues dated on or after {plan['created_at'][:10]} in the loaded export, "
                       'for the plan materials. Predictions are read from the saved plan and are never changed.')
            _tbl(fb, {'material': 'Material', 'buy_width': 'Planned width (mm)',
                      'pred_qty_pct': 'Predicted % (kg)', 'actual_pct': 'Actual % (kg)', 'error_pp': 'Error kg (actual − predicted)',
                      'pred_width_pct': 'Predicted % (mm)', 'actual_width_pct': 'Actual % (mm)', 'error_mm_pp': 'Error mm (actual − predicted)',
                      'hist_qty_pct': 'Historical % (kg)', 'hist_width_total_pct': 'Historical % (mm)',
                      'slit_kg': 'Kg slit since', 'slit_mm': 'Jumbo mm slit since', 'scrap_kg': 'Scrap kg', 'scrap_mm': 'Scrap mm',
                      'slit_orders': 'Slitting orders since', 'issue_lines': 'Issue lines since', 'verdict': 'Result'},
                 pct=('pred_qty_pct', 'actual_pct', 'error_pp', 'pred_width_pct', 'actual_width_pct', 'error_mm_pp', 'hist_qty_pct',
                      'hist_width_total_pct'), kg=('slit_kg', 'scrap_kg'), mm=('slit_mm', 'scrap_mm'), key='p2_fb')
            if st.button('Record this comparison', key='p2_fbsave'):
                store.save_feedback({'plan_id': fp, 'rows': fb.to_dict('records')})
                st.success('Recorded (appended to phase2_data/feedback.jsonl).')
            past = store.feedback()
            if past:
                f = pd.DataFrame([r for x in past for r in x['rows']])
                f = f[f.actual_pct.notna()]
                if len(f):
                    bias = f.groupby('material').error_pp.mean().rename('avg_error').reset_index()
                    st.caption('Average prediction error per material over all recorded comparisons — read predictions for these '
                               'materials as "predicted + this error":')
                    _tbl(bias, {'material': 'Material', 'avg_error': 'Avg error (pp)'}, pct=('avg_error',), key='p2_bias')

    with st.expander('Audit log (last 200 events)'):
        lg = store.audit_log()[-200:][::-1]
        st.dataframe(pd.DataFrame(lg), hide_index=True, width='stretch', key='p2_audit') if lg else st.caption('Empty.')
