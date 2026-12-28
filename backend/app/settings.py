"""Runtime settings (env-overridable). No secrets are committed; the JWT secret default is for local demo only."""
import os
from pathlib import Path

# BACKEND is the folder that holds app/, models/ and scripts/: backend/ in the repo, /app in the Docker image.
BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
VAR_DIR = Path(os.getenv("UPAY_VAR_DIR", BACKEND / "var"))
VAR_DIR.mkdir(parents=True, exist_ok=True)

FILES_DIR = Path(os.getenv("UPAY_FILES_DIR", ROOT / "files"))
BUNDLE_PATH = Path(os.getenv("UPAY_BUNDLE", FILES_DIR / "liquidity_model_bundle.pkl"))
DATA_CSV = Path(os.getenv("UPAY_DATA_CSV", FILES_DIR / "agent_liquidity_dataset_v2.csv"))
DB_URL = os.getenv("UPAY_DB_URL", f"sqlite:///{(VAR_DIR / 'upay.db').as_posix()}")

# Demo mode: seeded demo logins work and the built-in JWT secret is tolerated (with a warning). Turn it off for any
# deployment that holds real data: startup then refuses a missing, default or short secret.
DEMO_MODE = os.getenv("UPAY_DEMO_MODE", "true").strip().lower() in ("1", "true", "yes", "on")
# Seed an empty database at startup (the demo); outside demo mode seeding is the one-off job scripts/seed.py.
AUTO_SEED = os.getenv("UPAY_AUTO_SEED", "true" if DEMO_MODE else "false").strip().lower() in ("1", "true", "yes", "on")
DEFAULT_JWT_SECRET = "dev-only-secret-change-me-0123456789abcdef"
JWT_SECRET = os.getenv("UPAY_JWT_SECRET", DEFAULT_JWT_SECRET)
JWT_ALG = "HS256"
ACCESS_TTL_MINUTES = int(os.getenv("UPAY_ACCESS_TTL_MINUTES", "15"))
REFRESH_TTL_DAYS = int(os.getenv("UPAY_REFRESH_TTL_DAYS", "7"))
REFRESH_COOKIE = "upay_refresh"
COOKIE_SECURE = os.getenv("UPAY_COOKIE_SECURE", "false").strip().lower() in ("1", "true", "yes", "on")
LOGIN_MAX_FAILURES = 5           # failed logins per (client, username) inside the window before 429
LOGIN_WINDOW_SECONDS = 300


def check_secrets() -> list[str]:
    """Problems with the auth configuration. Outside demo mode any problem stops startup."""
    problems = []
    if JWT_SECRET == DEFAULT_JWT_SECRET:
        problems.append("UPAY_JWT_SECRET is the built-in default")
    elif len(JWT_SECRET) < 32:
        problems.append("UPAY_JWT_SECRET is shorter than 32 characters")
    return problems


CORS_ORIGINS = [o for o in os.getenv("UPAY_CORS", "http://localhost:3000,http://127.0.0.1:3000").split(",") if o]

# Simulation clock bounds (see README "Assumptions").
SIM_MIN_DATE = "2025-01-28"      # earliest date with >= 28 days of history
SIM_MAX_DATE = "2025-12-31"
SIM_DEFAULT_DATE = "2025-09-01"
REVEAL_MAX_DATE = "2025-12-24"   # last origin with a full 7-day outcome overlay

# Public demo (app/demo.py): read-only shared state, a clock that moves itself, and a nightly reseed.
PUBLIC_DEMO = os.getenv("UPAY_PUBLIC_DEMO", "false").strip().lower() in ("1", "true", "yes", "on")
DEMO_TICK_MINUTES = float(os.getenv("UPAY_DEMO_TICK_MINUTES", "0"))
DEMO_RESET_AT = os.getenv("UPAY_DEMO_RESET_AT", "").strip()

PIPELINE_WAIT_S = float(os.getenv("UPAY_PIPELINE_WAIT_S", "15"))   # how long /sim/advance waits for the worker

HISTORY_DAYS = 60                # days of ledger history passed to the serving path
FORECAST_CACHE_SIZE = 2048
