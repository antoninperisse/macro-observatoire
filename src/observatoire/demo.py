"""Donnees FICTIVES, deterministes, base 100. Elles vivent dans une base separee (demo.db) et ne
se melangent jamais aux donnees reelles."""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta
from functools import lru_cache

from observatoire.catalog import ASSETS, MACROS
from observatoire.sources import Observation, Points, _month_end

SOURCE = "Démonstration (données fictives)"
START = date(2025, 1, 1)
_VOL = {"equity": 0.009, "bond": 0.004, "eurusd": 0.004, "gold": 0.010, "oil": 0.018,
        "crypto": 0.025}
_LEVEL = {"vix": 18.0, "us10y": 4.0, "us3m": 3.8, "us_cpi": 2.8, "us_unemp": 4.2,
          "ea_hicp": 2.2, "ecb_rate": 2.0}


@lru_cache(maxsize=64)
def _path(series_id: str, end: date) -> tuple[tuple[date, float], ...]:
    out: Points = []
    rng = random.Random(f"demo-{series_id}")
    day = START
    if series_id in ASSETS:
        asset, value, drift = ASSETS[series_id], 100.0, 0.0
        while day <= end:
            if asset.all_week or day.weekday() < 5:
                drift = 0.97 * drift + rng.gauss(0, 0.0004)
                value *= 1 + drift + rng.gauss(0, _VOL[asset.kind])
                out.append((day, round(value, 4)))
            day += timedelta(days=1)
        return tuple(out)
    level = value = _LEVEL[series_id]
    while day <= end:
        monthly = MACROS[series_id].monthly
        if (day == _month_end(day.replace(day=1))) if monthly else day.weekday() < 5:
            value += 0.03 * (level - value) + rng.gauss(0, level * (0.05 if monthly else 0.02))
            out.append((day, round(value, 2)))
        day += timedelta(days=1)
    return tuple(out)


def fetch_demo(ids: list[str], now: datetime) -> dict[str, Observation]:
    out = {}
    for i in ids:
        # Une publication mensuelle arrive avec retard : on le simule aussi.
        lag = 14 if i in MACROS and MACROS[i].monthly else 1
        limit = now.date() - timedelta(days=lag)
        points = [p for p in _path(i, date(now.year + 1, 1, 1)) if p[0] <= limit]
        out[i] = Observation(i, SOURCE, "", now, points)
    return out
