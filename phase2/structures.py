"""Structures to make in bulk and keep in the store, from PAST patterns only.

A structure is a ready-made laminate ('+' in the name, e.g. 12 mic METPET + 75 mic Natural LDPE). It cannot be made on the
day a job needs it, so it is made ahead, kept in the store, and the open jobs are then allocated from the store.
For every structure the plant has made before (it is the output of past lamination orders) and that jobs use regularly:

  how much   - past use by jobs per month (last full months of the history file) for the next `cover_days`, less the
               structure the store holds today (only rolls wide enough for the usual jobs count);
  which width - the jumbo width to laminate at: tested by cutting each width for the usual past job widths, the least
               waste wins (minimum wastage first). Widths this structure was laminated / slit at before come first
               (tier 0); then widths at which every film of the structure is bought (tier 1). A width neither is true
               for is never suggested: the films would not be there;
  films      - the films to laminate, in the share of their GSM, and how much of each the store has at that width.

Open jobs are NOT what sizes this list (they only appear as an information line). Past use is."""
import math
import re

import numpy as np
import pandas as pd

from . import config as C
from . import optimizer as O
from . import purchase as P
from .inputs import gsm_of
from .live import canon

JUMBO_MM = 600       # a laminate made for stock is a jumbo; narrower laminates were made for one job
TIE_PP = P.TIE_PP


# ---------------------------------------------------------------- past lamination
def lamination_history(T):
    """One row per past lamination order that made a structure: date, structure key, width laminated (mm), kg made."""
    c = T['conv']
    lam = c[c.type.astype(str).str.startswith('Lamination')].copy()
    lam['key'] = lam.out_material.map(canon)
    lam = lam[lam.key.str.contains(r'\+', regex=True)]

    def widest(s):
        v = [float(x) for x in str(s).split('+') if re.fullmatch(r'\s*\d+(\.\d+)?\s*', x)]
        return max(v) if v else np.nan
    ow = lam.out_widths.map(widest)
    lam['width'] = np.where(pd.to_numeric(lam.W, errors='coerce').notna(), pd.to_numeric(lam.W, errors='coerce'), ow)
    lam['date'] = pd.to_datetime(lam.po_date, errors='coerce')
    lam['kg'] = pd.to_numeric(lam.out_kg, errors='coerce')
    return lam[['conv_po', 'date', 'key', 'width', 'kg']].reset_index(drop=True)


def _parts(key):
    return [p.strip() for p in str(key).split(' + ') if p.strip()]


def _film_widths(grn, film):
    """{width: number of GRN rolls} a film has been bought at before."""
    g = grn[grn.mat == film]
    return {int(k): int(v) for k, v in g.width.dropna().astype(int).value_counts().items()}


def _open_jobs(mat, jobs, al):
    """Open jobs that need this structure: one line per job with its width, kg, and the kg the store cannot cover."""
    if jobs is None or not len(jobs):
        return None
    jm = jobs[jobs.mat_key == mat]
    if not len(jm):
        return None
    nc = {}
    if al is not None and len(al):
        a = al[(al.material == mat) & (al.covered != 'From stock')]
        nc = a.groupby(a.job_no.astype(str)).required_kg.sum().to_dict()
    lst = []
    for j, g in jm.groupby(jm.job_no.astype(str)):
        lst.append({'job_no': j, 'due': g.delivery_date.min(), 'width': float(g.req_w.max()), 'kg': float(g.required_kg.sum()),
                    'short_kg': float(nc.get(j, 0.0)), 'fg_name': str(g.fg_name.iloc[0]) if 'fg_name' in g else ''})
    lst.sort(key=lambda x: (x['due'] if pd.notna(x['due']) else pd.Timestamp.max))
    return {'jobs': len(lst), 'kg': float(jm.required_kg.sum()), 'not_covered_kg': float(sum(nc.values())), 'list': lst}


def ranking(u, stock, jobs=None, al=None, months=3):
    """Every structure jobs used, ranked: how often (all history), recent use, trend, expected use next month, store,
    open jobs. Expected next month = average of the last `months` months x trend (last 3 months vs the 3 before),
    the trend capped between 0.5x and 2x."""
    x = u[(u.use == 'Job') & u.mat.str.contains(r'\+', regex=True)].copy()
    if x.empty:
        return []
    end = x.date.max()
    m = x.date.dt.to_period('M')
    full = m.max() - 1 if x.date.max() < (x.date.max() + pd.offsets.MonthEnd(0)) else m.max()   # last full month
    out = []
    for mat, g in x.groupby('mat'):
        if len(_parts(mat)) != 2:      # 3-film laminates are almost never made in-house
            continue
        gm = g.groupby(g.date.dt.to_period('M')).kg.sum()
        last = sum(gm.get(full - i, 0.0) for i in range(months)) / months
        prev = sum(gm.get(full - months - i, 0.0) for i in range(months)) / months
        trend = (last / prev) if prev > 0 else (2.0 if last > 0 else 1.0)
        nxt = last * min(max(trend, 0.5), 2.0)
        stk = float(stock[stock.mat_key == mat].free_kg.sum()) if stock is not None else 0.0
        oj = _open_jobs(mat, jobs, al)
        out.append({'material': mat, 'name': P.pretty(mat), 'orders': int(g.po.nunique()), 'kg': float(g.kg.sum()),
                    'first': g.date.min(), 'last_used': g.date.max(), 'per_month': last, 'prev_per_month': prev,
                    'trend': trend, 'next_month': nxt, 'stock_kg': stk, 'days_left': stk / (nxt / 30) if nxt > 0 else None,
                    'open_jobs': oj['jobs'] if oj else 0, 'open_kg': oj['kg'] if oj else 0.0,
                    'open_short_kg': oj['not_covered_kg'] if oj else 0.0,
                    'usual_widths': [int(w) for w in g.groupby('width').kg.sum().sort_values(ascending=False).index[:4]]})
    out.sort(key=lambda r: -r['orders'])
    for i, r in enumerate(out):
        r['rank_past'] = i + 1
    for i, r in enumerate(sorted(out, key=lambda r: -r['next_month'])):
        r['rank_future'] = i + 1
    return out


# ---------------------------------------------------------------- the suggestions
def suggest(stock, base, T, R, weights=None, cover_days=30, months=3, jobs=None, al=None):
    weights = {**C.DEFAULT_WEIGHTS, **(weights or {})}
    u = P.usage(T, R)
    start, end = P.window(u, months)
    made = lamination_history(T)
    in_house = set(made.key)
    w = u[(u.date >= start) & (u.date < end) & (u.use == 'Job') & u.mat.isin(in_house)]
    grn = T['grn'].copy()
    grn['mat'] = grn.item_name.map(canon)
    grn['width'] = pd.to_numeric(grn.width, errors='coerce')

    per = w.groupby('mat').agg(kg=('kg', 'sum'), orders=('po', 'nunique'), months_used=('date', lambda d: d.dt.to_period('M').nunique()))
    per['per_month'] = per.kg / months
    regular = per[(per.months_used >= min(2, months)) & (per.orders >= 3) & (per.per_month >= 20)]

    # open jobs: structure kg the store cannot cover today (by width), and structure kg already planned from the store
    short_w, from_store = {}, {}
    if al is not None and len(al):
        a = al[al.material.astype(str).str.contains(r'\+', regex=True)]
        ns = a[a.covered != 'From stock']
        for (mt, wd), k in ns.groupby(['material', 'required_width']).required_kg.sum().items():
            if k > 0.05:
                short_w.setdefault(mt, {})[float(wd)] = float(k)
        fs = a[a.covered == 'From stock']
        from_store = fs.groupby('material').issue_kg.sum().to_dict()

    # only 2-film structures: 3-film laminates are almost never made in-house
    cands = [m_ for m_ in dict.fromkeys(list(short_w) + list(regular.index)) if len(_parts(m_)) == 2]
    items = []
    for mat in cands:
        pm = float(per.per_month.get(mat, 0.0)) if mat in per.index else 0.0
        orders = int(per.orders.get(mat, 0)) if mat in per.index else 0
        open_short = sum(short_w.get(mat, {}).values())
        # ---- usual job widths of this structure (past use by width)
        hist = w[w.mat == mat].groupby('width').kg.sum()
        hist = hist[(hist.index >= C.MIN_USABLE_MM) & (hist.index <= C.MAX_WIDTH_MM)].sort_values(ascending=False)
        mix = hist[hist.cumsum().shift(fill_value=0) / hist.sum() < 0.9].head(12) if len(hist) else hist
        usual = sorted(set(mix.index) | set(short_w.get(mat, {})))
        if not usual:
            continue
        wmin = float(usual[min(1, len(usual) - 1)])
        stk = stock[stock.mat_key == mat]
        on_hand = float(stk[stk.width >= wmin].free_kg.sum())
        left = max(on_hand - float(from_store.get(mat, 0.0)), 0.0)       # what the store keeps after the open jobs
        target = pm * cover_days / 30 if mat in regular.index else 0.0
        future_kg = max(0.0, target - left)
        make_kg = open_short + future_kg
        if make_kg < 1:
            continue                                   # open jobs covered and the store holds enough for the days chosen
        # widths to cut it for: the open jobs' widths + the usual past widths (future share)
        demand = dict(short_w.get(mat, {}))
        for wd, k in (mix.items() if future_kg > 0 and len(mix) else []):
            demand[float(wd)] = demand.get(float(wd), 0.0) + future_kg * float(k / mix.sum())
        demand = {k: v for k, v in demand.items() if v > 0.01}

        # ---- when / how it was made before
        mh = made[made.key == mat]
        mh_w = mh[mh.width >= JUMBO_MM]
        made_widths = {int(k): int(v) for k, v in mh_w.width.dropna().astype(int).value_counts().items()}
        slit_widths = {int(x): made_widths.get(int(x), 0) + 1 for x in base['jumbo_widths'].get(mat, []) if x >= JUMBO_MM}
        grn_w = {**slit_widths, **made_widths}                                           # tier 0: made / slit at this width before
        films = _parts(mat)
        fw = [_film_widths(grn, f) for f in films]
        both = set.intersection(*[set(d) for d in fw]) if fw and all(fw) else set()
        type_w = {k: min(d[k] for d in fw) for k in both if k >= JUMBO_MM and k not in grn_w}    # tier 1: every film bought at it
        fut = {'w': base.get('hist_widths', {}).get(mat, {}), 'ideal': base.get('ideal_widths', {}).get(mat, set())}
        opts = [o for o in P._width_options(mat, demand, base, weights, fut, grn_w, type_w) if o['tier'] < 2 and o['width'] >= JUMBO_MM]
        t0 = [o for o in opts if o['tier'] == 0]
        t1 = [o for o in opts if o['tier'] == 1]
        best = t0[0] if t0 else (t1[0] if t1 else None)
        alt = t1[0] if (best and best['tier'] == 0 and t1 and t1[0]['waste_pct'] < best['waste_pct'] - 0.0005) else None

        kgmm, kg_src = O.roll_kg_per_mm(base, mat)
        gs = [gsm_of(f) for f in films]
        gtot = sum(gs) if all(pd.notna(g) for g in gs) else np.nan
        lines, why = [], []
        for part in (best['parts'] if best else []):
            W = part['width']
            roll_kg = float(kgmm * W) if pd.notna(kgmm) else np.nan
            kg_p = make_kg * part['share']
            fl = []
            for f, g in zip(films, gs):
                need = kg_p * g / gtot if pd.notna(gtot) else np.nan
                have = float(stock[(stock.mat_key == f) & (stock.width == W)].free_kg.sum())
                fl.append({'film': f, 'name': P.pretty(f), 'gsm': g, 'kg': need, 'in_store_kg': have, 'width': int(W),
                           'metres': need * 1e6 / (W * g) if pd.notna(need) and g else None,
                           'short_kg': max(need - have, 0.0) if pd.notna(need) else None})
            n = math.ceil(kg_p / roll_kg - 1e-9) if pd.notna(roll_kg) and roll_kg > 0 else None
            lines.append({'width': int(W), 'kg': kg_p, 'share': part['share'], 'rolls': n,
                          'metres': kg_p * 1e6 / (W * gtot) if pd.notna(gtot) and gtot else None, 'roll_kg': roll_kg, 'roll_kg_from': kg_src,
                          'whole_kg': n * roll_kg if n else None, 'waste_pct': best['waste_pct'], 'extra_pct': best['extra_pct'],
                          'cut': part['cut'], 'tier': 0 if W in grn_w else 1, 'films': fl, 'mix': bool(best.get('mix'))})
        nb = None
        if alt:
            roll_kg = float(kgmm * alt['width']) if pd.notna(kgmm) else np.nan
            nb = {'width': int(alt['width']), 'waste_pct': alt['waste_pct'], 'extra_pct': alt['extra_pct'], 'cut': alt['cut'],
                  'rolls': math.ceil(make_kg / roll_kg - 1e-9) if pd.notna(roll_kg) and roll_kg > 0 else None,
                  'saves_kg': max(best['waste_pct'] - alt['waste_pct'], 0.0) * make_kg}

        # ---- the story, in plain words
        days = on_hand / (pm / 30) if pm else None
        if open_short > 0:
            why.append(f"Open jobs: {open_short:,.0f} kg of this structure is not in the store for the open jobs.")
        if pm > 0:
            why.append(f"Future jobs: jobs use about {pm:,.0f} kg a month ({orders} job orders in the last {months} months). "
                       f"After the open jobs the store keeps {left:,.0f} kg, so {future_kg:,.0f} kg more covers the next {cover_days} days.")
        if len(mh):
            ws = ', '.join(f'{k} mm ({v}×)' for k, v in sorted(made_widths.items(), key=lambda kv: -kv[1])[:4]) or 'narrow widths only'
            why.append(f"Made before: {len(mh)} lamination orders since {mh.date.min():%b %Y} (last {mh.date.max():%d %b %Y}), "
                       f"usually {mh.kg.median():,.0f} kg each; jumbo widths made: {ws}.")
        for L in lines:
            src = ('a width this structure was made or slit at before; of those it wastes the least' if L['tier'] == 0 else
                   'not made at this width before, but every film of it is bought at this width')
            why.append(f"Make at {L['width']} mm: {src} ({L['waste_pct']:.1%} waste) when cut for the usual job widths "
                       f"({', '.join(f'{x:g}' for x in sorted(demand, reverse=True))} mm), e.g. cut as {L['cut'][0] if L['cut'] else '—'}."
                       + (f" About {L['extra_pct']:.0%} comes back to the store as reusable rolls (200 mm or wider)." if L['extra_pct'] >= 0.005 else ''))
        if not lines:
            why.append("No width this structure was made at before (or that both films are bought at) can be cut for the usual job widths "
                       "without a strip too narrow to reuse: check the width with the planner.")
        short = [(f, L['width']) for L in lines for f in L['films'] if f['short_kg'] and f['short_kg'] > 0.5]
        for f, wd in short:
            why.append(f"Film short: {f['name']} at {wd} mm needs about {f['kg']:,.0f} kg and the store has {f['in_store_kg']:,.0f} kg, "
                       f"so about {f['short_kg']:,.0f} kg more of it must be bought (see “What to buy”).")
        if nb:
            why.append(f"Option B, other width: {nb['width']} mm (not made at before, but every film is bought at it) would waste "
                       f"{nb['waste_pct']:.1%} instead of {best['waste_pct']:.1%}"
                       + (f" (about {nb['saves_kg']:,.0f} kg less waste)" if nb['saves_kg'] >= 1 else '') + '.')

        # ---- open jobs today: information only, never the size of the list
        oj = _open_jobs(mat, jobs, al)
        items.append({'material': mat, 'name': P.pretty(mat), 'films': [P.pretty(f) for f in films], 'lines': lines, 'new_option': nb,
                      'per_month': pm, 'orders': orders, 'target_kg': target, 'open_short_kg': open_short, 'future_kg': future_kg, 'stock_kg': on_hand,
                      'stock_total_kg': float(stk.free_kg.sum()), 'min_width': wmin, 'days': days, 'make_kg': make_kg,
                      'rolls': sum(L['rolls'] for L in lines if L['rolls']) if any(L['rolls'] for L in lines) else None,
                      'rolls_known': all(L['rolls'] for L in lines) if lines else False,
                      'usual_widths': [float(x) for x in sorted(usual, reverse=True)],
                      'made': {'orders': int(len(mh)), 'last': mh.date.max() if len(mh) else None,
                               'median_kg': float(mh.kg.median()) if len(mh) else None,
                               'widths': [{'width': k, 'times': v} for k, v in sorted(made_widths.items(), key=lambda kv: -kv[1])]},
                      'open_jobs': oj, 'short_films': [{'name': f['name'], 'width': wd, 'short_kg': f['short_kg']} for f, wd in short],
                      'why': why})
    # open jobs waiting first, then the one that runs out first
    items.sort(key=lambda x: (x['open_short_kg'] <= 0.05, x['days'] if x['days'] is not None else 1e9, -x['make_kg']))
    tot = {'structures': len(items), 'make_kg': sum(i['make_kg'] for i in items), 'rolls': sum(i['rolls'] or 0 for i in items),
           'films_short': sum(len(i['short_films']) for i in items),
           'films_short_kg': sum(f['short_kg'] for i in items for f in i['short_films']),
           'unknown_rolls': sum(1 for i in items if not i['rolls_known'])}
    rk = ranking(u, stock, jobs, al, months)
    rmap = {r['material']: r for r in rk}
    for i in items:
        r = rmap.get(i['material'])
        i['rank_past'], i['rank_future'] = (r['rank_past'], r['rank_future']) if r else (None, None)
        i['trend'] = r['trend'] if r else None
        i['next_month'] = r['next_month'] if r else None
    tot['open_short_kg'] = sum(r['open_short_kg'] for r in rk)
    tot['open_jobs'] = sum(r['open_jobs'] for r in rk if r['open_short_kg'] > 0.05)
    return {'window': {'from': start, 'to': end - pd.Timedelta(days=1), 'months': months, 'history_to': u.date.max()},
            'cover_days': cover_days, 'items': items, 'totals': tot, 'ranking': rk}


def frame(d):
    """One row per laminate width to make, for the table / CSV download."""
    rows = []
    for i in d['items']:
        for L in (i['lines'] or [None]):
            rows.append({'name': i['name'], 'make_kg': L['kg'] if L else i['make_kg'], 'width': L['width'] if L else None,
                         'rolls': L['rolls'] if L else None, 'per_month': i['per_month'], 'stock_kg': i['stock_kg'], 'days': i['days'],
                         'waste_pct': L['waste_pct'] if L else None, 'cut': ' | '.join(L['cut']) if L else '',
                         'films': '; '.join(f"{f['name']} {f['kg']:,.0f} kg" for f in L['films']) if L else '',
                         'short_films': '; '.join(f"{f['name']} short {f['short_kg']:,.0f} kg" for f in L['films']
                                                  if f['short_kg'] and f['short_kg'] > 0.5) if L else '',
                         'why': ' '.join(i['why'])})
    return pd.DataFrame(rows)
