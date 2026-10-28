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
    if settings_path.exists():
        try:
            data = json.loads(settings_path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    default_low = detect_low_hardware()
    default_refresh = 30 if default_low else DEFAULT_REFRESH_SECONDS
    return AppSettings(
        base_url=data.get("base_url", DEFAULT_BASE_URL),
        auth_token=data.get("auth_token", ""),
        auto_refresh=bool(data.get("auto_refresh", False)),
        refresh_seconds=int(data.get("refresh_seconds", default_refresh)),
        window_geometry=data.get("window_geometry", ""),
        discovered_ip=data.get("discovered_ip", ""),
        last_known_ip=data.get("last_known_ip", ""),
        personal_maestros_url=data.get("personal_maestros_url", ""),
        estudiantes_url=data.get("estudiantes_url", ""),
        familias_url=data.get("familias_url", ""),
        selected_server_profile=data.get("selected_server_profile", "personal_maestros"),
        use_localhost_for_api=bool(data.get("use_localhost_for_api", False)),
        server_qr_url=data.get("server_qr_url", ""),
        low_resource_mode=bool(data.get("low_resource_mode", default_low)),
        institution_name=str(data.get("institution_name", "Escuela de Agrotécnica N° 717")),
        institution_subtitle=str(data.get("institution_subtitle", "Sistema Táctico de Acreditación Escolar")),
        school_max_years=int(data.get("school_max_years", 7)),
    )


def save_settings(settings: AppSettings) -> None:
    import os
    settings_path = Path(SETTINGS_PATH)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = settings_path.with_suffix(".tmp")
    content = json.dumps(settings.__dict__, indent=2, ensure_ascii=True)
    temp_path.write_text(content, encoding="utf-8")
    os.replace(temp_path, settings_path)
