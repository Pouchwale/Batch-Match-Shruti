"""Admin changes to the data: corrected, added or deleted rows of the Excel file or of any table in the index.

The source Excel is never written to. Changes are kept in phase2_data/edits.json (local, never committed; every save and
undo is also appended to edits_log.jsonl) and applied each time the index is built, so they survive every SAP refresh:

  1. the Excel is read, then the changes to Excel rows are applied,
  2. the analysis runs on those rows (so every result and suggestion follows the change),
  3. then the direct changes to result / lineage tables are applied, before the store is written.

A row is found again by its fingerprint: a hash of all its values (plus which copy it is, when identical rows repeat).
When the row itself changes in SAP (or a result row changes because of another change) the fingerprint no longer
matches and the change is reported as "row not found" instead of being applied to the wrong row."""
import hashlib
import json
import os
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import settings

ROOT = Path(__file__).resolve().parent.parent
FILE = settings.STATE_DIR / 'edits.json'
LOG = settings.STATE_DIR / 'edits_log.jsonl'
_LOCK = threading.RLock()
VOLATILE = {'Batch Current Stock'}         # filled from the live stock API on every build: not part of a row's identity


# ---------------------------------------------------------------- the list
def load():
    try:
        d = json.loads(FILE.read_text(encoding='utf-8'))
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def _save(lst):
    FILE.parent.mkdir(exist_ok=True)
    tmp = FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(lst, indent=1, default=str), encoding='utf-8')
    os.replace(tmp, FILE)


def _log(action, e, by):
    try:
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'at': time.time(), 'action': action, 'by': by, 'edit': e}, default=str) + '\n')
    except OSError:
        pass


def signature(lst=None):
    """Changes whenever the changes (or what is baked into the index) change: part of the store's folder name."""
    lst = load() if lst is None else lst
    core = [{k: e.get(k) for k in ('id', 'table', 'op', 'fp', 'changes', 'values')} for e in lst]
    return hashlib.md5((json.dumps(core, sort_keys=True, default=str) + settings.index_signature()).encode()).hexdigest()


# ---------------------------------------------------------------- fingerprints
def fingerprints(df):
    """One text per row: hash of all its values + which copy of an identical row it is."""
    n = len(df)
    if n == 0:
        return []
    cols = [i for i, c in enumerate(df.columns) if str(c) not in VOLATILE]
    if cols:
        sub = df.iloc[:, cols]
        sub.columns = range(len(cols))
        try:
            h = pd.util.hash_pandas_object(sub, index=False).to_numpy()      # by value and type, fast
        except TypeError:                                                   # a column it cannot hash: as text
            sub = sub.astype(object)
            h = pd.util.hash_pandas_object(sub.where(sub.notna(), '').astype(str), index=False).to_numpy()
    else:
        h = np.zeros(n, dtype='uint64')
    occ = pd.Series(h).groupby(h).cumcount().to_numpy()
    return [f'{a:016x}-{b}' for a, b in zip(h, occ)]


# ---------------------------------------------------------------- typing values
def kind(s):
    if pd.api.types.is_bool_dtype(s):
        return 'bool'
    if pd.api.types.is_datetime64_any_dtype(s):
        return 'date'
    if pd.api.types.is_numeric_dtype(s):
        return 'num'
    return 'text'


def cast(k, v, label=''):
    """A typed cell value from what was typed in. Raises ValueError with a readable message."""
    if v is None or (isinstance(v, str) and v.strip() == ''):
        return None
    if k == 'num':
        try:
            return float(str(v).replace(',', '').strip())
        except ValueError:
            raise ValueError(f'{label}: "{v}" is not a number')
    if k == 'date':
        t = pd.to_datetime(str(v).strip(), errors='coerce')
        if pd.isna(t):
            raise ValueError(f'{label}: "{v}" is not a date (use YYYY-MM-DD)')
        return t
    if k == 'bool':
        return str(v).strip().lower() in ('1', 'true', 'yes', 'y')
    return str(v)


def _set(df, i, j, v):
    """df.iat[i, j] = v; a column that cannot hold v (int column, text in a number column) is widened first."""
    if v is None and kind(df.iloc[:, j]) in ('num', 'date'):
        v = np.nan
    try:
        df.iat[i, j] = v
    except (TypeError, ValueError):
        col = df.iloc[:, j].astype(float if isinstance(v, float) else object)
        col.iat[i] = v
        df.isetitem(j, col)


# ---------------------------------------------------------------- applying (build process)
def apply(df, table, lst, report):
    """(df with this table's changes applied, fingerprint of every row of the result). report[id] = outcome."""
    fp = fingerprints(df)
    mine = sorted((e for e in lst if e.get('table') == table), key=lambda e: e['id'])
    if not mine:
        return df, fp
    df = df.copy()
    pos = {f: i for i, f in enumerate(fp)}
    kinds = [kind(df.iloc[:, j]) for j in range(df.shape[1])]
    cidx = {}
    for j, c in enumerate(df.columns):
        cidx.setdefault(str(c), j)
    drop, adds = set(), []
    for e in mine:
        if e['op'] == 'add':
            adds.append(e)
            continue
        i = pos.get(e.get('fp'))
        if i is None:
            report[e['id']] = 'row not found'
            continue
        try:
            if e['op'] == 'delete':
                drop.add(i)
            else:
                for c, v in (e.get('changes') or {}).items():
                    j = cidx.get(c)
                    if j is not None:
                        _set(df, i, j, cast(kinds[j], v, c))
            report[e['id']] = 'applied'
        except Exception as ex:          # one bad change never stops the build
            report[e['id']] = f'not applied: {ex}'
    plain = isinstance(df.index, pd.RangeIndex)
    if drop:
        keep = np.ones(len(df), bool)
        keep[list(drop)] = False
        df = df[keep]
        fp = [f for f, k in zip(fp, keep) if k]
        if plain:
            df = df.reset_index(drop=True)
    if adds:
        rows, ok = [], []
        for e in adds:
            vals = e.get('values') or {}
            try:
                rows.append({c: cast(kinds[cidx[str(c)]], vals.get(str(c)), str(c)) if str(c) in vals else None
                             for c in df.columns})
                ok.append(e)
                report[e['id']] = 'applied'
            except Exception as ex:
                report[e['id']] = f'not applied: {ex}'
        if rows:
            new = pd.DataFrame(rows, columns=df.columns)
            for j, c in enumerate(df.columns):           # keep the column types where the new values allow it
                try:
                    if kinds[j] == 'num':
                        new[c] = pd.to_numeric(new[c])
                    elif kinds[j] == 'date':
                        new[c] = pd.to_datetime(new[c])
                except (TypeError, ValueError):
                    pass
            df = pd.concat([df, new], ignore_index=plain)
            fp = fp + [f'add:{e["id"]}' for e in ok]
    return df, fp


# ---------------------------------------------------------------- saving (the app)
def _next_id(lst):
    return max([int(e['id']) for e in lst] + [0]) + 1


def _blank(a):
    return a is None or (isinstance(a, str) and a.strip() == '') or (isinstance(a, float) and a != a)


def _differs(a, b):
    if _blank(a) or _blank(b):
        return _blank(a) != _blank(b)
    try:
        return float(str(a).replace(',', '')) != float(str(b).replace(',', ''))
    except ValueError:
        return str(a).strip()[:19] != str(b).strip()[:19] if ('T' in str(b) or '-' in str(b)) else str(a).strip() != str(b).strip()


def save(table, op, fp, changes=None, values=None, before=None, label='', note='', by=''):
    """Record one change. fp = fingerprint of the row as it was in the source (or 'add:<id>' for an added row).
    A second change to the same row is merged into the first one. Returns the saved entry (None = change removed)."""
    with _LOCK:
        lst = load()
        now = time.time()
        if fp and fp.startswith('add:'):                       # a row added earlier: change or remove that addition
            aid = int(fp[4:])
            e = next((x for x in lst if x['id'] == aid), None)
            if e is None:
                raise ValueError('That added row is no longer in the list of changes.')
            if op == 'delete':
                lst.remove(e)
                _save(lst)
                _log('undo-add', e, by)
                return None
            e['values'] = {**(e.get('values') or {}), **(changes or {})}
            e.update(at=now, by=by or e.get('by'), note=note or e.get('note', ''))
            _save(lst)
            _log('update', e, by)
            return e
        if op == 'add':
            e = {'id': _next_id(lst), 'table': table, 'op': 'add', 'fp': None, 'values': values or {}, 'label': label,
                 'note': note, 'by': by, 'at': now}
            lst.append(e)
            _save(lst)
            _log('add', e, by)
            return e
        old = next((x for x in lst if x['table'] == table and x.get('fp') == fp and x['op'] in ('edit', 'delete')), None)
        if old is not None and op == 'edit' and old['op'] == 'edit':
            bf = {**(before or {}), **old.get('before', {})}            # the source value, from before the FIRST change
            ch = {k: v for k, v in {**old.get('changes', {}), **(changes or {})}.items() if _differs(v, bf.get(k))}
            if not ch:                                                    # changed back to what the source has
                lst.remove(old)
                _save(lst)
                _log('undo', old, by)
                return None
            old.update(changes=ch, before={k: bf.get(k) for k in ch}, at=now, by=by or old.get('by'),
                       note=note or old.get('note', ''))
            _save(lst)
            _log('update', old, by)
            return old
        if old is not None:                                               # delete after edit (or edit after delete)
            lst.remove(old)
        e = {'id': _next_id(lst + ([old] if old else [])), 'table': table, 'op': op, 'fp': fp, 'label': label,
             'note': note, 'by': by, 'at': now}
        if op == 'edit':
            ch = {k: v for k, v in (changes or {}).items() if _differs(v, (before or {}).get(k))}
            if not ch:
                raise ValueError('Nothing was changed.')
            e.update(changes=ch, before={k: (before or {}).get(k) for k in ch})
        else:
            e['before'] = before or {}
        lst.append(e)
        _save(lst)
        _log(op, e, by)
        return e


def remove(eid, by=''):
    """Undo one change (it leaves the list; the log keeps it)."""
    with _LOCK:
        lst = load()
        e = next((x for x in lst if x['id'] == int(eid)), None)
        if e is None:
            raise KeyError(eid)
        lst.remove(e)
        _save(lst)
        _log('undo', e, by)
        return e


def by_fp(table):
    """{fingerprint: change} of one table, for marking changed rows on screen."""
    out = {}
    for e in load():
        if e['table'] == table:
            out[e['fp'] if e['op'] != 'add' else f'add:{e["id"]}'] = e
    return out
