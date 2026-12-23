"""Notifications Telegram (meme principe que le projet trading-bot : simple appel sortant,
aucun serveur expose). Le jeton ne doit jamais apparaitre dans un journal ou un message."""

from __future__ import annotations

from html import escape

import httpx

from observatoire.catalog import ASSETS
from observatoire.config import Env
from observatoire.model import LABELS

ICONS = {"up": "▲", "flat": "■", "down": "▼"}


def build_message(run: dict, predictions: list[dict], problems: list[str], demo: bool,
                  site: str = "") -> str:
    day = f"{run['issued_at'][8:10]}/{run['issued_at'][5:7]}/{run['issued_at'][:4]}"
    lines = [f"<b>{'[DÉMO, données fictives] ' if demo else ''}Observatoire macro, {day}</b>", ""]
    for p in predictions:
        lines.append(f"{ICONS[p['scenario']]} <b>{escape(ASSETS[p['asset_id']].name)}</b> : "
                     f"{LABELS[p['scenario']]}, confiance {p['confidence']}")
        a = ASSETS[p["asset_id"]]

        def at(v: float, a=a) -> str:
            return f"{v:,.{a.decimals}f}".replace(",", "\u202f").replace(".", ",")
        lines.append(f"   couloir {at(p['low'])} à {at(p['high'])}" if p["scenario"] == "flat"
                     else f"   TP {at(p['tp'])} · SL {at(p['sl'])}")
    for title, key in (("Favorable", "favorable"), ("Défavorable", "unfavorable")):
        if run[key]:
            lines += ["", f"<b>{title}</b>", *(f"· {escape(t)}" for t in run[key][:3])]
    if problems:
        lines += ["", f"⚠ Données manquantes ou périmées : {escape(', '.join(problems))}"]
    lines += ["", (f"<i>Horizon {run['horizon_days']} j. TP et SL simulés, hypothèses "
                   "incertaines, pas un conseil financier.</i>")]
    if site:
        lines += ["", f'<a href="{escape(site)}">Ouvrir le suivi</a>']
    return "\n".join(lines)


def send(env: Env, text: str) -> tuple[bool, str]:
    if not env.telegram_ready:
        return False, "Telegram n'est pas configuré (TELEGRAM_BOT_TOKEN et TELEGRAM_CHAT_ID)."
    url = f"https://api.telegram.org/bot{env.telegram_bot_token.strip()}/sendMessage"
    try:
        resp = httpx.post(url, timeout=15, json={
            "chat_id": env.telegram_chat_id.strip(), "text": text, "parse_mode": "HTML",
            "disable_web_page_preview": True})
    except httpx.TimeoutException:
        return False, "Telegram n'a pas répondu à temps."
    except (httpx.HTTPError, httpx.InvalidURL):
        # Ne pas inclure l'exception : son texte peut contenir l'URL, donc le jeton.
        return False, "Connexion à Telegram impossible."
    if resp.status_code == 200:
        return True, "Message envoyé."
    return False, {
        400: "Conversation introuvable : vérifie TELEGRAM_CHAT_ID et envoie /start au bot.",
        401: "Jeton refusé : vérifie TELEGRAM_BOT_TOKEN.",
        403: "Le bot n'a pas le droit de t'écrire : envoie-lui /start.",
        404: "Jeton refusé : vérifie TELEGRAM_BOT_TOKEN.",
        429: "Trop de messages envoyés, Telegram demande d'attendre.",
    }.get(resp.status_code, f"Telegram a répondu HTTP {resp.status_code}.")
