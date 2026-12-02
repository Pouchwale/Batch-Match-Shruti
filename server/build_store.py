"""Heavy jobs that run in their OWN process, so the big Excel read never stays in the app's memory (the memory is
given back when the process ends). Each prints one JSON line as its last output.

  python -m server.build_store p1 <source file> <store folder> <file md5>   read + analyse the ERP file, write the store
  python -m server.build_store sap                                         read the SAP file, write its cache
  python -m server.build_store report <store folder> <out.xlsx> <name>      write the Excel report from the store"""
import json
import sys
import traceback
from pathlib import Path


def _out(d):
    print(json.dumps(d, default=str), flush=True)


def p1(src, out, md5):
    from phase2 import optimizer as O
    from wastage import engine
    from server import core, datastore
    from concurrent.futures import ThreadPoolExecutor
    import pandas as pd
    src = Path(src)
    with ThreadPoolExecutor(1) as ex:
        stock = ex.submit(core._live_stock)          # the stock API call (network) runs while the file is read
        raw = engine.load_excel(src.read_bytes())
        raw = engine.fill_current_stock(raw, stock.result())
    miss = engine.missing_columns(raw)
    if miss:
        _out({'ok': False, 'error': 'The file is missing columns the analysis needs: ' + ', '.join(miss)})
        return 3
    # admin changes (server/edits.py): Excel rows first, so the analysis and every suggestion follow them
    from server import edits as E
    import time
    t0 = time.time()
    lst, report, fps = E.load(), {}, {}
    raw, fps['raw'] = E.apply(raw, 'raw', lst, report)
    T, R = engine.run(raw)
    T, R = dict(T), dict(R)
    for prefix, d in (('T', T), ('R', R)):          # then the direct changes to lineage / result tables
        for k, v in list(d.items()):
            if isinstance(v, pd.DataFrame):
                d[k], fps[f'{prefix}/{k}'] = E.apply(v, f'{prefix}/{k}', lst, report)
    base = O.baseline(T, R)
    man = datastore.write(out, raw, T, R, base, {'file': src.name, 'source': str(src), 'md5': md5,
                                                 'code': core.code_version(), 'rows': int(len(raw)),
                                                 'edits_sig': E.signature(lst), 'edit_report': report,
                                                 'edits_n': len(lst)}, fps=fps)
    _out({'ok': True, 'rows': man['rows'], 'tables': len(man['tables']), 'indexed': len(man['sql']),
          'edits': len(lst), 'edits_applied': sum(v == 'applied' for v in report.values()), 's_after_read': round(time.time() - t0, 1)})
    return 0


def sap():
    from phase2 import sap as S
    r = S.build_cache()
    _out({'ok': True, **r})
    return 0


def report(store_dir, out, name):
    from wastage import excel_report
    from server import datastore
    st = datastore.Store(store_dir, budget_mb=1e9)       # its own process: may hold everything
    excel_report.write_workbook(datastore.Frames(st, 'T'), datastore.Frames(st, 'R'), st.frame('raw'), out, source_name=name)
    _out({'ok': True, 'out': out})
    return 0


if __name__ == '__main__':
    try:
        cmd = sys.argv[1]
        rc = {'p1': lambda: p1(*sys.argv[2:5]), 'sap': sap, 'report': lambda: report(*sys.argv[2:5])}[cmd]()
    except Exception as e:
        traceback.print_exc()
        _out({'ok': False, 'error': f'{type(e).__name__}: {e}'})
        rc = 1
    sys.exit(rc)
