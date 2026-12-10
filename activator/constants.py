from pathlib import Path
import os
import sys

APP_TITLE = "Angel Guardian - Activador de Usuarios"
SETTINGS_FILE = "settings.json"
DEFAULT_BASE_URL = "http://localhost:8717"
DEFAULT_LOCALHOST_URL = "http://127.0.0.1:8717"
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


def get_user_data_dir() -> Path:
    if sys.platform == "win32":
        base = os.getenv("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Local") / "AngelGuardian" / "Activador"
    base = os.getenv("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "angel-guardian" / "activator"


def _resolve_settings_path() -> Path:
    override = os.getenv("AG_ACTIVATOR_SETTINGS_PATH")
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        legacy_path = _resolve_base_dir() / SETTINGS_FILE
        if legacy_path.exists():
            return legacy_path
        return get_user_data_dir() / SETTINGS_FILE
    return _resolve_base_dir() / SETTINGS_FILE


SETTINGS_PATH = _resolve_settings_path()

# Field descriptions for detailed user view
FIELD_DESCRIPTIONS = {
    "Cuenta activa": "Estado de la cuenta del usuario en el sistema. Si está ACTIVA: puede crear dispositivos y recibir alertas. Si está INACTIVA: no puede acceder ni recibir notificaciones (cuenta bloqueada o suspendida).",
    "Dispositivo activado": "Estado del dispositivo registrado. Si está ACTIVADO: puede recibir alertas en tiempo real. Si está DESACTIVADO: no recibe notificaciones, aunque la cuenta esté activa.",
    "FCM activo": "Firebase Cloud Messaging habilitado. Indica si el dispositivo puede recibir notificaciones push.",
    "FCM actualizado": "Última fecha y hora en que se actualizó el estado de FCM del dispositivo.",
    "FCM antiguedad": "Tiempo transcurrido desde la última actualización de FCM. Ayuda a detectar dispositivos desincronizados.",
    "FCM error": "Último error registrado al intentar enviar notificaciones push. Puede indicar problemas de conectividad o configuración.",
    "Device ID": "Identificador único del dispositivo. Se genera al activar la app por primera vez.",
    "Dispositivos registrados": "Cantidad total de dispositivos registrados para este usuario (Límite: 1 dispositivo activo por usuario con sustitución automática).",
}
