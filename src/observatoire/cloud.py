"""Point d'entree sans interface, pour une machine qui s'allume, travaille et s'eteint.

python -m observatoire.cloud           analyse du jour si l'heure est passee et si rien n'est fait
python -m observatoire.cloud --test    teste sources et Telegram sans rien enregistrer
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from observatoire import notify
from observatoire.catalog import ASSETS, SERIES
from observatoire.config import PROJECT_ROOT, Env, Prefs
from observatoire.portable import export_history, import_history
from observatoire.service import HISTORY_DIR, Service
from observatoire.sources import fetch_live

CONFIG = PROJECT_ROOT / "config-en-ligne.json"


def say(text: str) -> None:
    print(text, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(text + "\n\n")


def daily(service: Service, history: Path, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    prefs, _, store = service.context()
    import_history(store, history)
    if prefs.notify_enabled and not service.env.telegram_ready:
        say("Secrets TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID absents : aucun message possible.")
    service.tick(now)
    new = export_history(store, history)

    local = now.astimezone(ZoneInfo(prefs.timezone))
    if local.strftime("%H:%M") < prefs.schedule_time:
        say(f"Trop tôt : l'analyse est prévue à {prefs.schedule_time} ({prefs.timezone}).")
        return 0
    run = store.one("SELECT id FROM runs WHERE schedule_key=?", (local.date().isoformat(),))
    if not run:
        last = store.one("SELECT message FROM attempts ORDER BY id DESC LIMIT 1")
        say(f"Analyse non publiée : {last['message'] if last else 'planification désactivée.'}")
        return 1
    bad = store.query("SELECT series_id, error FROM observations WHERE run_id=? AND status<>'ok'",
                      (run["id"],))
    sent = store.query("SELECT ok, message FROM notifications WHERE run_id=? AND kind='daily'",
                       (run["id"],))
    ok = any(s["ok"] for s in sent)
    say(f"Avis du {local:%d/%m/%Y} publié, {new} nouveau(x) fichier(s) d'historique.")
    for b in bad:
        say(f"Donnée manquante : {SERIES[b['series_id']].name}. {b['error'] or 'Périmée.'}")
    if prefs.notify_enabled:
        say("Message Telegram envoyé." if ok else
            f"Message Telegram non envoyé : {sent[-1]['message'] if sent else 'non configuré'}")
        return 0 if ok else 1
    return 0


def check(env: Env, prefs: Prefs, fetch=fetch_live) -> int:
    now = datetime.now(UTC)
    failed = 0
    for o in fetch(list(SERIES), prefs.sources, now).values():
        status = o.status(now)
        failed += status != "ok" and o.series_id in ASSETS
        say(f"{'OK    ' if status == 'ok' else 'ECHEC '} {SERIES[o.series_id].name} "
            f"({o.source}) : {o.last_date or o.error}")
    ok, message = notify.send(env, "Observatoire macro : test depuis GitHub, ton PC n'y est pour "
                                   "rien.")
    say(f"{'OK    ' if ok else 'ECHEC '} Telegram : {message}")
    say(f"{failed} marché(s) inaccessible(s) depuis cette machine.")
    return 1 if failed or not ok else 0


def main() -> int:
    logging.getLogger("httpx").setLevel(logging.WARNING)  # ses URL contiennent le jeton
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    prefs = Prefs.model_validate(json.loads(CONFIG.read_text("utf-8")))
    if prefs.effective_mode != "live":
        say("La configuration en ligne doit utiliser les données réelles.")
        return 1
    if "--test" in sys.argv:
        return check(Env(), prefs)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        service = Service(Env(obs_data_dir=Path(tmp)))
        service.prefs.save(prefs)
        return daily(service, HISTORY_DIR)


if __name__ == "__main__":
    sys.exit(main())
