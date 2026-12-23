from datetime import UTC, date, datetime

import httpx
import pytest

from observatoire import sources
from observatoire.sources import (
    SourceError,
    fetch_live,
    parse_bls,
    parse_coingecko,
    parse_ecb,
    parse_treasury,
    parse_yahoo,
    year_on_year,
)


def ts(*a):
    return int(datetime(*a, tzinfo=UTC).timestamp())


def yahoo(closes, market_time, end):
    return {"chart": {"result": [{
        "meta": {"exchangeTimezoneName": "Europe/Paris", "regularMarketTime": market_time,
                 "regularMarketPrice": 999.0,
                 "currentTradingPeriod": {"regular": {"end": end}}},
        "timestamp": [ts(2026, 6, 8, 7), ts(2026, 6, 9, 7), ts(2026, 6, 10, 7)],
        "indicators": {"quote": [{"close": closes}]}}]}}


def test_yahoo_ignore_la_seance_en_cours():
    p = yahoo([1.0, 2.0, 3.0], ts(2026, 6, 10, 10), ts(2026, 6, 10, 15, 30))
    pts = parse_yahoo(p, datetime(2026, 6, 10, 10, tzinfo=UTC))
    assert pts == [(date(2026, 6, 8), 1.0), (date(2026, 6, 9), 2.0)]


def test_yahoo_garde_la_seance_une_fois_terminee():
    p = yahoo([1.0, 2.0, 3.0], ts(2026, 6, 10, 15, 35), ts(2026, 6, 10, 15, 30))
    assert parse_yahoo(p, datetime(2026, 6, 10, 16, tzinfo=UTC))[-1] == (date(2026, 6, 10), 3.0)


def test_yahoo_cloture_vide_completee_seulement_pour_la_meme_seance():
    p = yahoo([1.0, None, None], ts(2026, 6, 9, 15, 35), ts(2026, 6, 10, 15, 30))
    pts = parse_yahoo(p, datetime(2026, 6, 10, 6, tzinfo=UTC))
    assert pts == [(date(2026, 6, 8), 1.0), (date(2026, 6, 9), 999.0)]
    p = yahoo([1.0, None, 3.0], ts(2026, 6, 10, 10), ts(2026, 6, 10, 15, 30))
    assert len(parse_yahoo(p, datetime(2026, 6, 10, 10, tzinfo=UTC))) == 1


def test_ecb_mensuel_et_quotidien():
    head = "TIME_PERIOD,OBS_VALUE\n"
    assert parse_ecb(head + "2026-02,2.1\n2026-03,\n") == [(date(2026, 2, 28), 2.1)]
    assert parse_ecb(head + "2026-02-03,1.08\n") == [(date(2026, 2, 3), 1.08)]


def test_treasury_trie_et_ignore_les_vides():
    text = 'Date,"3 Mo","10 Yr"\n06/09/2026,4.1,4.5\n06/08/2026,,4.4\n'
    assert parse_treasury(text, "3 Mo") == [(date(2026, 6, 9), 4.1)]
    assert [v for _, v in parse_treasury(text, "10 Yr")] == [4.4, 4.5]


def test_bls_mois_non_publie_et_glissement_annuel():
    data = [{"year": "2026", "period": "M10", "value": "110"},
            {"year": "2026", "period": "M11", "value": "111"},
            {"year": "2025", "period": "M10", "value": "-"},
            {"year": "2025", "period": "M11", "value": "100"}]
    pts = parse_bls({"status": "REQUEST_SUCCEEDED", "Results": {"series": [{"data": data}]}})
    assert year_on_year(pts) == [(date(2026, 11, 30), 11.0)]
    with pytest.raises(SourceError):
        parse_bls({"status": "REQUEST_NOT_PROCESSED"})


def test_coingecko_minuit_est_la_cloture_de_la_veille():
    p = {"prices": [[ts(2026, 6, 9) * 1000, 10], [ts(2026, 6, 9, 5) * 1000, 11]]}
    assert parse_coingecko(p) == [(date(2026, 6, 8), 10.0)]


@pytest.mark.parametrize("handler,expected", [
    (lambda r: httpx.Response(503), "HTTP 503"),
    (lambda r: httpx.Response(200, text="<html>"), "Format de réponse inattendu"),
    (lambda r: (_ for _ in ()).throw(httpx.ConnectError("x")), "Connexion"),
    (lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("x")), "à temps"),
])
def test_pannes_signalees_sans_valeur(monkeypatch, handler, expected):
    monkeypatch.setattr(sources.time, "sleep", lambda _: None)
    now = datetime(2026, 6, 10, tzinfo=UTC)
    out = fetch_live(["sp500", "eurusd"], ["yahoo"], now,
                     lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    assert expected in out["sp500"].error and out["sp500"].points == []
    assert "désactivée" in out["eurusd"].error
