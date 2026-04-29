from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import json

from activator.constants import DEFAULT_BASE_URL, DEFAULT_REFRESH_SECONDS, SETTINGS_PATH


@dataclass
class AppSettings:
    base_url: str
    auth_token: str
    auto_refresh: bool
    refresh_seconds: int
    window_geometry: str
    discovered_ip: str = ""  # IP descubierta via beacon (diagnostics)
    last_known_ip: str = ""  # Última IP que funcionó (para reconexión después de reinicio servidor)


def load_settings() -> AppSettings:
    settings_path = Path(SETTINGS_PATH)
    data = {}
    if settings_path.exists():
        try:
            data = json.loads(settings_path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    return AppSettings(
        base_url=data.get("base_url", DEFAULT_BASE_URL),
        auth_token=data.get("auth_token", ""),
        auto_refresh=bool(data.get("auto_refresh", False)),
        refresh_seconds=int(data.get("refresh_seconds", DEFAULT_REFRESH_SECONDS)),
        window_geometry=data.get("window_geometry", ""),
        discovered_ip=data.get("discovered_ip", ""),
        last_known_ip=data.get("last_known_ip", ""),
    )


def save_settings(settings: AppSettings) -> None:
    Path(SETTINGS_PATH).write_text(
        json.dumps(settings.__dict__, indent=2, ensure_ascii=True),
        encoding="utf-8",
    )
