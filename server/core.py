"""Shared state for the web API: the loaded ERP file (Phase 1 results), background jobs, JSON helpers."""
import hashlib
import json
import os
import pickle
import threading
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

from wastage import engine

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / 'cache'          # processed Phase 1 results (pickle) of the current source file
CODE_FILES = [ROOT / 'wastage' / 'engine.py', ROOT / 'wastage' / 'excel_report.py']

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env', override=True)
except ImportError:
    pass
# The ERP batch-lineage Excel the whole app reads. Set P1_SOURCE_FILE in .env to point at another file
# (e.g. an Excel that refreshes itself from the ERP). The file is checked every P1_WATCH_SECONDS and
# re-analysed automatically when it changes.
SOURCE_FILE = Path(os.environ.get('P1_SOURCE_FILE') or 'Decal-Match.xlsm')
if not SOURCE_FILE.is_absolute():
    SOURCE_FILE = ROOT / SOURCE_FILE
WATCH_SECONDS = int(os.environ.get('P1_WATCH_SECONDS') or 60)
# The source workbook gets its data from SAP through an Excel Power Query. Every REFRESH_HOURS the app has Excel
# refresh that query and save the file (tools/refresh_excel.ps1); the watcher above then re-analyses it. 0 = off.
REFRESH_HOURS = float(os.environ.get('P1_REFRESH_HOURS') or 24)
REFRESH_SCRIPT = ROOT / 'tools' / 'refresh_excel.ps1'
REFRESH_STATE = ROOT / 'phase2_data' / 'excel_refresh.json'
RF = {'running': False, 'last_at': None, 'last_ok_at': None, 'last_result': None, 'started': None}

LOCK = threading.Lock()
P1 = {'status': 'idle', 'file': None, 'rows': 0, 'message': '', 'started': None, 'raw': None, 'T': None, 'R': None,
      'base': None, 'data_md5': None, 'mtime': None, 'loaded_at': None, 'refreshing': False, 'checked_at': None}


def code_version():
    return hashlib.md5(b''.join(p.read_bytes() for p in CODE_FILES)).hexdigest()


def _mtime():
    try:
        return SOURCE_FILE.stat().st_mtime
    except OSError:
        return None


def _fail(msg):
    """A failed (re)load never wipes good results: keep showing the last good analysis and say why."""
    with LOCK:
        if P1['raw'] is not None:
            P1.update(status='ready', refreshing=False, message=f'Last refresh failed, showing the previous analysis. {msg}')
        else:
            P1.update(status='error', refreshing=False, message=msg)


def _load(path, name):
    try:
        mt = _mtime()
        data = path.read_bytes()
        md5 = hashlib.md5(data).hexdigest()
        CACHE_DIR.mkdir(exist_ok=True)
        cache = CACHE_DIR / f'p1_{md5[:12]}_{code_version()[:8]}.pkl'
        raw = T = R = None
        if cache.exists():
            try:
                with open(cache, 'rb') as f:
                    raw, T, R = pickle.load(f)
            except Exception:
                raw = None
        if raw is None:
            raw = engine.load_excel(data)
            raw = engine.fill_current_stock(raw, _live_stock())
            miss = engine.missing_columns(raw)
            if miss:
                _fail('The file is missing columns the analysis needs: ' + ', '.join(miss))
                return
            T, R = engine.run(raw)
            for old in CACHE_DIR.glob('p1_*.pkl'):      # keep only the current file's cache (each is ~90 MB)
                old.unlink(missing_ok=True)
            with open(cache, 'wb') as f:
                pickle.dump((raw, T, R), f, protocol=pickle.HIGHEST_PROTOCOL)
        from phase2 import optimizer as O
        base = O.baseline(T, R)
        with LOCK:
            P1.update(status='ready', file=name, rows=len(raw), raw=raw, T=T, R=R, base=base, data_md5=md5, message='',
                      mtime=mt, loaded_at=time.time(), refreshing=False)
    except Exception as e:  # never leave the page spinning: report the error
        traceback.print_exc()
        _fail(f'{type(e).__name__}: {e}')


def start_load():
    """(Re)analyse the source file in the background. While a refresh runs, the previous results stay on screen."""
    if not SOURCE_FILE.exists():
        with LOCK:
            if P1['raw'] is None:
                P1.update(status='error', file=SOURCE_FILE.name, message=f'Source file not found: {SOURCE_FILE}')
        return
    with LOCK:
        if P1['status'] == 'loading' or P1['refreshing']:
            return
        if P1['raw'] is not None:
            P1.update(refreshing=True, started=time.time())
        else:
            P1.update(status='loading', file=SOURCE_FILE.name, started=time.time(), message='')
    threading.Thread(target=_load, args=(SOURCE_FILE, SOURCE_FILE.name), daemon=True).start()


def _watch():
    """Re-analyse the source file whenever it changes (checked every WATCH_SECONDS). The modified time must stay
    the same for a few seconds first, so a file that is still being written is not read half-way."""
    while True:
        time.sleep(WATCH_SECONDS)
        with LOCK:
            P1['checked_at'] = time.time()
            busy = P1['status'] == 'loading' or P1['refreshing']
            known = P1['mtime']
        mt = _mtime()
        if busy or mt is None or mt == known:
            continue
        time.sleep(5)
        if _mtime() == mt:
            start_load()


def start_watch():
    threading.Thread(target=_watch, daemon=True).start()
    threading.Thread(target=_refresh_loop, daemon=True).start()


# ------------------------------------------------------------------ live stock + SAP refresh
def _live_stock():
    """{(batch no, item code): kg} from the live stock API, for the Batch Current Stock column the SAP export lacks.
    Empty when the API is not set up or fails (the analysis then shows no current stock, never a wrong one)."""
    try:
        from phase2 import api, config as C
        if not C.api_configured():
            return {}
        sr = api.fetch_raw('stock')
        q = pd.to_numeric(sr['quantity'], errors='coerce')
        return {(str(a), str(b)): float(v) for (a, b), v in q.groupby([sr['batchCode'], sr['itemCode']]).sum().items()}
    except Exception:
        traceback.print_exc()
        return {}


def _rf_save():
    try:
        REFRESH_STATE.parent.mkdir(exist_ok=True)
        REFRESH_STATE.write_text(json.dumps({k: RF[k] for k in ('last_at', 'last_ok_at', 'last_result')}), encoding='utf-8')
    except OSError:
        pass


def _rf_load():
    try:
        RF.update(json.loads(REFRESH_STATE.read_text(encoding='utf-8')))
    except (OSError, ValueError):
        pass


def refresh_excel():
    """Have Excel refresh the SAP query in the source workbook and save it. Runs in the caller's thread (minutes)."""
    import subprocess
    with LOCK:
        if RF['running']:
            return False
        RF.update(running=True, started=time.time())
    try:
        if not SOURCE_FILE.suffix.lower().startswith('.xls'):
            raise RuntimeError('the source is not an Excel file')
        r = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(REFRESH_SCRIPT),
                            '-Path', str(SOURCE_FILE)], capture_output=True, text=True, timeout=3600)
        out = (r.stdout or r.stderr or '').strip().splitlines()
        res = out[-1] if out else f'exit code {r.returncode}'
        ok = r.returncode == 0
    except Exception as e:
        res, ok = f'ERROR: {type(e).__name__}: {e}', False
    now = time.time()
    with LOCK:
        RF.update(running=False, last_at=now, last_result=res, **({'last_ok_at': now} if ok else {}))
    _rf_save()
    if ok:
        start_load()          # do not wait for the watcher
    return ok


def start_refresh():
    if RF['running']:
        return False
    threading.Thread(target=refresh_excel, daemon=True).start()
    return True


def _refresh_loop():
    """Every REFRESH_HOURS: refresh the workbook from SAP. Counted from the last attempt, also across restarts; a
    failed attempt is tried again after an hour."""
    _rf_load()
    if REFRESH_HOURS <= 0:
        return
    time.sleep(30)            # let the first analysis start
    while True:
        last = RF['last_at'] or 0
        ok_last = RF['last_result'] and str(RF['last_result']).startswith('OK')
        wait = (REFRESH_HOURS * 3600 if ok_last or not RF['last_at'] else 3600) - (time.time() - last)
        if wait <= 0:
            refresh_excel()
            continue
        time.sleep(min(wait, 600))


def refresh_status():
    nxt = None
    if REFRESH_HOURS > 0:
        ok_last = RF['last_result'] and str(RF['last_result']).startswith('OK')
        nxt = (RF['last_at'] or time.time()) + (REFRESH_HOURS * 3600 if ok_last or not RF['last_at'] else 3600)
    return {**RF, 'hours': REFRESH_HOURS, 'next_at': nxt}


def need_p1():
    """(raw, T, R, base) or raise 409 when the file is not ready."""
    from fastapi import HTTPException
    if P1['status'] != 'ready':
        raise HTTPException(409, P1.get('message') or 'The ERP file is still being analysed.')
    return P1['raw'], P1['T'], P1['R'], P1['base']


# ------------------------------------------------------------------ JSON
def clean(v):
    """Make any pandas / numpy value JSON-safe."""
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [clean(x) for x in v]
    if isinstance(v, pd.DataFrame):
        return records(v)
    if isinstance(v, (pd.Timestamp, np.datetime64)):
        return None if pd.isna(v) else pd.Timestamp(v).isoformat()
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return None if not np.isfinite(v) else float(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if v is pd.NaT:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def records(df):
    if df is None or len(df) == 0:
        return []
    return json.loads(df.to_json(orient='records', date_format='iso', default_handler=str))


def table(df, cols, keep=()):
    """{columns: [{key, label, fmt}], rows: [...]} for the columns that exist. cols = [(source, label, fmt)]."""
    cols = [c for c in cols if df is not None and c[0] in df.columns]
    use = [c[0] for c in cols] + [k for k in keep if df is not None and k in df.columns and k not in [c[0] for c in cols]]
    return {'columns': [{'key': k, 'label': l, 'fmt': f} for k, l, f in cols],
            'rows': records(df[use]) if df is not None and len(df) else []}
