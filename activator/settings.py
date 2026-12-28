from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import tempfile
import json

from activator.constants import DEFAULT_BASE_URL, DEFAULT_REFRESH_SECONDS, SETTINGS_PATH

logger = logging.getLogger(__name__)


@dataclass
class AppSettings:
    base_url: str
    auth_token: str
    auto_refresh: bool
    refresh_seconds: int
    window_geometry: str
    discovered_ip: str = ""  # IP descubierta via beacon (diagnostics)
    last_known_ip: str = ""  # Última IP que funcionó (para reconexión después de reinicio servidor)
    personal_maestros_url: str = ""
    estudiantes_url: str = ""
    familias_url: str = ""
    selected_server_profile: str = "personal_maestros"
    use_localhost_for_api: bool = False
    server_qr_url: str = ""
    low_resource_mode: bool = False
    institution_name: str = "Escuela de Agrotécnica N° 717"
    institution_subtitle: str = "Sistema Táctico de Acreditación Escolar"
    school_max_years: int = 7
    last_backup_at: str = ""
    configuration_issues: list[str] = field(default_factory=list)


def detect_low_hardware() -> bool:
    """Detecta automáticamente si la PC tiene 5.5 GB de RAM o menos (Netbooks de 4GB RAM)."""
    try:
        import os
        if hasattr(os, "sysconf") and "SC_PAGE_SIZE" in os.sysconf_names:
            ram_bytes = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
            return (ram_bytes / (1024 ** 3)) <= 5.5
    except Exception:
        pass
    try:
        import ctypes
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
        mem = MEMORYSTATUSEX()
        mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            return (mem.ullTotalPhys / (1024 ** 3)) <= 5.5
    except Exception:
        pass
    return False


def load_settings() -> AppSettings:
    settings_path = Path(SETTINGS_PATH)
    data = {}
    configuration_issues: list[str] = []
    if settings_path.exists():
        try:
            data = json.loads(settings_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("El archivo de configuración debe contener un objeto JSON.")
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            logger.warning("No se pudieron cargar los ajustes (%s).", type(exc).__name__)
            configuration_issues.append(
                "No se pudo leer settings.json. Corrige el JSON o restaura una copia válida; "
                "se usarán valores predeterminados."
            )
            data = {}

    def read_bool(name: str, default: bool) -> bool:
        value = data.get(name, default)
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"1", "true", "yes", "y", "on"}:
                return True
            if normalized in {"0", "false", "no", "n", "off"}:
                return False
        configuration_issues.append(
            f"El ajuste {name} no es un booleano válido; se usará el valor predeterminado."
        )
        return default

    default_low = detect_low_hardware()
    default_refresh = 30 if default_low else DEFAULT_REFRESH_SECONDS
    try:
        refresh_seconds = int(data.get("refresh_seconds", default_refresh))
        if not 1 <= refresh_seconds <= 3600:
            configuration_issues.append(
                "refresh_seconds debe estar entre 1 y 3600; se usará el intervalo predeterminado."
            )
            refresh_seconds = default_refresh
    except (TypeError, ValueError):
        logger.warning("Intervalo de actualización inválido; se usa el valor predeterminado.")
        configuration_issues.append(
            "refresh_seconds no es un número válido; se usará el intervalo predeterminado."
        )
        refresh_seconds = default_refresh
    try:
        school_max_years = int(data.get("school_max_years", 7))
        if not 1 <= school_max_years <= 12:
            configuration_issues.append(
                "school_max_years debe estar entre 1 y 12; se usará 7."
            )
            school_max_years = 7
    except (TypeError, ValueError):
        logger.warning("Configuración de ciclo escolar inválida; se usa el valor predeterminado.")
        configuration_issues.append(
            "school_max_years no es un número válido; se usará 7."
        )
        school_max_years = 7
    auth_token = str(data.get("auth_token") or "")
    if not auth_token.strip():
        configuration_issues.append(
            "No hay token de administración configurado; las operaciones protegidas pueden "
            "ser rechazadas. Configura auth_token y el token correspondiente en el servidor."
        )
    return AppSettings(
        base_url=str(data.get("base_url") or DEFAULT_BASE_URL),
        auth_token=auth_token,
        auto_refresh=read_bool("auto_refresh", False),
        refresh_seconds=refresh_seconds,
        window_geometry=str(data.get("window_geometry") or ""),
        discovered_ip=str(data.get("discovered_ip") or ""),
        last_known_ip=str(data.get("last_known_ip") or ""),
        personal_maestros_url=str(data.get("personal_maestros_url") or ""),
        estudiantes_url=str(data.get("estudiantes_url") or ""),
        familias_url=str(data.get("familias_url") or ""),
        selected_server_profile=str(data.get("selected_server_profile") or "personal_maestros"),
        use_localhost_for_api=read_bool("use_localhost_for_api", False),
        server_qr_url=str(data.get("server_qr_url") or ""),
        low_resource_mode=read_bool("low_resource_mode", default_low),
        institution_name=str(data.get("institution_name", "Escuela de Agrotécnica N° 717")),
        institution_subtitle=str(data.get("institution_subtitle", "Sistema Táctico de Acreditación Escolar")),
        school_max_years=school_max_years,
        last_backup_at=str(data.get("last_backup_at") or ""),
        configuration_issues=configuration_issues,
    )

    # Auto-reparación atómica: Si faltaban claves en settings.json local, re-guardar para autocompletar
    default_keys = set(AppSettings.__dataclass_fields__.keys()) - {"configuration_issues"}
    missing_keys = default_keys - set(data.keys())
    if missing_keys and settings_path.exists():
        try:
            save_settings(settings)
            logger.info("Auto-completadas %d claves faltantes en %s", len(missing_keys), settings_path.name)
        except Exception:
            pass

    return settings


def save_settings(settings: AppSettings) -> None:
    settings_path = Path(SETTINGS_PATH)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    persisted_settings = {
        key: value
        for key, value in settings.__dict__.items()
        if key != "configuration_issues"
    }
    content = json.dumps(persisted_settings, indent=2, ensure_ascii=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{settings_path.name}.",
        suffix=".tmp",
        dir=settings_path.parent,
        text=True,
    )
    temp_path = Path(temp_name)
    try:
        if os.name != "nt":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as settings_file:
            settings_file.write(content)
            settings_file.flush()
            os.fsync(settings_file.fileno())
        os.replace(temp_path, settings_path)
        if os.name != "nt":
            os.chmod(settings_path, 0o600)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
        raise
