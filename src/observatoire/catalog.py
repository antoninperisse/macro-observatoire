"""Marches et indicateurs suivis. Ajouter un marche = ajouter une ligne ici."""

from __future__ import annotations

from dataclasses import dataclass

SOURCES = {
    "yahoo": {
        "name": "Yahoo Finance",
        "note": "Accès public non officiel, sans garantie de disponibilité.",
    },
    "frankfurter": {
        "name": "BCE via Frankfurter",
        "note": "Taux de change de référence de la BCE, sans clé.",
    },
    "ecb": {
        "name": "Banque centrale européenne",
        "note": "Données officielles, sans clé. Service parfois lent.",
    },
    "treasury": {"name": "Trésor américain", "note": "Données officielles, sans clé."},
    "bls": {
        "name": "Bureau of Labor Statistics",
        "note": "Données officielles, sans clé, environ 25 requêtes par jour.",
    },
    "coingecko": {"name": "CoinGecko", "note": "Accès public sans clé, débit limité."},
}


@dataclass(frozen=True)
class SeriesDef:
    id: str
    name: str
    source: str
    code: str
    unit: str
    decimals: int
    max_age_days: int  # au-dela, la donnee est declaree perimee


@dataclass(frozen=True)
class Asset(SeriesDef):
    category: str = ""
    kind: str = ""  # famille de regles macro appliquee par le modele
    all_week: bool = False


@dataclass(frozen=True)
class Macro(SeriesDef):
    monthly: bool = False


ASSETS: dict[str, Asset] = {
    a.id: a
    for a in [
        Asset("sp500", "S&P 500", "yahoo", "^GSPC", "pts", 0, 5, "Indices", "equity"),
        Asset("cac40", "CAC 40", "yahoo", "^FCHI", "pts", 0, 5, "Indices", "equity"),
        Asset("ust", "Bons du Trésor US 7-10 ans (ETF IEF)", "yahoo", "IEF", "USD", 2, 5,
              "Obligations", "bond"),
        Asset("eurusd", "EUR/USD", "frankfurter", "EUR/USD", "", 4, 5, "Devises", "eurusd"),
        Asset("gold", "Or (contrat à terme)", "yahoo", "GC=F", "USD", 0, 5,
              "Matières premières", "gold"),
        Asset("brent", "Pétrole Brent (contrat à terme)", "yahoo", "BZ=F", "USD", 2, 5,
              "Matières premières", "oil"),
        Asset("btc", "Bitcoin", "coingecko", "bitcoin", "USD", 0, 3, "Crypto", "crypto", True),
    ]
}

MACROS: dict[str, Macro] = {
    m.id: m
    for m in [
        Macro("vix", "Volatilité implicite S&P 500 (VIX)", "yahoo", "^VIX", "", 1, 5),
        Macro("us10y", "Taux US 10 ans", "treasury", "10 Yr", "%", 2, 6),
        Macro("us3m", "Taux US 3 mois", "treasury", "3 Mo", "%", 2, 6),
        Macro("us_cpi", "Inflation US (sur un an)", "bls", "CUUR0000SA0", "%", 1, 80, True),
        Macro("us_unemp", "Chômage US", "bls", "LNS14000000", "%", 1, 80, True),
        Macro("ea_hicp", "Inflation zone euro (sur un an)", "ecb",
              "HICP/M.U2.N.000000.4D0.ANR", "%", 1, 80, True),
        Macro("ecb_rate", "Taux de dépôt BCE", "ecb", "FM/D.U2.EUR.4F.KR.DFR.LEV", "%", 2, 10),
    ]
}

SERIES: dict[str, SeriesDef] = {**ASSETS, **MACROS}
