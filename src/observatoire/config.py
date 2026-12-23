"""Configuration.

Deux endroits distincts, volontairement :
- `Env`   : secrets et parametres machine, lus dans l'environnement ou `.env` ;
- `Prefs` : preferences non secretes, modifiables a l'ecran, dans data/settings.json.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from observatoire.catalog import ASSETS, SOURCES

PROJECT_ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger(__name__)


class Env(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    obs_site_url: str = ""  # ajoute au message quand le suivi est en ligne
    obs_port: int = 8420
    obs_data_dir: Path = PROJECT_ROOT / "data"

    @property
    def telegram_ready(self) -> bool:
        return bool(self.telegram_bot_token.strip() and self.telegram_chat_id.strip())


class Prefs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data_mode: Literal["live", "demo"] = "live"
    schedule_enabled: bool = True
    schedule_time: str = "08:00"
    timezone: str = "Europe/Paris"
    horizon_days: Literal[1, 7, 14, 30] = 7
    notify_enabled: bool = True
    # L'analyse quotidienne tourne ailleurs (GitHub) : ce PC se contente de lire l'historique.
    cloud_sync: bool = False
    assets: list[str] = Field(default_factory=lambda: list(ASSETS), min_length=1)
    sources: list[str] = Field(default_factory=lambda: list(SOURCES))

    @field_validator("schedule_time")
    @classmethod
    def _time(cls, v: str) -> str:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("Heure attendue au format HH:MM, par exemple 08:00.")
        return v

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except Exception as exc:
            raise ValueError("Fuseau inconnu. Exemple valide : Europe/Paris.") from exc
        return v

    @field_validator("assets")
    @classmethod
    def _assets(cls, v: list[str]) -> list[str]:
        if set(v) - set(ASSETS):
            raise ValueError("Marché inconnu.")
        return [a for a in ASSETS if a in v]

    @field_validator("sources")
    @classmethod
    def _sources(cls, v: list[str]) -> list[str]:
        if set(v) - set(SOURCES):
            raise ValueError("Source inconnue.")
        return [s for s in SOURCES if s in v]

    @property
    def effective_mode(self) -> str:
        """Sans aucune source reelle active, on bascule en demonstration (etiquetee)."""
        return "live" if self.data_mode == "live" and self.sources else "demo"


class PrefsStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> Prefs:
        if not self.path.exists():
            return Prefs()
        try:
            return Prefs.model_validate(json.loads(self.path.read_text("utf-8")))
        except (ValueError, ValidationError) as exc:
            log.error("settings.json illisible, valeurs par defaut utilisees : %s", exc)
            return Prefs()

    def save(self, prefs: Prefs) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(prefs.model_dump_json(indent=2), "utf-8")
        tmp.replace(self.path)
