"""Append-only records in phase2_data/: audit log, API sync status, saved plans, actual-vs-predicted feedback.
Nothing here edits or deletes an earlier record; a plan's approval is a new event, not an overwrite of the prediction."""
import json
import threading
import uuid
from datetime import datetime

from . import config as C

LOCK = threading.RLock()     # several API reports are fetched at once; their records must not overwrite each other


def _dir(*sub):
    p = C.DATA_DIR.joinpath(*sub)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _now():
    return datetime.now().isoformat(timespec='seconds')


def _append(name, rec):
    with LOCK, open(_dir() / name, 'a', encoding='utf-8') as f:
        f.write(json.dumps(rec, default=str) + '\n')


def _read(name):
    p = C.DATA_DIR / name
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip()]


def audit(event, detail=None, user=''):
    _append('audit.jsonl', {'at': _now(), 'event': event, 'user': user, 'detail': detail or {}})


def audit_log():
    return _read('audit.jsonl')


def save_sync(kind, n):
    with LOCK:
        p = _dir() / 'sync.json'
        s = json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}
        s[kind] = {'at': _now(), 'records': n}
        p.write_text(json.dumps(s, indent=1), encoding='utf-8')


def last_sync():
    p = C.DATA_DIR / 'sync.json'
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}


def save_plan(plan, user=''):
    pid = datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:4]
    rec = {'plan_id': pid, 'created_at': _now(), 'created_by': user, 'status': 'Awaiting approval', **plan}
    (_dir('plans') / f'{pid}.json').write_text(json.dumps(rec, indent=1, default=str), encoding='utf-8')
    audit('plan_saved', {'plan_id': pid, 'scenario': plan.get('scenario')}, user)
    return pid


def plan_events():
    return _read('plan_events.jsonl')


def set_plan_status(pid, status, user, note=''):
    """Approval / rejection is recorded as an event; the saved plan file is never edited."""
    _append('plan_events.jsonl', {'at': _now(), 'plan_id': pid, 'status': status, 'user': user, 'note': note})
    audit('plan_' + status.lower().replace(' ', '_'), {'plan_id': pid, 'note': note}, user)


def plans():
    out = []
    ev = plan_events()
    for p in sorted(_dir('plans').glob('*.json'), reverse=True):
        rec = json.loads(p.read_text(encoding='utf-8'))
        e = [x for x in ev if x['plan_id'] == rec['plan_id']]
        if e:
            rec['status'], rec['status_by'], rec['status_at'] = e[-1]['status'], e[-1]['user'], e[-1]['at']
        out.append(rec)
    return out


def save_feedback(rec):
    _append('feedback.jsonl', {'at': _now(), **rec})
    audit('feedback_recorded', {'plan_id': rec.get('plan_id')})


def feedback():
    return _read('feedback.jsonl')
