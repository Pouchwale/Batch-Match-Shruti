"""Live SAP export (Decal-Match.xlsm): B2B and Inside B2B of the OPEN production orders (status Released / Planned).

The file is re-read automatically whenever it changes (Excel saves it, or a macro refreshes it from SAP). Reading takes
~30 s, so it runs in the background and the last good copy stays in use meanwhile; a parsed copy is cached on disk.
The read itself runs in a separate process (python -m server.build_store sap), so the big workbook never stays in the
app's memory: the app only opens the small parsed copy.

Width rule (company rule, same as everywhere else in the app):
  printing film (layer 1)          = CEILING(B2B, 10)
  barrier / sealant film (layer 2+) = CEILING(Inside B2B, 10) + 10
Inside B2B: SAP value of this production order -> latest SAP value of the same FG item -> B2B - 18 mm.
A B2B / Inside B2B below 50 mm (e.g. 1) is a dummy SAP value and is treated as missing.
"""
import hashlib
import math
import os
import pickle
import threading
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C

FILE = Path(C.env('P2_SAP_FILE') or 'Decal-Match.xlsm')
if not FILE.is_absolute():
    FILE = C.PROJECT / FILE
SHEET = C.env('P2_SAP_SHEET') or 'Decal_Match'
CACHE_DIR = C.PROJECT / 'cache'
INSIDE_GAP_MM = 18
OPEN_STATUSES = ('Released', 'Planned')
VERSION = 'sap-v1'          # bump when the parsing below changes (invalidates the disk cache)

COLS = ['Production Order No', 'Prod Order Date', 'Prod Order Status', 'FG Item Code', 'FG Item Name',
        'Prod Order Planned Qty', 'Customer Code', 'Sales Order No', 'Laminate Layers', 'Structure',
        'B2B Width MM', 'Inside B2B Width MM', 'Utilization Type', 'Used In Layer', 'Batch Item Name',
        'Used Material Width MM', 'Issued Qty This Batch', 'Last Issue Date',
        'Barrier Required Quantity', 'Sealant Required Quantity',
        'Printing Issued Quantity', 'Barrier Issued Quantity', 'Sealant Issued Quantity']

LOCK = threading.Lock()
ST = {'status': 'idle', 'message': '', 'mtime': None, 'loaded_at': None, 'rows': 0, 'loading': False,
      'open': None, 'fg_inside': None}


def _mtime():
    try:
        return FILE.stat().st_mtime
    except OSError:
        return None


def _ceil10(v):
    return math.ceil(v / 10) * 10 if pd.notna(v) else np.nan


def _valid(s):
    s = pd.to_numeric(s, errors='coerce')
    return s.where(s >= C.MIN_B2B_MM)


def _parse(df):
    df = df[[c for c in COLS if c in df.columns]].copy()
    df['Production Order No'] = pd.to_numeric(df['Production Order No'], errors='coerce')
    df = df[df['Production Order No'].notna()]
    df['po_no'] = df['Production Order No'].astype('int64').astype(str)
    df['b2b_v'] = _valid(df['B2B Width MM'])
    df['ins_v'] = _valid(df['Inside B2B Width MM'])
    df['Prod Order Date'] = pd.to_datetime(df['Prod Order Date'], errors='coerce')

    # latest real Inside B2B of each FG item, over every order in the file (closed ones too)
    h = df[df.ins_v.notna()].sort_values('Prod Order Date')
    fg_inside = h.groupby('FG Item Code').ins_v.last().to_dict()

    o = df[df['Prod Order Status'].isin(OPEN_STATUSES)]
    first = o.groupby('po_no').first()
    num = lambda c: pd.to_numeric(first[c], errors='coerce') if c in first else np.nan
    p = pd.DataFrame({
        'po_no': first.index, 'status': first['Prod Order Status'].values, 'po_date': first['Prod Order Date'].values,
        'fg_code': first['FG Item Code'].values, 'fg_name': first['FG Item Name'].values,
        'customer': first['Customer Code'].values, 'sales_order': first['Sales Order No'].values,
        'layers': num('Laminate Layers').values, 'structure': first['Structure'].values,
        'planned_qty': num('Prod Order Planned Qty').values,
        'b2b_sap': num('B2B Width MM').values, 'inside_sap': num('Inside B2B Width MM').values,
        'b2b': first.b2b_v.values, 'inside_po': first.ins_v.values,
        'iss_print': num('Printing Issued Quantity').values, 'iss_barrier': num('Barrier Issued Quantity').values,
        'iss_sealant': num('Sealant Issued Quantity').values,
        'req_barrier': num('Barrier Required Quantity').values, 'req_sealant': num('Sealant Required Quantity').values,
    })
    p['iss_total'] = p[['iss_print', 'iss_barrier', 'iss_sealant']].fillna(0).sum(axis=1)
    last = o.groupby('po_no')['Last Issue Date'].max() if 'Last Issue Date' in o else pd.Series(dtype=object)
    p['last_issue'] = pd.to_datetime(p.po_no.map(last), errors='coerce')

    ins, src = [], []
    for r in p.itertuples():
        if pd.notna(r.inside_po):
            ins.append(r.inside_po); src.append('SAP (this order)')
        elif pd.notna(fg_inside.get(r.fg_code, np.nan)):
            ins.append(fg_inside[r.fg_code]); src.append('SAP (earlier order of this item)')
        elif pd.notna(r.b2b):
            ins.append(r.b2b - INSIDE_GAP_MM); src.append(f'Estimated: B2B − {INSIDE_GAP_MM} mm')
        else:
            ins.append(np.nan); src.append('Missing — B2B not in SAP')
    p['inside_b2b'], p['inside_src'] = ins, src
    p['print_width'] = p.b2b.map(_ceil10)
    p['inner_width'] = p.inside_b2b.map(lambda v: _ceil10(v) + 10 if pd.notna(v) else np.nan)
    p['to_issue'] = np.where(p.iss_total > 0, 'Part issued', 'Nothing issued yet')
    p = p.sort_values(['po_date', 'po_no'], ascending=[False, False]).reset_index(drop=True)
    return p, fg_inside


def _cache_path():
    h = hashlib.md5()
    with open(FILE, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return CACHE_DIR / f'sap_{h.hexdigest()[:12]}_{VERSION}.pkl'


def build_cache():
    """Read the workbook and write the parsed copy. Called in its own process (server/build_store.py sap)."""
    import io
    cache = _cache_path()
    CACHE_DIR.mkdir(exist_ok=True)
    if not cache.exists():
        df = pd.read_excel(io.BytesIO(FILE.read_bytes()), sheet_name=SHEET, engine='openpyxl', usecols=lambda c: c in COLS)
        res = (*_parse(df), len(df))
        tmp = cache.with_suffix('.tmp')
        with open(tmp, 'wb') as f:
            pickle.dump(res, f, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, cache)
        for old in CACHE_DIR.glob('sap_*.pkl'):
            if old != cache:
                old.unlink(missing_ok=True)
    return {'cache': cache.name}


def _load():
    try:
        mt = _mtime()
        cache = _cache_path()
        if not cache.exists():          # read the workbook in a separate process (its memory is given back afterwards)
            from server import core
            r = core._child('sap')
            if not r.get('ok'):
                raise RuntimeError(r.get('error') or 'reading the SAP file failed')
        with open(cache, 'rb') as f:
            p, fg_inside, n = pickle.load(f)
        with LOCK:
            ST.update(status='ready', message='', mtime=mt, loaded_at=time.time(), rows=n, open=p,
                      fg_inside=fg_inside, loading=False)
    except Exception as e:
        traceback.print_exc()
        with LOCK:
            keep = ST['open'] is not None
            ST.update(status='ready' if keep else 'error', loading=False,
                      message=(('Last refresh failed, showing the previous copy. ' if keep else '') + f'{type(e).__name__}: {e}'))


def refresh(wait=False):
    """Start a (re)load when the file changed or was never read. wait=True blocks until it is done."""
    if not FILE.exists():
        with LOCK:
            if ST['open'] is None:
                ST.update(status='error', message=f'SAP file not found: {FILE}')
        return
    with LOCK:
        start = not ST['loading'] and (ST['open'] is None or _mtime() != ST['mtime'])
        if start:
            ST.update(loading=True, status='loading' if ST['open'] is None else ST['status'])
    if start:
        t = threading.Thread(target=_load, daemon=True)
        t.start()
    if wait:
        while ST['loading']:
            time.sleep(0.5)


def watch(seconds=60):
    def loop():
        while True:
            time.sleep(seconds)
            refresh()
    threading.Thread(target=loop, daemon=True).start()


def get(wait=False):
    """(open orders DataFrame, {fg_code: inside_b2b}) or (None, {}) when the file is not available."""
    refresh(wait=wait)
    return ST['open'], ST['fg_inside'] or {}


def status():
    return {'file': FILE.name, 'path': str(FILE), 'status': ST['status'], 'message': ST['message'],
            'mtime': ST['mtime'], 'loaded_at': ST['loaded_at'], 'rows': ST['rows'], 'loading': ST['loading'],
            'open_orders': 0 if ST['open'] is None else len(ST['open'])}
