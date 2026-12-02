"""Phase 2 settings. API credentials come from the .env file in the project folder (never from code or the browser)."""
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
DATA_DIR = PROJECT / 'phase2_data'          # audit log, saved plans, sync status, feedback (append-only)

try:
    from dotenv import load_dotenv
    load_dotenv(PROJECT / '.env', override=True)   # edits to .env apply on the next page refresh
except ImportError:                          # python-dotenv missing: environment variables still work
    pass


def env(name, default=''):
    return os.environ.get(name, default).strip()


# ---------------------------------------------------------------- API (from .env; blank values use these defaults)
API_BASE_URL = env('P2_API_BASE_URL') or 'https://inventory-data-sync.replit.app/api/advanced-api'
# a full link pasted as the base (…/advanced-api/data?reportId=… or …/reports) is cut back to the base address
API_BASE_URL = API_BASE_URL.split('?')[0].rstrip('/')
for _tail in ('/data', '/reports'):
    if API_BASE_URL.endswith(_tail):
        API_BASE_URL = API_BASE_URL[: -len(_tail)]
API_KEY = env('P2_API_KEY')
API_CLIENT_NAME = env('P2_API_CLIENT_NAME') or 'jumbo-roll-wastage'
REPORTS_ENDPOINT = env('P2_REPORTS_ENDPOINT') or '/reports'
DATA_ENDPOINT = env('P2_DATA_ENDPOINT') or '/data'
JOBS_REPORT_ID = env('P2_JOBS_REPORT_ID') or 'bom-pouch-open'
STOCK_REPORT_ID = env('P2_STOCK_REPORT_ID') or 'inventory-current-stock'
LABEL_SLEEVE_REPORT_ID = env('P2_LABEL_SLEEVE_REPORT_ID') or 'bom-label-sleeve-open'
PAGE_SIZE = int(env('P2_PAGE_SIZE') or 500)   # API allows 1-500
MAX_PAGES = int(env('P2_MAX_PAGES') or 500)
API_TIMEOUT_S = float(env('P2_API_TIMEOUT_S') or 30)
FIELD_MAP_FILE = HERE / 'field_map.json'     # API field name -> Phase 2 field name


def api_configured():
    return bool(API_BASE_URL and API_KEY)


# ---------------------------------------------------------------- plant rules (same as Phase 1)
MIN_USABLE_MM = 200       # remainder / baby roll below this = unusable
MAX_WIDTH_MM = 1300       # wider than this = invalid, investigate
MIN_B2B_MM = 50           # B2B / Inside B2B below this is a dummy ERP value

# ---------------------------------------------------------------- optimiser defaults (editable in the dashboard)
DEFAULT_WEIGHTS = {        # cost per kg in the optimiser objective; bigger = matters more
    'unmet': 1000.0,       # Priority 1: demand not covered
    'purchase': 1.0,       # Priority 4: new kg bought
    'waste': 5.0,          # Priority 3: unusable trim (< 200 mm)
    'remnant': 15.0,       # 2nd choice only: a roll that leaves a >= 200 mm remnant (kept in store) costs more than
                           # any roll issued at most EDGE_TRIM_MM wider than required (past practice: 80% of kg)
    'surplus': 3.0,        # lanes made beyond the demand also stay in store -> discouraged
    'keep': 0.05,          # keep stock rolls of sizes that past jobs often needed for future jobs (tie-breaker)
}
# No-waste rule: a roll may only be cut so that what is left is either at most EDGE_TRIM_MM (edge trim) or a reusable
# remnant of MIN_USABLE_MM or more. None = rule off (any trim allowed, the optimiser only minimises it).
ROLL_COST = 0.01          # optimiser tie-break per stock roll used (fewer rolls when the waste is equal)
# A job layer is made from at most this many stock rolls (slit and joined). Every extra roll is another join, and every
# join wastes film. Kg a job still needs after that is shown as "not covered" (it needs a bigger roll).
MAX_ROLLS_PER_JOB = int(env('P2_MAX_ROLLS_PER_JOB') or 2)
ONE_CUT_PER_ROLL = True   # each stock roll is slit with ONE knife setting across its width (no change along the length)
EDGE_TRIM_MM = 15     # 1st choice: issue a roll at most this much wider than required
MAX_LANES = 8              # slitting knives / lanes per roll
MAX_PATTERNS = 1500        # cutting patterns tried per roll width
MAX_CANDIDATES = 25        # purchase widths tested per material
# Paper that IS planned in "Make the plan" although Phase 1 (the past-data analysis) leaves it out. Comma separated
# material names; matched on the job's layer name, 'chromo' and 'cromo' are the same. Blank = no paper is planned.
PLAN_PAPER = [p.strip().lower() for p in (env('P2_PLAN_PAPER') or '80 gsm cromo paper').split(',') if p.strip()]
SUPPLIER_WIDTHS = [int(w) for w in env('P2_SUPPLIER_WIDTHS').replace(';', ',').split(',') if w.strip().isdigit()]
EXCLUDED_STATUSES = {'blocked', 'rejected', 'hold', 'on hold', 'quarantine', 'qc hold', 'damaged'}
ALLOWED_WAREHOUSES = [w.strip() for w in env('P2_ALLOWED_WAREHOUSES').split(',') if w.strip()]
