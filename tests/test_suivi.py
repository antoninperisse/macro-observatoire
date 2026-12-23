import json
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from observatoire import site
from observatoire.app import create_app
from observatoire.catalog import ASSETS
from observatoire.config import Prefs
from observatoire.niveaux import close, levels, with_levels
from observatoire.portable import export_history, import_history
from observatoire.sources import Observation
from observatoire.store import Store
from observatoire.suivi import color, month_view, tally, verdict
from tests.conftest import NOW

TZ = "Europe/Paris"
REF = date(2026, 6, 9)


def view(svc, month="2026-06", now=NOW):
    return month_view(svc.stores["live"], month, now, TZ)


def pred(scenario, **kw):
    return {"id": 1, "source": "Test", "ref_date": REF.isoformat(), "ref_value": 100.0,
            "due_date": (REF + timedelta(days=7)).isoformat(), "scenario": scenario,
            "range_pct": 2.0, **levels(scenario, 2.0), **kw}


def path(*values, start=REF):
    pts = [(start + timedelta(days=i), v) for i, v in enumerate(values)]
    return Observation("btc", "Test", "", NOW, pts)


# Volatilite attendue 2 % : TP et SL a 3 %, couloir neutre a 2 %.
@pytest.mark.parametrize("scenario,values,won,reason", [
    ("up", (100, 103, 90), 1, "tp"), ("up", (100, 97, 110), 0, "sl"),
    ("down", (100, 97, 110), 1, "tp"), ("down", (100, 103, 90), 0, "sl"),
    ("up", (100, 99, 99, 99, 99, 99, 99, 100.1), 1, "horizon"),
    ("up", (100, 101, 101, 101, 101, 101, 101, 99.9), 0, "horizon"),
    ("up", (100, 101, 101, 101, 101, 101, 101, 100), 0, "horizon"),
    ("down", (100, 101, 101, 101, 101, 101, 101, 99.9), 1, "horizon"),
    ("flat", (100, 101, 99, 101, 99, 101, 99, 101.9), 1, "horizon"),
    ("flat", (100, 101, 102, 100, 100, 100, 100, 100), 0, "sl"),
    ("flat", (100, 98, 100, 100, 100, 100, 100, 100), 0, "sl")])
def test_premier_niveau_atteint_puis_sens_a_l_echeance(scenario, values, won, reason):
    out, why = close(pred(scenario), path(*values), NOW)
    assert (out["won"], out["reason"], why) == (won, reason, "")


def test_jamais_de_resultat_sans_donnee_fiable():
    up = pred("up")
    assert close(up, path(100, 101, 102), NOW)[0] is None          # rien d'atteint, pas echue
    assert close(up, None, NOW)[0] is None
    assert close(up, path(90, 103), NOW)[0] is None                 # reference revisee
    assert close({**up, "source": "Autre"}, path(100, 103), NOW)[0] is None
    late = path(100)
    late.points.append((REF + timedelta(days=20), 110.0))
    assert close(up, late, NOW)[0] is None


def test_niveaux_du_bon_cote():
    up, down, flat = (with_levels(pred(s)) for s in ("up", "down", "flat"))
    assert (up["tp"], up["sl"]) == pytest.approx((103, 97))
    assert (down["tp"], down["sl"]) == pytest.approx((97, 103))
    assert (flat["low"], flat["high"], flat["tp"]) == (pytest.approx(98), pytest.approx(102), None)
    old = with_levels({**pred("up"), "tp_pct": None, "sl_pct": None})
    assert old["levels_late"] and old["tp"] == up["tp"] and not up["levels_late"]


@pytest.mark.parametrize("won,lost,pending,expected", [
    (4, 3, 0, "green"), (4, 0, 3, "green"), (3, 4, 0, "red"), (0, 4, 3, "red"),
    (3, 3, 1, "gray"), (3, 0, 4, "gray"), (3, 3, 0, "gray"), (0, 0, 0, "gray")])
def test_couleur_a_la_majorite(won, lost, pending, expected):
    rows = [{"verdict": v} for v, n in
            (("won", won), ("lost", lost), ("pending", pending)) for _ in range(n)]
    assert color(tally(rows)) == expected


def test_taux_sur_les_seules_previsions_terminees():
    rows = [{"verdict": v} for v in ("won", "won", "lost", "pending", "pending")]
    assert tally(rows)["rate"] == pytest.approx(2 / 3)
    assert tally([{"verdict": "pending"}])["rate"] is None


@pytest.mark.parametrize("closed,won,due,expected", [
    ("x", 1, "2026-06-30", ("won", "")), ("x", 0, "2026-06-01", ("lost", "")),
    (None, None, "2026-06-10", ("pending", "horizon")),
    (None, None, "2026-06-09", ("pending", "data"))])
def test_trois_verdicts(closed, won, due, expected):
    row = {"closed_at": closed, "won": won, "due_date": due}
    assert verdict(row, date(2026, 6, 10)) == expected


def test_jour_colore_sans_modifier_la_prevision(service, sources):
    service.run(now=NOW)
    before = view(service)["days"]["2026-06-10"]
    assert before["color"] == "gray" and before["pending"] == len(ASSETS)
    assert not any(r["levels_late"] for r in before["rows"])
    sources.broken = {"btc"}
    later = NOW + timedelta(days=9)
    service.evaluate_now(later)
    after = view(service, now=later)["days"]["2026-06-10"]
    assert after["won"] + after["lost"] == len(ASSETS) - 1 and after["pending"] == 1
    assert next(r for r in after["rows"] if r["asset_id"] == "btc")["wait"] == "data"
    kept = ("scenario", "rationale", "ref_value", "tp_pct", "sl_pct", "due_date", "issued_at")
    assert [[r[k] for k in kept] for r in before["rows"]] == [
        [r[k] for k in kept] for r in after["rows"]]


def test_une_seule_prevision_par_marche_et_par_jour(service):
    service.run(now=NOW)
    service.run(now=NOW + timedelta(hours=1))
    d = view(service)
    day = d["days"]["2026-06-10"]
    assert len(day["rows"]) == 2 * len(ASSETS) and day["pending"] == len(ASSETS)
    assert d["total"]["pending"] == len(ASSETS)


def test_week_end_compte_une_fois_dans_le_taux(service):
    for back in (3, 4):  # samedi et dimanche : seul le bitcoin a une nouvelle cloture
        service.run(now=NOW + timedelta(days=back))
    assert view(service)["total"]["pending"] == len(ASSETS) + 1


def test_jour_dans_le_fuseau_de_publication(service):
    service.run(now=datetime(2026, 6, 30, 22, 30, tzinfo=UTC))  # 0 h 30 le 1er juillet a Paris
    assert view(service)["days"] == {}
    d = view(service, "2026-07", datetime(2026, 7, 2, tzinfo=UTC))
    assert list(d["days"]) == ["2026-07-01"] and d["first_month"] == "2026-07"


def test_base_ancienne_completee_sans_perte(service, tmp_path):
    service.run(now=NOW)
    db = tmp_path / "ancienne.db"
    old = Store(db)
    with old.connect() as c:
        c.execute("DROP TABLE outcomes")
        c.execute("ALTER TABLE predictions DROP COLUMN tp_pct")
        c.execute("ALTER TABLE predictions DROP COLUMN sl_pct")
    new = Store(db)
    export_history(service.stores["live"], tmp_path / "h")
    import_history(new, tmp_path / "h")
    assert all(p["sl_pct"] for p in new.query("SELECT sl_pct FROM predictions"))


def test_resultats_transmis_par_les_fichiers(service, tmp_path):
    service.run(now=NOW)
    service.evaluate_now(NOW + timedelta(days=9))
    export_history(service.stores["live"], tmp_path / "h")
    copy = Store(tmp_path / "copie.db")
    assert import_history(copy, tmp_path / "h")["outcomes"] == len(ASSETS)
    assert import_history(copy, tmp_path / "h")["outcomes"] == 0
    later = NOW + timedelta(days=9)
    assert month_view(copy, "2026-06", later, TZ)["total"] == view(service, now=later)["total"]


def test_api_calendrier(service):
    with TestClient(create_app(service, scheduler=False)) as c:
        empty = c.get("/api/calendar").json()
        assert empty["days"] == {} and empty["total"]["rate"] is None
        assert c.get("/api/calendar?month=2026-13").status_code == 422
        service.prefs.save(Prefs(data_mode="demo"))
        t = c.get("/api/calendar").json()["total"]
        assert t["won"] + t["lost"] > 200 and 0.3 < t["rate"] < 0.7


def test_site_en_lecture_seule_sans_secret(service, tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:SECRET")
    service.run(now=NOW)
    service.evaluate_now(NOW + timedelta(days=9))
    export_history(service.stores["live"], tmp_path / "h")
    out = tmp_path / "site"
    site.build(out, tmp_path / "h")
    page = (out / "index.html").read_text("utf-8")
    assert "data-static" in page and "noindex" in page
    data = {p.relative_to(out / "data").as_posix(): p.read_text("utf-8")
            for p in (out / "data").rglob("*.json")}
    assert {"status.json", "runs.json", "runs/latest.json", "evaluation.json", "calendar.json",
            "calendar-2026-06.json"} <= set(data)
    assert not any("SECRET" in t for t in data.values()) and "telegram" not in data["status.json"]
    assert json.loads(data["calendar-2026-06.json"])["days"]["2026-06-10"]["color"] != "gray"
