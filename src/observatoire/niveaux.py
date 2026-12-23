"""Take profit et stop loss SIMULES : fixes a la publication, juges ensuite sur les clotures.

Ce sont des reperes pour noter les previsions. Rien ici ne passe d'ordre.
"""

from __future__ import annotations

from datetime import date, datetime

from observatoire.evaluate import MAX_WAIT_DAYS, unusable
from observatoire.sources import Observation

# En multiples de la volatilite attendue sur l'horizon. Objectif et stop sont a egale distance :
# un objectif proche et un stop lointain gagneraient souvent sans que la prevision soit bonne.
# Au hasard, ces largeurs donnent environ 50 % de gains (hausse, baisse) et 55 % (neutre).
TARGET_SIGMA = 1.5
CORRIDOR_SIGMA = 1.0


def levels(scenario: str, range_pct: float) -> dict:
    """Distances en % du cours de reference. Neutre : un stop de chaque cote, pas d'objectif."""
    if scenario == "flat":
        return {"tp_pct": None, "sl_pct": round(CORRIDOR_SIGMA * range_pct, 3)}
    wide = round(TARGET_SIGMA * range_pct, 3)
    return {"tp_pct": wide, "sl_pct": wide}


def with_levels(row: dict) -> dict:
    """Ajoute les niveaux en cours reel. Les tout premiers avis (23/12/2026) ont ete publies sans
    niveaux : on applique la meme formule a leur volatilite figee, et on le signale."""
    late = row.get("sl_pct") is None
    out = {**row, **(levels(row["scenario"], row["range_pct"]) if late else {}),
           "levels_late": late}
    ref, sl = row["ref_value"], out["sl_pct"] / 100
    if row["scenario"] == "flat":
        return {**out, "tp": None, "sl": None, "low": ref * (1 - sl), "high": ref * (1 + sl)}
    side = 1 if row["scenario"] == "up" else -1
    return {**out, "tp": ref * (1 + side * out["tp_pct"] / 100), "sl": ref * (1 - side * sl),
            "low": None, "high": None}


def close(pred: dict, obs: Observation | None, now: datetime) -> tuple[dict | None, str]:
    """Premier niveau atteint en cloture ; sinon sens du mouvement a l'echeance."""
    why = unusable(pred, obs)
    if why:
        return None, why
    p = with_levels(pred)
    due = date.fromisoformat(p["due_date"])
    side = {"up": 1, "down": -1, "flat": 0}[p["scenario"]]

    def result(day: date, value: float, ret: float, reason: str, won: bool) -> tuple[dict, str]:
        return {"prediction_id": p["id"], "closed_at": now.isoformat(), "source": obs.source,
                "exit_date": day.isoformat(), "exit_value": value, "exit_pct": round(ret, 4),
                "reason": reason, "won": int(won)}, ""

    for day, value in obs.points:
        if day <= date.fromisoformat(p["ref_date"]):
            continue
        if (day - due).days > MAX_WAIT_DAYS:
            return None, "Pas de clôture proche de l'échéance."
        ret = (value / p["ref_value"] - 1) * 100
        if side == 0 and abs(ret) >= p["sl_pct"]:
            return result(day, value, ret, "sl", False)
        if side and ret * side >= p["tp_pct"]:
            return result(day, value, ret, "tp", True)
        if side and ret * side <= -p["sl_pct"]:
            return result(day, value, ret, "sl", False)
        if day >= due:
            return result(day, value, ret, "horizon", side == 0 or ret * side > 0)
    return None, "Horizon non atteint."
