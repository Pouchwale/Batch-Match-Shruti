"""Index settings that an admin can change from the Data index page. They override the matching .env values and are
kept in phase2_data/index_settings.json (local, never committed). Small and dependency-free: the build process
(server/build_store.py) reads it too."""
import hashlib
import json
import os
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = Path(os.environ.get('P1_STATE_DIR') or ROOT / 'phase2_data')     # admin changes + settings live here
FILE = STATE_DIR / 'index_settings.json'
_LOCK = threading.Lock()

# what can be changed, with the .env value it overrides and the allowed range
FIELDS = {
    'memory_mb': {'env': 'P1_CACHE_MB', 'default': 200.0, 'min': 20, 'max': 8000,
                  'label': 'Memory limit (MB)', 'help': 'Most data kept in memory at once; least recently used tables leave first.'},
    'refresh_hours': {'env': 'P1_REFRESH_HOURS', 'default': 24.0, 'min': 0, 'max': 720,
                      'label': 'Refresh from SAP every (hours)', 'help': '0 = never refresh automatically.'},
    'watch_seconds': {'env': 'P1_WATCH_SECONDS', 'default': 60.0, 'min': 10, 'max': 3600,
                      'label': 'Check the file for changes every (seconds)', 'help': 'A changed file is analysed and indexed again.'},
    'source_file': {'env': 'P1_SOURCE_FILE', 'default': 'Decal-Match.xlsm',
                    'label': 'Source Excel file', 'help': 'Path relative to the project folder, or absolute.'},
    'extra_index_cols': {'env': None, 'default': [],
                         'label': 'Extra indexed columns', 'help': 'Columns to index as well, so searching and sorting on them is fast.'},
}


def _read():
    try:
        d = json.loads(FILE.read_text(encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def get(key):
    """The current value: saved setting, else the .env value, else the default."""
    d = _read()
    if key in d and d[key] not in (None, ''):
        return d[key]
    f = FIELDS.get(key, {})
    env = os.environ.get(f['env']) if f.get('env') else None
    if env not in (None, ''):
        return type(f['default'])(env) if isinstance(f['default'], float) else env
    return f.get('default')


def source_path():
    p = Path(str(get('source_file')))
    return p if p.is_absolute() else ROOT / p


def all_values():
    d = _read()
    return {k: {'value': get(k), 'saved': k in d, **{a: b for a, b in f.items() if a != 'env'}, 'env': f.get('env')}
            for k, f in FIELDS.items()} | {'_meta': {'rebuild_nonce': d.get('rebuild_nonce', 0), 'changed_at': d.get('changed_at'),
                                                     'changed_by': d.get('changed_by')}}


def validate(key, v):
    f = FIELDS.get(key)
    if f is None:
        raise ValueError(f'Unknown setting {key}')
    if v is None or v == '':
        return None                                   # back to the .env value / default
    if isinstance(f['default'], float):
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ValueError(f'{f["label"]}: enter a number')
        if not f['min'] <= v <= f['max']:
            raise ValueError(f'{f["label"]}: must be between {f["min"]:g} and {f["max"]:g}')
        return v
    if key == 'extra_index_cols':
        if isinstance(v, str):
            v = [x for x in v.split(',')]
        v = list(dict.fromkeys(str(x).strip() for x in v if str(x).strip()))
        return v
    if key == 'source_file':
        p = Path(str(v).strip().strip('"'))
        full = p if p.is_absolute() else ROOT / p
        if not full.exists():
            raise ValueError(f'Source Excel file: {full} does not exist')
        if not full.suffix.lower().startswith('.xls'):
            raise ValueError('Source Excel file: must be an Excel file (.xlsx / .xlsm / .xls)')
        return str(p)
    return v


def save(changes, by=''):
    """Validate and save {key: value}; '' or None = use the .env value again. Returns the keys that changed."""
    clean = {k: validate(k, v) for k, v in changes.items()}
    with _LOCK:
        d = _read()
        changed = [k for k, v in clean.items() if d.get(k) != v]
        for k, v in clean.items():
            if v is None:
                d.pop(k, None)
            else:
                d[k] = v
        d.update(changed_at=time.time(), changed_by=by or 'admin')
        _write(d)
    return changed


def bump_rebuild(by=''):
    """Make the next load build the index again from the Excel file."""
    with _LOCK:
        d = _read()
        d['rebuild_nonce'] = int(d.get('rebuild_nonce', 0)) + 1
        d.update(changed_at=time.time(), changed_by=by or 'admin')
        _write(d)


def _write(d):
    FILE.parent.mkdir(exist_ok=True)
    tmp = FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(d, indent=1, default=str), encoding='utf-8')
    os.replace(tmp, FILE)


def index_signature():
    """Changes when something that is baked into the index changes (extra columns, a forced rebuild)."""
    d = _read()
    return hashlib.md5(json.dumps([sorted(get('extra_index_cols') or []), d.get('rebuild_nonce', 0)]).encode()).hexdigest()
