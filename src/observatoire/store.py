"""Stockage SQLite en AJOUT SEUL : des triggers refusent toute modification ou suppression."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

_IMMUTABLE = ("runs", "observations", "predictions", "evaluations", "outcomes")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, issued_at TEXT NOT NULL, trigger TEXT NOT NULL,
  schedule_key TEXT UNIQUE, timezone TEXT NOT NULL, horizon_days INTEGER NOT NULL,
  model_version TEXT NOT NULL, summary TEXT NOT NULL, favorable TEXT NOT NULL,
  unfavorable TEXT NOT NULL, confidence TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS observations (
  id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id), series_id TEXT NOT NULL,
  source TEXT NOT NULL, url TEXT NOT NULL, fetched_at TEXT NOT NULL, last_date TEXT,
  last_value REAL, status TEXT NOT NULL, error TEXT, points TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS predictions (
  id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id), asset_id TEXT NOT NULL,
  source TEXT NOT NULL, ref_date TEXT NOT NULL, ref_value REAL NOT NULL, due_date TEXT NOT NULL,
  horizon_days INTEGER NOT NULL, scenario TEXT NOT NULL, score REAL NOT NULL,
  confidence TEXT NOT NULL, coverage REAL NOT NULL, band_pct REAL NOT NULL,
  range_pct REAL NOT NULL, rationale TEXT NOT NULL, signals TEXT NOT NULL,
  counted INTEGER NOT NULL, tp_pct REAL, sl_pct REAL
);
CREATE TABLE IF NOT EXISTS evaluations (
  id INTEGER PRIMARY KEY, prediction_id INTEGER NOT NULL UNIQUE REFERENCES predictions(id),
  evaluated_at TEXT NOT NULL, source TEXT NOT NULL, result_date TEXT NOT NULL,
  result_value REAL NOT NULL, return_pct REAL NOT NULL, realized TEXT NOT NULL,
  confirmed INTEGER NOT NULL, gap_pct REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS outcomes (
  id INTEGER PRIMARY KEY, prediction_id INTEGER NOT NULL UNIQUE REFERENCES predictions(id),
  closed_at TEXT NOT NULL, source TEXT NOT NULL, exit_date TEXT NOT NULL,
  exit_value REAL NOT NULL, exit_pct REAL NOT NULL, reason TEXT NOT NULL, won INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY, run_id INTEGER, at TEXT NOT NULL, kind TEXT NOT NULL,
  ok INTEGER NOT NULL, message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, trigger TEXT NOT NULL, ok INTEGER NOT NULL,
  message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pred ON predictions(asset_id, ref_date, horizon_days);
CREATE INDEX IF NOT EXISTS ix_obs ON observations(run_id);
"""


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._write = threading.RLock()
        with self.connect() as db:
            db.executescript(_SCHEMA)
            # Bases creees avant les niveaux : colonnes ajoutees vides, lignes intactes.
            known = {r["name"] for r in db.execute("PRAGMA table_info(predictions)")}
            for col in ("tp_pct", "sl_pct"):
                if col not in known:
                    db.execute(f"ALTER TABLE predictions ADD COLUMN {col} REAL")
            for table in _IMMUTABLE:
                for op in ("UPDATE", "DELETE"):
                    db.execute(
                        f"CREATE TRIGGER IF NOT EXISTS lock_{table}_{op} BEFORE {op} ON {table} "
                        "BEGIN SELECT RAISE(ABORT, 'historique en ajout seul'); END"
                    )

    @contextmanager
    def connect(self):
        """Une connexion courte par operation : validee en bloc ou annulee en bloc."""
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def insert(db: sqlite3.Connection, table: str, row: dict) -> int:
        cols = ", ".join(row)
        marks = ", ".join("?" * len(row))
        values = [json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
                  for v in row.values()]
        return db.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", values).lastrowid

    def add(self, table: str, row: dict) -> int:
        with self._write, self.connect() as db:
            return self.insert(db, table, row)

    def save_run(self, run: dict, observations: list[dict], predictions: list[dict]) -> int:
        with self._write, self.connect() as db:
            run_id = self.insert(db, "runs", run)
            for o in observations:
                self.insert(db, "observations", {**o, "run_id": run_id})
            for p in predictions:
                # Relancer l'analyse sur la meme cloture ne doit pas gonfler les statistiques.
                dup = db.execute(
                    "SELECT 1 FROM predictions WHERE asset_id=? AND ref_date=? AND horizon_days=?",
                    (p["asset_id"], p["ref_date"], p["horizon_days"]),
                ).fetchone()
                self.insert(db, "predictions", {**p, "run_id": run_id, "counted": int(not dup)})
            return run_id

    def query(self, sql: str, args: tuple = ()) -> list[dict]:
        with self.connect() as db:
            rows = [dict(r) for r in db.execute(sql, args)]
        for r in rows:
            for key in ("favorable", "unfavorable", "points", "signals"):
                if isinstance(r.get(key), str):
                    r[key] = json.loads(r[key])
        return rows

    def one(self, sql: str, args: tuple = ()) -> dict | None:
        rows = self.query(sql, args)
        return rows[0] if rows else None
