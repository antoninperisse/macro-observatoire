"""Collecte des donnees observees. Une source en panne leve SourceError : jamais de valeur
inventee, jamais de repli silencieux vers la demonstration."""

from __future__ import annotations

import csv
import io
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from observatoire.catalog import SERIES, SOURCES, SeriesDef

TIMEOUT = httpx.Timeout(15.0, connect=8.0)
HEADERS = {"User-Agent": "Mozilla/5.0 (macro-observatoire)"}

Points = list[tuple[date, float]]


class SourceError(Exception):
    """Message lisible, destine a l'ecran."""


@dataclass
class Observation:
    series_id: str
    source: str
    url: str
    fetched_at: datetime
    points: Points = field(default_factory=list)
    error: str | None = None

    @property
    def last_date(self) -> date | None:
        return self.points[-1][0] if self.points else None

    def status(self, now: datetime) -> str:
        """ok | stale | error"""
        if self.error or not self.points:
            return "error"
        age = (now.date() - self.points[-1][0]).days
        return "stale" if age > SERIES[self.series_id].max_age_days else "ok"


def _get(
    client: httpx.Client, url: str, headers: dict | None = None, **params: str
) -> httpx.Response:
    for attempt in (1, 2):
        try:
            resp = client.get(url, params=params or None, headers=headers)
            if resp.status_code < 400:
                return resp
            if resp.status_code != 429 and resp.status_code < 500:
                raise SourceError(f"Réponse refusée par la source (HTTP {resp.status_code}).")
            problem = f"Source momentanément indisponible (HTTP {resp.status_code})."
        except httpx.TimeoutException:
            problem = "La source n'a pas répondu à temps."
        except httpx.HTTPError:
            problem = "Connexion à la source impossible."
        if attempt == 1:
            time.sleep(1.5)
    raise SourceError(problem)


# -- Lecture des formats (fonctions pures, testables sans reseau) ---------


def parse_yahoo(payload: dict, now: datetime) -> Points:
    """Ne garde que les seances TERMINEES : une seance en cours n'est pas une cloture."""
    result = payload["chart"]["result"][0]
    meta = result["meta"]
    tz = ZoneInfo(meta["exchangeTimezoneName"])
    today = now.astimezone(tz).date()
    end_ts = meta.get("currentTradingPeriod", {}).get("regular", {}).get("end")
    # 20 min de marge : les cours publics peuvent etre differes.
    today_closed = False
    if end_ts:
        end = datetime.fromtimestamp(end_ts, tz)
        today_closed = end.date() == today and now >= end + timedelta(minutes=20)
    market_ts = meta.get("regularMarketTime")
    market_day = datetime.fromtimestamp(market_ts, tz).date() if market_ts else None

    closes: dict[date, float] = {}
    quote = result["indicators"]["quote"][0].get("close", [])
    for ts, close in zip(result.get("timestamp", []), quote, strict=False):
        day = datetime.fromtimestamp(ts, tz).date()
        if day > today or (day == today and not today_closed):
            continue
        if close is None and day == market_day:
            # Yahoo laisse parfois vide la derniere barre alors que le cours officiel de
            # cette meme seance terminee figure deja dans l'en-tete.
            close = meta.get("regularMarketPrice")
        if close is not None:
            closes[day] = float(close)
    return sorted(closes.items())


def parse_ecb(text: str) -> Points:
    out: Points = []
    for row in csv.DictReader(io.StringIO(text)):
        if not row.get("OBS_VALUE"):
            continue
        period = row["TIME_PERIOD"]
        day = date.fromisoformat(period if len(period) == 10 else period + "-01")
        out.append((day if len(period) == 10 else _month_end(day), float(row["OBS_VALUE"])))
    return sorted(out)


def parse_treasury(text: str, column: str) -> Points:
    out: Points = []
    for row in csv.DictReader(io.StringIO(text)):
        if row.get(column):
            out.append((datetime.strptime(row["Date"], "%m/%d/%Y").date(), float(row[column])))
    return sorted(out)


def parse_bls(payload: dict) -> Points:
    if payload.get("status") != "REQUEST_SUCCEEDED":
        raise SourceError("Requête refusée par le BLS (quota quotidien probablement atteint).")
    out: Points = []
    for item in payload["Results"]["series"][0]["data"]:
        try:
            value = float(item["value"])
            month = int(item["period"][1:])
        except ValueError:
            continue  # mois non publie, note "-"
        if 1 <= month <= 12:
            out.append((_month_end(date(int(item["year"]), month, 1)), value))
    return sorted(out)


def parse_coingecko(payload: dict) -> Points:
    """Le point date de minuit UTC est la cloture de la veille ; le dernier point (cours en
    direct) est ignore."""
    out: dict[date, float] = {}
    for ms, price in payload["prices"]:
        if ms % 86_400_000 == 0:
            out[datetime.fromtimestamp(ms / 1000, UTC).date() - timedelta(days=1)] = float(price)
    return sorted(out.items())


def parse_frankfurter(payload: dict, currency: str) -> Points:
    return sorted((date.fromisoformat(d), float(r[currency])) for d, r in payload["rates"].items())


def _month_end(first: date) -> date:
    return (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def year_on_year(points: Points) -> Points:
    by_month = {(d.year, d.month): v for d, v in points}
    return [
        (d, round((v / by_month[d.year - 1, d.month] - 1) * 100, 2))
        for d, v in points
        if (d.year - 1, d.month) in by_month
    ]


# -- Appels reseau --------------------------------------------------------


def _fetch(client: httpx.Client, s: SeriesDef, now: datetime) -> tuple[Points, str]:
    if s.source == "yahoo":
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{s.code}"
        points = parse_yahoo(_get(client, url, range="1y", interval="1d").json(), now)
        return points, f"https://finance.yahoo.com/quote/{s.code}"
    if s.source == "frankfurter":
        base, _, quote = s.code.partition("/")
        start = (now.date() - timedelta(days=365)).isoformat()
        url = f"https://api.frankfurter.dev/v1/{start}.."
        points = parse_frankfurter(_get(client, url, base=base, symbols=quote).json(), quote)
        page = f"eurofxref-graph-{quote.lower()}.en.html"
        return points, (
            "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/"
            f"euro_reference_exchange_rates/html/{page}")
    if s.source == "ecb":
        n = "24" if s.max_age_days > 60 else "130"
        url = f"https://data-api.ecb.europa.eu/service/data/{s.code}"
        # La BCE sert parfois une version compressee vieille d'un jour : on demande l'autre.
        plain = {"Accept-Encoding": "identity"}
        points = parse_ecb(_get(client, url, plain, format="csvdata", lastNObservations=n).text)
        dataset, _, key = s.code.partition("/")
        return points, f"https://data.ecb.europa.eu/data/datasets/{dataset}/{dataset}.{key}"
    if s.source == "treasury":
        base = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
        points = []
        # En debut d'annee, le fichier annuel est trop court : on lit aussi le precedent.
        years = [now.year - 1, now.year] if now.month <= 4 else [now.year]
        for year in years:
            resp = _get(
                client, f"{base}daily-treasury-rates.csv/{year}/all",
                type="daily_treasury_yield_curve", field_tdr_date_value=str(year), _format="csv",
            )
            points += parse_treasury(resp.text, s.code)
        return points, base + "TextView?type=daily_treasury_yield_curve"
    if s.source == "bls":
        url = f"https://api.bls.gov/publicAPI/v1/timeseries/data/{s.code}"
        points = parse_bls(_get(client, url).json())
        if s.id == "us_cpi":
            points = year_on_year(points)
        return points, f"https://data.bls.gov/timeseries/{s.code}"
    if s.source == "coingecko":
        url = f"https://api.coingecko.com/api/v3/coins/{s.code}/market_chart"
        points = parse_coingecko(_get(client, url, vs_currency="usd", days="365").json())
        return points, f"https://www.coingecko.com/en/coins/{s.code}"
    raise SourceError("Source inconnue.")


def fetch_one(client: httpx.Client, series_id: str, now: datetime) -> Observation:
    s = SERIES[series_id]
    obs = Observation(series_id, SOURCES[s.source]["name"], "", now)
    try:
        obs.points, obs.url = _fetch(client, s, now)
        if not obs.points:
            obs.error = "La source n'a renvoyé aucune valeur."
    except SourceError as exc:
        obs.error = str(exc)
    except (KeyError, ValueError, TypeError, IndexError):
        obs.error = "Format de réponse inattendu : la source a peut-être changé."
    return obs


def fetch_live(
    ids: list[str], enabled: list[str], now: datetime,
    client_factory: Callable[[], httpx.Client] | None = None,
) -> dict[str, Observation]:
    make = client_factory or (
        lambda: httpx.Client(timeout=TIMEOUT, headers=HEADERS, follow_redirects=True)
    )
    active = [i for i in ids if SERIES[i].source in enabled]
    with make() as client, ThreadPoolExecutor(max_workers=6) as pool:
        out = {o.series_id: o for o in pool.map(lambda i: fetch_one(client, i, now), active)}
    for i in ids:
        if i not in out:
            name = SOURCES[SERIES[i].source]["name"]
            out[i] = Observation(i, name, "", now, error="Source désactivée dans la configuration.")
    return out
