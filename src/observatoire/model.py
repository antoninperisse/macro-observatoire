"""Le modele : des regles simples, lisibles et figees par version.

Il ne predit pas un prix. Il classe chaque marche en haussier / neutre / baissier, la zone
neutre etant definie AVANT de connaitre le resultat, a partir de la volatilite recente.
Toute modification des regles doit incrementer MODEL_VERSION.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import asdict, dataclass

from observatoire.catalog import ASSETS, Asset
from observatoire.sources import Points

MODEL_VERSION = "regles-1"
TAIL = 75  # nombre de points conserves et fournis au modele
MIN_POINTS = 61
THRESHOLD = 0.20
NEUTRAL_SIGMA = 0.5
LABELS = {"up": "haussier", "flat": "neutre", "down": "baissier"}


@dataclass
class Signal:
    id: str
    label: str
    value: float | None  # -1 (defavorable) a +1 (favorable) ; None = donnee manquante
    weight: float
    text: str


@dataclass
class Forecast:
    asset_id: str
    scenario: str
    score: float
    confidence: str
    coverage: float
    agreement: float
    band_pct: float
    range_pct: float
    rationale: str
    signals: list[dict]


def fr(x: float, digits: int = 1, sign: bool = False) -> str:
    s = f"{x:+.{digits}f}" if sign else f"{x:.{digits}f}"
    return s.replace(".", ",").replace("-", "−")


def _clip(x: float) -> float:
    return max(-1.0, min(1.0, x))


def _values(points: Points | None) -> list[float]:
    return [v for _, v in points] if points else []


def daily_vol(values: list[float]) -> float:
    rets = [math.log(b / a) for a, b in zip(values[-61:], values[-60:], strict=False)]
    return statistics.stdev(rets)


def rsi(values: list[float], n: int = 14) -> float:
    diffs = [b - a for a, b in zip(values[-n - 1:], values[-n:], strict=False)]
    gain = sum(d for d in diffs if d > 0)
    loss = -sum(d for d in diffs if d < 0)
    return 100.0 if loss == 0 and gain > 0 else 50.0 if gain == loss else 100 * gain / (gain + loss)


def technical_signals(values: list[float]) -> list[Signal]:
    vol = max(daily_vol(values), 1e-6)
    last = values[-1]
    gap = last / statistics.fmean(values[-50:]) - 1
    mom = last / values[-21] - 1
    r = rsi(values)
    stretched = -_clip((r - 70) / 15) if r > 70 else _clip((30 - r) / 15) if r < 30 else 0.0
    side = "au-dessus" if gap >= 0 else "en dessous"
    zone = ("hausse récente très étirée" if r > 70 else "baisse récente très étirée" if r < 30
            else "pas d'excès récent")
    return [
        Signal("trend", "Tendance", math.tanh(gap / (vol * math.sqrt(25))), 0.30,
               f"Cours {fr(abs(gap) * 100)} % {side} de sa moyenne à 50 séances"),
        Signal("momentum", "Élan", math.tanh(mom / (vol * math.sqrt(20))), 0.25,
               f"Variation de {fr(mom * 100, sign=True)} % sur 20 séances"),
        Signal("stretch", "Excès", stretched, 0.15, f"RSI à {r:.0f} : {zone}"),
    ]


def macro_readings(macro: dict[str, Points]) -> dict[str, tuple[float | None, str]]:
    """Lecture brute de chaque facteur, independante des marches. Positif = la grandeur monte
    (ou, pour le VIX, la tension est superieure a la normale)."""
    out: dict[str, tuple[float | None, str]] = {}

    vix = _values(macro.get("vix"))
    if len(vix) >= 50:
        gap = vix[-1] / statistics.fmean(vix[-50:]) - 1
        where = "au-dessus" if gap > 0 else "en dessous"
        out["vix"] = (_clip(gap * 2.5),
                      f"VIX à {fr(vix[-1])}, {where} de sa moyenne à 50 séances")
    y10 = _values(macro.get("us10y"))
    if len(y10) >= 21:
        ch = y10[-1] - y10[-21]
        out["us10y"] = (_clip(ch / 0.40),
                        f"Taux US 10 ans à {fr(y10[-1], 2)} % ({fr(ch, 2, True)} pt sur 20 séances)")
    y3 = _values(macro.get("us3m"))
    if y10 and y3:
        slope = y10[-1] - y3[-1]
        shape = "inversée" if slope < 0 else "positive"
        out["curve"] = (_clip(slope / 1.5), f"Pente 10 ans − 3 mois {shape} ({fr(slope, 2, True)} pt)")
    for key, name in (("us_cpi", "Inflation US"), ("ea_hicp", "Inflation zone euro"),
                      ("us_unemp", "Chômage US")):
        v = _values(macro.get(key))
        if len(v) >= 4:
            ch = v[-1] - v[-4]
            scale = 0.4 if key == "us_unemp" else 0.6
            out[key] = (_clip(ch / scale), f"{name} à {fr(v[-1])} % ({fr(ch, 1, True)} pt sur 3 relevés)")
    ecb = _values(macro.get("ecb_rate"))
    if ecb and y3:
        diff = ecb[-1] - y3[-1]
        out["carry"] = (_clip(diff / 2.5),
                        f"Écart de taux courts zone euro − US de {fr(diff, 2, True)} pt")
    return out


# Sens suppose de chaque facteur par famille de marche : (facteur, sens, poids).
# Ce sont des HYPOTHESES, pas des lois : c'est precisement ce que l'historique doit tester.
RULES: dict[str, list[tuple[str, int, float]]] = {
    "equity": [("vix", -1, 0.12), ("us10y", -1, 0.08), ("curve", 1, 0.05), ("us_unemp", -1, 0.05)],
    "bond": [("us10y", -1, 0.12), ("us_cpi", -1, 0.10), ("us_unemp", 1, 0.08)],
    "eurusd": [("us10y", -1, 0.12), ("carry", 1, 0.10), ("ea_hicp", 1, 0.08)],
    "gold": [("us10y", -1, 0.12), ("us_cpi", 1, 0.08), ("vix", 1, 0.10)],
    "oil": [("vix", -1, 0.12), ("us_unemp", -1, 0.10), ("curve", 1, 0.08)],
    "crypto": [("vix", -1, 0.16), ("us10y", -1, 0.14)],
}
FACTOR_NAMES = {"vix": "Volatilité", "us10y": "Taux longs US", "curve": "Courbe des taux",
                "us_cpi": "Inflation US", "ea_hicp": "Inflation zone euro",
                "us_unemp": "Emploi US", "carry": "Écart de taux"}


def horizon_sessions(asset: Asset, horizon_days: int) -> float:
    return float(horizon_days) if asset.all_week else max(1.0, horizon_days * 5 / 7)


def forecast(asset_id: str, points: Points, macro: dict[str, Points], horizon: int) -> Forecast:
    asset = ASSETS[asset_id]
    values = _values(points[-TAIL:])
    if len(values) < MIN_POINTS:
        raise ValueError("Historique trop court pour cette analyse.")
    signals = technical_signals(values)
    readings = macro_readings({k: v[-TAIL:] for k, v in macro.items()})
    for key, sense, weight in RULES[asset.kind]:
        value, text = readings.get(key, (None, "Donnée indisponible ou périmée"))
        signals.append(Signal(key, FACTOR_NAMES[key],
                              None if value is None else sense * value, weight, text))

    known = [s for s in signals if s.value is not None]
    weight = sum(s.weight for s in known)
    net = sum(s.value * s.weight for s in known)
    gross = sum(abs(s.value) * s.weight for s in known)
    score = net / weight
    coverage = weight / sum(s.weight for s in signals)
    agreement = abs(net) / gross if gross else 0.0
    scenario = "up" if score >= THRESHOLD else "down" if score <= -THRESHOLD else "flat"

    if scenario == "flat":
        level = 1 if abs(score) < THRESHOLD / 2 else 0
    else:
        level = 2 if abs(score) >= 0.45 and agreement >= 0.8 else 1 if abs(score) >= 0.30 else 0
    if coverage < 0.85:
        level = max(0, level - 1)
    confidence = ("faible", "moyenne", "élevée")[level]

    sigma = daily_vol(values) * math.sqrt(horizon_sessions(asset, horizon)) * 100
    ranked = sorted(known, key=lambda s: -abs(s.value * s.weight))
    if scenario == "flat":
        pro = next((s for s in ranked if s.value > 0.05), None)
        con = next((s for s in ranked if s.value < -0.05), None)
        parts = [s.text for s in (pro, con) if s]
        rationale = ("Signaux qui se compensent. " if len(parts) == 2 else "Signaux trop faibles. ")
        rationale += " ; ".join(parts) + ("." if parts else "")
    else:
        sign = 1 if scenario == "up" else -1
        parts = [s.text for s in ranked if s.value * sign > 0.05][:2]
        rationale = " ; ".join(parts) + "."
        against = next((s for s in ranked if s.value * sign < -0.1), None)
        if against:
            rationale += f" À l'inverse : {against.text}."
    return Forecast(asset_id, scenario, round(score, 4), confidence, round(coverage, 3),
                    round(agreement, 3), round(NEUTRAL_SIGMA * sigma, 3), round(sigma, 3),
                    rationale, [asdict(s) for s in signals])


def daily_view(forecasts: list[Forecast], macro: dict[str, Points], horizon: int) -> dict:
    """Synthese du jour, du point de vue des actifs risques."""
    readings = macro_readings({k: v[-TAIL:] for k, v in macro.items()})
    good, bad = [], []
    for key, sense in (("vix", -1), ("us10y", -1), ("curve", 1), ("us_cpi", -1),
                       ("ea_hicp", -1), ("us_unemp", -1)):
        if key in readings and abs(readings[key][0]) >= 0.1:
            (good if readings[key][0] * sense > 0 else bad).append(readings[key][1])
    risky = [f for f in forecasts if ASSETS[f.asset_id].kind in ("equity", "crypto", "oil")]
    if risky:
        above = sum(1 for f in risky if f.signals[0]["value"] > 0)
        text = f"{above} actif(s) risqué(s) sur {len(risky)} au-dessus de leur moyenne à 50 séances"
        (good if above * 2 > len(risky) else bad).append(text)

    n = {s: [ASSETS[f.asset_id].name for f in forecasts if f.scenario == s] for s in LABELS}

    def group(s: str, word: str) -> str:
        return f"{word} pour {', '.join(n[s])}" if n[s] else ""

    parts = [p for p in (group("up", "plutôt haussier"), group("down", "plutôt baissier"),
                         group("flat", "neutre")) if p]
    delta = len(good) - len(bad)
    tone = ("Contexte macro plutôt porteur" if delta >= 2 else
            "Contexte macro plutôt défavorable" if delta <= -2 else "Contexte macro partagé")
    span = "24 heures" if horizon == 1 else f"{horizon} jours"
    order = ["faible", "moyenne", "élevée"]
    levels = sorted(order.index(f.confidence) for f in forecasts)
    return {
        "summary": f"{tone} pour les actifs risqués. À {span}, le scénario retenu est "
                   + " ; ".join(parts) + ".",
        "favorable": good, "unfavorable": bad,
        "confidence": order[levels[(len(levels) - 1) // 2]],
    }
