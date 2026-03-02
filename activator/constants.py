from pathlib import Path
import sys

APP_TITLE = "Angel Guardian - Programador de Activacion"
SETTINGS_FILE = "settings.json"
DEFAULT_BASE_URL = "http://localhost:8000"
DEFAULT_REFRESH_SECONDS = 30
QR_SIZE = 240
REQUEST_TIMEOUT = 8


def _resolve_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


SETTINGS_PATH = _resolve_base_dir() / SETTINGS_FILE
