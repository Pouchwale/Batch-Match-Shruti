"""BATCH-MATCH — web API (FastAPI) + the React page (frontend/dist).

Run:  .venv\\Scripts\\python -m uvicorn server.main:app --port 8600     (or double-click start.bat)
"""
import json
import re
import tempfile
import time
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from wastage import engine
from phase2 import sap, store

from . import auth, core, datastore, edits, p2, settings

app = FastAPI(title='BATCH-MATCH', docs_url='/api/docs', openapi_url='/api/openapi.json')


@app.on_event('startup')
def _startup():
    core.start_load()
    core.start_watch()
    sap.refresh()                 # live SAP export (open jobs' B2B / Inside B2B), re-read whenever it changes
    sap.watch(core.WATCH_SECONDS)


# ------------------------------------------------------------------ table registry
# key -> (function(params) -> DataFrame or datastore.Sql, [(source column, label, format)])
# formats: text kg kg2 mm int pct date
# A datastore.Sql table is read page by page from the file's index (only the rows on screen); a DataFrame is paged here.
def _R(name):
    return lambda q: datastore.Sql(name)


SC_COLS = [('orders', 'Orders', 'int'), ('orders_with_scrap', 'Orders with waste', 'int'), ('in_kg', 'Input kg', 'kg'),
           ('scrap_kg', 'Waste kg (rolls <200 mm)', 'kg'), ('scrap_pct', 'Wastage %', 'pct')]
LY_COLS = [('lines', 'Roll issues', 'int'), ('orders', 'FG orders', 'int'), ('issued_kg', 'Issued kg', 'kg'),
           ('required_kg', 'Required kg', 'kg'), ('extra_kg', 'Extra kg', 'kg'), ('extra_pct', 'Extra %', 'pct'),
           ('exact_lines', 'Exact width issues', 'int'), ('narrow_lines', 'Narrower than rule', 'int'),
           ('avg_extra_mm', 'Avg extra (mm)', 'mm1')]


def _lines(q):
    m = q.get('matched') or 'All'
    return datastore.Sql('fgi', None if m == 'All' else {'inferred_layer': m}, default_sort=('extra_kg', True))


def _ideal(name):
    return lambda q: datastore.Sql(name, {'in_materials': q.get('material')})


def _p2(name):
    def fn(q):
        out = p2.S['out']
        if out is None:
            raise HTTPException(409, 'Run the stock allocation first.')
        d = out.get(name)
        if name == 'al':
            if q.get('only') == 'covered':
                d = d[d.covered == 'From stock']
            elif q.get('only') == 'not_covered':
                d = d[d.covered != 'From stock']
        return d if d is not None else pd.DataFrame()
    return fn


def _per_roll(q):
    out = p2.S['out']
    if out is None:
        raise HTTPException(409, 'Run the stock allocation first.')
    al, back = out['al'], out['back']
    fs = al[al.covered == 'From stock'] if len(al) else al
    if fs.empty:
        return fs
    g = fs.groupby(['material', 'batch_no', 'roll_type', 'roll_width', 'pattern', 'trim_mm', 'trim_type'], dropna=False).agg(
        free_kg=('roll_free_kg', 'first'), jobs=('job_no', lambda v: ', '.join(dict.fromkeys(v.astype(str)))),
        widths=('required_width', lambda v: ', '.join(f'{x:g}' for x in dict.fromkeys(v))),
        required_kg=('required_kg', 'sum'), issue_kg=('issue_kg', 'sum'), trim_kg=('trim_kg', 'sum')).reset_index()
    if len(back):
        bk = back.groupby(['batch_no', 'pattern']).agg(back_kg=('issue_kg', 'sum'),
                                                     back_w=('width', lambda v: ', '.join(f'{x:g}' for x in dict.fromkeys(v))),
                                                     back_future=('future', 'first')).reset_index()
        g = g.merge(bk, on=['batch_no', 'pattern'], how='left')
    return g.sort_values(['material', 'roll_width', 'batch_no'])


def _hist_materials(q):
    bm = core.need_p1()[3]['by_material']
    return bm.assign(total=bm.qty_pct.fillna(0) + bm.hist_extra_pct.fillna(0),
                     total_mm=bm.width_pct.fillna(0) + bm.hist_extra_mm_pct.fillna(0)).sort_values('total', ascending=False)


def _sap_open(q):
    d = p2.open_widths()
    if d is None:
        raise HTTPException(409, sap.status()['message'] or 'The SAP file is still being read.')
    st = q.get('status') or 'All'
    if st != 'All':
        d = d[d.status == st]
    if q.get('need') == 'missing':
        d = d[~d.inside_src.str.startswith('SAP (this')]
    if q.get('recent') == '1':
        d = d[(d.in_planner == 'Yes') | (d.po_date >= pd.Timestamp.now() - pd.Timedelta(days=90))]
    return d


TABLES = {
    # ---------------- Phase 1: slitting
    's1_material': (_R('sc_mat'), [
        ('in_materials', 'Material', 'text'), ('orders', 'Orders', 'int'), ('orders_with_scrap', 'Orders with waste', 'int'),
        ('jumbos', 'Jumbos slit', 'int'), ('jumbo_widths', 'Jumbo widths used (mm)', 'text'), ('avg_jumbo_mm', 'Avg jumbo width (mm)', 'mm'),
        ('waste_mm', 'Rolls <200 mm per jumbo (mm)', 'mm1'), ('waste_pct_w', 'Waste % of width', 'pct'),
        ('in_kg', 'Input kg', 'kg'), ('scrap_kg', 'Waste kg', 'kg'), ('scrap_pct', 'Wastage %', 'pct')]),
    's1_combo': (_R('sc_combo'), [
        ('W', 'Jumbo width (mm)', 'mm'), ('combo', 'Combination per jumbo', 'text'), ('materials', 'Material', 'text'),
        ('waste_mm', 'Rolls <200 mm per jumbo (mm)', 'mm1'), ('waste_pct_w', 'Waste % of width', 'pct'), ('orders', 'Orders', 'int'),
        ('in_kg', 'Input kg', 'kg'), ('scrap_kg', 'Waste kg', 'kg')]),
    's1_orders': (_R('sc_orders'), [
        ('conv_po', 'Slitting order', 'text'), ('po_date', 'Date', 'date'), ('in_batches', 'Jumbo batch(es)', 'text'),
        ('in_materials', 'Material', 'text'), ('W', 'Jumbo width (mm)', 'mm'), ('out_widths', 'Baby-roll widths', 'text'),
        ('pattern', 'Cut plan per jumbo', 'text'), ('sets', 'Sets', 'int'),
        ('certainty', 'Cut plan', 'text'), ('in_kg', 'Input kg', 'kg'), ('out_kg', 'Baby rolls made kg', 'kg'),
        ('lt200_lane_mm', 'Rolls <200 mm (mm)', 'mm'), ('scrap_kg', 'Waste kg (rolls <200 mm)', 'kg'), ('scrap_pct', 'Wastage %', 'pct')]),
    's1_cert': (_R('sc_cert'), [('certainty', 'Cut plan', 'text')] + SC_COLS),
    # ---------------- Phase 1: layer width
    's2_layer': (_R('ly_layer'), [('inferred_layer', 'Layer', 'text')] + LY_COLS),
    's2_material': (_R('ly_mat'), [('item_name', 'Material', 'text')] + LY_COLS),
    's2_fg': (_R('ly_po_mat'), [
        ('po_no', 'PO number', 'text'), ('po_date', 'PO date', 'date'), ('fg_code_po', 'FG code', 'text'), ('fg_name_po', 'FG item', 'text'),
        ('layer_label', 'Layer', 'text'), ('material', 'Material', 'text'), ('lines', 'Roll issues', 'int'),
        ('req_width', 'Required width (mm)', 'text'), ('iss_width', 'Issued width (mm)', 'text'), ('issued_kg', 'Issued kg', 'kg2'),
        ('required_kg', 'Required kg', 'kg2'), ('extra_mm', 'Extra mm', 'mm'), ('extra_mm_pct', 'Extra %', 'pct'),
        ('exact_lines', 'Exact width issues', 'int'), ('narrow_lines', 'Narrower than rule', 'int'), ('avg_extra_mm', 'Avg extra (mm)', 'mm1')]),
    's2_lines': (_lines, [
        ('Production Order No', 'FG order', 'text'), ('po_date', 'Date', 'date'), ('fg_name_po', 'FG item', 'text'), ('Batch No', 'Roll batch', 'text'),
        ('item_name', 'Material', 'text'), ('layers', 'Layers', 'int'), ('b2b', 'B2B (mm)', 'mm'), ('inside_b2b', 'Inside B2B (mm)', 'mm'),
        ('calc_L1', 'Printing L1 (mm)', 'mm'), ('calc_L2', 'Barrier/Sealant (mm)', 'mm'), ('Batch Item Code', 'Item code', 'text'),
        ('layer_label', 'Layer (from Structure)', 'text'), ('structure', 'Structure', 'text'), ('inferred_layer', 'Matched layer', 'text'),
        ('width', 'Issued width (mm)', 'mm'), ('required_width', 'Required width (mm)', 'mm'), ('extra_width_mm', 'Extra (mm)', 'mm'),
        ('issued_kg', 'Issued kg', 'kg'), ('extra_kg', 'Extra kg', 'kg')]),
    # ---------------- Phase 1: ideal sizes
    'id_by_mat': (_R('id_by_mat'), [
        ('in_materials', 'Material', 'text'), ('ideal_jumbo', 'Ideal jumbo widths (mm)', 'text'), ('ideal_baby', 'Ideal baby-roll widths (mm)', 'text'),
        ('best_plans', 'Best zero-waste cut plans', 'text'), ('orders', 'Slitting orders', 'int'), ('in_kg', 'Jumbo input kg', 'kg'),
        ('scrap_pct', 'Wastage %', 'pct'), ('jumbo_used', 'All jumbo widths used (mm)', 'text')]),
    'id_jumbo': (_ideal('id_jumbo_mat'), [
        ('W', 'Jumbo width (mm)', 'mm'), ('verdict', 'Verdict', 'text'), ('orders', 'Orders', 'int'), ('in_kg', 'Input kg', 'kg'),
        ('scrap_pct', 'Wastage %', 'pct'), ('best_plan', 'Best cut plan (zero waste)', 'text')]),
    'id_baby': (_ideal('id_baby_mat'), [
        ('width', 'Baby-roll width (mm)', 'mm'), ('verdict', 'Verdict', 'text'), ('rolls', 'Rolls', 'int'), ('kg', 'Kg made', 'kg'),
        ('zero_waste_pct', 'Cut with zero waste', 'pct'), ('main_jumbo', 'Cut from jumbo (mm)', 'text')]),
    'id_plans': (_ideal('id_plans_mat'), [
        ('W', 'Jumbo width (mm)', 'mm'), ('combo', 'Baby-roll widths per jumbo', 'text'), ('orders', 'Orders', 'int'), ('in_kg', 'Input kg', 'kg')]),
    # ---------------- Phase 2
    'p2_hist_materials': (_hist_materials, [
        ('material', 'Material', 'text'), ('orders', 'Slitting orders', 'int'), ('in_kg', 'Kg slit', 'kg'), ('W_mm', 'Jumbo mm slit', 'mm'),
        ('qty_pct', 'Slitting scrap % (kg)', 'pct'), ('width_pct', 'Slitting scrap % (mm)', 'pct'),
        ('hist_extra_pct', 'Issued wider % (kg)', 'pct'), ('hist_extra_mm_pct', 'Issued wider % (mm)', 'pct'),
        ('total', 'Total % (kg)', 'pct'), ('total_mm', 'Total % (mm)', 'pct'), ('jumbo_widths', 'Jumbo widths (mm)', 'text')]),
    # ---------------- open jobs from the live SAP file
    'sap_open': (_sap_open, [
        ('po_no', 'Order no.', 'text'), ('fg_name', 'Item', 'text'), ('b2b', 'B2B (mm)', 'mm'),
        ('inside_b2b', 'Inside B2B (mm)', 'mm'), ('print_width', 'Printing width (mm)', 'mm'),
        ('inner_width', 'Barrier / sealant width (mm)', 'mm'), ('inside_src', 'Inside B2B from', 'text'),
        ('status', 'Status', 'text'), ('to_issue', 'Issue status', 'text'), ('po_date', 'Order date', 'date'),
        ('fg_code', 'Item code', 'text'), ('customer', 'Customer', 'text'), ('layers', 'Layers', 'int'),
        ('planned_qty', 'Planned qty (pcs)', 'int'), ('iss_total', 'Film issued so far', 'kg'),
        ('in_planner', 'In stock planner', 'text'), ('structure', 'Structure', 'text')]),
    'p2_rolls': (lambda q: p2.rolls_frame(), [
        ('material', 'Material', 'text'), ('batch_no', 'Stock roll', 'text'), ('roll_type', 'Jumbo / Baby', 'text'),
        ('roll_width', 'Roll width (mm)', 'mm'), ('free_kg', 'Kg in stock', 'kg1'), ('flow', 'Cut into (mm) → goes to', 'flow'),
        ('issue_kg', 'Kg to issue', 'kg1'), ('leftover', 'Left after slitting', 'text'), ('where_next', 'Where to use the leftover', 'wide')]),
    'p2_jobwise': (_p2('al'), [
        ('job_no', 'Job', 'text'), ('fg_name', 'FG item', 'text'), ('delivery_date', 'Delivery', 'date'), ('layer_no', 'Layer', 'int'),
        ('layer_name', 'Layer name', 'layer'), ('material', 'Material', 'text'), ('batch_no', 'Stock roll (batch)', 'text'),
        ('roll_type', 'Roll type', 'text'), ('roll_width', 'Stock roll width (mm)', 'mm'), ('required_width', 'Job needs width (mm)', 'mm'),
        ('wider_by_mm', 'Roll wider than job (mm)', 'mm'), ('rest_of_roll', 'Rest of this roll goes to', 'wide'), ('action', 'Action', 'text'),
        ('pattern', 'Slit roll into (mm)', 'text'), ('lanes_of_job_width', 'Lanes of job width', 'int'), ('trim_mm', 'Trim per roll (mm)', 'mm'),
        ('choice', 'Choice', 'choice'), ('trim_type', 'Trim is', 'text'), ('remnant_future', 'Remnant future use (history)', 'text'),
        ('width_source', 'Width from', 'text'), ('job_required_kg', 'Job required kg (total)', 'kg1'),
        ('required_kg', 'Required kg from this roll', 'kg1'), ('required_m', 'Required metres', 'int'),
        ('issue_kg', 'Kg to issue from this roll', 'kg1'), ('issue_m', 'Issued metres', 'int'), ('gsm', 'GSM', 'num1'), ('trim_kg', 'Trim kg', 'kg1'),
        ('covered', 'Covered', 'covered')]),
    'p2_perroll': (_per_roll, [
        ('material', 'Material', 'text'), ('batch_no', 'Stock roll (batch)', 'text'), ('roll_type', 'Roll type', 'text'),
        ('roll_width', 'Roll width (mm)', 'mm'), ('free_kg', 'Roll kg in stock', 'kg1'), ('pattern', 'Slit into (mm)', 'text'),
        ('widths', 'Job widths (mm)', 'text'), ('jobs', 'Jobs', 'text'), ('required_kg', 'Required kg', 'kg1'), ('issue_kg', 'Kg to issue', 'kg1'),
        ('trim_kg', 'Trim kg', 'kg1'), ('trim_type', 'Trim is', 'text'), ('back_w', 'Extra lane back to stock (mm)', 'text'),
        ('back_kg', 'Extra lane kg back to stock', 'kg1'), ('back_future', 'Extra lane future use (history)', 'text')]),
    'p2_permat': (_p2('sm'), [
        ('material', 'Material', 'text'), ('req_widths', 'Job widths (mm)', 'text'), ('demand_kg', 'Required kg', 'kg1'),
        ('stock_kg', 'Kg to issue', 'kg1'), ('stock_rolls', 'Stock rolls used', 'num1'), ('stock_width_mm', 'Stock width used (mm)', 'mm'),
        ('waste_kg', 'Trim waste kg', 'kg1'), ('waste_mm', 'Trim waste mm', 'mm'), ('remnant_kg', 'Remnant kg', 'kg1'), ('remnant_mm', 'Remnant mm', 'mm'),
        ('surplus_kg', 'Extra lanes kg', 'kg1'), ('unmet_kg', 'Not covered kg', 'kg1'), ('pred_qty_pct', 'Waste % (kg)', 'pct'),
        ('pred_width_pct', 'Waste % (mm)', 'pct'), ('hist_qty_pct', 'Historical % (kg)', 'pct'), ('hist_width_total_pct', 'Historical % (mm)', 'pct')]),
    'p2_notcovered': (lambda q: _p2('al')({'only': 'not_covered'}), [
        ('job_no', 'Job', 'text'), ('fg_name', 'FG item', 'text'), ('delivery_date', 'Delivery', 'date'), ('layer_no', 'Layer', 'int'),
        ('layer_name', 'Layer name', 'layer'), ('material', 'Material', 'text'), ('required_width', 'Job needs width (mm)', 'mm'),
        ('job_required_kg', 'Job required kg (total)', 'kg1'), ('required_kg', 'Not covered kg', 'kg1'),
        ('required_m', 'Not covered metres', 'int')]),
    'p2_hist_now': (_p2('per'), [
        ('material', 'Material', 'text'), ('issue', 'Kg issued today', 'kg1'), ('share', 'Share of kg', 'pct'),
        ('slit', 'History: slitting %', 'pct'), ('wider', 'History: issued wider %', 'pct'), ('h', 'History total %', 'pct'),
        ('now', 'Now %', 'pct')]),
    'p2_short': (_p2('short'), [('material', 'Material', 'text'), ('required_width', 'Required width (mm)', 'mm'),
                                ('short_kg', 'Short (kg)', 'kg1')]),
    'p2_buy': (lambda q: _buy_frame(q), [
        ('name', 'Film', 'text'), ('kind', 'Roll is', 'text'), ('width', 'Roll width to buy (mm)', 'mm'), ('rolls', 'Rolls', 'int'),
        ('kg', 'Kg needed', 'kg'), ('whole_kg', 'Kg in whole rolls', 'kg'),
        ('future_kg', 'Film total to buy (kg)', 'kg'), ('per_month', 'We use a month (kg)', 'kg'), ('days', 'Store lasts (days)', 'int'),
        ('waste_pct', 'Waste when cut', 'pct'), ('cut', 'How it will be cut (mm)', 'text'), ('size', 'Roll size', 'text'),
        ('option_b', 'Option B: new size for less waste', 'text'), ('learned_best', 'Best size learned from past data', 'text'),
        ('why', 'Why', 'wide')]),
    'p2_plans': (lambda q: p2.plans_frame(), [
        ('plan_id', 'Plan', 'text'), ('created_at', 'Created', 'text'), ('created_by', 'By', 'text'), ('scenario', 'Scenario', 'text'),
        ('source', 'Source', 'text'), ('status', 'Status', 'status'), ('status_by', 'Decided by', 'text')]),
    'p2_audit': (lambda q: pd.DataFrame(store.audit_log()[-300:][::-1]).assign(
        detail=lambda d: d['detail'].map(lambda v: json.dumps(v, ensure_ascii=False, default=str)[:300]) if 'detail' in d else ''), [
        ('at', 'When', 'text'), ('event', 'Event', 'text'), ('user', 'User', 'text'), ('detail', 'Detail', 'wide')]),
    'p2_structures': (lambda q: _struct_frame(q), [
        ('name', 'Structure', 'text'), ('make_kg', 'Kg to make', 'kg'), ('width', 'Make at width (mm)', 'mm'), ('rolls', 'Jumbo rolls', 'int'),
        ('per_month', 'We use a month (kg)', 'kg'), ('stock_kg', 'In store now (kg)', 'kg'), ('days', 'Store lasts (days)', 'int'),
        ('waste_pct', 'Waste when cut', 'pct'), ('cut', 'How it will be cut (mm)', 'text'), ('films', 'Films to laminate', 'wide'),
        ('short_films', 'Films short in the store', 'wide'), ('why', 'Why', 'wide')]),
}


def _struct_frame(q):
    from phase2 import structures
    d = p2.structure_plan(int(q.get('cover_days') or 30), int(q.get('months') or 3))
    return structures.frame(d) if d else pd.DataFrame()


def _buy_frame(q):
    from phase2 import purchase
    d = p2.buy_plan(int(q.get('cover_days') or 30), int(q.get('months') or 3))
    return purchase.frame(d) if d else pd.DataFrame()


KEEP = ('po_no', 'layer_label', 'material', 'batch_no')       # sent with every row: rows are clicked on by these


def _frame(key, q, page=None, size=None):
    """(rows, columns, total rows). page / size = only that page (read straight from the index when the table is
    indexed); None = every row (CSV download)."""
    if key not in TABLES:
        raise HTTPException(404, f'Unknown table {key}')
    fn, cols = TABLES[key]
    src = fn(q)
    srch = (q.get('q') or '').strip().lower()
    s = q.get('sort')
    desc = q.get('desc') == '1'
    if isinstance(src, datastore.Sql):
        st = core.store()
        have = st.columns(src.table)
        cols = [c for c in cols if c[0] in have]
        if st.has_sql(src.table):
            names = [c[0] for c in cols]
            sel = names + [k for k in KEEP if k in have and k not in names]
            df, total = st.page(src.table, sel, eq=src.eq, q=srch, search=names, sort=s if s in have else None, desc=desc,
                                default_sort=src.default_sort,
                                offset=(page or 0) * (size or 0), limit=size if page is not None else None)
            return df, cols, total
        df = src.frame(st)                    # not in the index: read the table itself
    else:
        df = src if src is not None else pd.DataFrame()
        cols = [c for c in cols if c[0] in df.columns]
    if srch and len(df):
        sub = df[[c[0] for c in cols]].astype(object)
        hay = sub.where(sub.notna(), '').astype(str).agg(' '.join, axis=1).str.lower()     # empty cells = '' (pandas 3)
        df = df[hay.str.contains(srch, regex=False)]
    if s and s in df.columns:
        df = df.sort_values(s, ascending=not desc, na_position='last', kind='stable')
    total = len(df)
    if page is not None:
        df = df.iloc[page * size:(page + 1) * size]
    return df, cols, total


@app.get('/api/sap/status')
def sap_status():
    s = sap.status()
    d = p2.open_widths() if s['status'] == 'ready' else None
    if d is not None:
        s.update(released=int((d.status == 'Released').sum()), planned=int((d.status == 'Planned').sum()),
                 inside_sap=int(d.inside_src.str.startswith('SAP (this').sum()),
                 inside_other=int((~d.inside_src.str.startswith(('SAP (this', 'Missing'))).sum()),
                 missing=int(d.inside_src.str.startswith('Missing').sum()),
                 not_issued=int((d.to_issue == 'Nothing issued yet').sum()))
    return s


@app.post('/api/sap/reload')
def sap_reload():
    sap.refresh()
    return {'ok': True}


@app.get('/api/table/{key}')
def get_table(key: str, request: Request):
    if key.endswith('.csv'):            # this route matches first, so '<key>.csv' is handed to the CSV download here
        return get_csv(key[:-4], request)
    q = dict(request.query_params)
    page, size = int(q.get('page', 0)), min(int(q.get('size', 50)), 1000)
    part, cols, total = _frame(key, q, page, size)
    keep = [k for k in KEEP if k in part.columns]
    t = core.table(part, cols, keep=keep)
    return {**t, 'total': total, 'page': page, 'size': size}


@app.get('/api/table/{key}.csv')
def get_csv(key: str, request: Request):
    df, cols, _ = _frame(key, dict(request.query_params))
    d = df[[c[0] for c in cols]].rename(columns={c[0]: c[1] for c in cols})
    for c in cols:
        if c[2] == 'pct':
            d[c[1]] = pd.to_numeric(d[c[1]], errors='coerce') * 100
    return Response(d.to_csv(index=False).encode('utf-8-sig'), media_type='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="{key}.csv"'})


# ------------------------------------------------------------------ status / upload
@app.get('/api/index')
def index_overview():
    return core.clean(core.store().overview())


# ------------------------------------------------------------------ admin: change data and index settings
# Who may do what is checked for every /api call by the access middleware near the end of this file (server/auth.py);
# here only the name of the logged-in user is taken for the change log.
def _admin(request: Request):
    u = getattr(request.state, 'user', None)
    if u is None:
        raise HTTPException(403, 'Changing data needs a login: set SUPERADMIN_PASSWORD in the .env file and restart the app.')
    return u['username'] if u['super'] else u['name']


def _kind(info, c):
    return 'date' if c in info.get('dt', []) else 'bool' if c in info.get('bool', []) else 'num' if c in info.get('num', []) else 'text'


def _row_label(row, cols):
    """A short description of a row for the list of changes: its first few filled-in values."""
    vals = [str(core.clean(row.get(c))) for c in cols if core.clean(row.get(c)) not in (None, '')]
    return ' · '.join(v[:40] for v in vals[:4])


@app.get('/api/index/settings')
def index_settings():
    cols = set()
    st = core.P1['store']
    if st is not None:
        for t in st.man['tables'].values():
            cols.update(t['cols'])
    return core.clean({'settings': settings.all_values(), 'base_index_cols': list(datastore.INDEX_COLS),
                       'all_columns': sorted(cols), 'source_path': str(core.SOURCE_FILE)})


@app.post('/api/index/settings')
async def save_index_settings(request: Request):
    by = _admin(request)
    body = await request.json()
    try:
        changed = settings.save({k: v for k, v in body.items() if k in settings.FIELDS}, by)
    except ValueError as e:
        raise HTTPException(400, str(e))
    core.apply_settings()
    return {'ok': True, 'changed': changed, 'rebuild': bool({'extra_index_cols', 'source_file'} & set(changed))}


@app.post('/api/index/rebuild')
def index_rebuild(request: Request):
    """Read the Excel file and build the whole index again (with all saved changes)."""
    by = _admin(request)
    settings.bump_rebuild(by)
    core.apply_settings()
    return {'ok': True}


@app.get('/api/index/rows')
def index_rows(name: str, page: int = 0, size: int = 25, q: str = '', col: str = '', sort: str = '', desc: str = '0'):
    """Any table of the index, every column, page by page (the Data index browser)."""
    st = core.store()
    if name not in st.man['tables']:
        raise HTTPException(404, f'Unknown table {name}')
    size = max(1, min(size, 500))
    df, total = st.browse(name, q=q, col=col or None, sort=sort or None, desc=desc == '1', offset=page * size, limit=size)
    info = st.man['tables'][name]
    marks = edits.by_fp(name)
    rows = core.records(df)
    for r in rows:
        e = marks.get(r.get('_fp'))
        if e is not None:
            r['_edit'] = {'id': e['id'], 'op': e['op'], 'cols': list((e.get('changes') or e.get('values') or {}).keys())}
    return {'columns': [{'key': c, 'label': c, 'fmt': _kind(info, c)} for c in info['cols']], 'rows': rows,
            'total': total, 'page': page, 'size': size}


@app.get('/api/edits')
def edits_list():
    return core.clean(core.edits_state())


@app.post('/api/edits')
async def edits_save(request: Request):
    """Save one change: {table, op: edit | delete | add, rowid (edit / delete), changes {column: value} (edit),
    values {column: value} (add), note}. It is used from the next build of the index (POST /api/edits/apply)."""
    by = _admin(request)
    b = await request.json()
    st = core.store()
    table, op = b.get('table'), b.get('op')
    info = st.man['tables'].get(table)
    if info is None:
        raise HTTPException(404, f'Unknown table {table}')
    if op not in ('edit', 'delete', 'add'):
        raise HTTPException(400, 'op must be edit, delete or add')
    vals = b.get('changes') if op == 'edit' else b.get('values') if op == 'add' else {}
    vals = {str(k): (None if v is None else str(v)) for k, v in (vals or {}).items()}
    bad = [c for c in vals if c not in info['cols']]
    if bad:
        raise HTTPException(400, f'Unknown column(s): {", ".join(bad)}')
    try:
        for c, v in vals.items():
            edits.cast(_kind(info, c), v, c)
    except ValueError as e:
        raise HTTPException(400, str(e))
    note = str(b.get('note') or '')[:300]
    try:
        if op == 'add':
            if not any(v not in (None, '') for v in vals.values()):
                raise ValueError('Fill in at least one value for the new row.')
            e = edits.save(table, 'add', None, values=vals, label=_row_label(vals, info['cols']), note=note, by=by)
        else:
            try:
                row, fp = st.row(table, int(b.get('rowid')))
            except (KeyError, TypeError, ValueError):
                raise HTTPException(404, 'That row is not in the table any more. Refresh the page.')
            if not fp:
                raise HTTPException(409, 'This index was built before changes were possible. Press "Rebuild index now" first.')
            before = {c: core.clean(row.get(c)) for c in (vals if op == 'edit' else info['cols'])}
            e = edits.save(table, op, fp, changes=vals, before=before if op == 'edit' else {},
                           label=_row_label(row, info['cols']), note=note, by=by)
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    return core.clean({'edit': e, 'state': core.edits_state()})


@app.delete('/api/edits/{eid}')
def edits_undo(eid: int, request: Request):
    by = _admin(request)
    try:
        edits.remove(eid, by)
    except KeyError:
        raise HTTPException(404, f'Change {eid} not found')
    return core.clean(core.edits_state())


@app.post('/api/edits/apply')
def edits_apply(request: Request):
    """Build the index again with the saved changes: the analysis and every suggestion then use them."""
    _admin(request)
    core.start_load()
    return core.clean(core.edits_state())


@app.get('/api/status')
def status():
    s = {k: core.P1[k] for k in ('status', 'file', 'rows', 'message', 'started', 'mtime', 'loaded_at', 'refreshing', 'checked_at',
                                 'build_s')}
    s['elapsed'] = time.time() - s['started'] if s['started'] else None
    s['path'] = str(core.SOURCE_FILE)
    s['watch_seconds'] = core.WATCH_SECONDS
    s['file_mtime'] = core._mtime()
    s['sap_refresh'] = core.refresh_status()
    s['memory'] = core.memory()
    if core.P1['status'] == 'ready':
        s['rules'] = {'min_usable_mm': 200, 'exclude': engine.EXCLUDE_MATERIALS, 'min_b2b': engine.MIN_B2B, 'inside_gap': engine.INSIDE_GAP}
    return s


@app.post('/api/refresh-sap')
def refresh_sap():
    """Have Excel refresh the workbook from SAP now (it also runs by itself every P1_REFRESH_HOURS)."""
    if not core.start_refresh():
        raise HTTPException(409, 'A refresh from SAP is already running.')
    return {'ok': True}


@app.post('/api/reload')
def reload():
    """Re-read the source file now (it is also re-read automatically when it changes)."""
    core.start_load()
    return {'ok': True}


# ------------------------------------------------------------------ Phase 1 pages
@app.get('/api/summary')
def summary():
    raw, T, R, base = core.need_p1()
    H = R['H']
    lay = R['ly_layer'].set_index('inferred_layer')
    layers = [{'name': n, 'extra_kg': lay.loc[n, 'extra_kg'], 'extra_pct': lay.loc[n, 'extra_pct']}
              for n in engine.LAYER_OK if n in lay.index]
    keys = ['sc_pct', 'sc_kg', 'sc_in_kg', 'sc_orders', 'sc_orders_with_scrap',
            'ly_pct', 'ly_extra_kg', 'ly_kg', 'ly_lines', 'ly_exact_lines', 'ly_narrow_lines', 'ly_narrow_b',
            'ly_inside_est_orders', 'ly_inside_est_lines', 'ly_dummy_lines', 'ly_dummy_orders']
    return core.clean({'H': {k: H.get(k) for k in keys}, 'layers': layers,
                       'sc_month': R['sc_month'][['po_month', 'scrap_pct', 'scrap_kg', 'in_kg']],
                       'ly_month': R['ly_month'][['po_month', 'extra_pct', 'extra_kg', 'issued_kg']],
                       'min_b2b': engine.MIN_B2B, 'inside_gap': engine.INSIDE_GAP, 'exclude': engine.EXCLUDE_MATERIALS})


@app.get('/api/chart/{name}')
def chart(name: str):
    raw, T, R, base = core.need_p1()
    if name == 'slit_material':
        d = R['sc_mat'].sort_values('waste_mm', ascending=False).head(12)[['in_materials', 'waste_mm']]
        return core.records(d.rename(columns={'in_materials': 'label', 'waste_mm': 'value'}))
    if name == 'layer_material':
        d = R['ly_mat'].head(12)[['item_name', 'extra_kg']]
        return core.records(d.rename(columns={'item_name': 'label', 'extra_kg': 'value'}))
    raise HTTPException(404)


@app.get('/api/po/{po}')
def po_detail(po: str, layer: str = '', material: str = ''):
    st = core.store()
    try:
        po_n = float(str(po).strip())
    except ValueError:
        raise HTTPException(404, f'PO {po} not found')
    # read only this PO's roll issues and the batches they came from (from the index), not the whole tables
    f = st.select('R/fgi', {'Production Order No': [po_n]})
    if f.empty:
        raise HTTPException(404, f'PO {po} not found')
    bat = st.select('T/bat', {'bkey': f.bkey.tolist()}, rowid=True)
    par = {b.strip() for s_ in bat.parents.dropna() for b in str(s_).split('|') if b.strip() and b.strip() != 'nan'}
    if par:
        bat = pd.concat([bat, st.select('T/bat', {'Batch No': sorted(par)}, rowid=True)], ignore_index=True)
    bat = bat.drop_duplicates('_rowid').sort_values('_rowid').drop(columns='_rowid').reset_index(drop=True)   # table order
    x, info = engine.po_detail({'bat': bat, 'grn': core.P1['T']['grn']}, {'fgi': f}, po_n)
    if x.empty:
        raise HTTPException(404, f'No roll issues found for PO {po}.')
    x = x.copy()
    x['summary_row'] = x.layer_label.astype(str) + ' · ' + x.material.astype(str)
    sel = f'{layer} · {material}' if layer else None
    x['picked'] = x.summary_row == sel
    rs = x.groupby('summary_row', sort=False).agg(
        rolls=('Batch No', 'size'), req=('required_width', lambda v: ', '.join(sorted({f'{w:g}' for w in v.dropna()})) or '-'),
        iss=('width', lambda v: ', '.join(sorted({f'{w:g}' for w in v.dropna()}))), extra_mm=('extra_mm', 'sum'),
        issued_kg=('issued_kg', 'sum'), req_kg=('req_kg', lambda v: v.sum(min_count=1)),
        extra_kg=('extra_kg_iss', lambda v: v.sum(min_count=1)), picked=('picked', 'any')).reset_index()
    jumbos = list(dict.fromkeys(j.strip() for s in x.roots.dropna() for j in str(s).split('|') if j.strip() not in ('', 'nan')))
    return core.clean({
        'info': info, 'selected': sel, 'jumbos': jumbos,
        'summary': core.table(rs, [('summary_row', 'Summary row (layer · material)', 'text'), ('rolls', 'Roll issues', 'int'),
                                   ('req', 'Required width (mm)', 'text'), ('iss', 'Issued width (mm)', 'text'), ('extra_mm', 'Extra mm', 'mm'),
                                   ('issued_kg', 'Issued kg', 'kg2'), ('req_kg', 'Required kg', 'kg2'), ('extra_kg', 'Extra kg issued', 'kg2')],
                              keep=('picked',)),
        'rolls': core.table(x, [
            ('summary_row', 'Summary row', 'text'), ('Batch No', 'Roll batch (issued)', 'text'), ('item_name', 'Roll item', 'text'),
            ('layer_label', 'Layer', 'text'), ('layer_in_structure', 'Layer in Structure', 'text'), ('width', 'Roll width (mm)', 'mm'),
            ('required_width', 'Required (mm)', 'mm'), ('extra_mm', 'Extra (mm)', 'mm'), ('issued_kg', 'Issued kg', 'kg2'),
            ('req_kg', 'Required kg', 'kg2'), ('extra_kg_iss', 'Extra kg issued', 'kg2'), ('created_on', 'Roll created on', 'date'),
            ('made_by', 'Made by slitting order', 'text'), ('parents', 'Parent batch', 'text'), ('parent_width', 'Parent width (mm)', 'mm'),
            ('parent_item', 'Parent item', 'text'), ('roots', 'Jumbo batch (GRN)', 'text'), ('jumbo_width', 'Jumbo width (mm)', 'mm'),
            ('jumbo_item', 'Jumbo item', 'text'), ('jumbo_kg', 'Jumbo kg (GRN)', 'kg'), ('grn_no', 'GRN No', 'text'),
            ('grn_date', 'GRN date', 'date'), ('supplier', 'Supplier', 'text')], keep=('picked',)),
    })


def _jumbo_simple(rows, cuts, conv=None):
    """The jumbo trace as cuts: each slitting order -> what it was cut into -> each roll and where it went.
    Built only from the trace rows (no new figures)."""
    out = []
    ci = {str(c.conv_po): c for c in cuts.itertuples()} if len(cuts) else {}
    pat = {} if conv is None else {str(int(k)): v for k, v in conv.set_index('conv_po').pattern.dropna().items()}
    for po, c in ci.items():
        src = rows[(rows.to_order == po)]
        kids = rows[rows.made_by == po]
        rolls = []
        for b, g in kids.groupby('batch', sort=False):
            uses = [{'po': r.to_order, 'kg': r.issued_kg, 'what': r.to_what, 'type': r.to_type, 'this_po': bool(r.this_po)}
                    for r in g.itertuples() if r.to_order != '-']
            left = g[g.to_order == '-']
            rolls.append({'batch': b, 'width': g.width.iloc[0], 'made_kg': g.made_kg.iloc[0], 'uses': uses,
                          'store_kg': float(left.issued_kg.sum()) if len(left) else 0.0,
                          'this_po': any(u['this_po'] for u in uses)})
        # one entry per pass across the roll (the same knife setting repeated is shown once with a count)
        passes = [x.strip() for x in str(pat.get(po) or c.out_widths or '').split('/') if x.strip()]
        sets = [{'cut': k, 'times': passes.count(k)} for k in dict.fromkeys(passes)]
        out.append({'conv_po': po, 'from_batch': src.batch.iloc[0] if len(src) else c.in_batches, 'sets': sets,
                    'from_width': c.W, 'in_kg': c.in_kg, 'cut_into': c.out_widths, 'trim_mm': c.trim_mm,
                    'rolls': rolls, 'this_po': any(r['this_po'] for r in rolls)})
    out.sort(key=lambda x: (not x['this_po'], x['conv_po']))
    return out


@app.get('/api/jumbo')
def jumbo(jumbo: str, po: str = ''):
    st = core.store()
    try:
        po_n = float(str(po).strip()) if str(po).strip() else None
    except ValueError:
        po_n = None
    # read only what this jumbo's tree needs (from the index): the batches cut from it, their issues and the orders
    jb = str(jumbo).strip()
    bat = st.select('T/bat', like={'roots': jb})
    iss = st.select('T/iss', {'bkey': bat.bkey.tolist()}) if len(bat) else st.select('T/iss', {})
    conv = st.select('T/conv', {'conv_po': pd.to_numeric(iss['Production Order No'], errors='coerce').dropna().unique().tolist()})
    T = {'bat': bat, 'iss': iss, 'conv': conv, 'grn': core.P1['T']['grn']}
    rows, cuts, info = engine.jumbo_trace(T, jumbo, po_n)
    if rows.empty:
        raise HTTPException(404, f'Jumbo {jumbo} is not in the file as a batch.')
    return core.clean({
        'info': info, 'cuts_simple': _jumbo_simple(rows, cuts, T['conv']),
        'rows': core.table(rows, [
            ('roll', 'Roll (cut from the row above)', 'tree'), ('width', 'Width (mm)', 'mm'), ('item', 'Item', 'text'),
            ('made_by', 'Made by (order / GRN)', 'text'), ('made_kg', 'Made kg', 'kg'), ('to_order', 'Issued to order', 'text'),
            ('to_type', 'Order type', 'text'), ('to_what', 'FG item / cut into', 'text'), ('issued_kg', 'Issued kg', 'kg')],
            keep=('this_po',)),
        'cuts': core.table(cuts, [
            ('conv_po', 'Slitting order', 'text'), ('in_batches', 'Input batch', 'text'), ('W', 'Input width (mm)', 'mm'),
            ('out_widths', 'Cut into (mm)', 'text'), ('out_batches', 'Output batches', 'text'), ('trim_mm', 'Trim left over (mm)', 'mm'),
            ('in_kg', 'Input kg', 'kg'), ('out_kg', 'Output kg', 'kg'), ('po_status', 'Status', 'text')]),
    })


@app.get('/api/ideal')
def ideal(material: str = ''):
    raw, T, R, base = core.need_p1()
    H = R['H']
    bm = R['id_by_mat']
    mats = list(R['id_materials'])
    out = {'from': H['id_from'], 'to': H['id_to'], 'orders': H['id_orders'], 'overall_pct': H['id_overall_pct'],
           'baby_bench': H['id_baby_bench'], 'min_orders': engine.IDEAL_MIN_ORDERS_MAT, 'min_rolls': engine.IDEAL_MIN_ROLLS_MAT,
           'materials': mats}
    m = material or (mats[0] if mats else '')
    row = bm[bm.in_materials == m]
    if len(row):
        out['material'] = m
        out['row'] = row.iloc[0].to_dict()
    return core.clean(out)


@app.post('/api/report')
def report(recalc: bool = True):
    st = core.store()
    name = core.P1['file'] or 'file.xlsx'
    out = Path(tempfile.gettempdir()) / f"Jumbo_Roll_Wastage_{(core.P1['data_md5'] or 'x')[:8]}.xlsx"
    # the report needs every table and the Excel rows: built in its own process, so none of it stays in memory here
    res = core._child('report', st.path, out, name)
    if not res.get('ok'):
        raise HTTPException(500, f"The Excel report could not be written: {res.get('error')}")
    if recalc:
        try:
            import pythoncom
            import win32com.client as w
            pythoncom.CoInitialize()
            xl = w.DispatchEx('Excel.Application')
            xl.Visible = False
            xl.DisplayAlerts = False
            try:
                wb = xl.Workbooks.Open(str(out))
                xl.CalculateFull()
                wb.Save()
                wb.Close(False)
            finally:
                xl.Quit()
        except Exception:
            pass   # Excel not available: formulas calculate when the file is opened
    return FileResponse(out, filename=f'Wastage_Analysis_{Path(name).stem}.xlsx',
                        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


# ------------------------------------------------------------------ Phase 2
@app.get('/api/p2/state')
def p2_state():
    return p2.state()


@app.post('/api/p2/sync')
async def p2_sync(request: Request):
    body = await request.json() if (await request.body()) else {}
    core.need_p1()
    if body.get('settings'):
        p2.S['settings'] = {**p2.S['settings'], **body['settings']}
    if not p2.start_sync(body.get('source', 'api'), int(body.get('n_demo', 150))):
        raise HTTPException(409, 'A sync or run is already in progress.')
    return {'ok': True}


@app.post('/api/p2/run')
async def p2_run(request: Request):
    body = await request.json()
    if not p2.start_run(body.get('settings', {})):
        raise HTTPException(409, 'Sync first, or wait for the current run to finish.')
    return {'ok': True}


@app.get('/api/p2/jobs')
def p2_jobs():
    d = p2.job_cards()
    if d is None:
        raise HTTPException(409, 'Sync first.')
    return d


@app.get('/api/p2/rules')
def p2_rules():
    from phase2 import rules as RU
    return RU.load()


@app.post('/api/p2/rules')
async def p2_rules_save(request: Request):
    from phase2 import rules as RU
    body = await request.json()
    try:
        r = RU.save(body or {})
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    store.audit('rules_changed', r)
    return r


@app.get('/api/p2/buy')
def p2_buy(cover_days: int = 30, months: int = 3):
    d = p2.buy_plan(max(0, min(cover_days, 180)), max(1, min(months, 12)))
    if d is None:
        raise HTTPException(409, 'Make the plan first.')
    return core.clean(d)


@app.get('/api/p2/structures')
def p2_structures(cover_days: int = 30, months: int = 3):
    d = p2.structure_plan(max(0, min(cover_days, 180)), max(1, min(months, 12)))
    if d is None:
        raise HTTPException(409, 'Make the plan first.')
    return core.clean(d)


@app.get('/api/p2/roll')
def p2_roll(batch: str):
    d = p2.roll_detail(batch)
    if d is None:
        raise HTTPException(404, 'Roll not in the allocation.')
    return d


def _who(request, body):
    """The name saved with a plan or an approval: the logged-in user when logins are on, else the name typed in."""
    u = getattr(request.state, 'user', None)
    return (u['username'] if u['super'] else u['name']) if u else (body.get('who') or '').strip()


@app.post('/api/p2/plans')
async def p2_save(request: Request):
    body = await request.json()
    who = _who(request, body)
    if not who:
        raise HTTPException(400, 'Enter your name.')
    pid = p2.save_plan(who)
    if pid is None:
        raise HTTPException(409, 'Run the stock allocation first.')
    return {'plan_id': pid}


@app.post('/api/p2/plans/{pid}/status')
async def p2_plan_status(pid: str, request: Request):
    body = await request.json()
    who = _who(request, body)
    if not who or body.get('status') not in ('Approved', 'Rejected'):
        raise HTTPException(400, 'Enter the approver name and a status.')
    store.set_plan_status(pid, body['status'], who)
    return {'ok': True}


@app.get('/api/p2/plans/{pid}/feedback')
def p2_feedback(pid: str):
    r = p2.plan_feedback(pid)
    if r is None:
        raise HTTPException(404)
    fb, plan = r
    return core.clean({'since': plan['created_at'][:10], **core.table(fb, [
        ('material', 'Material', 'text'), ('pred_qty_pct', 'Predicted % (kg)', 'pct'), ('actual_pct', 'Actual % (kg)', 'pct'),
        ('error_pp', 'Error (actual − predicted)', 'pct'), ('pred_width_pct', 'Predicted % (mm)', 'pct'),
        ('actual_width_pct', 'Actual % (mm)', 'pct'), ('hist_qty_pct', 'Historical % (kg)', 'pct'), ('slit_kg', 'Kg slit since', 'kg'),
        ('scrap_kg', 'Scrap kg', 'kg'), ('slit_orders', 'Slitting orders since', 'int'), ('issue_lines', 'Issue lines since', 'int'),
        ('verdict', 'Result', 'text')])})


# ------------------------------------------------------------------ users, logins and access (server/auth.py)
def _token(request: Request):
    h = request.headers.get('authorization') or ''
    if h.lower().startswith('bearer '):
        return h[7:].strip()
    return request.query_params.get('auth') if request.method == 'GET' else None     # file downloads (CSV links)


@app.get('/api/auth/me')
def auth_me(request: Request):
    return {'enabled': auth.enabled(), 'user': auth.user_of(_token(request)) if auth.enabled() else None, **auth.catalogue()}


@app.post('/api/auth/login')
async def auth_login(request: Request):
    if not auth.enabled():
        raise HTTPException(409, 'Logins are switched off: set SUPERADMIN_PASSWORD in the .env file and restart the app.')
    b = await request.json()
    try:
        tok, user = auth.login(str(b.get('username') or ''), str(b.get('password') or ''))
    except ValueError as e:
        raise HTTPException(401, str(e))
    return {'token': tok, 'user': user, 'hours': auth.SESSION_HOURS}


@app.post('/api/auth/logout')
def auth_logout(request: Request):
    auth.logout(_token(request))
    return {'ok': True}


@app.post('/api/auth/password')
async def auth_password(request: Request):
    b = await request.json()
    try:
        auth.change_own(request.state.user['username'], b.get('old'), b.get('new'))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {'ok': True}


@app.get('/api/users')
def users_list():
    return core.clean({'users': auth.list_users(), **auth.catalogue()})


@app.get('/api/users/gp3')
def users_gp3(fresh: int = 0):
    """Active GP3 Home employees not added yet, for the "Add from GP3 Home" picker (no passwords: GP3 Home never gives them)."""
    if not auth.master_on():
        raise HTTPException(409, 'GP3 Home is not connected: set MASTER_URL, MASTER_API_KEY and MASTER_APP_CODE in .env.')
    try:
        emps = auth.gp3_employees(fresh=bool(fresh))
    except auth.MasterDown:
        raise HTTPException(503, 'Could not reach GP3 Home. Try again in a minute.')
    have = {u['username'] for u in auth.list_users()}
    keep = ('id', 'employeeCode', 'fullName', 'department', 'designation', 'username', 'status')
    return {'employees': [{k: e.get(k) for k in keep} | {'added': str(e.get('username') or '').lower() in have}
                          for e in emps if e.get('username') and e.get('status') == 'active']}


@app.post('/api/users')
async def users_create(request: Request):
    b = await request.json()
    try:
        auth.create(b.get('username'), b.get('name'), b.get('password'), b.get('modules'), b.get('actions'),
                    request.state.user['username'], source='gp3' if b.get('source') == 'gp3' else 'local',
                    super_=bool(b.get('super')))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except auth.MasterDown:
        raise HTTPException(503, 'Could not reach GP3 Home. Try again in a minute.')
    return core.clean({'users': auth.list_users()})


@app.post('/api/users/{username}')
async def users_update(username: str, request: Request):
    b = await request.json()
    try:
        auth.update(username, request.state.user['username'], name=b.get('name'), modules=b.get('modules'),
                    actions=b.get('actions'), active=b.get('active'), pw=b.get('password') or None,
                    super_=b.get('super'))
    except KeyError:
        raise HTTPException(404, f'No user {username}')
    except ValueError as e:
        raise HTTPException(400, str(e))
    return core.clean({'users': auth.list_users()})


@app.delete('/api/users/{username}')
def users_delete(username: str, request: Request):
    try:
        auth.delete(username, request.state.user['username'])
    except KeyError:
        raise HTTPException(404, f'No user {username}')
    except ValueError as e:
        raise HTTPException(400, str(e))
    return core.clean({'users': auth.list_users()})


# Which permission each /api call needs: (method or '*', path pattern, any of these permissions). First match wins.
# A permission is a page (module), an action, 'login' (any logged-in user), 'open' (no login) or 'super'.
TABLE_MODULE = (('s1_', 'slitting'), ('s2_', 'layer'), ('id_', 'ideal'), ('p2_', 'stock'), ('sap_', 'stock'))
RULES = [
    ('*', r'/api/auth/(me|login|logout)', ('open',)),
    ('*', r'/api/auth/password', ('login',)),
    ('*', r'/api/users(/.*)?', ('super',)),
    ('GET', r'/api/status', ('login',)),
    ('GET', r'/api/table/.*', ('table',)),
    ('GET', r'/api/summary', ('overview', 'layer')),
    ('GET', r'/api/chart/slit_.*', ('slitting', 'overview')),
    ('GET', r'/api/chart/layer_.*', ('layer', 'overview')),
    ('GET', r'/api/chart/.*', ('overview', 'slitting', 'layer')),
    ('GET', r'/api/(po/.*|jumbo)', ('layer', 'slitting', 'overview')),
    ('GET', r'/api/ideal', ('ideal',)),
    ('POST', r'/api/report', ('report',)),
    ('POST', r'/api/p2/plans/[^/]+/status', ('stock_approve',)),
    ('POST', r'/api/p2/(sync|run|rules|plans)', ('stock_plan',)),
    ('POST', r'/api/sap/reload', ('stock_plan',)),
    ('GET', r'/api/(p2/.*|sap/status)', ('stock',)),
    ('POST', r'/api/(index/settings|index/rebuild|reload|refresh-sap)', ('index_settings',)),
    ('POST', r'/api/edits(/.*)?', ('data_edit',)),
    ('DELETE', r'/api/edits(/.*)?', ('data_edit',)),
    ('GET', r'/api/(index(/.*)?|edits)', ('index',)),
]
# writes that never existed without a password: with logins switched off they stay off
NEW_WRITES = re.compile(r'/api/(index/settings|index/rebuild|edits(/.*)?|users(/.*)?|auth/password)')
LABELS = dict((m[0], m[1]) for m in auth.MODULES) | dict((a[0], a[1]) for a in auth.ACTIONS) | {'super': 'super admin only'}


def _need(method, path):
    for m, pat, perms in RULES:
        if (m == '*' or m == method) and re.fullmatch(pat, path):
            if perms == ('table',):
                key = path[len('/api/table/'):].removesuffix('.csv')
                return tuple(mod for pre, mod in TABLE_MODULE if key.startswith(pre)) or ('super',)
            return perms
    return ('super',)            # anything not listed here: super admin only


@app.middleware('http')
async def _access(request: Request, call_next):
    path = request.url.path
    request.state.user = None
    if not path.startswith('/api/'):
        return await call_next(request)                  # the web page itself (it shows the login screen)
    need = _need(request.method, path)
    if 'open' in need:
        return await call_next(request)
    if not auth.enabled():                               # logins switched off: the app works as before
        if request.method != 'GET' and NEW_WRITES.fullmatch(path):
            return JSONResponse({'detail': 'This needs a login. Set SUPERADMIN_PASSWORD in the .env file and restart the app.'}, 403)
        return await call_next(request)
    user = auth.user_of(_token(request))
    if user is None:
        return JSONResponse({'detail': 'Please log in.'}, 401)
    request.state.user = user
    if user['super'] or 'login' in need or any(auth.can(user, p) for p in need if p != 'super'):
        return await call_next(request)
    return JSONResponse({'detail': f'You do not have access to this ({" or ".join(LABELS.get(p, p) for p in need)}). '
                                   'Ask the super admin.'}, 403)


# ------------------------------------------------------------------ the React page
DIST = core.ROOT / 'frontend' / 'dist'
if (DIST / 'assets').exists():
    app.mount('/assets', StaticFiles(directory=DIST / 'assets'), name='assets')


@app.get('/{path:path}', include_in_schema=False)
def spa(path: str):
    f = DIST / path
    if path and f.is_file() and DIST in f.resolve().parents:
        return FileResponse(f)
    if (DIST / 'index.html').exists():
        return FileResponse(DIST / 'index.html')
    return JSONResponse({'message': 'Front end not built yet: run "npm run build" in the frontend folder.'}, 404)
