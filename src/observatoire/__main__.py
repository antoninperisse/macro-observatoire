"""python -m observatoire : lance l'application sur http://127.0.0.1:8420"""

from __future__ import annotations

import logging
import sys
import threading
import webbrowser

import uvicorn

from observatoire.app import create_app
from observatoire.config import Env
from observatoire.service import Service


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # httpx journalise les URL completes, donc le jeton Telegram : on le fait taire.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    env = Env()
    if "--open" in sys.argv:
        url = f"http://127.0.0.1:{env.obs_port}"
        threading.Timer(1.5, webbrowser.open, args=(url,)).start()
    uvicorn.run(create_app(Service(env)), host="127.0.0.1", port=env.obs_port,
                log_level="warning")


if __name__ == "__main__":
    main()
