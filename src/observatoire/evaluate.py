"""Comparaison d'une prevision a ce qui s'est reellement passe."""

from __future__ import annotations

from datetime import date, datetime

from observatoire.sources import Observation

MAX_WAIT_DAYS = 6       # au-dela, la cloture trouvee n'est plus celle de l'horizon
MAX_REVISION_PCT = 2.0  # le cours de reference a change (division, revision) : non verifiable


def classify(return_pct: float, band_pct: float) -> str:
    return "up" if return_pct > band_pct else "down" if return_pct < -band_pct else "flat"


def gap_to_scenario(scenario: str, ret: float, band: float) -> float:
    """Distance signee, en points de %, entre le resultat et la zone annoncee (0 = dedans)."""
    if scenario == "up":
        return min(0.0, ret - band)
    if scenario == "down":
        return max(0.0, ret + band)
    return ret - band if ret > band else ret + band if ret < -band else 0.0


def unusable(pred: dict, obs: Observation | None) -> str:
    """Pourquoi les donnees ne permettent pas de juger cette prevision ("" si elles suffisent)."""
    if obs is None or obs.error or not obs.points:
        return "Résultat indisponible à la source."
    if obs.source != pred["source"]:
        return "Source différente de celle de la prévision."
    ref_now = dict(obs.points).get(date.fromisoformat(pred["ref_date"]))
    if ref_now is None:
        return "Cours de référence absent de la source : comparaison impossible."
    if abs(ref_now / pred["ref_value"] - 1) * 100 > MAX_REVISION_PCT:
        return "Cours de référence révisé par la source : comparaison non fiable."
    return ""


def evaluate(pred: dict, obs: Observation | None, now: datetime) -> tuple[dict | None, str]:
    """Renvoie (evaluation, raison). Sans donnee probante : None et la raison."""
    due = date.fromisoformat(pred["due_date"])
    if now.date() <= due:
        return None, "Horizon non atteint."
    why = unusable(pred, obs)
    if why:
        return None, why
    found = next(((d, v) for d, v in obs.points if d >= due), None)
    if found is None:
        return None, "Clôture d'échéance pas encore publiée."
    if (found[0] - due).days > MAX_WAIT_DAYS:
        return None, "Pas de clôture proche de l'échéance."
    ret = (found[1] / pred["ref_value"] - 1) * 100
    realized = classify(ret, pred["band_pct"])
    return {
        "prediction_id": pred["id"], "evaluated_at": now.isoformat(), "source": obs.source,
        "result_date": found[0].isoformat(), "result_value": found[1],
        "return_pct": round(ret, 4), "realized": realized,
        "confirmed": int(realized == pred["scenario"]),
        "gap_pct": round(gap_to_scenario(pred["scenario"], ret, pred["band_pct"]), 4),
    }, ""


def statistics(rows: list[dict]) -> dict:
    """`rows` : previsions evaluees et comptabilisees."""
    def rate(sub: list[dict]) -> dict:
        hits = sum(r["confirmed"] for r in sub)
        return {"n": len(sub), "hits": hits, "rate": hits / len(sub) if sub else None}

    def by(key: str) -> dict:
        return {k: rate([r for r in rows if r[key] == k]) for k in sorted({r[key] for r in rows})}

    scen = ("up", "flat", "down")
    return {
        **rate(rows),
        "always_flat": sum(r["realized"] == "flat" for r in rows) / len(rows) if rows else None,
        "mean_abs_gap": sum(abs(r["gap_pct"]) for r in rows) / len(rows) if rows else None,
        "by_asset": by("asset_id"), "by_confidence": by("confidence"),
        "matrix": {p: {r: sum(x["scenario"] == p and x["realized"] == r for x in rows)
                       for r in scen} for p in scen},
    }
