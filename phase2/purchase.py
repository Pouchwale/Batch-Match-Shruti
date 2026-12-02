"""What to buy, one suggestion per film, in plain words. Worked out from PAST USE ONLY.

Film is ordered ahead of time (IMS), long before a job is open, so the open jobs are not used here at all:
  how much  - past use per month (last full months of the history file) for the next `cover_days`, less the film the store
              holds today (only rolls wide enough for this film's usual jobs count);
  which size - every width the supplier could deliver is tested by cutting it for the usual past width mix of the film.
The width that wastes the least wins (minimum wastage first). A width never bought before is flagged
"ask the supplier", with the least-waste width that was bought before as the fallback.
Two choices per film: A = a size we already buy (least waste of those), B = a new size when it wastes less (aim 0%).
Learning: every film's long-run best sizes are worked out from ALL its past jobs (newer jobs count more: weight halves
every HALF_LIFE_DAYS), again each time the data file is refreshed; each result is kept in phase2_data/size_learning.jsonl
so the page can show how the best size has moved.
Film used at full width before (whole jumbos laminated, >= 800 mm) is bought at those same sizes, uncut.
Structures made in-house ('+' in the name, e.g. METPET + LDPE) are never bought: they have their own module
(phase2/structures.py, "Make structures"). A laminate that is bought and never made here stays in this list.
Past use = film issued to job orders + film laminated in lamination orders (slitting orders are not counted: their baby
rolls are counted when they are issued to the job)."""
import math
import re

import numpy as np
import pandas as pd

from . import config as C
from . import optimizer as O
from .live import canon

_HIST = {}
_LEARN = {}
HALF_LIFE_DAYS = 180    # learning: a job this many days old counts half as much as a job today
LEARN_FILE = C.DATA_DIR / 'size_learning.jsonl'
WHOLE_MM = 800        # past use at this width or wider = a whole jumbo used uncut (laminated at full width)
TIE_PP = 0.001          # widths whose waste differs by less than 0.1 percentage point count as equal


# ---------------------------------------------------------------- past use
def usage(T, R):
    """One row per past issue: issue date (when the film was used), material key, width the use needed (mm), kg, order, use (Job / Lamination)."""
    key = id(T)
    if key in _HIST:
        return _HIST[key]
    f = R['fgi']
    w = pd.to_numeric(f.required_width, errors='coerce')
    a = pd.DataFrame({'date': pd.to_datetime(f.first_issue_date, errors='coerce').fillna(pd.to_datetime(f.po_date, errors='coerce')), 'mat': f.material.map(canon),
                      'width': w.where(w.notna(), f.width), 'kg': f.issued_kg,
                      'po': f['Production Order No'].astype(str), 'use': 'Job'})
    c = T['conv']
    lam = c[c.type.astype(str).str.startswith('Lamination')][['conv_po', 'po_date']]
    ci = T['cin'].merge(lam, left_on='Production Order No', right_on='conv_po')
    ci = ci[ci.is_film.eq(True)]
    b = pd.DataFrame({'date': pd.to_datetime(ci.first_issue_date, errors='coerce').fillna(pd.to_datetime(ci.po_date, errors='coerce')), 'mat': ci.material.map(canon), 'width': ci.width,
                      'kg': ci.issued_kg, 'po': ci['Production Order No'].astype(str), 'use': 'Lamination'})
    u = pd.concat([a, b], ignore_index=True)
    u = u[u.mat.ne('') & (u.kg > 0) & u.date.notna()].copy()
    u['width'] = np.ceil(pd.to_numeric(u.width, errors='coerce') / 10) * 10
    _HIST.clear()
    _HIST[key] = u
    return u


def made_in_house(T):
    """Canonical names of the structures (laminates) this plant makes itself: the output of past lamination orders."""
    c = T['conv']
    lam = c[c.type.astype(str).str.startswith('Lamination')]
    return {k for k in lam.out_material.map(canon) if '+' in str(k)}


def window(u, months):
    """The last `months` full calendar months of the history (a month the file stops part-way through is left out)."""
    last = u.date.max()
    month_end = last + pd.offsets.MonthEnd(0)
    end = (last + pd.Timedelta(days=1)).normalize() if last.normalize() == month_end.normalize() else last.to_period('M').to_timestamp()
    return end - pd.DateOffset(months=months), end


def pretty(key):
    """'12 mic metpet + 90 mic natural ldpe' -> '12 mic METPET + 90 mic Natural LDPE'."""
    s = str(key)
    for a, b in [('allu foil', 'Alu foil'), ('natural ldpe', 'Natural LDPE'), ('milky ldpe', 'Milky LDPE'),
                 ('white metpet', 'White METPET'), ('metpet', 'METPET'), ('matte bopp', 'Matte BOPP'), ('met bopp', 'Met BOPP'),
                 ('pearl bopp', 'Pearl BOPP'), ('gloss bopp', 'Gloss BOPP'), ('matte pet', 'Matte PET'), ('bopp', 'BOPP'),
                 ('bopa', 'BOPA (nylon)'), ('cpp', 'CPP'), ('gsm paper', 'GSM paper')]:
        s = re.sub(rf'\b{a}\b', b, s)
    return re.sub(r'\bpet\b', 'PET', s)


def _fmt(v):
    return f'{v:,.0f}'


# ---------------------------------------------------------------- width choice
def film_type(mat):
    """'75 mic natural ldpe' -> 'natural ldpe' (the film without its thickness)."""
    return re.sub(r'^\s*[\d.]+\s*(mic|micron|gsm)\s*', '', str(mat)).strip()


def _width_options(mat, demand, base, weights, fut, grn_widths, type_widths=None):
    """Every width that can be cut for `demand` {width: kg}, with its waste when bought only for this demand.
    Sizes we already buy come first: tier 0 = this film was bought at this width before, tier 1 = another thickness
    of the same film type was, tier 2 = a new size. Within a tier: least waste -> fewest pieces back to the store ->
    the width bought most often."""
    type_widths = type_widths or {}
    cands, _ = O.candidate_widths(mat, demand, base)
    cands = sorted(set(cands) | {w for w in set(grn_widths) | set(type_widths) if max(demand) <= w <= C.MAX_WIDTH_MM})
    out = []
    for W in cands:
        r = O.solve(demand, [O.Supply(f'Buy {W} mm', float(W), math.inf, True)], weights, hist=fut)
        if r is None or r['unmet_kg'] > 0.5 or not r['input_kg']:
            continue
        use = sorted(r['use'], key=lambda x: -x[3])
        tier = 0 if int(W) in grn_widths else 1 if int(W) in type_widths else 2
        out.append({'width': int(W), 'waste_pct': r['waste_kg'] / r['input_kg'], 'bought': tier < 2, 'tier': tier,
                    'times': grn_widths.get(int(W), 0) if tier == 0 else type_widths.get(int(W), 0),
                    'extra_kg': r['remnant_kg'] + r['surplus_kg'], 'input_kg': r['input_kg'],
                    'extra_pct': (r['remnant_kg'] + r['surplus_kg']) / r['input_kg'],
                    'cut': [re.sub(r'\s+', ' ', O.pattern_text(l, t)) for s_, l, t, kg in use[:3]]})
    for o in out:
        o['parts'] = [{'width': o['width'], 'share': 1.0, 'cut': o['cut']}]
    # When no single size we buy can be cut for every width without waste, several sizes we buy together often can
    # (e.g. 660 mm used uncut for the 660 mm jobs + 1250 mm cut as 530 + 400). Tried with this film's sizes (tier 0),
    # then with the sizes of the same film type too (tier 1).
    for tier, pool in ((0, set(grn_widths)), (1, set(grn_widths) | set(type_widths))):
        pool = sorted(w for w in pool if min(demand) <= w <= C.MAX_WIDTH_MM)
        if len(pool) < 2:
            continue
        r = O.solve(demand, [O.Supply(f'Buy {W} mm', float(W), math.inf, True) for W in pool], weights, hist=fut)
        if r is None or r['unmet_kg'] > 0.5 or not r['input_kg']:
            continue
        by = {}
        for s_, l, t, kg in r['use']:
            by.setdefault(int(s_.width), []).append((kg, re.sub(r'\s+', ' ', O.pattern_text(l, t))))
        if len(by) < 2:
            continue                                  # one size only = the same as a single-width option above
        parts = sorted(({'width': W, 'share': sum(k for k, _ in v) / r['input_kg'],
                         'cut': [c for _, c in sorted(v, reverse=True)[:2]]} for W, v in by.items()), key=lambda p: -p['share'])
        out.append({'width': parts[0]['width'], 'waste_pct': r['waste_kg'] / r['input_kg'], 'bought': True,
                    'tier': max(0 if p['width'] in grn_widths else 1 for p in parts), 'times': 0, 'mix': True,
                    'extra_kg': r['remnant_kg'] + r['surplus_kg'], 'input_kg': r['input_kg'],
                    'extra_pct': (r['remnant_kg'] + r['surplus_kg']) / r['input_kg'], 'cut': parts[0]['cut'], 'parts': parts})
    # sizes we buy first; least waste; one size before a mix of sizes; fewest pieces back to the store; most bought
    out.sort(key=lambda o: (o['tier'], round(o['waste_pct'] / TIE_PP), o.get('mix', False), round(o['extra_pct'] / 0.01),
                            -o['times'], o['extra_kg']))
    return out


def learned(u, mat, base, weights, grn_widths, type_widths):
    """Long-run best roll sizes for one film, learned from all its past cut jobs (newest count most).
    Returns None when the film has too little history (fewer than 5 jobs)."""
    key = (id(u), mat)
    if key in _LEARN:
        return _LEARN[key]
    x = u[(u.mat == mat) & (u.width >= C.MIN_USABLE_MM) & (u.width < WHOLE_MM)]
    out = None
    if x.po.nunique() >= 5:
        age = (u.date.max() - x.date).dt.days.clip(lower=0)
        wgt = x.kg * 0.5 ** (age / HALF_LIFE_DAYS)
        mix = wgt.groupby(x.width).sum().sort_values(ascending=False)
        mix = mix[mix.cumsum().shift(fill_value=0) / mix.sum() < 0.9].head(12)     # widths with 90% of the weight
        demand = {float(k): float(v / mix.sum() * 1000) for k, v in mix.items()}
        opts = _width_options(mat, demand, base, weights, None, grn_widths, type_widths)
        one = [o for o in opts if not o.get('mix')]
        # least waste first (to 0.01 %), then least film left over, then a size we already buy
        by_w = lambda o: (round(o['waste_pct'], 4), round(o['extra_pct'], 2), o['tier'], o['width'])
        best = sorted(one, key=by_w)[:3]
        new = sorted((o for o in one if o['tier'] == 2), key=by_w)[:3]
        old = sorted((o for o in one if o['tier'] < 2), key=by_w)[:3]
        pick = lambda o: {k: o[k] for k in ('width', 'waste_pct', 'extra_pct', 'tier', 'cut')}
        out = {'orders': int(x.po.nunique()), 'kg': float(x.kg.sum()), 'from': x.date.min(), 'to': x.date.max(),
               'widths': [int(w) for w in list(mix.index)[:8]], 'best': [pick(o) for o in best],
               'new': [pick(o) for o in new], 'bought': [pick(o) for o in old],
               # a new size is worth asking for only when it beats every size we buy by 0.05 percentage points or more
               'new_better': bool(new and (not old or new[0]['waste_pct'] < old[0]['waste_pct'] - 0.0005))}
    _LEARN[key] = out
    return out


def _log_learning(rows, history_to):
    """Keep one line per film per data date: how the learned best sizes move as new data arrives."""
    import json
    try:
        seen = set()
        if LEARN_FILE.exists():
            for ln in LEARN_FILE.read_text(encoding='utf-8').splitlines():
                try:
                    j = json.loads(ln); seen.add((j['history_to'], j['material']))
                except (ValueError, KeyError):
                    pass
        day = str(pd.Timestamp(history_to).date())
        new = [r for r in rows if (day, r['material']) not in seen]
        if new:
            C.DATA_DIR.mkdir(parents=True, exist_ok=True)
            with open(LEARN_FILE, 'a', encoding='utf-8') as f:
                for r in new:
                    f.write(json.dumps({'history_to': day, **r}) + '\n')
    except OSError:
        pass


def learning_history(mat, n=6):
    """The last n learned best new sizes for a film, oldest first: [{'history_to', 'best_new', 'waste'}]."""
    import json
    out = []
    try:
        for ln in LEARN_FILE.read_text(encoding='utf-8').splitlines():
            j = json.loads(ln)
            if j.get('material') == mat:
                out.append({'history_to': j['history_to'], 'best_new': j.get('best_new'), 'waste': j.get('best_new_waste'),
                            'best_bought': j.get('best_bought')})
    except (OSError, ValueError):
        return []
    return out[-n:]


def _roll_kg(mat, W, grn, base):
    """Typical kg of one new roll: median of the GRN rolls of this film at this width, else kg per mm x width."""
    g = grn[(grn.mat == mat) & (grn.width == W) & (grn.qty > 1)]
    if len(g):
        return float(g.qty.median()), f'usual {W:g} mm roll bought before'
    k, src = O.roll_kg_per_mm(base, mat)
    return (float(k * W), src) if pd.notna(k) else (np.nan, 'roll weight unknown')


# ---------------------------------------------------------------- the suggestions
def suggest(stock, base, T, R, weights=None, cover_days=30, months=3, res=None):
    weights = {**C.DEFAULT_WEIGHTS, **(weights or {})}
    u = usage(T, R)
    start, end = window(u, months)
    w = u[(u.date >= start) & (u.date < end)]
    grn = T['grn'].copy()
    grn['mat'] = grn.item_name.map(canon)
    grn['width'] = pd.to_numeric(grn.width, errors='coerce')
    grn['qty'] = pd.to_numeric(grn.qty, errors='coerce')
    grn['grn_date'] = pd.to_datetime(grn.grn_date, errors='coerce')
    grn['ftype'] = grn.mat.map(film_type)

    # film in the store today, roll by roll (the open jobs are NOT taken off: this list is about usual use, not today's jobs)
    st = stock.assign(left=stock.free_kg.clip(lower=0))
    in_house = made_in_house(T)

    per = w.groupby('mat').agg(kg=('kg', 'sum'), orders=('po', 'nunique'),
                               months_used=('date', lambda d: d.dt.to_period('M').nunique()))
    per['per_month'] = per.kg / months
    regular = per[(per.months_used >= min(2, months)) & (per.orders >= 3) & (per.per_month >= 20)
                  & ~per.index.isin(in_house)]

    items, learn_rows = [], []
    for mat in sorted(regular.index):

        # past use of this film by width: rolls >= WHOLE_MM were used at full width (laminated as a whole jumbo),
        # narrower ones were cut for jobs. Each part keeps its own share of the kg.
        hist = w[w.mat == mat].groupby('width').kg.sum()
        hist = hist[(hist.index >= C.MIN_USABLE_MM) & (hist.index <= C.MAX_WIDTH_MM)].sort_values(ascending=False)
        whole = hist[hist.index >= WHOLE_MM]
        cutp = hist[hist.index < WHOLE_MM]
        whole_share = float(whole.sum() / hist.sum()) if hist.sum() else 0.0
        if len(cutp):                       # the cut widths that make up 85% of the cut kg, at most 8
            cutp = cutp[cutp.cumsum().shift(fill_value=0) / cutp.sum() < 0.85].head(8)
            cutp = cutp / cutp.sum()
        if len(whole):                      # full-width sizes with at least 15% of the full-width kg
            whole = whole[whole / whole.sum() >= 0.15]
            whole = whole / whole.sum()
        is_reg = mat in regular.index
        future_kg, target, left_ok, wmin = 0.0, 0.0, 0.0, None
        if is_reg and len(hist):
            # stock rolls narrower than the 2nd-narrowest usual width rarely fit new jobs -> not counted
            usual = sorted(set(cutp.index) | set(whole.index))
            wmin = float(usual[min(1, len(usual) - 1)])
            left_ok = float(st[(st.mat_key == mat) & (st.width >= wmin)].left.sum())
            target = float(regular.per_month[mat] * cover_days / 30)
            future_kg = max(0.0, target - left_ok)
        need = future_kg
        if need < 1:
            continue                                        # the store already holds enough for the days chosen
        fut_whole = future_kg * whole_share if len(whole) else 0.0
        fut_cut = future_kg - fut_whole
        if fut_cut > 0 and not len(cutp):   # only full-width use in the past: all of it goes to full-width rolls
            fut_whole, fut_cut = future_kg, 0.0

        g = grn[grn.mat == mat]
        grn_widths = {int(k): int(v) for k, v in g.width.dropna().astype(int).value_counts().items()}
        gt = grn[(grn.ftype == film_type(mat)) & (grn.mat != mat)]
        type_widths = {int(k): int(v) for k, v in gt.width.dropna().astype(int).value_counts().items()}
        lrn = learned(u, mat, base, weights, grn_widths, type_widths)
        if lrn:
            learn_rows.append({'material': mat, 'orders': lrn['orders'],
                               'best_new': lrn['new'][0]['width'] if lrn['new'] else None,
                               'best_new_waste': lrn['new'][0]['waste_pct'] if lrn['new'] else None,
                               'best_bought': lrn['bought'][0]['width'] if lrn['bought'] else None,
                               'best_bought_waste': lrn['bought'][0]['waste_pct'] if lrn['bought'] else None,
                               'best': lrn['best'][0]['width'] if lrn['best'] else None, 'new_better': lrn['new_better']})
        last = g.sort_values('grn_date').iloc[-1] if len(g) else None
        lines, why = [], []

        # WHOLE rolls: the full-width sizes this film was used at before, in the same mix. A size that would get less than
        # half a roll is not bought on its own: its kg goes to the rolls to cut (or to the biggest whole size).
        wl = []
        for wd, share in (whole.items() if fut_whole > 0 else []):
            rk, src = _roll_kg(mat, wd, grn, base)
            wl.append({'kind': 'whole', 'width': int(wd), 'kg': fut_whole * share, 'roll_kg': rk, 'roll_kg_from': src})
        small = [x for x in wl if pd.notna(x['roll_kg']) and x['kg'] < 0.5 * x['roll_kg']]
        if small:
            moved = sum(x['kg'] for x in small)
            if len(cutp):                           # fold into the rolls to cut
                fut_cut += moved
                wl = [x for x in wl if x not in small]
            elif len(small) < len(wl):              # fold into the biggest whole size (wl is biggest first)
                wl = [x for x in wl if x not in small]
                wl[0]['kg'] += moved
            elif len(wl) > 1:                       # every size is small: buy only the biggest one
                wl = [{**wl[0], 'kg': moved}]
        for x in wl:
            n = math.ceil(x['kg'] / x['roll_kg'] - 1e-9) if pd.notna(x['roll_kg']) and x['roll_kg'] > 0 else None
            tier = 0 if x['width'] in grn_widths else 1 if x['width'] in type_widths else 2
            x.update({'rolls': n, 'whole_kg': n * x['roll_kg'] if n else None, 'waste_pct': 0.0, 'extra_pct': 0.0, 'cut': [],
                      'tier': tier, 'new_size': tier == 2, 'alt': None, 'options': [], 'widths': [float(x['width'])]})

        # rolls to CUT: open-job shortage + the cut part of new orders, at the width that wastes the least
        demand = {}
        for wd, share in (cutp.items() if fut_cut > 0 else []):
            demand[float(wd)] = demand.get(float(wd), 0.0) + fut_cut * share
        demand = {float(k): v for k, v in demand.items() if v > 0.01}
        if demand:
            fut = res[mat]['future_fit'] if res and mat in res else {'w': base.get('hist_widths', {}).get(mat, {}),
                                                                      'ideal': base.get('ideal_widths', {}).get(mat, set())}
            opts = _width_options(mat, demand, base, weights, fut, grn_widths, type_widths)
            best = opts[0] if opts else None
            # B: the new size that wastes the least on these jobs; equal waste -> the one the long-run learning likes best
            lw = {o['width']: i for i, o in enumerate((lrn or {}).get('new', []))}
            low = min((o for o in opts if o['tier'] == 2 and not o.get('mix')),
                      key=lambda o: (round(o['waste_pct'] / TIE_PP), lw.get(o['width'], 99), round(o['extra_pct'] / 0.01)),
                      default=None)
            # shown when it wastes less (0.05 percentage points or more), or wastes the same and leaves at least
            # 10 percentage points less film over (pieces going back to the store)
            better = low and best and best['tier'] < 2 and (
                low['waste_pct'] < best['waste_pct'] - 0.0005
                or (low['waste_pct'] <= best['waste_pct'] + 1e-6 and low['extra_pct'] < best['extra_pct'] - 0.10))
            alt = low if better else None
            kg_cut = fut_cut
            if best:
                options = [{**{k: o[k] for k in ('width', 'waste_pct', 'extra_pct', 'bought', 'tier')},
                            'label': ' + '.join(f"{p['width']}" for p in o['parts']) + ' mm' + (' together' if o.get('mix') else '')}
                           for o in opts[:8]]
                for k_, part in enumerate(best['parts']):
                    W = part['width']
                    rk, src = _roll_kg(mat, W, grn, base)
                    kg_p = kg_cut * part['share']
                    n = math.ceil(kg_p / rk - 1e-9) if pd.notna(rk) and rk > 0 else None
                    tier = 0 if W in grn_widths else 1 if W in type_widths else 2
                    lines.append({'kind': 'cut', 'width': W, 'rolls': n, 'roll_kg': rk, 'roll_kg_from': src, 'kg': kg_p,
                                  'whole_kg': n * rk if n else None, 'waste_pct': best['waste_pct'], 'extra_pct': best['extra_pct'],
                                  'cut': part['cut'], 'tier': tier, 'new_size': tier == 2, 'mix': bool(best.get('mix')),
                                  'alt': alt if k_ == 0 else None, 'options': options if k_ == 0 else [],
                                  'widths': sorted(demand, reverse=True)})
            else:
                lines.append({'kind': 'cut', 'width': None, 'rolls': None, 'roll_kg': None, 'roll_kg_from': '', 'kg': kg_cut,
                              'whole_kg': None, 'waste_pct': None, 'extra_pct': None, 'cut': [], 'tier': None, 'new_size': False,
                              'alt': None, 'options': [],
                              'widths': sorted(demand, reverse=True)})
        lines += wl

        if is_reg:
            pm = float(regular.per_month[mat])
            if future_kg > 0:
                why.append(f"We use about {_fmt(pm)} kg a month ({int(regular.orders[mat])} orders in the last {months} "
                           f"months). The store holds {_fmt(left_ok)} kg in rolls {wmin:g} mm or wider today, so "
                           f"{_fmt(future_kg)} kg more keeps the next {cover_days} days covered.")
        mixl = [L for L in lines if L.get('mix')]
        if mixl:
            ws = ', '.join(f'{x:g}' for x in mixl[0]['widths'])
            why.append(f"Rolls to cut: no single size we buy can be cut for all the widths needed ({ws} mm) without waste, so "
                       f"{' and '.join(str(L['width']) + ' mm' for L in mixl)} (sizes we already buy) are used together "
                       f"({mixl[0]['waste_pct']:.1%} waste): "
                       + '; '.join(f"{L['width']} mm cut as {L['cut'][0]}" for L in mixl) + '.')

        for L in lines:
            if L.get('mix'):
                continue
            if L['kind'] == 'cut' and L['width']:
                ws = ', '.join(f'{x:g}' for x in L['widths'])
                src = {0: 'a size we already buy for this film; of those it wastes the least',
                       1: f"not bought for this film yet, but we buy {L['width']} mm for another thickness of {pretty(film_type(mat))};"
                          ' of those sizes it wastes the least',
                       2: 'a new size: no width we have bought before can be cut for these jobs'}[L['tier']]
                why.append(f"Roll to cut: {L['width']} mm, {src} ({L['waste_pct']:.1%} waste) when cut for the widths needed "
                           f"({ws} mm), e.g. cut as {L['cut'][0]}."
                           + (f" About {L['extra_pct']:.0%} comes back to the store as reusable rolls (200 mm or wider)."
                              if L['extra_pct'] >= 0.005 else ''))
                if L['new_size']:
                    why.append(f"Ask the supplier if they can make {L['width']} mm.")
            elif L['kind'] == 'cut':
                why.append(f"No roll up to {C.MAX_WIDTH_MM} mm can be cut for these widths ({', '.join(f'{x:g}' for x in L['widths'])} mm)"
                           " without a strip too narrow to reuse: check the widths with the planner.")
        if any(L['kind'] == 'whole' for L in lines):
            ws = ', '.join(f"{L['width']} mm" for L in lines if L['kind'] == 'whole')
            why.append(f"Whole rolls: {whole_share:.0%} of this film was used at full width before (laminated as a whole "
                       f"jumbo), at {ws}. Bought in the same mix and not cut, so no cutting waste.")

        for L in lines:
            if L['rolls'] and L['roll_kg'] and L['kg'] < 0.25 * L['whole_kg']:
                why.append(f"Only {_fmt(L['kg'])} kg of {L['width']} mm is needed but one roll is about {_fmt(L['roll_kg'])} kg: "
                           "the rest goes into the store. Ask the supplier if a smaller roll is possible.")
        nb = None
        a = next((L['alt'] for L in lines if L.get('alt')), None)
        if a:
            cl = [L for L in lines if L['kind'] == 'cut']
            kg_cut = sum(L['kg'] for L in cl)
            cur_waste = cl[0]['waste_pct'] if cl else 0.0
            rk, src = _roll_kg(mat, a['width'], grn, base)
            n = math.ceil(kg_cut / rk - 1e-9) if pd.notna(rk) and rk > 0 else None
            nb = {'width': a['width'], 'rolls': n, 'roll_kg': rk, 'roll_kg_from': src, 'whole_kg': n * rk if n else None,
                  'waste_pct': a['waste_pct'], 'extra_pct': a['extra_pct'], 'cut': a['cut'],
                  'saves_kg': max(cur_waste - a['waste_pct'], 0.0) * kg_cut,
                  'learned_rank': next((i + 1 for i, o in enumerate((lrn or {}).get('new', [])) if o['width'] == a['width']), None)}
            cur_extra = cl[0]['extra_pct'] if cl else 0.0
            nb['less_left_pct'] = max(cur_extra - a['extra_pct'], 0.0)
            gain = (f"would waste {a['waste_pct']:.1%} instead of {cur_waste:.1%}"
                    + (f" (about {_fmt(nb['saves_kg'])} kg less waste)" if nb['saves_kg'] >= 1 else '')
                    if a['waste_pct'] < cur_waste - 0.0005 else
                    f"has the same {a['waste_pct']:.1%} waste but leaves {nb['less_left_pct']:.0%} less film over "
                    f"({cur_extra:.0%} -> {a['extra_pct']:.0%} going back to the store)")
            why.append(f"Option B, new size: {a['width']} mm {gain}" + (f", cut as {a['cut'][0]}" if a['cut'] else '')
                       + '. Ask the supplier if they can make it.')
        if lrn and lrn['best']:
            b0 = lrn['best'][0]
            kind = 'a size we already buy' if b0['tier'] < 2 else 'a new size'
            txt = (f"Learned from {lrn['orders']} past jobs ({lrn['from']:%b %Y} to {lrn['to']:%b %Y}, newer jobs count more): "
                   f"for this film's usual widths the best roll is {b0['width']} mm, {kind} ({b0['waste_pct']:.1%} waste).")
            if lrn['new_better'] and b0['tier'] < 2:
                txt += f" A new {lrn['new'][0]['width']} mm would waste {lrn['new'][0]['waste_pct']:.1%}."
            elif not lrn['new_better'] and lrn['new']:
                txt += f" No new size beats it (best new: {lrn['new'][0]['width']} mm, {lrn['new'][0]['waste_pct']:.1%})."
            why.append(txt)
        rolls = [L['rolls'] for L in lines]
        pm_ = float(regular.per_month[mat])
        items.append({'new_option': nb, 'learned': lrn, 'learn_trend': learning_history(mat),
            'material': mat, 'name': pretty(mat), 'lines': lines,
            'rolls': sum(r for r in rolls if r) if any(rolls) else None, 'rolls_known': all(rolls),
            'need_kg': need, 'whole_kg': sum(L['whole_kg'] or 0 for L in lines), 'future_kg': future_kg,
            'days': left_ok / (pm_ / 30) if pm_ else None,     # how long the store lasts at the usual use
            'per_month': float(regular.per_month[mat]) if is_reg else (float(per.per_month[mat]) if mat in per.index else 0.0),
            'left_kg': left_ok, 'target_kg': target, 'min_width': wmin, 'regular': is_reg,
            'last_buy': None if last is None else {'date': last.grn_date, 'vendor': last.vendor, 'widths': sorted(grn_widths)},
            'why': why,
        })
    _log_learning(learn_rows, u.date.max())
    items.sort(key=lambda x: (x['days'] if x['days'] is not None else 1e9, -x['need_kg']))      # runs out first = on top
    tot = {'films': len(items), 'need_kg': sum(i['need_kg'] for i in items),
           'future_kg': sum(i['future_kg'] for i in items), 'rolls': sum(i['rolls'] or 0 for i in items),
           'whole_kg': sum(i['whole_kg'] or 0 for i in items),
           'unknown_rolls': sum(1 for i in items if not i['rolls_known']),
           'new_options': sum(1 for i in items if i['new_option']),
           'new_saves_kg': sum(i['new_option']['saves_kg'] for i in items if i['new_option'])}
    return {'window': {'from': start, 'to': end - pd.Timedelta(days=1), 'months': months, 'history_to': u.date.max()},
            'cover_days': cover_days, 'items': items, 'totals': tot,
            'learning': {'half_life_days': HALF_LIFE_DAYS, 'films': learn_rows}}


def frame(d):
    """One row per roll size to buy, for the table / CSV download."""
    rows = []
    for i in d['items']:
        for L in i['lines']:
            rows.append({'name': i['name'], 'kind': 'To cut for jobs' if L['kind'] == 'cut' else 'Whole roll (used uncut)',
                         'width': L['width'], 'rolls': L['rolls'], 'kg': L['kg'], 'whole_kg': L['whole_kg'],
                         'future_kg': i['future_kg'], 'days': i['days'], 'per_month': i['per_month'], 'waste_pct': L['waste_pct'],
                         'cut': ' | '.join(L['cut']),
                         'size': {0: 'Bought before', 1: 'Bought before (same film type)', 2: 'New size: ask supplier'}.get(L.get('tier'), ''),
                         'option_b': (f"{i['new_option']['rolls'] or '?'} x {i['new_option']['width']} mm, waste "
                                      f"{i['new_option']['waste_pct']:.1%} (new size: ask supplier)")
                                     if i['new_option'] and L['kind'] == 'cut' else '',
                         'learned_best': (f"{i['learned']['best'][0]['width']} mm" if i['learned'] and i['learned']['best'] else ''),
                         'why': ' '.join(i['why'])})
    return pd.DataFrame(rows)
