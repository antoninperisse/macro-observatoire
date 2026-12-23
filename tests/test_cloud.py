import json
from datetime import timedelta
from pathlib import Path

import pytest

from observatoire import cloud
from observatoire.catalog import ASSETS
from observatoire.config import Env, Prefs
from observatoire.portable import HistoryError, export_history, import_history
from observatoire.service import Service
from observatoire.store import Store
from tests.conftest import NOW
from tests.test_service import count, telegram  # noqa: F401


@pytest.fixture
def machine(tmp_path, sources):
    """Chaque appel donne une machine neuve, comme sur GitHub : seul `historique` survit."""
    made = []

    def make():
        made.append(1)
        env = Env(_env_file=None, obs_data_dir=tmp_path / f"m{len(made)}",
                  telegram_bot_token="123:SECRET", telegram_chat_id="42")
        svc = Service(env, fetch=sources)
        svc.prefs.save(Prefs())
        return svc
    return make


def test_machines_neuves_un_seul_avis_et_un_seul_message(machine, telegram, tmp_path):  # noqa: F811
    h = tmp_path / "historique"
    assert cloud.daily(machine(), h, NOW - timedelta(minutes=113)) == 0  # 7 h 07 a Paris
    assert not h.exists()
    for minutes in (-53, 7, 67):
        assert cloud.daily(machine(), h, NOW + timedelta(minutes=minutes)) == 0
    assert len(telegram.sent) == 1 and len(list((h / "avis").iterdir())) == 1


def test_message_echoue_puis_renvoye_par_la_machine_suivante(machine, telegram, tmp_path):  # noqa: F811
    h = tmp_path / "historique"
    telegram.code = 500
    assert cloud.daily(machine(), h, NOW) == 1
    telegram.code = 200
    assert cloud.daily(machine(), h, NOW + timedelta(hours=1)) == 0
    assert len(telegram.sent) == 2 and len(list((h / "avis").iterdir())) == 1


def test_panne_totale_echoue_sans_rien_publier(machine, sources, telegram, tmp_path):  # noqa: F811
    sources.broken = set(ASSETS)
    assert cloud.daily(machine(), tmp_path / "h", NOW) == 1
    assert telegram.sent == [] and not (tmp_path / "h").exists()


def test_verifications_transmises_au_pc(machine, telegram, tmp_path):  # noqa: F811
    h = tmp_path / "historique"
    cloud.daily(machine(), h, NOW)
    cloud.daily(machine(), h, NOW + timedelta(days=9))
    pc = machine()
    pc.run(now=NOW + timedelta(hours=5))  # avis manuel local, a conserver
    assert pc.sync(NOW, pull=lambda: None, history=h)["added"] == 2
    assert count(pc, "runs") == 3 and count(pc, "evaluations") == len(ASSETS)
    assert pc.sync(NOW, pull=lambda: None, history=h)["added"] == 0
    assert count(pc, "evaluations") == len(ASSETS)
    # Le resultat importe est identique a l'original.
    again = tmp_path / "copie"
    export_history(pc.stores["live"], again)
    for f in (h / "verifications").iterdir():
        assert json.loads(f.read_text("utf-8")) == json.loads(
            (again / "verifications" / f.name).read_text("utf-8"))


def test_un_avis_publie_n_est_jamais_reecrit(machine, telegram, tmp_path):  # noqa: F811
    h = tmp_path / "historique"
    svc = machine()
    cloud.daily(svc, h, NOW)
    f = next((h / "avis").iterdir())
    before = f.stat().st_mtime_ns
    assert export_history(svc.stores["live"], h) == 0 and f.stat().st_mtime_ns == before


def test_fichier_abime_signale(tmp_path):
    (tmp_path / "avis").mkdir()
    (tmp_path / "avis" / "x.json").write_text("{", "utf-8")
    with pytest.raises(HistoryError, match="x.json"):
        import_history(Store(tmp_path / "a.db"), tmp_path)


def test_pc_synchronise_sans_analyser_ni_notifier(service, telegram, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(service, "sync", lambda now: calls.append(now) or setattr(
        service, "last_sync", {"at": now.isoformat()}))
    service.prefs.save(Prefs(cloud_sync=True))
    service.tick(NOW)
    service.tick(NOW + timedelta(minutes=5))
    service.tick(NOW + timedelta(minutes=31))
    assert len(calls) == 2 and count(service, "runs") == 0 and telegram.sent == []
    assert service.next_run(NOW) is None


def test_echec_de_recuperation_signale(service, tmp_path):
    r = service.sync(NOW, pull=lambda: "GitHub indisponible", history=tmp_path)
    assert not r["ok"] and r["message"] == "GitHub indisponible"


def test_configuration_en_ligne_valide():
    prefs = Prefs.model_validate(json.loads(Path(cloud.CONFIG).read_text("utf-8")))
    assert prefs.effective_mode == "live" and not prefs.cloud_sync
