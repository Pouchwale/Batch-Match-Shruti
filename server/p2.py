"""Phase 2 for the web API: sync open jobs + stock, distribute the stock over the open jobs (stock only, no purchase),
and shape the results for the page. Calculations are the existing phase2 modules; nothing here changes a figure."""
import math
import threading
import time
import traceback

import numpy as np
import pandas as pd

import json

from phase2 import api, config as C, feedback, inputs, live, optimizer as O, purchase, rules as RU, sap, store
from phase2.flows import _roll_flows

from . import core

CATS = {'RM- Laminates': 'Pouch', 'RM - Label': 'Label', 'RM - Sleeves': 'Sleeve'}
DEFAULT_SETTINGS = {'no_waste': True, 'one_cut': True, 'edge_mm': 15, 'max_lanes': C.MAX_LANES,
                    'weights': {**{k: float(C.DEFAULT_WEIGHTS[k]) for k in ('unmet', 'waste', 'purchase', 'remnant', 'surplus')},
                                'roll': float(C.ROLL_COST)}}

LOCK = threading.Lock()
S = {'status': 'idle', 'step': '', 'message': '', 'started': None, 'finished': None, 'source': None,
     'settings': dict(DEFAULT_SETTINGS), 'jr': None, 'sr': None, 'lsr': None, 'ls_error': None,
     'jobs_raw': None, 'stock_raw': None, 'skipped': None, 'notes': {}, 'jobs': None, 'stock': None,
     'ji': None, 'si': None, 'out': None, 'res': None, 'buy': {}, 'ctx': None, 'tree': None, 'rule_info': {}}


def _set(**kw):
    with LOCK:
        S.update(**kw)


# ------------------------------------------------------------------ overview of all three businesses
def overview(jr, lsr, sr):
    q = pd.to_numeric(sr['quantity'], errors='coerce')
    s = sr.assign(q=q, part=sr['category'].astype(str).str.strip().map(CATS).fillna('Other'))
    s = s[s.q > 0.001]
    loc = s['location'].astype(str)
    stock = (s.assign(store_q=s.q.where(loc == 'Store', 0.0), plant_q=s.q.where(loc == 'Plant', 0.0))
             .groupby('part').agg(rows=('q', 'size'), batches=('batchCode', 'nunique'), items=('itemCode', 'nunique'),
                                  kg=('q', 'sum'), store_kg=('store_q', 'sum'), plant_kg=('plant_q', 'sum'))
             .reindex(list(CATS.values()) + ['Other']).dropna(how='all').reset_index())

    def jobs_row(name, d, status_col, qty_col):
        rs = d['Real Status (PPC)'].fillna('').astype(str).str.split('|').str[0]
        stt = d[status_col].astype(str)
        return {'part': name, 'pos': d['PO No.'].nunique(), 'released': int((stt == 'Released').sum()),
                'planned': int((stt == 'Planned').sum()), 'hold': int((rs == 'HOLD').sum()),
                'waiting': int(rs.isin(['WAITING', 'WAIT', 'QUEUED']).sum() + rs.str.startswith(('WAIT_', 'QUEUED_')).sum()),
                'in_progress': int((rs == 'DONE').sum() + rs.str.contains('_DONE').sum()),
                'open_qty': pd.to_numeric(d[qty_col], errors='coerce').sum()}

    jobs = [jobs_row('Pouch', jr, 'PO Status', 'Sale Qty - Receipt Qty')] if jr is not None and 'PO No.' in jr else []
    if lsr is not None and len(lsr):
        it = lsr['Item Type'].astype(str).str.strip()
        jobs += [jobs_row('Label', lsr[it == 'Label'], 'Status', 'Open Order Quantity'),
                 jobs_row('Sleeve', lsr[it == 'Sleeve'], 'Status', 'Open Order Quantity')]
    jobs = pd.DataFrame(jobs)
    cards = []
    for name in CATS.values():
        jrow = jobs[jobs.part == name] if len(jobs) else jobs
        cards.append({'part': name, 'stock_kg': float(stock.loc[stock.part == name, 'kg'].sum()),
                      'open_jobs': int(jrow.pos.iloc[0]) if len(jrow) else None})
    return {
        'cards': cards,
        'stock': core.table(stock, [('part', 'Type', 'text'), ('rows', 'Rows', 'int'), ('batches', 'Batches', 'int'),
                                    ('items', 'Items', 'int'), ('kg', 'Total kg', 'kg'), ('store_kg', 'Store kg', 'kg'),
                                    ('plant_kg', 'Plant kg', 'kg')]),
        'jobs': core.table(jobs, [('part', 'Type', 'text'), ('pos', 'Open POs', 'int'), ('released', 'Released', 'int'),
                                  ('planned', 'Planned', 'int'), ('waiting', 'Waiting / queued', 'int'),
                                  ('in_progress', 'Stage done', 'int'), ('hold', 'On hold', 'int'),
                                  ('open_qty', 'Open qty (pcs)', 'int')]),
    }


# ------------------------------------------------------------------ sync + run (background)
def _inside_map(T):
    po = T['po']
    po = po[po.inside_b2b >= C.MIN_B2B_MM].sort_values('po_date')
    return po.groupby('fg_code').inside_b2b.last().to_dict()


def _sync(source, n_demo):
    try:
        raw, T, R, base = core.need_p1()
        notes = {}
        if source == 'api':
            if not C.api_configured():
                raise api.ApiError('The API is not set up: add P2_API_BASE_URL and P2_API_KEY to the .env file, then restart.')
            _set(step='Fetching open jobs and current stock from the API')
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(3) as ex:          # the three reports are fetched at the same time
                f_j, f_s, f_ls = (ex.submit(api.fetch_raw, k) for k in ('jobs', 'stock', 'label_sleeve'))
                jr, sr = f_j.result(), f_s.result()
                lsr, ls_err = None, None
                try:
                    lsr = f_ls.result()
                except api.ApiError as e:
                    ls_err = str(e)
            s = live.stock_from_api(sr)
            # structures (ready-made laminates, '+' in the name) known in the store, with the kg on hand (0 kg names
            # still tell which films are laminated together; the plan makes them when the store has none)
            sk_ = s.assign(k=s.material.map(live.canon))
            lams = sk_[sk_.k.str.contains(r'\+', regex=True)].groupby('k').qty_kg.sum().to_dict()
            _set(step='Reading B2B / Inside B2B from the SAP file')
            sp, sap_fg = sap.get(wait=True)
            sap_po = {} if sp is None else sp.dropna(subset=['inside_po']).set_index('po_no').inside_po.to_dict()
            ctx = {'lams': lams, 'inside': {**_inside_map(T), **sap_fg}, 'sap_po': sap_po}
            j, skipped = live.jobs_from_api(jr, ctx['lams'], ctx['inside'], ctx['sap_po'], RU.load())
            ws = j.width_note.fillna('') if len(j) else pd.Series(dtype=str)
            notes = {'open_pos': len(jr), 'jobs_need_film': int(j.job_no.nunique()) if len(j) else 0, 'layer_rows': len(j),
                     'stock_rows': len(sr), 'film_rows': len(s),
                     'rule_rows': int(ws.str.startswith(('Printing rule', 'Barrier/sealant rule')).sum()),
                     'sap_inside_jobs': int(j.loc[j.inside_src == 'SAP, this order', 'job_no'].nunique()) if len(j) else 0}
            _set(jr=jr, sr=sr, lsr=lsr, ls_error=ls_err, jobs_raw=j, stock_raw=s, skipped=skipped, ctx=ctx)
        else:
            _set(step='Building the test snapshot from the loaded ERP file')
            j, s = inputs.demo_from_phase1(raw.frame() if hasattr(raw, 'frame') else raw, T, int(n_demo))
            if core.P1.get('store') is not None:
                core.P1['store'].release('raw')        # the Excel rows are only needed for this: let them go again
            _set(jr=None, sr=None, lsr=None, ls_error=None, jobs_raw=j, stock_raw=s, skipped=None, ctx=None)
            notes = {'demo_n': int(n_demo)}
        _set(source=source, notes=notes)
        _run()
    except Exception as e:
        traceback.print_exc()
        msg = str(e) if isinstance(e, api.ApiError) else f'{type(e).__name__}: {e}'
        _set(status='error', step='', message=msg + ('. Nothing was calculated — a failed sync is never treated as zero stock '
                                                      'or zero demand.' if isinstance(e, api.ApiError) else ''),
             finished=time.time())


def _run():
    raw, T, R, base = core.need_p1()
    st = S['settings']
    rules = RU.load()
    if S['ctx'] is not None and S['jr'] is not None:    # rebuild the layers so edited material rules apply on a re-run
        ctx = S['ctx']
        j, skipped = live.jobs_from_api(S['jr'], ctx['lams'], ctx['inside'], ctx['sap_po'], rules)
        _set(jobs_raw=j, skipped=skipped)
    _set(jobs_raw=RU.add_allowance(S['jobs_raw'], rules))      # + extra metres per layer (printing / other)
    _set(step='Checking the data')
    jobs, ji = inputs.prepare_jobs(S['jobs_raw'])
    stock, si = inputs.prepare_stock(S['stock_raw'])
    store.audit('data_loaded', {'source': S['source'], 'job_rows': len(S['jobs_raw']), 'jobs_used': len(jobs),
                                'stock_rows': len(S['stock_raw']), 'stock_used': len(stock)})
    if jobs.empty:
        _set(status='error', step='', message='No usable open-job rows — see the data check.', jobs=jobs, stock=stock,
             ji=ji, si=si, out=None, finished=time.time())
        return
    _set(step='Distributing the stock over the open jobs (OR-Tools)')
    C.SUPPLIER_WIDTHS[:] = []
    C.EDGE_TRIM_MM = int(st['edge_mm']) if st['no_waste'] else None
    C.ONE_CUT_PER_ROLL = bool(st['one_cut'])
    C.MAX_LANES = int(st['max_lanes'])
    lams = (S['ctx'] or {}).get('lams') or {k: 0.0 for k in stock.mat_key.unique() if '+' in str(k)}
    jobs, res, tree, info = RU.plan(jobs, stock, base, dict(st['weights']), rules, lams, step=lambda t: _set(step=t))
    store.audit('optimiser_run', {'source': S['source'], 'materials': len(res), 'weights': st['weights'],
                                  'edge_mm': st['edge_mm'], 'no_waste': st['no_waste'], 'one_cut': st['one_cut'],
                                  'rules': rules, 'structures_made': int(tree.made.sum()), 'china_relaxed': info['relaxed']})
    _set(step='Preparing the results')
    out = results(res, jobs, stock, base, alloc=info.pop('alloc', None))
    _set(status='ready', step='', message='', jobs=jobs, stock=stock, ji=ji, si=si, out=out, res=res, buy={},
         tree=tree, rule_info=info, finished=time.time())


def start_sync(source='api', n_demo=150):
    with LOCK:
        if S['status'] == 'running':
            return False
        S.update(status='running', step='Starting', message='', started=time.time())
    threading.Thread(target=_sync, args=(source, n_demo), daemon=True).start()
    return True


def start_run(settings):
    with LOCK:
        if S['status'] == 'running' or S['jobs_raw'] is None:
            return False
        S['settings'] = {**S['settings'], **{k: v for k, v in settings.items() if k in DEFAULT_SETTINGS}}
        S.update(status='running', step='Starting', message='', started=time.time())

    def go():
        try:
            _run()
        except Exception as e:
            traceback.print_exc()
            _set(status='error', step='', message=f'{type(e).__name__}: {e}', finished=time.time())
    threading.Thread(target=go, daemon=True).start()
    return True


# ------------------------------------------------------------------ results
def _rest_of_roll(al, fs):
    from phase2.flows import due_map, po_due
    due = due_map(al)
    lane_jobs = (fs.groupby(['batch_no', 'pattern', 'required_width']).job_no
                 .agg(lambda v: ', '.join(po_due(j, due.get(j)) for j in dict.fromkeys(v.astype(str)))).to_dict()) if len(fs) else {}

    def rest(r):
        if r.covered != 'From stock':
            return ''
        others = [f"{w:g} mm → {jb}" for (b_, p_, w), jb in lane_jobs.items()
                  if b_ == r.batch_no and p_ == r.pattern and w != r.required_width]
        if r.lanes_of_job_width and r.lanes_of_job_width > 1:
            others.insert(0, f"{int(r.lanes_of_job_width) - 1} more lane(s) of {r.required_width:g} mm for this width")
        if r.trim_mm and r.trim_mm > 0:
            others.append(f"{r.trim_mm:g} mm " + ('edge trim (waste)' if r.trim_mm < C.MIN_USABLE_MM else 'roll back to store'))
        return ' · '.join(others) if others else 'nothing — whole roll used'
    return al.apply(rest, axis=1) if len(al) else pd.Series(dtype=str)


def results(res, jobs, stock, base, alloc=None):
    """alloc = (rows, back) from the plan when it already distributed this same result (saves solving it twice)."""
    sm = O.scenario_summary(res, 'S', base)
    cmp_ = O.compare(sm)
    al, back = alloc if alloc is not None else O.stock_allocation(res, jobs)
    al, back = al.copy(), back.copy()
    if len(al):
        # metres (KG -> metre): required = required kg at the job width; issued = kg issued at the width issued
        # (a roll used as it is: its own width; a slit lane: the lane width plus its share of the trim)
        al['gsm'] = al.material.map({m: inputs.gsm_of(m) for m in al.material.unique()})
        al['required_m'] = [inputs.metres(k, w, g_) for k, w, g_ in zip(al.required_kg, al.required_width, al.gsm)]
        iw = al.required_width * (al.issue_kg / al.required_kg).where(al.required_kg > 0)
        al['issue_width'] = iw
        al['issue_m'] = [inputs.metres(k, w, g_) if c == 'From stock' else np.nan
                         for k, w, g_, c in zip(al.issue_kg, iw, al.gsm, al.covered)]
    out = {'sm': sm, 'cmp': cmp_, 'al': al, 'back': back, 'rolls': [], 'metrics': {}}
    so = {m: r['stock_only'] for m, r in res.items() if r['stock_only'] is not None}
    short = sum(r['unmet_kg'] for r in so.values())
    short_rows = [{'material': m, 'required_width': w_, 'short_kg': k} for m, r in so.items()
                  for w_, k in r['unmet_by_w'].items() if k > 0.05]
    jst, bst = stock[stock.roll_type == 'Jumbo'], stock[stock.roll_type == 'Baby']
    rw = jobs.req_w.dropna()
    pos = {'layers': len(jobs), 'jobs': int(jobs.job_no.nunique()), 'required_kg': float(jobs.required_kg.sum()),
           'w_min': float(rw.min()) if len(rw) else None, 'w_max': float(rw.max()) if len(rw) else None,
           'w_sizes': int(rw.nunique()), 'jumbo_kg': float(jst.free_kg.sum()), 'jumbo_rolls': len(jst),
           'baby_kg': float(bst.free_kg.sum()), 'baby_rolls': len(bst), 'short_kg': float(short), 'short_sizes': len(short_rows)}
    out['position'] = pos
    out['short'] = pd.DataFrame(short_rows)
    if al.empty:
        return out
    fs = al[al.covered == 'From stock'].copy()
    ns = al[al.covered != 'From stock']
    al = al.assign(rest_of_roll=_rest_of_roll(al, fs))
    out['al'] = al
    waste = fs[fs.trim_type.str.startswith('Waste')]
    rem = fs[fs.trim_type.str.startswith('Reusable')]
    ch = fs.groupby(fs.choice.str[:3]).agg(kg=('required_kg', 'sum'), rolls=('batch_no', 'nunique'))
    issued = float(fs.issue_kg.sum())
    w_kg = float(waste.trim_kg.sum())
    hm = sm.set_index('material')
    per = fs.groupby('material').agg(issue=('issue_kg', 'sum'))
    per['waste'] = waste.groupby('material').trim_kg.sum().reindex(per.index).fillna(0)
    per['h'] = hm.hist_qty_pct.reindex(per.index)
    new = per[per.h.isna()]           # films never slit before: no past figure to compare with
    per = per[per.h.notna()]
    h_kg = float((per.issue * per.h).sum() / per.issue.sum()) if per.issue.sum() else None
    a_kg = float(per.waste.sum() / per.issue.sum()) if per.issue.sum() else None
    out['per'] = per.assign(slit=hm.hist_slit_pct.reindex(per.index), wider=hm.hist_extra_pct.reindex(per.index),
                            now=per.waste / per.issue, share=per.issue / per.issue.sum()).reset_index().sort_values('issue', ascending=False)
    req_all = float(al.required_kg.sum())
    out['metrics'] = {
        'required_kg': req_all, 'jobs': int(jobs.job_no.nunique()),
        'covered_kg': float(fs.required_kg.sum()), 'covered_pct': float(fs.required_kg.sum()) / req_all if req_all else None,
        'issue_kg': issued, 'rolls': int(fs.batch_no.nunique()),
        'waste_kg': w_kg, 'waste_pct': w_kg / issued if issued else None,
        'remnant_kg': float(rem.trim_kg.sum()),
        'not_covered_kg': float(ns.required_kg.sum()), 'not_covered_layers': int(ns.job_no.nunique()),
        'choice1_kg': float(ch.kg.get('1st', 0.0)), 'choice1_rolls': int(ch.rolls.get('1st', 0)),
        'choice2_kg': float(ch.kg.get('2nd', 0.0)), 'choice2_rolls': int(ch.rolls.get('2nd', 0)),
        'hist_pct': h_kg, 'now_pct': a_kg, 'hist_materials': len(per), 'edge_mm': C.EDGE_TRIM_MM,
        'all_materials': len(per) + len(new), 'new_materials': len(new), 'new_names': list(new.index),
        'new_issue_kg': float(new.issue.sum()), 'new_waste_kg': float(new.waste.sum()),
        'new_pct': float(new.waste.sum() / new.issue.sum()) if new.issue.sum() else None,
        'multi_cut_rolls': 0,
    }
    rolls = _roll_flows(al, back, fs)
    out['metrics']['multi_cut_rolls'] = sum(1 for r in rolls if len(r['cuts']) > 1)
    out['rolls'] = rolls
    return out


def roll_detail(batch_no):
    out = S['out']
    r = next((x for x in (out or {}).get('rolls', []) if x['batch_no'] == batch_no), None)
    if r is None:
        return None
    seg, rows = [], []
    for i, cu in enumerate(r['cuts'], 1):
        x = 0.0
        jobs_w = cu['rows'].groupby('required_width').job_no.apply(lambda v: ', '.join(dict.fromkeys(v.astype(str)))).to_dict()
        for w in cu['lanes']:
            seg.append({'cut': i, 'x': x, 'w': w, 'label': f"{w:g}", 'to': f"PO {jobs_w[w]}" if w in jobs_w else 'Store',
                        'kind': 'po' if w in jobs_w else 'store'})
            x += w
        if cu['trim'] > 0:
            seg.append({'cut': i, 'x': x, 'w': cu['trim'], 'label': f"{cu['trim']:g}",
                        'to': 'Waste' if cu['trim'] < C.MIN_USABLE_MM else 'Store',
                        'kind': 'waste' if cu['trim'] < C.MIN_USABLE_MM else 'store'})
        where = r['where_next'].split(' | ')
        note_for = lambda w: next((t.split(': ', 1)[1] for t in where if t.startswith(f'{w:g} mm')), '')
        for t in cu['rows'].itertuples():
            rows.append({'cut': i, 'piece': t.required_width, 'goes_to': f'PO {t.job_no}', 'due': t.delivery_date, 'fg_name': t.fg_name,
                         'layer_name': t.layer_name, 'material': t.material, 'job_needs': t.required_width,
                         'required_kg': t.required_kg, 'issue_kg': t.issue_kg, 'kind': 'po',
                         'note': f"Roll {t.roll_width:g} mm cut as {cu['pattern']}"})
        for b in (cu['back'].itertuples() if len(cu['back']) else []):
            rows.append({'cut': i, 'piece': b.width, 'goes_to': 'Store (extra lane)', 'fg_name': '-', 'layer_name': '-',
                         'material': r['material'], 'job_needs': None, 'required_kg': None, 'issue_kg': b.issue_kg,
                         'kind': 'store', 'note': note_for(b.width)})
        if cu['trim'] > 0:
            rem = cu['trim'] >= C.MIN_USABLE_MM
            rows.append({'cut': i, 'piece': cu['trim'], 'goes_to': 'Store (reusable roll)' if rem else 'Waste (edge trim)',
                         'fg_name': '-', 'layer_name': '-', 'material': r['material'], 'job_needs': None, 'required_kg': None,
                         'issue_kg': float(cu['rows'].trim_kg.sum()), 'kind': 'store' if rem else 'waste',
                         'note': note_for(cu['trim']) if rem else f"Below {C.MIN_USABLE_MM} mm — cannot be reused"})
    if r.get('unslit_kg', 0) > 0.05:
        rows.append({'cut': None, 'piece': r['roll_width'], 'goes_to': 'Store (rest of the roll, not slit)', 'fg_name': '-',
                     'layer_name': '-', 'material': r['material'], 'job_needs': None, 'required_kg': None,
                     'issue_kg': r['unslit_kg'], 'kind': 'unslit',
                     'note': f"Only part of the roll's length is needed; the rest stays a {r['roll_width']:g} mm roll"})
    info = {k: v for k, v in r.items() if k != 'cuts'}
    info['n_cuts'] = len(r['cuts'])
    return core.clean({'info': info, 'segments': seg, 'flow': rows})


def _txt(v, d=0):
    return '-' if v is None or pd.isna(v) else f'{v:,.{d}f}'


def _allocs(al, jn, ln, mat):
    """Stock rolls given to one row (job + layer + film) and the kg they cover."""
    if al is None or not len(al):
        return [], 0.0
    a = al[(al.job_no.astype(str) == str(jn)) & (al.layer_no == int(ln)) & (al.material == mat)]
    fs = a[a.covered == 'From stock']
    out = [{'batch_no': x.batch_no, 'roll_type': x.roll_type, 'roll_width': x.roll_width, 'wider_by': x.wider_by_mm,
            'pattern': x.pattern, 'required_kg': x.required_kg, 'issue_kg': x.issue_kg, 'stock_kg': x.roll_free_kg,
            'trim_kg': x.trim_kg, 'trim_type': x.trim_type, 'choice': x.choice, 'rest': getattr(x, 'rest_of_roll', ''),
            'issue_m': getattr(x, 'issue_m', None), 'issue_width': getattr(x, 'issue_width', None),
            # kg of the roll that is this job's width: roll kg x (lanes of this width x width) / roll width
            'lanes': int(x.lanes_of_job_width) if pd.notna(x.lanes_of_job_width) else 1,
            'strip_kg': (x.roll_free_kg * (x.lanes_of_job_width if pd.notna(x.lanes_of_job_width) else 1) * x.required_width
                         / x.roll_width) if pd.notna(x.roll_width) and x.roll_width else None}
           for x in fs.itertuples()]
    return out, float(fs.required_kg.sum()) if len(fs) else 0.0


def _short_reason(mat, width, al):
    """Why a layer is short when rolls of its film exist: the rolls wide enough that still hold film, and why they
    were not cut for it (the strip left over would be waste, or the film is promised to other jobs)."""
    st = S.get('stock')
    if st is None or width is None or pd.isna(width):
        return ''
    fs = al[al.covered == 'From stock'] if al is not None and len(al) else al
    used = fs.groupby('batch_no').issue_kg.sum() if fs is not None and len(fs) else pd.Series(dtype=float)
    c = st[(st.mat_key == mat) & (st.width >= width)]
    if c.empty:
        return f'No roll of this film {width:g} mm or wider is in the store.'
    left = (c.free_kg - c.batch_no.map(used).fillna(0)).clip(lower=0)
    c = c.assign(left=left)
    blocked, free = [], []
    for x in c[c.left > 0.5].sort_values('width').itertuples():
        n = int(x.width // width)
        ok = any((x.width - k * width) <= (C.EDGE_TRIM_MM or 0) or (x.width - k * width) >= C.MIN_USABLE_MM for k in range(1, n + 1))
        (free if ok else blocked).append(x)
    parts = []
    if blocked:
        b = ', '.join(f"{x.width:g} mm ({x.left:.0f} kg)" for x in blocked[:4])
        parts.append(f"Rolls {b} are in the store, but cutting {width:g} mm from them leaves a strip of "
                     f"{C.EDGE_TRIM_MM + 1:g}–{C.MIN_USABLE_MM - 1:g} mm that can only be thrown away (rule: at most "
                     f"{C.EDGE_TRIM_MM:g} mm edge trim).")
    if free:
        parts.append('Rolls ' + ', '.join(f"{x.width:g} mm ({x.left:.0f} kg)" for x in free[:4])
                     + ' are kept for other jobs.')
    if not parts:
        parts.append('The rolls of this film that are wide enough are already used for other jobs.')
    return ' '.join(parts)


def _notes(r):
    try:
        return json.loads(getattr(r, 'notes', None) or '[]')
    except (TypeError, ValueError):
        return []


def _relaxed(jn, mat, allocs):
    """Urgent China PET job cut with more waste than the usual rule allows."""
    for x in (S.get('rule_info') or {}).get('relaxed', []):
        if x['material'] == mat and str(jn) in x['jobs'] and any(str(a.get('trim_type', '')).startswith('Waste') for a in allocs):
            return True
    return False


def _make(jn, rid, al):
    """How a structure the store cannot cover is made: its films (or a foil structure) with the stock rolls cut for
    them. made_kg = structure kg the films on hand can make (limited by the film with the least)."""
    tree = S.get('tree')
    if tree is None or rid is None or not len(tree):
        return None
    me = tree[tree.rid == rid]
    if me.empty or float(me.sent_kg.iloc[0]) <= 0.05:
        return None

    def node(r):
        allocs, cov = _allocs(al, jn, r.layer_no, r.mat_key)
        kids = [node(k) for k in tree[tree.parent_rid == r.rid].itertuples()]
        sent = float(r.sent_kg)
        frac_k = min((k['frac'] for k in kids), default=0.0)
        need = float(r.need_kg)
        got = cov + sent * frac_k
        gsm_ = inputs.gsm_of(r.mat_key)
        return {'covers': r.layers_covered, 'material': r.material_as_given, 'material_key': r.mat_key,
                'gsm': gsm_, 'need_m': inputs.metres(float(r.need_kg), r.req_w, gsm_),
                'structure': bool(r.is_structure), 'need_kg': need, 'from_store_kg': cov, 'made_kg': sent * frac_k,
                'sent_kg': sent, 'covered_kg': got, 'frac': min(1.0, got / need) if need > 0 else 1.0,
                'short_kg': max(need - got, 0.0), 'allocs': allocs, 'notes': _notes(r), 'parts': kids,
                'relaxed': _relaxed(jn, r.mat_key, allocs)}

    root = node(next(me.itertuples()))
    return {'kg': root['sent_kg'], 'made_kg': root['made_kg'], 'parts': root['parts']}


def job_cards():
    """Job by job: the film each layer needs (from the API structure), the width and kg worked out with the company
    rules, and the stock rolls allocated to it. Built only from figures already calculated; nothing new is assumed."""
    import math
    raw, jobs, out = S['jobs_raw'], S['jobs'], S['out']
    if raw is None or out is None:
        return None
    al = out['al']
    probs = {}
    if S['ji'] is not None and len(S['ji']):
        for r in S['ji'].itertuples():   # row numbers are 1-based positions in jobs_raw
            probs[int(r.row) - 1] = r.problem
    ok_keys = set(zip(jobs.job_no.astype(str), jobs.layer_no.astype(int))) if len(jobs) else set()
    req_w = {(str(j.job_no), int(j.layer_no)): j.req_w for j in jobs.itertuples()} if len(jobs) else {}
    hdr = S['jr'].set_index(S['jr']['PO No.'].astype(str)) if S['jr'] is not None else None
    cards = {}
    for i, r in enumerate(raw.itertuples()):
        jn = str(r.job_no)
        c = cards.get(jn)
        if c is None:
            h = hdr.loc[jn] if hdr is not None and jn in hdr.index else None
            if isinstance(h, pd.DataFrame):
                h = h.iloc[0]
            c = cards[jn] = {'job_no': jn, 'fg_name': r.fg_name, 'customer': r.customer, 'fg_code': r.fg_code,
                             'due': r.delivery_date, 'status': r.priority, 'po_status': r.po_status,
                             'rm_ready': getattr(r, 'rm_ready', None), 'b2b': r.b2b, 'order_qty': getattr(r, 'order_qty', None),
                             'open_pct': getattr(r, 'open_pct', None), 'structure': r.structure, 'layers': []}
        ln = int(r.layer_no)
        w = req_w.get((jn, ln))
        if w is None or pd.isna(w):
            w = r.required_width
        if w is None or pd.isna(w):   # row not planned (e.g. under 200 mm): still show the width the rule gives
            w = inputs.required_width(ln, r.b2b, r.inside_b2b)
        if ln == 1:
            how = (f'B2B {_txt(r.b2b)} mm, rounded up to the next 10 = {_txt(w)} mm' if str(r.width_note).startswith('Printing rule')
                   else f'Width from the ERP job card ({_txt(r.api_width)} mm) - B2B missing')
        elif str(r.width_note).startswith('Barrier/sealant rule') and pd.notna(r.inside_b2b):
            how = (f'Inside B2B {_txt(r.inside_b2b)} mm ({r.inside_src}), rounded up to the next 10 = '
                   f'{math.ceil(r.inside_b2b / 10) * 10:g}, + 10 = {_txt(w)} mm')
        else:
            how = f'Width from the ERP job card ({_txt(r.api_width)} mm) - B2B missing'
        base_kg = getattr(r, 'base_kg', r.material_layer_kg)
        full = base_kg / (r.open_pct / 100) if r.open_pct else np.nan
        kn = getattr(r, 'kg_note', 'erp')
        kg_how = ((f'Paper: {kn} = {_txt(full, 2)} kg (the ERP gives no weight for paper) x ' if kn not in ('erp', None) else
                   f'Layer weight {_txt(full, 2)} kg x ') + f'{_txt(r.open_pct)}% of the order still open')
        ext_m, ext_kg = getattr(r, 'allowance_m', 0) or 0, getattr(r, 'allowance_kg', 0) or 0
        if ext_kg > 0:
            if ln == 1 and getattr(r, 'allowance_steps', 0):
                kg_how += (f' = {_txt(base_kg, 1)} kg ({_txt(getattr(r, "allowance_base_m", np.nan))} m), + {_txt(RU.load().get("printing_extra_add_m"))} m for every full {_txt(RU.load().get("printing_extra_every_m"))} m'
                           f' = {_txt(ext_m)} m extra ({_txt(ext_kg, 1)} kg)')
            else:
                kg_how += (f' = {_txt(base_kg, 1)} kg, + {_txt(ext_m)} m extra for {"printing" if ln == 1 else "this layer"}'
                           f' ({_txt(ext_kg, 1)} kg)')
        allocs, cov = _allocs(al, jn, ln, r.material)
        why_nc = ''             # why part of the layer is not covered: no stock, or more than the allowed rolls would be needed
        if al is not None and len(al) and 'not_covered_why' in al:
            nc_ = al[(al.job_no.astype(str) == jn) & (al.layer_no == ln) & (al.material == r.material) & (al.covered != 'From stock')]
            why_nc = str(nc_.not_covered_why.dropna().iloc[0]) if len(nc_) and nc_.not_covered_why.notna().any() else ''
            if why_nc.startswith('Not enough stock') and len(nc_):
                why_nc = _short_reason(r.material, w, al) or why_nc
        need = float(r.required_kg) if pd.notna(r.required_kg) else None
        make = _make(jn, getattr(r, 'rid', None), al)
        if make:
            cov = min(need or 0.0, cov + make['made_kg'])
        problem = probs.get(i) if (jn, ln) not in ok_keys else None
        if problem:
            state = 'Problem'
        elif need and cov >= need - 0.05:
            state = 'Covered'
        elif cov > 0.05:
            state = 'Partly covered'
        else:
            state = 'Not in stock'
        gsm = inputs.gsm_of(r.material)
        c['layers'].append({'make': make, 'notes': _notes(r), 'relaxed': _relaxed(jn, r.material, allocs),
                            'gsm': gsm, 'required_m': inputs.metres(need, w, gsm), 'issued_m': sum(a['issue_m'] or 0 for a in allocs),
                            'layer_no': ln, 'covers': r.layers_covered, 'layer_name': r.layer_name, 'material': r.material_as_given,
                            'structure': bool(getattr(r, 'is_structure', False) == True),  # noqa: E712 — numpy bool / NaN safe
                            'material_key': r.material, 'required_width': w, 'width_how': how, 'required_kg': need, 'kg_how': kg_how,
                            'covered_kg': cov, 'short_kg': max((need or 0) - cov, 0.0), 'issue_kg': sum(a['issue_kg'] for a in allocs),
                            'allocs': allocs, 'state': state, 'problem': problem, 'not_covered_why': why_nc,
                            'max_rolls': C.MAX_ROLLS_PER_JOB})
    sk = S['skipped']
    sap_issued = {}                 # film already issued to each job, from the live SAP file (kg per layer type)
    try:
        spf, _ = sap.get()
        if spf is not None:
            for x in spf.itertuples():
                sap_issued[str(x.po_no).replace('.0', '')] = {
                    'printing': x.iss_print, 'barrier': x.iss_barrier, 'sealant': x.iss_sealant, 'last': x.last_issue}
    except Exception:
        sap_issued = {}
    for jn, c in cards.items():
        st_ = [l['state'] for l in c['layers']]
        c['state'] = ('Ready from stock' if all(x == 'Covered' for x in st_) else
                      'Nothing in stock' if all(x in ('Not in stock', 'Problem') for x in st_) else 'Partly from stock')
        c['required_kg'] = sum(l['required_kg'] or 0 for l in c['layers'])
        c['covered_kg'] = sum(l['covered_kg'] for l in c['layers'])
        c['skipped'] = (sk[sk.job_no.astype(str) == jn][['layer_no', 'reason', 'material', 'layer_name', 'stage']]
                        .fillna('').astype(str).to_dict('records') if sk is not None and len(sk) else [])
        c['sap_issued'] = sap_issued.get(jn)
    lst = sorted(cards.values(), key=lambda c: (pd.Timestamp(c['due']) if pd.notna(c['due']) else pd.Timestamp.max, c['job_no']))
    counts = {k: sum(1 for c in lst if c['state'] == k) for k in ('Ready from stock', 'Partly from stock', 'Nothing in stock')}
    return core.clean({'jobs': lst, 'counts': counts})


def rolls_frame():
    out = S['out'] or {}
    rs = pd.DataFrame([{k: v for k, v in r.items() if k != 'cuts'} for r in out.get('rolls', [])])
    return rs.sort_values(['material', 'roll_width', 'batch_no']) if len(rs) else rs


def history_rows(base):
    hk, hm_ = base['extra_pct'], base['extra_mm_pct']
    return [
        {'measure': 'Slitting waste (baby rolls < 200 mm)', 'kg': base['qty_pct'], 'mm': base['width_pct'],
         'how': 'kg: waste kg ÷ kg slit · mm: width of rolls < 200 mm ÷ jumbo mm of each roll, rolls counted by kg'},
        {'measure': 'Issued wider than the layer needs', 'kg': hk, 'mm': hm_,
         'how': 'kg: extra kg ÷ kg issued · mm: extra mm ÷ roll width mm of each roll, rolls counted by kg'},
        {'measure': 'Total film lost', 'kg': base['qty_pct'] + hk, 'mm': base['width_pct'] + hm_, 'how': 'slitting + issued wider'},
    ]


def state():
    raw, T, R, base = core.need_p1()
    with LOCK:
        s = dict(S)
    out = s['out']
    d = {'status': s['status'], 'step': s['step'], 'message': s['message'], 'started': s['started'], 'finished': s['finished'],
         'source': s['source'], 'settings': s['settings'], 'api_configured': C.api_configured(),
         'last_sync': store.last_sync(), 'notes': s['notes'], 'ls_error': s['ls_error'],
         'history': core.clean(history_rows(base)), 'synced': s['jobs_raw'] is not None,
         'report_ids': {'jobs': C.JOBS_REPORT_ID, 'stock': C.STOCK_REPORT_ID, 'label_sleeve': C.LABEL_SLEEVE_REPORT_ID},
         'min_usable_mm': C.MIN_USABLE_MM}
    if s['sr'] is not None:
        d['overview'] = core.clean(overview(s['jr'], s['lsr'], s['sr']))
    if s['ji'] is not None:
        d['data_check'] = {
            'jobs_used': len(s['jobs']), 'jobs_rows': len(s['jobs_raw']), 'stock_used': len(s['stock']),
            'stock_rows': len(s['stock_raw']),
            'job_problems': core.records(s['ji'].groupby('problem').size().rename('rows').reset_index()) if len(s['ji']) else [],
            'stock_problems': core.records(s['si'].groupby('problem').size().rename('rows').reset_index()) if len(s['si']) else []}
    if s['skipped'] is not None and len(s['skipped']):
        sk = s['skipped'].groupby('reason').job_no.agg(['count', lambda v: ', '.join(v.astype(str).unique()[:15])])
        d['skipped'] = core.records(sk.set_axis(['rows', 'jobs'], axis=1).reset_index())
    if out is not None:
        d['metrics'] = core.clean(out['metrics'])
        d['position'] = core.clean(out['position'])
    return d


# ------------------------------------------------------------------ plans
def save_plan(who):
    out = S['out']
    if out is None:
        return None
    return store.save_plan({'scenario': 'Stock only (no purchase)', 'source': S['source'], 'weights': S['settings']['weights'],
                            'supplier_widths': [], 'comparison': core.clean(out['cmp']),
                            'summary': core.records(out['sm']), 'cutting': [], 'allocation': core.records(out['al'])}, who)


def plans_frame():
    pl = store.plans()
    return pd.DataFrame([{k: p.get(k) for k in ('plan_id', 'created_at', 'created_by', 'scenario', 'source', 'status', 'status_by')}
                         for p in pl])


def plan_feedback(pid):
    raw, T, R, base = core.need_p1()
    plan = next((p for p in store.plans() if p['plan_id'] == pid), None)
    if plan is None:
        return None
    return feedback.compare_plan(plan, T, R), plan


# ------------------------------------------------------------------ open jobs: B2B / Inside B2B from the live SAP file
def open_widths():
    """Every open production order in the SAP file with the widths its films must be issued at.
    Inside B2B missing in SAP -> latest SAP value of the same FG -> Phase 1 history of the same FG -> B2B - 18 mm."""
    p, _ = sap.get()
    if p is None:
        return None
    p = p.copy()
    try:
        hist = _inside_map(core.need_p1()[1])
    except Exception:
        hist = {}
    est = p.inside_src.str.startswith('Estimated')
    h = p.loc[est, 'fg_code'].map(hist)
    use = est & p.fg_code.map(hist).notna()
    p.loc[use, 'inside_b2b'] = h[use[est]]
    p.loc[use, 'inside_src'] = 'Past orders of this item (BM file)'
    p.loc[use, 'inner_width'] = p.loc[use, 'inside_b2b'].map(lambda v: math.ceil(v / 10) * 10 + 10)
    in_api = set()
    if S.get('jr') is not None and 'PO No.' in S['jr']:
        in_api = set(S['jr']['PO No.'].astype(str).str.strip())
    p['in_planner'] = np.where(p.po_no.isin(in_api), 'Yes', '—' if not in_api else 'No')
    return p


# ------------------------------------------------------------------ what to buy / what structures to make (past use only)
def buy_plan(cover_days=30, months=3):
    """Purchase suggestions from PAST USE ONLY (film is ordered ahead, before any job is open). Needs today's stock
    (from "Make the plan"); worked out on first request and kept until the next run."""
    if S['stock'] is None:
        return None
    key = ('buy', S['finished'], int(cover_days), int(months))
    if key not in S['buy']:
        raw, T, R, base = core.need_p1()
        S['buy'] = {k: v for k, v in S['buy'].items() if k[0] != 'buy'}
        S['buy'][key] = purchase.suggest(S['stock'], base, T, R, S['settings']['weights'], int(cover_days), int(months),
                                         res=S['res'])
        store.audit('buy_suggested', {'cover_days': int(cover_days), 'months': int(months),
                                      'films': S['buy'][key]['totals']['films']})
    return S['buy'][key]


def structure_plan(cover_days=30, months=3):
    """Structures (ready-made laminates) to make in bulk and keep in the store, from past use and past lamination."""
    if S['stock'] is None:
        return None
    key = ('struct', S['finished'], int(cover_days), int(months))
    if key not in S['buy']:
        from phase2 import structures
        raw, T, R, base = core.need_p1()
        S['buy'] = {k: v for k, v in S['buy'].items() if k[0] != 'struct'}
        S['buy'][key] = structures.suggest(S['stock'], base, T, R, S['settings']['weights'], int(cover_days), int(months),
                                           jobs=S['jobs'], al=(S['out'] or {}).get('al'))
        store.audit('structures_suggested', {'cover_days': int(cover_days), 'months': int(months),
                                             'structures': S['buy'][key]['totals']['structures']})
    return S['buy'][key]
