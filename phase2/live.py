"""Live API layouts -> Phase 2 standard layout, and one material name shared by jobs, stock and history.

Jobs  (report bom-pouch-open):         one row per PO with Layer 1-4 Material / Thick (mic) / Weight (kg) / Width (mm).
Stock (report inventory-current-stock): batchCode, category, itemCode, itemDescription, location, quantity.
"""
import functools
import re

import numpy as np
import pandas as pd

from . import config as C

_TYPES = [  # (pattern, canonical film) — first match wins inside one part of a laminate
    (r'allu|\balu\b|foil', 'allu foil'),
    (r'bopa|nylon', 'bopa'),
    (r'white\s*met', 'white metpet'),
    (r'met(?:alli[sz]|ali[sz])?(?:ed)?\s*(?:pet|polyester)|metpet|met\s*\+', 'metpet'),
    (r'met(?:alli[sz]|ali[sz])?(?:ed)?\s*bopp', 'met bopp'),
    (r'china.*\b(?:pet|polyester)\b', 'china pet'),   # China PET is its own film (layer 2 rule)
    (r'matt?e?\s*pet', 'matte pet'),
    (r'pet|polyester', 'pet'),
    (r'matt?e?\s*bopp', 'matte bopp'),
    (r'pearl', 'pearl bopp'),
    (r'gloss\s*bopp', 'gloss bopp'),
    (r'bopp', 'bopp'),
    (r'cpp', 'cpp'),
    (r'milky', 'milky ldpe'),
    (r'ldpe|poly|natural|\bpe\b', 'natural ldpe'),
    (r'paper|chromo|kraft', 'paper'),
    (r'coating|hsl', 'coating'),
]
_FOIL_MIC = {6.35: 7.0}   # foil is sold as 6.35 mic and specified on jobs as 7 mic
NON_FILM = ('paper', 'coating')


def _canon_part(part):
    p = str(part).lower()
    m = re.search(r'(\d+(?:\.\d+)?)\s*(?:mic|micron|gsm)', p)
    film = next((name for pat, name in _TYPES if re.search(pat, p)), None)
    if film is None:
        return None
    mic = float(m.group(1)) if m else np.nan
    if film == 'allu foil':
        mic = _FOIL_MIC.get(mic, mic)
    unit = 'gsm' if film == 'paper' else 'mic'
    return f'{mic:g} {unit} {film}' if pd.notna(mic) else film


def canon(name):
    return _canon_text(str(name))


@functools.lru_cache(maxsize=50000)     # the same few hundred names come up tens of thousands of times
def _canon_text(name):
    """Material key used to match jobs, stock and history: '<micron> mic <film>' per layer, laminate parts joined
    with ' + '. Supplier / grade words (CC, CT, HST, high OD, film, brand) are ignored (China PET is kept apart); matte, white, milky,
    met, pearl and gloss are kept because they are different films. Widths in the name are dropped."""
    s = re.sub(r'(\d+(?:\.\d+)?)\s*mm\b', ' ', name, flags=re.I)
    parts = [_canon_part(x) for x in s.split('+') if x.strip()]
    parts = [p for p in parts if p]
    return ' + '.join(parts)


INSIDE_GAP_MM = 18   # Inside B2B unknown -> B2B - 18 mm (same estimate as Phase 1)

STAGE_DONE = {  # 'Real Status (PPC)' -> layers whose film has already been used
    'DONE|Printing': {1}, 'DONE|Doctoring': {1},
    'DONE|Lamination': 'all', 'DONE|Slitting': 'all', 'DONE|Pouching': 'all',
}


def _num(v):
    return pd.to_numeric(pd.Series([v]), errors='coerce').iloc[0]


def planned_paper(mat):
    """True for paper that the plan should cover (config PLAN_PAPER, e.g. 80 GSM cromo paper). Phase 1 still leaves
    all paper out of the past-data figures."""
    s = re.sub(r'\s+', ' ', str(mat).lower().replace('chromo', 'cromo')).strip()
    return any(p in s for p in C.PLAN_PAPER)


def is_coating(mat, mic):
    """A 4 gsm heat-seal coating on paper is not a roll to issue (the ERP gives it no weight)."""
    return bool(re.search(r'heat\s*-?\s*seal|\bhsl\b', str(mat).lower())) and pd.notna(mic) and mic <= 10


def jobs_from_api(df, laminates=(), inside_map=None, sap_inside=None, rules=None):
    """One row per PO -> one row per layer still to be issued. Returns (rows, skipped).

    Required kg = Layer N Weight (kg) x Open Order Qty % / 100 (paper has no ERP weight: gsm x width x R Mtrs).
    Required width: layer 1 = CEILING(B2B,10) (company rule); layer 2+ = 'Layer N Width (mm)' from the API, because
    the API has no Inside B2B. Layers already used by the job's stage (Real Status), jobs on HOLD, paper and coatings
    are left out and listed. Two neighbouring layers (2+) that exist as one pre-laminated film in `laminates`
    (e.g. METPET + LDPE) become one requirement of that laminate (kg = both layers). `rules` = phase2.rules (ideal
    micron, China PET in layer 2, foil structure in 4-layer jobs)."""
    from . import rules as RU
    import json
    rules = rules or RU.load()
    idx = RU.lam_index(laminates)
    rows, skipped = [], []
    for r in df.to_dict('records'):
        po = str(r.get('PO No.', '')).strip()
        status = str(r.get('Real Status (PPC)') or '').strip()
        if status.upper().startswith('HOLD'):
            skipped.append({'job_no': po, 'layer_no': '-', 'reason': 'Job on HOLD'}); continue
        done = STAGE_DONE.get(status, set())
        if done == 'all':
            skipped.append({'job_no': po, 'layer_no': 'all', 'reason': f'Film already used ({status})'}); continue
        open_pct = _num(r.get('Open Order Qty %'))
        open_pct = 100.0 if pd.isna(open_pct) else open_pct
        # layer names (company rule): layer 1 = Printing, layer 2 = Barrier, layer 3 and after = Sealant
        def lname(i):
            return 'Printing' if i == 1 else ('Barrier' if i == 2 else 'Sealant')

        layers = []
        for i in range(1, 5):
            mat, mic = str(r.get(f'Layer {i} Material') or '').strip(), _num(r.get(f'Layer {i} Thick (mic)'))
            if mat.lower() in ('', 'none', 'nan') or pd.isna(mic) or mic <= 0:
                continue
            paper = planned_paper(mat)
            name = mat if paper else f'{mic:g} mic {mat}'      # a paper name already carries its gsm
            key = canon(name)
            if i in done:
                skipped.append({'job_no': po, 'layer_no': i, 'reason': f'Layer already used ({status})',
                                'material': name, 'layer_name': lname(i), 'stage': status.split('|')[0] if '|' not in status
                                else status.replace('DONE|', '') + ' done'}); continue
            if is_coating(mat, mic):
                skipped.append({'job_no': po, 'layer_no': i, 'reason': f'Coating, not a roll ({mat} {mic:g})'}); continue
            non_film = [n for n in NON_FILM if n in key]
            if not key or (non_film and not (paper and non_film == ['paper'])):
                skipped.append({'job_no': po, 'layer_no': i, 'reason': f'Not a film roll ({mat})'}); continue
            kg = _num(r.get(f'Layer {i} Weight (kg)'))
            wapi = _num(r.get(f'Layer {i} Width (mm)'))
            kg_note = 'erp'
            if paper and (pd.isna(kg) or kg <= 0):
                # the ERP gives paper no layer weight: work it out the way the ERP does for films —
                # gsm (= thickness column) x layer width (m) x running metres (R Mtrs) / 1000
                rm = _num(r.get('R Mtrs'))
                if pd.notna(rm) and rm > 0 and pd.notna(wapi) and wapi > 0:
                    kg = mic * (wapi / 1000) * rm / 1000
                    kg_note = f'{mic:g} gsm x {wapi / 1000:.3f} m wide x {rm:,.0f} m long'
            notes = []
            key2, sw = RU.ideal(key, rules)
            if sw:          # ideal thickness: same metres of a thinner / thicker film -> kg scales with the micron
                notes.append(f'Job asks {sw[0]:g} mic; {sw[1]:g} mic is the ideal size we use (kg x {sw[1]:g}/{sw[0]:g})')
                name = f'{sw[1]:g} mic {mat}'
                kg = kg * sw[1] / sw[0] if pd.notna(kg) else kg
                key = key2
            layers.append({'layer_no': i, 'name': name, 'key': key, 'w_api': wapi, 'kg_note': kg_note, 'notes': notes,
                           'kg': kg * open_pct / 100 if pd.notna(kg) else np.nan})
        # Structure = a ready-made laminate ('+' in its stock name, e.g. METPET + LDPE). Neighbouring layers 2+ whose
        # films match a structure name in the store (in any order) become ONE requirement of that structure (kg = all
        # its layers). Longest structure first (3 films before 2). Layer 1 (printing) is never part of one. A structure
        # the store cannot cover is made from its films later (phase2.rules.plan).
        n_layers = sum(1 for i in range(1, 5) if str(r.get(f'Layer {i} Material') or '').strip().lower() not in ('', 'none', 'nan'))
        foil_job = bool(rules.get('foil_structure_4layer')) and n_layers >= 4 and any(
            is_f and L['layer_no'] in (2, 3) for L in layers for is_f in [RU.is_foil(L['key'])])

        def make(run, lam, note=None):
            return {**run[0], 'name': ' + '.join(x['name'] for x in run), 'key': lam, 'kg': sum(x['kg'] for x in run),
                    'kg_note': 'erp', 'w_api': np.nanmax([x['w_api'] for x in run]), 'structure': True,
                    'covers': '+'.join(str(x['layer_no']) for x in run),
                    'notes': [n for x in run for n in x['notes']] + ([note] if note else []),
                    'parts': [{'layer_no': x['layer_no'], 'key': x['key'], 'name': x['name'], 'kg': x['kg']} for x in run]}

        def ok_run(run):
            nos = [x['layer_no'] for x in run]
            return nos == list(range(nos[0], nos[0] + len(run))) and all(pd.notna(x['kg']) for x in run)

        merged, k = [], 0
        while k < len(layers):
            a = layers[k]
            hit = None
            if a['layer_no'] >= 2:
                for n in range(len(layers) - k, 1, -1):
                    run = layers[k:k + n]
                    lam = idx.get(tuple(sorted(x['key'] for x in run)))
                    if lam and ok_run(run):
                        hit = make(run, lam)
                        break
                # 4-layer job: a foil in layer 2 or 3 is always a foil structure (layers 2+3), even if none is in stock
                if hit is None and foil_job and a['layer_no'] == 2 and k + 1 < len(layers) and ok_run(layers[k:k + 2])                         and any(RU.is_foil(x['key']) for x in layers[k:k + 2]):
                    run = layers[k:k + 2]
                    lam = idx.get(tuple(sorted(x['key'] for x in run))) or ' + '.join(x['key'] for x in run)
                    hit = make(run, lam, '4-layer job: the foil is issued only as a foil structure')
            if hit:
                if foil_job and hit['covers'] == '2+3':
                    hit['notes'] = list(dict.fromkeys(hit['notes'] + ['4-layer job: the foil is issued only as a foil structure']))
                merged.append(hit)
                k += len(hit['parts']); continue
            one = {**a, 'covers': str(a['layer_no']), 'structure': False,
                   'parts': [{'layer_no': a['layer_no'], 'key': a['key'], 'name': a['name'], 'kg': a['kg']}]}
            ck, cn = RU.china(a['key'], a['layer_no'], rules)
            if cn:
                one.update(key=ck, notes=one['notes'] + [cn], name=re.sub(r'\bPET\b', 'China PET', one['name'], flags=re.I),
                           parts=[{**one['parts'][0], 'key': ck}])
            merged.append(one); k += 1
        b2b = _num(r.get('B2B Width'))
        fg = str(r.get('FG Item Code') or '').strip()
        ib = (inside_map or {}).get(fg, np.nan)
        sb = (sap_inside or {}).get(po, np.nan)      # live SAP export: Inside B2B of this very production order
        for L in merged:
            # company rule: printing (layer 1) = CEILING(B2B,10); barrier / sealant (layer 2+) = CEILING(Inside B2B,10) + 10.
            # The API has no Inside B2B: it is taken from the Phase 1 history of the same FG code; for an FG never made
            # before it is estimated as B2B - 18 mm (the same estimate Phase 1 uses). Only when B2B itself is missing is
            # the API's own layer width used.
            ok_b2b = pd.notna(b2b) and b2b >= C.MIN_B2B_MM
            if L['layer_no'] == 1:
                rule, ins, ins_src = ok_b2b, np.nan, ''
                note = 'Printing rule: CEILING(B2B,10)' if rule else 'API layer width (B2B missing)'
            else:
                if pd.notna(sb) and sb >= C.MIN_B2B_MM:
                    ins, ins_src = sb, 'SAP, this order'
                elif pd.notna(ib) and ib >= C.MIN_B2B_MM:
                    ins, ins_src = ib, 'past orders of this FG'
                elif ok_b2b:
                    ins, ins_src = b2b - INSIDE_GAP_MM, f'estimated: B2B - {INSIDE_GAP_MM} mm'
                else:
                    ins, ins_src = np.nan, ''
                rule = pd.notna(ins)
                note = (f'Barrier/sealant rule: CEILING(Inside B2B,10)+10 (Inside B2B {ins_src})' if rule
                        else 'API layer width (B2B missing)')
            rows.append({'job_no': po, 'fg_name': r.get('Job Name'), 'customer': r.get('Customer Name'),
                         'delivery_date': pd.to_datetime(r.get('Due Date'), format='%m/%d/%y', errors='coerce'),
                         'priority': status, 'layer_no': L['layer_no'], 'layers_covered': L['covers'],
                         'layer_name': ' + '.join(dict.fromkeys(lname(int(x)) for x in str(L['covers']).split('+'))),
                         'material': L['key'], 'material_as_given': L['name'], 'is_structure': L['structure'],
                         'rid': f"{po}:{L['covers']}", 'parts': json.dumps(L['parts']), 'notes': json.dumps(L['notes']),
                         'foil_job': foil_job,
                         'b2b': b2b, 'inside_b2b': ins, 'inside_src': ins_src, 'fg_code': fg, 'width_note': note,
                         'api_width': L['w_api'], 'material_layer_kg': L['kg'], 'kg_note': L['kg_note'], 'open_pct': open_pct,
                         'rm_ready': r.get('PO RM Pouch Ready?'), 'order_qty': _num(r.get('Order Qty.')),
                         'required_width': np.nan if rule else L['w_api'], 'required_kg': L['kg'],
                         'po_status': r.get('PO Status')})
    out = pd.DataFrame(rows)
    if len(out):
        out['structure'] = out.job_no.map(out.groupby('job_no').material_as_given.apply(' / '.join))
    return out, pd.DataFrame(skipped, columns=['job_no', 'layer_no', 'reason', 'material', 'layer_name', 'stage'])


def stock_from_api(df, categories=('RM- Laminates',)):
    """Stock rows of the film category. Width is read from the item description ('… 970 mm').
    The API has no reservation or status fields, so reserved = 0 (the dashboard says so)."""
    d = df[df['category'].astype(str).str.strip().isin(categories)]
    w = d['itemDescription'].astype(str).str.extract(r'(\d+(?:\.\d+)?)\s*mm\b', flags=re.I)[0]
    bc = d['batchCode'].astype(str)
    return pd.DataFrame({'batch_no': (bc + ' @ ' + d['location'].astype(str)).values, 'batch_code': bc.values,
                         'material': d['itemDescription'].values, 'item_code': d['itemCode'].values,
                         'width': pd.to_numeric(w, errors='coerce').values,
                         'qty_kg': pd.to_numeric(d['quantity'], errors='coerce').round(3).values,
                         'reserved_kg': 0.0, 'status': '', 'warehouse': d['location'].values,
                         'roll_type': np.where(bc.str.lower().str.startswith('j/'), 'Baby', 'Jumbo'),
                         'length_m': np.nan})
