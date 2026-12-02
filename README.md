# Jumbo Roll Wastage

Upload the ERP batch-lineage export (same layout as `BATCH MATCH TEST 3.xlsx`) and see two wastage figures:

1. **Slitting waste** — jumbo rolls in vs baby rolls made.
2. **Extra layer width** — baby roll issued to an FG order vs the width that layer needs.

## Start
Double-click **start.bat**. It opens the app in your browser (http://localhost:8600).
The first run sets up a Python environment (needs Python 3.10+ and internet once) and builds the web page (needs Node.js 18+ once).

## Use
Pages: **Summary**, **Slitting waste**, **Layer width**, **Ideal sizes**, **Stock allocation** (Phase 2), **Excel report**.
The app reads one fixed ERP file, **BM.xlsx** in the project folder (change it with `P1_SOURCE_FILE` in `.env`). The file is
checked every 60 s (`P1_WATCH_SECONDS`) and re-analysed automatically when it changes; the previous results stay on screen
until the new ones are ready, and a failed read never wipes them. **Refresh now** in the menu re-reads it at once.
Every table can be searched, sorted and
downloaded as CSV; click a PO (Layer width → FG item) or a stock roll (Stock allocation) for its detailed view.

## How it is built
- `server/` — FastAPI web API (`main.py` routes, `core.py` file loading + cache, `p2.py` stock allocation). It calls the same
  calculation code as before (`wastage/`, `phase2/`); no figure changed.
- `frontend/` — React + Tailwind page in the PouchWale style (Vite). Development: `npm run dev` in `frontend/` (port 5173,
  proxies `/api` to the server on 8600). After changing it: `npm run build`; the server serves `frontend/dist`.
- `cache/` (processed results of the source file) is created automatically and is not in git.
- `app.py` and `phase2/ui.py` are the old Streamlit version, kept for reference and no longer started.

Command line (no browser): `.venv\Scripts\python run_report.py "file.xlsx"`

## Rules
**80 GSM Cromo Paper is left out of every figure** (paper, not film). The list is `EXCLUDE_MATERIALS` in `wastage/engine.py`.

**Stage 1 — slitting waste**
- Only a baby roll narrower than 200 mm after slitting is waste. Nothing else counts as slitting waste.
- Waste kg = input kg × width of the baby rolls under 200 mm ÷ jumbo width. Example: 970 → 450 + 350 + 150 → the 150 mm roll is waste → 15.5% of the input kg.
- Wastage % = waste kg ÷ slitting input kg. Lamination orders are not included.

**Stage 2 — roll wider than the layer needs**
- Printing layer (L1) = CEILING(B2B, 10). Barrier and sealant layers (L2, L3, L4) = CEILING(Inside B2B, 10) + 10.
- Only RMPO items count (MAC machine resources do not). Item name without "+" = printing layer; item name with "+" (e.g. METPET + LDPE) = barrier/sealant layer.
- Extra kg = issued kg × (roll width − required width) ÷ roll width. Rolls narrower than every required width are flagged, not counted.
- Extra width % = extra kg ÷ film kg issued to FG orders.

**Ideal sizes** — one row per material with its ideal jumbo widths, ideal baby-roll widths and best zero-waste cut plans. A jumbo width is *Ideal* for a material if used in at least 5 slitting orders of it with waste at or below the overall slitting wastage %; a baby-roll width if at least 10 rolls and cut in zero-waste orders at least as often as the average roll.

The two percentages use different totals, so they are shown side by side and never added.

## Files
- `server/` + `frontend/` — the web app
- `wastage/engine.py` — loading and calculation
- `wastage/excel_report.py` — Excel report and data-quality checks

## Phase 2 — Purchase planning & wastage reduction

Tab **Phase 2 — Purchase plan** in the same app. Code in `phase2/`:

| File | What it does |
|---|---|
| `config.py` | Reads `.env` (API key, URLs), plant rules (200 / 1300 mm), optimiser weights |
| `api.py` | Fetches open jobs and stock from the external API; a failed call stops, it is never read as zero |
| `field_map.json` | API field name → Phase 2 field name (fill in from the API documentation) |
| `inputs.py` | Standard layout, validation (reserved / blocked / duplicates / missing data), layer-width rule, test snapshot |
| `optimizer.py` | OR-Tools linear program: stock first, exact-width cutting, purchase width test, scenarios A/B/C, mix-adjusted comparison |
| `feedback.py` | Actual (from a newer ERP export run through Phase 1) vs predicted (from the saved plan) |
| `store.py` | Append-only records in `phase2_data/`: audit log, sync times, plans, approvals, feedback |

**API:** the key goes in `.env` as `P2_API_KEY` (see `.env.example`; every other setting has a default).
The app reads two reports from inventory-data-sync (`phase2/live.py` turns them into the standard layout):
`bom-pouch-open` (open pouch jobs, Layer 1-4 material / micron / weight / width) and `inventory-current-stock`
(category RM- Laminates; width read from the item description). Rules used on the live data:
layer 1 width = CEILING(B2B,10); layers 2+ use the report's Layer Width (the report has no Inside B2B);
required kg = Layer Weight x Open Order Qty %; jobs whose stage shows the film is already used (DONE|Lamination,
Slitting, Pouching; layer 1 after DONE|Printing / Doctoring) and HOLD jobs are left out; job and stock names are
matched on micron + film type (`live.canon`), and a pre-laminated stock film (e.g. METPET + LDPE) covers two layers.
The stock report has no reserved / blocked quantities, so all stock above zero is treated as free.
`.env` and `phase2_data/` are git-ignored.

Without the API you can upload an Excel (template downloadable in the tab) or use the test snapshot built from the loaded ERP file.
Plans are recommendations only: they are saved, then approved or rejected by name; no purchase order is ever placed.

**Paper in "Make the plan".** Phase 1 (past-data analysis) always leaves `80 gsm cromo paper` out. The plan includes it:
`P2_PLAN_PAPER=80 gsm cromo paper` in `.env` (comma separated; blank = no paper). The ERP gives paper no layer weight, so its
kg is worked out the way the ERP works out films: gsm × layer width (m) × R Mtrs ÷ 1000 × Open Order Qty %. Width follows the
normal rules (layer 1 = CEILING(B2B,10)). A 4 gsm heat-seal coating layer is not a roll and is left out.

## Buying, structures and the 2-roll rule (Plan stock for jobs, steps 2–4)

- **Step 3 — What to buy (`phase2/purchase.py`).** Film is ordered ahead from IMS, so the list uses **past use only**: how much of
  each film was used in the last 3 full months, per month, for the next N days (default 30), less the film the store holds today.
  Open jobs are not used. Roll width = the width that wastes the least for the film's usual past job widths (sizes already bought
  first, Option B new size, learned sizes). Films that run out first are on top.
- **Step 4 — Make structures (`phase2/structures.py`).** A structure (ready-made laminate, e.g. 12 mic METPET + 75 mic LDPE) is made
  **in bulk ahead of time** and kept in the store, never per job. For every structure this plant has laminated before and jobs use
  regularly: kg to laminate = past use per month × N days − what the store holds; jumbo width = the width (made / slit before, then
  a width at which every film is bought) that wastes least when cut for the usual job widths; plus the films to laminate and how
  much of each the store has at that width. Open jobs only appear as an information line. The old per-job "make the structure" rule
  (`make_structures` in `phase2/rules.py`) is switched off for good.
- **Max 2 rolls per job layer (`P2_MAX_ROLLS_PER_JOB`, default 2).** Every extra roll joined is another join, and a join wastes film.
  `optimizer.stock_allocation` assigns lanes to jobs with at most 2 stock rolls each (a small optimisation per film and width:
  most kg covered first, then fewest rolls, then the smallest lane that fits). The cutting plan opens each roll only for the length the whole list of
  jobs needs, so a job short of kg then gets the best at most 2 rolls **for all of it**: lane kg already cut and not promised to a
  later job, the same rolls run longer (their other lanes go to the store as extra lanes), or an untouched roll cut under the same
  no-waste rule; it may swap a roll it has for a better one. Most kg first, then least waste. kg still missing is shown as not
  covered, with the reason, on the job card (more than 2 rolls would be needed, or not enough stock at that width).
