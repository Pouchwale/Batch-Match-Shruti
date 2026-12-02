"""Users, logins and access.

The SUPER ADMIN is set in .env (SUPERADMIN_USER, default "superadmin", and SUPERADMIN_PASSWORD; ADMIN_PASSWORD also
works). It always exists, can do everything, and is the only one who can create, change or remove users. It cannot be
locked out from the app: to change its password, change .env and restart.

Every other user is created by the super admin on the Users page and gets:
  modules  the pages they can open (and the data behind them),
  actions  what they may change (plan stock, approve plans, change data rows, index settings).

Logins are switched OFF until a super admin password is set: then the app works as before (everyone can view; changing
data rows, index settings and users stays off). Once it is set, every /api call needs a login.

Stored in phase2_data (local, never committed): users.json (passwords only as salted PBKDF2 hashes), sessions.json
(only a hash of each login token), users_log.jsonl (who created / changed / removed which user, and logins)."""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

from . import settings

USERS = settings.STATE_DIR / 'users.json'
SESSIONS = settings.STATE_DIR / 'sessions.json'
LOG = settings.STATE_DIR / 'users_log.jsonl'
_LOCK = threading.RLock()
ITER = 240_000
SESSION_HOURS = float(os.environ.get('AUTH_SESSION_HOURS') or 12)
MAX_FAILS, LOCK_S = 5, 300

# what a user can be given (ids of modules = the page ids of the web app)
MODULES = [
    ('overview', 'Home', 'How much film we lose'),
    ('slitting', 'Cutting waste', 'Unusable rolls under 200 mm'),
    ('layer', 'Rolls too wide', 'Rolls issued wider than needed, PO and jumbo detail'),
    ('ideal', 'Best roll sizes', 'Widths that waste the least'),
    ('stock', 'Plan stock for jobs', 'Open jobs, stock plan, what to buy, structures (view)'),
    ('report', 'Download Excel', 'The full Excel report'),
    ('index', 'Data index', 'See the indexed data, every table and row (view)'),
]
ACTIONS = [
    ('stock_plan', 'Make stock plans', 'Sync, make the plan, change material rules, save a plan', 'stock'),
    ('stock_approve', 'Approve plans', 'Approve or reject a saved stock plan', 'stock'),
    ('data_edit', 'Change data', 'Change, add and delete rows, apply changes (re-analyse)', 'index'),
    ('index_settings', 'Index settings', 'Memory, refresh times, source file, rebuild, re-read file, refresh from SAP', 'index'),
]
MOD_IDS = [m[0] for m in MODULES]
ACT_IDS = [a[0] for a in ACTIONS]
_fails = {}


# ---------------------------------------------------------------- super admin (from .env)
def super_user():
    return (os.environ.get('SUPERADMIN_USER') or 'superadmin').strip().lower()


def _super_pw():
    return os.environ.get('SUPERADMIN_PASSWORD') or os.environ.get('ADMIN_PASSWORD') or ''


def enabled():
    return bool(_super_pw())


# ---------------------------------------------------------------- files
def _read(p, default):
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def _write(p, d):
    p.parent.mkdir(exist_ok=True)
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(d, indent=1), encoding='utf-8')
    os.replace(tmp, p)


def _log(action, who, **kw):
    try:
        LOG.parent.mkdir(exist_ok=True)
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'at': time.time(), 'action': action, 'by': who, **kw}) + '\n')
    except OSError:
        pass


_ucache = {'mt': None, 'd': {}}


def _users():
    try:
        mt = USERS.stat().st_mtime_ns
    except OSError:
        return {}
    if _ucache['mt'] != mt:
        _ucache.update(mt=mt, d=_read(USERS, {}))
    return _ucache['d']


# ---------------------------------------------------------------- passwords
def _hash(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac('sha256', pw.encode(), bytes.fromhex(salt), ITER).hex()
    return f'pbkdf2${ITER}${salt}${h}'


def _check(pw, stored):
    try:
        _, it, salt, h = stored.split('$')
        got = hashlib.pbkdf2_hmac('sha256', pw.encode(), bytes.fromhex(salt), int(it)).hex()
        return hmac.compare_digest(got, h)
    except (ValueError, AttributeError):
        return False


def _valid_pw(pw):
    if not isinstance(pw, str) or len(pw) < 8:
        raise ValueError('The password must have at least 8 characters.')
    return pw


# ---------------------------------------------------------------- who is this
def profile(username):
    """{username, name, super, modules, actions} of an active user, or None."""
    if not username:
        return None
    if username == super_user() and enabled():
        return {'username': username, 'name': 'Super admin', 'super': True, 'modules': MOD_IDS + ['users'], 'actions': ACT_IDS}
    u = _users().get(username)
    if not u or not u.get('active', True):
        return None
    mods = [m for m in u.get('modules', []) if m in MOD_IDS]
    acts = [a for a in u.get('actions', []) if a in ACT_IDS and dict((x[0], x[3]) for x in ACTIONS)[a] in mods]
    return {'username': username, 'name': u.get('name') or username, 'super': False, 'modules': mods, 'actions': acts}


def can(p, perm):
    """perm: a module id, an action id, 'users' (super admin only) or 'super'."""
    if p is None:
        return False
    if p['super']:
        return True
    return perm in p['modules'] or perm in p['actions']


# ---------------------------------------------------------------- logins
def _sessions():
    s = _read(SESSIONS, {})
    now = time.time()
    return {k: v for k, v in s.items() if v.get('exp', 0) > now}


def login(username, pw):
    """(token, profile). Raises ValueError with a message to show."""
    username = (username or '').strip().lower()
    with _LOCK:
        f = _fails.get(username)
        if f and f[0] >= MAX_FAILS and time.time() - f[1] < LOCK_S:
            raise ValueError(f'Too many wrong passwords. Try again in {int((LOCK_S - (time.time() - f[1])) / 60) + 1} minutes.')
        ok = False
        if username == super_user() and enabled():
            ok = hmac.compare_digest(pw.encode(), _super_pw().encode())
        else:
            u = _users().get(username)
            ok = bool(u and u.get('active', True) and _check(pw, u.get('pw', '')))
        if not ok:
            n = (f[0] if f and time.time() - f[1] < LOCK_S else 0) + 1
            _fails[username] = (n, time.time())
            _log('login-failed', username)
            raise ValueError('Wrong user name or password.')
        _fails.pop(username, None)
        tok = secrets.token_urlsafe(32)
        s = _sessions()
        s[hashlib.sha256(tok.encode()).hexdigest()] = {'user': username, 'exp': time.time() + SESSION_HOURS * 3600, 'at': time.time()}
        _write(SESSIONS, s)
        _log('login', username)
        return tok, profile(username)


_scache = {'mt': None, 'd': {}}


def user_of(token):
    """The profile of a login token, or None (unknown, expired, user removed or switched off)."""
    if not token:
        return None
    try:
        mt = SESSIONS.stat().st_mtime_ns
    except OSError:
        return None
    if _scache['mt'] != mt:
        _scache.update(mt=mt, d=_read(SESSIONS, {}))
    s = _scache['d'].get(hashlib.sha256(token.encode()).hexdigest())
    if not s or s.get('exp', 0) < time.time():
        return None
    return profile(s['user'])


def logout(token):
    with _LOCK:
        s = _sessions()
        s.pop(hashlib.sha256((token or '').encode()).hexdigest(), None)
        _write(SESSIONS, s)


def _end_sessions(username):
    with _LOCK:
        s = {k: v for k, v in _sessions().items() if v['user'] != username}
        _write(SESSIONS, s)


# ---------------------------------------------------------------- managing users (super admin)
def list_users():
    out = [{'username': super_user(), 'name': 'Super admin', 'super': True, 'active': True, 'modules': MOD_IDS, 'actions': ACT_IDS}]
    for k, u in sorted(_users().items()):
        out.append({'username': k, 'name': u.get('name') or k, 'super': False, 'active': u.get('active', True),
                    'modules': u.get('modules', []), 'actions': u.get('actions', []), 'created_at': u.get('created_at'),
                    'created_by': u.get('created_by'), 'updated_at': u.get('updated_at'), 'updated_by': u.get('updated_by'),
                    'last_login': None})
    last = {}
    try:
        with open(LOG, encoding='utf-8') as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get('action') == 'login':
                    last[e['by']] = e['at']
    except OSError:
        pass
    for u in out:
        u['last_login'] = last.get(u['username'])
    return out


def _clean_access(modules, actions):
    mods = [m for m in dict.fromkeys(modules or []) if m in MOD_IDS]
    need = dict((a[0], a[3]) for a in ACTIONS)
    acts = [a for a in dict.fromkeys(actions or []) if a in ACT_IDS]
    for a in acts:                   # an action needs its page
        if need[a] not in mods:
            mods.append(need[a])
    return [m for m in MOD_IDS if m in mods], [a for a in ACT_IDS if a in acts]


def create(username, name, pw, modules, actions, by):
    username = (username or '').strip().lower()
    if not re.fullmatch(r'[a-z0-9._-]{3,32}', username):
        raise ValueError('User name: 3 to 32 letters, digits, dots, dashes or underscores (no spaces).')
    with _LOCK:
        d = dict(_read(USERS, {}))
        if username == super_user() or username in d:
            raise ValueError(f'The user name "{username}" is already taken.')
        mods, acts = _clean_access(modules, actions)
        if not mods:
            raise ValueError('Give the user at least one page.')
        d[username] = {'name': (name or '').strip()[:60] or username, 'pw': _hash(_valid_pw(pw)), 'modules': mods,
                       'actions': acts, 'active': True, 'created_at': time.time(), 'created_by': by}
        _write(USERS, d)
    _log('user-created', by, user=username, modules=mods, actions=acts)


def update(username, by, name=None, modules=None, actions=None, active=None, pw=None):
    with _LOCK:
        d = dict(_read(USERS, {}))
        u = d.get(username)
        if u is None:
            raise KeyError(username)
        if name is not None:
            u['name'] = name.strip()[:60] or username
        if modules is not None or actions is not None:
            mods, acts = _clean_access(modules if modules is not None else u['modules'], actions if actions is not None else u['actions'])
            if not mods:
                raise ValueError('Give the user at least one page (or switch the user off).')
            u['modules'], u['actions'] = mods, acts
        if pw:
            u['pw'] = _hash(_valid_pw(pw))
        if active is not None:
            u['active'] = bool(active)
        u.update(updated_at=time.time(), updated_by=by)
        _write(USERS, d)
    if pw or active is False:
        _end_sessions(username)          # a new password or a switched-off user: logged out everywhere
    _log('user-changed', by, user=username, **{k: v for k, v in (('name', name), ('modules', u['modules']), ('actions', u['actions']),
                                                                  ('active', active), ('password', 'reset' if pw else None)) if v is not None})


def delete(username, by):
    with _LOCK:
        d = dict(_read(USERS, {}))
        if d.pop(username, None) is None:
            raise KeyError(username)
        _write(USERS, d)
    _end_sessions(username)
    _log('user-removed', by, user=username)


def change_own(username, old, new):
    if username == super_user():
        raise ValueError('The super admin password is set in the .env file (SUPERADMIN_PASSWORD). Change it there and restart the app.')
    with _LOCK:
        d = dict(_read(USERS, {}))
        u = d.get(username)
        if u is None or not _check(old or '', u.get('pw', '')):
            raise ValueError('Your current password is wrong.')
        u['pw'] = _hash(_valid_pw(new))
        u.update(updated_at=time.time(), updated_by=username)
        _write(USERS, d)
    _log('password-changed', username)


def catalogue():
    return {'modules': [{'id': a, 'label': b, 'help': c} for a, b, c in MODULES],
            'actions': [{'id': a, 'label': b, 'help': c, 'needs': d} for a, b, c, d in ACTIONS]}
