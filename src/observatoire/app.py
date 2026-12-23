"""API locale et interface. Aucune route d'ordre, de courtier ou de transaction."""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from observatoire import __version__
from observatoire.catalog import ASSETS, MACROS, SERIES, SOURCES
from observatoire.config import Env, Prefs
from observatoire.evaluate import statistics
from observatoire.model import MODEL_VERSION
from observatoire.niveaux import with_levels
from observatoire.service import AnalysisError, Service
from observatoire.suivi import month_view

WEB = Path(__file__).parent / "web"
log = logging.getLogger(__name__)

PRED_SQL = """
SELECT p.*, r.issued_at, e.evaluated_at, e.result_date, e.result_value, e.return_pct,
       e.realized, e.confirmed, e.gap_pct,
       o.closed_at, o.exit_date, o.exit_value, o.exit_pct, o.reason, o.won
FROM predictions p JOIN runs r ON r.id = p.run_id LEFT JOIN evaluations e ON e.prediction_id = p.id
LEFT JOIN outcomes o ON o.prediction_id = p.id
"""


def _loop(service: Service, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            service.tick()
        except Exception:  # la planification doit survivre a tout incident
            log.exception("Erreur de planification")
        stop.wait(30)


def create_app(service: Service | None = None, scheduler: bool = True) -> FastAPI:
    svc = service or Service(Env())

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        stop = threading.Event()
        if scheduler:
            threading.Thread(target=_loop, args=(svc, stop), daemon=True).start()
        yield
        stop.set()

    app = FastAPI(title="Observatoire macro", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware,
                       allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Un site tiers ne peut pas ajouter cet en-tete sans autorisation CORS : il ne peut
        # donc ni lancer une analyse ni changer la configuration a l'insu de l'utilisateur.
        if request.method not in ("GET", "HEAD") and request.headers.get("x-observatoire") != "1":
            return JSONResponse({"detail": "Requête refusée."}, 403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        return response

    def store():
        prefs, mode, st = svc.context()
        if mode == "demo":
            svc.seed_demo()
        return prefs, mode, st

    def run_detail(st, run: dict) -> dict:
        rid = run["id"]
        obs = st.query("SELECT * FROM observations WHERE run_id=? ORDER BY id", (rid,))
        return {**run, "observations": obs,
                "predictions": [with_levels(p) for p in st.query(
                    PRED_SQL + "WHERE p.run_id=? ORDER BY p.id", (rid,))]}

    @app.get("/api/status")
    def status():
        prefs, mode, st = store()
        nxt = svc.next_run()
        return {
            "mode": mode, "requested_mode": prefs.data_mode, "running": svc.lock.locked(),
            "version": __version__, "model_version": MODEL_VERSION,
            "cloud": {"enabled": prefs.cloud_sync, "last": svc.last_sync},
            "timezone": prefs.timezone, "next_run": nxt.isoformat() if nxt else None,
            "last_attempt": st.one("SELECT * FROM attempts ORDER BY id DESC LIMIT 1"),
            "telegram": {
                "configured": svc.env.telegram_ready, "enabled": prefs.notify_enabled,
                "last": st.one("SELECT * FROM notifications ORDER BY id DESC LIMIT 1")},
            "assets": {a.id: {"name": a.name, "category": a.category, "unit": a.unit,
                              "decimals": a.decimals, "source": a.source}
                       for a in ASSETS.values()},
            "macros": {m.id: {"name": m.name, "unit": m.unit, "decimals": m.decimals,
                              "source": m.source, "monthly": m.monthly} for m in MACROS.values()},
            "sources": SOURCES,
        }

    @app.get("/api/runs")
    def runs():
        _, _, st = store()
        return st.query(
            "SELECT r.id, r.issued_at, r.trigger, r.horizon_days, r.confidence, "
            "SUM(p.scenario='up') up, SUM(p.scenario='flat') flat, SUM(p.scenario='down') down, "
            "COUNT(e.id) evaluated, COALESCE(SUM(e.confirmed),0) confirmed, COUNT(p.id) total "
            "FROM runs r JOIN predictions p ON p.run_id=r.id "
            "LEFT JOIN evaluations e ON e.prediction_id=p.id "
            "GROUP BY r.id ORDER BY r.issued_at DESC, r.id DESC LIMIT 400")

    @app.get("/api/runs/{ref}")
    def run(ref: str):
        _, _, st = store()
        if ref == "latest":
            row = st.one("SELECT * FROM runs ORDER BY issued_at DESC, id DESC LIMIT 1")
            return run_detail(st, row) if row else None
        row = st.one("SELECT * FROM runs WHERE id=?", (ref,))
        if not row:
            raise HTTPException(404, "Analyse introuvable.")
        return run_detail(st, row)

    @app.get("/api/calendar")
    def calendar(month: str | None = None):
        prefs, _, st = store()
        try:
            return month_view(st, month, datetime.now(UTC), prefs.timezone)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/evaluation")
    def evaluation():
        _, _, st = store()
        rows = st.query(PRED_SQL + "ORDER BY p.due_date DESC, p.id DESC")
        today = datetime.now(UTC).date().isoformat()
        counted = [r for r in rows if r["counted"]]
        done = [r for r in counted if r["evaluated_at"]]
        waiting = [r for r in counted if not r["evaluated_at"]]
        keep = ("id", "run_id", "asset_id", "issued_at", "ref_date", "ref_value", "due_date",
                "horizon_days", "scenario", "confidence", "band_pct", "range_pct", "result_date",
                "result_value", "return_pct", "realized", "confirmed", "gap_pct", "source")
        return {"stats": statistics(done),
                "pending": sum(r["due_date"] >= today for r in waiting),
                "overdue": sum(r["due_date"] < today for r in waiting),
                "rows": [{k: r[k] for k in keep} for r in done[:300]]}

    @app.get("/api/settings")
    def get_settings():
        return svc.prefs.load()

    @app.put("/api/settings")
    async def put_settings(request: Request):
        try:
            prefs = Prefs.model_validate(await request.json())
        except ValidationError as exc:
            msgs = [e["msg"].removeprefix("Value error, ") for e in exc.errors()]
            raise HTTPException(422, " ".join(dict.fromkeys(msgs))) from exc
        except ValueError as exc:
            raise HTTPException(422, "Contenu illisible.") from exc
        svc.prefs.save(prefs)
        return prefs

    @app.post("/api/run")
    def run_now():
        store()
        try:
            return {"id": svc.run("manual")}
        except AnalysisError as exc:
            raise HTTPException(409 if "déjà" in str(exc) else 503, str(exc)) from exc

    @app.post("/api/evaluate")
    def evaluate_now():
        store()
        try:
            return svc.evaluate_now()
        except AnalysisError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/sync")
    def sync_now():
        result = svc.sync()
        if not result["ok"]:
            raise HTTPException(502, result["message"])
        return result

    @app.post("/api/sources/check")
    def check_sources():
        """Interroge les sources sans rien enregistrer."""
        prefs, mode, _ = store()
        now = datetime.now(UTC)
        data = svc.collect(list(SERIES), prefs, mode, now)
        return [{"series_id": o.series_id, "source": o.source, "status": o.status(now),
                 "error": o.error, "fetched_at": o.fetched_at.isoformat(),
                 "last_date": o.last_date.isoformat() if o.last_date else None}
                for o in data.values()]

    @app.post("/api/notify/test")
    def notify_test():
        ok, message = svc.notify_test()
        if not ok:
            raise HTTPException(502, message)
        return {"message": message}

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html")

    app.mount("/", StaticFiles(directory=WEB), name="web")
    return app
