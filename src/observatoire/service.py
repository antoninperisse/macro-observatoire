"""Orchestration : collecte -> verification des anciennes previsions -> nouvelles hypotheses."""

from __future__ import annotations

import logging
import os
import subprocess
import threading
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from observatoire import evaluate as ev
from observatoire import notify
from observatoire.catalog import MACROS, SERIES
from observatoire.config import PROJECT_ROOT, Env, Prefs, PrefsStore
from observatoire.demo import fetch_demo
from observatoire.model import MODEL_VERSION, TAIL, daily_view, forecast
from observatoire.niveaux import close, levels, with_levels
from observatoire.portable import HistoryError, import_history
from observatoire.sources import Observation, fetch_live
from observatoire.store import Store

log = logging.getLogger(__name__)
DEMO_DAYS = 60
RETRY = timedelta(minutes=10)
MAX_NOTIFY_TRIES = 5
SYNC_EVERY = timedelta(minutes=30)
HISTORY_DIR = PROJECT_ROOT / "historique"


class AnalysisError(Exception):
    """Analyse impossible ; le message est affichable."""


def git_pull() -> str | None:
    """Recupere l'historique en ligne. Renvoie un message en cas d'echec."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    try:
        done = subprocess.run(["git", "pull", "--ff-only", "--quiet"], cwd=PROJECT_ROOT, env=env,
                              capture_output=True, timeout=60, check=False)
    except FileNotFoundError:
        return "Git est introuvable sur ce PC."
    except subprocess.TimeoutExpired:
        return "GitHub n'a pas répondu à temps."
    if done.returncode:
        log.warning("git pull : %s", done.stderr.decode("utf-8", "replace").strip())
        return "Récupération depuis GitHub impossible (réseau, connexion ou dépôt non relié)."
    return None


class Service:
    def __init__(self, env: Env, fetch=fetch_live) -> None:
        self.env = env
        self.fetch = fetch
        self.prefs = PrefsStore(env.obs_data_dir / "settings.json")
        self.stores = {m: Store(env.obs_data_dir / f"{m}.db") for m in ("live", "demo")}
        self.lock = threading.Lock()
        self._retry_at: datetime | None = None
        self.last_sync: dict | None = None

    # -- Acces -------------------------------------------------------------

    def context(self) -> tuple[Prefs, str, Store]:
        prefs = self.prefs.load()
        mode = prefs.effective_mode
        return prefs, mode, self.stores[mode]

    def collect(self, ids: list[str], prefs: Prefs, mode: str, now: datetime):
        return fetch_demo(ids, now) if mode == "demo" else self.fetch(ids, prefs.sources, now)

    # -- Analyse -----------------------------------------------------------

    def run(self, trigger: str = "manual", now: datetime | None = None,
            schedule_key: str | None = None) -> int:
        now = now or datetime.now(UTC)
        if not self.lock.acquire(blocking=False):
            raise AnalysisError("Une analyse est déjà en cours.")
        try:
            prefs, mode, store = self.context()
            try:
                run_id = self._run(prefs, mode, store, trigger, now, schedule_key)
            except AnalysisError as exc:
                store.add("attempts", {"at": now.isoformat(), "trigger": trigger, "ok": 0,
                                       "message": str(exc)})
                raise
            store.add("attempts", {"at": now.isoformat(), "trigger": trigger, "ok": 1,
                                   "message": "Analyse publiée."})
            return run_id
        finally:
            self.lock.release()

    def _run(self, prefs: Prefs, mode: str, store: Store, trigger: str, now: datetime,
             schedule_key: str | None) -> int:
        pending, opened = self._due(store, now), self._open(store)
        ids = list(dict.fromkeys([*prefs.assets, *MACROS,
                                  *(p["asset_id"] for p in [*pending, *opened])]))
        data = self.collect(ids, prefs, mode, now)
        self._evaluate(store, pending, data, now)
        self._close(store, opened, data, now)

        macro = {k: data[k].points for k in MACROS if data[k].status(now) == "ok"}
        forecasts, predictions, failures = [], [], {}
        for asset_id in prefs.assets:
            obs = data[asset_id]
            if obs.status(now) != "ok":
                continue
            try:
                f = forecast(asset_id, obs.points, macro, prefs.horizon_days)
            except (ValueError, ZeroDivisionError):
                failures[asset_id] = "Historique insuffisant ou inexploitable."
                continue
            ref_date, ref_value = obs.points[-1]
            forecasts.append(f)
            predictions.append({
                "asset_id": asset_id, "source": obs.source, "ref_date": ref_date.isoformat(),
                "ref_value": ref_value, "horizon_days": prefs.horizon_days,
                "due_date": (ref_date + timedelta(days=prefs.horizon_days)).isoformat(),
                "scenario": f.scenario, "score": f.score, "confidence": f.confidence,
                "coverage": f.coverage, "band_pct": f.band_pct, "range_pct": f.range_pct,
                "rationale": f.rationale, "signals": f.signals,
                **levels(f.scenario, f.range_pct),
            })
        if not forecasts:
            raise AnalysisError("Aucun marché exploitable : toutes les sources de cours sont "
                                "indisponibles, périmées ou désactivées. Rien n'a été publié.")
        view = daily_view(forecasts, macro, prefs.horizon_days)
        run = {"issued_at": now.isoformat(), "trigger": trigger, "schedule_key": schedule_key,
               "timezone": prefs.timezone, "horizon_days": prefs.horizon_days,
               "model_version": MODEL_VERSION, **view}
        kept = [i for i in ids if i in prefs.assets or i in MACROS]
        return store.save_run(run, [self._obs_row(data[i], now, failures.get(i)) for i in kept],
                              predictions)

    @staticmethod
    def _obs_row(o: Observation, now: datetime, failure: str | None) -> dict:
        last = o.points[-1] if o.points else (None, None)
        return {
            "series_id": o.series_id, "source": o.source, "url": o.url,
            "fetched_at": o.fetched_at.isoformat(),
            "last_date": last[0].isoformat() if last[0] else None, "last_value": last[1],
            "status": "error" if failure else o.status(now), "error": failure or o.error,
            "points": [[d.isoformat(), v] for d, v in o.points[-TAIL:]],
        }

    # -- Verification ------------------------------------------------------

    @staticmethod
    def _due(store: Store, now: datetime) -> list[dict]:
        return store.query(
            "SELECT p.* FROM predictions p LEFT JOIN evaluations e ON e.prediction_id = p.id "
            "WHERE e.id IS NULL AND p.due_date < ?", (now.date().isoformat(),))

    @staticmethod
    def _open(store: Store) -> list[dict]:
        return store.query("SELECT p.* FROM predictions p LEFT JOIN outcomes o "
                           "ON o.prediction_id = p.id WHERE o.id IS NULL")

    @staticmethod
    def _close(store: Store, opened: list[dict], data: dict, now: datetime) -> int:
        """Un niveau peut etre atteint avant l'echeance : on regarde a chaque analyse."""
        done = 0
        for p in opened:
            result, _ = close(p, data.get(p["asset_id"]), now)
            if result:
                store.add("outcomes", result)
                done += 1
        return done

    @staticmethod
    def _evaluate(store: Store, pending: list[dict], data: dict, now: datetime) -> dict:
        done, reasons = 0, {}
        for p in pending:
            result, why = ev.evaluate(p, data.get(p["asset_id"]), now)
            if result:
                store.add("evaluations", result)
                done += 1
            else:
                reasons[why] = reasons.get(why, 0) + 1
        return {"evaluated": done, "waiting": reasons}

    def evaluate_now(self, now: datetime | None = None) -> dict:
        now = now or datetime.now(UTC)
        if not self.lock.acquire(blocking=False):
            raise AnalysisError("Une analyse est déjà en cours.")
        try:
            prefs, mode, store = self.context()
            pending, opened = self._due(store, now), self._open(store)
            ids = sorted({p["asset_id"] for p in [*pending, *opened]})
            if not ids:
                return {"evaluated": 0, "closed": 0, "waiting": {}}
            data = self.collect(ids, prefs, mode, now)
            return {**self._evaluate(store, pending, data, now),
                    "closed": self._close(store, opened, data, now)}
        finally:
            self.lock.release()

    # -- Demonstration -----------------------------------------------------

    def seed_demo(self) -> None:
        """Remplit demo.db d'un passe fictif. Aucun equivalent n'existe en mode reel : une
        prevision reelle ne peut pas etre antidatee."""
        store = self.stores["demo"]
        with self.lock:
            if store.one("SELECT id FROM runs LIMIT 1"):
                if not store.one("SELECT id FROM outcomes LIMIT 1"):  # demo d'avant les niveaux
                    now = datetime.now(UTC)
                    opened = self._open(store)
                    self._close(store, opened, fetch_demo(
                        sorted({p["asset_id"] for p in opened}), now), now)
                return
            prefs = Prefs(data_mode="demo")
            today = datetime.now(UTC).date()
            for back in range(DEMO_DAYS, -1, -1):
                day = today - timedelta(days=back)
                if day.weekday() < 5 or back == 0:
                    now = datetime.combine(day, time(7), UTC)
                    self._run(prefs, "demo", store, "demo", min(now, datetime.now(UTC)), None)

    # -- Notifications -----------------------------------------------------

    def notify_run(self, run_id: int, now: datetime | None = None) -> tuple[bool, str]:
        _, mode, store = self.context()
        run = store.one("SELECT * FROM runs WHERE id=?", (run_id,))
        preds = store.query("SELECT * FROM predictions WHERE run_id=? ORDER BY id", (run_id,))
        bad = store.query("SELECT series_id FROM observations WHERE run_id=? AND status<>'ok'",
                          (run_id,))
        local = datetime.fromisoformat(run["issued_at"]).astimezone(ZoneInfo(run["timezone"]))
        text = notify.build_message({**run, "issued_at": local.isoformat()},
                                    [with_levels(p) for p in preds],
                                    [SERIES[b["series_id"]].name for b in bad], mode == "demo",
                                    self.env.obs_site_url)
        ok, message = notify.send(self.env, text)
        self._log_notification(store, run_id, "daily", ok, message, now)
        return ok, message

    def notify_test(self) -> tuple[bool, str]:
        _, _, store = self.context()
        ok, message = notify.send(self.env, "Observatoire macro : la notification de test "
                                            "fonctionne.")
        self._log_notification(store, None, "test", ok, message, None)
        return ok, message

    @staticmethod
    def _log_notification(store, run_id, kind, ok, message, now) -> None:
        store.add("notifications", {"run_id": run_id, "kind": kind, "ok": int(ok),
                                    "at": (now or datetime.now(UTC)).isoformat(),
                                    "message": message})

    # -- Historique en ligne -----------------------------------------------

    def sync(self, now: datetime | None = None, pull=git_pull, history=HISTORY_DIR) -> dict:
        now = now or datetime.now(UTC)
        error = pull()
        added = {"runs": 0}
        if not error:
            try:
                added = import_history(self.stores["live"], history)
            except HistoryError as exc:
                error = str(exc)
        self.last_sync = {"at": now.isoformat(), "ok": not error, "added": added["runs"],
                          "message": error or "Historique à jour."}
        return self.last_sync

    # -- Planification -----------------------------------------------------

    def next_run(self, now: datetime | None = None) -> datetime | None:
        prefs, _, store = self.context()
        if prefs.cloud_sync or not prefs.schedule_enabled:
            return None
        local = (now or datetime.now(UTC)).astimezone(ZoneInfo(prefs.timezone))
        slot = datetime.combine(local.date(), time.fromisoformat(prefs.schedule_time),
                                ZoneInfo(prefs.timezone))
        if self._done(store, local.date()):
            slot = datetime.combine(local.date() + timedelta(days=1),
                                    time.fromisoformat(prefs.schedule_time),
                                    ZoneInfo(prefs.timezone))
        return slot

    @staticmethod
    def _done(store: Store, day: date) -> dict | None:
        return store.one("SELECT id FROM runs WHERE schedule_key=?", (day.isoformat(),))

    def tick(self, now: datetime | None = None) -> None:
        """Appele regulierement. Rattrape l'heure manquee si le PC etait eteint."""
        now = now or datetime.now(UTC)
        prefs, _, store = self.context()
        if prefs.cloud_sync:  # ni analyse planifiee ni message depuis ce PC : pas de doublon
            last = self.last_sync
            if not last or now >= datetime.fromisoformat(last["at"]) + SYNC_EVERY:
                self.sync(now)
            return
        if not prefs.schedule_enabled:
            return
        local = now.astimezone(ZoneInfo(prefs.timezone))
        if local.strftime("%H:%M") < prefs.schedule_time:
            return
        run = self._done(store, local.date())
        if run is None:
            if self._retry_at and now < self._retry_at:
                return
            try:
                run = {"id": self.run("scheduled", now, local.date().isoformat())}
                self._retry_at = None
            except AnalysisError as exc:
                self._retry_at = now + RETRY
                log.warning("Analyse planifiee reportee de 10 min : %s", exc)
                return
        if prefs.notify_enabled and self.env.telegram_ready:
            self._notify_if_needed(store, run["id"], now)

    def _notify_if_needed(self, store: Store, run_id: int, now: datetime) -> None:
        sent = store.query("SELECT ok, at FROM notifications WHERE run_id=? AND kind='daily' "
                           "ORDER BY id", (run_id,))
        if any(s["ok"] for s in sent) or len(sent) >= MAX_NOTIFY_TRIES:
            return
        if sent and now < datetime.fromisoformat(sent[-1]["at"]) + RETRY:
            return
        self.notify_run(run_id, now)
