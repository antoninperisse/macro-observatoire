"""Version en ligne, en lecture seule : la meme interface, avec les reponses de l'API figees.

python -m observatoire.site DOSSIER     lit `historique/` et ecrit un site statique
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import httpx

from observatoire.app import WEB, create_app
from observatoire.cloud import CONFIG
from observatoire.config import Env, Prefs
from observatoire.portable import import_history
from observatoire.service import HISTORY_DIR, Service


def _months(first: str, last: str) -> list[str]:
    y, m = map(int, first.split("-"))
    out = []
    while (month := f"{y}-{m:02d}") <= last:
        out.append(month)
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


async def _export(service: Service, out: Path, now: datetime) -> None:
    transport = httpx.ASGITransport(create_app(service, scheduler=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        async def save(path: str, change=None):
            data = (await client.get(f"/api/{path}")).raise_for_status().json()
            if change:
                data = change(data)
            file = out / "data" / (path.replace("?month=", "-") + ".json")
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
            return data

        # Le site est public : rien sur Telegram ni sur l'etat de la machine.
        keep = ("mode", "timezone", "assets", "macros", "sources", "model_version", "cloud")
        await save("status", lambda s: {**{k: s[k] for k in keep}, "static": now.isoformat()})
        for run in await save("runs"):
            await save(f"runs/{run['id']}")
        await save("runs/latest")
        await save("evaluation")
        cal = await save("calendar")
        for month in _months(cal["first_month"], cal["last_month"]):
            await save(f"calendar?month={month}")


def build(out: Path, history: Path = HISTORY_DIR, now: datetime | None = None) -> None:
    prefs = Prefs.model_validate(json.loads(CONFIG.read_text("utf-8")))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        service = Service(Env(_env_file=None, obs_data_dir=Path(tmp), telegram_bot_token="",
                              telegram_chat_id=""))
        service.prefs.save(prefs.model_copy(update={"cloud_sync": True}))
        import_history(service.stores["live"], history)
        shutil.copytree(WEB, out, dirs_exist_ok=True)
        page = out / "index.html"
        page.write_text(page.read_text("utf-8").replace(
            '<html lang="fr">', '<html lang="fr" data-static>').replace(
            "<title>", '<meta name="robots" content="noindex">\n<title>'), "utf-8")
        asyncio.run(_export(service, out, now or datetime.now(UTC)))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage : python -m observatoire.site DOSSIER")
    build(Path(sys.argv[1]))
    print("Site écrit dans", sys.argv[1])
