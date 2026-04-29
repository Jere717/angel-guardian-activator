from __future__ import annotations

import logging
import tkinter as tk
import platform

from activator.ui import ActivationProgramApp
from activator.utils import get_local_ip


def _detect_environment() -> None:
    """Detecta y registra información del entorno de ejecución."""
    os_name = platform.system()
    os_version = platform.release()
    python_version = platform.python_version()
    local_ip = get_local_ip()
    
    print("\n" + "="*70)
    print("  Angel Guardian - User Activation Program")
    print("="*70)
    print(f"Operating System: {os_name} {os_version}")
    print(f"Python Version: {python_version}")
    print(f"Local Network IP: {local_ip if local_ip else 'Unable to detect'}")
    print("="*70 + "\n")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    
    # Show environment info at startup
    _detect_environment()
    
    root = tk.Tk()
    ActivationProgramApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
