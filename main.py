from __future__ import annotations

import logging
import platform
from logging.handlers import RotatingFileHandler
import sys
import tkinter as tk
from tkinter import messagebox

from activator.constants import get_user_data_dir
from activator.ui import ActivationProgramApp
from activator.utils import get_local_ip

logger = logging.getLogger(__name__)


def _detect_environment() -> None:
    """Detecta y registra información del entorno de ejecución."""
    os_name = platform.system()
    os_version = platform.release()
    python_version = platform.python_version()
    local_ip = get_local_ip()
    environment = (
        f"Operating System: {os_name} {os_version}; Python: {python_version}; "
        f"Local Network IP: {local_ip if local_ip else 'Unable to detect'}"
    )
    logger.info(environment)
    if sys.stdout is None:
        return
    
    print("\n" + "="*70)
    print("  Angel Guardian - User Activation Program")
    print("="*70)
    print(f"Operating System: {os_name} {os_version}")
    print(f"Python Version: {python_version}")
    print(f"Local Network IP: {local_ip if local_ip else 'Unable to detect'}")
    print("="*70 + "\n")


def main() -> None:
    if getattr(sys, "frozen", False):
        log_path = get_user_data_dir() / "logs" / "activator.log"
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                log_path,
                maxBytes=1_000_000,
                backupCount=3,
                encoding="utf-8",
            )
        except OSError as exc:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror(
                "No se puede iniciar el Activador",
                f"No se pudo crear el registro de diagnóstico ({type(exc).__name__}). "
                "Comprueba los permisos de la carpeta de datos local del usuario.",
                parent=root,
            )
            root.destroy()
            raise SystemExit(2) from None
        logging.basicConfig(
            level=logging.INFO,
            format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
            handlers=[handler],
            force=True,
        )
    else:
        logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    
    # Show environment info at startup
    _detect_environment()

    start_minimized = "--minimized" in sys.argv
    root = tk.Tk()
    app = ActivationProgramApp(root)
    if start_minimized and getattr(app, "_system_tray", None) and app._system_tray.available:
        root.withdraw()
    root.mainloop()


if __name__ == "__main__":
    main()
