"""Command-line report: python run_report.py "<input.xlsx>" [output.xlsx]"""
import sys
from pathlib import Path
from wastage import engine, excel_report

src = Path(sys.argv[1])
out = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_name(f'Wastage_Analysis_{src.stem}.xlsx')
raw = engine.load_excel(str(src))
miss = engine.missing_columns(raw)
if miss:
    sys.exit(f'Missing columns: {miss}')
T, R = engine.run(raw)
excel_report.write_workbook(T, R, raw, str(out), source_name=src.name)
print(f'Report written: {out}')
