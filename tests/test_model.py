from datetime import date, timedelta

import pytest

from observatoire.evaluate import classify, evaluate, gap_to_scenario
from observatoire.model import forecast
from observatoire.sources import Observation
from tests.conftest import NOW


def series(step, n=80, noise=0.004):
    v, out = 100.0, []
    for i in range(n):
        v *= 1 + step + (noise if i % 2 else -noise)
        out.append((date(2026, 1, 1) + timedelta(days=i), v))
    return out


def test_tendances_opposees_donnent_des_scenarios_opposes():
    assert forecast("eurusd", series(0.002), {}, 7).scenario == "up"
    assert forecast("eurusd", series(-0.002), {}, 7).scenario == "down"
    assert forecast("eurusd", series(0), {}, 7).scenario == "flat"


def test_donnees_macro_absentes_visibles_et_confiance_reduite():
    f = forecast("sp500", series(0.002), {}, 7)
    assert f.coverage == pytest.approx(0.7)
    assert f.confidence != "élevée"
    assert [s["id"] for s in f.signals if s["value"] is None] == [
        "vix", "us10y", "curve", "us_unemp"]


def test_historique_trop_court_refuse():
    with pytest.raises(ValueError):
        forecast("sp500", series(0.001, 40), {}, 7)


def test_zone_neutre_grandit_avec_l_horizon():
    a, b = (forecast("btc", series(0.001), {}, h).band_pct for h in (7, 30))
    assert b > a > 0


@pytest.mark.parametrize("scenario,ret,gap", [
    ("up", 2, 0), ("up", 0.5, -0.5), ("up", -1, -2), ("down", -2, 0), ("down", 1, 2),
    ("flat", 0.9, 0), ("flat", 1.5, 0.5), ("flat", -3, -2)])
def test_ecart_nul_si_et_seulement_si_confirme(scenario, ret, gap):
    assert gap_to_scenario(scenario, ret, 1.0) == pytest.approx(gap)
    assert (classify(ret, 1.0) == scenario) == (gap == 0)


PRED = {"id": 1, "due_date": "2026-06-06", "ref_date": "2026-05-30", "ref_value": 100.0,
        "band_pct": 1.0, "scenario": "up", "source": "Test"}
REF = (date(2026, 5, 30), 100.0)


def obs(points, **kw):
    return Observation("sp500", kw.pop("source", "Test"), "", NOW, points, **kw)


def test_echeance_le_week_end_utilise_la_cloture_suivante():
    result, _ = evaluate(PRED, obs([REF, (date(2026, 6, 5), 90.0), (date(2026, 6, 8), 103.0)]), NOW)
    assert result["result_date"] == "2026-06-08" and result["confirmed"] == 1
    assert result["return_pct"] == pytest.approx(3.0)


@pytest.mark.parametrize("pred,o,reason", [
    ({"due_date": "2026-06-10"}, obs([REF]), "non atteint"),
    ({}, None, "indisponible"),
    ({}, obs([], error="panne"), "indisponible"),
    ({}, obs([REF, (date(2026, 6, 5), 101.0)]), "pas encore publiée"),
    ({}, obs([(date(2026, 6, 8), 101.0)]), "référence absent"),
    ({}, obs([(REF[0], 50.0), (date(2026, 6, 8), 51.0)]), "révisé"),
    ({}, obs([REF, (date(2026, 6, 8), 101.0)], source="Autre"), "Source différente"),
    ({"due_date": "2026-05-31"}, obs([REF, (date(2026, 6, 8), 101.0)]), "proche"),
])
def test_jamais_de_verdict_sans_preuve(pred, o, reason):
    result, why = evaluate({**PRED, **pred}, o, NOW)
    assert result is None and reason in why
