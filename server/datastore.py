"""Indexed store of one analysed ERP file: the app opens only the part a screen needs.

The Excel file is read ONCE, whenever it changes, in a separate process (server/build_store.py), and written here:

  cache/p1_<file md5>_<code>_<FORMAT>/
     manifest.json            what the store holds: every table with its rows, columns and size (written last)
     raw.pkl                  the Excel rows (the biggest part: read only for the Excel report and practice data)
     T__<name>.pkl            one file per lineage table (batches, issues, orders, ...)
     R__<name>.pkl            one file per result table (the tables the screens show)
     objects.pkl              small things: summary figures (H), material list, Phase 2 history (base)
     index.sqlite             every result table (and lineage table, as T__<name>) again, as an indexed SQLite table.
                              A screen that shows page 7 of a table reads just those rows from disk; search, sort and
                              filter run inside SQLite. A drill-down (one PO) reads just that PO's rows the same way.

In the app nothing is loaded until a screen asks for it. Then at most CACHE_MB of the most recently used tables stay in
memory; the least recently used are dropped first and simply read again from disk when needed."""
import json
import os
import pickle
import shutil
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = Path(os.environ.get('P1_CACHE_DIR') or ROOT / 'cache')
FORMAT = 'idx3'
CACHE_MB = float(os.environ.get('P1_CACHE_MB') or 200)
OPT_FILE = ROOT / 'phase2' / 'optimizer.py'          # Phase 2 history (base) is worked out by optimizer.baseline()
# columns that screens filter, look up or join on: each gets a SQLite index wherever it appears
INDEX_COLS = ('po_no', 'Production Order No', 'material', 'in_materials', 'item_name', 'inferred_layer', 'layer_label',
              'job_no', 'batch_no', 'Batch No', 'fg_code_po', 'W', 'conv_po', 'certainty', 'po_month', 'width', 'bkey')


def index_cols():
    """The columns above plus the extra ones an admin chose on the Data index page."""
    from . import settings
    return tuple(dict.fromkeys(INDEX_COLS + tuple(settings.get('extra_index_cols') or ())))


def sqlname(name):
    """Table name in index.sqlite of a store table: 'raw' -> raw, 'R/fgi' -> fgi, 'T/bat' -> T__bat."""
    return name if name == 'raw' else (name[2:] if name.startswith('R/') else name.replace('/', '__'))


def store_dir(md5, code):
    return CACHE_DIR / f'p1_{md5[:12]}_{code[:8]}_{FORMAT}'


def _fname(name):
    return name.replace('/', '__') + '.pkl'


def _qi(c):
    return '"' + str(c).replace('"', '""') + '"'


def _md5_file(p):
    import hashlib
    try:
        return hashlib.md5(Path(p).read_bytes()).hexdigest()
    except OSError:
        return ''


# ---------------------------------------------------------------- writing (build process only)
def _sql_frame(df):
    """A copy SQLite can store: dates as ISO text (sorts correctly), anything that is not a plain number as text."""
    d = pd.DataFrame(index=df.index)
    for c in df.columns:
        s = df[c]
        if pd.api.types.is_datetime64_any_dtype(s):
            d[c] = s.dt.strftime('%Y-%m-%dT%H:%M:%S').where(s.notna(), None)
        elif pd.api.types.is_bool_dtype(s) or pd.api.types.is_numeric_dtype(s):
            d[c] = s
        else:
            d[c] = s.astype(object).where(s.isna(), s.astype(str)).where(s.notna(), None)
    return d


def write(out, raw, T, R, base, meta, fps=None):
    """Write the store for one analysed file. Built in a side folder and renamed at the end, so a store is never
    half-written; the manifest is the last file written. fps = {table: [row fingerprint]} (see server/edits.py), kept
    in the index as _fp so a row on screen can be changed by an admin."""
    out = Path(out)
    tmp = out.with_name(out.name + '.building')
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    tables, objects = {}, {}

    def put(name, df):
        with open(tmp / _fname(name), 'wb') as f:
            pickle.dump(df, f, protocol=pickle.HIGHEST_PROTOCOL)
        tables[name] = {'rows': int(len(df)), 'cols': [str(c) for c in df.columns],
                        'mb': round(float(df.memory_usage(deep=True).sum()) / 1e6, 2),
                        'dt': [str(c) for c in df.columns if pd.api.types.is_datetime64_any_dtype(df[c])],
                        'bool': [str(c) for c in df.columns if pd.api.types.is_bool_dtype(df[c])],
                        'num': [str(c) for c in df.columns if pd.api.types.is_numeric_dtype(df[c])
                                and not pd.api.types.is_bool_dtype(df[c])]}

    put('raw', raw)
    for prefix, d in (('T', T), ('R', R)):
        for k, v in d.items():
            if isinstance(v, pd.DataFrame):
                put(f'{prefix}/{k}', v)
            else:
                objects[f'{prefix}/{k}'] = v
    objects['base'] = base
    with open(tmp / 'objects.pkl', 'wb') as f:
        pickle.dump(objects, f, protocol=pickle.HIGHEST_PROTOCOL)

    sql = []
    con = sqlite3.connect(tmp / 'index.sqlite')
    # built in a side folder and renamed when complete, so no journal / disk sync is needed while writing (much faster)
    con.execute('PRAGMA journal_mode=OFF')
    con.execute('PRAGMA synchronous=OFF')
    try:
        ixc = index_cols()
        for k, v in [(k, v) for k, v in R.items()] + [(f'T__{k}', v) for k, v in T.items()] + [('raw', raw)]:
            if not isinstance(v, pd.DataFrame) or not len(v.columns) or v.columns.duplicated().any():
                continue
            try:
                _sql_frame(v).to_sql(k, con, index=False, chunksize=2000)
                for c in ixc:
                    if c in v.columns:
                        con.execute(f'CREATE INDEX {_qi("ix_" + k + "_" + c)} ON {_qi(k)} ({_qi(c)})')
                sql.append(k)
            except Exception:           # a table SQLite cannot hold is still served from its own file
                con.execute(f'DROP TABLE IF EXISTS {_qi(k)}')
        # row fingerprints: rid = the row's position + 1 (= its rowid in its own SQLite table)
        con.execute('CREATE TABLE _fp (tbl TEXT, rid INTEGER, fp TEXT)')
        for name, f in (fps or {}).items():
            con.executemany('INSERT INTO _fp VALUES (?, ?, ?)', ((name, i + 1, x) for i, x in enumerate(f)))
        con.execute('CREATE INDEX ix__fp_rid ON _fp (tbl, rid)')
        con.execute('CREATE INDEX ix__fp_fp ON _fp (tbl, fp)')
        con.commit()
    finally:
        con.close()
    man = {'format': FORMAT, **meta, 'built_at': time.time(), 'tables': tables, 'objects': sorted(objects), 'sql': sql,
           'base_code': _md5_file(OPT_FILE)}
    (tmp / 'manifest.json').write_text(json.dumps(man, default=str), encoding='utf-8')
    if out.exists():
        shutil.rmtree(out, ignore_errors=True)
    os.replace(tmp, out)
    return man


def cleanup(keep):
    """Remove every older store (and the old single-file caches) except `keep`. Files still open elsewhere are skipped."""
    keep = Path(keep).name if keep else None
    for p in CACHE_DIR.glob('p1_*'):
        if p.name == keep or p.name.endswith('.building'):
            continue
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            try:
                p.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------- reading (the app)
class Store:
    """One analysed file on disk. frame(name) loads one table when first asked for; sql page() reads only some rows."""

    def __init__(self, path, budget_mb=CACHE_MB):
        self.path = Path(path)
        self.man = json.loads((self.path / 'manifest.json').read_text(encoding='utf-8'))
        self.budget = float(budget_mb)
        self._lru = OrderedDict()
        self._lock = threading.RLock()
        self._objs = None
        self._base = None
        self._base_key = None
        self.loads = self.hits = 0

    @property
    def rows(self):
        return int(self.man.get('rows') or 0)

    # ---- whole tables, least recently used dropped first
    def frame(self, name):
        with self._lock:
            if name in self._lru:
                self._lru.move_to_end(name)
                self.hits += 1
                return self._lru[name]
            if name not in self.man['tables']:
                raise KeyError(name)
            with open(self.path / _fname(name), 'rb') as f:
                df = pickle.load(f)
            self.loads += 1
            self._lru[name] = df
            while len(self._lru) > 1 and self.loaded_mb() > self.budget:
                self._lru.popitem(last=False)
            return df

    def release(self, name):
        with self._lock:
            self._lru.pop(name, None)

    def drop(self):
        with self._lock:
            self._lru.clear()

    def loaded_mb(self):
        return sum(self.man['tables'][n]['mb'] for n in self._lru)

    def obj(self, name):
        with self._lock:
            if self._objs is None:
                with open(self.path / 'objects.pkl', 'rb') as f:
                    self._objs = pickle.load(f)
            return self._objs[name]

    def base(self, T, R):
        """Phase 2 history. Worked out when the store was built; worked out again here (once) only when the Phase 2
        code changed since then, and kept next to the store."""
        st = OPT_FILE.stat() if OPT_FILE.exists() else None
        key = (st.st_mtime, st.st_size) if st else None
        with self._lock:
            if self._base is not None and self._base_key == key:
                return self._base
            h = _md5_file(OPT_FILE)
            f = self.path / f'base_{h[:10]}.pkl'
            if h and h == self.man.get('base_code'):
                b = self.obj('base')
            elif f.exists():
                with open(f, 'rb') as fh:
                    b = pickle.load(fh)
            else:
                from phase2 import optimizer as O
                b = O.baseline(T, R)
                try:
                    with open(f, 'wb') as fh:
                        pickle.dump(b, fh, protocol=pickle.HIGHEST_PROTOCOL)
                except OSError:
                    pass
            self._base, self._base_key = b, key
            return b

    def overview(self):
        """What is in the store, table by table, for the Data index page: size, whether it is in the index, which columns
        have an index (read from SQLite itself), and whether it is in memory right now."""
        with self._lock:
            loaded = set(self._lru)
        idx, in_sql = {}, set(self.man.get('sql', []))
        try:
            con = sqlite3.connect(f'file:{(self.path / "index.sqlite").as_posix()}?mode=ro', uri=True, check_same_thread=False)
            try:
                for tbl, name, sql in con.execute("SELECT tbl_name, name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"):
                    col = sql.rsplit('(', 1)[-1].rstrip(') ').strip('"')
                    idx.setdefault(tbl, []).append(col)
            finally:
                con.close()
        except sqlite3.Error:
            pass
        rows = []
        for name, t in self.man['tables'].items():
            kind, short = ('Excel rows', 'raw') if name == 'raw' else (('Result', name[2:]) if name.startswith('R/') else ('Lineage', name[2:]))
            sql_name = sqlname(name)
            rows.append({'key': name, 'name': short, 'kind': kind, 'rows': t['rows'], 'columns': len(t['cols']), 'mb': t['mb'],
                         'indexed': bool(sql_name and sql_name in in_sql), 'index_columns': sorted(idx.get(sql_name, [])),
                         'in_memory': name in loaded})
        disk = sum(f.stat().st_size for f in self.path.iterdir() if f.is_file()) / 1e6
        return {'tables': rows, 'file': self.man.get('file'), 'file_rows': self.man.get('rows'), 'built_at': self.man.get('built_at'),
                'disk_mb': round(disk, 1), 'folder': self.path.name, 'build_s': self.man.get('build_s'), **self.stats()}

    # ---- any table, every column, for the Data index browser and admin changes
    def _con(self):
        return sqlite3.connect(f'file:{(self.path / "index.sqlite").as_posix()}?mode=ro', uri=True, check_same_thread=False)

    def _has_fp(self, con):
        return con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '_fp'").fetchone() is not None

    def browse(self, name, q='', col=None, sort=None, desc=False, offset=0, limit=50):
        """(rows with _rowid and _fp, total matching) of any table in the store, all its columns. q is searched in `col`
        (or every column); sort / desc on any column. Read from the index; a table not in it is read whole."""
        info = self.man['tables'][name]
        cols = info['cols']
        q = (q or '').strip().lower()
        if self.has_sql(sqlname(name)):
            t = _qi(sqlname(name))
            w, p = [], []
            if q:
                use = [col] if col in cols else cols
                hay = " || ' ' || ".join(f"lower(coalesce(CAST(t.{_qi(c)} AS TEXT), ''))" for c in use)
                w.append(f"({hay}) LIKE ? ESCAPE '\\'")
                p.append('%' + q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%')
            where = (' WHERE ' + ' AND '.join(w)) if w else ''
            order = f' ORDER BY (t.{_qi(sort)} IS NULL), t.{_qi(sort)} {"DESC" if desc else "ASC"}, t.rowid' if sort in cols else ' ORDER BY t.rowid'
            con = self._con()
            try:
                fpj = (', f.fp AS _fp', ' LEFT JOIN _fp f ON f.tbl = ? AND f.rid = t.rowid') if self._has_fp(con) else (', NULL AS _fp', '')
                total = con.execute(f'SELECT COUNT(*) FROM {t} t{where}', p).fetchone()[0]
                sel = ', '.join(f't.{_qi(c)}' for c in cols)
                d = pd.read_sql_query(f'SELECT t.rowid AS _rowid{fpj[0]}, {sel} FROM {t} t{fpj[1]}{where}{order} '
                                      f'LIMIT {int(limit)} OFFSET {int(offset)}', con,
                                      params=([name] if fpj[1] else []) + p)
            finally:
                con.close()
            return d, int(total)
        d = self.frame(name).copy()
        d.insert(0, '_rowid', np.arange(1, len(d) + 1))
        d.insert(1, '_fp', self.fps(name, d['_rowid'].tolist()))
        if q:
            sub = (d[[col]] if col in d.columns else d[cols]).astype(object)
            hay = sub.where(sub.notna(), '').astype(str).agg(' '.join, axis=1).str.lower()
            d = d[hay.str.contains(q, regex=False)]
        if sort in cols:
            d = d.sort_values(sort, ascending=not desc, na_position='last', kind='stable')
        return d.iloc[offset:offset + limit], len(d)

    def fps(self, name, rids):
        """Fingerprints of rows (by _rowid) of one table."""
        con = self._con()
        try:
            if not self._has_fp(con) or not rids:
                return [None] * len(rids)
            got = {}
            for i in range(0, len(rids), 500):
                part = rids[i:i + 500]
                got.update(con.execute(f'SELECT rid, fp FROM _fp WHERE tbl = ? AND rid IN ({", ".join("?" * len(part))})',
                                       [name, *part]).fetchall())
        finally:
            con.close()
        return [got.get(r) for r in rids]

    def row(self, name, rid):
        """One row of a table by its _rowid: ({column: value as stored}, fingerprint)."""
        d = self._row_frame(name, rid)
        if not len(d):
            raise KeyError(rid)
        r = d.iloc[0]
        return {c: r[c] for c in self.man['tables'][name]['cols']}, self.fps(name, [int(rid)])[0]

    def _row_frame(self, name, rid):
        cols = self.man['tables'][name]['cols']
        if self.has_sql(sqlname(name)):
            con = self._con()
            try:
                d = pd.read_sql_query(f'SELECT {", ".join(_qi(c) for c in cols)} FROM {_qi(sqlname(name))} WHERE rowid = ?',
                                      con, params=[int(rid)])
            finally:
                con.close()
            return d
        return self.frame(name).iloc[int(rid) - 1:int(rid)]

    def stats(self):
        with self._lock:
            loaded = {n: self.man['tables'][n]['mb'] for n in self._lru}
        total = sum(t['mb'] for t in self.man['tables'].values())
        return {'loaded_mb': round(sum(loaded.values()), 1), 'budget_mb': self.budget, 'all_mb': round(total, 1),
                'tables_loaded': len(loaded), 'tables_all': len(self.man['tables']), 'loaded': loaded,
                'loads': self.loads, 'hits': self.hits, 'indexed_tables': len(self.man.get('sql', []))}

    # ---- page-wise reads straight from the index
    def has_sql(self, table):
        return table in set(self.man.get('sql', []))

    def columns(self, table):
        return self.man['tables'].get(f'R/{table}', {}).get('cols', [])

    def select(self, name, isin=None, rowid=False, like=None):
        """Only the rows of table `name` ('R/fgi', 'T/bat') whose column values are in isin {column: [values]}, with the
        column types restored, in the table's own order. rowid=True adds '_rowid' (the row's position in the table) so
        several selections can be combined back in order. like={column: text} = rows whose column contains the text
        (a superset to filter exactly afterwards). Read from the index; a table not in the index is read whole."""
        isin, like = isin or {}, like or {}
        table = name[2:] if name.startswith('R/') else name.replace('/', '__')
        info = self.man['tables'][name]
        if not self.has_sql(table):
            d = self.frame(name)
            m = pd.Series(False, index=d.index)
            for c, vals in isin.items():
                m |= d[c].isin(list(vals))
            for c, txt in like.items():
                m |= d[c].astype(str).str.contains(str(txt), regex=False)
            out = d[m].copy()
            if rowid:
                out['_rowid'] = np.flatnonzero(m.values) + 1
            return out
        w, p = [], []
        for c, vals in isin.items():
            vals = list(dict.fromkeys(v for v in vals if v is not None and v == v))
            if vals:
                w.append(f'{_qi(c)} IN ({", ".join("?" * len(vals))})')
                p += vals
        for c, txt in like.items():
            w.append(f"instr(CAST({_qi(c)} AS TEXT), ?) > 0")
            p.append(str(txt))
        if not w:
            return pd.DataFrame(columns=info['cols'] + (['_rowid'] if rowid else []))
        con = sqlite3.connect(f'file:{(self.path / "index.sqlite").as_posix()}?mode=ro', uri=True, check_same_thread=False)
        try:
            sel = ', '.join(_qi(c) for c in info['cols']) + (', rowid AS _rowid' if rowid else '')
            d = pd.read_sql_query(f'SELECT {sel} FROM {_qi(table)} WHERE {" OR ".join(w)} ORDER BY rowid', con, params=p)
        finally:
            con.close()
        for c in info.get('dt', []):
            d[c] = pd.to_datetime(d[c], errors='coerce')
        for c in info.get('bool', []):
            d[c] = d[c].fillna(0).astype(bool)
        return d

    def page(self, table, cols, eq=None, q='', search=(), sort=None, desc=False, default_sort=None, offset=0, limit=None):
        """Rows `offset`..`offset+limit` of a result table (all rows when limit is None) and the number of rows that match.
        eq = {column: value} filters; q = text searched in the `search` columns; sort / desc as on the screen."""
        w, p = [], []
        for c, v in (eq or {}).items():
            w.append(f'{_qi(c)} = ?')
            p.append(v)
        q = (q or '').strip().lower()
        if q and search:
            hay = " || ' ' || ".join(f"lower(coalesce(CAST({_qi(c)} AS TEXT), ''))" for c in search)
            w.append(f"({hay}) LIKE ? ESCAPE '\\'")
            p.append('%' + q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%')
        where = (' WHERE ' + ' AND '.join(w)) if w else ''
        order = []
        for c, dsc in ([(sort, desc)] if sort else []) + ([default_sort] if default_sort else []):
            order.append(f'({_qi(c)} IS NULL), {_qi(c)} {"DESC" if dsc else "ASC"}')     # empty values last, like the screens
        order = ' ORDER BY ' + ', '.join(order + ['rowid'])
        lim = f' LIMIT {int(limit)} OFFSET {int(offset)}' if limit is not None else ''
        sel = ', '.join(_qi(c) for c in cols)
        con = sqlite3.connect(f'file:{(self.path / "index.sqlite").as_posix()}?mode=ro', uri=True, check_same_thread=False)
        try:
            total = con.execute(f'SELECT COUNT(*) FROM {_qi(table)}{where}', p).fetchone()[0]
            df = pd.read_sql_query(f'SELECT {sel} FROM {_qi(table)}{where}{order}{lim}', con, params=p)
        finally:
            con.close()
        return df, int(total)


class Frames(Mapping):
    """R or T of one store, as a dict. A table is read from disk the first time it is used."""

    def __init__(self, store, prefix):
        self._s, self._p = store, prefix
        names = list(store.man['tables']) + list(store.man['objects'])
        self._keys = [n.split('/', 1)[1] for n in names if n.startswith(prefix + '/')]

    def __getitem__(self, k):
        n = f'{self._p}/{k}'
        if n in self._s.man['tables']:
            return self._s.frame(n)
        if n in self._s.man['objects']:
            return self._s.obj(n)
        raise KeyError(k)

    def __contains__(self, k):
        n = f'{self._p}/{k}'
        return n in self._s.man['tables'] or n in self._s.man['objects']

    def __iter__(self):
        return iter(self._keys)

    def __len__(self):
        return len(self._keys)


class RawRef:
    """Stands for the Excel rows without reading them. len() is free; any other use reads them from the store."""

    def __init__(self, store):
        self._s = store

    def frame(self):
        return self._s.frame('raw')

    def __len__(self):
        return int(self._s.man['tables']['raw']['rows'])

    def __bool__(self):
        return True

    def __getattr__(self, a):
        return getattr(self.frame(), a)

    def __getitem__(self, k):
        return self.frame()[k]

    def __iter__(self):
        return iter(self.frame())


class Sql:
    """A table screen backed by the index: result table `table`, equality filters, and the default order."""

    def __init__(self, table, eq=None, default_sort=None):
        self.table, self.eq, self.default_sort = table, {k: v for k, v in (eq or {}).items()}, default_sort

    def frame(self, store):
        """The same rows as a DataFrame (when the table is not in the index)."""
        d = store.frame(f'R/{self.table}')
        for c, v in self.eq.items():
            d = d[d[c] == v]
        if self.default_sort:
            d = d.sort_values(self.default_sort[0], ascending=not self.default_sort[1], na_position='last', kind='stable')
        return d
