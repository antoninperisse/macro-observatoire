"""Historique transportable : un petit fichier JSON par evenement, jamais reecrit.

La base SQLite ne se fusionne pas entre deux machines ; ces fichiers, si. Exporter puis importer
est sans effet la deuxieme fois.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from observatoire.store import Store

_TECHNICAL = ("id", "run_id", "counted", "prediction_id")


class HistoryError(Exception):
    """Fichier d'historique illisible ; le message est affichable."""


def _name(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ.json")


def _clean(row: dict) -> dict:
    return {k: v for k, v in row.items() if k not in _TECHNICAL}


def _write(path: Path, content: object) -> int:
    if path.exists():
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(content, ensure_ascii=False) + "\n", "utf-8", newline="\n")
    tmp.replace(path)
    return 1


def export_history(store: Store, root: Path) -> int:
    """Ajoute les fichiers manquants. Renvoie le nombre de fichiers crees."""
    new = 0
    for run in store.query("SELECT * FROM runs ORDER BY id"):
        rid = (run["id"],)
        obs = store.query("SELECT * FROM observations WHERE run_id=? ORDER BY id", rid)
        preds = store.query("SELECT * FROM predictions WHERE run_id=? ORDER BY id", rid)
        new += _write(root / "avis" / _name(run["issued_at"]), {
            "run": _clean(run), "observations": [_clean(o) for o in obs],
            "predictions": [_clean(p) for p in preds]})

    batches: dict[str, list[dict]] = {}
    for e in store.query("SELECT e.*, p.asset_id, r.issued_at run FROM evaluations e "
                         "JOIN predictions p ON p.id=e.prediction_id "
                         "JOIN runs r ON r.id=p.run_id ORDER BY e.id"):
        batches.setdefault(e["evaluated_at"], []).append(_clean(e))
    for at, rows in batches.items():
        new += _write(root / "verifications" / _name(at), rows)

    batches = {}
    for o in store.query("SELECT o.*, p.asset_id, r.issued_at run FROM outcomes o "
                         "JOIN predictions p ON p.id=o.prediction_id "
                         "JOIN runs r ON r.id=p.run_id ORDER BY o.id"):
        batches.setdefault(o["closed_at"], []).append(_clean(o))
    for at, rows in batches.items():
        new += _write(root / "resultats" / _name(at), rows)

    for n in store.query("SELECT n.*, r.issued_at run FROM notifications n "
                         "JOIN runs r ON r.id=n.run_id WHERE n.kind='daily' ORDER BY n.id"):
        new += _write(root / "notifications" / _name(n["at"]), _clean(n))
    return new


def _files(root: Path, kind: str):
    for path in sorted((root / kind).glob("*.json")):
        try:
            yield json.loads(path.read_text("utf-8"))
        except (OSError, ValueError) as exc:
            raise HistoryError(f"Fichier d'historique illisible : {kind}/{path.name}") from exc


def import_history(store: Store, root: Path) -> dict:
    """Ajoute a la base ce qui lui manque, sans rien modifier d'existant."""
    added = {"runs": 0, "evaluations": 0, "outcomes": 0, "notifications": 0}
    runs = {r["issued_at"]: r["id"] for r in store.query("SELECT id, issued_at FROM runs")}
    keys = {r["schedule_key"] for r in store.query("SELECT schedule_key FROM runs")}
    try:
        for item in _files(root, "avis"):
            run = item["run"]
            if run["issued_at"] in runs:
                continue
            if run["schedule_key"] in keys:  # le PC a aussi fait l'analyse planifiee ce jour-la
                run = {**run, "schedule_key": None}
            keys.add(run["schedule_key"])
            runs[run["issued_at"]] = store.save_run(run, item["observations"], item["predictions"])
            added["runs"] += 1

        preds = {(p["run_id"], p["asset_id"]): p["id"]
                 for p in store.query("SELECT id, run_id, asset_id FROM predictions")}
        for folder, table in (("verifications", "evaluations"), ("resultats", "outcomes")):
            done = {e["prediction_id"] for e in store.query(f"SELECT prediction_id FROM {table}")}
            for rows in _files(root, folder):
                for e in rows:
                    pid = preds.get((runs.get(e["run"]), e["asset_id"]))
                    if pid is None or pid in done:
                        continue
                    store.add(table, {"prediction_id": pid, **{
                        k: v for k, v in e.items() if k not in ("run", "asset_id")}})
                    done.add(pid)
                    added[table] += 1

        sent = {(n["run_id"], n["at"]) for n in store.query("SELECT run_id, at FROM notifications")}
        for n in _files(root, "notifications"):
            rid = runs.get(n["run"])
            if rid is None or (rid, n["at"]) in sent:
                continue
            store.add("notifications", {"run_id": rid, "at": n["at"], "kind": n["kind"],
                                        "ok": n["ok"], "message": n["message"]})
            added["notifications"] += 1
    except (KeyError, TypeError) as exc:
        raise HistoryError("Fichier d'historique incomplet.") from exc
    return added
