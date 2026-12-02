"""Live open jobs and stock from the inventory-data-sync API (advanced-api).

  GET {base}/reports                                   -> reports and columns this key may read
  GET {base}/data?reportId=<id>&limit=200&offset=<n>   -> rows of one report, page by page

The key is read from .env on the server; it is never sent to the browser or written to any log.
A failed or invalid reply raises ApiError — it is never turned into zero stock or zero demand.
"""
import json
from datetime import datetime

import pandas as pd
import requests

from . import config as C
from . import store


class ApiError(Exception):
    pass


def _headers():
    return {'X-API-Key': C.API_KEY, 'Authorization': f'Bearer {C.API_KEY}',
            'X-API-Client-Name': C.API_CLIENT_NAME, 'Accept': 'application/json'}


def _get(endpoint, params=None):
    if not C.api_configured():
        raise ApiError('API not set up: put P2_API_KEY in the .env file.')
    url = C.API_BASE_URL.rstrip('/') + '/' + endpoint.lstrip('/')
    try:
        r = requests.get(url, headers=_headers(), params=params, timeout=C.API_TIMEOUT_S)
    except requests.RequestException as e:
        raise ApiError(f'Could not reach {url}: {type(e).__name__}') from None
    if r.status_code != 200:
        msg = ''
        try:
            j = r.json()
            msg = j.get('error') or j.get('message') or '' if isinstance(j, dict) else ''
        except ValueError:
            pass
        raise ApiError(f'{url} answered HTTP {r.status_code}' + (f': {str(msg)[:200]}' if msg else ''))
    try:
        return r.json()
    except ValueError:
        raise ApiError(f'{url} did not return JSON') from None


def _rows(body):
    """The list of records inside a reply: the reply itself, or the first list under a usual key."""
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for k in ('data', 'rows', 'items', 'records', 'results', 'reports'):
            v = body.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):
                inner = _rows(v)
                if inner is not None:
                    return inner
    return None


def _total(body):
    if isinstance(body, dict):
        for k in ('total', 'totalCount', 'total_count', 'count', 'totalRows'):
            if isinstance(body.get(k), (int, float)):
                return int(body[k])
        for k in ('pagination', 'meta', 'page'):
            if isinstance(body.get(k), dict):
                t = _total(body[k])
                if t is not None:
                    return t
    return None


def reports():
    """Reports (and their columns) this API key is allowed to read."""
    body = _get(C.REPORTS_ENDPOINT)
    rows = _rows(body)
    return pd.DataFrame(rows) if rows is not None else pd.DataFrame([body] if isinstance(body, dict) else [])


PARALLEL_PAGES = 6   # pages asked for at the same time (each page takes ~1 s, mostly waiting on the server)


def report_rows(report_id):
    """All rows of one report. The first page shows the paging step; the rest are fetched PARALLEL_PAGES at a time.
    Any surprise (a page whose nextOffset is not the expected next step, an error) -> fetched again one page at a time,
    so the result is always exactly what page-by-page reading gives. Raises ApiError if a page fails."""
    from concurrent.futures import ThreadPoolExecutor
    body = _get(C.DATA_ENDPOINT, {'reportId': report_id, 'limit': C.PAGE_SIZE, 'offset': 0})
    rows = _rows(body)
    if rows is None:
        raise ApiError(f'Report {report_id}: reply has no list of rows')
    nxt = body.get('nextOffset') if isinstance(body, dict) else None
    if not rows or nxt is None or len(rows) < C.PAGE_SIZE:
        return pd.DataFrame(rows)
    step = int(nxt)
    if step != len(rows):
        return _report_rows_serial(report_id)
    out, offset, pages = [rows], step, 1
    try:
        with ThreadPoolExecutor(PARALLEL_PAGES) as ex:
            while True:
                offs = [offset + i * step for i in range(PARALLEL_PAGES)]
                bodies = list(ex.map(lambda o: _get(C.DATA_ENDPOINT, {'reportId': report_id, 'limit': C.PAGE_SIZE,
                                                                      'offset': o}), offs))
                for o, b in zip(offs, bodies):
                    rows = _rows(b)
                    if rows is None:
                        raise ApiError(f'Report {report_id}: reply has no list of rows')
                    out.append(rows)
                    pages += 1
                    nxt = b.get('nextOffset') if isinstance(b, dict) else None
                    if not rows or nxt is None or len(rows) < C.PAGE_SIZE:
                        return pd.DataFrame([r for p in out for r in p])
                    if int(nxt) != o + step:
                        raise ValueError('paging step changed')
                if pages >= C.MAX_PAGES:
                    raise ApiError(f'Report {report_id}: more than {C.MAX_PAGES} pages — raise P2_MAX_PAGES')
                offset = offs[-1] + step
    except (ApiError, ValueError) as e:
        if isinstance(e, ApiError) and 'more than' in str(e):
            raise
        return _report_rows_serial(report_id)


def _report_rows_serial(report_id):
    """All rows of one report, page by page (limit / offset, following nextOffset). Raises ApiError if any page fails."""
    out, offset = [], 0
    for _ in range(C.MAX_PAGES):
        body = _get(C.DATA_ENDPOINT, {'reportId': report_id, 'limit': C.PAGE_SIZE, 'offset': offset})
        rows = _rows(body)
        if rows is None:
            raise ApiError(f'Report {report_id}: reply has no list of rows')
        out.extend(rows)
        nxt = body.get('nextOffset') if isinstance(body, dict) else None
        if not rows or nxt is None or len(rows) < C.PAGE_SIZE:
            break
        if int(nxt) <= offset:
            raise ApiError(f'Report {report_id}: paging did not move forward at offset {offset}')
        offset = int(nxt)
    else:
        raise ApiError(f'Report {report_id}: more than {C.MAX_PAGES} pages — raise P2_MAX_PAGES')
    return pd.DataFrame(out)


def _field_map():
    """{api_field: phase2_field} from phase2/field_map.json, per dataset ("jobs" / "stock")."""
    if C.FIELD_MAP_FILE.exists():
        return json.loads(C.FIELD_MAP_FILE.read_text(encoding='utf-8'))
    return {'jobs': {}, 'stock': {}}


def fetch_raw(kind):
    rid = {'jobs': C.JOBS_REPORT_ID, 'stock': C.STOCK_REPORT_ID, 'label_sleeve': C.LABEL_SLEEVE_REPORT_ID}[kind]
    if not rid:
        raise ApiError(f'No report set for {kind}: put P2_{"JOBS" if kind == "jobs" else "STOCK"}_REPORT_ID in .env')
    try:
        df = report_rows(rid)
    except ApiError as e:
        store.audit('api_sync_failed', {'dataset': kind, 'report': rid, 'error': str(e)})
        raise
    store.save_sync(kind, len(df))
    store.audit('api_sync_ok', {'dataset': kind, 'report': rid, 'records': len(df),
                                'at': datetime.now().isoformat(timespec='seconds')})
    return df


def fetch(kind):
    """kind = 'jobs' or 'stock'. Returns a DataFrame renamed to Phase 2 field names."""
    return fetch_raw(kind).rename(columns=_field_map().get(kind, {}))
