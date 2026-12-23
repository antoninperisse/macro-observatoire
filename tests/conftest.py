from datetime import UTC, datetime

import pytest

from observatoire.config import Env, Prefs
from observatoire.demo import _path
from observatoire.service import Service
from observatoire.sources import Observation

NOW = datetime(2026, 6, 10, 7, 0, tzinfo=UTC)  # un mercredi, 9 h a Paris


class FakeSources:
    """Remplace le reseau. `broken` : series en panne. `frozen` : series figees a une date."""

    def __init__(self):
        self.broken, self.frozen, self.calls = set(), {}, 0

    def __call__(self, ids, enabled, now):
        self.calls += 1
        out = {}
        for i in ids:
            if i in self.broken:
                out[i] = Observation(i, "Test", "", now, error="Connexion à la source impossible.")
                continue
            limit = self.frozen.get(i, now.date())
            pts = [p for p in _path(i, datetime(2027, 1, 1).date()) if p[0] < limit]
            out[i] = Observation(i, "Test", "https://exemple.test", now, pts)
        return out


@pytest.fixture
def sources():
    return FakeSources()


@pytest.fixture
def service(tmp_path, sources):
    env = Env(_env_file=None, obs_data_dir=tmp_path, telegram_bot_token="123:SECRET",
              telegram_chat_id="42")
    svc = Service(env, fetch=sources)
    svc.prefs.save(Prefs())
    return svc
