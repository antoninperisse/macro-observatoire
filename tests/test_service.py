import sqlite3
from datetime import date, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from observatoire import notify
from observatoire.app import create_app
from observatoire.catalog import ASSETS
from observatoire.config import Prefs
from observatoire.service import AnalysisError
from tests.conftest import NOW

H = {"X-Observatoire": "1"}


def count(svc, table, where="1"):
    return svc.stores["live"].one(f"SELECT COUNT(*) n FROM {table} WHERE {where}")["n"]


@pytest.fixture
def telegram(monkeypatch):
    sent = []

    def post(url, json, timeout):
        sent.append(json["text"])
        return httpx.Response(post.code)
    post.code = 200
    post.sent = sent
    monkeypatch.setattr(notify.httpx, "post", post)
    return post


def test_historique_non_modifiable(service):
    service.run(now=NOW)
    for sql in ("UPDATE predictions SET scenario='up'", "DELETE FROM predictions",
                "UPDATE runs SET summary=''", "DELETE FROM observations"):
        with (pytest.raises(sqlite3.IntegrityError, match="ajout seul"),
              service.stores["live"].connect() as db):
            db.execute(sql)


def test_relance_conservee_mais_non_comptabilisee(service):
    service.run(now=NOW)
    service.run(now=NOW + timedelta(hours=1))
    assert count(service, "predictions") == 2 * len(ASSETS)
    assert count(service, "predictions", "counted=1") == len(ASSETS)


def test_marche_en_panne_ou_perime_sans_prevision(service, sources):
    sources.broken = {"sp500", "vix"}
    sources.frozen = {"gold": date(2026, 5, 20)}
    service.run(now=NOW)
    st = service.stores["live"]
    assert {p["asset_id"] for p in st.query("SELECT asset_id FROM predictions")} == (
        set(ASSETS) - {"sp500", "gold"})
    status = {o["series_id"]: o["status"] for o in st.query("SELECT * FROM observations")}
    assert (status["sp500"], status["vix"], status["gold"]) == ("error", "error", "stale")


def test_panne_totale_ne_publie_rien_et_ne_bascule_pas_en_demo(service, sources):
    sources.broken = set(ASSETS)
    with pytest.raises(AnalysisError):
        service.run(now=NOW)
    assert count(service, "runs") == 0 and count(service, "attempts", "ok=0") == 1
    assert not service.stores["demo"].one("SELECT id FROM runs")


def test_verification_apres_echeance_seulement(service, sources):
    service.run(now=NOW)
    service.evaluate_now(NOW + timedelta(days=5))
    assert count(service, "evaluations") == 0
    sources.broken = {"btc"}
    r = service.evaluate_now(NOW + timedelta(days=9))
    assert r["evaluated"] == len(ASSETS) - 1 and sum(r["waiting"].values()) == 1
    assert service.evaluate_now(NOW + timedelta(days=9))["evaluated"] == 0


def test_planification_une_fois_par_jour_avec_rattrapage(service, telegram):
    service.tick(NOW - timedelta(hours=2))  # 7 h a Paris : trop tot
    assert count(service, "runs") == 0
    service.tick(NOW)
    service.tick(NOW + timedelta(hours=3))
    assert count(service, "runs") == 1 and len(telegram.sent) == 1
    assert "pas un conseil financier" in telegram.sent[0]
    service.tick(NOW + timedelta(days=1))
    assert count(service, "runs") == 2 and len(telegram.sent) == 2


def test_planification_reessaie_apres_une_panne(service, sources, telegram):
    sources.broken = set(ASSETS)
    service.tick(NOW)
    service.tick(NOW + timedelta(minutes=5))
    assert sources.calls == 1
    sources.broken = set()
    service.tick(NOW + timedelta(minutes=11))
    assert count(service, "runs") == 1 and len(telegram.sent) == 1


def test_notification_echouee_renvoyee_sans_refaire_l_analyse(service, telegram):
    telegram.code = 500
    service.tick(NOW)
    service.tick(NOW + timedelta(minutes=1))
    assert len(telegram.sent) == 1
    telegram.code = 200
    service.tick(NOW + timedelta(minutes=11))
    service.tick(NOW + timedelta(minutes=30))
    assert len(telegram.sent) == 2 and count(service, "runs") == 1


def test_le_jeton_ne_fuit_jamais(service, monkeypatch):
    def post(url, **_):
        raise httpx.ConnectError(f"echec {url}")
    monkeypatch.setattr(notify.httpx, "post", post)
    ok, message = service.notify_test()
    assert not ok and "SECRET" not in message
    with TestClient(create_app(service, scheduler=False)) as c:
        assert "SECRET" not in c.get("/api/status").text + c.get("/api/settings").text


def test_demo_isolee_des_donnees_reelles(service):
    service.prefs.save(Prefs(sources=[]))  # aucune source reelle : demo automatique
    with TestClient(create_app(service, scheduler=False)) as c:
        assert c.get("/api/status").json()["mode"] == "demo"
        assert c.get("/api/evaluation").json()["stats"]["n"] > 50
        assert "fictives" in c.get("/api/runs/latest").json()["predictions"][0]["source"]
    assert count(service, "runs") == 0


def test_api_protections_et_validation(service):
    with TestClient(create_app(service, scheduler=False)) as c:
        assert c.post("/api/run").status_code == 403
        assert c.get("/api/status", headers={"host": "pirate.example"}).status_code == 400
        bad = {**Prefs().model_dump(), "timezone": "Mars/Base"}
        r = c.put("/api/settings", json=bad, headers=H)
        assert r.status_code == 422 and "Fuseau inconnu" in r.json()["detail"]
        assert c.get("/api/runs/latest").json() is None
        assert c.get("/api/runs/999").status_code == 404


def test_aucune_route_d_ordre(service):
    paths = {r.path for r in create_app(service, scheduler=False).routes}
    assert paths == {"/", "", "/api/status", "/api/runs", "/api/runs/{ref}", "/api/evaluation",
                     "/api/settings", "/api/run", "/api/evaluate", "/api/sources/check",
                     "/api/notify/test", "/api/sync", "/api/calendar"}
