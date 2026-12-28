"""AgentEr Upay API. Bundle is loaded ONCE at startup; DB is auto-seeded on first run."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import settings
from .errors import install_handlers
from .ml.model_store import get_bundle
from .observability import ObservabilityMiddleware, configure_logging
from .routers import allocation, economics, admin, agents, core
from .migrate import upgrade_db
from .seeding import is_seeded, seed
from .services.context import ledger
from .worker import worker
from .demo import ReadOnlyDemoMiddleware, demo_clock

configure_logging()
log = logging.getLogger("upay")


@asynccontextmanager
async def lifespan(_: FastAPI):
    problems = settings.check_secrets()
    if problems and not settings.DEMO_MODE:
        raise RuntimeError("Refusing to start outside demo mode: " + "; ".join(problems))
    for p in problems:
        log.warning("DEMO MODE: %s (fine for a local demo, never for real data)", p)
    upgrade_db()                            # Alembic: empty -> head, legacy -> stamped then upgraded
    if settings.AUTO_SEED:
        res = seed(force=False)             # no-op when the database already holds ledger data
        if res.get("seeded"):
            log.info("Seeded database: %s", res)
    elif not is_seeded():
        log.warning("Database has no ledger data and UPAY_AUTO_SEED is off: run python scripts/seed.py (/ready stays 503)")
    get_bundle()                            # load the model bundle once
    ledger.load()                           # immutable ledger cache (safe columns only)
    worker.start()                          # nightly pipeline runs here, not inside requests
    demo_clock.start()                      # public demo only: self-moving clock and nightly reset (off by default)
    try:
        yield
    finally:
        demo_clock.stop()
        worker.stop()


app = FastAPI(title="AgentEr Upay API", version="1.0.0", lifespan=lifespan,
              description="Liquidity forecasting for upay MFS agents. SYNTHETIC DATA PROTOTYPE. Recommendations only.")
# Starlette: the last middleware added is the outermost. Read-only guard < CORS < observability.
app.add_middleware(ReadOnlyDemoMiddleware)            # UPAY_PUBLIC_DEMO: refuse writes (inside CORS, so browsers see the 403)
app.add_middleware(CORSMiddleware, allow_origins=settings.CORS_ORIGINS, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"], expose_headers=["X-Request-ID"])
app.add_middleware(ObservabilityMiddleware)           # outermost: ids and timings include CORS and error handling
install_handlers(app)
app.include_router(core.router)
app.include_router(agents.router)
app.include_router(admin.router)
app.include_router(economics.router)
app.include_router(allocation.router)
