from pathlib import Path
import sys

APP_TITLE = "Angel Guardian - Activador de Usuarios"
SETTINGS_FILE = "settings.json"
DEFAULT_BASE_URL = "http://localhost:8000"
DEFAULT_REFRESH_SECONDS = 30
QR_SIZE = 240
REQUEST_TIMEOUT = 8

# UDP Beacon Discovery Constants
BEACON_PORT = 5008
BEACON_DISCOVERY_TIMEOUT = 15  # segundos
BEACON_FALLBACK_IP = "192.168.1.250"
BEACON_SERVICE_NAME = "angel_guardian_server"


def _resolve_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


SETTINGS_PATH = _resolve_base_dir() / SETTINGS_FILE
