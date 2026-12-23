"""Suivi jour par jour : gagnees, perdues, et couleur a la majorite.

Tout est calcule a la lecture, a partir des previsions et des resultats enregistres. Rien n'est
stocke ici, donc rien ne peut contredire l'historique.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo

from observatoire.evaluate import MAX_REVISION_PCT, MAX_WAIT_DAYS
from observatoire.niveaux import CORRIDOR_SIGMA, TARGET_SIGMA, with_levels
from observatoire.store import Store

RULE = {"target_sigma": TARGET_SIGMA, "corridor_sigma": CORRIDOR_SIGMA,
        "max_wait_days": MAX_WAIT_DAYS, "max_revision_pct": MAX_REVISION_PCT}

_SQL = """
SELECT p.id, p.run_id, p.asset_id, p.source, p.ref_date, p.ref_value, p.due_date, p.horizon_days,
       p.scenario, p.confidence, p.band_pct, p.range_pct, p.rationale, p.tp_pct, p.sl_pct,
       r.issued_at, r.timezone, b.url, b.fetched_at,
       o.closed_at, o.source result_source, o.exit_date, o.exit_value, o.exit_pct, o.reason, o.won
FROM predictions p JOIN runs r ON r.id = p.run_id
LEFT JOIN observations b ON b.run_id = p.run_id AND b.series_id = p.asset_id
LEFT JOIN outcomes o ON o.prediction_id = p.id
ORDER BY r.issued_at, p.id
"""


def verdict(row: dict, today: date) -> tuple[str, str]:
    """(won | lost | pending, raison de l'attente)."""
    if row["closed_at"]:
        return ("won" if row["won"] else "lost"), ""
    if date.fromisoformat(row["due_date"]) >= today:
        return "pending", "horizon"
    return "pending", "data"


def tally(rows: list[dict]) -> dict:
    n = Counter(r["verdict"] for r in rows)
    closed = n["won"] + n["lost"]
    return {"won": n["won"], "lost": n["lost"], "pending": n["pending"],
            "rate": n["won"] / closed if closed else None}


def color(t: dict) -> str:
    """Majorite absolue des previsions du jour : une fois acquise, elle ne peut plus changer."""
    total = t["won"] + t["lost"] + t["pending"]
    return "green" if t["won"] * 2 > total else "red" if t["lost"] * 2 > total else "gray"


def month_view(store: Store, month: str | None, now: datetime, timezone: str) -> dict:
    today = now.astimezone(ZoneInfo(timezone)).date()
    month = month or today.isoformat()[:7]
    if not re.fullmatch(r"[12]\d{3}-(0[1-9]|1[0-2])", month):
        raise ValueError("Mois attendu au format AAAA-MM.")
    rows = [with_levels(r) for r in store.query(_SQL)]
    by_day, by_close = set(), set()
    for r in rows:
        r["verdict"], r["wait"] = verdict(r, now.date())
        # Le jour est celui de la publication, dans le fuseau en vigueur a ce moment-la.
        issued = datetime.fromisoformat(r["issued_at"]).astimezone(ZoneInfo(r["timezone"]))
        r["day"] = issued.date().isoformat()
        # Une seule prevision par marche et par jour, la premiere : relancer l'analyse ne donne
        # pas une seconde chance.
        key = (r["day"], r["asset_id"])
        r["repeat"] = key in by_day
        by_day.add(key)
        # Le week-end, la cloture de reference reste celle du vendredi : elle ne compte qu'une
        # fois dans le taux de reussite.
        key = (r["asset_id"], r["ref_date"], r["horizon_days"])
        r["counted"] = not r["repeat"] and key not in by_close
        if r["counted"]:
            by_close.add(key)

    days: dict[str, dict] = {}
    for r in rows:
        if r["day"].startswith(month):
            days.setdefault(r["day"], {"rows": []})["rows"].append(r)
    for d in days.values():
        d.update(tally([r for r in d["rows"] if not r["repeat"]]))
        d["color"] = color(d)
    counted = [r for r in rows if r["counted"]]
    return {
        "month": month, "today": today.isoformat(), "days": days, "rule": RULE,
        "first_month": min([r["day"][:7] for r in rows], default=today.isoformat()[:7]),
        "last_month": today.isoformat()[:7],
        "total": tally(counted),
        "month_total": tally([r for r in counted if r["day"].startswith(month)]),
    }
