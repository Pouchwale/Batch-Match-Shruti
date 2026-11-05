# Jumbo Roll Consumption & Wastage Analysis

Upload the ERP batch-lineage export (same 60-column layout as `BATCH MATCH TEST 3.xlsx`) and get
receipts, jumbo consumption, baby-roll production, slitting width allocation, wastage (kg and width
methods), comparisons, purchasing recommendations and a 23-sheet Excel report.

## Start
Double-click **start.bat**. It opens the app in your browser (http://localhost:8510).
The first run sets up a Python environment (needs Python 3.10+ and internet once).

## Use
1. Upload the .xlsx in the sidebar (the bundled `BATCH MATCH TEST 3 (1).xlsx` loads by default).
2. Browse the tabs: Overview, Data check, Receipts & issues, Baby rolls, Slitting orders (with drill-down),
   Wastage, Comparisons, FG layer check, Planner (jumbo-width planner + remnant finder), Download report.
3. Every table has a CSV download; *Download report* builds the full Excel workbook.

Command line (no browser): `.venv\Scripts\python run_report.py "file.xlsx"`

## Wastage rule (main result)
- Leftover strip = jumbo width − sum of baby-roll widths. Below 200 mm → scrap; 200 mm or more → reusable remnant.
- Every baby roll below 200 mm → scrap.
- Scrap kg = input kg × scrap width ÷ jumbo width (lanes of one jumbo share length and thickness).
  Example: 970 → 450 + 450 leaves 70 mm → 7.2% of that jumbo is scrap.
- Wastage % = scrap kg ÷ slitting input kg. Lamination orders are not included.

## Rules applied (fixed)
- Usable baby roll 200–1300 mm; <200 mm unusable; >1300 mm invalid.
- Layer 1 = CEILING(B2B,10); Layer 2 = Layer 3 = CEILING(Inside B2B,10)+10 (only for layers that exist).
- Widths (mm) and quantities (kg) are never mixed. Unaccounted kg is never called scrap.

## Files
- `app.py` — the web app
- `wastage/engine.py` — loading, validation, reconciliation and analysis logic
- `wastage/excel_report.py` — Excel report writer and data-quality checks
