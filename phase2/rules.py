"""Plant material rules for the stock plan (editable on the page, saved in phase2_data/material_rules.json).

1. Ideal thickness: a film type with a list of ideal microns (e.g. Natural LDPE 30, 55, 75, 85, 110) is issued at the
   nearest ideal micron when a job asks for another one (60 -> 55), within `max_mic_change`. Kg scales with the micron.
2. China PET: a plain PET in layer 2 is always issued from China PET stock. When a job due within `urgent_days` cannot
   be covered under the no-waste cutting rule, its China PET may be cut with more waste.
3. Foil structure: in a job with 4 layers, a foil in layer 2 or 3 is always issued as a foil structure (laminated with
   its neighbour, e.g. 12 mic PET + 7 mic Allu foil) — never as plain foil.
4. (Switched off.) Making a structure per job is no longer done: structures are made in bulk, ahead of time, from past
   use (phase2/structures.py, "Make structures"), kept in the store, and the open jobs are then allocated from the store.
   The code below stays for reference; `load()` always turns it off.
"""
import json
import re

import numpy as np
import pandas as pd

from . import config as C
from . import optimizer as O

RULES_FILE = C.DATA_DIR / 'material_rules.json'
DEFAULT_RULES = {
    'ideal_mic': {'natural ldpe': [30, 55, 75, 85, 110]},
    'max_mic_change': 10,           # never swap to an ideal micron further away than this
    'china_pet_layer2': True,
    'urgent_days': 3,               # due within this many days (or overdue) = urgent
    'foil_structure_4layer': True,
    'make_structures': False,       # per-job making is off: structures are made in bulk ahead (see phase2/structures.py)
    'printing_extra_every_m': 2000, # printing layer (layer 1): for every full 2,000 m of required length ...
    'printing_extra_add_m': 50,     # ... add 50 m more (stepped: 1,999 m -> +0, 2,000 m -> +50, 4,000 m -> +100)
    'extra_m_other': 50,            # every other layer: a flat 50 m (a structure counts once: it is one laminated roll)
}


def load():
    r = json.loads(json.dumps(DEFAULT_RULES))
    try:
        if RULES_FILE.exists():
            r.update(json.loads(RULES_FILE.read_text(encoding='utf-8')))
    except (OSError, ValueError):
        pass
    r.pop('extra_m_printing', None)    # old flat "+2000 m" rule from an earlier saved file: replaced by the stepped rule
    r['make_structures'] = False       # structures are made in bulk ahead of time, never per job (older saved files said True)
    return r


def clean(new):
    """Validate rules sent from the page. Raises ValueError with a plain message."""
    r = load()
    if 'ideal_mic' in new:
        im = {}
        for film, sizes in (new['ideal_mic'] or {}).items():
            film = re.sub(r'\s+', ' ', str(film).strip().lower())
            if not film:
                continue
            vals = sorted({float(x) for x in (sizes if isinstance(sizes, list) else re.split(r'[,\s]+', str(sizes))) if str(x).strip()})
            if not vals or any(v <= 0 or v > 500 for v in vals):
                raise ValueError(f'Ideal microns for "{film}" must be numbers between 1 and 500.')
            im[film] = [int(v) if v == int(v) else v for v in vals]
        r['ideal_mic'] = im
    for k, lo, hi in (('max_mic_change', 0, 100), ('urgent_days', 0, 60), ('printing_extra_every_m', 1, 50000),
                      ('printing_extra_add_m', 0, 50000), ('extra_m_other', 0, 50000)):
        if k in new:
            v = float(new[k])
            if not lo <= v <= hi:
                raise ValueError(f'{k} must be between {lo} and {hi}.')
            r[k] = int(v) if v == int(v) else v
    for k in ('china_pet_layer2', 'foil_structure_4layer', 'make_structures'):
        if k in new:
            r[k] = bool(new[k])
    return r


def save(new):
    r = clean(new)
    C.DATA_DIR.mkdir(parents=True, exist_ok=True)
    RULES_FILE.write_text(json.dumps(r, indent=2), encoding='utf-8')
    return r


# ---------------------------------------------------------------- extra metres
def add_allowance(df, rules):
    """Issue more than the job needs.
    Printing layer (layer 1): for every full `printing_extra_every_m` metres (2,000) of required length add
    `printing_extra_add_m` metres (50). Required metres = kg x 1,000,000 / (width mm x GSM), the same KG -> metre
    conversion used everywhere (it matches the ERP's own running metres within about 1%).
    Every other layer: a flat `extra_m_other` metres.
    Extra kg = metres x width (mm) x GSM / 1,000,000. The kg before it is kept in base_kg, so running it again never
    adds the allowance twice. A layer with nothing left to issue (0 kg) gets none."""
    from .inputs import gsm_of, required_width
    d = df.copy()
    if not len(d):
        return d
    if 'base_kg' not in d:
        d['base_kg'] = d.required_kg
    w = pd.to_numeric(d.required_width, errors='coerce')
    w = w.where(w.notna(), [required_width(l, b, i) for l, b, i in zip(d.layer_no, d.b2b, d.inside_b2b)])
    w = np.ceil(pd.to_numeric(w, errors='coerce'))
    gsm = d.material.map({m: gsm_of(m) for m in d.material.unique()})
    base = pd.to_numeric(d.base_kg, errors='coerce')
    ok = (base > 0) & w.notna() & gsm.notna()
    every = max(float(rules.get('printing_extra_every_m', 2000) or 2000), 1.0)
    add = float(rules.get('printing_extra_add_m', 50) or 0)
    base_m = (base * 1_000_000 / (w * gsm)).where(ok)                  # metres the job needs on this layer
    steps = np.floor(base_m.fillna(0) / every + 1e-9)                  # full 2,000 m blocks
    printing = pd.to_numeric(d.layer_no, errors='coerce') == 1
    m = np.where(printing, steps * add, float(rules.get('extra_m_other', 0) or 0))
    d['allowance_base_m'] = base_m
    d['allowance_steps'] = np.where(ok & printing, steps, 0)
    d['allowance_m'] = np.where(ok, m, 0.0)
    d['allowance_kg'] = np.where(ok, m * w * gsm / 1_000_000, 0.0)
    d['required_kg'] = base + d.allowance_kg
    if 'material_layer_kg' in d:
        d['material_layer_kg'] = d.required_kg
    return d


# ---------------------------------------------------------------- per layer
def ideal(key, rules):
    """'60 mic natural ldpe' -> ('55 mic natural ldpe', (60, 55)); unchanged -> (key, None)."""
    m = re.fullmatch(r'(\d+(?:\.\d+)?) mic (.+)', str(key))
    if not m:
        return key, None
    mic, film = float(m.group(1)), m.group(2)
    sizes = (rules.get('ideal_mic') or {}).get(film)
    if not sizes or any(abs(mic - s) < 1e-6 for s in sizes):
        return key, None
    to = min(sizes, key=lambda s: (abs(s - mic), s))
    if abs(to - mic) > float(rules.get('max_mic_change', 10)) + 1e-6:
        return key, None
    return f'{to:g} mic {film}', (mic, float(to))


def china(key, layer_no, rules):
    """Plain PET in layer 2 -> China PET."""
    if rules.get('china_pet_layer2') and int(layer_no) == 2 and re.fullmatch(r'\d+(?:\.\d+)? mic pet', str(key)):
        return key.replace(' mic pet', ' mic china pet'), 'Layer 2 PET is always issued as China PET'
    return key, None


def lam_index(laminates):
    """{sorted films: stock name} so a structure matches whatever order its films are written in."""
    out = {}
    for k in sorted(laminates, key=lambda x: -(laminates.get(x, 0) if isinstance(laminates, dict) else 0)):
        out.setdefault(tuple(sorted(p.strip() for p in k.split(' + '))), k)
    return out


def is_foil(key):
    return 'allu foil' in str(key)


# ---------------------------------------------------------------- make the structure
def _children(row, short, rules, idx):
    """Rows that make `short` kg of the structure `row` from its films."""
    parts = json.loads(row['parts'])
    tot = sum(p['kg'] for p in parts) or 1.0
    groups = [[p] for p in parts]
    nos = {p['layer_no'] for p in parts}
    if rules.get('foil_structure_4layer') and row.get('foil_job') and len(parts) > 2 and {2, 3} <= nos:
        # the foil must stay a foil structure: make layers 2+3 as one structure, the rest as plain films
        groups = [[p for p in parts if p['layer_no'] in (2, 3)]] + [[p] for p in parts if p['layer_no'] not in (2, 3)]
    out = []
    for g in groups:
        covers = '+'.join(str(p['layer_no']) for p in g)
        if len(g) > 1:
            key = idx.get(tuple(sorted(p['key'] for p in g))) or ' + '.join(p['key'] for p in g)
            notes = []
        else:
            key, n = china(g[0]['key'], g[0]['layer_no'], rules)
            notes = [n] if n else []
            if n:
                g = [{**g[0], 'name': re.sub(r'\bPET\b', 'China PET', g[0]['name'], flags=re.I)}]
        out.append({**row, 'rid': f"{row['job_no']}:{covers}", 'parent_rid': row['rid'], 'root_rid': row['root_rid'],
                    'layer_no': g[0]['layer_no'], 'layers_covered': covers, 'material': key, 'mat_key': key,
                    'material_as_given': ' + '.join(p['name'] for p in g), 'is_structure': len(g) > 1,
                    'parts': json.dumps(g), 'need_kg': short * sum(p['kg'] for p in g) / tot,
                    'required_kg': short * sum(p['kg'] for p in g) / tot, 'sent_kg': 0.0,
                    'notes': json.dumps(notes), 'made': True})
    return out


def _covered(al):
    if al is None or al.empty:
        return {}
    fs = al[al.covered == 'From stock']
    return fs.groupby([fs.job_no.astype(str), fs.layer_no.astype(int), fs.material]).required_kg.sum().to_dict()


def plan(jobs, stock, base, weights, rules, laminates, step=None):
    """Stock plan with the material rules. Returns (rows to plan, optimiser result, every row incl. structures sent to be
    made, info). Structures the store cannot cover are split into their films (rule 4), repeated until nothing changes."""
    rows = jobs.copy()
    for c, v in (('rid', None), ('parts', None), ('notes', '[]'), ('foil_job', False), ('is_structure', False)):
        if c not in rows:
            rows[c] = v
    rows['rid'] = rows.rid.fillna(rows.job_no.astype(str) + ':' + rows.layer_no.astype(int).astype(str))
    rows['parts'] = [p if isinstance(p, str) else json.dumps([{'layer_no': int(r.layer_no), 'key': r.mat_key,
                                                               'name': str(r.material_as_given), 'kg': float(r.required_kg)}])
                     for p, r in zip(rows.parts, rows.itertuples())]
    rows['is_structure'] = rows.is_structure.eq(True)
    rows['parent_rid'] = None
    rows['root_rid'] = rows.rid
    rows['need_kg'] = rows.required_kg.astype(float)
    rows['sent_kg'] = 0.0
    rows['made'] = False
    idx = lam_index(laminates)
    if rules.get('make_structures'):
        for it in range(5):
            st = rows[rows.is_structure & (rows.required_kg > 0.05)]
            if st.empty:
                break
            if step:
                step(f'Checking structures in the store (round {it + 1})')
            res_s, al_s, _ = O.run_alloc(st, stock, base, weights, buy=False)
            cov = _covered(al_s)
            new, changed = [], False
            for i, r in st.iterrows():
                c = min(cov.get((str(r.job_no), int(r.layer_no), r.mat_key), 0.0), r.required_kg)
                short = r.required_kg - c
                if short <= 0.05:
                    continue
                changed = True
                rows.at[i, 'required_kg'] = c
                rows.at[i, 'sent_kg'] += short
                for ch in _children(rows.loc[i].to_dict(), short, rules, idx):
                    hit = rows.index[rows.rid == ch['rid']]
                    if len(hit):        # already being made: add to it
                        rows.loc[hit[0], ['need_kg', 'required_kg']] += ch['need_kg']
                    else:
                        new.append(ch)
            if new:
                rows = pd.concat([rows, pd.DataFrame(new)], ignore_index=True)
            if not changed:
                break
    fin = rows[rows.required_kg > 0.05].reset_index(drop=True)
    if step:
        step('Distributing the stock over the open jobs (OR-Tools)')
    res, al, back = O.run_alloc(fin, stock, base, weights, buy=False)

    # rule 2: urgent China PET jobs still not covered may be cut with more waste
    info = {'relaxed': [], 'urgent_days': rules.get('urgent_days', 3)}
    soon = pd.Timestamp.today().normalize() + pd.Timedelta(days=int(rules.get('urgent_days', 3)))
    cov = _covered(al)
    fin['got_kg'] = [cov.get((str(r.job_no), int(r.layer_no), r.mat_key), 0.0) for r in fin.itertuples()]
    fin['urgent'] = fin.delivery_date.notna() & (fin.delivery_date <= soon)
    for mat in fin.loc[fin.mat_key.str.contains('china pet', na=False), 'mat_key'].unique():
        fm = fin[fin.mat_key == mat]
        late = fm[fm.urgent & (fm.required_kg - fm.got_kg > 0.05)]
        if late.empty or C.EDGE_TRIM_MM is None:
            continue
        keep = fm[(fm.got_kg > 0.05) | fm.urgent]
        old = C.EDGE_TRIM_MM
        try:
            C.EDGE_TRIM_MM = None
            r2 = O.optimise_material(mat, keep, stock[stock.mat_key == mat], base, {**C.DEFAULT_WEIGHTS, **(weights or {})}, buy=False)
        finally:
            C.EDGE_TRIM_MM = old
        r2['scenarios'] = O.pick_scenarios(r2)
        s_old, s_new = res[mat]['stock_only'], r2['stock_only']
        got_old = sum(res[mat]['demand'].values()) - (s_old['unmet_kg'] if s_old else sum(res[mat]['demand'].values()))
        got_new = sum(r2['demand'].values()) - (s_new['unmet_kg'] if s_new else sum(r2['demand'].values()))
        if s_new and got_new > got_old + 0.05:
            res[mat] = r2
            info['relaxed'].append({'material': mat, 'jobs': sorted(set(late.job_no.astype(str)))})
    fin = fin.drop(columns=['got_kg', 'urgent'])
    if not info['relaxed']:
        info['alloc'] = (al, back)   # res is unchanged since: the results can use this instead of solving it again
    return fin, res, rows, info
