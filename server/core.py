"""Shared state for the web API: the loaded ERP file (Phase 1 results), background jobs, JSON helpers.

The ERP file is not held in memory. When it changes it is read and analysed ONCE in a separate process
(server/build_store.py) into an indexed store on disk (server/datastore.py); the app then opens only the tables a
screen asks for (R / T below are lazy), and big tables are paged straight from the index."""
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

from . import datastore, edits, settings

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / 'cache'          # the indexed store of the current source file (see datastore.py)
CODE_FILES = [ROOT / 'wastage' / 'engine.py', ROOT / 'wastage' / 'excel_report.py']

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env', override=True)
except ImportError:
    pass
# The ERP batch-lineage Excel the whole app reads. Set P1_SOURCE_FILE in .env to point at another file
# (e.g. an Excel that refreshes itself from the ERP). The file is checked every P1_WATCH_SECONDS and
# re-analysed automatically when it changes.
# An admin can override these on the Data index page (server/settings.py); apply_settings() picks the change up live.
SOURCE_FILE = settings.source_path()
WATCH_SECONDS = int(settings.get('watch_seconds'))
# The source workbook gets its data from SAP through an Excel Power Query. Every REFRESH_HOURS the app has Excel
# refresh that query and save the file (tools/refresh_excel.ps1); the watcher above then re-analyses it. 0 = off.
REFRESH_HOURS = float(settings.get('refresh_hours'))
REFRESH_SCRIPT = ROOT / 'tools' / 'refresh_excel.ps1'
REFRESH_STATE = ROOT / 'phase2_data' / 'excel_refresh.json'
RF = {'running': False, 'last_at': None, 'last_ok_at': None, 'last_result': None, 'started': None}

LOCK = threading.Lock()
P1 = {'status': 'idle', 'file': None, 'rows': 0, 'message': '', 'started': None, 'raw': None, 'T': None, 'R': None,
      'store': None, 'data_md5': None, 'mtime': None, 'loaded_at': None, 'refreshing': False, 'checked_at': None,
      'build_s': None}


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
        if P1['R'] is not None:
            P1.update(status='ready', refreshing=False, message=f'Last refresh failed, showing the previous analysis. {msg}')
        else:
            P1.update(status='error', refreshing=False, message=msg)


def _child(*args, timeout=3600):
    """Run `python -m server.build_store <args>` in its own process; returns its last JSON line."""
    env = {**os.environ, 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'PYTHONIOENCODING': 'utf-8'}
    r = subprocess.run([sys.executable, '-m', 'server.build_store', *map(str, args)], cwd=str(ROOT), env=env,
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    for line in reversed((r.stdout or '').strip().splitlines()):
        if line.startswith('{'):
            try:
                return json.loads(line)
            except ValueError:
                break
    err = (r.stderr or r.stdout or '').strip().splitlines()
    return {'ok': False, 'error': err[-1] if err else f'exit code {r.returncode}'}


def _load(path, name):
    """Open the store of this file; build it first (in a separate process) when the file or the analysis code changed."""
    try:
        mt = _mtime()
        h = hashlib.md5()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        md5 = h.hexdigest()
        # the folder changes with the file, the analysis code, and the admin changes / index settings
        ver = hashlib.md5((code_version() + edits.signature()).encode()).hexdigest()
        out = datastore.store_dir(md5, ver)
        built = None
        if not (out / 'manifest.json').exists():
            t0 = time.time()
            res = _child('p1', path, out, md5)
            if not res.get('ok'):
                _fail(res.get('error') or 'The analysis failed.')
                return
            built = time.time() - t0
        st = datastore.Store(out, budget_mb=float(settings.get('memory_mb')))
        T, R = datastore.Frames(st, 'T'), datastore.Frames(st, 'R')
        with LOCK:
            old = P1['store']
            P1.update(status='ready', file=name, rows=st.rows, raw=datastore.RawRef(st), T=T, R=R, store=st, data_md5=md5,
                      message='', mtime=mt, loaded_at=time.time(), refreshing=False,
                      **({'build_s': round(built, 1)} if built is not None else {}))
        if old is not None:
            old.drop()                      # the previous file's tables leave memory
        datastore.cleanup(keep=out)         # older stores (and the old one-file caches) leave the disk
    except Exception as e:  # never leave the page spinning: report the error
        traceback.print_exc()
        _fail(f'{type(e).__name__}: {e}')


def start_load():
    """(Re)analyse the source file in the background. While a refresh runs, the previous results stay on screen."""
    if not SOURCE_FILE.exists():
        with LOCK:
            if P1['R'] is None:
                P1.update(status='error', file=SOURCE_FILE.name, message=f'Source file not found: {SOURCE_FILE}')
        return
    with LOCK:
        if P1['status'] == 'loading' or P1['refreshing']:
            P1['again'] = True            # something changed during this build: build once more when it ends
            return
        if P1['R'] is not None:
            P1.update(refreshing=True, started=time.time())
        else:
            P1.update(status='loading', file=SOURCE_FILE.name, started=time.time(), message='')
    threading.Thread(target=_load_then_again, args=(SOURCE_FILE, SOURCE_FILE.name), daemon=True).start()


def _load_then_again(path, name):
    _load(path, name)
    with LOCK:
        again = P1.pop('again', False)
    if again:
        start_load()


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


REFRESH_PID = REFRESH_STATE.with_name('excel_refresh.pid')   # the hidden Excel of a refresh that is running


def _close_left_excel():
    """A refresh that was cut off (server restart, timeout) can leave its hidden Excel running, holding the workbook
    so every later refresh reports 'open in Excel'. Close that one Excel, by the process id the script wrote; only
    when that process is still an Excel started for automation (never an Excel the user opened)."""
    try:
        pid = int(REFRESH_PID.read_text().strip())
    except (OSError, ValueError):
        return
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-Command',
                            f"(Get-CimInstance Win32_Process -Filter \"ProcessId={pid} and Name='EXCEL.EXE'\").CommandLine"],
                           capture_output=True, text=True, timeout=60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if '/automation' in (r.stdout or '').lower():
            subprocess.run(['taskkill', '/PID', str(pid), '/F'], capture_output=True, timeout=60)
    except Exception:
        traceback.print_exc()
    try:
        REFRESH_PID.unlink()
    except OSError:
        pass


def refresh_excel():
    """Have Excel refresh the SAP query in the source workbook and save it. Runs in the caller's thread (minutes)."""
    with LOCK:
        if RF['running']:
            return False
        RF.update(running=True, started=time.time())
    try:
        if not SOURCE_FILE.suffix.lower().startswith('.xls'):
            raise RuntimeError('the source is not an Excel file')
        _close_left_excel()
        r = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(REFRESH_SCRIPT),
                            '-Path', str(SOURCE_FILE), '-PidFile', str(REFRESH_PID)],
                           capture_output=True, text=True, timeout=3600, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        out = (r.stdout or r.stderr or '').strip().splitlines()
        res = out[-1] if out else f'exit code {r.returncode}'
        ok = r.returncode == 0
    except Exception as e:
        res, ok = f'ERROR: {type(e).__name__}: {e}', False
    _close_left_excel()       # normally already gone (the script removes the pid file); after a timeout it is not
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
    time.sleep(30)            # let the first analysis start
    while True:
        if REFRESH_HOURS <= 0:            # off (can be switched on again from the Data index page)
            time.sleep(60)
            continue
        last = RF['last_at'] or 0
        ok_last = RF['last_result'] and str(RF['last_result']).startswith('OK')
        wait = (REFRESH_HOURS * 3600 if ok_last or not RF['last_at'] else 3600) - (time.time() - last)
        if wait <= 0:
            refresh_excel()
            continue
        time.sleep(min(wait, 60))         # short naps, so a changed setting is picked up within a minute


def apply_settings():
    """Use the saved index settings now. A changed source file (or anything baked into the index) is analysed again."""
    global SOURCE_FILE, WATCH_SECONDS, REFRESH_HOURS
    src = settings.source_path()
    WATCH_SECONDS = int(settings.get('watch_seconds'))
    REFRESH_HOURS = float(settings.get('refresh_hours'))
    st = P1['store']
    if st is not None:
        st.budget = float(settings.get('memory_mb'))
    if src != SOURCE_FILE:
        SOURCE_FILE = src
        with LOCK:
            P1['mtime'] = None
    start_load()


def edits_state():
    """The admin changes, each with what happened to it in the current index."""
    lst = edits.load()
    st = P1['store']
    man = st.man if st is not None else {}
    rep = man.get('edit_report') or {}
    sig = edits.signature(lst)
    current = man.get('edits_sig') == sig
    built = man.get('built_at') or 0
    out = []
    for e in sorted(lst, key=lambda e: -e['id']):
        r = rep.get(str(e['id']))
        # the outcome in the index on screen; a change saved after that index was built is still waiting
        ok = r and (current or (e.get('at') or 0) < built)
        out.append({**e, 'status': r if ok else 'waiting'})
    return {'edits': out, 'pending': not current, 'busy': P1['status'] == 'loading' or P1['refreshing'],
            'built_at': built, 'status': P1['status'], 'message': P1['message']}


def refresh_status():
    nxt = None
    if REFRESH_HOURS > 0:
        ok_last = RF['last_result'] and str(RF['last_result']).startswith('OK')
        nxt = (RF['last_at'] or time.time()) + (REFRESH_HOURS * 3600 if ok_last or not RF['last_at'] else 3600)
    return {**RF, 'hours': REFRESH_HOURS, 'next_at': nxt}


def need_p1():
    """(raw, T, R, base) or raise 409 when the file is not ready. raw, T and R read a table from disk only when it
    is used; raw (the Excel rows) is read only by the few things that need it (use raw.frame())."""
    from fastapi import HTTPException
    if P1['status'] != 'ready':
        raise HTTPException(409, P1.get('message') or 'The ERP file is still being analysed.')
    st = P1['store']
    return P1['raw'], P1['T'], P1['R'], st.base(P1['T'], P1['R'])


def store():
    """The indexed store of the current file (raises 409 when it is not ready)."""
    need_p1()
    return P1['store']


def memory():
    """What of the current file is in memory right now."""
    st = P1['store']
    return st.stats() if st is not None else None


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
