"""Stock-first cutting and purchase-width optimiser (Google OR-Tools, GLOP linear solver).

Model, per material (only identical material + micron is ever grouped):
  * Demand  D[w]   = kg the open jobs need at required width w (layer rule).
  * Supplies       = each stock width pool (free kg, reserved excluded) and, optionally, one purchase width.
  * Pattern p      = the lanes one roll of width W is slit into (e.g. 1000 -> 440 + 520, trim 40).
                     Every lane runs the full roll length, so a lane of width w gets w / W of the roll's kg.
  * y[s,p]  (kg)   = kg of supply s slit with pattern p   (stock: sum over p <= free kg -> no double allocation)
  Constraint: sum y * lanes_w * w / W + unmet[w] >= D[w]
  Objective (weights editable): unmet >> unusable trim (< 200 mm) > purchase kg > reusable remnant > surplus lanes.
Width waste and kg waste are reported separately; nothing is mixed across materials.
"""
import itertools
import os
import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from ortools.linear_solver import pywraplp, linear_solver_pb2

PAR_WORKERS = min(8, os.cpu_count() or 1)   # materials solved at the same time
SOLVE_MS = int(os.environ.get('P2_SOLVE_MS') or 8000)    # time limit: cutting plan of one material
LANES_MS = int(os.environ.get('P2_LANES_MS') or 3000)    # time limit: lanes -> jobs of one film and width

# Answers of solved models, by the exact model. The same film with the same jobs and the same rolls gives the same
# model, so pressing Make plan again (or another material changing) reuses its answer instead of solving it again.
_SOLVED = {}
_SOLVED_MAX = 5000
import hashlib as _hashlib, threading as _threading
_SOLVED_LOCK = _threading.Lock()


def _solve(solver, limit_ms):
    """solver.Solve(), remembered by model. Returns (values by variable index, objective) or (None, None)."""
    mp = linear_solver_pb2.MPModelProto()
    solver.ExportModelToProto(mp)
    key = _hashlib.sha1(mp.SerializeToString(deterministic=True) + str(limit_ms).encode()).hexdigest()
    with _SOLVED_LOCK:
        hit = _SOLVED.get(key)
    if hit is not None:
        return hit
    st = solver.Solve()
    if st in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
        hit = ([v.solution_value() for v in solver.variables()], solver.Objective().Value())
    else:
        hit = (None, None)
    with _SOLVED_LOCK:
        if len(_SOLVED) >= _SOLVED_MAX:
            _SOLVED.clear()
        _SOLVED[key] = hit
    return hit

from . import config as C
from .inputs import gsm_of
from .live import canon

EPS = 1e-6


# ---------------------------------------------------------------- historical baseline (from Phase 1)
def baseline(T, R):
    """Historical slitting waste from Phase 1, kept as two separate measures:
    qty % = scrap kg / input kg; width % = unusable mm / jumbo mm (per material and per material + jumbo width)."""
    H = R['H']
    s = T['conv']
    s = s[s.type.isin(['Slitting', 'Rewind / same width']) & s.in_kg.gt(0)]
    ok = s[s.scrap_kg.notna()].copy()
    ok['in_materials'] = ok.in_materials.map(canon)          # same material names as the live jobs and stock
    ok['W_mm'] = ok.W * 1.0
    # mm-based % counted per kg of film: each order's unusable mm / jumbo mm, weighted by the kg slit
    sets = pd.to_numeric(ok.sets, errors='coerce').fillna(1).clip(lower=1)     # scrap mm is summed over the pattern sets
    ok['scrap_mm_w'] = ok.scrap_mm / (ok.W * sets) * ok.in_kg
    by_mw = (ok.groupby(['in_materials', 'W'])
               .agg(orders=('conv_po', 'size'), in_kg=('in_kg', 'sum'), scrap_kg=('scrap_kg', 'sum'),
                    scrap_mm=('scrap_mm', 'sum'),
                    scrap_mm_w=('scrap_mm_w', 'sum')).reset_index())
    by_mw['qty_pct'] = by_mw.scrap_kg / by_mw.in_kg
    by_mw['width_pct'] = by_mw.scrap_mm_w / by_mw.in_kg
    m = (ok.groupby('in_materials')
           .agg(orders=('conv_po', 'size'), in_kg=('in_kg', 'sum'), scrap_kg=('scrap_kg', 'sum'),
                scrap_mm=('scrap_mm', 'sum'), W_mm=('W_mm', 'sum'), scrap_mm_w=('scrap_mm_w', 'sum'),
                jumbo_widths=('W', lambda v: ', '.join(f'{w:g}' for w in v.value_counts().index[:4])))
           .reset_index().rename(columns={'in_materials': 'material'}))
    m['qty_pct'] = m.scrap_kg / m.in_kg
    m['width_pct'] = m.scrap_mm_w / m.in_kg
    combos = R['sc_combo'].copy() if 'sc_combo' in R else pd.DataFrame()
    g = T['grn'].copy()
    g['material'] = g.item_name.map(canon)
    g = g[(g.width > 0) & (g.qty > 1) & g.material.ne('')]
    kgmm = g.assign(k=g.qty / g.width).groupby('material').k.median()   # typical kg per mm of jumbo width (GRN)
    jw = g.groupby('material').width.agg(lambda v: sorted(set(int(x) for x in v)))
    # films never received on a GRN (e.g. laminates made in-house): typical made roll of 800 mm or wider
    b = T['bat']
    b = b[(b.width >= 800) & (b.created_qty > 1) & b.is_film].copy()
    b['material'] = b.material.map(canon)
    b = b[~b.material.isin(kgmm.index) & b.material.ne('')]
    kgmm_made = b.assign(k=b.created_qty / b.width).groupby('material').k.median()
    # typical jumbo length (m) from GRN rolls whose GSM is known: length = kg x 1e6 / (GSM x width mm)
    gl = g.assign(gsm=g.material.map(gsm_of))
    gl = gl[gl.gsm > 0]
    typical_len = float((gl.qty * 1e6 / (gl.gsm * gl.width)).median()) if len(gl) else np.nan
    # how past stock was used: required widths of every FG roll issue, per material, + Phase 1 ideal baby-roll sizes
    fh = R['fgi'][R['fgi'].required_width.notna()]
    fh = fh.assign(material=fh.material.map(canon))
    hist_w = {m_: g.groupby('required_width')['Production Order No'].nunique().to_dict() for m_, g in fh.groupby('material')}
    ib = R['id_baby_mat']
    ideal = {m_: set(g.width.astype(int)) for m_, g in ib[ib.verdict == 'Ideal'].assign(
        in_materials=ib.in_materials.map(canon)).groupby('in_materials')}
    # Stage 2 history: rolls issued wider than the layer needs (extra kg / issued kg), per material
    # Stage 2 in mm, per kg: each issue's extra mm / roll width, weighted by the kg issued (same lines as Phase 1)
    fl = R['fgi']
    fl = fl[fl.material_layer.isin(['Printing', 'Barrier/Sealant']) & (fl.inferred_layer != 'No B2B data') & (fl.width > 0)]
    ex_mm = fl.extra_width_mm.clip(lower=0).where(fl.inferred_layer != 'Roll narrower than required', 0.0).fillna(0)
    fl = fl.assign(material=fl.material.map(canon), ex_w=ex_mm / fl.width * fl.issued_kg)
    lm = fl.groupby('material')[['issued_kg', 'extra_kg', 'ex_w']].sum()
    m = m.merge(pd.concat([(lm.extra_kg / lm.issued_kg).rename('hist_extra_pct'),
                           (lm.ex_w / lm.issued_kg).rename('hist_extra_mm_pct')], axis=1),
                left_on='material', right_index=True, how='outer')
    extra_mm_all = fl.ex_w.sum() / fl.issued_kg.sum() if fl.issued_kg.sum() else np.nan
    return {
        # kg and mm measured on the same slitting orders: scrap = baby rolls < 200 mm only
        'qty_pct': ok.scrap_kg.sum() / ok.in_kg.sum(), 'width_pct': ok.scrap_mm_w.sum() / ok.in_kg.sum(),
        'utilisation_qty': 1 - H['sc_pct'], 'in_kg': H['sc_in_kg'], 'scrap_kg': H['sc_kg'],
        'orders': H['sc_orders'], 'by_material': m, 'by_mat_width': by_mw, 'combos': combos,
        'kg_per_mm': {**kgmm_made.to_dict(), **kgmm.to_dict()}, 'purchased': set(kgmm.index), 'jumbo_widths': jw.to_dict(),
        'typical_length_m': typical_len, 'hist_widths': hist_w, 'ideal_widths': ideal,
        'extra_pct': R['H']['ly_pct'], 'extra_mm_pct': extra_mm_all,
    }


# ---------------------------------------------------------------- cutting patterns
def patterns(W, widths, max_lanes=None, cap=C.MAX_PATTERNS):
    """All 'full' slitting patterns of a roll of width W from the demanded widths (no further lane fits).
    Returns list of (lanes tuple, trim mm)."""
    max_lanes = max_lanes or C.MAX_LANES
    ws = sorted({int(w) for w in widths if w <= W}, reverse=True)
    if not ws:
        return []
    out, wmin = [], ws[-1]

    def dfs(i, lanes, used):
        if len(out) >= cap * 4:
            return
        rem = W - used
        full = rem < wmin or len(lanes) == max_lanes
        if full:
            out.append((tuple(lanes), rem)); return
        added = False
        for j in range(i, len(ws)):
            if ws[j] <= rem:
                dfs(j, lanes + [ws[j]], used + ws[j]); added = True
        if not added:
            out.append((tuple(lanes), rem))

    dfs(0, [], 0)
    out = [p for p in out if p[0]]
    if C.EDGE_TRIM_MM is not None:   # no-waste rule: leftover must be edge trim or a reusable remnant (>= 200 mm)
        out = [p for p in out if p[1] <= C.EDGE_TRIM_MM or p[1] >= C.MIN_USABLE_MM]
    out.sort(key=lambda p: (p[1] >= C.MIN_USABLE_MM, p[1] if p[1] < C.MIN_USABLE_MM else -p[1], len(p[0])))
    return out[:cap]


def pattern_text(lanes, trim):
    t = ' + '.join(str(w) for w in lanes)
    if trim > 0:
        t += f'  (trim {trim:g} mm {"waste" if trim < C.MIN_USABLE_MM else "remnant"})'
    return t


def fit_info(hist, width):
    """How useful a roll of `width` is for future jobs, from the past: number of past jobs whose required width it fits
    with at most the edge trim (or exactly), and whether it is a Phase 1 ideal baby-roll size.
    hist = {'w': {required width: past jobs}, 'ideal': set}. Returns (score 0-1, past jobs, ideal?)."""
    if not hist or pd.isna(width):
        return 0.0, 0, False
    edge = C.EDGE_TRIM_MM if C.EDGE_TRIM_MM is not None else 10
    n = int(sum(c for w, c in hist['w'].items() if width - edge <= w <= width))
    ideal = int(round(width)) in hist['ideal']
    score = n / (n + 3.0)
    return (max(score, 0.75) if ideal else score), n, ideal


# ---------------------------------------------------------------- one LP
@dataclass
class Supply:
    name: str            # "Stock 1250 mm" / "Buy 1060 mm"
    width: float
    cap_kg: float        # free kg (inf for purchase)
    is_purchase: bool
    roll_kg: float = np.nan
    batches: pd.DataFrame = field(default_factory=pd.DataFrame)


def solve(demand, supplies, weights, stock_cap=200, buy_cap=C.MAX_PATTERNS, hist=None, one_cut=False, allowed=None):
    """demand {width: kg}. Returns dict with the chosen pattern usage and totals, or None if the solver fails."""
    solver = pywraplp.Solver.CreateSolver('SCIP' if one_cut else 'GLOP')
    if one_cut:
        solver.SetTimeLimit(SOLVE_MS)   # ms per material; best plan found so far is used
    widths = sorted(demand)
    cols = []          # (supply, lanes, trim, var)
    zs = []            # one_cut: 'this roll is used' switches
    for s in supplies:
        pats = (allowed.get(s.width) if allowed is not None and not s.is_purchase else None) or \
            patterns(s.width, widths, cap=buy_cap if s.is_purchase else stock_cap)
        for lanes, trim in pats:
            cols.append((s, lanes, trim, solver.NumVar(0, solver.infinity(), '')))
    for s in supplies:
        if not s.is_purchase:
            mine = [c for c in cols if c[0] is s]
            if mine:
                solver.Add(sum(c[3] for c in mine) <= s.cap_kg)
                if one_cut:   # one knife setting per roll: the roll uses at most one pattern
                    z = [solver.BoolVar('') for _ in mine]
                    for c, zi in zip(mine, z):
                        solver.Add(c[3] <= s.cap_kg * zi)
                    solver.Add(sum(z) <= 1)
                    zs += z
    unmet = {w: solver.NumVar(0, solver.infinity(), '') for w in widths}
    surplus = {}
    for w in widths:
        made = [c[3] * (c[1].count(w) * w / c[0].width) for c in cols if w in c[1]]
        surplus[w] = solver.NumVar(0, solver.infinity(), '')
        solver.Add(sum(made) + unmet[w] - surplus[w] == demand[w])
    obj = solver.Objective()
    for s, lanes, trim, v in cols:
        f = trim / s.width
        if trim < C.MIN_USABLE_MM:
            cost = weights['waste'] * f
        else:   # a remnant of a size past jobs often needed is cheap, an odd size is not
            # 2nd choice: leaves a roll in store. Always costlier than a 1st-choice cut (trim <= edge limit);
            # a remnant of a size past jobs often needed is a little cheaper than an odd size.
            cost = weights['remnant'] * f * (1 - 0.3 * fit_info(hist, trim)[0])
        cost += weights['purchase'] if s.is_purchase else weights.get('keep', 0) * fit_info(hist, s.width)[0]
        obj.SetCoefficient(v, cost)
    # Tie-break only: among plans with the same waste, use as few rolls as possible (so a job that fits in one roll is
    # cut from one roll). Tiny on purpose: one roll costs the same as ~0.002 kg of waste, so it never adds waste.
    for zi in zs:
        obj.SetCoefficient(zi, weights.get('roll', C.ROLL_COST))
    for w in widths:
        obj.SetCoefficient(unmet[w], weights['unmet'])
        obj.SetCoefficient(surplus[w], weights['surplus'] * (1 - fit_info(hist, w)[0]))
    obj.SetMinimization()
    sol, objv = _solve(solver, SOLVE_MS if one_cut else 0)
    if sol is None:
        return None
    val = lambda v: sol[v.index()]
    use = [(s, lanes, trim, val(v)) for s, lanes, trim, v in cols if val(v) > 1e-4]
    made = {w: 0.0 for w in widths}
    from_stock = {w: 0.0 for w in widths}
    for s, lanes, trim, kg in use:
        for w in set(lanes):
            k = kg * lanes.count(w) * w / s.width
            made[w] += k
            if not s.is_purchase:
                from_stock[w] += k
    tot = lambda f: sum(kg * f(s, lanes, trim) for s, lanes, trim, kg in use)
    input_kg = tot(lambda s, l, t: 1)
    return {
        'use': use, 'made': made, 'from_stock': from_stock,
        'unmet_kg': sum(val(unmet[w]) for w in widths),
        'unmet_by_w': {w: val(unmet[w]) for w in widths},
        'surplus_kg': sum(val(surplus[w]) for w in widths),
        'input_kg': input_kg,
        'stock_kg': tot(lambda s, l, t: 0 if s.is_purchase else 1),
        'buy_kg': tot(lambda s, l, t: 1 if s.is_purchase else 0),
        'waste_kg': tot(lambda s, l, t: t / s.width if t < C.MIN_USABLE_MM else 0),
        'remnant_kg': tot(lambda s, l, t: t / s.width if t >= C.MIN_USABLE_MM else 0),
        'objective': objv,
    }


# ---------------------------------------------------------------- kg -> rolls -> mm
def allocate(r):
    """Each pattern use of a solution with its number of rolls and the stock batches it takes.
    Stock: batches are given out largest first, never twice; rolls = sum of (kg taken / batch kg), so a batch
    half used counts as half a roll. Purchase: rolls = kg / typical roll kg (NaN when the roll weight is unknown).
    mm per use = rolls x width (total roll width), rolls x lane widths (usable), rolls x trim (waste or remnant)."""
    out, left = [], {}
    for s_, lanes, trim, kg in sorted(r['use'], key=lambda u: (u[0].is_purchase, -u[3])):
        rows, n = [], 0.0
        if s_.is_purchase:
            n = kg / s_.roll_kg if pd.notna(s_.roll_kg) and s_.roll_kg > 0 else np.nan
        else:
            need = kg
            for b in s_.batches.itertuples():
                have = left.setdefault(b.batch_no, b.free_kg)
                if need <= 1e-6:
                    break
                if have <= 1e-6:
                    continue
                take = min(have, need)
                left[b.batch_no] = have - take
                need -= take
                n += take / b.free_kg
                rows.append({'batch_no': b.batch_no, 'roll_type': b.roll_type, 'width': b.width, 'free_kg': b.free_kg,
                             'allocated_kg': take, 'roll_share': take / b.free_kg})
        used = float(sum(lanes))
        out.append({'s': s_, 'lanes': lanes, 'trim': trim, 'kg': kg, 'rolls': n, 'batches': rows,
                    'width_mm': n * s_.width, 'used_mm': n * used,
                    'waste_mm': n * trim if trim < C.MIN_USABLE_MM else 0.0,
                    'remnant_mm': n * trim if trim >= C.MIN_USABLE_MM else 0.0})
    return out


def mm_totals(r):
    """Width totals of a solution (mm summed over rolls). NaN when a purchased roll weight is unknown."""
    keys = ('width_mm', 'used_mm', 'waste_mm', 'remnant_mm', 'rolls')
    if r is None:
        return {k: np.nan for k in keys + ('stock_rolls', 'stock_width_mm', 'width_waste_pct')}
    a = allocate(r)
    t = {k: float(np.sum([u[k] for u in a])) if a else 0.0 for k in keys}
    st = [u for u in a if not u['s'].is_purchase]
    t['stock_rolls'] = float(sum(u['rolls'] for u in st))
    t['stock_width_mm'] = float(sum(u['width_mm'] for u in st))
    kg_all = float(sum(u['kg'] for u in a))
    t['width_waste_pct'] = (sum(u['kg'] * (u['trim'] / u['s'].width if u['trim'] < C.MIN_USABLE_MM else 0.0) for u in a) / kg_all
                            if kg_all else np.nan)   # trim mm / roll mm, each roll counted by its kg
    return t


# ---------------------------------------------------------------- per material
def roll_supplies(stock_m):
    """One supply per stock roll (batch), for the one-knife-setting-per-roll model."""
    return [Supply(f'Stock {b.width:g} mm', float(b.width), float(b.free_kg), False, roll_kg=float(b.free_kg),
                   batches=stock_m.loc[[i]]) for i, b in zip(stock_m.index, stock_m.itertuples())]


def solve_one_cut(demand, stock_m, weights, hist=None):
    """Stock only, each roll slit with ONE pattern across its width (part of its length may stay unslit).
    Step 1: pooled linear model finds good patterns per roll width. Step 2: integer model (SCIP) gives every roll
    one of those patterns (+ the 25 lowest-trim patterns of its width)."""
    pooled = solve(demand, stock_supplies(stock_m), weights, hist=hist)
    widths = sorted(demand)
    allowed = {}
    for w in stock_m.width.unique():
        base_p = patterns(float(w), widths, cap=25)
        used = [(l, t) for s_, l, t, kg in (pooled['use'] if pooled else []) if s_.width == w]
        allowed[float(w)] = list(dict.fromkeys(used + base_p))
    return solve(demand, roll_supplies(stock_m), weights, hist=hist, one_cut=True, allowed=allowed)


def stock_supplies(stock_m):
    out = []
    for w, g in stock_m.groupby('width'):
        out.append(Supply(f'Stock {w:g} mm', float(w), float(g.free_kg.sum()), False,
                          roll_kg=float(g.free_kg.mean()), batches=g.sort_values('free_kg', ascending=False)))
    return out


def candidate_widths(mat, demand, base):
    """Purchase widths to test: supplier widths if known; else historical jumbo widths of this material plus
    widths that the demanded baby widths fill exactly (e.g. 440 + 520 = 960)."""
    need = max(demand)
    if C.SUPPLIER_WIDTHS:
        return sorted({w for w in C.SUPPLIER_WIDTHS if need <= w <= C.MAX_WIDTH_MM}), 'Supplier list'
    hist = [w for w in base['jumbo_widths'].get(mat, []) if need <= w <= C.MAX_WIDTH_MM]
    lo = max(need, min(hist) if hist else 600)
    ws = sorted(demand, key=lambda w: -demand[w])[:10]
    sums = {}

    def rec(start, total, score, n):
        if n and lo <= total <= C.MAX_WIDTH_MM:
            sums[total] = max(sums.get(total, 0), score)
        if n == 5:
            return
        for j in range(start, len(ws)):
            if total + ws[j] <= C.MAX_WIDTH_MM:
                rec(j, total + ws[j], score + demand[ws[j]], n + 1)

    rec(0, 0, 0.0, 0)
    exact = [int(w) for w, _ in sorted(sums.items(), key=lambda kv: -kv[1])]
    cand = list(dict.fromkeys(hist + exact))[:C.MAX_CANDIDATES]
    return sorted(cand), 'Theoretical — needs supplier confirmation'


def roll_kg_per_mm(base, mat):
    """kg per mm of roll width for a new roll of this material, and where it comes from:
    1. median of this material's GRN jumbos (kg / width), 2. median of its own made rolls of 800 mm or wider,
    3. estimate = GSM (micron x density, summed over laminate layers) x typical jumbo length / 1e6."""
    if mat in base['kg_per_mm']:
        return base['kg_per_mm'][mat], 'GRN history' if mat in base['purchased'] else 'Made-roll history'
    g = gsm_of(mat)
    L = base.get('typical_length_m', np.nan)
    if pd.notna(g) and pd.notna(L):
        return g * L / 1e6, f'Estimate: GSM {g:.0f} x typical {L:,.0f} m roll'
    return np.nan, 'Unknown'


def optimise_material(mat, jobs_m, stock_m, base, weights, buy=True):
    demand = jobs_m.groupby('req_w').required_kg.sum().to_dict()
    sup = stock_supplies(stock_m[stock_m.width >= min(demand)])
    kgmm, kg_src = roll_kg_per_mm(base, mat)
    fut = {'w': base.get('hist_widths', {}).get(mat, {}), 'ideal': base.get('ideal_widths', {}).get(mat, set())}
    sm_ = stock_m[stock_m.width >= min(demand)]
    stock_only = (solve_one_cut(demand, sm_, weights, hist=fut) if C.ONE_CUT_PER_ROLL and not buy
                  else solve(demand, sup, weights, hist=fut))
    cands, cand_src = candidate_widths(mat, demand, base)
    rows, sols = [], {}
    hist = base['by_mat_width']
    hist = hist[hist.in_materials == mat].set_index('W')
    need_buy = stock_only is None or stock_only['unmet_kg'] > 0.5
    # Stock covers the jobs -> no purchase (stock first). If cutting that stock wastes more than this material's
    # history, still test the widths so the dashboard can show it as advice only.
    hm = base['by_material'].set_index('material')
    hist_tot = hm.qty_pct.get(mat, np.nan) + hm.hist_extra_pct.get(mat, np.nan) if mat in hm.index else np.nan
    so_pct = stock_only['waste_kg'] / stock_only['input_kg'] if stock_only and stock_only['input_kg'] else 0.0
    advise = not need_buy and pd.notna(hist_tot) and so_pct > hist_tot
    best_new = None
    if advise and buy:   # what a fresh jumbo alone would waste on these jobs (advice only)
        for W in cands:
            r0 = solve(demand, [Supply(f'Buy {W} mm', float(W), math.inf, True)], weights, hist=fut)
            if r0 and r0['input_kg'] and r0['unmet_kg'] < 0.5:
                p0 = r0['waste_kg'] / r0['input_kg']
                if best_new is None or p0 < best_new[1]:
                    best_new = (W, p0)
    for W in (cands if need_buy and buy else []):
        buy = Supply(f'Buy {W} mm', float(W), math.inf, True, roll_kg=kgmm * W if pd.notna(kgmm) else np.nan)
        r = solve(demand, sup + [buy], weights, hist=fut)
        if r is None:
            continue
        sols[W] = r
        n_rolls = math.ceil(r['buy_kg'] / buy.roll_kg - 1e-9) if pd.notna(buy.roll_kg) and r['buy_kg'] > 0 else np.nan
        mt = mm_totals(r)
        rows.append({'material': mat, 'width': W, 'source': cand_src,
                     'buy_width_mm': n_rolls * W if pd.notna(n_rolls) else np.nan,
                     'width_mm': mt['width_mm'], 'used_mm': mt['used_mm'], 'waste_mm': mt['waste_mm'], 'remnant_mm': mt['remnant_mm'],
                     'rolls': n_rolls, 'buy_kg': r['buy_kg'],
                     'buy_kg_whole_rolls': n_rolls * buy.roll_kg if pd.notna(n_rolls) else np.nan,
                     'stock_kg': r['stock_kg'], 'input_kg': r['input_kg'], 'waste_kg': r['waste_kg'],
                     'remnant_kg': r['remnant_kg'], 'surplus_kg': r['surplus_kg'], 'unmet_kg': r['unmet_kg'],
                     'qty_waste_pct': r['waste_kg'] / r['input_kg'] if r['input_kg'] else np.nan,
                     'width_waste_pct': mt['width_waste_pct'],
                     'hist_width_pct_this_width': hist.width_pct.get(W, np.nan),
                     'hist_qty_pct_this_width': hist.qty_pct.get(W, np.nan),
                     'hist_orders_this_width': hist.orders.get(W, 0), 'objective': r['objective']})
    return {'material': mat, 'demand': demand, 'stock_only': stock_only, 'need_buy': need_buy, 'advise': advise, 'best_new': best_new, 'stock_pct': so_pct,
            'candidates': pd.DataFrame(rows), 'solutions': sols, 'kg_per_mm': kgmm, 'kgmm_source': kg_src, 'supplies': sup, 'future_fit': fut}


def pick_scenarios(res):
    """A = lowest predicted unusable waste, B = lowest purchase (whole rolls where roll weight is known),
    C = best balance = lowest optimiser objective with the management weights (recommended)."""
    c = res['candidates']
    if not res['need_buy']:
        return {k: None for k in 'ABC'}
    if c.empty:
        return {k: 'none' for k in 'ABC'}
    c = c[c.unmet_kg < 0.5] if (c.unmet_kg < 0.5).any() else c
    buy = c.buy_kg_whole_rolls.fillna(c.buy_kg)
    return {'A': int(c.sort_values(['waste_kg', 'buy_kg']).width.iloc[0]),
            'B': int(c.assign(b=buy).sort_values(['b', 'waste_kg']).width.iloc[0]),
            'C': int(c.sort_values(['objective', 'waste_kg']).width.iloc[0])}


# ---------------------------------------------------------------- whole plan
def run(jobs, stock, base, weights=None, buy=True):
    """buy=False: stock only — no purchase widths are tested."""
    weights = {**C.DEFAULT_WEIGHTS, **(weights or {})}
    parts = [(mat, jm, stock[stock.mat_key == mat]) for mat, jm in jobs.groupby('mat_key')]

    def one(p):
        r = optimise_material(p[0], p[1], p[2], base, weights, buy)
        r['scenarios'] = pick_scenarios(r)
        return r
    return dict(zip([p[0] for p in parts], _par_map(one, parts)))


def run_alloc(jobs, stock, base, weights=None, buy=True):
    """run() and stock_allocation() together: each material's lanes are given to its jobs as soon as that material's
    cutting plan is ready, while other materials are still being solved. Same answers. Returns (res, rows, back)."""
    weights = {**C.DEFAULT_WEIGHTS, **(weights or {})}
    parts = [(mat, jm, stock[stock.mat_key == mat]) for mat, jm in jobs.groupby('mat_key')]

    def one(p):
        r = optimise_material(p[0], p[1], p[2], base, weights, buy)
        r['scenarios'] = pick_scenarios(r)
        return (r,) + _alloc_material(p[0], r, p[1])
    outs = _par_map(one, parts)
    res = {p[0]: o[0] for p, o in zip(parts, outs)}
    return res, pd.DataFrame([x for o in outs for x in o[1]]), pd.DataFrame([x for o in outs for x in o[2]])


def _par_map(fn, items):
    """[fn(x) for x in items], up to PAR_WORKERS at the same time (the solver lets other threads run while it
    works), results in the same order. Each material is its own problem, so the answers are the same as one by one."""
    items = list(items)
    if len(items) < 2 or PAR_WORKERS < 2:
        return [fn(x) for x in items]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(min(PAR_WORKERS, len(items))) as ex:
        return list(ex.map(fn, items))


def chosen(res, scen):
    """Solution for one material under scenario A/B/C (stock-only when nothing needs buying)."""
    if scen == 'S':                    # stock only
        return None, res['stock_only']
    w = res['scenarios'][scen]
    if w is None:
        return None, res['stock_only']
    if w == 'none':
        return None, res['stock_only']
    return w, res['solutions'][w]


def scenario_summary(results, scen, base):
    """One row per material for scenario A/B/C, with the like-for-like historical comparison."""
    hm = base['by_material'].set_index('material')
    rows = []
    for mat, res in results.items():
        w, r = chosen(res, scen)
        if r is None:
            rows.append({'material': mat, 'buy_width': '-', 'note': 'Optimiser failed — check data'}); continue
        kgmm = res['kg_per_mm']
        rolls = math.ceil(r['buy_kg'] / (kgmm * w) - 1e-9) if w and pd.notna(kgmm) and r['buy_kg'] > 0 else (0 if not w else np.nan)
        mt = mm_totals(r)
        hq = hm.qty_pct.get(mat, np.nan)          # Stage 1: slitting scrap / kg slit
        hx = hm.hist_extra_pct.get(mat, np.nan)   # Stage 2: kg issued wider than needed / kg issued
        ht = hq + hx if pd.notna(hq) and pd.notna(hx) else np.nan
        hqw = hm.width_pct.get(mat, np.nan)       # Stage 1 in mm: unusable mm / jumbo mm
        hxw = hm.hist_extra_mm_pct.get(mat, np.nan)   # Stage 2 in mm: extra mm / issued mm
        htw = hqw + hxw if pd.notna(hqw) and pd.notna(hxw) else np.nan
        dw = sorted(res['demand'])
        rows.append({
            'material': mat, 'demand_kg': sum(res['demand'].values()),
            'buy_width': str(w) if w else 'No purchase', 'buy_rolls': rolls, 'buy_kg': r['buy_kg'],
            'buy_kg_whole_rolls': rolls * kgmm * w if w and pd.notna(rolls) and pd.notna(kgmm) else (0.0 if not w else np.nan),
            'stock_kg': r['stock_kg'], 'input_kg': r['input_kg'], 'waste_kg': r['waste_kg'], 'remnant_kg': r['remnant_kg'],
            'surplus_kg': r['surplus_kg'], 'unmet_kg': r['unmet_kg'],
            'pred_qty_pct': r['waste_kg'] / r['input_kg'] if r['input_kg'] else np.nan,
            'pred_width_pct': mt['width_waste_pct'],
            'req_widths': ', '.join(f'{x:g}' for x in dw),
            'buy_width_mm': rolls * w if w and pd.notna(rolls) else (0.0 if not w else np.nan),
            'stock_rolls': mt['stock_rolls'], 'stock_width_mm': mt['stock_width_mm'],
            'width_mm': mt['width_mm'], 'used_mm': mt['used_mm'], 'waste_mm': mt['waste_mm'], 'remnant_mm': mt['remnant_mm'],
            'hist_slit_width_pct': hqw, 'hist_extra_mm_pct': hxw, 'hist_width_total_pct': htw,
            'hist_waste_mm_same_mix': htw * mt['width_mm'] if pd.notna(htw) else np.nan,
            'hist_slit_pct': hq, 'hist_extra_pct': hx, 'hist_qty_pct': ht, 'hist_width_pct': hm.width_pct.get(mat, np.nan),
            'hist_waste_kg_same_mix': ht * r['input_kg'] if pd.notna(ht) else np.nan,
            'advice': _advice(res, r) if not w else '',
            'supply': '-' if not w else ('Buy (purchased before)' if mat in base['purchased'] else
                                         'Make in-house (laminate)' if '+' in mat else 'Never bought before — check supplier'),
            'roll_weight_from': res.get('kgmm_source', '') if w else '',
            'note': ('Roll weight unknown — roll count and mm not calculated' if w and pd.isna(kgmm) else '')
                    + ('' if pd.notna(ht) else 'No history for this material — left out of the comparison'),
        })
    return pd.DataFrame(rows)


def _advice(res, r):
    """Stock covers the jobs but wastes more than history: name the best width as advice (not a purchase)."""
    b = res.get('best_new')
    if not res.get('advise') or b is None or b[1] >= res['stock_pct']:
        return ''
    return (f"Stock covers the jobs but cutting it wastes {res['stock_pct']:.1%}. A new {int(b[0])} mm jumbo would waste "
            f"{b[1]:.1%} — buy only if this stock can go to other jobs.")


def compare(summary):
    """Historical vs predicted on the SAME materials and kg (mix-adjusted), so a different product mix cannot
    fake an improvement. Materials with no slitting history are left out of the comparison and counted."""
    s = summary[summary.hist_qty_pct.notna() & summary.input_kg.gt(0)] if 'hist_qty_pct' in summary else summary.iloc[0:0]
    inp = s.input_kg.sum()
    if not inp:
        return {'comparable_kg': 0.0}
    hist = s.hist_waste_kg_same_mix.sum() / inp
    pred = s.waste_kg.sum() / inp
    w = summary[summary.hist_width_total_pct.notna() & summary.width_mm.gt(0)]
    wmm = w.width_mm.sum()
    wk = w.input_kg.sum()
    hw = (w.hist_width_total_pct * w.input_kg).sum() / wk if wk else np.nan   # weighted by kg, like the kg %
    pw = (w.pred_width_pct * w.input_kg).sum() / wk if wk else np.nan
    width = {'comparable_mm': wmm, 'materials_compared_mm': len(w), 'hist_width_pct': hw, 'pred_width_pct': pw,
             'hist_mm': w.hist_waste_mm_same_mix.sum(), 'pred_mm': w.waste_mm.sum(), 'pp_reduction_mm': hw - pw,
             'rel_reduction_mm': (hw - pw) / hw if hw else np.nan, 'hist_util_mm': 1 - hw, 'pred_util_mm': 1 - pw}
    return {**width, 'comparable_kg': inp, 'materials_compared': len(s), 'materials_no_history': int(summary.hist_qty_pct.isna().sum()),
            'hist_pct': hist, 'pred_pct': pred, 'hist_kg': s.hist_waste_kg_same_mix.sum(), 'pred_kg': s.waste_kg.sum(),
            'pp_reduction': hist - pred, 'rel_reduction': (hist - pred) / hist if hist else np.nan,
            'hist_util': 1 - hist, 'pred_util': 1 - pred}


def cutting_plan(results, scen, jobs):
    """Rows: which roll (stock batch or new purchase) is slit how, plus job-wise allocation (stock first,
    earliest delivery first). Each stock batch is given out once (capacity tracked batch by batch)."""
    cut, alloc, batch_rows = [], [], []
    for mat, res in results.items():
        w, r = chosen(res, scen)
        if r is None:
            continue
        gsm = gsm_of(mat)
        for u in allocate(r):
            s_, lanes, trim, kg = u['s'], u['lanes'], u['trim'], u['kg']
            length = kg * 1e6 / (gsm * s_.width) if pd.notna(gsm) else np.nan
            cut.append({'material': mat, 'roll': s_.name, 'source': 'Purchase' if s_.is_purchase else 'Stock',
                        'roll_width': s_.width, 'pattern': pattern_text(lanes, trim), 'lanes': len(lanes),
                        'used_per_roll_mm': float(sum(lanes)), 'trim_mm': trim, 'rolls': u['rolls'],
                        'width_mm': u['width_mm'], 'used_mm': u['used_mm'], 'waste_mm': u['waste_mm'], 'remnant_mm': u['remnant_mm'],
                        'kg_slit': kg, 'used_kg': kg * sum(lanes) / s_.width,
                        'waste_kg': kg * trim / s_.width if trim < C.MIN_USABLE_MM else 0.0,
                        'remnant_kg': kg * trim / s_.width if trim >= C.MIN_USABLE_MM else 0.0,
                        'length_m': length})
            for br in u['batches']:
                batch_rows.append({'material': mat, **br, 'slit_as': pattern_text(lanes, trim), 'trim_mm': trim,
                                   'waste_mm': br['roll_share'] * trim if trim < C.MIN_USABLE_MM else 0.0,
                                   'remnant_mm': br['roll_share'] * trim if trim >= C.MIN_USABLE_MM else 0.0,
                                   'waste_kg': br['allocated_kg'] * trim / br['width'] if trim < C.MIN_USABLE_MM else 0.0,
                                   'remnant_kg': br['allocated_kg'] * trim / br['width'] if trim >= C.MIN_USABLE_MM else 0.0})
        jm = jobs[jobs.mat_key == mat].sort_values(['delivery_date', 'prio_n', 'job_no'], na_position='last')
        st_left, buy_left = dict(r['from_stock']), {k: r['made'][k] - r['from_stock'][k] for k in r['made']}
        for j in jm.itertuples():
            need = j.required_kg
            a = min(need, max(st_left.get(j.req_w, 0), 0)); st_left[j.req_w] = st_left.get(j.req_w, 0) - a; need -= a
            b = min(need, max(buy_left.get(j.req_w, 0), 0)); buy_left[j.req_w] = buy_left.get(j.req_w, 0) - b; need -= b
            alloc.append({'job_no': j.job_no, 'fg_name': j.fg_name, 'delivery_date': j.delivery_date, 'layer_no': j.layer_no,
                          'layer_name': _layer_name(j),
                          'material': mat, 'required_width': j.req_w, 'width_source': j.width_source, 'required_kg': j.required_kg,
                          'from_stock_kg': a, 'from_purchase_kg': b, 'unmet_kg': max(need, 0.0)})
    return pd.DataFrame(cut), pd.DataFrame(alloc), pd.DataFrame(batch_rows)


# ---------------------------------------------------------------- stock only: which stock roll goes to which job
def _layer_name(j):
    """Layer name from the API (Printing / Barrier / Sealant); for uploaded data without it: by layer number."""
    n = getattr(j, 'layer_name', None)
    if isinstance(n, str) and n:
        return n
    return 'Printing' if j.layer_no == 1 else ('Barrier' if j.layer_no == 2 else 'Sealant')


def _future(hist, width):
    s, n, ideal = fit_info(hist, width)
    return ('Ideal size' + (f', fits {n} past jobs' if n else '')) if ideal else (f'Fits {n} past jobs' if n else 'Odd size — no past job')


def _assign_lanes(chunks, jobs, max_rolls):
    """Which lane (chunk) of a stock roll goes to which job, all for ONE film and ONE lane width.

    chunks: [{'batch_no', 'left'}]  (left = kg of that lane still free)
    jobs:   [(key, need_kg, prio)]   prio 0..1, 1 = due first
    Rule: a job layer is made from at most `max_rolls` stock rolls (each extra roll is another join = more waste).
    Goal, in this order: cover as many kg as possible (a little extra weight for jobs due first), then use as few
    rolls per job as possible, then the smallest lane that fits (keeps big lanes for big jobs).
    Returns {key: [(chunk index, kg), ...]}."""
    out = {k: [] for k, _, _ in jobs}
    live = [i for i, c in enumerate(chunks) if c['left'] > 1e-6]
    if not live or not jobs:
        return out
    batch_of = {i: chunks[i]['batch_no'] for i in live}
    try:
        s = pywraplp.Solver.CreateSolver('SCIP')
        s.SetTimeLimit(LANES_MS)
        bl = {}
        for i in live:
            bl[batch_of[i]] = bl.get(batch_of[i], 0.0) + chunks[i]['left']
        a, z = {}, {}
        for k, need, _ in jobs:
            for b in bl:
                z[b, k] = s.BoolVar('')
            for i in live:
                cap = min(chunks[i]['left'], need)
                a[i, k] = s.NumVar(0, cap, '')
                s.Add(a[i, k] <= cap * z[batch_of[i], k])
            s.Add(sum(z[b, k] for b in bl) <= max_rolls)
            s.Add(sum(a[i, k] for i in live) <= need)
        for i in live:
            s.Add(sum(a[i, k] for k, _, _ in jobs) <= chunks[i]['left'])
        obj = s.Objective()
        for k, need, prio in jobs:
            for i in live:
                obj.SetCoefficient(a[i, k], 1.0 + 0.1 * prio)
            for b in bl:
                obj.SetCoefficient(z[b, k], -(1.0 + 1e-4 * bl[b]))      # 1 kg-equivalent per roll joined; smallest lane first
        obj.SetMaximization()
        sol, _ = _solve(s, LANES_MS)
        if sol is not None:
            for k, _, _ in jobs:
                out[k] = [(i, sol[a[i, k].index()]) for i in live if sol[a[i, k].index()] > 1e-6]
            return out
    except Exception:
        pass
    # fallback (solver failed): jobs due first; a single lane that fits (smallest), else the best pair, else the two biggest
    left = {i: chunks[i]['left'] for i in live}
    for k, need, _ in sorted(jobs, key=lambda x: -x[2]):
        fits = [i for i in live if left[i] >= need - 1e-6]
        if fits:
            pick = [min(fits, key=lambda i: left[i])]
        else:
            pairs = [(i, j) for n, i in enumerate(live) for j in live[n + 1:] if left[i] + left[j] >= need - 1e-6
                     and (batch_of[i] != batch_of[j] or max_rolls >= 2)]
            pick = list(min(pairs, key=lambda p: left[p[0]] + left[p[1]])) if pairs else \
                sorted(live, key=lambda i: -left[i])[:max_rolls]
        rest = need
        for i in sorted(pick, key=lambda i: -left[i]):
            take = min(rest, left[i])
            if take > 1e-6:
                out[k].append((i, take)); left[i] -= take; rest -= take
    return out


_WT = {k: float(v) for k, v in C.DEFAULT_WEIGHTS.items()}


def _roll_options(roll, w):
    """Best way to slit ONE untouched stock roll for lanes of one width w (k lanes + trim), under the no-waste rule:
    the trim left is at most EDGE_TRIM_MM, or MIN_USABLE_MM or more (a reusable roll). None when no cut is allowed.
    Returns {'k', 'trim', 'cost', 'yield_kg'}; yield_kg = kg of lanes the whole roll gives."""
    W, free = float(roll['width']), float(roll['free_kg'])
    best = None
    for k in range(int(W // w), 0, -1):
        trim = W - k * w
        if C.EDGE_TRIM_MM is not None and not (trim <= C.EDGE_TRIM_MM or trim >= C.MIN_USABLE_MM):
            continue
        cost = (5.0 if trim < C.MIN_USABLE_MM else 15.0) * trim / W          # same weights as the optimiser
        opt = {'k': k, 'trim': trim, 'cost': cost, 'yield_kg': free * k * w / W}
        if best is None or (opt['cost'], -k) < (best['cost'], -best['k']):
            best = opt
    return best


def _gkey(c):
    """Chunks of one roll cut one way (same batch, same pattern) share one run length."""
    return (c['batch_no'], c['pattern'])


def _lane_cost(trim, W, lane_list, w, wt):
    """Cost per kg of a width-w lane when a roll that is already cut like this simply runs longer: the trim it makes
    (waste or reusable remnant, same weights as the optimiser) plus the other lanes nobody asked for (they go to the store)."""
    n_w = lane_list.count(w)
    other = sum(lane_list) - n_w * w
    return ((wt['waste'] if trim < C.MIN_USABLE_MM else wt['remnant']) * trim + wt['surplus'] * 0.7 * other) / (n_w * w)


def _sources(w, chunks, spare, pending, used_b, wt):
    """Every place kg of lane width w can come from, for one job (`pending` = what LATER jobs are already promised):
      'free' = lane kg already cut and not promised to a later job (includes what this job already has from it),
      'ext'  = more kg if that roll runs longer (the film is on the roll, it is simply not cut yet),
      a spare roll nobody has touched (cut under the no-waste rule)."""
    per_batch = {}
    seen = set()
    for c in chunks:
        if _gkey(c) not in seen:
            seen.add(_gkey(c))
            per_batch[c['batch_no']] = per_batch.get(c['batch_no'], 0.0) + c['roll_kg_used']
    out = []
    for c in chunks:
        if c['w'] != w:
            continue
        rem = max(c['roll_free_kg'] - per_batch.get(c['batch_no'], 0.0), 0.0)
        free = max(c['left'] - pending.get(id(c), 0.0), 0.0)
        ext = rem * c['n_lanes_w'] * w / c['roll_width']
        if free < 0.05 and ext < 0.05:
            continue
        out.append({'kind': 'chunk', 'chunk': c, 'batch_no': c['batch_no'], 'free': free, 'ext': ext,
                    'cost': _lane_cost(c['trim_mm'], c['roll_width'], c['lane_list'], w, wt), 'in_job': c['batch_no'] in used_b})
    for r in spare:
        if r['width'] < w:
            continue
        o = _roll_options(r, w)
        if o:
            out.append({'kind': 'spare', 'roll': r, 'batch_no': r['batch_no'], 'free': 0.0, 'ext': o['yield_kg'], 'opt': o,
                        'cost': (wt['waste'] if o['trim'] < C.MIN_USABLE_MM else wt['remnant']) * o['trim'] / (o['k'] * w),
                        'in_job': False})
    return out


def _pick_sources(cands, need, max_rolls):
    """The best set of at most `max_rolls` rolls for the WHOLE need of a job (it may swap a roll it already has for a
    better one): cover the most kg, then waste/surplus the least, then keep the rolls it already has."""
    cs = sorted(cands, key=lambda c: (c['cost'], -(c['free'] + c['ext'])))
    top = [c for c in cs if c['in_job']] + [c for c in cs if not c['in_job']][:14]
    best = None
    for n in range(1, max(max_rolls, 1) + 1):
        for sub in itertools.combinations(top, n):
            segs = sorted([(0.0, m['free'], id(m), m, 'free') for m in sub if m['free'] > 0.05]
                          + [(m['cost'], m['ext'], id(m), m, 'ext') for m in sub if m['ext'] > 0.05], key=lambda x: x[:3])
            rest, plan, cost = need, [], 0.0
            for cst, cap, _, m, kind in segs:
                k = min(cap, rest)
                if k > 1e-9:
                    plan.append((m, kind, k))
                    rest -= k
                    cost += k * cst
                if rest <= 1e-9:
                    break
            key = (round(rest, 2), round(cost, 6), -sum(1 for m in sub if m['in_job']), n)
            if best is None or key < best[0]:
                best = (key, plan)
    return best[1] if best else []


def _extend(chunks, c, kg_lane):
    """Run the roll that made chunk c longer so its lane gives kg_lane more. Its other lanes grow too (store)."""
    extra = kg_lane * c['roll_width'] / (c['n_lanes_w'] * c['w'])
    for x in chunks:
        if _gkey(x) == _gkey(c):
            x['left'] += extra * x['n_lanes_w'] * x['w'] / x['roll_width']
            x['roll_kg_used'] += extra
            x['roll_share'] = x['roll_kg_used'] / x['roll_free_kg']


def stock_allocation(results, jobs):
    """Stock-only plan, one row per (job layer, stock roll). Jobs are served earliest delivery first.

    Each stock roll is slit with the pattern the optimiser chose (lanes run the full roll length).
    For the part of a roll that makes a job's lane:
      required kg      = kg of the job's width made from this roll
      kg to issue      = required kg x roll width / used width  (the job's lane plus its share of the trim)
      trim kg          = kg to issue - required kg  (waste if trim < 200 mm, reusable remnant if >= 200 mm)
    Demand the stock cannot cover is a 'Not in stock' row with 0 kg to issue.
    Lanes made beyond the demand (needed to fill a roll) are returned as rolls of that width (second table).
    Returns (rows, back_to_stock)."""
    items = [(mat, res, jobs[jobs.mat_key == mat]) for mat, res in results.items()]
    parts = _par_map(lambda x: _alloc_material(*x), items)
    rows = [r for p in parts for r in p[0]]
    back = [b for p in parts for b in p[1]]
    return pd.DataFrame(rows), pd.DataFrame(back)


def _alloc_material(mat, res, jm):
    """stock_allocation for one material (jm = its job layers). Returns (rows, back) as lists of dicts."""
    rows, back = [], []
    r = res['stock_only']
    jm = jm.sort_values(['delivery_date', 'prio_n', 'job_no'], na_position='last')
    chunks = []
    for u in (allocate(r) if r is not None else []):
        s_, lanes, trim = u['s'], u['lanes'], u['trim']
        used = float(sum(lanes))
        for b in u['batches']:
            for w in sorted(set(lanes), reverse=True):
                n = lanes.count(w)
                chunks.append({'batch_no': b['batch_no'], 'roll_type': b['roll_type'], 'roll_width': s_.width,
                               'roll_free_kg': b['free_kg'], 'roll_kg_used': b['allocated_kg'], 'roll_share': b['roll_share'],
                               'pattern': pattern_text(lanes, trim), 'lanes': len(lanes), 'trim_mm': trim, 'used_mm': used,
                               'w': w, 'n_lanes_w': n, 'lane_list': list(lanes), 'left': b['allocated_kg'] * n * w / s_.width})
    # Which lane goes to which job: at most MAX_ROLLS_PER_JOB stock rolls per job layer (every extra roll is another
    # join, and joins waste film). Solved per lane width; jobs due first get a little more weight.
    jl = list(jm.itertuples())
    n_jl = max(len(jl) - 1, 1)
    asg, more_cap = {}, {}
    # each lane width is its own problem (its own lanes, its own jobs): solved side by side, same answers
    tasks = []
    for wv in sorted({j.req_w for j in jl}):
        cw = [c for c in chunks if c['w'] == wv]
        todo = [(i, float(j.required_kg), 1.0 - i / n_jl) for i, j in enumerate(jl) if j.req_w == wv and j.required_kg > 1e-6]
        tasks.append((cw, todo))
    for (cw, todo), got in zip(tasks, _par_map(lambda t: _assign_lanes(t[0], t[1], C.MAX_ROLLS_PER_JOB), tasks)):
        for i, lst in got.items():
            asg[i] = [(cw[n], kg) for n, kg in lst]
        for i, _, _ in todo:
            asg.setdefault(i, [])
    # stock rolls the cutting plan did not touch: the job may still use them (see the repair below)
    touched = {c['batch_no'] for c in chunks}
    spare = []
    for sp_ in (res.get('supplies') or []):
        for b in sp_.batches.itertuples():
            if b.batch_no not in touched and b.free_kg > 0.05:
                spare.append({'batch_no': b.batch_no, 'roll_type': b.roll_type, 'width': float(b.width), 'free_kg': float(b.free_kg)})
    for i, j in enumerate(jl):
        need = j.required_kg
        base_row = {'job_no': j.job_no, 'fg_name': j.fg_name, 'delivery_date': j.delivery_date, 'layer_no': j.layer_no,
                    'layer_name': _layer_name(j),
                    'material': mat, 'required_width': j.req_w, 'width_source': j.width_source, 'job_required_kg': j.required_kg}
        # Repair. The cutting plan opens each roll only for the length the WHOLE list of jobs needs, so a job can end
        # up short although the rolls it has (or others) hold plenty of film. When a job is short, pick the best at most
        # MAX_ROLLS_PER_JOB rolls for all of it: lane kg already cut and not promised to a later job (free), the same
        # roll run longer (its other lanes go to the store), or a roll nobody has touched. Most kg first, then the
        # least waste/surplus; the job may swap a roll it has for a better one.
        lack = need - sum(kg for _, kg in asg.get(i, []))
        if lack > 0.05:
            used_b = {c['batch_no'] for c, _ in asg.get(i, [])}
            pending = {}
            for k_, lst_ in asg.items():
                if isinstance(k_, int) and k_ > i:
                    for c_, kg_ in lst_:
                        pending[id(c_)] = pending.get(id(c_), 0.0) + kg_
            cands = _sources(j.req_w, chunks, spare, pending, used_b, _WT)
            plan = _pick_sources(cands, need, C.MAX_ROLLS_PER_JOB)
            if sum(k for _, _, k in plan) > need - lack + 0.05:          # better than what the job has now
                sel = {}
                for m, kind, k in plan:
                    e = sel.setdefault(id(m), [m, 0.0, 0.0])
                    e[1 if kind == 'free' else 2] += k
                newasg = []
                for m, k_free, k_ext in sel.values():
                    if m['kind'] == 'spare':
                        r_, o_ = m['roll'], m['opt']
                        lanes = [j.req_w] * o_['k']
                        alloc_kg = k_ext * r_['width'] / (o_['k'] * j.req_w)
                        ch = {'batch_no': r_['batch_no'], 'roll_type': r_['roll_type'], 'roll_width': r_['width'],
                              'roll_free_kg': r_['free_kg'], 'roll_kg_used': alloc_kg, 'roll_share': alloc_kg / r_['free_kg'],
                              'pattern': pattern_text(lanes, o_['trim']), 'lanes': o_['k'], 'trim_mm': o_['trim'],
                              'used_mm': float(o_['k'] * j.req_w), 'w': j.req_w, 'n_lanes_w': o_['k'], 'lane_list': lanes,
                              'left': k_ext}
                        chunks.append(ch)
                        spare.remove(r_)
                        newasg.append((ch, k_ext))
                    else:
                        ch = m['chunk']
                        if k_ext > 1e-9:
                            _extend(chunks, ch, k_ext)
                        newasg.append((ch, k_free + k_ext))
                asg[i] = newasg          # a roll the job gave up keeps its lane kg: it goes to the store as an extra lane
            lack = need - sum(kg for _, kg in asg.get(i, []))
            if lack > 0.05:              # still short: would more rolls give it (the roll limit), or is there no stock?
                chosen = {c['batch_no'] for c, _ in asg.get(i, [])}
                more = sum(m['free'] + m['ext'] for m in _sources(j.req_w, chunks, spare, pending, chosen, _WT)
                           if m['batch_no'] not in chosen)
                more_cap[i] = more >= lack - 0.05
        for c, take in sorted(asg.get(i, []), key=lambda x: -x[1]):
            take = min(take, c['left'])
            c['left'] -= take
            need -= take
            issue = take * c['roll_width'] / c['used_mm']
            single = c['lanes'] == 1 and c['trim_mm'] == 0
            rows.append({**base_row, 'batch_no': c['batch_no'], 'roll_type': c['roll_type'], 'roll_width': c['roll_width'],
                         'wider_by_mm': c['roll_width'] - j.req_w, 'roll_free_kg': c['roll_free_kg'],
                         'action': 'Use as is (same width)' if single else 'Slit', 'pattern': c['pattern'],
                         'lanes_of_job_width': c['n_lanes_w'], 'trim_mm': c['trim_mm'],
                         'trim_type': '-' if c['trim_mm'] == 0 else ('Waste (< 200 mm)' if c['trim_mm'] < C.MIN_USABLE_MM
                                                                      else 'Reusable remnant (>= 200 mm)'),
                         'choice': ('1st — exact width' if c['trim_mm'] == 0 else
                                    f"1st — {c['trim_mm']:g} mm wider than needed" if c['trim_mm'] < C.MIN_USABLE_MM else
                                    f"2nd — leaves a {c['trim_mm']:g} mm roll in store"),
                         'required_kg': take, 'issue_kg': issue, 'trim_kg': issue - take, 'covered': 'From stock',
                         'remnant_future': _future(res.get('future_fit'), c['trim_mm']) if c['trim_mm'] >= C.MIN_USABLE_MM else '',
                         'roll_past_jobs': fit_info(res.get('future_fit'), c['roll_width'])[1]})
        if need > 0.05:
            limited = more_cap.get(i, False)     # more film exists, but only in more rolls than allowed
            rows.append({**base_row, 'batch_no': 'NOT IN STOCK', 'roll_type': '-', 'roll_width': np.nan, 'wider_by_mm': np.nan,
                         'roll_free_kg': np.nan, 'action': '-', 'pattern': '-', 'lanes_of_job_width': np.nan, 'trim_mm': np.nan,
                         'trim_type': '-', 'required_kg': need, 'issue_kg': 0.0, 'trim_kg': 0.0, 'covered': 'Not covered by stock',
                         'not_covered_why': (f'More than {C.MAX_ROLLS_PER_JOB} rolls would be needed (each roll gives only '
                                             f'part of the kg), so the rest is left out.' if limited
                                             else 'Not enough stock of this film at this width.')})
    for c in chunks:
        if c['left'] > 0.05:
            back.append({'material': mat, 'batch_no': c['batch_no'], 'roll_width': c['roll_width'], 'pattern': c['pattern'],
                         'width': c['w'], 'kg': c['left'], 'issue_kg': c['left'] * c['roll_width'] / c['used_mm'],
                         'future': _future(res.get('future_fit'), c['w'])})
    return rows, back
