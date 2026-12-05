"""Every tunable judgement lives here, so a reviewer can see and change it in one place.

Decision IDs refer to NOTES.md.
"""
import os
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
VAR = Path(os.environ.get("KESTREL_VAR", REPO / "var"))

# Source database: supplied by the reviewer, never committed (brief section 6).
SOURCE_DB = Path(os.environ.get("KESTREL_DB", REPO / "data" / "kestrel_ops.db"))
MART_DB = VAR / "mart.db"

# External sources (03_External_Sources.md)
SITE_URL = os.environ.get("BAZAARPULSE_URL", "http://localhost:8080")
PARTNER_API_URL = os.environ.get("KP_API_URL", "http://localhost:8088")
# Mock key published in the assessment pack. In production this comes from a secret store.
PARTNER_API_KEY = os.environ.get("KP_API_KEY", "kp_live_7f3a9c21")
USER_AGENT = "KestrelControlTower/1.0 (+assessment; contact: ops-analytics)"

# D-02: Kestrel financial year starts in April. Set to 1 for calendar quarters.
FY_START_MONTH = 4

# D-06: OTIF tolerances
ON_TIME_TOLERANCE_MIN = 30     # delay_minutes <= this counts as on time (early is on time)
IN_FULL_MIN_FILL = 0.95        # order case fill >= this counts as in full
LATE_THRESHOLD_MIN = 120       # "more than two hours late"

# D-12: near expiry
NEAR_EXPIRY_DAYS = 30

# Chilled band upper limit, used only for the sensor-derived excursion count (F-03)
CHILLED_MAX_C = 8.0

# Rankings ignore tiny populations so one 3-case order can't top the "worst" list.
MIN_CASES_FOR_RANKING = {"outlet": 200, "route": 500, "warehouse": 1000, "region": 1000}

# D-08: cancellations that are our service failure (counted with zero delivered)
SERVICE_FAILURE_CANCEL_CODES = ("CR03_NO_STOCK",)
