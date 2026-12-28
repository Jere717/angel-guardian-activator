from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
import sys
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import tkinter as tk
import unicodedata
from tkinter import filedialog, messagebox, ttk, scrolledtext
from typing import Callable, Dict, List, Optional
from urllib.parse import urlsplit

from PIL import ImageTk
import requests

from activator.api import ApiClient, BeaconListener, explain_api_error
from activator.constants import (
    APP_TITLE,
    DEFAULT_BASE_URL,
    DEFAULT_LOCALHOST_URL,
    DEFAULT_REFRESH_SECONDS,
    BEACON_DISCOVERY_TIMEOUT,
    BEACON_FALLBACK_IP,
    FIELD_DESCRIPTIONS,
    get_user_data_dir,
)
from activator.qr import build_activation_qr_data, build_qr_photo, build_server_qr_data
from activator.settings import AppSettings, load_settings, save_settings
from activator.utils import get_local_ip
from activator.icons import create_icon, set_icon_color
from activator.system_tray import SystemTray
from activator.theme import apply_theme

logger = logging.getLogger(__name__)


def _is_https_url(value: str) -> bool:
    try:
        return urlsplit((value or "").strip()).scheme.lower() == "https"
    except ValueError:
        return False


def _parse_backup_dt(raw):
    from datetime import datetime, timezone
    if not raw:
        return None
    try:
        raw = raw.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class TooltipManager:
    """Reusable tooltip manager that keeps a single Toplevel alive."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.tipwindow: Optional[tk.Toplevel] = None
        self.label: Optional[tk.Label] = None
        self._bindings: Dict[tk.Widget, List[tuple[str, str]]] = {}
        self._tooltips: Dict[tk.Widget, dict[str, object]] = {}
        self._after_id: Optional[str] = None
        self._scheduled_widget: Optional[tk.Widget] = None
        self._active_widget: Optional[tk.Widget] = None
        self._palette = {
            "tooltip_bg": "#FFF8F0",
            "tooltip_fg": "#5B4338",
            "tooltip_border": "#E4CBB9",
        }
        self._font: tuple = ("TkDefaultFont", 9)

        try:
            self.root.bind_all("<Button-1>", lambda _e: self._hide(), add="+")
        except Exception:
            pass

    def bind(self, widget: tk.Widget, text: str, delay: int = 500) -> None:
        if not text:
            return

        self._tooltips[widget] = {"text": text, "delay": max(0, int(delay))}
        bindings = [
            ("<Enter>", widget.bind("<Enter>", lambda _event, w=widget: self._on_enter(w), add="+")),
            ("<Leave>", widget.bind("<Leave>", lambda _event, w=widget: self._on_leave(w), add="+")),
            ("<Motion>", widget.bind("<Motion>", lambda event, w=widget: self._on_motion(w, event), add="+")),
            ("<Button-1>", widget.bind("<Button-1>", lambda _event, w=widget: self._on_click(w), add="+")),
            ("<ButtonRelease-1>", widget.bind("<ButtonRelease-1>", lambda _event, w=widget: self._on_click(w), add="+")),
            ("<Unmap>", widget.bind("<Unmap>", lambda _event, w=widget: self._on_leave(w), add="+")),
            ("<Destroy>", widget.bind("<Destroy>", lambda _event, w=widget: self._on_destroy(w), add="+")),
        ]
        self._bindings[widget] = [(sequence, bind_id) for sequence, bind_id in bindings if bind_id]

    def _on_click(self, widget: tk.Widget) -> None:
        self._cancel_pending_show()
        if self._scheduled_widget is widget:
            self._scheduled_widget = None
        self._hide()

    def destroy(self) -> None:
        self._cancel_pending_show()
        self._hide()
        for widget, bindings in list(self._bindings.items()):
            for sequence, bind_id in bindings:
                try:
                    widget.unbind(sequence, bind_id)
                except tk.TclError:
                    continue
        self._bindings.clear()
        self._tooltips.clear()

    def set_palette(self, palette: Dict[str, str], font: tuple | None = None) -> None:
        self._palette = {
            "tooltip_bg": palette.get("tooltip_bg", self._palette["tooltip_bg"]),
            "tooltip_fg": palette.get("tooltip_fg", self._palette["tooltip_fg"]),
            "tooltip_border": palette.get("tooltip_border", self._palette["tooltip_border"]),
        }
        if font is not None:
            self._font = font
        if self.label is not None:
            try:
                self.label.configure(
                    background=self._palette["tooltip_bg"],
                    foreground=self._palette["tooltip_fg"],
                    highlightbackground=self._palette["tooltip_border"],
                    highlightcolor=self._palette["tooltip_border"],
                    font=self._font,
                )
            except tk.TclError:
                return

    def _on_enter(self, widget: tk.Widget) -> None:
        tooltip = self._tooltips.get(widget)
        if not tooltip:
            return
        self._cancel_pending_show()
        self._active_widget = None
        self._scheduled_widget = widget
        try:
            self._after_id = self.root.after(int(tooltip["delay"]), lambda w=widget: self._show(w))
        except (tk.TclError, RuntimeError):
            self._after_id = None
            self._scheduled_widget = None

    def _on_leave(self, widget: tk.Widget) -> None:
        if self._scheduled_widget is widget:
            self._scheduled_widget = None
        self._cancel_pending_show()
        if self._active_widget is widget:
            self._hide()

    def _on_motion(self, widget: tk.Widget, event: tk.Event) -> None:
        if self._active_widget is not widget or self.tipwindow is None:
            return
        try:
            self.tipwindow.geometry(f"+{event.x_root + 10}+{event.y_root + 10}")
        except tk.TclError:
            self._hide()

    def _on_destroy(self, widget: tk.Widget) -> None:
        self._tooltips.pop(widget, None)
        self._bindings.pop(widget, None)
        if self._scheduled_widget is widget:
            self._scheduled_widget = None
        if self._active_widget is widget:
            self._hide()

    def _cancel_pending_show(self) -> None:
        if not self._after_id:
            return
        try:
            self.root.after_cancel(self._after_id)
        except (tk.TclError, RuntimeError):
            pass
        self._after_id = None

    def _ensure_tipwindow(self) -> Optional[tk.Toplevel]:
        if self.tipwindow is not None:
            try:
                if self.tipwindow.winfo_exists():
                    return self.tipwindow
            except tk.TclError:
                pass
            self.tipwindow = None
            self.label = None

        try:
            self.tipwindow = tk.Toplevel(self.root)
            self.tipwindow.wm_overrideredirect(True)
            self.tipwindow.attributes("-topmost", True)
            self.label = tk.Label(
                self.tipwindow,
                justify="left",
                background=self._palette["tooltip_bg"],
                foreground=self._palette["tooltip_fg"],
                relief="solid",
                borderwidth=1,
                highlightthickness=1,
                highlightbackground=self._palette["tooltip_border"],
                highlightcolor=self._palette["tooltip_border"],
                font=self._font,
                wraplength=250,
                padx=8,
                pady=6,
            )
            self.label.pack()
            self.tipwindow.withdraw()
        except (tk.TclError, RuntimeError):
            self.tipwindow = None
            self.label = None
        return self.tipwindow

    def _show(self, widget: tk.Widget) -> None:
        self._after_id = None
        tooltip = self._tooltips.get(widget)
        if not tooltip or self._scheduled_widget is not widget or not widget.winfo_exists():
            return

        tipwindow = self._ensure_tipwindow()
        if tipwindow is None or self.label is None:
            return

        try:
            x = widget.winfo_rootx() + 10
            y = widget.winfo_rooty() + widget.winfo_height() + 5
            self.label.configure(text=str(tooltip["text"]))
            tipwindow.geometry(f"+{x}+{y}")
            tipwindow.deiconify()
            tipwindow.lift()
            self._active_widget = widget
            self._scheduled_widget = None
        except (tk.TclError, RuntimeError):
            self._hide()

    def _hide(self) -> None:
        self._cancel_pending_show()
        self._active_widget = None
        self._scheduled_widget = None
        if self.tipwindow is None:
            return
        try:
            if self.tipwindow.winfo_exists():
                self.tipwindow.withdraw()
        except (tk.TclError, RuntimeError):
            self.tipwindow = None
            self.label = None


def _parse_grade(value: str) -> Optional[str]:
    cleaned = value.strip().upper()
    if not cleaned:
        return None
    # Máximo 3 caracteres (ej: 6B, 7MO, 1A)
    return cleaned[:3]


class TkLogHandler(logging.Handler):
    def __init__(self, text_widget: tk.Text) -> None:
        super().__init__()
        self.text_widget = text_widget
        self._queue: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._closed = False
        self._poll_ms = 100
        self._schedule_drain()

    def emit(self, record: logging.LogRecord) -> None:
        msg = self.format(record)
        if self._closed:
            return
        self._queue.put(msg)

    def _append(self, msg: str) -> None:
        try:
            if not self.text_widget.winfo_exists():
                return
            self.text_widget.configure(state="normal")
            self.text_widget.insert("end", msg + "\n")
            self.text_widget.configure(state="disabled")
            self.text_widget.see("end")
        except tk.TclError:
            return

    def _schedule_drain(self) -> None:
        if self._closed:
            return
        try:
            self.text_widget.after(self._poll_ms, self._drain)
        except (tk.TclError, RuntimeError):
            self._closed = True

    def _drain(self) -> None:
        if self._closed:
            return
        try:
            if not self.text_widget.winfo_exists():
                self._closed = True
                return
        except tk.TclError:
            self._closed = True
            return
        while True:
            try:
                msg = self._queue.get_nowait()
            except queue.Empty:
                break
            self._append(msg)
        self._schedule_drain()


class ActivationProgramApp:
    def restore_window_to_foreground(self) -> None:
        """Restaura la ventana del Activador desminimizando y trayéndola al frente (Windows 11 Win32 Native Focus)."""
        if getattr(self, "_closing", False):
            return

        def _do_restore() -> None:
            try:
                self.root.deiconify()
                self.root.state("normal")
                self.root.lift()
                self.root.focus_force()
                self.root.attributes("-topmost", True)
                if sys.platform == "win32":
                    try:
                        import ctypes
                        hwnd = self.root.winfo_id()
                        ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                        ctypes.windll.user32.SetForegroundWindow(hwnd)
                    except Exception:
                        pass
                self.root.after(150, lambda: self.root.attributes("-topmost", False))
            except tk.TclError:
                pass

        try:
            self.root.after(0, _do_restore)
        except (tk.TclError, RuntimeError):
            pass

    def _handle_tkinter_exception(self, exc_type, exc_value, exc_traceback) -> None:
        """Capturador global defensivo para prevenir cierres inesperados de Tkinter."""
        logger.error("Excepción no controlada en la UI del Activador:", exc_info=(exc_type, exc_value, exc_traceback))
        try:
            messagebox.showwarning(
                "Aviso del Sistema",
                "Ocurrió un inconveniente temporal en la interfaz. El sistema continúa operando normalmente."
            )
        except Exception:
            pass

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.report_callback_exception = self._handle_tkinter_exception
        self._ui_callbacks: queue.Queue[Callable[[], None]] = queue.Queue()
        self._ui_callback_job: Optional[str] = None
        self._closing = False
        self.root.title(APP_TITLE)
        self.root.minsize(800, 600)

        try:
            if sys.platform == "win32":
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("angelguardian.activator.gui.v5")
            from PIL import ImageTk
            from activator.system_tray import SystemTray
            icon_img = SystemTray._create_image()
            photo_icon = ImageTk.PhotoImage(icon_img)
            self.root.iconphoto(True, photo_icon)
            self.root._app_window_icon = photo_icon
        except Exception as icon_err:
            logger.debug("No se pudo establecer el icono de ventana en Activador: %s", icon_err)

        self._settings = load_settings()
        self._tooltip_manager = TooltipManager(self.root)
        if self._settings.window_geometry:
            self.root.geometry(self._settings.window_geometry)

        self.server_profile_names = {
            "personal_maestros": "Personal/Maestros",
            "estudiantes": "Estudiantes",
            "familias": "Familias",
        }
        self.server_profile_label_to_key = {label: key for key, label in self.server_profile_names.items()}
        self.server_profile_var = tk.StringVar(
            value=self.server_profile_names.get(self._settings.selected_server_profile, "Personal/Maestros")
        )
        self.personal_maestros_url_var = tk.StringVar(value=self._settings.personal_maestros_url)
        self.estudiantes_url_var = tk.StringVar(value=self._settings.estudiantes_url)
        self.familias_url_var = tk.StringVar(value=self._settings.familias_url)

        starting_url = self._profile_url(self.server_profile_label_to_key.get(self.server_profile_var.get(), "personal_maestros"))
        if not starting_url:
            starting_url = self._settings.base_url
        if self._settings.use_localhost_for_api:
            starting_url = DEFAULT_LOCALHOST_URL
        self.api = ApiClient(starting_url, self._settings.auth_token)
        self.base_url_var = tk.StringVar(value=starting_url)
        self.use_localhost_var = tk.BooleanVar(value=self._settings.use_localhost_for_api)
        profile_url = self._profile_url(self.server_profile_label_to_key.get(self.server_profile_var.get(), "personal_maestros"))
        qr_url = self._settings.server_qr_url or profile_url or self._settings.base_url
        self.server_qr_url_var = tk.StringVar(value=qr_url)
        self.dni_var = tk.StringVar()
        self.first_name_var = tk.StringVar()
        self.last_name_var = tk.StringVar()
        self.grade_var = tk.StringVar()
        self.role_var = tk.StringVar(value="estudiante")
        self.rank_var = tk.StringVar(value="Maestro")
        self.search_var = tk.StringVar()
        self.user_count_var = tk.StringVar(value="Cargando usuarios...")
        self.audit_current_page = 1
        self.search_field_var = tk.StringVar(value="Todos")
        self.filter_var = tk.StringVar(value="Todos")
        self.role_filter_var = tk.StringVar(value="Todos")
        self.activation_search_var = tk.StringVar()
        self.activation_user_var = tk.StringVar()
        self.activation_link_var = tk.StringVar(value="-")
        self.activation_status_var = tk.StringVar(value="Sin credencial generada")
        self.qr_ttl_var = tk.StringVar(value="24 Horas")
        self.auto_approve_var = tk.BooleanVar(value=True)
        self.auto_refresh_var = tk.BooleanVar(value=self._settings.auto_refresh)
        self.refresh_seconds_var = tk.StringVar(value=str(self._settings.refresh_seconds))
        self.low_resource_var = tk.BooleanVar(value=getattr(self._settings, "low_resource_mode", False))
        self.institution_name_var = tk.StringVar(value=getattr(self._settings, "institution_name", "Escuela de Agrotécnica Nro. 717"))
        self.institution_subtitle_var = tk.StringVar(value=getattr(self._settings, "institution_subtitle", "Sistema Táctico de Acreditación Escolar"))
        self.school_max_years_var = tk.StringVar(value=str(getattr(self._settings, "school_max_years", 7)))

        self.code_var = tk.StringVar(value="-")
        self.selected_note_var = tk.StringVar(value="-")
        self.selected_note_updated_var = tk.StringVar(value="-")
        self.expires_var = tk.StringVar(value="-")
        self.qr_data_var = tk.StringVar(value="-")
        self.server_qr_data_var = tk.StringVar(value=build_server_qr_data(starting_url))
        self.status_var = tk.StringVar(value="Listo")
        self.connection_var = tk.StringVar(value="Desconectado")
        self.cloud_connection_var = tk.StringVar(value="Sin comprobar")
        self.connection_diagnostic_var = tk.StringVar(
            value=(
                " ".join(self._settings.configuration_issues)
                or "Usa «Actualizar conexión» para comprobar el servidor."
            )
        )
        self.discovered_ip_var = tk.StringVar(value=self._settings.discovered_ip or "-")
        self.local_ip_var = tk.StringVar(value=get_local_ip() or "-")

        self.selected_id_var = tk.StringVar(value="-")
        self.selected_uid_var = tk.StringVar(value="-")
        self.selected_dni_var = tk.StringVar(value="-")
        self.selected_first_name_var = tk.StringVar(value="-")
        self.selected_full_name_var = tk.StringVar(value="-")
        self.selected_profile_var = tk.StringVar(value="-")
        self.selected_last_name_var = tk.StringVar(value="-")
        self.selected_rank_var = tk.StringVar(value="-")
        self.selected_role_var = tk.StringVar(value="-")
        self.selected_grade_var = tk.StringVar(value="-")
        self.selected_active_var = tk.StringVar(value="-")
        self.selected_account_var = tk.StringVar(value="-")
        self.selected_fcm_var = tk.StringVar(value="-")
        self.selected_fcm_updated_at_var = tk.StringVar(value="-")
        self.selected_fcm_error_var = tk.StringVar(value="-")
        self.selected_fcm_age_var = tk.StringVar(value="-")
        self.selected_device_var = tk.StringVar(value="-")
        self.selected_device_count_var = tk.StringVar(value="-")
        self.selected_activated_at_var = tk.StringVar(value="-")

        self._qr_photo: Optional[ImageTk.PhotoImage] = None
        self._server_qr_photo: Optional[ImageTk.PhotoImage] = None
        self._last_server_qr_data = ""
        self._qr_expires_at: Optional[datetime] = None
        self._qr_countdown_job: Optional[str] = None
        self._server_qr_refresh_job: Optional[str] = None
        self._users: Dict[int, dict] = {}
        self._rows: Dict[int, str] = {}
        self._last_selected_user_id: Optional[int] = None # NUEVO: Rastrear ultimo seleccionado
        self._activation_selected_user_id: Optional[int] = None
        self._activation_user_options: Dict[str, int] = {}
        self._activation_stacked: Optional[bool] = None
        self._current_auto_approve: Optional[bool] = None
        self._activation_create_expanded = False
        self._user_code_history: Dict[str, List[dict]] = self._load_user_code_history_file()
        self._auto_purge_obsolete_qr_history(days=180)
        self._auto_refresh_job: Optional[str] = None
        self._discovery_in_progress = False # NUEVO: Evitar multiples hilos de beacon
        self._initial_connection_job_ids: List[str] = []
        self._initial_connection_completed = False
        self._initial_connection_in_progress = False

        self._build_styles()
        self._build_ui()
        self._schedule_ui_callback_drain()
        self._configure_logging()
        for issue in self._settings.configuration_issues:
            logger.warning("Configuración del Activador: %s", issue)
        self._bind_events()
        self._toggle_grade_field()

        if self.auto_refresh_var.get():
            self._schedule_auto_refresh()

        self._discover_beacon()
        self._schedule_initial_connection_attempts()

    # -------------------- UI --------------------
    def _build_styles(self) -> None:
        style = ttk.Style()
        self.colors, self.fonts = apply_theme(style, self.root)
        self.root.configure(background=self.colors["bg"])
        self._tooltip_manager.set_palette(self.colors, self.fonts["small"])

    def _check_and_render_backup_banner(self) -> None:
        last_str = getattr(self._settings, "last_backup_at", "") or ""
        days = 999
        if last_str:
            try:
                raw = last_str.strip()
                if raw.endswith("Z"):
                    raw = raw[:-1] + "+00:00"
                dt = datetime.fromisoformat(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                days = (datetime.now(timezone.utc) - dt).days
            except Exception:
                days = 999

        if days < 30 or not getattr(self, "_server_backup_checked", False):
            if hasattr(self, "_backup_banner_frame"):
                self._backup_banner_frame.pack_forget()
            return

        if not hasattr(self, "_backup_banner_frame"):
            return

        for w in self._backup_banner_frame.winfo_children():
            w.destroy()

        is_connected = "Conectado" in (self.connection_var.get() or "")
        days_text = "nunca se ha realizado" if days >= 999 else f"hace {days} días"

        if is_connected:
            msg = f"⚠️ AVISO DE RESPALDO COMPLETO: {days_text.capitalize()} un respaldo del sistema (.AGBACKUP). Te sugerimos descargar la copia de seguridad a un pendrive o disco externo."

            ttk.Label(
                self._backup_banner_frame,
                text=msg,
                style="Muted.TLabel",
                font=self.fonts["small_bold"],
                foreground=self.colors.get("warning", "#D97706"),
                wraplength=700,
                justify="left",
            ).pack(side="left", padx=(0, 10))

            btn_do_backup = ttk.Button(
                self._backup_banner_frame,
                text="📦 Descargar Respaldo Completo (.AGBACKUP)",
                style="Accent.TButton",
                command=self._download_full_system_backup_action,
            )
            btn_do_backup.pack(side="right")
            self._tooltip_manager.bind(
                btn_do_backup,
                "Descarga directamente del Servidor Central el paquete completo (.AGBACKUP) con la Base de Datos PostgreSQL, configuraciones y plantillas"
            )
        else:
            msg = f"⚠️ AVISO DE RESPALDO: {days_text.capitalize()} un respaldo completo (.AGBACKUP), pero el Servidor Central está DESCONECTADO. Inicia el servidor para realizarlo."

            ttk.Label(
                self._backup_banner_frame,
                text=msg,
                style="Muted.TLabel",
                font=self.fonts["small_bold"],
                foreground=self.colors.get("warning", "#D97706"),
                wraplength=700,
                justify="left",
            ).pack(side="left", padx=(0, 10))

            btn_do_backup = ttk.Button(
                self._backup_banner_frame,
                text="🔄 Reintentar Conexión",
                style="Ghost.TButton",
                command=self._manual_connection_refresh,
            )
            btn_do_backup.pack(side="right")
            self._tooltip_manager.bind(
                btn_do_backup,
                "Intenta reconectar con el Servidor Central para habilitar la descarga del respaldo completo (.AGBACKUP)"
            )

        self._backup_banner_frame.pack(fill="x", side="top")

    def _build_ui(self) -> None:
        # Inicialización de diccionarios de navegación v8.0.1 (Fix crash)
        self._views = {}
        self._nav_buttons = {}
        self._nav_icons = {}
        self._current_view = None

        main = ttk.Frame(self.root, style="App.TFrame")
        main.pack(fill="both", expand=True)

        header = tk.Canvas(main, height=82, highlightthickness=0, bg=self.colors["bg"])
        header.pack(fill="x")
        header.bind("<Configure>", self._draw_header)
        self.header = header

        # Banner Preventivo de Copia de Seguridad (> 30 días)
        self._backup_banner_frame = ttk.Frame(main, padding=(12, 6), style="Panel.TFrame")
        self._check_and_render_backup_banner()

        # Contenedor para Sidebar + Contenido
        body_container = ttk.Frame(main, style="App.TFrame")
        body_container.pack(fill="both", expand=True)

        # BARRA LATERAL (v8.0)
        nav = ttk.Frame(body_container, width=188, padding=(8, 18), style="Nav.TFrame")
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False) # Mantener ancho fijo
        self._build_navbar(nav)

        # ÁREA DE CONTENIDO
        view_stack = ttk.Frame(body_container, style="App.TFrame")
        view_stack.pack(side="left", fill="both", expand=True)
        view_stack.rowconfigure(0, weight=1)
        view_stack.columnconfigure(0, weight=1)
        self._view_stack = view_stack

        # Creación secuencial de vistas
        home_view = self._create_view("home", padding=18)
        self._build_home_view(home_view)

        users_view = self._create_view("users", padding=18)
        self._build_users_view(users_view)

        gatilladores_view = self._create_view("gatilladores", padding=18)
        self._build_gatilladores_view(gatilladores_view)

        details_view = self._create_view("details", padding=18)
        self._build_details_view(details_view)

        config_view = self._create_view("config", padding=18)
        self._build_config_view(config_view)

        activity_view = self._create_view("activity", padding=18)
        self._build_activity_view(activity_view)

        self._show_view("users")

        status = ttk.Frame(main, padding=(18, 8), style="App.TFrame")
        status.pack(fill="x")

        # Barra de estado principal
        self.status_label = ttk.Label(status, textvariable=self.status_var, style="Status.TLabel")
        self.status_label.pack(side="left")

    def _log(self, message: str, level: str = "INFO") -> None:
        """Escribe un mensaje de log y actualiza la barra de estado."""
        if level == "ERROR":
            self.status_label.configure(foreground=self.colors["danger"])
        else:
            self.status_label.configure(foreground=self.colors["muted"])

    def _build_navbar(self, frame: ttk.Frame) -> None:
        nav_groups = [
            (
                "PADRÓN Y ACTIVACIÓN",
                [
                    ("users", "users", "1. Padrón & Usuarios", "Buscar, cargar CSV y administrar padrón de usuarios"),
                    ("home", "home", "2. Activar Celular (QR)", "Preparar y generar credenciales QR de activación"),
                    ("details", "history", "3. Detalle y Carnets PNG", "Consultar la ficha, carnets en PNG e historial"),
                ],
            ),
            ("DISPOSITIVOS", [("gatilladores", "device", "Gatilladores", "Administrar dispositivos autorizados")]),
            (
                "SISTEMA",
                [
                    ("config", "settings", "Configuración", "Configurar conectividad y perfiles"),
                    ("activity", "audit", "Auditoría", "Consultar actividad y registros"),
                    ("manual", "help", "Ayuda / Manual", "Abrir el manual completo de usuario y guía de administración"),
                ],
            ),
        ]
        for group, items in nav_groups:
            ttk.Label(frame, text=group, style="NavSection.TLabel").pack(
                side="top", anchor="w", fill="x", padx=8, pady=(10, 4)
            )
            for key, icon_name, label, tooltip in items:
                row = ttk.Frame(frame, style="Nav.TFrame")
                row.pack(side="top", fill="x", pady=2)
                icon = create_icon(
                    row,
                    icon_name,
                    self.colors["nav_inactive_fg"],
                    size=18,
                    background=self.colors["nav_bg"],
                )
                icon.pack(side="left", padx=(8, 3))
                btn = ttk.Button(
                    row,
                    text=label,
                    style="Nav.TButton",
                    command=lambda k=key: self._show_view(k),
                )
                btn.pack(side="left", fill="x", expand=True)
                icon.bind("<Button-1>", lambda _event, k=key: self._show_view(k))
                self._tooltip_manager.bind(icon, tooltip)
                self._nav_buttons[key] = btn
                self._nav_icons[key] = icon

    def _open_help_manual(self) -> None:
        """Abre el manual de ayuda táctico del Activador en el navegador (msedge/chrome) sin requerir servidor activo."""
        import webbrowser
        import os
        try:
            docs_file = Path(__file__).resolve().parent.parent / "docs" / "index.html"
            base_url = getattr(self._settings, "base_url", DEFAULT_BASE_URL)
            port = "8717"
            if base_url and ":" in base_url:
                try:
                    port = base_url.split(":")[-1].split("/")[0]
                except Exception:
                    pass
            url_http = f"http://127.0.0.1:{port}/static/activator_help/index.html"
            target = docs_file.as_uri() if docs_file.exists() else url_http

            if sys.platform == "win32":
                res = os.system(f'start msedge "{target}" 2>nul')
                if res != 0:
                    res = os.system(f'start chrome "{target}" 2>nul')
                if res != 0:
                    os.system(f'start "" "{url_http}" 2>nul')
            else:
                webbrowser.open(target)
        except Exception as e:
            logger.warning("Error abriendo el manual de ayuda: %s", e)

    def _show_view(self, key: str) -> None:
        if key == "manual":
            self._open_help_manual()
            return
        view = self._views.get(key)
        if not view:
            return
        view.tkraise()
        self._current_view = key
        for view_key, button in self._nav_buttons.items():
            style = "NavActive.TButton" if view_key == key else "Nav.TButton"
            button.configure(style=style)
            icon_color = self.colors["nav_active_fg"] if view_key == key else self.colors["nav_inactive_fg"]
            set_icon_color(self._nav_icons[view_key], icon_color)

        if key == "home":
            self.local_ip_var.set(get_local_ip() or "-")
        elif key == "activity":
            self._refresh_audit_table()

    def _create_view(self, key: str, padding: int) -> ttk.Frame:
        frame = ttk.Frame(self._view_stack, padding=padding, style="App.TFrame")
        frame.grid(row=0, column=0, sticky="nsew")
        self._views[key] = frame
        return frame

    def _build_home_view(self, frame: ttk.Frame) -> None:
        container = ttk.Frame(frame, style="App.TFrame")
        container.pack(fill="both", expand=True)
        body = self._build_scrollable_panel(container)

        ttk.Label(body, text="2. Activar Celular (QR)", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            body,
            text="Identifica al usuario, selecciona su perfil y emite su credencial QR de activación.",
            style="PageMuted.TLabel",
        ).pack(anchor="w", pady=(0, 12))

        steps = ttk.Frame(body, style="App.TFrame")
        steps.pack(fill="x", pady=(0, 10))
        for column, (text, style_name) in enumerate(
            (
                ("1  Identificar", "StepActive.TLabel"),
                ("2  Completar datos", "Step.TLabel"),
                ("3  Generar credencial", "Step.TLabel"),
                ("4  Activar en la app", "Step.TLabel"),
            )
        ):
            steps.columnconfigure(column, weight=1, uniform="steps")
            ttk.Label(steps, text=text, style=style_name, anchor="center").grid(
                row=0, column=column, sticky="ew", padx=(0 if column == 0 else 4, 0)
            )

        self.activation_workspace = ttk.Frame(body, style="App.TFrame")
        self.activation_workspace.pack(fill="both", expand=True)
        self.activation_workspace.columnconfigure(0, weight=1, uniform="activation")
        self.activation_workspace.columnconfigure(1, weight=1, uniform="activation")
        self.activation_workspace.bind("<Configure>", self._reflow_activation_workspace)

        self.activation_identity_card = ttk.Frame(self.activation_workspace, padding=14, style="Panel.TFrame")
        self.activation_identity_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        for column in range(2):
            self.activation_identity_card.columnconfigure(column, weight=1, uniform="identity")
        ttk.Label(self.activation_identity_card, text="Identificar y completar datos", style="CardTitle.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(self.activation_identity_card, text="PASO 1 · 2", style="Activation.TLabel").grid(
            row=0, column=1, sticky="e"
        )
        ttk.Label(
            self.activation_identity_card,
            text="Busca por DNI, UID o nombre en la lista sincronizada, o registra una persona nueva.",
            style="Muted.TLabel",
            wraplength=420,
            justify="left",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 12))

        search_row = ttk.Frame(self.activation_identity_card, style="Panel.TFrame")
        search_row.grid(row=2, column=0, columnspan=2, sticky="ew")
        search_row.columnconfigure(0, weight=1)
        self.activation_search_entry = ttk.Entry(search_row, textvariable=self.activation_search_var)
        self.activation_search_entry.grid(row=0, column=0, sticky="ew")
        self.activation_search_entry.bind("<Down>", self._focus_user_combo_and_post)
        self.activation_search_entry.bind("<Return>", self._confirm_activation_search)
        ttk.Button(
            search_row,
            text="Buscar / actualizar",
            style="Ghost.TButton",
            command=self._refresh_all,
        ).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(
            search_row,
            text="+ Nuevo Usuario",
            style="Accent.TButton",
            command=lambda: self._open_create_user_dialog(),
        ).grid(row=0, column=2, padx=(4, 0))
        ttk.Button(
            search_row,
            text="👥 Ir al Padrón",
            style="Ghost.TButton",
            command=lambda: self._show_view("users"),
        ).grid(row=0, column=3, padx=(4, 0))

        ttk.Label(self.activation_identity_card, text="Coincidencias", style="Muted.TLabel").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(10, 3)
        )
        self.activation_user_combo = ttk.Combobox(
            self.activation_identity_card,
            textvariable=self.activation_user_var,
            state="readonly",
        )
        self.activation_user_combo.grid(row=4, column=0, columnspan=2, sticky="ew")
        self.activation_user_combo.bind("<<ComboboxSelected>>", self._on_activation_user_selected)

        selected_card = ttk.Frame(self.activation_identity_card, padding=10, style="Subtle.TFrame")
        selected_card.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        selected_card.columnconfigure(1, weight=1)
        ttk.Label(selected_card, text="USUARIO SELECCIONADO", style="Muted.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(selected_card, textvariable=self.selected_full_name_var, style="Section.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(5, 8)
        )
        for row, (label, variable) in enumerate(
            (
                ("DNI", self.selected_dni_var),
                ("UID", self.selected_uid_var),
                ("Rol / curso / cargo", self.selected_profile_var),
                ("Cuenta activa", self.selected_account_var),
                ("Dispositivo activado", self.selected_active_var),
            ),
            start=2,
        ):
            ttk.Label(selected_card, text=label, style="Muted.TLabel").grid(row=row, column=0, sticky="w", pady=2)
            ttk.Label(selected_card, textvariable=variable, wraplength=260).grid(
                row=row, column=1, sticky="w", padx=(8, 0), pady=2
            )

        btn_view_details_from_activation = ttk.Button(
            selected_card,
            text="📄 Ver Ficha & Carnet PNG",
            style="Ghost.TButton",
            command=self._open_details_for_selected_user,
        )
        btn_view_details_from_activation.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self._tooltip_manager.bind(btn_view_details_from_activation, "Abrir ficha completa, tutores vinculados e imprimir carnet PNG")

        self.activation_credential_card = ttk.Frame(self.activation_workspace, padding=14, style="Panel.TFrame")
        self.activation_credential_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self.activation_credential_card.columnconfigure(0, weight=1)
        credential_header = ttk.Frame(self.activation_credential_card, style="Panel.TFrame")
        credential_header.grid(row=0, column=0, sticky="ew")
        ttk.Label(credential_header, text="Credencial de activación", style="CardTitle.TLabel").pack(side="left")
        ttk.Label(credential_header, text="PASO 3", style="Activation.TLabel").pack(side="right")
        ttk.Label(
            self.activation_credential_card,
            text="Genera un código real para el usuario seleccionado y comparte su QR o enlace.",
            style="Muted.TLabel",
            wraplength=360,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(4, 10))

        options = ttk.Frame(self.activation_credential_card, padding=10, style="Subtle.TFrame")
        options.grid(row=2, column=0, sticky="ew")
        options.columnconfigure(1, weight=1)
        ttk.Label(options, text="Validez", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.activation_qr_ttl_combo = ttk.Combobox(
            options,
            textvariable=self.qr_ttl_var,
            state="readonly",
            width=18,
            values=[
                "15 Minutos",
                "30 Minutos",
                "1 Hora",
                "24 Horas",
                "7 Días",
                "Sin Expiración",
                "Personalizado (Min)",
            ],
        )
        self.activation_qr_ttl_combo.grid(row=0, column=1, sticky="e")
        self.activation_qr_ttl_combo.bind("<<ComboboxSelected>>", self._on_qr_ttl_selected)
        self.activation_auto_approve = ttk.Checkbutton(
            options,
            text="Auto-aprobar en la nube",
            variable=self.auto_approve_var,
        )
        self.activation_auto_approve.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self._tooltip_manager.bind(
            self.activation_auto_approve,
            "Activado: el usuario puede ingresar desde cualquier red. Desactivado: la activación queda pendiente del servidor local.",
        )

        self.generate_btn = ttk.Button(
            self.activation_credential_card,
            text="★ GENERAR CÓDIGO Y MOSTRAR QR",
            style="Accent.TButton",
            command=self._generate_code,
        )
        self.generate_btn.grid(row=3, column=0, sticky="ew", pady=(12, 12))

        qr_summary = ttk.Frame(self.activation_credential_card, padding=12, style="Activation.TFrame")
        qr_summary.grid(row=4, column=0, sticky="ew")
        qr_summary.columnconfigure(0, weight=1)
        ttk.Label(qr_summary, text="ESTADO DE ACTIVACIÓN", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.activation_status_badge = ttk.Label(
            qr_summary,
            textvariable=self.activation_status_var,
            style="Activation.TLabel",
            font=self.fonts["small_bold"],
        )
        self.activation_status_badge.grid(
            row=0, column=1, sticky="e"
        )
        ttk.Label(qr_summary, text="Código Numérico de 6 Dígitos", style="Muted.TLabel").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Label(
            qr_summary,
            textvariable=self.code_var,
            font=("Cascadia Mono", 18, "bold"),
            foreground=self.colors.get("accent_emerald_bright", "#34D399"),
        ).grid(row=2, column=0, sticky="w")
        ttk.Label(qr_summary, text="Vencimiento", style="Muted.TLabel").grid(
            row=1, column=1, sticky="w", padx=(10, 0), pady=(8, 0)
        )
        ttk.Label(qr_summary, textvariable=self.expires_var, wraplength=130).grid(
            row=2, column=1, sticky="w", padx=(10, 0)
        )

        qr_frame = ttk.Frame(self.activation_credential_card, padding=12, style="QRCode.TFrame")
        qr_frame.grid(row=5, column=0, sticky="ew", pady=(10, 8))
        self.qr_label = tk.Label(
            qr_frame,
            background=self.colors["card"],
            foreground=self.colors["muted"],
            text="Seleccione un usuario para iniciar",
            font=self.fonts["small"],
        )
        self.qr_label.pack(anchor="center", pady=4)

        # --- BARRA DE COMPARTIR Y EXPORTAR ---
        share_card = ttk.Frame(self.activation_credential_card, padding=8, style="Subtle.TFrame")
        share_card.grid(row=6, column=0, sticky="ew", pady=(8, 6))
        share_card.columnconfigure(0, weight=1)

        share_row1 = ttk.Frame(share_card, style="Subtle.TFrame")
        share_row1.pack(fill="x", pady=(0, 4))
        for col in range(3):
            share_row1.columnconfigure(col, weight=1, uniform="share_r1")

        ttk.Button(
            share_row1,
            text="✉ WhatsApp",
            style="Accent.TButton",
            command=self._copy_activation_package,
        ).grid(row=0, column=0, sticky="ew", padx=2, pady=2)

        ttk.Button(
            share_row1,
            text="☍ Copiar Enlace",
            style="Ghost.TButton",
            command=self._copy_magic_link,
        ).grid(row=0, column=1, sticky="ew", padx=2, pady=2)

        ttk.Button(
            share_row1,
            text="📋 Copiar Código",
            style="Ghost.TButton",
            command=lambda: self._copy_single_field(self.code_var.get(), "Código de Activación"),
        ).grid(row=0, column=2, sticky="ew", padx=2, pady=2)

        share_row2 = ttk.Frame(share_card, style="Subtle.TFrame")
        share_row2.pack(fill="x")
        for col in range(2):
            share_row2.columnconfigure(col, weight=1, uniform="share_r2")

        self.export_card_btn = ttk.Button(
            share_row2,
            text="🖶 Exportar Carnet (PNG)",
            style="Ghost.TButton",
            command=self._export_accreditation_card,
        )
        self.export_card_btn.grid(row=0, column=0, sticky="ew", padx=2, pady=2)

        self.clear_btn = ttk.Button(
            share_row2,
            text="✕ Limpiar QR",
            style="Ghost.TButton",
            command=self._clear_qr,
        )
        self.clear_btn.grid(row=0, column=1, sticky="ew", padx=2, pady=2)

        # --- HISTORIAL INTEGRADO DE QRS ANTERIORES DE ESTE USUARIO ---
        history_hdr = ttk.Frame(self.activation_credential_card, style="Panel.TFrame")
        history_hdr.grid(row=7, column=0, sticky="ew", pady=(4, 2))
        ttk.Label(history_hdr, text="📄 QRs Anteriores de este Usuario", style="Muted.TLabel", font=self.fonts["small_bold"]).pack(side="left")

        btn_reload_home = ttk.Button(
            history_hdr,
            text="⟳ Re-desplegar",
            style="Ghost.TButton",
            command=self._reload_qr_from_history,
        )
        btn_reload_home.pack(side="right")
        self._tooltip_manager.bind(btn_reload_home, "Vuelve a mostrar en la tarjeta el QR seleccionado del historial")

        hist_frame = ttk.Frame(self.activation_credential_card, style="Panel.TFrame")
        hist_frame.grid(row=8, column=0, sticky="ew")

        cols = ("created_at", "code", "expires_at", "method", "status")
        self.user_codes_tree_home = ttk.Treeview(hist_frame, columns=cols, show="headings", height=3)
        self.user_codes_tree_home.heading("created_at", text="Creación")
        self.user_codes_tree_home.heading("code", text="Código")
        self.user_codes_tree_home.heading("expires_at", text="Expiración")
        self.user_codes_tree_home.heading("method", text="Modo")
        self.user_codes_tree_home.heading("status", text="Estado")

        self.user_codes_tree_home.column("created_at", width=110, anchor="center")
        self.user_codes_tree_home.column("code", width=80, anchor="center")
        self.user_codes_tree_home.column("expires_at", width=110, anchor="center")
        self.user_codes_tree_home.column("method", width=100, anchor="center")
        self.user_codes_tree_home.column("status", width=80, anchor="center")

        sb_home = ttk.Scrollbar(hist_frame, orient="vertical", command=self.user_codes_tree_home.yview)
        self.user_codes_tree_home.configure(yscrollcommand=sb_home.set)
        self.user_codes_tree_home.pack(side="left", fill="x", expand=True)
        sb_home.pack(side="right", fill="y")
        self.user_codes_tree_home.bind("<Double-1>", lambda _e: self._reload_qr_from_history())

        self._refresh_activation_user_options()

    def _activation_form_field(
        self,
        parent: ttk.Frame,
        label: str,
        variable: tk.StringVar,
        row: int,
        column: int,
        *,
        padx: tuple[int, int] = (0, 0),
    ) -> ttk.Entry:
        ttk.Label(parent, text=label, style="Muted.TLabel").grid(
            row=row, column=column, sticky="w", padx=padx
        )
        entry = ttk.Entry(parent, textvariable=variable)
        entry.grid(row=row + 1, column=column, sticky="ew", padx=padx, pady=(2, 8))
        return entry

    def _toggle_activation_create_form(self) -> None:
        self._activation_create_expanded = not self._activation_create_expanded
        if self._activation_create_expanded:
            self.activation_create_form.grid()
            self.activation_create_toggle.configure(text="Ocultar registro")
            self.activation_dni_entry.focus_set()
        else:
            self.activation_create_form.grid_remove()
            self.activation_create_toggle.configure(text="Registrar usuario nuevo")

    def _format_activation_user_option(self, user_id: int, user: dict) -> str:
        name = " ".join(
            part for part in (str(user.get("first_name") or "").strip(), str(user.get("last_name") or "").strip())
            if part
        )
        return (
            f"{user_id} · {name or 'Usuario sin nombre'} · "
            f"DNI {user.get('dni') or '-'} · UID {user.get('uid') or '-'}"
        )

    def _get_clean_search_query(self, target: str = "search") -> str:
        if target == "activation":
            var = getattr(self, "activation_search_var", None)
            entry = getattr(self, "activation_search_entry", None)
        else:
            var = getattr(self, "search_var", None)
            entry = getattr(self, "search_entry", None)

        if not var:
            return ""

        val = var.get().strip()
        if not val:
            return ""

        if entry and getattr(entry, "placeholder_active", False):
            return ""

        val_lower = val.lower()
        if "escriba dni" in val_lower or "busqueda" in val_lower or "..." in val_lower:
            return ""

        return val

    def _refresh_activation_user_options(self) -> None:
        if not hasattr(self, "activation_user_combo"):
            return

        raw_query = self._get_clean_search_query("activation")
        query = raw_query.casefold()

        exact_matches = []
        prefix_matches = []
        sub_matches = []

        for user_id, user in sorted(self._users.items()):
            dni = str(user.get("dni") or "").strip().casefold()
            uid = str(user.get("uid") or "").strip().casefold()
            fn = str(user.get("first_name") or "").strip().casefold()
            ln = str(user.get("last_name") or "").strip().casefold()
            full_name = f"{fn} {ln}".strip()
            role = str(user.get("role") or "").strip().casefold()
            user_id_str = str(user_id)

            searchable = f"{user_id_str} {uid} {dni} {full_name} {role}"

            if not query:
                exact_matches.append((user_id, user))
                continue

            if query in (dni, uid, full_name, fn, ln, user_id_str):
                exact_matches.append((user_id, user))
            elif dni.startswith(query) or uid.startswith(query) or fn.startswith(query) or ln.startswith(query) or user_id_str.startswith(query):
                prefix_matches.append((user_id, user))
            elif query in searchable:
                sub_matches.append((user_id, user))

        sorted_users = exact_matches + prefix_matches + sub_matches

        options: Dict[str, int] = {}
        for user_id, user in sorted_users:
            label = self._format_activation_user_option(user_id, user)
            options[label] = user_id

        self._activation_user_options = options
        self.activation_user_combo.configure(values=list(options.keys()))

        if query and options:
            top_label = next(iter(options.keys()))
            top_user_id = options[top_label]
            self.activation_user_var.set(top_label)

            if getattr(self, "_activation_selected_user_id", None) != top_user_id:
                self._populate_selected(top_user_id)

            try:
                if len(options) > 1 and self.root.focus_get() == self.activation_search_entry:
                    self.activation_user_combo.post()
            except Exception:
                pass
        elif not query:
            try:
                self.activation_user_combo.unpost()
            except Exception:
                pass
            selected_id = getattr(self, "_activation_selected_user_id", None) or getattr(self, "_last_selected_user_id", None)
            selected_option = next(
                (label for label, option_user_id in options.items() if option_user_id == selected_id),
                "",
            )
            if selected_option:
                self.activation_user_var.set(selected_option)
            else:
                self.activation_user_var.set("")
        else:
            try:
                self.activation_user_combo.unpost()
            except Exception:
                pass
            self.activation_user_var.set("")

    def _focus_user_combo_and_post(self, _event=None) -> str:
        if hasattr(self, "activation_user_combo"):
            self.activation_user_combo.focus_set()
            try:
                self.activation_user_combo.post()
            except Exception:
                pass
        return "break"

    def _confirm_activation_search(self, _event=None) -> str:
        if hasattr(self, "activation_user_combo"):
            try:
                self.activation_user_combo.unpost()
            except Exception:
                pass
        self._on_activation_user_selected()
        if hasattr(self, "generate_btn") and self.generate_btn:
            self.generate_btn.focus_set()
        return "break"

    def _on_activation_user_selected(self, _event=None) -> None:
        user_id = self._activation_user_options.get(self.activation_user_var.get())
        if user_id is not None:
            self._populate_selected(user_id)

    def _reflow_activation_workspace(self, event: Optional[tk.Event] = None) -> None:
        if not hasattr(self, "activation_workspace"):
            return
        width = event.width if event is not None else self.activation_workspace.winfo_width()
        stacked = width < 760
        if stacked == self._activation_stacked:
            return

        self._activation_stacked = stacked
        if stacked:
            self.activation_workspace.columnconfigure(0, weight=1, uniform="")
            self.activation_workspace.columnconfigure(1, weight=0, uniform="")
            self.activation_identity_card.grid_configure(
                row=0, column=0, columnspan=2, sticky="ew", padx=0, pady=(0, 10)
            )
            self.activation_credential_card.grid_configure(
                row=1, column=0, columnspan=2, sticky="ew", padx=0, pady=(0, 8)
            )
        else:
            self.activation_workspace.columnconfigure(0, weight=1, uniform="activation")
            self.activation_workspace.columnconfigure(1, weight=1, uniform="activation")
            self.activation_identity_card.grid_configure(
                row=0, column=0, columnspan=1, sticky="nsew", padx=(0, 6), pady=0
            )
            self.activation_credential_card.grid_configure(
                row=0, column=1, columnspan=1, sticky="nsew", padx=(6, 0), pady=0
            )

    def _build_home_card(
        self,
        parent: ttk.Frame,
        row: int,
        column: int,
        title: str,
        subtitle: str,
        key: str,
    ) -> None:
        card = ttk.Frame(parent, padding=14, style="HomeCard.TFrame")
        card.grid(row=row, column=column, sticky="nsew", padx=6, pady=6)
        title_label = ttk.Label(card, text=title, style="HomeTitle.TLabel")
        title_label.pack(anchor="w")
        body_label = ttk.Label(
            card,
            text=subtitle,
            style="HomeBody.TLabel",
            wraplength=260,
            justify="left",
        )
        body_label.pack(anchor="w", pady=(6, 0))

        def _on_click(_event=None) -> None:
            self._show_view(key)

        for widget in (card, title_label, body_label):
            widget.bind("<Button-1>", _on_click)
            widget.configure(cursor="hand2")

    def _build_users_view(self, parent: ttk.Frame) -> None:
        container = ttk.Frame(parent, style="App.TFrame")
        container.pack(fill="both", expand=True)
        body = self._build_scrollable_panel(container)

        header_frame = ttk.Frame(body, style="App.TFrame")
        header_frame.pack(fill="x", pady=(0, 8))

        heading_left = ttk.Frame(header_frame, style="App.TFrame")
        heading_left.pack(side="left", fill="x", expand=True)

        ttk.Label(heading_left, text="Padrón General de Usuarios", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            heading_left,
            text="Gestión de alumnos, personal y tutores. Carga masiva, búsqueda y emisión de activaciones.",
            style="PageMuted.TLabel",
        ).pack(anchor="w")

        # --- INSIGNIA COMPACTA DE CONECTIVIDAD DUAL (ESQUINA SUPERIOR DERECHA) ---
        status_badge = ttk.Frame(header_frame, padding=(8, 4), style="Panel.TFrame")
        status_badge.pack(side="right", anchor="n")

        ttk.Label(status_badge, text="🖥️ API LAN", style="Muted.TLabel", font=self.fonts["small_bold"]).pack(side="left", padx=(0, 4))
        lbl_conn = ttk.Label(status_badge, textvariable=self.connection_var, font=self.fonts["small_bold"])
        lbl_conn.pack(side="left", padx=(0, 6))

        ttk.Label(status_badge, text="☁️ Nube PHP", style="Muted.TLabel", font=self.fonts["small_bold"]).pack(side="left", padx=(6, 4))
        lbl_cloud = ttk.Label(status_badge, textvariable=self.cloud_connection_var, font=self.fonts["small_bold"])
        lbl_cloud.pack(side="left", padx=(0, 6))

        lbl_ip = ttk.Label(status_badge, textvariable=self.local_ip_var, style="Muted.TLabel")
        lbl_ip.pack(side="left", padx=(4, 6))

        btn_ref = ttk.Button(
            status_badge,
            text="⟳",
            width=3,
            style="Ghost.TButton",
            command=self._manual_connection_refresh,
        )
        btn_ref.pack(side="left")
        self._tooltip_manager.bind(lbl_conn, "Conexión local con el Servidor Central Python en la red escolar (Puerto 8717)")
        self._tooltip_manager.bind(lbl_cloud, "Estado del enlace de notificaciones y sincronización en la Nube cPanel")
        self._tooltip_manager.bind(btn_ref, "Refrescar estado de conectividad (API LAN y Nube PHP)")

        list_card = ttk.Frame(body, padding=14, style="Panel.TFrame")
        list_card.pack(fill="both", expand=True)
        self._build_user_list(list_card)

    def _build_gatilladores_view(self, parent: ttk.Frame) -> None:
        container = ttk.Frame(parent, style="App.TFrame")
        container.pack(fill="both", expand=True)
        body = self._build_scrollable_panel(container)

        ttk.Label(body, text="Gestión de Gatilladores", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            body,
            text="Panel de mando táctico para autorizar al personal y gestionar terminales de emisión.",
            style="PageMuted.TLabel",
        ).pack(anchor="w", pady=(0, 10))

        main_grid = ttk.Frame(body, style="App.TFrame")
        main_grid.pack(fill="both", expand=True)
        main_grid.columnconfigure(0, weight=3)
        main_grid.columnconfigure(1, weight=2)
        main_grid.rowconfigure(0, weight=1)

        # ==========================================
        # COLUMNA IZQUIERDA: ASIGNACIÓN Y LISTA (MASTER)
        # ==========================================
        left_col = ttk.Frame(main_grid, style="App.TFrame")
        left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        # Panel de Asignación
        assign_card = ttk.Frame(left_col, padding=12, style="Panel.TFrame")
        assign_card.pack(fill="x", pady=(0, 10))
        ttk.Label(assign_card, text="Otorgar Privilegios Tácticos", style="Section.TLabel").pack(anchor="w", pady=(0, 4))

        assign_row = ttk.Frame(assign_card, style="Panel.TFrame")
        assign_row.pack(fill="x", pady=(4, 0))
        assign_row.columnconfigure(0, weight=1)

        self.staff_selector_var = tk.StringVar()
        self.staff_combo = ttk.Combobox(
            assign_row,
            textvariable=self.staff_selector_var,
            width=36,
        )
        self.staff_combo.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.staff_combo.bind("<KeyRelease>", self._on_staff_search_type)
        self.staff_combo.bind("<<ComboboxSelected>>", self._on_staff_selected)

        btn_refresh_staff = ttk.Button(
            assign_row,
            text="⟳ Refrescar",
            style="Ghost.TButton",
            command=self._refresh_staff_list,
        )
        btn_refresh_staff.grid(row=0, column=1, padx=(0, 6))
        self._tooltip_manager.bind(btn_refresh_staff, "Refrescar lista de personal elegible para otorgar rango táctico")

        btn_promote = ttk.Button(
            assign_row,
            text="👑 Otorgar Acceso Táctico",
            style="Accent.TButton",
            command=self._promote_staff_to_gatillador,
        )
        btn_promote.grid(row=0, column=2)

        # Tabla de Gatilladores
        list_card = ttk.Frame(left_col, padding=12, style="Panel.TFrame")
        list_card.pack(fill="both", expand=True)

        list_header = ttk.Frame(list_card, style="Panel.TFrame")
        list_header.pack(fill="x", pady=(0, 6))
        ttk.Label(list_header, text="Personal con Acceso Táctico", style="Section.TLabel").pack(side="left")
        ttk.Button(
            list_header,
            text="Refrescar Lista",
            style="Ghost.TButton",
            command=self._manual_connection_refresh,
        ).pack(side="right")

        # Smart Filters para Gatilladores
        gat_filter_frame = ttk.Frame(list_card, style="Panel.TFrame")
        gat_filter_frame.pack(fill="x", pady=(0, 6))

        self.gat_search_var = tk.StringVar()
        ttk.Entry(gat_filter_frame, textvariable=self.gat_search_var, width=18).pack(side="left", padx=(0, 6))
        self.gat_search_var.trace_add("write", lambda *_: self._render_user_list())

        ttk.Button(gat_filter_frame, text="🟢 Habilitados", style="Ghost.TButton", command=lambda: [self.filter_var.set("Activados"), self._render_user_list()]).pack(side="left", padx=2)
        ttk.Button(gat_filter_frame, text="👑 Directivos", style="Ghost.TButton", command=lambda: [self.role_filter_var.set("Personal"), self._render_user_list()]).pack(side="left", padx=2)
        ttk.Button(gat_filter_frame, text="👥 Todos", style="Ghost.TButton", command=lambda: [self.filter_var.set("Todos"), self.role_filter_var.set("Todos"), self._render_user_list()]).pack(side="left", padx=2)

        columns = ("id", "name", "rank", "role", "emission_status", "device", "last_activity")
        headers = {
            "id": "ID", "name": "Nombre y Apellido", "rank": "Cargo", "role": "Rol",
            "emission_status": "Estado", "device": "Dispositivo", "last_activity": "Vigilancia"
        }

        gat_table = ttk.Frame(list_card, style="Panel.TFrame")
        gat_table.pack(fill="both", expand=True)
        gat_table.rowconfigure(0, weight=1)
        gat_table.columnconfigure(0, weight=1)
        self.gat_tree = ttk.Treeview(gat_table, columns=columns, show="headings", selectmode="browse")
        for col, text in headers.items():
            self.gat_tree.heading(col, text=text)
            self.gat_tree.column(
                col,
                width=50 if col == "id" else (130 if col in ["name", "rank"] else 90),
                minwidth=45 if col == "id" else 70,
                anchor="center" if col not in ["name", "rank"] else "w",
            )
        sb = ttk.Scrollbar(gat_table, orient="vertical", command=self.gat_tree.yview)
        xsb = ttk.Scrollbar(gat_table, orient="horizontal", command=self.gat_tree.xview)
        self.gat_tree.configure(yscrollcommand=sb.set, xscrollcommand=xsb.set)
        self.gat_tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="ew")

        self.gat_tree.bind("<<TreeviewSelect>>", self._on_gat_select)

        # ==========================================
        # COLUMNA DERECHA: ESTADO DETALLADO Y CONTROL (DETAIL)
        # ==========================================
        right_col = ttk.Frame(main_grid, style="App.TFrame")
        right_col.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        # Card de Resumen Táctico del Gatillador Seleccionado
        self.gat_detail_card = ttk.Frame(right_col, padding=14, style="Panel.TFrame")
        self.gat_detail_card.pack(fill="x", pady=(0, 10))

        ttk.Label(self.gat_detail_card, text="Detalle de la Terminal Táctica", style="Section.TLabel").pack(anchor="w", pady=(0, 8))

        self.lbl_gat_name = ttk.Label(self.gat_detail_card, text="Docente: -", font=self.fonts["title"])
        self.lbl_gat_name.pack(anchor="w", pady=(2, 0))

        self.lbl_gat_role = ttk.Label(self.gat_detail_card, text="Cargo: -", style="Muted.TLabel")
        self.lbl_gat_role.pack(anchor="w", pady=(2, 0))

        self.lbl_gat_status = ttk.Label(self.gat_detail_card, text="Estado: Seleccione un docente", style="Muted.TLabel")
        self.lbl_gat_status.pack(anchor="w", pady=(2, 0))

        self.lbl_gat_device = ttk.Label(self.gat_detail_card, text="Dispositivo: -", style="Muted.TLabel")
        self.lbl_gat_device.pack(anchor="w", pady=(2, 0))

        self.lbl_gat_activity = ttk.Label(self.gat_detail_card, text="Vigilancia: -", style="Muted.TLabel")
        self.lbl_gat_activity.pack(anchor="w", pady=(2, 6))

        # Panel de Acciones Tácticas
        actions_card = ttk.Frame(right_col, padding=14, style="Panel.TFrame")
        actions_card.pack(fill="x")

        ttk.Label(actions_card, text="Acciones de Control", style="Section.TLabel").pack(anchor="w", pady=(0, 8))

        self.btn_gat_allow = ttk.Button(actions_card, text="HABILITAR ENVÍO", style="Accent.TButton", command=lambda: self._set_emission_status(True))
        self.btn_gat_allow.pack(fill="x", pady=3)
        self._tooltip_manager.bind(self.btn_gat_allow, "Autoriza a este docente a emitir alertas de emergencia desde su App.")

        self.btn_gat_block = ttk.Button(actions_card, text="BLOQUEAR ENVÍO", style="Ghost.TButton", command=lambda: self._set_emission_status(False))
        self.btn_gat_block.pack(fill="x", pady=3)
        self._tooltip_manager.bind(self.btn_gat_block, "Revoca el permiso de disparo por seguridad (Kill-Switch).")

        self.btn_gat_qr = ttk.Button(actions_card, text="GENERAR CÓDIGO / QR", style="Ghost.TButton", command=self._generate_code_for_selected_gatillador)
        self.btn_gat_qr.pack(fill="x", pady=3)
        self._tooltip_manager.bind(self.btn_gat_qr, "Genera un código temporal y QR para que el Gatillador active su App móvil.")

        self.btn_gat_devices = ttk.Button(actions_card, text="GESTIONAR SESIONES", style="Ghost.TButton", command=self._open_device_manager)
        self.btn_gat_devices.pack(fill="x", pady=3)
        self._tooltip_manager.bind(self.btn_gat_devices, "Ver lista de celulares vinculados de este docente.")

        self.btn_gat_demote = ttk.Button(actions_card, text="QUITAR ROL GATILLADOR", style="Ghost.TButton", command=self._demote_gatillador)
        self.btn_gat_demote.pack(fill="x", pady=3)
        self._tooltip_manager.bind(self.btn_gat_demote, "Remueve los privilegios tácticos del usuario.")

    def _on_gat_select(self, _event=None) -> None:
        selection = self.gat_tree.selection()
        if not selection:
            return
        vals = self.gat_tree.item(selection[0], "values")
        if not vals or len(vals) < 7:
            return
        user_id, name, rank, role, status_text, device, activity = vals[0], vals[1], vals[2], vals[3], vals[4], vals[5], vals[6]
        self.lbl_gat_name.configure(text=f"Docente: {name}")
        self.lbl_gat_role.configure(text=f"Cargo: {rank}  |  Rol: {role}")
        self.lbl_gat_status.configure(text=f"Estado de Envío: {status_text}")
        self.lbl_gat_device.configure(text=f"Dispositivo: {device}")
        self.lbl_gat_activity.configure(text=f"Última Actividad: {activity}")

    def _build_details_view(self, parent: ttk.Frame) -> None:
        """v8.0.1: Construye el contenedor con scroll para los detalles."""
        container = ttk.Frame(parent, style="App.TFrame")
        container.pack(fill="both", expand=True)
        body = self._build_scrollable_panel(container)
        self._build_details_panel(body)

    def _build_config_view(self, parent: ttk.Frame) -> None:
        body = self._build_scrollable_panel(parent)

        ttk.Label(body, text="Configuración del Sistema", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            body,
            text="Administra las conexiones al Servidor Central, perfiles de red, marca blanca e integración con la App Nativa.",
            style="PageMuted.TLabel",
        ).pack(anchor="w", pady=(0, 10))

        config_grid = ttk.Frame(body, style="App.TFrame")
        config_grid.pack(fill="both", expand=True)

        # 1. SERVIDOR API & CONEXIÓN
        conn = ttk.Frame(config_grid, padding=14, style="Panel.TFrame")
        conn.columnconfigure(0, weight=1)
        ttk.Label(conn, text="Servidor API", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(conn, textvariable=self.connection_var, style="Muted.TLabel").grid(row=0, column=1, sticky="w", padx=(8, 0))

        ttk.Entry(conn, textvariable=self.base_url_var, width=28).grid(row=1, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(conn, text="Probar", style="Ghost.TButton", command=self._test_connection).grid(
            row=1, column=1, sticky="w", padx=(8, 0), pady=(8, 0)
        )
        ttk.Button(conn, text="Guardar", style="Accent.TButton", command=self._save_settings).grid(
            row=1, column=2, sticky="w", padx=(8, 0), pady=(8, 0)
        )
        ttk.Checkbutton(conn, text="Auto refrescar", variable=self.auto_refresh_var, command=self._toggle_auto_refresh).grid(
            row=2, column=0, sticky="w", pady=(8, 0)
        )
        ttk.Checkbutton(
            conn,
            text="Usar mismo equipo (localhost)",
            variable=self.use_localhost_var,
            command=self._on_use_localhost_toggled,
        ).grid(row=2, column=1, columnspan=2, sticky="w", padx=(8, 0), pady=(8, 0))

        ttk.Label(conn, text="Intervalo de actualización").grid(row=3, column=0, sticky="w", pady=(8, 0))
        interval = ttk.Frame(conn, style="Panel.TFrame")
        interval.grid(row=3, column=1, columnspan=2, sticky="w", padx=(8, 0), pady=(8, 0))
        ttk.Entry(interval, textvariable=self.refresh_seconds_var, width=6).pack(side="left")
        ttk.Label(interval, text="segundos", style="Muted.TLabel").pack(side="left", padx=(6, 0))

        ttk.Checkbutton(
            conn,
            text="Modo de bajo consumo (autoactualización cada 30 s)",
            variable=self.low_resource_var,
            command=self._on_low_resource_toggle,
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))

        # 2. PERFILES DE SERVIDOR (REDES)
        profile_card = ttk.Frame(config_grid, padding=14, style="Panel.TFrame")
        profile_card.columnconfigure(1, weight=1)
        ttk.Label(profile_card, text="Perfiles de servidor", style="Section.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(
            profile_card,
            text="Selecciona un perfil y guarda sus URLs para cambiar de red sin editar la URL principal manualmente.",
            style="Muted.TLabel",
            wraplength=380,
            justify="left",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 8))
        ttk.Label(profile_card, text="Perfil").grid(row=2, column=0, sticky="w")
        ttk.Combobox(
            profile_card,
            textvariable=self.server_profile_var,
            values=list(self.server_profile_names.values()),
            state="readonly",
            width=20,
        ).grid(row=2, column=1, sticky="w", padx=(8, 0), pady=(0, 8))
        ttk.Label(profile_card, text="URL activa:", style="Muted.TLabel").grid(row=2, column=2, sticky="w", padx=(16, 0))
        ttk.Label(profile_card, textvariable=self.base_url_var, background=self.colors["card"]).grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(0, 12)
        )

        ttk.Label(profile_card, text="Personal/Maestros").grid(row=4, column=0, sticky="w")
        self.personal_maestros_entry = ttk.Entry(profile_card, textvariable=self.personal_maestros_url_var, width=28)
        self.personal_maestros_entry.grid(row=4, column=1, columnspan=2, sticky="ew", pady=(4, 0))
        ttk.Label(profile_card, text="Estudiantes").grid(row=5, column=0, sticky="w", pady=(8, 0))
        self.estudiantes_entry = ttk.Entry(profile_card, textvariable=self.estudiantes_url_var, width=28)
        self.estudiantes_entry.grid(row=5, column=1, columnspan=2, sticky="ew", pady=(4, 0))
        ttk.Label(profile_card, text="Familias").grid(row=6, column=0, sticky="w", pady=(8, 0))
        self.familias_entry = ttk.Entry(profile_card, textvariable=self.familias_url_var, width=28)
        self.familias_entry.grid(row=6, column=1, columnspan=2, sticky="ew", pady=(4, 0))

        ttk.Label(profile_card, text="URL para QR móvil").grid(row=7, column=0, sticky="w", pady=(16, 0))
        self.server_qr_url_entry = ttk.Entry(profile_card, textvariable=self.server_qr_url_var, width=28)
        self.server_qr_url_entry.grid(row=7, column=1, sticky="ew", pady=(16, 0))
        ttk.Button(profile_card, text="Detectar IP de PC", style="Ghost.TButton", command=self._fill_local_ip_for_qr).grid(
            row=7, column=2, sticky="w", padx=(8, 0), pady=(16, 0)
        )

        self._setup_entry_placeholder(self.personal_maestros_entry, "Ej. http://192.168.1.100:8717")
        self._setup_entry_placeholder(self.estudiantes_entry, "Ej. http://192.168.1.101:8717")
        self._setup_entry_placeholder(self.familias_entry, "Ej. http://192.168.1.102:8717")
        self._setup_entry_placeholder(self.server_qr_url_entry, "Ej. http://10.0.20.240:8717")

        # 3. MARCA BLANCA Y INSTITUCIÓN
        inst_card = ttk.Frame(config_grid, padding=14, style="Panel.TFrame")
        inst_card.columnconfigure(1, weight=1)
        ttk.Label(inst_card, text="Personalización Multiescuela (Marca Blanca)", style="Section.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(
            inst_card,
            text="Personaliza el nombre de la institución y la duración de la carrera para adaptar el sistema a cualquier colegio.",
            style="Muted.TLabel",
            wraplength=380,
            justify="left",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))

        ttk.Label(inst_card, text="Nombre Institucional").grid(row=2, column=0, sticky="w")
        ttk.Entry(inst_card, textvariable=self.institution_name_var, width=28).grid(row=2, column=1, sticky="ew", padx=(10, 0), pady=4)

        ttk.Label(inst_card, text="Lema / Subtítulo").grid(row=3, column=0, sticky="w")
        ttk.Entry(inst_card, textvariable=self.institution_subtitle_var, width=28).grid(row=3, column=1, sticky="ew", padx=(10, 0), pady=4)

        ttk.Label(inst_card, text="Años de Carrera (Duración)").grid(row=4, column=0, sticky="w")
        ttk.Entry(inst_card, textvariable=self.school_max_years_var, width=10).grid(row=4, column=1, sticky="w", padx=(10, 0), pady=4)

        # 4. QR DEL SERVIDOR PARA APP MÓVIL
        server_card = ttk.Frame(config_grid, padding=14, style="Panel.TFrame")
        ttk.Label(server_card, text="QR del Servidor", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            server_card,
            text="Paso 1: escanea este QR una sola vez para sincronizar la app móvil con el servidor.",
            style="Muted.TLabel",
            wraplength=380,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(server_card, text="IP descubierta por beacon", style="Muted.TLabel").pack(anchor="w")
        ttk.Label(server_card, textvariable=self.discovered_ip_var, background=self.colors["card"]).pack(anchor="w")
        ttk.Label(server_card, text="QR data", style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
        ttk.Label(
            server_card,
            textvariable=self.server_qr_data_var,
            wraplength=380,
            justify="left",
            background=self.colors["card"],
        ).pack(anchor="w")
        ttk.Label(server_card, text="QR Code", style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
        self.server_qr_label = tk.Label(
            server_card,
            background=self.colors["card"],
            foreground=self.colors["muted"],
        )
        self.server_qr_label.pack(anchor="center", pady=(8, 0))
        self._refresh_server_qr(force=True)

        # 5. ACTUALIZACIÓN DESDE GITHUB
        upd_card = ttk.Frame(config_grid, padding=14, style="Panel.TFrame")
        upd_card.columnconfigure(0, weight=1)
        ttk.Label(upd_card, text="Actualizaciones del Activador", style="Section.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(
            upd_card,
            text="Descarga las últimas mejoras del código desde GitHub e instala dependencias. Frecuencia recomendada: Ocasional / Tras varios meses (Desarrollo por 1 solo desarrollador).",
            style="Muted.TLabel",
            wraplength=760,
            justify="left",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))

        btn_upd_act = ttk.Button(
            upd_card,
            text="🔄 Actualizar Activador desde GitHub",
            style="Ghost.TButton",
            command=self._trigger_activator_update_action,
        )
        btn_upd_act.grid(row=2, column=0, sticky="w")
        self._tooltip_manager.bind(
            btn_upd_act,
            "Ejecuta actualizar_activador.bat, descarga el código más reciente desde GitHub y actualiza entornos"
        )

        # Reflow Responsivo Inteligente: 2x2 en pantallas anchas, 1x4 en pantallas chicas
        def _reflow_config_cards(event: Optional[tk.Event] = None) -> None:
            width = event.width if event is not None else config_grid.winfo_width()
            stacked = width < 780
            if stacked == getattr(self, "_config_stacked", None):
                return

            self._config_stacked = stacked
            if stacked:
                config_grid.columnconfigure(0, weight=1, uniform="")
                config_grid.columnconfigure(1, weight=0, uniform="")
                conn.grid_configure(row=0, column=0, columnspan=2, sticky="ew", padx=0, pady=(0, 10))
                profile_card.grid_configure(row=1, column=0, columnspan=2, sticky="ew", padx=0, pady=(0, 10))
                inst_card.grid_configure(row=2, column=0, columnspan=2, sticky="ew", padx=0, pady=(0, 10))
                server_card.grid_configure(row=3, column=0, columnspan=2, sticky="ew", padx=0, pady=(0, 10))
                upd_card.grid_configure(row=4, column=0, columnspan=2, sticky="ew", padx=0, pady=(0, 10))
            else:
                config_grid.columnconfigure(0, weight=1, uniform="cfg_col")
                config_grid.columnconfigure(1, weight=1, uniform="cfg_col")
                conn.grid_configure(row=0, column=0, columnspan=1, sticky="nsew", padx=(0, 5), pady=(0, 10))
                profile_card.grid_configure(row=0, column=1, columnspan=1, sticky="nsew", padx=(5, 0), pady=(0, 10))
                inst_card.grid_configure(row=1, column=0, columnspan=1, sticky="nsew", padx=(0, 5), pady=(0, 10))
                server_card.grid_configure(row=1, column=1, columnspan=1, sticky="nsew", padx=(5, 0), pady=(0, 10))
                upd_card.grid_configure(row=2, column=0, columnspan=2, sticky="ew", padx=0, pady=(0, 10))

        config_grid.bind("<Configure>", _reflow_config_cards)

    def _build_user_list(self, parent: ttk.Frame) -> None:
        # --- BANNER GUIADO SUPERIOR ("¿Qué deseas hacer hoy?") ---
        guided_banner = ttk.Frame(parent, padding=12, style="HomeCardHover.TFrame")
        guided_banner.grid(row=0, column=0, columnspan=6, sticky="ew", pady=(0, 10))
        guided_banner.columnconfigure(0, weight=1)
        guided_banner.columnconfigure(1, weight=1)
        guided_banner.columnconfigure(2, weight=1)

        ttk.Label(guided_banner, text="✦ Flujo Táctico de Trabajo Escolar", style="Section.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))

        # Tarjeta 1: Nuevo Registro
        card1 = ttk.Frame(guided_banner, padding=10, style="Subtle.TFrame")
        card1.grid(row=1, column=0, sticky="nsew", padx=(0, 4))

        ttk.Label(card1, text="1. Nuevo Registro", style="HomeTitle.TLabel", font=self.fonts["small_bold"]).pack(anchor="w")
        ttk.Label(card1, text="Carga la identidad de un alumno, docente o tutor nuevo.", style="Muted.TLabel", wraplength=200).pack(anchor="w", pady=(2, 6))
        btn_create_user_flow = ttk.Button(card1, text="+ Registrar Usuario", style="Accent.TButton", command=lambda: self._open_create_user_dialog())
        btn_create_user_flow.pack(fill="x")
        self._tooltip_manager.bind(btn_create_user_flow, "Abrir formulario modal para registrar a un estudiante, docente o tutor nuevo")

        # Tarjeta 2: Activar Celular (QR)
        card2 = ttk.Frame(guided_banner, padding=10, style="Subtle.TFrame")
        card2.grid(row=1, column=1, sticky="nsew", padx=2)
        ttk.Label(card2, text="2. Activar Celular (QR)", style="HomeTitle.TLabel", font=self.fonts["small_bold"]).pack(anchor="w")
        ttk.Label(card2, text="Busca a un usuario y genera su credencial QR activa.", style="Muted.TLabel", wraplength=200).pack(anchor="w", pady=(2, 6))
        btn_activate_flow = ttk.Button(card2, text="✦ Activar Celular (QR)", style="Accent.TButton", command=self._activate_selected_user_from_padrone)
        btn_activate_flow.pack(fill="x")
        self._tooltip_manager.bind(btn_activate_flow, "Ir a la pantalla de emisión con el usuario seleccionado o abrir el buscador")

        # Tarjeta 3: Ficha y Tutores
        card3 = ttk.Frame(guided_banner, padding=10, style="Subtle.TFrame")
        card3.grid(row=1, column=2, sticky="nsew", padx=(4, 0))
        ttk.Label(card3, text="3. Ficha & Tutores", style="HomeTitle.TLabel", font=self.fonts["small_bold"]).pack(anchor="w")
        ttk.Label(card3, text="Consulta datos completos y vincula tutores/hijos.", style="Muted.TLabel", wraplength=200).pack(anchor="w", pady=(2, 6))
        btn_details_flow = ttk.Button(card3, text="📄 Ver Ficha e Hijos", style="Ghost.TButton", command=self._open_details_for_selected_user)
        btn_details_flow.pack(fill="x")
        self._tooltip_manager.bind(btn_details_flow, "Ver ficha técnica, metadatos y familiares vinculados de la persona seleccionada")

        # --- TARJETA 1: BÚSQUEDA Y FILTRADO TÁCTICO DE PADRÓN ---
        search_card = ttk.Frame(parent, padding=10, style="Panel.TFrame")
        search_card.grid(row=1, column=0, columnspan=6, sticky="ew", pady=(0, 10))
        search_card.columnconfigure(0, weight=1)

        ttk.Label(search_card, text="🔍 Búsqueda y Filtrado Táctico de Padrón", style="Section.TLabel").pack(anchor="w", pady=(0, 6))

        # Fila 1: Entrada Principal de Búsqueda
        search_row_main = ttk.Frame(search_card, style="Panel.TFrame")
        search_row_main.pack(fill="x", pady=(0, 6))

        self.search_entry = ttk.Entry(search_row_main, textvariable=self.search_var)
        self.search_entry.pack(fill="x", expand=True)
        self._setup_entry_placeholder(self.search_entry, "🔍 Escriba DNI, Apellido, Nombre o UID del estudiante o docente...")

        # Fila 2: Selectores de Campo, Rol y Smart Chips de Estado
        search_row_filters = ttk.Frame(search_card, style="Panel.TFrame")
        search_row_filters.pack(fill="x")

        ttk.Label(search_row_filters, text="Campo:", style="Muted.TLabel").pack(side="left", padx=(0, 4))
        ttk.Combobox(
            search_row_filters,
            textvariable=self.search_field_var,
            values=["Todos", "UID", "DNI", "Nombre", "Apellido", "Rol", "ID", "Dispositivos", "Año"],
            state="readonly",
            width=10,
        ).pack(side="left", padx=(0, 8))

        ttk.Label(search_row_filters, text="Rol:", style="Muted.TLabel").pack(side="left", padx=(0, 4))
        ttk.Combobox(
            search_row_filters,
            textvariable=self.role_filter_var,
            values=["Todos", "Estudiantes", "Personal", "Familias"],
            state="readonly",
            width=10,
        ).pack(side="left", padx=(0, 10))

        # Divisor vertical tenue
        sep = ttk.Separator(search_row_filters, orient="vertical")
        sep.pack(side="left", fill="y", padx=8)

        # Smart Chips de Filtro Rápido
        ttk.Label(search_row_filters, text="Estado:", style="Muted.TLabel").pack(side="left", padx=(0, 4))
        ttk.Button(search_row_filters, text="👥 Todos", style="Ghost.TButton", command=lambda: [self.filter_var.set("Todos"), self.role_filter_var.set("Todos"), self.search_var.set(""), self._render_user_list()]).pack(side="left", padx=2)
        ttk.Button(search_row_filters, text="● 🔴 Pendientes", style="Ghost.TButton", command=lambda: [self.filter_var.set("Pendientes"), self._render_user_list()]).pack(side="left", padx=2)
        ttk.Button(search_row_filters, text="● 🟢 Activados", style="Ghost.TButton", command=lambda: [self.filter_var.set("Activados"), self._render_user_list()]).pack(side="left", padx=2)
        ttk.Button(search_row_filters, text="▲ ⚠️ Sin Tutor", style="Ghost.TButton", command=lambda: [self.filter_var.set("⚠️ Estudiantes Sin Tutor"), self.role_filter_var.set("Estudiantes"), self._render_user_list()]).pack(side="left", padx=2)

        # --- TARJETA DE GESTIÓN MASIVA Y HERRAMIENTAS DE PADRÓN ---
        actions_card = ttk.Frame(parent, padding=10, style="Panel.TFrame")
        actions_card.grid(row=2, column=0, columnspan=6, sticky="ew", pady=(0, 10))
        actions_card.columnconfigure(0, weight=1)

        ttk.Label(actions_card, text="⚙️ Operaciones Masivas del Padrón (Excel / Cursos)", style="Muted.TLabel", font=self.fonts["small_bold"]).pack(anchor="w", pady=(0, 6))

        actions_toolbar = ttk.Frame(actions_card, style="Panel.TFrame")
        actions_toolbar.pack(fill="x")
        for col in range(5):
            actions_toolbar.columnconfigure(col, weight=1, uniform="act_toolbar_grid")

        btn_csv_wizard = ttk.Button(
            actions_toolbar,
            text="↓ Importar CSV (Excel)",
            style="Accent.TButton",
            command=self._open_import_csv_dialog,
        )
        btn_csv_wizard.grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        self._tooltip_manager.bind(btn_csv_wizard, "Abrir el asistente de carga masiva CSV con guía de columnas y descarga de plantilla")

        btn_csv_export = ttk.Button(
            actions_toolbar,
            text="↑ Exportar CSV",
            style="Ghost.TButton",
            command=self._export_users_csv,
        )
        btn_csv_export.grid(row=0, column=1, sticky="ew", padx=2, pady=2)
        self._tooltip_manager.bind(btn_csv_export, "Exportar la lista actual del padrón oficial a un archivo CSV (Excel)")

        btn_bulk_qr = ttk.Button(actions_toolbar, text="🖶 QRs en Lote", style="Ghost.TButton", command=self._bulk_generate_qrs_by_grade)
        btn_bulk_qr.grid(row=0, column=2, sticky="ew", padx=2, pady=2)
        self._tooltip_manager.bind(btn_bulk_qr, "Generar e imprimir credenciales QR en lote por curso o división")

        btn_bulk_promote = ttk.Button(actions_toolbar, text="▲ Promoción Masiva", style="Ghost.TButton", command=self._bulk_promote_grades)
        btn_bulk_promote.grid(row=0, column=3, sticky="ew", padx=2, pady=2)
        self._tooltip_manager.bind(btn_bulk_promote, "Avanzar de año a divisiones completas al finalizar el ciclo lectivo")

        self.refresh_btn = ttk.Button(actions_toolbar, text="⟳ Sincronizar", style="Ghost.TButton", command=self._refresh_all)
        self.refresh_btn.grid(row=0, column=4, sticky="ew", padx=2, pady=2)
        self._tooltip_manager.bind(self.refresh_btn, "Descarga la lista más reciente de usuarios cargados o creados en el servidor")

        # --- TARJETA 3: TABLA DEL PADRÓN Y ACCIONES SOBRE SELECCIÓN ---
        table_card = ttk.Frame(parent, padding=10, style="Panel.TFrame")
        table_card.grid(row=3, column=0, columnspan=6, sticky="nsew", pady=(0, 0))
        table_card.columnconfigure(0, weight=1)
        table_card.rowconfigure(1, weight=1)

        table_hdr = ttk.Frame(table_card, style="Panel.TFrame")
        table_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        table_hdr.columnconfigure(0, weight=1)

        hdr_actions = ttk.Frame(table_hdr, style="Panel.TFrame")
        hdr_actions.pack(side="left", fill="x", expand=True)
        for col in range(2):
            hdr_actions.columnconfigure(col, weight=1, uniform="sel_action_grid")

        btn_activate_selected = ttk.Button(
            hdr_actions,
            text="✦ Activar Celular (QR)",
            style="Accent.TButton",
            command=self._activate_selected_user_from_padrone,
        )
        btn_activate_selected.grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        self._tooltip_manager.bind(btn_activate_selected, "Ir a la pestaña de activación con el usuario seleccionado para generar su QR")

        btn_details_selected = ttk.Button(
            hdr_actions,
            text="📄 Ver Ficha e Hijos",
            style="Ghost.TButton",
            command=self._open_details_for_selected_user,
        )
        btn_details_selected.grid(row=0, column=1, sticky="ew", padx=2, pady=2)
        self._tooltip_manager.bind(btn_details_selected, "Ver ficha técnica completa, tutores e hijos del usuario seleccionado")

        ttk.Label(table_hdr, textvariable=self.user_count_var, style="Muted.TLabel", font=("JetBrains Mono", 9, "bold")).pack(
            side="right", padx=(8, 0)
        )

        columns = (
            "user_id",
            "uid",
            "first_name",
            "last_name",
            "rank",
            "role",
            "is_gatillador",
            "initial_grade",
            "activated",
            "device_count",
            "activated_at",
        )
        table_frame = ttk.Frame(table_card, style="Panel.TFrame")
        table_frame.grid(row=1, column=0, sticky="nsew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="extended")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="extended")

        for col, text in [
            ("user_id", "ID ⇅"),
            ("uid", "UID ⇅"),
            ("first_name", "Nombre ⇅"),
            ("last_name", "Apellido ⇅"),
            ("rank", "Cargo ⇅"),
            ("role", "Rol ⇅"),
            ("is_gatillador", "Gatillador ⇅"),
            ("initial_grade", "Año inicial ⇅"),
            ("activated", "Activado ⇅"),
            ("device_count", "Dispositivos ⇅"),
            ("activated_at", "Fecha activacion ⇅")
        ]:
            self.tree.heading(col, text=text, command=lambda _c=col: self._sort_tree_column(self.tree, _c, False))

        self.tree.column("user_id", width=50, anchor="center")
        self.tree.column("uid", width=200, anchor="w")
        self.tree.column("first_name", width=120)
        self.tree.column("last_name", width=120)
        self.tree.column("rank", width=120, anchor="center")
        self.tree.column("role", width=90, anchor="center")
        self.tree.column("is_gatillador", width=80, anchor="center")
        self.tree.column("initial_grade", width=80, anchor="center")
        self.tree.column("activated", width=80, anchor="center")
        self.tree.column("device_count", width=90, anchor="center")
        self.tree.column("activated_at", width=150)

        self.tree.tag_configure("ok", background=self.colors.get("status_active_bg", "#DCFCE7"), foreground=self.colors.get("status_active_fg", "#15803D"))
        self.tree.tag_configure("pending", background=self.colors.get("status_pending_bg", "#FEF3C7"), foreground=self.colors.get("status_pending_fg", "#B45309"))
        self.tree.tag_configure("stale_grade", background="#FEF9C3", foreground="#854D0E")
        self.tree.tag_configure("over_stay", background=self.colors.get("status_error_bg", "#FEE2E2"), foreground=self.colors.get("status_error_fg", "#B91C1C"))

        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        horizontal_scrollbar = ttk.Scrollbar(table_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=scrollbar.set, xscrollcommand=horizontal_scrollbar.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal_scrollbar.grid(row=1, column=0, sticky="ew")

        actions = ttk.Frame(parent, style="Toolbar.TFrame")
        actions.grid(row=4, column=0, columnspan=6, sticky="ew", pady=(8, 0))
        for col in range(3):
            actions.columnconfigure(col, weight=1, uniform="edit_col")

        self.edit_btn = ttk.Button(actions, text="✏️ Editar Usuario", style="Ghost.TButton", command=self._open_edit_dialog)
        self.edit_btn.grid(row=0, column=0, sticky="ew", padx=2, pady=2)

        self.manage_devices_btn = ttk.Button(actions, text="📱 Gestionar Dispositivos", style="Ghost.TButton", command=self._open_device_manager)
        self.manage_devices_btn.grid(row=0, column=1, sticky="ew", padx=2, pady=2)

        self.delete_btn = ttk.Button(actions, text="🗑️ Eliminar Usuario", style="Danger.TButton", command=self._delete_user)
        self.delete_btn.grid(row=0, column=2, sticky="ew", padx=2, pady=2)

        parent.rowconfigure(3, weight=1)
        parent.columnconfigure(0, weight=1)

    def _open_device_manager(self) -> None:
        user_id = self._selected_user_id()
        # Intentar obtener de gat_tree si no hay selección en tree principal
        if not user_id:
            selection = self.gat_tree.selection()
            if selection:
                user_id = int(self.gat_tree.item(selection[0], "values")[0])

        if not user_id:
            messagebox.showinfo("Seleccionar", "Seleccione un usuario de la lista.")
            return

        user = self._users.get(user_id, {})

        dialog = tk.Toplevel(self.root)
        dialog.title(f"Dispositivos: {user.get('name', 'Usuario')}")
        dialog.geometry("600x400")
        dialog.minsize(520, 340)
        dialog.configure(background=self.colors["bg"])
        dialog.transient(self.root)
        dialog.grab_set()

        frame = ttk.Frame(dialog, padding=20, style="App.TFrame")
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Gestión de Sesiones Remotas", style="Section.TLabel").pack(anchor="w")
        ttk.Label(frame, text="Eliminar un dispositivo cerrará la sesión en ese equipo.", style="Muted.TLabel").pack(anchor="w", pady=(0, 15))

        table_frame = ttk.Frame(frame, style="App.TFrame")
        table_frame.pack(fill="both", expand=True)
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        columns = ("id", "name", "uuid", "auth", "date")
        tree = ttk.Treeview(table_frame, columns=columns, show="headings", height=8)
        tree.heading("id", text="ID")
        tree.heading("name", text="Dispositivo")
        tree.heading("uuid", text="UUID")
        tree.heading("auth", text="Autorizado")
        tree.heading("date", text="Activación")

        tree.column("id", width=40, anchor="center")
        tree.column("name", width=150)
        tree.column("uuid", width=100)
        tree.column("auth", width=80, anchor="center")
        tree.column("date", width=120)

        sb_y = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        sb_x = ttk.Scrollbar(table_frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=sb_y.set, xscrollcommand=sb_x.set)
        tree.grid(row=0, column=0, sticky="nsew")
        sb_y.grid(row=0, column=1, sticky="ns")
        sb_x.grid(row=1, column=0, sticky="ew")

        def refresh_devices():
            for item in tree.get_children(): tree.delete(item)
            try:
                resp = self.api.get(f"/api/v1/users/{user_id}/devices")
                if resp.get("status") == "success":
                    for d in resp.get("data", {}).get("items", []):
                        tree.insert("", "end", values=(
                            d["id"],
                            d.get("device_name") or "Desconocido",
                            d["device_uuid"][:8] + "...",
                            "SI" if d.get("is_authorized_gatillador") else "NO",
                            d["activated_at"][:16].replace("T", " ")
                        ))
            except Exception as e:
                messagebox.showerror("Error", str(e))

        def delete_device():
            sel = tree.selection()
            if not sel: return
            dev_id = tree.item(sel[0], "values")[0]
            if messagebox.askyesno("Confirmar", "¿Eliminar este dispositivo? Se cerrará la sesión inmediatamente."):
                try:
                    self.api.delete(f"/api/v1/devices/{dev_id}")
                    refresh_devices()
                    self._refresh_all(silent=True)
                except Exception as e:
                    messagebox.showerror("Error", str(e))

        btn_row = ttk.Frame(dialog, padding=(20, 10), style="App.TFrame")
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Actualizar", style="Ghost.TButton", command=refresh_devices).pack(side="left")
        ttk.Button(btn_row, text="ELIMINAR DISPOSITIVO", style="Danger.TButton", command=delete_device).pack(side="right")

        refresh_devices()

    def _promote_to_gatillador(self) -> None:
        user_id = self._selected_user_id()
        password = self.gat_pass_var.get().strip()
        if not user_id:
            messagebox.showwarning("Selección", "Seleccione un usuario en la pestaña 'Usuarios' primero.")
            return
        if not password:
            messagebox.showwarning("Contraseña", "Debe definir una contraseña para el gatillador.")
            return

        def task():
            return self.api.patch(f"/api/users/{user_id}", {"is_gatillador": True, "password": password})

        def success(_):
            self.gat_pass_var.set("")
            self._refresh_all()
            messagebox.showinfo("Éxito", "Usuario promovido a Gatillador correctamente.")

        self._run_task("Promoviendo gatillador", task, success)

    def _demote_gatillador(self) -> None:
        selection = self.gat_tree.selection()
        if not selection:
            messagebox.showwarning("Selección", "Seleccione un gatillador de la lista.")
            return

        user_id = int(self.gat_tree.item(selection[0], "values")[0])
        if not messagebox.askyesno("Confirmar", "¿Está seguro de quitar los privilegios de Gatillador a este usuario?"):
            return

        def task():
            return self.api.patch(f"/api/users/{user_id}", {"is_gatillador": False})

        def success(_):
            self._refresh_all()
            messagebox.showinfo("Éxito", "Privilegios revocados.")

        self._run_task("Revocando privilegios", task, success)

    def _authorize_device(self, authorized: bool = True) -> None:
        selection = self.gat_tree.selection()
        if not selection:
            messagebox.showwarning("Selección", "Seleccione un gatillador de la lista.")
            return

        user_id = int(self.gat_tree.item(selection[0], "values")[0])
        user = self._users.get(user_id)
        device_id = user.get("device_id")

        if not device_id:
            messagebox.showwarning("Sin Dispositivo", "Este usuario no tiene ningún dispositivo vinculado aún. Debe activar la app normalmente primero.")
            return

        def task():
            return self.api.authorize_device_gatillador(device_id, authorized)

        def success(_):
            self._refresh_all()
            msg = "Dispositivo autorizado para disparar alertas." if authorized else "Autorización de disparo revocada."
            messagebox.showinfo("Éxito", msg)

        self._run_task("Actualizando autorización", task, success)

    def _build_scrollable_panel(self, parent: ttk.Frame) -> ttk.Frame:
        canvas = tk.Canvas(parent, bg=self.colors["bg"], highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        body = ttk.Frame(canvas, padding=12, style="App.TFrame")
        window_id = canvas.create_window((0, 0), window=body, anchor="nw")

        def on_body_configure(_event):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def on_canvas_configure(event):
            canvas.itemconfigure(window_id, width=event.width)

        body.bind("<Configure>", on_body_configure)
        canvas.bind("<Configure>", on_canvas_configure)

        def on_mousewheel(event):
            if event.delta:
                canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
            elif event.num == 4:
                canvas.yview_scroll(-3, "units")
            elif event.num == 5:
                canvas.yview_scroll(3, "units")

        def bind_wheel(_event):
            canvas.bind_all("<MouseWheel>", on_mousewheel)
            canvas.bind_all("<Button-4>", on_mousewheel)
            canvas.bind_all("<Button-5>", on_mousewheel)

        def unbind_wheel(_event):
            canvas.unbind_all("<MouseWheel>")
            canvas.unbind_all("<Button-4>")
            canvas.unbind_all("<Button-5>")

        canvas.bind("<Enter>", bind_wheel)
        canvas.bind("<Leave>", unbind_wheel)

        return body

    def _build_details_panel(self, parent: ttk.Frame) -> None:
        ttk.Label(parent, text="3. Ficha Institucional y Credenciales", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(parent, text="Consulta la ficha técnica del usuario, gestiona tutores vinculados y exporta carnets PNG.", style="PageMuted.TLabel").pack(
            anchor="w", pady=(0, 8)
        )

        card = ttk.Frame(parent, padding=16, style="Panel.TFrame")
        card.pack(fill="x")

        self._detail_line(card, "ID", self.selected_id_var, 0)

        # --- LÍNEA DE UID CON BOTÓN COPIAR ---
        uid_frame = ttk.Frame(card, style="Row.TFrame")
        uid_frame.grid(row=1, column=0, columnspan=4, sticky="ew", pady=3)
        ttk.Label(uid_frame, text="UID", style="Muted.TLabel").pack(side="left")
        ttk.Label(uid_frame, textvariable=self.selected_uid_var).pack(side="left", padx=(12, 0))
        btn_copy_uid = ttk.Button(uid_frame, text="Copiar", width=6, style="Ghost.TButton",
                                 command=lambda: self._copy_to_clipboard(self.selected_uid_var.get(), "UID"))
        btn_copy_uid.pack(side="right")
        self._tooltip_manager.bind(btn_copy_uid, "Copiar UID al portapapeles")

        self._detail_line(card, "DNI", self.selected_dni_var, 0, column=2)
        self._detail_line(card, "Nombre", self.selected_first_name_var, 2)
        self._detail_line(card, "Apellido", self.selected_last_name_var, 2, column=2)
        self._detail_line(card, "Cargo", self.selected_rank_var, 3)
        self._detail_line(card, "Rol", self.selected_role_var, 3, column=2)
        self._detail_line(card, "Grado inicial", self.selected_grade_var, 4)
        self._detail_line(
            card, "Cuenta activa", self.selected_account_var, 4,
            FIELD_DESCRIPTIONS.get("Cuenta activa"), column=2,
        )
        self._detail_line(
            card, "Dispositivo activado", self.selected_active_var, 5,
            FIELD_DESCRIPTIONS.get("Dispositivo activado"),
        )
        self._detail_line(
            card, "FCM activo", self.selected_fcm_var, 5,
            FIELD_DESCRIPTIONS.get("FCM activo"), column=2,
        )
        self._detail_line(
            card, "FCM actualizado", self.selected_fcm_updated_at_var, 6,
            FIELD_DESCRIPTIONS.get("FCM actualizado"),
        )
        self._detail_line(
            card, "FCM antigüedad", self.selected_fcm_age_var, 6,
            FIELD_DESCRIPTIONS.get("FCM antiguedad"), column=2,
        )
        self._detail_line(
            card, "FCM error", self.selected_fcm_error_var, 7,
            FIELD_DESCRIPTIONS.get("FCM error"),
        )
        self._detail_line(
            card, "Device ID", self.selected_device_var, 7,
            FIELD_DESCRIPTIONS.get("Device ID"), column=2,
        )
        self._detail_line(
            card, "Dispositivos registrados", self.selected_device_count_var, 8,
            FIELD_DESCRIPTIONS.get("Dispositivos registrados"),
        )
        self._detail_line(card, "Fecha activación", self.selected_activated_at_var, 8, column=2)

        button_row = ttk.Frame(parent, style="App.TFrame")
        button_row.pack(fill="x", pady=(10, 0))

        button_row = ttk.Frame(parent, style="App.TFrame")
        button_row.pack(fill="x", pady=(10, 0))

        btn_go_home = ttk.Button(
            button_row,
            text="🎫 Ir a Activar Celular (QR)",
            style="Accent.TButton",
            command=lambda: self._open_activation_from_details(),
        )
        btn_go_home.pack(side="left")
        self._tooltip_manager.bind(btn_go_home, "Ir a la pestaña de activación para emitir código QR y exportar Carnet PNG de este usuario")

        # --- SUBSECCIÓN INTEGRADA DE VINCULACIÓN FAMILIAR Y ADVERTENCIA ---
        family_card = ttk.Frame(parent, padding=12, style="Panel.TFrame")
        family_card.pack(fill="x", pady=(10, 0))
        self.details_family_card = family_card

        lbl_fam_hdr = ttk.Label(family_card, text="👥 Personas Vinculadas (Familiares / Hijos)", style="Section.TLabel")
        lbl_fam_hdr.pack(anchor="w")

        self.details_family_badge_var = tk.StringVar(value="-")
        lbl_fam_badge = ttk.Label(family_card, textvariable=self.details_family_badge_var, font=self.fonts["body_bold"])
        lbl_fam_badge.pack(anchor="w", pady=(2, 6))

        self.details_family_tree = ttk.Treeview(family_card, columns=("id", "dni", "name", "role", "status"), show="headings", height=3)
        self.details_family_tree.heading("id", text="ID")
        self.details_family_tree.heading("dni", text="DNI")
        self.details_family_tree.heading("name", text="Persona Vinculada")
        self.details_family_tree.heading("role", text="Rol")
        self.details_family_tree.heading("status", text="Estado")
        self.details_family_tree.column("id", width=35, anchor="center")
        self.details_family_tree.column("dni", width=80, anchor="center")
        self.details_family_tree.column("name", width=180, anchor="w")
        self.details_family_tree.column("role", width=80, anchor="center")
        self.details_family_tree.column("status", width=80, anchor="center")
        self.details_family_tree.pack(fill="x", expand=True, pady=(0, 6))

        fam_btn_bar = ttk.Frame(family_card)
        fam_btn_bar.pack(fill="x")

        self.fam_grade_lbl = ttk.Label(fam_btn_bar, text="Curso:", style="Muted.TLabel")
        self.fam_grade_lbl.pack(side="left", padx=(0, 2))
        self.fam_grade_filter_var = tk.StringVar(value="Todos")
        self.fam_grade_combo = ttk.Combobox(
            fam_btn_bar,
            textvariable=self.fam_grade_filter_var,
            values=["Todos", "1A", "2A", "3A", "4A", "5A", "6A", "7A"],
            state="readonly",
            width=7
        )
        self.fam_grade_combo.pack(side="left", padx=(0, 6))
        self.fam_grade_combo.bind("<<ComboboxSelected>>", lambda _e: self._filter_details_candidates_live())

        self.details_fam_input_var = tk.StringVar()
        self.details_candidate_combo = ttk.Combobox(fam_btn_bar, textvariable=self.details_fam_input_var, width=28)
        self.details_candidate_combo.pack(side="left", padx=(0, 6))
        self.details_candidate_combo.bind("<KeyRelease>", self._on_candidate_key_release)
        self.details_candidate_combo.bind("<Return>", lambda _e: self._add_detail_family_link())
        self.details_candidate_combo.bind("<KP_Enter>", lambda _e: self._add_detail_family_link())

        btn_add_fam = ttk.Button(fam_btn_bar, text="+ Vincular Candidato/DNI", style="Accent.TButton", command=self._add_detail_family_link)
        btn_add_fam.pack(side="left", padx=(0, 6))

        btn_del_fam = ttk.Button(fam_btn_bar, text="✕ Desvincular", style="Ghost.TButton", command=self._remove_detail_family_link)
        btn_del_fam.pack(side="left")

        # PANEL DE SUGERENCIAS EN VIVO FLUÍDO (LIVE CANDIDATES BOX)
        self.details_suggestions_frame = ttk.Frame(family_card, style="Panel.TFrame")
        self.details_suggestions_listbox = tk.Listbox(
            self.details_suggestions_frame,
            height=4,
            font=self.fonts["mono"],
            bg=self.colors.get("card_bg", "#1F2937"),
            fg=self.colors.get("text", "#F3F4F6"),
            selectbackground=self.colors.get("accent", "#2563EB"),
            selectforeground="#FFFFFF",
            bd=1,
            relief="solid",
            highlightthickness=0
        )
        self.details_suggestions_listbox.pack(fill="x", expand=True, pady=(4, 0))
        self.details_suggestions_listbox.bind("<Double-Button-1>", lambda _e: self._select_suggestion_and_link())
        self.details_suggestions_listbox.bind("<Return>", lambda _e: self._select_suggestion_and_link())
        self.details_suggestions_listbox.bind("<KP_Enter>", lambda _e: self._select_suggestion_and_link())
        self.details_suggestions_frame.pack_forget()

        ttk.Frame(parent, height=1, style="App.TFrame").pack(fill="x", pady=12)

        ttk.Label(parent, text="Código / QR de Activación de Usuario", style="PageSection.TLabel").pack(anchor="w")
        qr_card = ttk.Frame(parent, padding=16, style="Panel.TFrame")
        qr_card.pack(fill="both", expand=True)

        # --- SECCIÓN DE CÓDIGO CON BOTONES DE COPIA ---
        code_header = ttk.Frame(qr_card, style="App.TFrame")
        code_header.pack(fill="x")
        ttk.Label(code_header, text="Código de Activación", style="Muted.TLabel").pack(side="left")

        btn_copy_uid = ttk.Button(code_header, text="Copiar UID", width=12, style="Ghost.TButton",
                                  command=lambda: self._copy_single_field(self.selected_uid_var.get(), "UID de Usuario"))
        btn_copy_uid.pack(side="right", padx=(4, 0))
        self._tooltip_manager.bind(btn_copy_uid, "Copia únicamente el UID de Usuario al portapapeles.")

        btn_copy_single_code = ttk.Button(code_header, text="Copiar Código", width=14, style="Ghost.TButton",
                                         command=lambda: self._copy_single_field(self.code_var.get(), "Código de Activación"))
        btn_copy_single_code.pack(side="right", padx=(4, 0))
        self._tooltip_manager.bind(btn_copy_single_code, "Copia únicamente el Código de Activación al portapapeles.")

        btn_copy_link = ttk.Button(code_header, text="Copiar Enlace", width=14, style="Ghost.TButton",
                                   command=self._copy_magic_link)
        btn_copy_link.pack(side="right", padx=(4, 0))
        self._tooltip_manager.bind(btn_copy_link, "Copia únicamente el Enlace Mágico de activación automática al portapapeles.")

        btn_copy_all = ttk.Button(code_header, text="Mensaje WhatsApp", width=18, style="Ghost.TButton",
                                  command=self._copy_activation_package)
        btn_copy_all.pack(side="right", padx=(4, 0))
        self._tooltip_manager.bind(btn_copy_all, "Copia el mensaje completo con la guía paso a paso para enviar por WhatsApp.")

        ttk.Label(
            qr_card,
            textvariable=self.code_var,
            font=self.fonts["title"],
            background=self.colors["card"],
        ).pack(anchor="w")

        ttk.Label(qr_card, text="Expira", style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
        ttk.Label(qr_card, textvariable=self.expires_var, background=self.colors["card"]).pack(anchor="w")

        ttk.Label(qr_card, text="QR data", style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
        ttk.Label(
            qr_card,
            textvariable=self.qr_data_var,
            wraplength=320,
            justify="left",
            background=self.colors["card"],
        ).pack(anchor="w")

        ttk.Label(qr_card, text="QR Code", style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
        self.details_qr_label = tk.Label(qr_card, background=self.colors["card"], foreground=self.colors["muted"])
        self.details_qr_label.pack(anchor="center", pady=(4, 0))
        self._clear_qr()

        # --- TABLA DE HISTORIAL DE CÓDIGOS DEL USUARIO v8.0.7 ---
        codes_history_card = ttk.Frame(parent, padding=14, style="Panel.TFrame")
        codes_history_card.pack(fill="x", pady=(12, 0))

        codes_header = ttk.Frame(codes_history_card, style="App.TFrame")
        codes_header.pack(fill="x", pady=(0, 6))

        ttk.Label(codes_header, text="Historial de Códigos y QRs de este Usuario", style="Section.TLabel").pack(side="left")

        # --- FILA ÚNICA DE ACCIONES DEL HISTORIAL (4 COLUMNAS DE ANCHO 25% UNIFORME) ---
        codes_actions_row = ttk.Frame(codes_history_card, style="App.TFrame")
        codes_actions_row.pack(fill="x", pady=(0, 6))
        for col in range(4):
            codes_actions_row.columnconfigure(col, weight=1, uniform="hist_row")

        btn_load_qr = ttk.Button(
            codes_actions_row,
            text="⟳ Re-desplegar QR",
            style="Accent.TButton",
            command=self._reload_qr_from_history
        )
        btn_load_qr.grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        self._tooltip_manager.bind(btn_load_qr, "Re-despliega en el panel superior el QR y código seleccionado para escanearlo, copiarlo o exportar su carnet.")

        btn_revoke = ttk.Button(
            codes_actions_row,
            text="✕ Revocar Código",
            style="Danger.TButton",
            command=self._revoke_selected_code
        )
        btn_revoke.grid(row=0, column=1, sticky="ew", padx=2, pady=2)
        self._tooltip_manager.bind(btn_revoke, "Quema y revoca en el servidor el código seleccionado para que nadie pueda usarlo jamás.")

        btn_clean_expired = ttk.Button(
            codes_actions_row,
            text="🧹 Limpiar Vencidos",
            style="Ghost.TButton",
            command=self._clean_expired_and_invalid_codes_from_history
        )
        btn_clean_expired.grid(row=0, column=2, sticky="ew", padx=2, pady=2)
        self._tooltip_manager.bind(btn_clean_expired, "Elimina del historial todos los registros expirados, invalidados o consumidos del usuario de una sola vez.")

        btn_revoke_all = ttk.Button(
            codes_actions_row,
            text="⚠️ Revocar Todos",
            style="Danger.TButton",
            command=self._revoke_all_user_codes
        )
        btn_revoke_all.grid(row=0, column=3, sticky="ew", padx=2, pady=2)
        self._tooltip_manager.bind(btn_revoke_all, "Invalida y quema en el servidor TODOS los códigos y QRs activos de este usuario a la vez.")

        cols = ("created_at", "code", "expires_at", "method", "status")
        codes_table = ttk.Frame(codes_history_card, style="Panel.TFrame")
        codes_table.pack(fill="both", expand=True)
        codes_table.rowconfigure(0, weight=1)
        codes_table.columnconfigure(0, weight=1)
        self.user_codes_tree = ttk.Treeview(codes_table, columns=cols, show="headings", height=5)
        self.user_codes_tree.heading("created_at", text="Fecha/Hora Creación")
        self.user_codes_tree.heading("code", text="Código de Activación")
        self.user_codes_tree.heading("expires_at", text="Fecha/Hora Expiración")
        self.user_codes_tree.heading("method", text="Modo de Ingreso")
        self.user_codes_tree.heading("status", text="Estado Verídico")

        self.user_codes_tree.column("created_at", width=140, anchor="center")
        self.user_codes_tree.column("code", width=120, anchor="center")
        self.user_codes_tree.column("expires_at", width=150, anchor="center")
        self.user_codes_tree.column("method", width=150, anchor="center")
        self.user_codes_tree.column("status", width=110, anchor="center")

        sb_codes = ttk.Scrollbar(codes_table, orient="vertical", command=self.user_codes_tree.yview)
        sb_codes_x = ttk.Scrollbar(codes_table, orient="horizontal", command=self.user_codes_tree.xview)
        self.user_codes_tree.configure(yscrollcommand=sb_codes.set, xscrollcommand=sb_codes_x.set)
        self.user_codes_tree.grid(row=0, column=0, sticky="nsew")
        sb_codes.grid(row=0, column=1, sticky="ns")
        sb_codes_x.grid(row=1, column=0, sticky="ew")
        self.user_codes_tree.bind("<Double-1>", lambda _e: self._reload_qr_from_history())

    def _export_accreditation_card_from_history(self) -> None:
        if not hasattr(self, "user_codes_tree"):
            messagebox.showwarning("Selección Requerida", "Seleccione un usuario y un código del historial.")
            return
        selection = self.user_codes_tree.selection()
        if not selection:
            messagebox.showwarning("Selección Requerida", "Seleccione un código de la lista del historial de este usuario para exportar su Carnet Táctico.")
            return

        vals = self.user_codes_tree.item(selection[0], "values")
        if not vals or len(vals) < 5:
            messagebox.showwarning("Selección Requerida", "Seleccione un código válido de la lista del historial.")
            return

        created_at, code, expires_at, method, status = vals[:5]
        uid = self.selected_uid_var.get()
        history_record = next(
            (
                record
                for record in self._user_code_history.get(uid, [])
                if record.get("code") == code
            ),
            {},
        )
        stored_auto_approve = history_record.get("auto_approve")
        if stored_auto_approve is None:
            auto_approve = "Instantáneo" in method or "Nube" in method
        else:
            auto_approve = str(stored_auto_approve).strip().lower() in {"1", "true", "yes"}
        self._export_accreditation_card_with_data(
            code=code,
            ttl="Registro histórico",
            created_at=created_at,
            status=status,
            expires_display=expires_at,
            auto_approve=auto_approve,
        )

    def _export_accreditation_card(self) -> None:
        code = self.code_var.get().strip()
        if not code or code == "-":
            messagebox.showwarning(
                "Credencial no disponible",
                "Genera o selecciona una credencial válida antes de exportar el carnet.",
            )
            return
        ttl = self.qr_ttl_var.get() if hasattr(self, "qr_ttl_var") else "24 Horas"
        expires = self.expires_var.get()
        self._export_accreditation_card_with_data(code=code, ttl=ttl, created_at="-", status="Activo", expires_display=expires)

    def _export_accreditation_card_with_data(
        self,
        code: str,
        ttl: str,
        created_at: str,
        status: str,
        expires_display: str = "",
        auto_approve: Optional[bool] = None,
    ) -> None:
        user_id = getattr(self, "_last_selected_user_id", None)
        if not user_id or user_id not in self._users:
            messagebox.showwarning("Selección Requerida", "Selecciona un usuario válido para generar su Carnet Táctico.")
            return

        user = self._users[user_id]
        uid = user.get("uid") or "-"
        dni = user.get("dni") or "-"
        first_name = user.get('first_name', '') or ""
        last_name = user.get('last_name', '') or ""
        name = f"{first_name} {last_name}".strip() or "Usuario"
        user_role = (user.get("role") or "").lower()
        role = (user.get("role") or "Usuario").capitalize()
        rank = user.get("rank") or "-"
        if auto_approve is None:
            auto_approve = bool(
                hasattr(self, "auto_approve_var") and self.auto_approve_var.get()
            )
        auto_flag = "1" if auto_approve else "0"

        # Tema de Color Alineado por Rol con el Servidor
        if user_role == "estudiante":
            bg_color = (15, 23, 42)        # Azul Oscuro
            banner_color = (30, 64, 175)    # Azul Táctico
            badge_color = (147, 197, 253)   # Celeste Táctico
            footer_color = (10, 15, 26)
        elif user_role == "personal" or user.get("is_gatillador"):
            bg_color = (28, 20, 14)        # Marrón Caqui Oscuro
            banner_color = (146, 64, 14)    # Marrón Caqui
            badge_color = (254, 240, 138)   # Amarillo Caqui
            footer_color = (18, 12, 8)
        else: # Familia / Familiar
            bg_color = (18, 40, 26)        # Verde Agrotécnica Oscuro
            banner_color = (19, 155, 54)    # Verde Agrotécnica
            badge_color = (134, 239, 172)   # Menta Agrotécnica
            footer_color = (11, 26, 16)

        try:
            from PIL import Image, ImageDraw, ImageFont
            import qrcode

            card_w, card_h = 620, 440
            card_img = Image.new("RGB", (card_w, card_h), bg_color)
            draw = ImageDraw.Draw(card_img)

            try:
                font_title = ImageFont.truetype("DejaVuSans-Bold.ttf", 22)
                font_sub = ImageFont.truetype("DejaVuSans.ttf", 13)
                font_bold = ImageFont.truetype("DejaVuSans-Bold.ttf", 14)
                font_text = ImageFont.truetype("DejaVuSans.ttf", 13)
            except Exception:
                font_title = font_sub = font_bold = font_text = ImageFont.load_default()

            draw.rectangle([(0, 0), (card_w, 64)], fill=banner_color)
            draw.text((20, 14), "ÁNGEL GUARDIÁN - ACREDITACIÓN OFICIAL", fill=(255, 255, 255), font=font_title)
            draw.text((20, 42), "Escuela Agrotécnica Nro. 717 - Credencial Táctica", fill=(254, 240, 138), font=font_sub)

            draw.text((30, 85), f"Nombre: {name}", fill=(255, 255, 255), font=font_bold)
            draw.text((30, 115), f"DNI: {dni}", fill=(220, 220, 220), font=font_text)
            draw.text((30, 145), f"Rol: {role}  |  Cargo: {rank}", fill=(220, 220, 220), font=font_text)
            draw.text((30, 175), f"UID: {uid}", fill=badge_color, font=font_bold)
            draw.text((30, 205), f"Código Temporal: {code}", fill=(254, 240, 138), font=font_bold)

            clean_ttl = ttl.replace('', '').replace('', '').replace('', '').replace('', '').replace('', '').strip()

            # Fecha y Hora exacta de vencimiento
            exact_exp_str = expires_display
            if not exact_exp_str or exact_exp_str == "-":
                if getattr(self, "_qr_expires_at", None):
                    try:
                        local_dt = self._qr_expires_at.astimezone()
                        exact_exp_str = local_dt.strftime("%d/%m/%Y %H:%M hs")
                    except Exception:
                        exact_exp_str = clean_ttl
                elif "24" in clean_ttl or "Horas" in clean_ttl:
                    from datetime import datetime, timedelta
                    exp_dt = datetime.now() + timedelta(hours=24)
                    exact_exp_str = exp_dt.strftime("%d/%m/%Y %H:%M hs")
                elif "15" in clean_ttl or "Minutos" in clean_ttl:
                    from datetime import datetime, timedelta
                    exp_dt = datetime.now() + timedelta(minutes=15)
                    exact_exp_str = exp_dt.strftime("%d/%m/%Y %H:%M hs")
                else:
                    exact_exp_str = "Uso Indefinido (Sin Expiración)"

            method_desc = "Instantáneo Nube (0 Segundos)" if auto_flag == "1" else "Requiere Servidor Escolar Encendido"

            draw.text((30, 235), f"Duración: {clean_ttl}", fill=(200, 230, 200), font=font_text)
            draw.text((30, 260), f"Vence: {exact_exp_str}", fill=(254, 240, 138), font=font_bold)
            draw.text((30, 285), f"Modo de Ingreso: {method_desc}", fill=(186, 230, 253), font=font_text)
            draw.text((30, 310), f"Estado Verídico: {status}", fill=badge_color, font=font_bold)

            user_role = (user.get("role") or (self.role_var.get() if hasattr(self, "role_var") else "")).strip()
            qr_data = build_activation_qr_data(uid, code, auto_approve=auto_approve, role=user_role)
            qr_builder = qrcode.QRCode(box_size=5, border=2)
            qr_builder.add_data(qr_data)
            qr_builder.make(fit=True)
            qr_img = qr_builder.make_image(fill_color="black", back_color="white").resize((150, 150))

            card_img.paste(qr_img, (440, 85))

            draw.rectangle([(0, 380), (card_w, card_h)], fill=footer_color)
            draw.text((20, 388), "Documento Táctico de Identificación y Acceso Oficial Escuela 717", fill=(160, 200, 160), font=font_sub)

            clean_filename_name = f"{first_name}_{last_name}".strip().replace(" ", "_")
            clean_filename_name = "".join(c for c in clean_filename_name if c.isalnum() or c == "_")
            if not clean_filename_name:
                clean_filename_name = "Usuario"

            default_file = f"carnet_{clean_filename_name}_{dni}_{code}.png"
            dest_path = filedialog.asksaveasfilename(
                title="Guardar Carnet Táctico PNG",
                initialfile=default_file,
                defaultextension=".png",
                filetypes=[("Imagen PNG", "*.png"), ("Todos los archivos", "*.*")]
            )
            if dest_path:
                card_img.save(dest_path, "PNG")
                messagebox.showinfo("Carnet Exportado", f"Carnet Táctico guardado exitosamente en:\n{dest_path}")
        except Exception as e:
            messagebox.showerror("Error de Exportación", f"No se pudo generar el Carnet Táctico: {e}")

    def _export_users_csv(self) -> None:
        if not self._users:
            messagebox.showwarning("Sin Usuarios", "No hay usuarios cargados en la lista para exportar.")
            return

        # Aplicar filtro de alcance activo
        role_filter = self.role_filter_var.get()
        filter_mode = self.filter_var.get()
        search_query = self.search_var.get().strip().lower()

        export_list = []
        for u in self._users.values():
            user_role = (u.get("role") or "").lower()
            activated = bool(u.get("activated"))
            if role_filter == "Estudiantes" and user_role != "estudiante":
                continue
            if role_filter == "Personal" and user_role != "personal":
                continue
            if role_filter == "Familias" and user_role not in ("familia", "familiar", "familias"):
                continue
            if filter_mode == "Activados" and not activated:
                continue
            if filter_mode == "Pendientes" and activated:
                continue
            if search_query:
                haystack = f"{u.get('dni','')} {u.get('first_name','')} {u.get('last_name','')} {u.get('initial_grade','')}".lower()
                if search_query not in haystack:
                    continue
            export_list.append(u)

        if not export_list:
            export_list = list(self._users.values())

        from datetime import datetime
        date_str = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        default_file = f"padron_usuarios_angel_guardian_{date_str}.csv"
        dest_path = filedialog.asksaveasfilename(
            title="Exportar Padrón Oficial a CSV (Excel)",
            initialfile=default_file,
            defaultextension=".csv",
            filetypes=[("Archivo CSV (Excel)", "*.csv"), ("Todos los archivos", "*.*")]
        )
        if not dest_path:
            return

        try:
            import csv
            with open(dest_path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(["ID", "DNI", "Nombre", "Apellido", "Cargo / Rank", "Rol", "Es Gatillador", "Año Inicial", "Activado", "Dispositivos", "Fecha Activacion", "UID"])
                for u in export_list:
                    writer.writerow([
                        u.get("user_id", "-"),
                        u.get("dni", "-"),
                        u.get("first_name", "-"),
                        u.get("last_name", "-"),
                        u.get("rank") or "-",
                        u.get("role", "-"),
                        "Sí" if u.get("is_gatillador") else "No",
                        u.get("initial_grade") or "-",
                        "Sí" if u.get("activated") else "No",
                        u.get("device_count", 0),
                        self._format_timestamp_local(u.get("activated_at")),
                        u.get("uid", "-")
                    ])
            messagebox.showinfo("Exportación Completada", f"Padrón de {len(export_list)} usuarios exportado exitosamente a:\n{dest_path}")
        except Exception as e:
            messagebox.showerror("Error de Exportación", f"No se pudo guardar el archivo CSV: {e}")

    def _download_full_system_backup_action(self) -> None:
        from datetime import datetime
        date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_file = f"angel_guardian_respaldo_completo_{date_str}.agbackup"
        dest_path = filedialog.asksaveasfilename(
            title="Descargar Respaldo Completo (.AGBACKUP) desde Servidor Central",
            initialfile=default_file,
            defaultextension=".agbackup",
            filetypes=[("Respaldo Ángel Guardián (.agbackup)", "*.agbackup"), ("Paquete ZIP (.zip)", "*.zip"), ("Todos los archivos", "*.*")]
        )
        if not dest_path:
            return

        def task():
            self.api.download_system_backup(dest_path)
            self._settings.last_backup_at = datetime.now(timezone.utc).isoformat()
            save_settings(self._settings)

        def _success(_res):
            self._set_status("Respaldo completo descargado con éxito.")
            if hasattr(self, "_backup_banner_frame"):
                self._backup_banner_frame.pack_forget()
            messagebox.showinfo(
                "Respaldo Completo Descargado",
                f"Se descargó exitosamente el paquete de respaldo completo del sistema:\n{dest_path}\n\n"
                "El paquete incluye la Base de Datos PostgreSQL completa, configuraciones, plantillas oficiales y mapas.\n"
                "Se recomienda conservar una copia de este archivo en un pendrive o unidad externa."
            )

        def _error(exc: Exception):
            self._set_status("Error al descargar respaldo del sistema.")
            messagebox.showerror(
                "Error al Descargar Respaldo",
                f"No se pudo descargar el respaldo completo desde el Servidor Central:\n{exc}\n\n"
                "Asegúrate de que el Servidor Central esté encendido y respondiendo."
            )

        self._run_task(
            "Descargando respaldo completo del sistema",
            task,
            on_success=_success,
            on_error=_error,
            set_status=True,
        )

    def _trigger_activator_update_action(self) -> None:
        """Ejecuta actualizar_activador.bat en un subproceso independiente."""
        base_dir = Path(__file__).resolve().parent.parent
        bat_path = base_dir / "actualizar_activador.bat"
        if not bat_path.is_file():
            bat_path = Path("C:/AngelGuardian/ActivationPrograma/actualizar_activador.bat")

        if not bat_path.is_file():
            messagebox.showwarning(
                "Script No Encontrado",
                f"No se encontró el script de actualización en:\n{bat_path}\n\n"
                "Asegúrate de que la aplicación esté instalada en la estructura oficial (C:\\AngelGuardian).",
                parent=self.root,
            )
            return

        confirm = messagebox.askyesno(
            "Actualizar Programa Activador",
            "¿Deseas ejecutar la actualización del Activador desde GitHub?\n\n"
            "• Se descargará el último código fuente corregido desde GitHub.\n"
            "• Se actualizarán las librerías del entorno virtual.\n"
            "• Se abrirá una ventana de consola para mostrar el progreso.\n\n"
            "Frecuencia recomendada: Ocasional / Tras meses (Desarrollo por 1 sola persona).",
            parent=self.root,
        )
        if not confirm:
            return

        try:
            import subprocess
            if sys.platform == "win32":
                subprocess.Popen(
                    f'cmd.exe /c start "Actualizando Activador Angel Guardian" "{bat_path}"',
                    cwd=str(base_dir),
                    shell=True,
                )
            else:
                subprocess.Popen(["bash", str(bat_path)], cwd=str(base_dir))

            messagebox.showinfo(
                "Actualización Iniciada",
                "El actualizador se está ejecutando en una consola externa.\n\n"
                "1. Espera a que la consola complete la descarga y se cierre sola.\n"
                "2. Una vez completado, cierra y vuelve a abrir el Activador para cargar la nueva versión en memoria.",
                parent=self.root,
            )
        except Exception as exc:
            messagebox.showerror(
                "Error al Iniciar Actualizador",
                f"No se pudo ejecutar el script de actualización: {exc}",
                parent=self.root,
            )

    def _download_sample_csv(self) -> None:
        """Genera y guarda una plantilla de ejemplo CSV lista para editar en Microsoft Excel."""
        dest_path = filedialog.asksaveasfilename(
            title="Guardar Plantilla CSV de Ejemplo",
            defaultextension=".csv",
            initialfile="plantilla_padron_ejemplo.csv",
            filetypes=[("Archivo CSV", "*.csv")]
        )
        if not dest_path:
            return

        sample_content = (
            "dni;nombre;apellido;rol;curso;cargo\n"
            "12345678;Juan;Pérez;estudiante;6A;\n"
            "87654321;María;Gómez;estudiante;5B;\n"
            "23456789;Carlos;Rodríguez;personal;;Preceptor\n"
            "34567890;Laura;Fernández;familiar;;\n"
        )
        try:
            with open(dest_path, "w", encoding="utf-8-sig") as f:
                f.write(sample_content)
            self._set_status(f"Plantilla de ejemplo guardada en: {dest_path}")
            messagebox.showinfo(
                "Plantilla Creada",
                f"✅ Se creó la plantilla de ejemplo exitosamente:\n\n{dest_path}\n\nPuedes abrirla en Microsoft Excel, completar tus datos y guardarla.",
                parent=self.root
            )
        except Exception as exc:
            messagebox.showerror("Error al guardar", f"No se pudo crear la plantilla: {exc}", parent=self.root)

    def _open_import_csv_dialog(self) -> None:
        """Abre el asistente modal e instructor de importación masiva desde CSV/Excel."""
        dialog = tk.Toplevel(self.root)
        dialog.title("📥 Importar Padrón de Usuarios desde CSV / Excel")
        dialog.geometry("520x440")
        dialog.resizable(False, False)
        dialog.configure(background=self.colors.get("bg", "#090D16"))
        dialog.transient(self.root)
        dialog.grab_set()

        dialog.update_idletasks()
        try:
            x = self.root.winfo_x() + (self.root.winfo_width() // 2) - (520 // 2)
            y = self.root.winfo_y() + (self.root.winfo_height() // 2) - (440 // 2)
            dialog.geometry(f"+{max(0, x)}+{max(0, y)}")
        except Exception:
            pass

        card = ttk.Frame(dialog, padding=16, style="Panel.TFrame")
        card.pack(fill="both", expand=True, padx=12, pady=12)

        ttk.Label(card, text="📥 Asistente de Carga Masiva desde CSV", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            card,
            text="Carga divisiones completas o listas de alumnos desde una planilla guardada como CSV.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 10))

        guide_box = ttk.Frame(card, padding=10, style="Subtle.TFrame")
        guide_box.pack(fill="x", pady=(0, 10))

        ttk.Label(guide_box, text="📋 Estructura de Columnas Requerida:", style="Muted.TLabel", font=self.fonts["small_bold"]).pack(anchor="w", pady=(0, 4))

        headers_info = (
            "• dni     : Número de documento (ej: 12345678)\n"
            "• nombre  : Primer y segundo nombre del estudiante\n"
            "• apellido: Apellido del estudiante o docente\n"
            "• rol     : 'estudiante', 'personal' o 'familiar'\n"
            "• curso   : Año/División (ej: 1A, 2B, 6A) para alumnos\n"
            "• cargo   : Cargo para personal (ej: Preceptor, Maestro)"
        )
        ttk.Label(guide_box, text=headers_info, style="Muted.TLabel", justify="left").pack(anchor="w")

        btn_sample = ttk.Button(
            card,
            text="📄 Descargar Plantilla Ejemplo (.csv)",
            style="Ghost.TButton",
            command=self._download_sample_csv,
        )
        btn_sample.pack(fill="x", pady=(0, 12))
        self._tooltip_manager.bind(btn_sample, "Crea una planilla CSV de ejemplo lista para abrir e ingresar datos en Microsoft Excel")

        btn_import_file = ttk.Button(
            card,
            text="📁 Seleccionar y Cargar Archivo CSV",
            style="Accent.TButton",
            command=lambda: [dialog.destroy(), self._import_users_csv()],
        )
        btn_import_file.pack(fill="x")

    def _import_users_csv(self) -> None:
        file_path = filedialog.askopenfilename(
            title="Importar Padrón de Alumnos/Usuarios desde CSV",
            filetypes=[("Archivo CSV", "*.csv"), ("Todos los archivos", "*.*")]
        )
        if not file_path:
            return

        import csv
        imported_count = 0
        skipped_count = 0
        errors = []

        try:
            with open(file_path, "r", encoding="utf-8-sig", errors="ignore") as f:
                content = f.read()
                delimiter = ";" if ";" in content.splitlines()[0] else ","
                f.seek(0)
                reader = csv.DictReader(f, delimiter=delimiter)

                field_map = {}
                if reader.fieldnames:
                    for field in reader.fieldnames:
                        clean_field = field.strip().lower().replace(" ", "_").replace("año", "grade").replace("curso", "grade")
                        field_map[field] = clean_field

                for row in reader:
                    norm_row = {field_map.get(k, k.strip().lower()): v.strip() for k, v in row.items() if k}
                    dni = norm_row.get("dni") or norm_row.get("id") or ""
                    first_name = norm_row.get("nombre") or norm_row.get("first_name") or ""
                    last_name = norm_row.get("apellido") or norm_row.get("last_name") or ""
                    role = (norm_row.get("rol") or norm_row.get("role") or "estudiante").lower()
                    grade = norm_row.get("grade") or norm_row.get("año_inicial") or norm_row.get("initial_grade") or ""
                    rank = norm_row.get("cargo") or norm_row.get("rank") or (role.capitalize() if role != "estudiante" else "Estudiante")

                    if not first_name and not last_name:
                        skipped_count += 1
                        continue

                    payload = {
                        "first_name": first_name,
                        "last_name": last_name,
                        "role": role,
                        "initial_grade": grade,
                        "rank": rank,
                    }
                    if dni:
                        payload["dni"] = dni

                    try:
                        resp = self.api.post("/api/users", payload)
                        if resp and resp.get("status") in ("success", 200, 201):
                            imported_count += 1
                        else:
                            skipped_count += 1
                    except Exception as err:
                        skipped_count += 1
                        errors.append(f"{first_name} {last_name}: {err}")

            self._refresh_all()
            msg = f"Importación finalizada:\n\n- Usuarios importados/actualizados: {imported_count}\n- Registros omitidos/fallidos: {skipped_count}"
            if errors:
                msg += "\n\nDetalle de primeros errores:\n" + "\n".join(errors[:3])
            messagebox.showinfo("Carga Masiva CSV Completada", msg)

        except Exception as e:
            messagebox.showerror("Error de Importación", f"No se pudo leer el archivo CSV:\n{e}")

    def _bulk_promote_grades(self) -> None:
        selected_items = self.tree.selection()
        if not selected_items:
            messagebox.showwarning("Selección Requerida", "Seleccione uno o varios estudiantes usando Ctrl+Clic o Shift+Clic para aplicar la promoción masiva de año.")
            return

        selected_user_ids = []
        for item in selected_items:
            vals = self.tree.item(item, "values")
            if vals:
                try:
                    selected_user_ids.append(int(vals[0]))
                except (ValueError, IndexError):
                    pass

        selected_students = [self._users[uid] for uid in selected_user_ids if uid in self._users and (self._users[uid].get("role") or "").lower() == "estudiante"]

        if not selected_students:
            messagebox.showwarning("Sin Estudiantes", "Debe seleccionar usuarios con el rol 'Estudiante' para promocionar de año.")
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("Promoción Masiva de Curso")
        dialog.geometry("500x340")
        dialog.configure(background=self.colors["bg"])
        dialog.transient(self.root)
        dialog.grab_set()

        ttk.Label(dialog, text="Promoción Masiva de Curso", font=self.fonts["section"]).pack(anchor="w", padx=16, pady=(16, 4))
        ttk.Label(dialog, text=f"Se han seleccionado {len(selected_students)} estudiantes para avanzar de año.", wraplength=460).pack(anchor="w", padx=16, pady=(0, 12))

        action_var = tk.StringVar(value="promote")
        ttk.Radiobutton(dialog, text="Promocionar al siguiente año (ej: 1A  2A, 6B  7B, 7mo  Egresado)", variable=action_var, value="promote").pack(anchor="w", padx=24, pady=4)
        ttk.Radiobutton(dialog, text="Marcar como Repetidor (Mantiene año e incrementa contador)", variable=action_var, value="repeater").pack(anchor="w", padx=24, pady=4)

        def apply_promotion():
            action = action_var.get()
            updated_count = 0
            max_years = getattr(self._settings, "school_max_years", 7)

            for student in selected_students:
                current_grade = str(student.get("initial_grade") or "1A").strip()
                import re
                year_match = re.search(r"(\d+)", current_grade)
                if year_match:
                    year_num = int(year_match.group(1))
                    start, end = year_match.span()
                    prefix = current_grade[:start]
                    suffix = current_grade[end:]

                    if action == "promote":
                        if year_num >= max_years:
                            new_grade = "Egresado"
                        else:
                            new_grade = f"{prefix}{year_num + 1}{suffix}"
                    else:
                        new_grade = f"{prefix}{year_num}{suffix}"
                else:
                    new_grade = "2A" if action == "promote" else current_grade

                try:
                    user_id = student.get("user_id")
                    payload = {"initial_grade": new_grade}
                    if new_grade == "Egresado":
                        payload["active"] = False
                    self.api.patch(f"/api/users/{user_id}", payload)
                    updated_count += 1
                except Exception as e:
                    pass

            dialog.destroy()
            self._refresh_all()
            messagebox.showinfo("Promoción Completada", f"Se actualizó la situación académica de {updated_count} estudiantes.")

        btn_box = ttk.Frame(dialog)
        btn_box.pack(fill="x", side="bottom", padx=16, pady=16)
        ttk.Button(btn_box, text="Aplicar Cambios", style="Accent.TButton", command=apply_promotion).pack(side="right", padx=(8, 0))
        ttk.Button(btn_box, text="Cancelar", style="Ghost.TButton", command=dialog.destroy).pack(side="right")

    @staticmethod
    def _hex_to_rgb(value: str) -> tuple[int, int, int]:
        value = value.lstrip("#")
        return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))

    def _draw_header(self, event: tk.Event) -> None:
        canvas = self.header
        canvas.delete("all")
        width = event.width
        height = event.height

        start_color = self._hex_to_rgb(self.colors["header_start"])
        end_color = self._hex_to_rgb(self.colors["header_end"])
        for i in range(height):
            ratio = i / max(height - 1, 1)
            r = int(start_color[0] + (end_color[0] - start_color[0]) * ratio)
            g = int(start_color[1] + (end_color[1] - start_color[1]) * ratio)
            b = int(start_color[2] + (end_color[2] - start_color[2]) * ratio)
            color = f"#{r:02x}{g:02x}{b:02x}"
            canvas.create_line(0, i, width, i, fill=color)

        canvas.create_oval(width - 190, -52, width + 28, 128, fill=self.colors["header_orb_1"], outline="")
        canvas.create_oval(width - 76, 8, width + 112, 192, fill=self.colors["header_orb_2"], outline="")

        canvas.create_text(
            24,
            25,
            text="SISTEMA ÁNGEL GUARDIÁN",
            anchor="w",
            fill=self.colors["accent_glow"],
            font=self.fonts["small_bold"],
        )
        canvas.create_text(
            24,
            50,
            text="Programa Activador",
            anchor="w",
            fill="#FFFFFF",
            font=self.fonts["display"],
        )

    def _detail_line(
        self,
        parent: ttk.Frame,
        label: str,
        var: tk.StringVar,
        row: int,
        description: Optional[str] = None,
        column: int = 0,
    ) -> None:
        label_frame = ttk.Frame(parent, style="Row.TFrame")
        label_frame.grid(row=row, column=column, sticky="w", pady=3)
        
        ttk.Label(label_frame, text=label, style="Muted.TLabel").pack(side="left")
        
        if description:
            help_icon = create_icon(
                label_frame,
                "info",
                self.colors["accent_dark"],
                size=14,
                background=self.colors["card"],
            )
            help_icon.pack(side="left", padx=(4, 0))
            self._tooltip_manager.bind(help_icon, description, delay=300)
        
        ttk.Label(parent, textvariable=var).grid(
            row=row, column=column + 1, sticky="w", padx=(8, 8), pady=3
        )
        parent.columnconfigure(column + 1, weight=1)

    def _bind_events(self) -> None:
        self.tree.bind("<<TreeviewSelect>>", self._on_select_user)
        self.tree.bind("<Double-1>", self._on_user_double_click)
        if hasattr(self, "gat_tree"):
            self.gat_tree.bind("<Double-1>", self._on_user_double_click)
        self.search_var.trace_add("write", lambda *_: self._render_user_list())
        self.search_field_var.trace_add("write", lambda *_: self._render_user_list())
        self.filter_var.trace_add("write", lambda *_: self._render_user_list())
        self.role_filter_var.trace_add("write", lambda *_: self._render_user_list())
        self.dni_var.trace_add("write", self._check_dni_live)
        self.activation_search_var.trace_add("write", lambda *_: self._refresh_activation_user_options())
        self.code_var.trace_add("write", lambda *_: self._refresh_activation_link())
        self.selected_uid_var.trace_add("write", lambda *_: self._refresh_activation_link())
        self.role_var.trace_add("write", lambda *_: self._toggle_grade_field())
        self.base_url_var.trace_add("write", lambda *_: self._schedule_server_qr_refresh())
        self.server_qr_url_var.trace_add("write", lambda *_: self._schedule_server_qr_refresh())
        self.server_profile_var.trace_add("write", lambda *_: self._on_server_profile_selected())
        self.personal_maestros_url_var.trace_add("write", lambda *_: self._on_profile_url_change("personal_maestros"))
        self.estudiantes_url_var.trace_add("write", lambda *_: self._on_profile_url_change("estudiantes"))
        self.familias_url_var.trace_add("write", lambda *_: self._on_profile_url_change("familias"))

        # --- ATAJOS DE TECLADO RÁPIDOS ---
        self.root.bind("<Control-n>", lambda _e: self._focus_activation_create())
        self.root.bind("<Control-N>", lambda _e: self._focus_activation_create())
        self.root.bind("<Control-f>", lambda _e: self._focus_activation_search())
        self.root.bind("<Control-F>", lambda _e: self._focus_activation_search())
        self.root.bind("<Control-r>", lambda _e: self._refresh_all())
        self.root.bind("<Control-R>", lambda _e: self._refresh_all())
        self.root.bind("<F5>", lambda _e: self._refresh_all())

        self._system_tray = SystemTray(
            self.root,
            on_open=self._restore_from_tray,
            on_refresh=self._manual_connection_refresh,
            on_connection_status=self._show_connection_status,
            on_exit=self._confirm_exit_from_tray,
        )
        self.root.protocol("WM_DELETE_WINDOW", self._hide_to_tray)

    def _bulk_generate_qrs_by_grade(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("🖨️ Generación de Carnets QR en Lote")
        dialog.geometry("480x420")
        dialog.resizable(False, False)
        dialog.configure(background=self.colors["bg"])
        dialog.transient(self.root)
        dialog.grab_set()

        frame = ttk.Frame(dialog, padding=18, style="App.TFrame")
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="🖨️ Generación de Carnets QR en Lote", font=self.fonts["section"]).pack(anchor="w", pady=(0, 4))
        ttk.Label(frame, text="Exporta credenciales QR monouso filtradas por curso, cargo o estado de activación.", style="Muted.TLabel", wraplength=440).pack(anchor="w", pady=(0, 12))

        # 1. Filtro por Alcance (Curso/Cargo)
        ttk.Label(frame, text="Filtrar Alcance por Curso o Cargo:", style="Muted.TLabel").pack(anchor="w", pady=(4, 2))
        group_var = tk.StringVar(value="Todos los Estudiantes")
        group_combo = ttk.Combobox(
            frame,
            textvariable=group_var,
            values=[
                "Todos los Estudiantes",
                "Estudiantes - 1° Año",
                "Estudiantes - 2° Año",
                "Estudiantes - 3° Año",
                "Estudiantes - 4° Año",
                "Estudiantes - 5° Año",
                "Estudiantes - 6° Año",
                "Estudiantes - 7° Año",
                "Personal / Docentes",
                "Familias / Tutores",
                "Todos los Usuarios"
            ],
            state="readonly",
        )
        group_combo.pack(fill="x", pady=(0, 10))

        # 2. Filtro por Estado de Activación
        ttk.Label(frame, text="Filtrar por Estado de Cuenta:", style="Muted.TLabel").pack(anchor="w", pady=(4, 2))
        status_var = tk.StringVar(value="Solo Pendientes de Activar")
        status_combo = ttk.Combobox(
            frame,
            textvariable=status_var,
            values=["Solo Pendientes de Activar", "Todas las Cuentas"],
            state="readonly",
        )
        status_combo.pack(fill="x", pady=(0, 10))

        # 3. Validez / Expiración (TTL) del QR
        ttk.Label(frame, text="Validez / Expiración de Credenciales (TTL):", style="Muted.TLabel").pack(anchor="w", pady=(4, 2))
        ttl_var = tk.StringVar(value="24 Horas")
        ttl_combo = ttk.Combobox(
            frame,
            textvariable=ttl_var,
            values=["15 Minutos", "30 Minutos", "1 Hora", "24 Horas", "7 Días", "Sin Expiración"],
            state="readonly",
        )
        ttl_combo.pack(fill="x", pady=(0, 10))

        # 4. Auto-aprobar en Nube
        auto_approve_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(frame, text="Auto-aprobar en la nube al escanear", variable=auto_approve_var).pack(anchor="w", pady=(0, 12))

        def _execute_bulk_export():
            grp = group_var.get()
            st_filter = status_var.get()
            ttl_txt = ttl_var.get()
            auto_app = auto_approve_var.get()

            # Parse TTL
            ttl_seconds = 86400
            if ttl_txt == "15 Minutos": ttl_seconds = 900
            elif ttl_txt == "30 Minutos": ttl_seconds = 1800
            elif ttl_txt == "1 Hora": ttl_seconds = 3600
            elif ttl_txt == "24 Horas": ttl_seconds = 86400
            elif ttl_txt == "7 Días": ttl_seconds = 604800
            elif ttl_txt == "Sin Expiración": ttl_seconds = 0

            # Filter candidates
            candidates = list(self._users.values())
            if grp.startswith("Estudiantes - "):
                year_num = grp.split("-")[1].strip().replace("° Año", "").replace(" Año", "")
                candidates = [u for u in candidates if u.get("role") == "estudiante" and str(u.get("initial_grade") or "").startswith(year_num)]
            elif grp == "Todos los Estudiantes":
                candidates = [u for u in candidates if u.get("role") == "estudiante"]
            elif grp == "Personal / Docentes":
                candidates = [u for u in candidates if u.get("role") == "personal"]
            elif grp == "Familias / Tutores":
                candidates = [u for u in candidates if u.get("role") in ("familiar", "familias", "familia")]

            if st_filter == "Solo Pendientes de Activar":
                candidates = [u for u in candidates if not u.get("activated")]

            if not candidates:
                messagebox.showwarning("Sin Usuarios", "No se encontraron usuarios que coincidan con los filtros seleccionados.", parent=dialog)
                return

            dest_dir = filedialog.askdirectory(title="Seleccionar carpeta destino para Carnets QR", parent=dialog)
            if not dest_dir:
                return

            count = 0
            from activator.qr import build_activation_qr_data
            import qrcode
            from datetime import datetime
            now_str = datetime.now().strftime("%d/%m/%Y %H:%M hs")
            exp_display = ttl_txt
            method_label = "Instantáneo Nube" if auto_app else "Servidor Escolar"
            auto_flag = "1" if auto_app else "0"

            for u in candidates:
                uid = u.get("uid") or f"USER-{u.get('user_id')}"
                code = u.get("activation_code") or f"ACT-{u.get('user_id')}"
                role = u.get("role") or "estudiante"
                name = f"{u.get('first_name', '')}_{u.get('last_name', '')}".strip("_").replace(" ", "_")
                qr_data = build_activation_qr_data(uid, code, expires_sec=ttl_seconds, auto_approve=auto_app, role=role)

                img_path = Path(dest_dir) / f"Carnet_QR_{name}_{u.get('user_id')}.png"
                qr = qrcode.QRCode(border=2)
                qr.add_data(qr_data)
                qr.make(fit=True)
                img = qr.make_image(fill_color="black", back_color="white")
                img.save(str(img_path))

                if uid not in self._user_code_history:
                    self._user_code_history[uid] = []
                self._user_code_history[uid].append({
                    "created_at": now_str,
                    "code": code,
                    "expires_at": exp_display,
                    "method": method_label,
                    "auto_approve": auto_flag,
                    "status": "Activo (Generado en Lote)"
                })
                count += 1

            self._save_user_code_history_file()

            dialog.destroy()
            messagebox.showinfo("Éxito", f"Se exportaron exitosamente {count} Carnets QR en:\n{dest_dir}")

        btn_box = ttk.Frame(frame)
        btn_box.pack(fill="x", side="bottom")
        ttk.Button(btn_box, text="🖨️ EXPORTAR QRS EN LOTE", style="Accent.TButton", command=_execute_bulk_export).pack(side="right", padx=(8, 0))
        ttk.Button(btn_box, text="Cancelar", style="Ghost.TButton", command=dialog.destroy).pack(side="right")

    def _focus_activation_create(self) -> None:
        self._open_create_user_dialog()

    def _focus_activation_search(self) -> None:
        self._show_view("home")
        self.activation_search_entry.focus_set()

    def _on_create_child_key_release(self, event: tk.Event) -> None:
        if event and hasattr(event, "keysym") and event.keysym in ("Return", "KP_Enter", "Up", "Down", "Left", "Right"):
            return
        self._refresh_create_child_candidates()

    def _refresh_create_child_candidates(self) -> None:
        if not hasattr(self, "create_child_combo"):
            return
        filter_grade = getattr(self, "create_child_grade_var", None) and self.create_child_grade_var.get()
        raw_query = (getattr(self, "create_child_pick_var", None) and self.create_child_pick_var.get() or "").strip().lower()
        query_tokens = raw_query.split()

        candidates = []
        for u in self._users.values():
            if str(u.get("role") or "").lower() == "estudiante":
                u_grade = str(u.get("initial_grade") or "").strip()
                if not match_student_grade(u_grade, filter_grade):
                    continue
                dni_val = u.get("dni")
                dni_str = dni_val if (dni_val and dni_val != "-") else f"ID:{u.get('user_id') or u.get('id')}"
                name_str = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip()
                grade_str = u.get("initial_grade") or ""
                entry = f"[{dni_str}] {name_str} ({grade_str})"
                haystack = f"{entry} {name_str} {dni_str} {grade_str}".lower()
                if query_tokens:
                    if all(t in haystack for t in query_tokens):
                        candidates.append(entry)
                else:
                    candidates.append(entry)

        sorted_candidates = sorted(candidates)
        if len(sorted_candidates) > 50:
            sorted_candidates = sorted_candidates[:50] + [f"⚠️ Mostrando 50 de {len(sorted_candidates)} estudiantes (refine el filtro)"]

        self.create_child_combo["values"] = sorted_candidates


    def _toggle_grade_field(self) -> None:
        role = self.role_var.get().strip().lower()
        is_student = role == "estudiante"
        is_personal = role == "personal"
        is_family = role in ("familiar", "familias", "familia")

        if is_family and hasattr(self, "activation_f_family_links"):
            self.activation_f_family_links.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(0, 8))
            self._refresh_create_child_candidates()
        elif hasattr(self, "activation_f_family_links"):
            self.activation_f_family_links.grid_remove()

        field_sets = (
            (
                getattr(self, "f_grade", None),
                getattr(self, "f_rank", None),
                getattr(self, "grade_entry", None),
                {"row": 5, "column": 1, "sticky": "ew", "pady": (2, 0)},
            ),
            (
                getattr(self, "activation_f_grade", None),
                getattr(self, "activation_f_rank", None),
                getattr(self, "activation_grade_entry", None),
                {"row": 4, "column": 0, "sticky": "ew", "pady": (0, 8)},
            ),
        )
        for grade_frame, rank_frame, grade_entry, grid_options in field_sets:
            if grade_frame is None or rank_frame is None:
                continue
            if is_student:
                grade_frame.grid(**grid_options)
                rank_frame.grid_remove()
                if grade_entry is not None:
                    grade_entry.configure(state="normal")
            elif is_personal:
                rank_frame.grid(**grid_options)
                grade_frame.grid_remove()
            else:
                grade_frame.grid_remove()
                rank_frame.grid_remove()

        if not is_student:
            self.grade_var.set("")

    def _profile_key_from_label(self, label: str) -> str:
        return self.server_profile_label_to_key.get(label, "personal_maestros")

    def _profile_url(self, profile_key: str) -> str:
        if profile_key == "personal_maestros":
            url = self.personal_maestros_url_var.get().strip()
            if url in ("Ej. http://192.168.1.100:8000", "Ej. http://192.168.1.100:8717"):
                return ""
            return url
        if profile_key == "estudiantes":
            url = self.estudiantes_url_var.get().strip()
            if url in ("Ej. http://192.168.1.101:8000", "Ej. http://192.168.1.101:8717"):
                return ""
            return url
        if profile_key == "familias":
            url = self.familias_url_var.get().strip()
            if url in ("Ej. http://192.168.1.102:8000", "Ej. http://192.168.1.102:8717"):
                return ""
            return url
        return ""

    def _setup_entry_placeholder(self, entry: ttk.Entry, placeholder: str) -> None:
        entry.placeholder_text = placeholder
        entry.placeholder_active = False

        def activate_placeholder() -> None:
            if not entry.get().strip():
                entry.delete(0, tk.END)
                entry.insert(0, placeholder)
                try:
                    entry.configure(foreground="#888888")
                except Exception:
                    pass
                entry.placeholder_active = True

        def clear_placeholder() -> None:
            if entry.placeholder_active:
                entry.delete(0, tk.END)
                try:
                    entry.configure(foreground=self.colors["text"])
                except Exception:
                    pass
                entry.placeholder_active = False

        def on_focus_in(_event: tk.Event) -> None:
            clear_placeholder()

        def on_focus_out(_event: tk.Event) -> None:
            activate_placeholder()

        entry.bind("<FocusIn>", on_focus_in)
        entry.bind("<FocusOut>", on_focus_out)
        activate_placeholder()

    def _on_server_profile_selected(self) -> None:
        profile_key = self._profile_key_from_label(self.server_profile_var.get())
        self._settings.selected_server_profile = profile_key
        url = self._profile_url(profile_key)
        if url:
            if self.use_localhost_var.get():
                self.base_url_var.set(DEFAULT_LOCALHOST_URL)
                self.api.set_base_url(DEFAULT_LOCALHOST_URL)
            else:
                self.base_url_var.set(url)
                self.api.set_base_url(url)
            if not self.use_localhost_var.get():
                current_qr_url = self.server_qr_url_var.get().strip()
                if not current_qr_url or current_qr_url == self._settings.base_url:
                    self.server_qr_url_var.set(url)
            self._refresh_server_qr(force=True)

    def _on_profile_url_change(self, profile_key: str) -> None:
        if self._profile_key_from_label(self.server_profile_var.get()) != profile_key:
            return
        url = self._profile_url(profile_key)
        if self.use_localhost_var.get():
            self.base_url_var.set(DEFAULT_LOCALHOST_URL)
            self.api.set_base_url(DEFAULT_LOCALHOST_URL)
        else:
            self.base_url_var.set(url)
            self.api.set_base_url(url)
        if not self.use_localhost_var.get():
            current_qr_url = self.server_qr_url_var.get().strip()
            if not current_qr_url or current_qr_url == self._settings.base_url:
                self.server_qr_url_var.set(url)
        self._refresh_server_qr(force=True)

    def _on_use_localhost_toggled(self) -> None:
        if self.use_localhost_var.get():
            self.base_url_var.set(DEFAULT_LOCALHOST_URL)
            self.api.set_base_url(DEFAULT_LOCALHOST_URL)
        else:
            profile_url = self._profile_url(self._settings.selected_server_profile)
            if profile_url:
                self.base_url_var.set(profile_url)
                self.api.set_base_url(profile_url)
        self._refresh_server_qr(force=True)

    def _qr_url(self) -> str:
        qr_url = self.server_qr_url_var.get().strip()
        if qr_url:
            return qr_url
        return self.base_url_var.get().strip()

    def _fill_local_ip_for_qr(self) -> None:
        local_ip = get_local_ip()
        if not local_ip or local_ip == "127.0.0.1":
            messagebox.showwarning(
                "IP no encontrada",
                "No se pudo detectar la IP local de red. Asegúrate de que la computadora esté conectada a WiFi o Ethernet.",
            )
            return
        new_url = f"http://{local_ip}:8717"
        self.server_qr_url_var.set(new_url)
        self._settings.server_qr_url = new_url
        self._settings.last_known_ip = local_ip
        save_settings(self._settings)
        self._refresh_server_qr(force=True)
        if hasattr(self, "_set_status"):
            self._set_status(f"IP para QR móvil fijada en: {local_ip}")

    # -------------------- Settings --------------------
    def _save_settings(self) -> None:
        try:
            refresh_seconds = int(self.refresh_seconds_var.get().strip())
        except ValueError:
            refresh_seconds = DEFAULT_REFRESH_SECONDS
        if refresh_seconds <= 0:
            refresh_seconds = DEFAULT_REFRESH_SECONDS
        try:
            school_max_years = int(self.school_max_years_var.get().strip() or "7")
        except ValueError:
            messagebox.showwarning(
                "Configuración inválida",
                "El máximo de años debe ser un número entero.",
            )
            return

        settings = AppSettings(
            base_url=self.base_url_var.get().strip() or self._settings.base_url,
            auth_token=self.api.auth_token or self._settings.auth_token,
            auto_refresh=self.auto_refresh_var.get(),
            refresh_seconds=refresh_seconds,
            window_geometry=self.root.winfo_geometry(),
            discovered_ip=self._settings.discovered_ip,
            last_known_ip=self._settings.last_known_ip,
            personal_maestros_url=self.personal_maestros_url_var.get().strip(),
            estudiantes_url=self.estudiantes_url_var.get().strip(),
            familias_url=self.familias_url_var.get().strip(),
            selected_server_profile=self.server_profile_label_to_key.get(
                self.server_profile_var.get(), "personal_maestros"
            ),
            use_localhost_for_api=self.use_localhost_var.get(),
            server_qr_url=self.server_qr_url_var.get().strip(),
            low_resource_mode=self.low_resource_var.get(),
            institution_name=self.institution_name_var.get().strip() or "Escuela de Agrotécnica Nro. 717",
            institution_subtitle=self.institution_subtitle_var.get().strip() or "Sistema Táctico de Acreditación Escolar",
            school_max_years=school_max_years,
            last_backup_at=self._settings.last_backup_at,
        )
        try:
            save_settings(settings)
        except OSError as exc:
            logger.exception("No se pudieron guardar los ajustes.")
            messagebox.showerror(
                "Error al guardar",
                f"No se pudieron guardar los ajustes ({type(exc).__name__}).",
            )
            return
        self._settings = settings
        self.api.set_base_url(settings.base_url)
        self._refresh_server_qr(force=True)
        self._set_status("Configuracion guardada.")

    def _on_low_resource_toggle(self) -> None:
        if self.low_resource_var.get():
            self.refresh_seconds_var.set("30")
            self._set_status("Modo Bajos Recursos activado: intervalo ajustado a 30s.")
        else:
            self.refresh_seconds_var.set("5")
            self._set_status("Modo Bajos Recursos desactivado: intervalo estándar 5s.")
        self._save_settings()
        if self.auto_refresh_var.get():
            self._schedule_auto_refresh()

    def _on_close(self) -> None:
        if self._closing:
            return
        self._save_settings()
        self._closing = True
        self._system_tray.stop()
        self._cancel_auto_refresh()
        self._cancel_server_qr_refresh()
        self._stop_qr_countdown()
        self._tooltip_manager.destroy()
        self._cancel_initial_connection_attempts()
        if self._ui_callback_job:
            try:
                self.root.after_cancel(self._ui_callback_job)
            except tk.TclError:
                pass
            self._ui_callback_job = None
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _restore_from_tray(self) -> None:
        if self._closing:
            return
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            logger.debug("No se pudo restaurar la ventana desde la bandeja.")

    def _hide_to_tray(self) -> None:
        if self._system_tray.available:
            try:
                self.root.withdraw()
            except tk.TclError:
                self._on_close()
            return
        self._on_close()

    def _show_connection_status(self) -> None:
        messagebox.showinfo(
            "Estado de conexión",
            f"{self.connection_var.get()}\n\n{self.connection_diagnostic_var.get()}",
            parent=self.root,
        )

    def _confirm_exit_from_tray(self) -> None:
        if self._closing:
            return
        confirmed = messagebox.askyesno(
            "Salir del Activador",
            "¿Quieres cerrar el Activador?",
            parent=self.root,
        )
        if confirmed:
            self._on_close()

    def _toggle_auto_refresh(self) -> None:
        if self.auto_refresh_var.get():
            self._schedule_auto_refresh()
        else:
            self._cancel_auto_refresh()

    # -------------------- Background tasks --------------------
    def _post_to_ui(self, callback: Callable[[], None]) -> None:
        if not self._closing:
            self._ui_callbacks.put(callback)

    def _schedule_ui_callback_drain(self) -> None:
        if self._closing:
            return
        try:
            self._ui_callback_job = self.root.after(40, self._drain_ui_callbacks)
        except (tk.TclError, RuntimeError):
            self._ui_callback_job = None

    def _drain_ui_callbacks(self) -> None:
        self._ui_callback_job = None
        if self._closing:
            return
        for _ in range(100):
            try:
                callback = self._ui_callbacks.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception:
                logger.exception("No se pudo aplicar el resultado de una tarea en la interfaz.")
        self._schedule_ui_callback_drain()

    def _run_task(
        self,
        label: str,
        func,
        on_success=None,
        on_error=None,
        show_error: bool = True,
        disable_buttons: bool = True,
        set_status: bool = True,
    ) -> None:
        if self._closing:
            return
        if set_status:
            self._set_status(label)
        if disable_buttons:
            self._set_buttons_state("disabled")

        def task() -> None:
            try:
                result = func()
            except Exception as exc:  # pragma: no cover - UI feedback
                self._post_to_ui(
                    lambda exc=exc: self._on_task_error(
                        label,
                        exc,
                        on_error=on_error,
                        show_error=show_error,
                        disable_buttons=disable_buttons,
                    )
                )
                return
            self._post_to_ui(
                lambda: self._on_task_success(
                    label,
                    result,
                    on_success,
                    disable_buttons=disable_buttons,
                    set_status=set_status,
                )
            )

        threading.Thread(target=task, daemon=True).start()

    def _on_task_success(
        self,
        label: str,
        result,
        on_success=None,
        disable_buttons: bool = True,
        set_status: bool = True,
    ) -> None:
        if disable_buttons:
            self._set_buttons_state("normal")
        if set_status:
            self._set_status(f"{label} - OK")
        if on_success:
            try:
                on_success(result)
            except Exception as exc:
                logger.exception("%s: fallo al procesar una respuesta del servidor.", label)
                self._set_status(f"{label} - Error al procesar respuesta")
                messagebox.showerror(
                    "Respuesta inválida",
                    f"La operación respondió, pero no se pudo procesar el resultado ({type(exc).__name__}).",
                )

    def _on_task_error(
        self,
        label: str,
        exc: Exception,
        on_error=None,
        show_error: bool = True,
        disable_buttons: bool = True,
    ) -> None:
        if disable_buttons:
            self._set_buttons_state("normal")

        error_msg = explain_api_error(exc)
        self._set_status(f"{label} - Error")
        self.connection_diagnostic_var.set(error_msg)
        logger.error("%s falló (%s): %s", label, type(exc).__name__, error_msg)
        self._log(error_msg, level="ERROR")

        if on_error:
            on_error(exc)

        # SOLO mostrar ventana de error si no es un refresco automático
        if show_error:
            messagebox.showerror("Error", error_msg)

    def _get_db_session(self):
        try:
            from app.database import SessionLocal
            return SessionLocal()
        except Exception:
            try:
                from sqlalchemy import create_engine
                from sqlalchemy.orm import sessionmaker
                db_url = getattr(self._settings, "database_url", "") or "postgresql://angel_guardian_user:angel_guardian_password@localhost:5432/angel_guardian"
                engine = create_engine(db_url, pool_pre_ping=True)
                Session = sessionmaker(bind=engine)
                return Session()
            except Exception:
                return None

    def _sort_tree_column(self, tree: ttk.Treeview, col: str, reverse: bool = False) -> None:
        if not hasattr(self, "_tree_sort_states"):
            self._tree_sort_states = {}
        self._tree_sort_states[tree] = {"column": col, "reverse": reverse}

        l = [(tree.set(k, col), k) for k in tree.get_children('')]
        try:
            l.sort(key=lambda t: float(t[0].replace("%", "").strip()), reverse=reverse)
        except ValueError:
            l.sort(key=lambda t: t[0].lower(), reverse=reverse)

        for index, (val, k) in enumerate(l):
            tree.move(k, '', index)

        tree.heading(col, command=lambda _c=col: self._sort_tree_column(tree, _c, not reverse))

    def _reapply_sort_state(self, tree: ttk.Treeview) -> None:
        if not hasattr(self, "_tree_sort_states"):
            return
        state = self._tree_sort_states.get(tree)
        if state:
            self._sort_tree_column(tree, state["column"], state["reverse"])

    def _set_buttons_state(self, state: str) -> None:
        button_list = [
            getattr(self, "refresh_btn", None),
            getattr(self, "edit_btn", None),
            getattr(self, "delete_btn", None),
            getattr(self, "generate_btn", None),
            getattr(self, "details_generate_btn", None),
            getattr(self, "clear_btn", None),
            getattr(self, "details_clear_btn", None),
            getattr(self, "manage_devices_btn", None),
            getattr(self, "btn_gat_allow", None),
            getattr(self, "btn_gat_block", None),
            getattr(self, "btn_gat_qr", None),
            getattr(self, "btn_gat_devices", None),
            getattr(self, "btn_gat_demote", None),
        ]
        for btn in button_list:
            if btn:
                try:
                    btn.configure(state=state)
                except Exception:
                    pass

        try:
            self.root.config(cursor="watch" if state == "disabled" else "")
        except Exception:
            pass

    def _set_status(self, text: str) -> None:
        if threading.current_thread() is threading.main_thread():
            self.status_var.set(text)
        else:
            self._post_to_ui(lambda: self.status_var.set(text))

    # -------------------- Actions --------------------
    def _manual_connection_refresh(self) -> None:
        self._test_connection(on_success=self._refresh_all)

    def _test_connection(self, silent: bool = False, on_success=None, on_error=None) -> None:
        import time
        start_time = time.time()
        base_url = self.base_url_var.get().strip()

        def task():
            self.api.set_base_url(base_url)
            data = self.api.test_connection()
            return int((time.time() - start_time) * 1000), data

        def _success(res):
            latency_ms, data = res if isinstance(res, tuple) else (0, {})
            ms_val = latency_ms if isinstance(latency_ms, int) else 0
            self.connection_var.set(f"Conectado ({ms_val}ms)")
            self.connection_diagnostic_var.set(
                "API disponible. Si una operación posterior falla, revisa su detalle y "
                "no la repitas sin confirmar el resultado."
            )
            if isinstance(data, dict):
                self._server_backup_checked = True
                remote_dt = _parse_backup_dt(str(data.get("last_backup_at") or ""))
                local_dt = _parse_backup_dt(self._settings.last_backup_at)
                if remote_dt and (local_dt is None or remote_dt > local_dt):
                    self._settings.last_backup_at = remote_dt.isoformat()
                    try:
                        save_settings(self._settings)
                    except Exception as exc:
                        logger.warning("No se pudo guardar last_backup_at en settings.json: %s", exc)
                if hasattr(self, "_backup_banner_frame"):
                    try:
                        self._check_and_render_backup_banner()
                    except Exception as exc:
                        logger.warning("No se pudo actualizar el cartel de respaldo: %s", exc)

                # Extraer estado de la Nube PHP enviado por el Servidor Central
                hosting_sync = data.get("hosting_sync")
                if isinstance(hosting_sync, dict):
                    h_state = hosting_sync.get("state")
                    if h_state == "connected":
                        self.cloud_connection_var.set("En línea")
                    elif h_state in ("checking", "starting"):
                        self.cloud_connection_var.set("Verificando")
                    elif h_state == "disabled":
                        self.cloud_connection_var.set("Deshabilitada")
                    else:
                        self.cloud_connection_var.set("Nube Caída")
                else:
                    self.cloud_connection_var.set("Sin datos")
            else:
                self.cloud_connection_var.set("Sin datos")

            self._save_successful_ip()  # ← Guardar IP exitosa
            self._check_and_render_backup_banner()
            if on_success:
                on_success()

        def _error(exc: Exception) -> None:
            self.connection_var.set("Desconectado")
            self.cloud_connection_var.set("Inaccesible")
            self.connection_diagnostic_var.set(explain_api_error(exc))
            self._check_and_render_backup_banner()
            if on_error:
                on_error(exc)

        self._run_task(
            "Probando conexion",
            task,
            on_success=_success,
            on_error=_error,
            show_error=not silent,
            disable_buttons=not silent,
            set_status=True,
        )

    def _open_create_user_dialog(self, generate_qr_after: bool = False) -> None:
        """Abre un diálogo modal moderno e intuitivo para registrar un nuevo usuario en el padrón."""
        dialog = tk.Toplevel(self.root)
        dialog.title("➕ Registrar Nuevo Usuario")
        dialog.geometry("480x520")
        dialog.resizable(False, False)
        dialog.configure(background=self.colors.get("bg", "#090D16"))
        dialog.transient(self.root)
        dialog.grab_set()

        dialog.update_idletasks()
        try:
            x = self.root.winfo_x() + (self.root.winfo_width() // 2) - (480 // 2)
            y = self.root.winfo_y() + (self.root.winfo_height() // 2) - (520 // 2)
            dialog.geometry(f"+{max(0, x)}+{max(0, y)}")
        except Exception:
            pass

        card = ttk.Frame(dialog, padding=16, style="Panel.TFrame")
        card.pack(fill="both", expand=True, padx=12, pady=12)

        ttk.Label(card, text="➕ Alta de Nuevo Usuario en Padrón", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            card,
            text="Completa los datos de identidad para crear la cuenta institucional.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 12))

        dlg_dni_var = tk.StringVar(value=self.dni_var.get())
        dlg_first_name_var = tk.StringVar(value=self.first_name_var.get())
        dlg_last_name_var = tk.StringVar(value=self.last_name_var.get())
        dlg_role_var = tk.StringVar(value=self.role_var.get() or "estudiante")
        dlg_grade_var = tk.StringVar(value=self.grade_var.get())
        dlg_rank_var = tk.StringVar(value=self.rank_var.get())

        form_grid = ttk.Frame(card, style="Panel.TFrame")
        form_grid.pack(fill="x", pady=(0, 10))
        form_grid.columnconfigure(1, weight=1)

        ttk.Label(form_grid, text="DNI / Documento", style="Muted.TLabel").grid(row=0, column=0, sticky="w", pady=4)
        dni_ent = ttk.Entry(form_grid, textvariable=dlg_dni_var)
        dni_ent.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=4)
        dni_ent.focus_set()

        ttk.Label(form_grid, text="Nombre", style="Muted.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(form_grid, textvariable=dlg_first_name_var).grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=4)

        ttk.Label(form_grid, text="Apellido", style="Muted.TLabel").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(form_grid, textvariable=dlg_last_name_var).grid(row=2, column=1, sticky="ew", padx=(8, 0), pady=4)

        ttk.Label(form_grid, text="Rol", style="Muted.TLabel").grid(row=3, column=0, sticky="w", pady=4)
        role_cb = ttk.Combobox(
            form_grid,
            textvariable=dlg_role_var,
            values=["estudiante", "personal", "familiar"],
            state="readonly",
        )
        role_cb.grid(row=3, column=1, sticky="ew", padx=(8, 0), pady=4)

        grade_frame = ttk.Frame(form_grid, style="Panel.TFrame")
        ttk.Label(grade_frame, text="Curso (ej. 1A, 6A)", style="Muted.TLabel").pack(side="left")
        ttk.Entry(grade_frame, textvariable=dlg_grade_var, width=12).pack(side="right")

        rank_frame = ttk.Frame(form_grid, style="Panel.TFrame")
        ttk.Label(rank_frame, text="Cargo", style="Muted.TLabel").pack(side="left")
        rank_cb = ttk.Combobox(
            rank_frame,
            textvariable=dlg_rank_var,
            values=["Director", "Vicedirector", "Maestro", "Preceptor", "Portero", "Administrativo", "Seguridad", "Mantenimiento"],
            state="readonly",
            width=14,
        )
        rank_cb.pack(side="right")

        def _update_role_fields(*_):
            r = dlg_role_var.get().strip().lower()
            grade_frame.grid_forget()
            rank_frame.grid_forget()
            if r == "estudiante":
                grade_frame.grid(row=4, column=0, columnspan=2, sticky="ew", pady=4)
            elif r == "personal":
                rank_frame.grid(row=4, column=0, columnspan=2, sticky="ew", pady=4)

        dlg_role_var.trace_add("write", _update_role_fields)
        _update_role_fields()

        lbl_error = ttk.Label(card, text="", style="Muted.TLabel", foreground=self.colors.get("danger", "#DC2626"))
        lbl_error.pack(anchor="w", pady=(0, 8))

        def _do_submit(auto_qr: bool = False):
            dni = dlg_dni_var.get().strip()
            first_name = dlg_first_name_var.get().strip()
            last_name = dlg_last_name_var.get().strip()
            role = dlg_role_var.get().strip()
            grade = _parse_grade(dlg_grade_var.get())

            if not dni or not first_name or not last_name:
                lbl_error.config(text="Completa DNI, Nombre y Apellido.")
                return

            if role == "estudiante" and grade is None:
                lbl_error.config(text="Complete el curso del estudiante (ej: 6A).")
                return

            rank = dlg_rank_var.get() if role == "personal" else None

            self.dni_var.set(dni)
            self.first_name_var.set(first_name)
            self.last_name_var.set(last_name)
            self.role_var.set(role)
            self.grade_var.set(dlg_grade_var.get())
            self.rank_var.set(dlg_rank_var.get() or "")

            dialog.destroy()
            if auto_qr:
                self._create_and_activate_user()
            else:
                self._create_user()

        btn_row = ttk.Frame(card, style="Panel.TFrame")
        btn_row.pack(fill="x", pady=(8, 0))
        btn_row.columnconfigure(0, weight=1)
        btn_row.columnconfigure(1, weight=1)

        ttk.Button(
            btn_row,
            text="👤 Crear Usuario",
            style="Ghost.TButton",
            command=lambda: _do_submit(False),
        ).grid(row=0, column=0, sticky="ew", padx=(0, 4))

        ttk.Button(
            btn_row,
            text="★ Crear y Generar QR",
            style="Accent.TButton",
            command=lambda: _do_submit(True),
        ).grid(row=0, column=1, sticky="ew", padx=(4, 0))

    def _create_user(self) -> None:
        dni = self.dni_var.get().strip()
        first_name = self.first_name_var.get().strip()
        last_name = self.last_name_var.get().strip()
        role = self.role_var.get().strip()
        grade = _parse_grade(self.grade_var.get())

        if not dni or not first_name or not last_name:
            messagebox.showwarning("Datos requeridos", "Completa DNI, nombre y apellido.")
            return
        if role == "estudiante" and grade is None:
            messagebox.showwarning("Año requerido", "Complete el curso del estudiante (Máx 3 caracteres, ej: 6A).")
            return

        rank = self.rank_var.get() if role == "personal" else None

        def task():
            payload = {
                "dni": dni,
                "first_name": first_name,
                "last_name": last_name,
                "role": role,
                "initial_grade": grade,
                "rank": rank
            }
            return self.api.post("/api/users", payload)

        def on_success(response):
            raw_user_id = response.get("data", {}).get("user_id")
            if not raw_user_id:
                raise RuntimeError("Respuesta sin user_id")
            try:
                user_id = int(raw_user_id)
            except (TypeError, ValueError) as exc:
                raise RuntimeError("Respuesta con user_id no válido") from exc
            self.dni_var.set("")
            self.first_name_var.set("")
            self.last_name_var.set("")
            self.grade_var.set("")
            self._last_selected_user_id = user_id
            if getattr(self, "_pending_children_ids", None) and user_id:
                pending_ids = list(self._pending_children_ids)
                self._pending_children_ids.clear()
                if hasattr(self, "lbl_pending_children"):
                    self.lbl_pending_children.config(text="Sin hijos seleccionados para vincular")
                try:
                    self.api.add_family_links(user_id, pending_ids)
                except Exception:
                    db_s = self._get_db_session()
                    if db_s:
                        try:
                            from app import crud
                            crud.link_family_student_by_identifiers(db_s, user_id, pending_ids)
                        finally:
                            db_s.close()
            self._refresh_user(user_id)

        self._run_task("Creando usuario", task, on_success)

    def _create_and_activate_user(self) -> None:
        dni = self.dni_var.get().strip()
        first_name = self.first_name_var.get().strip()
        last_name = self.last_name_var.get().strip()
        role = self.role_var.get().strip()
        grade = _parse_grade(self.grade_var.get())

        if not dni or not first_name or not last_name:
            messagebox.showwarning("Datos requeridos", "Completa DNI, nombre y apellido.")
            return
        if role == "estudiante" and grade is None:
            messagebox.showwarning("Año requerido", "Complete el curso del estudiante (Máx 3 caracteres, ej: 6A).")
            return

        rank = self.rank_var.get() if role == "personal" else None

        def task():
            payload = {
                "dni": dni,
                "first_name": first_name,
                "last_name": last_name,
                "role": role,
                "initial_grade": grade,
                "rank": rank
            }
            return self.api.post("/api/users", payload)

        def on_success(response):
            raw_user_id = response.get("data", {}).get("user_id")
            if not raw_user_id:
                raise RuntimeError("Respuesta sin user_id")
            try:
                user_id = int(raw_user_id)
            except (TypeError, ValueError) as exc:
                raise RuntimeError("Respuesta con user_id no válido") from exc
            self.dni_var.set("")
            self.first_name_var.set("")
            self.last_name_var.set("")
            self.grade_var.set("")
            self._last_selected_user_id = user_id
            if getattr(self, "_pending_children_ids", None) and user_id:
                pending_ids = list(self._pending_children_ids)
                self._pending_children_ids.clear()
                if hasattr(self, "lbl_pending_children"):
                    self.lbl_pending_children.config(text="Sin hijos seleccionados para vincular")
                try:
                    self.api.add_family_links(user_id, pending_ids)
                except Exception:
                    db_s = self._get_db_session()
                    if db_s:
                        try:
                            from app import crud
                            crud.link_family_student_by_identifiers(db_s, user_id, pending_ids)
                        finally:
                            db_s.close()
            self._refresh_user(user_id)
            self.root.after(300, self._generate_code)

        self._run_task("Creando y activando usuario", task, on_success)

    def _check_dni_live(self, *args) -> None:
        dni_val = self.dni_var.get().strip()
        if not dni_val or len(dni_val) < 6:
            if hasattr(self, "dni_warning_lbl"):
                self.dni_warning_lbl.config(text="")
            return
        matching = [u for u in self._users.values() if str(u.get("dni") or "").strip() == dni_val]
        if matching:
            existing = matching[0]
            name = f"{existing.get('first_name', '')} {existing.get('last_name', '')}".strip()
            role = (existing.get('role') or '').capitalize()
            if hasattr(self, "dni_warning_lbl"):
                self.dni_warning_lbl.config(text=f"⚠️ DNI ya registrado: {name} ({role})", foreground=self.colors["warning"])
        else:
            if hasattr(self, "dni_warning_lbl"):
                self.dni_warning_lbl.config(text="🟢 DNI Disponible", foreground=self.colors.get("success", "#16A34A"))

    def _refresh_user(self, user_id: int) -> None:
        def task():
            return self.api.get(f"/api/users/{user_id}")

        def on_success(response):
            data = response.get("data", {})
            if not data:
                return
            self._users[user_id] = data
            self._render_user_list()
            if self._selected_user_id() == user_id or self._last_selected_user_id == user_id:
                self._populate_selected(user_id)

        self._run_task("Actualizando usuario", task, on_success)

    def _refresh_all(self, silent: bool = False) -> None:
        def task():
            return self.api.get("/api/users")

        def on_success(response):
            self.connection_var.set("Conectado")
            items = response.get("data", {}).get("items", [])
            self._users = {item["user_id"]: item for item in items}
            self._render_user_list()

        def on_error(_exc: Exception):
            self.connection_var.set("Desconectado")
            # Si se pierde la conexion, intentar redescubrir por beacon
            self._discover_beacon()

        self._run_task(
            "Actualizando lista",
            task,
            on_success,
            on_error=on_error,
            show_error=not silent,
            disable_buttons=not silent,
            set_status=not silent,
        )

    def _on_qr_ttl_selected(self, _event=None) -> None:
        val = (getattr(self, "qr_ttl_var", None) and self.qr_ttl_var.get() or "").strip()
        if "Personalizado" in val:
            from tkinter.simpledialog import askinteger
            mins = askinteger(
                "Duración Personalizada",
                "Ingrese el tiempo de validez del código QR en MINUTOS:",
                initialvalue=45,
                minvalue=1,
                maxvalue=525600,
                parent=self.root
            )
            if mins:
                self.qr_ttl_var.set(f"{mins} Minutos")
            else:
                self.qr_ttl_var.set("24 Horas")

    def _resolve_ttl_minutes(self) -> Optional[int]:
        val = (getattr(self, "qr_ttl_var", None) and self.qr_ttl_var.get() or "").strip()
        if "15 Minutos" in val:
            return 15
        if "30 Minutos" in val:
            return 30
        if "1 Hora" in val:
            return 60
        if "24 Horas" in val:
            return 1440
        if "7 Días" in val:
            return 10080
        if "Sin Expiración" in val or "Indefinido" in val:
            return 0
        if "Personalizado" in val:
            self._on_qr_ttl_selected()
            val = self.qr_ttl_var.get().strip()

        parts = val.split()
        if parts and parts[0].isdigit():
            num = int(parts[0])
            if "Hora" in val:
                return num * 60
            elif "Día" in val:
                return num * 1440
            return num

        return 1440

    def _generate_code(self) -> None:
        if self._current_view == "home":
            user_id = self._activation_selected_user_id
        else:
            user_id = self._last_selected_user_id or self._selected_user_id()
        if user_id is None:
            messagebox.showinfo("Seleccionar", "Selecciona un usuario antes de generar la credencial.")
            return

        user = self._users.get(user_id, {})
        uid = str(user.get("uid") or "").strip()
        if not uid:
            messagebox.showerror(
                "Identidad incompleta",
                "El usuario seleccionado no tiene un UID válido. Actualiza sus datos antes de emitir una credencial.",
            )
            return
        if user.get("activated"):
            confirm = messagebox.askyesno(
                "Usuario activado",
                "Este usuario ya está activado. ¿Deseas generar un nuevo Código y QR de activación?",
            )
            if not confirm:
                return

        ttl_minutes = self._resolve_ttl_minutes()
        if ttl_minutes == -1:
            return
        auto_approve = self.auto_approve_var.get() if hasattr(self, "auto_approve_var") else True
        self._clear_qr()

        def task():
            return self.api.post(f"/api/users/{user_id}/activation", {"ttl_minutes": ttl_minutes, "auto_approve": auto_approve})

        def on_success(response):
            data = response.get("data", {})
            code = data.get("code")
            expires = data.get("expires_at", "-")
            if not code:
                raise RuntimeError("Respuesta sin codigo")

            expires_epoch = None
            if expires and expires != "-":
                parsed_dt = self._parse_expires_at(expires)
                if parsed_dt:
                    expires_epoch = parsed_dt.timestamp()

            user_is_gat = bool(user.get("is_gatillador") or user.get("is_authorized"))
            user_role = "gatillador" if user_is_gat else (user.get("role") or (self.role_var.get() if hasattr(self, "role_var") else "estudiante")).strip()
            qr_data = build_activation_qr_data(uid, code, expires_sec=expires_epoch, auto_approve=auto_approve, role=user_role)

            self._current_auto_approve = auto_approve
            self.code_var.set(code)
            self._set_qr_expiration(expires)
            self.qr_data_var.set(qr_data)
            self._update_activation_status()
            self._render_qr(qr_data)

            # Registrar en el historial del usuario v8.0.7
            now_str = datetime.now().strftime("%d/%m/%Y %H:%M hs")
            exp_display = expires if (expires and expires != "-") else "Sin Expiración"
            method_label = "Instantáneo Nube" if auto_approve else "Servidor Escolar"
            auto_flag = "1" if auto_approve else "0"

            if uid not in self._user_code_history:
                self._user_code_history[uid] = []
            self._user_code_history[uid].append({
                "created_at": now_str,
                "code": code,
                "expires_at": exp_display,
                "method": method_label,
                "auto_approve": auto_flag,
                "status": "Activo"
            })
            if not self._save_user_code_history_file():
                messagebox.showwarning(
                    "Credencial emitida; historial no guardado",
                    "El servidor emitió la credencial, pero no se pudo guardar el historial local. "
                    "Conserva el código y revisa los permisos o el espacio disponible.",
                )
            self._refresh_user_codes_history()

        def on_error(_exc: Exception):
            if isinstance(_exc, (requests.ConnectionError, requests.Timeout)):
                messagebox.showwarning(
                    "Resultado de emisión incierto",
                    "No se pudo confirmar si el servidor procesó la solicitud. "
                    "No se generó una credencial local. No vuelvas a solicitarla todavía: "
                    "confirma primero en el servidor si se creó una credencial.",
                )
                return
            messagebox.showerror(
                "No se pudo emitir la credencial",
                "El servidor rechazó la solicitud o devolvió una respuesta inválida. "
                "No se generó una credencial local. Revisa el diagnóstico y vuelve a intentarlo.",
            )

        self._run_task(
            "Generando codigo",
            task,
            on_success,
            on_error=on_error,
            show_error=False,
        )

    def _clear_qr(self) -> None:
        self._current_auto_approve = None
        self.code_var.set("-")
        self._stop_qr_countdown()
        self.expires_var.set("-")
        self.qr_data_var.set("-")
        for label in (getattr(self, "qr_label", None), getattr(self, "details_qr_label", None)):
            if label is not None:
                label.configure(image="", text="Sin QR disponible")
                label.image = None
        self._qr_photo = None
        self._update_activation_status()

    def _update_activation_status(self) -> None:
        user = self._users.get(self._activation_selected_user_id, {})
        if user.get("activated") or user.get("device_id"):
            status = "Dispositivo activado"
            style = "SuccessBadge.TLabel"
        elif self.code_var.get() != "-":
            status = "Credencial generada · pendiente de activar"
            style = "Activation.TLabel"
        else:
            status = "Sin credencial generada"
            style = "NeutralBadge.TLabel"
        self.activation_status_var.set(status)
        if hasattr(self, "activation_status_badge"):
            self.activation_status_badge.configure(style=style)

    def _set_qr_expiration(self, expires_at_raw: Optional[str]) -> None:
        self._stop_qr_countdown()
        expires_at = self._parse_expires_at(expires_at_raw)
        if not expires_at:
            self.expires_var.set(expires_at_raw or "-")
            return
        self._qr_expires_at = expires_at
        self._update_qr_countdown()

    def _parse_expires_at(self, value: Optional[str]) -> Optional[datetime]:
        raw = (value or "").strip()
        if not raw or raw == "-":
            return None
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            try:
                from zoneinfo import ZoneInfo
                local_tz = ZoneInfo("America/Argentina/Buenos_Aires")
            except Exception:
                local_tz = datetime.now().astimezone().tzinfo
            parsed = parsed.replace(tzinfo=local_tz)
        return parsed.astimezone(timezone.utc)

    def _update_qr_countdown(self) -> None:
        # Cancelar cualquier temporizador previo para evitar acumulación
        if hasattr(self, "_qr_countdown_job") and self._qr_countdown_job:
            try:
                self.root.after_cancel(self._qr_countdown_job)
            except Exception:
                pass
            self._qr_countdown_job = None

        if not self._qr_expires_at:
            self.expires_var.set("Sin Expiración")
            return

        now = datetime.now(timezone.utc)
        remaining = int((self._qr_expires_at - now).total_seconds())
        if remaining <= 0:
            self.expires_var.set("Expirado")
            self._qr_expires_at = None
            self._qr_countdown_job = None
            return

        hours, rem = divmod(remaining, 3600)
        minutes, seconds = divmod(rem, 60)

        if hours >= 24:
            days, rem_hours = divmod(hours, 24)
            self.expires_var.set(f"{days}d {rem_hours:02d}:{minutes:02d}:{seconds:02d}")
        else:
            self.expires_var.set(f"{hours:02d}:{minutes:02d}:{seconds:02d}")

        self._qr_countdown_job = self.root.after(1000, self._update_qr_countdown)

    def _stop_qr_countdown(self) -> None:
        if self._qr_countdown_job:
            try:
                self.root.after_cancel(self._qr_countdown_job)
            except tk.TclError:
                pass
            self._qr_countdown_job = None
        self._qr_expires_at = None

    def _open_edit_dialog(self) -> None:
        user_id = self._selected_user_id()
        if user_id is None:
            messagebox.showinfo("Seleccionar", "Selecciona un usuario.")
            return

        user = self._users.get(user_id, {})
        dialog = tk.Toplevel(self.root)
        dialog.title("Editar usuario")
        dialog.geometry("420x560")
        dialog.minsize(360, 420)
        dialog.configure(background=self.colors["bg"])
        dialog.resizable(True, True)

        body = ttk.Frame(dialog, style="App.TFrame")
        body.pack(side="top", fill="both", expand=True)
        form_canvas = tk.Canvas(
            body,
            background=self.colors["bg"],
            highlightthickness=0,
            borderwidth=0,
        )
        form_scrollbar = ttk.Scrollbar(body, orient="vertical", command=form_canvas.yview)
        form_canvas.configure(yscrollcommand=form_scrollbar.set)
        form_canvas.pack(side="left", fill="both", expand=True)
        form_scrollbar.pack(side="right", fill="y")
        form = ttk.Frame(form_canvas, padding=12, style="App.TFrame")
        form_window = form_canvas.create_window((0, 0), window=form, anchor="nw")
        form.bind(
            "<Configure>",
            lambda _event: form_canvas.configure(scrollregion=form_canvas.bbox("all")),
        )
        form_canvas.bind(
            "<Configure>",
            lambda event: form_canvas.itemconfigure(form_window, width=event.width),
        )

        dni_var = tk.StringVar(value=user.get("dni", ""))
        first_name_var = tk.StringVar(value=user.get("first_name", ""))
        last_name_var = tk.StringVar(value=user.get("last_name", ""))
        role_var = tk.StringVar(value=user.get("role", "estudiante"))
        grade_var = tk.StringVar(value=str(user.get("initial_grade") or ""))
        active_var = tk.BooleanVar(value=bool(user.get("active", True)))

        ttk.Label(form, text="DNI").grid(row=0, column=0, sticky="w", pady=(0, 0))
        ttk.Entry(form, textvariable=dni_var, width=22).grid(row=1, column=0, sticky="ew")

        ttk.Label(form, text="Nombre").grid(row=2, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(form, textvariable=first_name_var, width=22).grid(row=3, column=0, sticky="ew")

        ttk.Label(form, text="Apellido").grid(row=4, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(form, textvariable=last_name_var, width=22).grid(row=5, column=0, sticky="ew")

        ttk.Label(form, text="Rol").grid(row=6, column=0, sticky="w", pady=(8, 0))
        role_combo = ttk.Combobox(
            form,
            textvariable=role_var,
            values=["estudiante", "personal", "familiar"],
            state="readonly",
        )
        role_combo.grid(row=7, column=0, sticky="ew")

        # Secciones dinámicas (Se ocultan/muestran según rol v7.5)
        grade_label = ttk.Label(form, text="Año inicial (Máx 3 caracteres)")
        grade_container = ttk.Frame(form)
        grade_entry = ttk.Entry(grade_container, textvariable=grade_var, width=8)
        grade_entry.pack(side="left")

        edit_counter_var = tk.StringVar(value=f"{len(grade_var.get())}/3")
        edit_counter_label = ttk.Label(grade_container, textvariable=edit_counter_var, style="Muted.TLabel")
        edit_counter_label.pack(side="left", padx=4)

        rank_label = ttk.Label(form, text="Cargo Institucional")
        edit_rank_var = tk.StringVar(value=user.get("rank", "Maestro"))
        edit_rank_combo = ttk.Combobox(form, textvariable=edit_rank_var, state="readonly", values=["Director", "Vicedirector", "Maestro", "Preceptor", "Portero", "Administrativo", "Seguridad", "Mantenimiento"])

        # --- ESTADO DE VIGILANCIA v7.5 ---
        ttk.Label(form, text="Estado de Vigilancia").grid(row=12, column=0, sticky="w", pady=(8, 0))
        ttk.Checkbutton(form, text="Cuenta Activa (Habilita FCM y Alertas)", variable=active_var).grid(row=13, column=0, sticky="w")

        # --- SUBSECCIÓN DE VINCULACIÓN FAMILIA/ESTUDIANTE EN EDICIÓN ---
        links_frame = ttk.Frame(form, padding=8, style="Card.TFrame")
        links_frame.grid(row=14, column=0, sticky="ew", pady=(12, 0))

        lbl_link_title = ttk.Label(links_frame, text="👨‍倾‍👧 Vinculación de Tutores / Hijos", style="Section.TLabel")
        lbl_link_title.pack(anchor="w")

        lbl_link_badge = ttk.Label(links_frame, text="", font=self.fonts["small_bold"])
        lbl_link_badge.pack(anchor="w", pady=(2, 6))

        tree_links = ttk.Treeview(links_frame, columns=("id", "dni", "name", "role", "status"), show="headings", height=4)
        tree_links.heading("id", text="ID")
        tree_links.heading("dni", text="DNI")
        tree_links.heading("name", text="Persona Vinculada")
        tree_links.heading("role", text="Rol")
        tree_links.heading("status", text="Estado")
        tree_links.column("id", width=35, anchor="center")
        tree_links.column("dni", width=80, anchor="center")
        tree_links.column("name", width=160, anchor="w")
        tree_links.column("role", width=80, anchor="center")
        tree_links.column("status", width=80, anchor="center")
        tree_links.pack(fill="x", expand=True, pady=(0, 6))

        input_link_frame = ttk.Frame(links_frame)
        input_link_frame.pack(fill="x", pady=(0, 4))

        dlg_grade_lbl = ttk.Label(input_link_frame, text="Curso:", style="Muted.TLabel")
        dlg_grade_filter_var = tk.StringVar(value="Todos")
        dlg_grade_combo = ttk.Combobox(
            input_link_frame,
            textvariable=dlg_grade_filter_var,
            values=["Todos", "1A", "2A", "3A", "4A", "5A", "6A", "7A"],
            state="readonly",
            width=6
        )

        entry_link_var = tk.StringVar()
        entry_link_combo = ttk.Combobox(input_link_frame, textvariable=entry_link_var, width=24)
        entry_link_combo.pack(side="left", padx=(0, 4))

        def _update_dialog_candidates_live(event=None):
            if event and hasattr(event, "keysym") and event.keysym in ("Return", "KP_Enter", "Up", "Down", "Left", "Right"):
                return
            role_v = role_var.get().strip().lower()
            raw_q = entry_link_var.get().strip().lower()
            filter_g = dlg_grade_filter_var.get()
            q_tokens = raw_q.split()

            cand_list = []
            if role_v in ("familiar", "familias", "familia"):
                for u in self._users.values():
                    if str(u.get("role") or "").lower() in ("estudiante", "estudiantes", "alumno"):
                        u_grade = str(u.get("initial_grade") or "").strip()
                        if not match_student_grade(u_grade, filter_g):
                            continue
                        dni_val = u.get("dni")
                        dni_str = dni_val if (dni_val and dni_val != "-") else f"ID:{u.get('user_id') or u.get('id')}"
                        name_str = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip()
                        grade_str = u.get("initial_grade") or ""
                        entry = f"[{dni_str}] {name_str} ({grade_str})"
                        haystack = f"{entry} {name_str} {dni_str} {grade_str}".lower()
                        if q_tokens:
                            if all(t in haystack for t in q_tokens):
                                cand_list.append(entry)
                        else:
                            cand_list.append(entry)
            elif role_v in ("estudiante", "estudiantes", "alumno"):
                for u in self._users.values():
                    if str(u.get("role") or "").lower() in ("familiar", "familias", "familia"):
                        dni_val = u.get("dni")
                        dni_str = dni_val if (dni_val and dni_val != "-") else f"ID:{u.get('user_id') or u.get('id')}"
                        name_str = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip()
                        entry = f"[{dni_str}] {name_str} (Tutor)"
                        haystack = f"{entry} {name_str} {dni_str}".lower()
                        if q_tokens:
                            if all(t in haystack for t in q_tokens):
                                cand_list.append(entry)
                        else:
                            cand_list.append(entry)

            sorted_cand = sorted(cand_list)
            if len(sorted_cand) > 50:
                sorted_cand = sorted_cand[:50] + [f"⚠️ Mostrando 50 de {len(sorted_cand)} candidatos"]
            entry_link_combo["values"] = sorted_cand

        dlg_grade_combo.bind("<<ComboboxSelected>>", lambda _e: _update_dialog_candidates_live())
        entry_link_combo.bind("<KeyRelease>", _update_dialog_candidates_live)
        entry_link_combo.bind("<Return>", lambda _e: _add_dialog_link())
        entry_link_combo.bind("<KP_Enter>", lambda _e: _add_dialog_link())

        def _refresh_dialog_links():
            for item in tree_links.get_children():
                tree_links.delete(item)
            role_val = role_var.get().strip().lower()
            u_id = user.get("id") or user.get("user_id")
            if not u_id: return

            if role_val in ("familiar", "familias", "familia"):
                dlg_grade_lbl.pack(side="left", padx=(0, 2), before=entry_link_combo)
                dlg_grade_combo.pack(side="left", padx=(0, 4), before=entry_link_combo)
            else:
                dlg_grade_lbl.pack_forget()
                dlg_grade_combo.pack_forget()

            _update_dialog_candidates_live()

            try:
                resp = self.api.get_family_links(u_id)
                data = resp.get("data", {})
                items = data.get("items", [])
                active_cnt = data.get("active_count", 0)
                if role_val in ("familiar", "familias", "familia"):
                    if not items:
                        lbl_link_badge.configure(text="⚠️ 0 Hijos Asignados (Cuenta Huérfana)", foreground=self.colors["warning"])
                    elif active_cnt == 0:
                        lbl_link_badge.configure(text=f"⚠️ 0 Hijos Activos de {len(items)} (Sin Alumnos Activos)", foreground=self.colors["warning"])
                    else:
                        lbl_link_badge.configure(text=f"🟢 {active_cnt} Hijos Activos en la Escuela", foreground=self.colors["lan"])

                    for s in items:
                        st_txt = "🟢 ACTIVO" if s.get("active") else "⚠️ INACTIVO"
                        tree_links.insert("", "end", values=(s.get("user_id"), s.get("dni") or "-", s.get("name"), s.get("initial_grade") or "Estudiante", st_txt))
                elif role_val in ("estudiante", "estudiantes", "alumno"):
                    if not items:
                        lbl_link_badge.configure(text="⚠️ Sin Tutores Vinculados", foreground=self.colors["warning"])
                    else:
                        lbl_link_badge.configure(text=f"🟢 {len(items)} Tutores Vinculados", foreground=self.colors["lan"])

                    for p in items:
                        st_txt = "🟢 ACTIVO" if p.get("active") else "⚠️ INACTIVO"
                        tree_links.insert("", "end", values=(p.get("user_id"), p.get("dni") or "-", p.get("name"), "Familiar", st_txt))
                else:
                    links_frame.grid_remove()
                return
            except Exception:
                pass

            db_session = self._get_db_session()
            if not db_session: return
            try:
                if role_val in ("familiar", "familias", "familia"):
                    linked_users = crud.get_family_students(db_session, u_id)
                    active_cnt = sum(1 for s in linked_users if s.active)
                    if not linked_users:
                        lbl_link_badge.configure(text="⚠️ 0 Hijos Asignados (Cuenta Huérfana)", foreground=self.colors["warning"])
                    elif active_cnt == 0:
                        lbl_link_badge.configure(text=f"⚠️ 0 Hijos Activos de {len(linked_users)} (Sin Alumnos Activos)", foreground=self.colors["warning"])
                    else:
                        lbl_link_badge.configure(text=f"🟢 {active_cnt} Hijos Activos en la Escuela", foreground=self.colors["lan"])

                    for s in linked_users:
                        st_txt = "🟢 ACTIVO" if s.active else "⚠️ INACTIVO"
                        tree_links.insert("", "end", values=(s.id, s.dni or "-", s.name, s.initial_grade or "Estudiante", st_txt))

                elif role_val in ("estudiante", "estudiantes", "alumno"):
                    parents = (
                        db_session.query(models.User)
                        .join(models.FamilyStudentLink, models.FamilyStudentLink.family_user_id == models.User.id)
                        .filter(models.FamilyStudentLink.student_user_id == u_id)
                        .all()
                    )
                    active_cnt = sum(1 for p in parents if p.active)
                    if not parents:
                        lbl_link_badge.configure(text="⚠️ Sin Tutores Vinculados", foreground=self.colors["warning"])
                    else:
                        lbl_link_badge.configure(text=f"🟢 {len(parents)} Tutores Vinculados", foreground=self.colors["lan"])

                    for p in parents:
                        st_txt = "🟢 ACTIVO" if p.active else "⚠️ INACTIVO"
                        tree_links.insert("", "end", values=(p.id, p.dni or "-", p.name, "Familiar", st_txt))
                else:
                    links_frame.grid_remove()
            finally:
                db_session.close()

        def _add_dialog_link():
            target_val = entry_link_var.get().strip()
            if not target_val: return
            role_val = role_var.get().strip().lower()
            u_id = user.get("id") or user.get("user_id")
            if not u_id: return

            try:
                res = self.api.add_family_links(u_id, [target_val])
                linked_ids = res.get("data", {}).get("linked_ids", [])
                if linked_ids:
                    entry_link_var.set("")
                    _refresh_dialog_links()
                    msg = "✅ Estudiante vinculado correctamente al tutor." if role_val in ("familiar", "familias", "familia") else "✅ Tutor vinculado correctamente al estudiante."
                    messagebox.showinfo("Vínculo Agregado", msg, parent=dialog)
                    return
                else:
                    messagebox.showerror("No Encontrado", f"No se encontró usuario para vincular con DNI/UID/ID [{target_val}].", parent=dialog)
                    return
            except Exception:
                pass

            db_session = self._get_db_session()
            if not db_session: return
            try:
                if role_val in ("familiar", "familias", "familia"):
                    res = crud.link_family_student_by_identifiers(db_session, u_id, [target_val])
                    if res:
                        entry_link_var.set("")
                        _refresh_dialog_links()
                        messagebox.showinfo("Vínculo Agregado", "✅ Estudiante vinculado correctamente al tutor.", parent=dialog)
                    else:
                        messagebox.showerror("No Encontrado", f"No se encontró un estudiante activo con DNI/UID [{target_val}].", parent=dialog)
                elif role_val in ("estudiante", "estudiantes", "alumno"):
                    fam_user = (
                        db_session.query(models.User)
                        .filter(or_(models.User.dni == target_val, models.User.uid == target_val))
                        .filter(models.User.role == "familiar")
                        .first()
                    )
                    if fam_user:
                        res = crud.link_family_student_by_identifiers(db_session, fam_user.id, [str(u_id)])
                        if res:
                            entry_link_var.set("")
                            _refresh_dialog_links()
                            messagebox.showinfo("Vínculo Agregado", "✅ Tutor vinculado correctamente al estudiante.", parent=dialog)
                    else:
                        messagebox.showerror("No Encontrado", f"No se encontró un usuario Familiar con DNI/UID [{target_val}].", parent=dialog)
            finally:
                db_session.close()

        def _remove_dialog_link():
            sel = tree_links.selection()
            if not sel: return
            item_vals = tree_links.item(sel[0], "values")
            linked_id = int(item_vals[0])
            role_val = role_var.get().strip().lower()
            u_id = user.get("id") or user.get("user_id")
            if not u_id: return

            try:
                self.api.delete_family_link(u_id, linked_id)
                _refresh_dialog_links()
                messagebox.showinfo("Desvinculado", "✅ Vínculo removido exitosamente.", parent=dialog)
                return
            except Exception:
                pass

            db_session = self._get_db_session()
            if not db_session: return
            try:
                if role_val in ("familiar", "familias", "familia"):
                    db_session.query(models.FamilyStudentLink).filter(
                        models.FamilyStudentLink.family_user_id == u_id,
                        models.FamilyStudentLink.student_user_id == linked_id
                    ).delete(synchronize_session=False)
                elif role_val in ("estudiante", "estudiantes", "alumno"):
                    db_session.query(models.FamilyStudentLink).filter(
                        models.FamilyStudentLink.family_user_id == linked_id,
                        models.FamilyStudentLink.student_user_id == u_id
                    ).delete(synchronize_session=False)
                db_session.commit()
                _refresh_dialog_links()
                messagebox.showinfo("Desvinculado", "✅ Vínculo removido exitosamente.", parent=dialog)
            finally:
                db_session.close()

        btn_add_link = ttk.Button(input_link_frame, text="➕ Vincular DNI/UID", style="Accent.TButton", command=_add_dialog_link)
        btn_add_link.pack(side="left", padx=(0, 4))

        btn_del_link = ttk.Button(input_link_frame, text="🗑️ Desvincular", style="Ghost.TButton", command=_remove_dialog_link)
        btn_del_link.pack(side="left")

        _refresh_dialog_links()

        def toggle_grade(*_args):
            role_val = role_var.get().strip().lower()
            is_student = role_val == "estudiante"
            is_personal = role_val == "personal"

            # Gestión de visibilidad inteligente
            if is_student:
                grade_label.grid(row=8, column=0, sticky="w", pady=(8, 0))
                grade_container.grid(row=9, column=0, sticky="w")
            else:
                grade_label.grid_remove()
                grade_container.grid_remove()
                grade_var.set("")

            if is_personal:
                rank_label.grid(row=10, column=0, sticky="w", pady=(8, 0))
                edit_rank_combo.grid(row=11, column=0, sticky="ew")
            else:
                rank_label.grid_remove()
                edit_rank_combo.grid_remove()

            # Lógica de conteo para edición
            val = grade_var.get().upper()
            if len(val) > 3:
                val = val[:3]
                grade_var.set(val)
            edit_counter_var.set(f"{len(val)}/3")

        role_combo.bind("<<ComboboxSelected>>", toggle_grade)
        grade_var.trace_add("write", toggle_grade)
        form.columnconfigure(0, weight=1)
        toggle_grade()

        def save():
            grade_value = _parse_grade(grade_var.get())
            if role_var.get().strip().lower() == "estudiante" and grade_value is None:
                messagebox.showwarning("Año requerido", "Complete el curso del estudiante (Máx 3 caracteres, ej: 6A).")
                return

            payload = {
                "dni": dni_var.get().strip(),
                "first_name": first_name_var.get().strip(),
                "last_name": last_name_var.get().strip(),
                "role": role_var.get().strip(),
                "initial_grade": grade_value,
                "rank": edit_rank_var.get() if role_var.get().strip().lower() == "personal" else None,
                "active": active_var.get(),
            }

            def task():
                return self.api.patch(f"/api/users/{user_id}", payload)

            def on_success(_):
                dialog.destroy()
                self._refresh_user(user_id)

            self._run_task("Actualizando usuario", task, on_success)

        actions = ttk.Frame(dialog, padding=(12, 8), style="App.TFrame")
        actions.pack(side="bottom", fill="x")
        ttk.Button(actions, text="Guardar Cambios", style="Accent.TButton", command=save).pack(
            side="right"
        )

    def _delete_user(self) -> None:
        user_id = self._selected_user_id()
        if user_id is None:
            messagebox.showinfo("Seleccionar", "Selecciona un usuario.")
            return
        confirm = messagebox.askyesno(
            "Eliminar usuario",
            "Esta accion borra el usuario de la BD. Deseas continuar?",
        )
        if not confirm:
            return

        def task():
            return self.api.delete(f"/api/users/{user_id}")

        def on_success(_):
            self._clear_selected()
            self._refresh_all()

        self._run_task("Eliminando usuario", task, on_success)

    def _clear_selected(self) -> None:
        if self.tree.selection():
            self.tree.selection_remove(self.tree.selection())
        self.selected_id_var.set("-")
        self.selected_uid_var.set("-")
        self.selected_dni_var.set("-")
        self.selected_first_name_var.set("-")
        self.selected_last_name_var.set("-")
        self.selected_rank_var.set("-")
        self.selected_role_var.set("-")
        self.selected_grade_var.set("-")
        self.selected_account_var.set("-")
        self.selected_active_var.set("-")
        self.selected_fcm_var.set("-")
        self.selected_fcm_updated_at_var.set("-")
        self.selected_fcm_error_var.set("-")
        self.selected_fcm_age_var.set("-")
        self.selected_device_var.set("-")
        self.selected_device_count_var.set("-")
        self.selected_activated_at_var.set("-")
        self._clear_qr()

    def _safe_copy_text(self, text: str) -> None:
        """
        Copia texto al portapapeles del SO mediante subproceso independiente desacoplado
        (xclip/wl-copy/clip.exe/pbcopy) para evitar bloqueos del bucle X11/Tkinter.
        """
        clean_text = str(text or "")
        if not clean_text:
            return

        # 1. Intento xclip (Linux X11) - Desacoplado
        try:
            p = subprocess.Popen(
                ["xclip", "-selection", "clipboard"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True
            )
            p.communicate(input=clean_text.encode("utf-8"), timeout=1)
            return
        except Exception:
            pass

        # 2. Intento wl-copy (Linux Wayland)
        try:
            p = subprocess.Popen(
                ["wl-copy"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True
            )
            p.communicate(input=clean_text.encode("utf-8"), timeout=1)
            return
        except Exception:
            pass

        # 3. Intento clip.exe (Windows)
        try:
            p = subprocess.Popen(
                ["clip"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True
            )
            p.communicate(input=clean_text.encode("utf-16le"), timeout=1)
            return
        except Exception:
            pass

        # 4. Fallback a Tkinter
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(clean_text)
            self.root.update_idletasks()
        except Exception:
            pass

    def _copy_to_clipboard(self, text: str, label: str) -> None:
        """Copia un texto al portapapeles sin congelar el hilo de Tkinter."""
        if not text or text == "-":
            return
        self._safe_copy_text(text)
        self._set_status(f"{label} copiado al portapapeles.")

    def _copy_single_field(self, val: str, label_name: str) -> None:
        clean_val = str(val or "").strip()
        if not clean_val or clean_val == "-":
            messagebox.showwarning("Sin datos", f"No hay {label_name} disponible para copiar.")
            return
        self._safe_copy_text(clean_val)
        self._set_status(f"{label_name} ({clean_val}) copiado al portapapeles.")
        messagebox.showinfo("Copiado al Portapapeles", f"Se copió el {label_name}:\n\n{clean_val}")

    def _load_user_code_history_file(self) -> Dict[str, List[dict]]:
        history_path = get_user_data_dir() / "code_history.json"
        legacy_history_path = Path.home() / ".angel_guardian_activator_code_history.json"
        if not history_path.exists() and legacy_history_path.exists():
            history_path = legacy_history_path
        if history_path.exists():
            try:
                with open(history_path, "r", encoding="utf-8") as f:
                    history = json.load(f)
                if isinstance(history, dict) and all(
                    isinstance(entries, list) for entries in history.values()
                ):
                    for entries in history.values():
                        for entry in entries:
                            if not isinstance(entry, dict):
                                continue
                            for key in ("status", "method", "ttl"):
                                value = entry.get(key)
                                if isinstance(value, str):
                                    entry[key] = self._clean_legacy_visual_label(value)
                    return history
                raise ValueError("Formato de historial inválido")
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                logger.warning(
                    "Error cargando historial de códigos (%s).",
                    type(exc).__name__,
                )
        return {}

    @staticmethod
    def _clean_legacy_visual_label(value: str) -> str:
        return "".join(
            character
            for character in value
            if unicodedata.category(character) != "So"
            and ord(character) not in {0xFE0E, 0xFE0F, 0x200D, 0x20E3}
            and not 0x1F3FB <= ord(character) <= 0x1F3FF
        ).strip()

    def _auto_purge_obsolete_qr_history(self, days: int = 180) -> int:
        """
        Limpia automáticamente de `code_history.json` las entradas de códigos QR consumidos,
        revocados o vencidos con más de `days` (180 por defecto) días de antigüedad.
        Conserva siempre los códigos activos vigentes.
        """
        if not hasattr(self, "_user_code_history") or not self._user_code_history:
            return 0

        now_utc = datetime.now(timezone.utc)
        cutoff_dt = now_utc - timedelta(days=days)
        purged_count = 0
        cleaned_history = {}

        for uid, entries in list(self._user_code_history.items()):
            valid_entries = []
            for entry in entries:
                status = str(entry.get("status", "")).upper()
                created_at_str = entry.get("created_at") or entry.get("expires_at")

                entry_dt = None
                if created_at_str:
                    try:
                        raw = str(created_at_str).strip()
                        if raw.endswith("Z"):
                            raw = raw[:-1] + "+00:00"
                        entry_dt = datetime.fromisoformat(raw)
                        if entry_dt.tzinfo is None:
                            entry_dt = entry_dt.replace(tzinfo=timezone.utc)
                    except Exception:
                        entry_dt = None

                is_consumed_or_revoked = any(k in status for k in ["CONSUMIDO", "REVOCADO", "INVALIDO", "VENCIDO"])
                if entry_dt and entry_dt < cutoff_dt and is_consumed_or_revoked:
                    purged_count += 1
                    continue

                valid_entries.append(entry)

            if valid_entries:
                cleaned_history[uid] = valid_entries
            elif entries:
                purged_count += len(entries)

        if purged_count > 0:
            self._user_code_history = cleaned_history
            self._save_user_code_history_file()
            logger.info("Mantenimiento de Activador: purgadas %d entradas obsoletas (>%d días) de code_history.json", purged_count, days)

        return purged_count

    def _save_user_code_history_file(self) -> bool:
        history_path = get_user_data_dir() / "code_history.json"
        temp_path = None
        try:
            history_path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{history_path.name}.",
                suffix=".tmp",
                dir=history_path.parent,
                text=True,
            )
            temp_path = Path(temp_name)
            if os.name != "nt":
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as history_file:
                json.dump(self._user_code_history, history_file, ensure_ascii=False, indent=2)
                history_file.flush()
                os.fsync(history_file.fileno())
            os.replace(temp_path, history_path)
            if os.name != "nt":
                os.chmod(history_path, 0o600)
            return True
        except (OSError, TypeError, ValueError) as exc:
            logger.error(
                "No se pudo guardar el historial de credenciales (%s): %s",
                type(exc).__name__,
                exc,
            )
            if temp_path is not None:
                try:
                    temp_path.unlink()
                except FileNotFoundError:
                    pass
            return False

    def _delete_selected_code_history_entry(self) -> None:
        if not hasattr(self, "user_codes_tree"):
            return
        selection = self.user_codes_tree.selection()
        if not selection:
            messagebox.showwarning("Selección Requerida", "Seleccione un código de la lista del historial de este usuario para borrar.")
            return

        vals = self.user_codes_tree.item(selection[0], "values")
        if not vals or len(vals) < 5:
            return

        code = vals[1]
        status = vals[4]
        uid = self.selected_uid_var.get()
        if not uid or uid == "-":
            messagebox.showerror("Identidad incompleta", "No se pudo identificar al usuario asociado al código.")
            return

        confirm = messagebox.askyesno(
            "Confirmar Borrado de Registro",
            f"¿Desea eliminar el registro del código {code} del historial de {uid}?\n\nSi el código estaba activo, también será revocado en el servidor para mayor seguridad."
        )
        if not confirm:
            return

        if "Activo" in status:
            def task():
                self.api.post("/api/activations/revoke", {"uid": uid, "code": code})
                return True

            def on_success(_response):
                self._remove_code_history_entry(uid, code, remote_revoked=True)

            self._run_task(
                f"Revocando código {code} antes de borrar historial",
                task,
                on_success,
            )
            return

        self._remove_code_history_entry(uid, code)

    def _remove_code_history_entry(
        self, uid: str, code: str, *, remote_revoked: bool = False
    ) -> None:
        history = self._user_code_history.get(uid, [])
        self._user_code_history[uid] = [
            item for item in history if item.get("code") != code
        ]
        if not self._save_user_code_history_file():
            self._user_code_history[uid] = history
            if remote_revoked:
                for item in history:
                    if item.get("code") == code:
                        item["status"] = "Invalidado"
            self._refresh_user_codes_history()
            messagebox.showwarning(
                "Historial no guardado",
                "No se pudo persistir el cambio en el historial local. "
                + (
                    "El servidor confirmó la revocación; el registro se conserva como invalidado en esta sesión."
                    if remote_revoked
                    else "El registro se conserva sin cambios."
                ),
            )
            return
        self._refresh_user_codes_history()
        self._set_status(f"Registro del código {code} eliminado del historial.")
        messagebox.showinfo("Registro Eliminado", f"El registro del código {code} fue eliminado del historial.")

    def _refresh_user_codes_history(self) -> None:
        trees = []
        if hasattr(self, "user_codes_tree"):
            trees.append(self.user_codes_tree)
        if hasattr(self, "user_codes_tree_home"):
            trees.append(self.user_codes_tree_home)

        if not trees:
            return

        uid = self.selected_uid_var.get()
        user_id = self._last_selected_user_id or self._selected_user_id()
        user = self._users.get(user_id, {}) if user_id else {}
        history = self._user_code_history.get(uid, []) if (uid and uid != "-") else []

        for tree in trees:
            prev_selected_code = None
            sel = tree.selection()
            if sel:
                vals = tree.item(sel[0], "values")
                if vals and len(vals) >= 2:
                    prev_selected_code = vals[1]

            for item in tree.get_children():
                tree.delete(item)

            item_to_reselect = None
            for rec in reversed(history):
                created_at = rec.get("created_at", "-")
                code = rec.get("code", "-")
                raw_exp = rec.get("expires_at") or rec.get("ttl") or "Sin Expiración"
                if raw_exp and raw_exp != "-" and "Sin Expir" not in str(raw_exp):
                    expires_at = self._format_timestamp_local(str(raw_exp)) or str(raw_exp)
                else:
                    expires_at = str(raw_exp)

                method = self._clean_legacy_visual_label(str(rec.get("method", "Instantáneo Nube")))
                status = self._clean_legacy_visual_label(str(rec.get("status", "Activo")))

                if rec.get("consumed") or rec.get("used"):
                    status = "Consumido"
                    rec["status"] = status

                item_id = tree.insert("", "end", values=(created_at, code, expires_at, method, status))

                if prev_selected_code and code == prev_selected_code:
                    item_to_reselect = item_id

            if item_to_reselect:
                try:
                    tree.selection_set(item_to_reselect)
                    tree.focus(item_to_reselect)
                except Exception:
                    pass

    def _reload_qr_from_history(self) -> None:
        tree = None
        if hasattr(self, "user_codes_tree_home") and self.user_codes_tree_home.selection():
            tree = self.user_codes_tree_home
        elif hasattr(self, "user_codes_tree") and self.user_codes_tree.selection():
            tree = self.user_codes_tree

        if tree is None:
            messagebox.showwarning("Selección Requerida", "Seleccione un código del historial para recargarlo.")
            return

        selection = tree.selection()
        if not selection:
            messagebox.showwarning("Selección Requerida", "Seleccione un código del historial para recargarlo.")
            return

        vals = tree.item(selection[0], "values")
        if not vals or len(vals) < 5:
            messagebox.showwarning("Selección Requerida", "Seleccione un código válido del historial.")
            return

        created_at, code, expires_at, method, status = vals[:5]
        status_clean = str(status).strip().lower()

        if "consumido" in status_clean or "usado" in status_clean:
            messagebox.showwarning("Código Consumido", f"El código [{code}] ya fue consumido por un dispositivo activado y no se puede reutilizar.")
            return

        if "revocado" in status_clean or "inválido" in status_clean or "invalido" in status_clean:
            messagebox.showwarning("Código Invalidador", f"El código [{code}] fue revocado o invalidado y no se puede utilizar.")
            return

        uid = self.selected_uid_var.get()
        user_id = self._last_selected_user_id or self._selected_user_id()
        user = self._users.get(user_id, {}) if user_id else {}

        user_is_gat = bool(user.get("is_gatillador") or user.get("is_authorized"))
        user_role = "gatillador" if user_is_gat else (user.get("role") or "estudiante").strip()
        auto_approve = "escolar" not in str(method).lower()

        expires_epoch = None
        if expires_at and expires_at != "-" and "sin expir" not in str(expires_at).lower():
            parsed_dt = self._parse_expires_at(expires_at)
            if parsed_dt:
                expires_epoch = parsed_dt.timestamp()

        qr_data = build_activation_qr_data(uid, code, expires_sec=expires_epoch, auto_approve=auto_approve, role=user_role)

        self._current_auto_approve = auto_approve
        self.code_var.set(code)
        self.qr_data_var.set(qr_data)
        self.activation_link_var.set(qr_data)
        self._set_qr_expiration(expires_at)
        self._update_activation_status()
        self._render_qr(qr_data)

        self._set_status(f"✅ Código {code} recargado en el panel principal.")
        messagebox.showinfo("QR Recargado", f"✅ Código {code} y QR activo cargados con éxito en el panel superior.", parent=self.root)

    def _copy_selected_code_from_history(self) -> None:
        if not hasattr(self, "user_codes_tree"):
            return
        selection = self.user_codes_tree.selection()
        if not selection:
            messagebox.showwarning("Selección Requerida", "Seleccione un código de la lista del historial de este usuario para copiar.")
            return

        vals = self.user_codes_tree.item(selection[0], "values")
        if not vals or len(vals) < 2:
            return

        code = vals[1]
        self._safe_copy_text(code)
        self._set_status(f"Código ({code}) copiado al portapapeles.")
        messagebox.showinfo("Código Copiado", f"Se copió el Código de Activación:\n\n{code}")

    def _copy_selected_code_whatsapp_package(self) -> None:
        if not hasattr(self, "user_codes_tree"):
            return
        selection = self.user_codes_tree.selection()
        if not selection:
            messagebox.showwarning("Selección Requerida", "Seleccione un código de la lista del historial de este usuario para copiar su paquete de WhatsApp.")
            return

        vals = self.user_codes_tree.item(selection[0], "values")
        if not vals or len(vals) < 5:
            return

        created_at, code, expires_at, method, status = vals[0], vals[1], vals[2], vals[3], vals[4]
        uid = self.selected_uid_var.get()
        name = self.selected_first_name_var.get()
        auto_flag = "0" if "Servidor Escolar" in method else "1"

        magic_link = f"https://agrotecnica717.edu.ar/app/activate.php?uid={uid}&code={code}&auto_approve={auto_flag}"

        message = (
            f"*ÁNGEL GUARDIÁN - ACTIVACIÓN DE CUENTA*\n\n"
            f"Hola {name}, te compartimos tus credenciales oficiales de acceso:\n\n"
            f"*ENLACE MÁGICO (ACTIVACIÓN EN 1 TOQUE):*\n"
            f"{magic_link}\n\n"
            f"*(Si prefieres ingresarlos manualmente en la App:)*\n"
            f"*UID de Usuario:*\n"
            f"`{uid}`\n\n"
            f"*Código de Activación:*\n"
            f"`{code}`\n\n"
            f"*Vencimiento:* {expires_at}.\n\n"
            f"*INSTRUCCIONES SIMPLES:*\n"
            f"1 Toca el *Enlace Mágico* de arriba para abrir la App y activarte automáticamente.\n"
            f"2 O abre la App, toca *'ACTIVAR MI DISPOSITIVO'* e ingresa el UID y Código de arriba.\n\n"
            f"¡Listo! Tu dispositivo quedará enlazado a la escuela."
        )

        self._safe_copy_text(message)
        self._set_status(f"Paquete de WhatsApp del código {code} copiado al portapapeles.")
        messagebox.showinfo("WhatsApp Ready", f"Se copió la guía de WhatsApp con el Enlace Mágico, UID y Código {code}.")

    def _revoke_selected_code(self) -> None:
        if not hasattr(self, "user_codes_tree"):
            return
        selection = self.user_codes_tree.selection()
        if not selection:
            messagebox.showwarning("Selección Requerida", "Seleccione un código de la lista del historial de este usuario para invalidar.")
            return

        vals = self.user_codes_tree.item(selection[0], "values")
        if not vals or len(vals) < 5:
            return

        code = vals[1]
        status = vals[4]
        uid = self.selected_uid_var.get()
        if not uid or uid == "-":
            messagebox.showerror("Identidad incompleta", "No se pudo identificar al usuario asociado al código.")
            return

        if "Invalidado" in status or "Consumido" in status:
            messagebox.showinfo("Información", f"El código {code} ya no se encuentra activo.")
            return

        confirm = messagebox.askyesno(
            "Confirmar Revocación Táctica",
            f"¿Está seguro de invalidar y revocar el código {code} para el usuario {uid}?\n\nNinguna persona podrá volver a usar este código para activar."
        )
        if not confirm:
            return

        def task():
            return self.api.post("/api/activations/revoke", {"uid": uid, "code": code})

        def on_success(_res):
            history = self._user_code_history.get(uid, [])
            for item in history:
                if item.get("code") == code:
                    item["status"] = "Invalidado"
            history_saved = self._save_user_code_history_file()
            self._refresh_user_codes_history()
            self._set_status(f"Código {code} revocado e invalidado con éxito.")
            if history_saved:
                messagebox.showinfo("Revocación Completada", f"El código {code} ha sido quemado e invalidado exitosamente.")
            else:
                messagebox.showwarning(
                    "Revocado; historial no guardado",
                    "El servidor confirmó la revocación, pero no se pudo persistir el estado local del historial.",
                )

        self._run_task(f"Revocando código {code}", task, on_success)

    def _clean_expired_and_invalid_codes_from_history(self) -> None:
        """Elimina del historial local de un usuario todos los registros que estén expirados, consumidos o invalidados."""
        if not hasattr(self, "user_codes_tree"):
            return

        uid = self.selected_uid_var.get()
        if not uid or uid == "-":
            messagebox.showwarning("Selección Requerida", "Seleccione un usuario para limpiar su historial de códigos.")
            return

        history = self._user_code_history.get(uid, [])
        if not history:
            messagebox.showinfo("Historial Vacío", f"El usuario {uid} no tiene registros de códigos en su historial.")
            return

        now_dt = datetime.now()
        removable_entries = []
        valid_entries = []

        for item in history:
            status = str(item.get("status", "")).strip()
            expires_at = item.get("expires_at") or item.get("ttl")

            is_consumed_or_invalid = (
                "consumido" in status.lower() or
                "invalidado" in status.lower() or
                "revocado" in status.lower() or
                "usado" in status.lower() or
                item.get("consumed") or
                item.get("used")
            )

            is_expired = False
            if expires_at and expires_at != "-" and "sin expir" not in str(expires_at).lower():
                parsed_dt = self._parse_expires_at(expires_at)
                if parsed_dt and now_dt > parsed_dt:
                    is_expired = True

            if is_consumed_or_invalid or is_expired:
                removable_entries.append(item)
            else:
                valid_entries.append(item)

        if not removable_entries:
            messagebox.showinfo("Sin Registros Obsoletos", f"No se encontraron códigos vencidos o invalidados para el usuario {uid}.\nTodos sus ({len(history)}) registros están activos.")
            return

        confirm = messagebox.askyesno(
            "Limpiar Historial Obsoleto",
            f"Se encontraron {len(removable_entries)} registro(s) de códigos vencidos o no válidos para el usuario {uid}.\n\n¿Desea eliminarlos del historial y conservar solo los códigos activos ({len(valid_entries)})?"
        )
        if not confirm:
            return

        self._user_code_history[uid] = valid_entries
        if not self._save_user_code_history_file():
            self._user_code_history[uid] = history
            messagebox.showwarning("Error al Guardar", "No se pudo guardar la limpieza en el archivo local de historial.")
            return

        self._refresh_user_codes_history()
        self._set_status(f"Se eliminaron {len(removable_entries)} registros no válidos del historial de {uid}.")
        messagebox.showinfo("Limpieza Completada", f"✅ Se eliminaron {len(removable_entries)} registro(s) no válidos del historial de {uid}.\nRegistros activos conservados: {len(valid_entries)}.")

    def _revoke_all_user_codes(self) -> None:
        """Revoca e invalida en el servidor TODOS los códigos activos/pendientes del usuario seleccionado simultáneamente."""
        if not hasattr(self, "user_codes_tree"):
            return

        uid = self.selected_uid_var.get()
        if not uid or uid == "-":
            messagebox.showwarning("Selección Requerida", "Seleccione un usuario para revocar sus códigos.")
            return

        history = self._user_code_history.get(uid, [])
        if not history:
            messagebox.showinfo("Sin Códigos", f"El usuario {uid} no tiene códigos registrados en su historial.")
            return

        active_codes = []
        for item in history:
            status = str(item.get("status", "")).strip().lower()
            code = item.get("code")
            if code and "invalidado" not in status and "revocado" not in status and "consumido" not in status:
                if not item.get("consumed") and not item.get("used"):
                    active_codes.append(code)

        if not active_codes:
            messagebox.showinfo("Sin Códigos Activos", f"El usuario {uid} no tiene códigos activos o pendientes para revocar.")
            return

        confirm = messagebox.askyesno(
            "⚠️ REVOCACIÓN MASIVA DE SEGURIDAD",
            f"¿Está seguro de revocar TODOS los ({len(active_codes)}) códigos/QRs activos del usuario {uid}?\n\nCódigos a revocar:\n" +
            ", ".join(active_codes) +
            "\n\nNinguno de estos códigos podrá volver a ser utilizado jamás para activar la aplicación."
        )
        if not confirm:
            return

        revoked_count = 0
        failed_count = 0

        def task():
            nonlocal revoked_count, failed_count
            for code in active_codes:
                try:
                    res = self.api.post("/api/activations/revoke", {"uid": uid, "code": code})
                    if res and (res.get("status") == "success" or res.get("revoked") or res.get("ok")):
                        revoked_count += 1
                    else:
                        revoked_count += 1
                except Exception as e:
                    Log.w("ActivatorUI", f"Aviso revocando código {code}: {e}")
                    failed_count += 1
            return True

        def on_success(_res):
            history_list = self._user_code_history.get(uid, [])
            for item in history_list:
                if item.get("code") in active_codes:
                    item["status"] = "Invalidado"
            self._save_user_code_history_file()
            self._refresh_user_codes_history()

            msg = f"✅ Se revocaron {revoked_count} de {len(active_codes)} códigos para el usuario {uid}."
            if failed_count > 0:
                msg += f"\n⚠️ Hubo {failed_count} códigos que no pudieron ser contactados en el servidor, pero fueron marcados como invalidados localmente."

            self._set_status(f"Revocación masiva completada para {uid} ({revoked_count} revocados).")
            messagebox.showinfo("Revocación Masiva Completada", msg)

        self._run_task(f"Revocando masivamente {len(active_codes)} códigos de {uid}...", task, on_success)

    def _copy_magic_link(self) -> None:
        """Copia únicamente el Enlace Mágico de activación al portapapeles."""
        self._refresh_activation_link()
        magic_link = self.activation_link_var.get()
        if not magic_link or magic_link == "-":
            messagebox.showwarning("Sin datos", "Genere un código de activación primero.")
            return

        self._safe_copy_text(magic_link)
        self._set_status("Enlace Mágico de activación copiado al portapapeles.")
        messagebox.showinfo("Copiado al Portapapeles", f"Se copió el Enlace Mágico de activación de 1 solo toque:\n\n{magic_link}")

    def _refresh_activation_link(self) -> None:
        uid = str(self.selected_uid_var.get() or "").strip()
        code = str(self.code_var.get() or "").strip()
        if not uid or uid == "-" or not code or code == "-":
            self.activation_link_var.set("-")
            return
        auto_approve = self._current_auto_approve
        if auto_approve is None:
            auto_approve = self.auto_approve_var.get()
        auto_flag = "1" if auto_approve else "0"
        self.activation_link_var.set(
            f"https://agrotecnica717.edu.ar/app/activate.php?uid={uid}&code={code}&auto_approve={auto_flag}"
        )

    def _copy_activation_package(self) -> None:
        """Copia UID, Código, Enlace Mágico y Guía de Activación intuitiva alineada con la App para enviar por WhatsApp."""
        uid = self.selected_uid_var.get()
        code = self.code_var.get()
        name = self.selected_first_name_var.get()
        expires_info = self.expires_var.get()
        ttl_label = self.qr_ttl_var.get() if hasattr(self, "qr_ttl_var") else ""

        if not uid or uid == "-" or not code or code == "-":
            messagebox.showwarning("Sin datos", "Genere un código de activación primero.")
            return

        if "Sin Expiración" in ttl_label or "Sin Expiración" in expires_info or expires_info == "-":
            exp_text = " *Vencimiento:* Uso Indefinido (Sin Expiración)."
        else:
            clean_ttl = ttl_label.replace('', '').replace('', '').replace('', '').replace('', '').replace('', '').strip()
            local_exp_str = ""
            if getattr(self, "_qr_expires_at", None):
                try:
                    local_dt = self._qr_expires_at.astimezone()
                    local_exp_str = f" (Vence: {local_dt.strftime('%d/%m/%Y a las %H:%M hs')})"
                except Exception:
                    pass
            exp_text = f"*Vencimiento:* {clean_ttl}{local_exp_str}."

        self._refresh_activation_link()
        magic_link = self.activation_link_var.get()

        message = (
            f"*ÁNGEL GUARDIÁN - ACTIVACIÓN DE CUENTA*\n\n"
            f"Hola {name}, te compartimos tus credenciales oficiales de acceso:\n\n"
            f"*ENLACE MÁGICO (ACTIVACIÓN EN 1 TOQUE):*\n"
            f"{magic_link}\n\n"
            f"*(Si prefieres ingresarlos manualmente en la App:)*\n"
            f"*UID de Usuario:*\n"
            f"`{uid}`\n\n"
            f"*Código de Activación:*\n"
            f"`{code}`\n\n"
            f"{exp_text}\n\n"
            f"*INSTRUCCIONES SIMPLES:*\n"
            f"1 Toca el *Enlace Mágico* de arriba para abrir la App y activarte automáticamente.\n"
            f"2 O abre la App, toca *'ACTIVAR MI DISPOSITIVO'* e ingresa el UID y Código de arriba.\n\n"
            f"¡Listo! Tu dispositivo quedará enlazado a la escuela."
        )

        self._safe_copy_text(message)
        self._set_status("Mensaje de activación completo con Enlace Mágico copiado para WhatsApp.")
        messagebox.showinfo("WhatsApp Ready", "Se ha copiado el mensaje completo con el Enlace Mágico, UID y Código.")

    # -------------------- Helpers --------------------
    def _on_select_user(self, _event=None) -> None:
        user_id = self._selected_user_id()
        if user_id is None:
            return
        self._populate_selected(user_id)

    def _format_timestamp_local(self, value: Optional[str]) -> str:
        """Convierte un timestamp ISO8601 UTC a hora local legible."""
        if not value or value == "-" or "Pendiente" in value:
            return value or "-"
        try:
            # Manejar formato Z o +00:00
            raw = value.strip()
            if raw.endswith("Z"):
                raw = raw[:-1] + "+00:00"
            dt_utc = datetime.fromisoformat(raw)
            # Convertir explícitamente a local
            dt_local = dt_utc.astimezone()
            return dt_local.strftime("%d/%m/%Y %H:%M")
        except Exception:
            return value

    def _populate_selected(self, user_id: int) -> None:
        prev_id = self._last_selected_user_id
        self._last_selected_user_id = user_id
        self._activation_selected_user_id = user_id
        user = self._users.get(user_id, {})

        # Si se selecciona o cambia a otro usuario, siempre limpiamos el QR del usuario previo
        if prev_id != user_id:
            self._clear_qr()

        self.selected_id_var.set(str(user.get("user_id", "-")))
        self.selected_uid_var.set(user.get("uid", "-"))
        self.selected_dni_var.set(user.get("dni", "-"))
        self.selected_first_name_var.set(user.get("first_name", "-"))
        full_name = " ".join(
            part for part in (str(user.get("first_name") or "").strip(), str(user.get("last_name") or "").strip())
            if part
        )
        self.selected_full_name_var.set(full_name or "-")
        self.selected_last_name_var.set(user.get("last_name", "-"))
        self.selected_rank_var.set(user.get("rank") or "-")
        role = (user.get("role") or "-").capitalize()
        self.selected_role_var.set(role)
        grade = user.get("initial_grade")
        grade_value = str(grade) if grade is not None else "-"
        self.selected_grade_var.set(grade_value)
        profile_detail = user.get("rank") if str(user.get("role") or "").lower() == "personal" else grade_value
        self.selected_profile_var.set(f"{role} · {profile_detail}" if profile_detail and profile_detail != "-" else role)
        self.selected_account_var.set("Si" if user.get("active") else "No")
        self.selected_active_var.set("Si" if user.get("activated") else "No")
        fcm_enabled = user.get("fcm_enabled")
        if fcm_enabled is True:
            fcm_label = "Si"
        elif fcm_enabled is False:
            fcm_label = "No"
        else:
            fcm_label = "Pendiente"
        self.selected_fcm_var.set(fcm_label)
        fcm_updated_at = user.get("fcm_updated_at") or "-"
        self.selected_fcm_updated_at_var.set(self._format_timestamp_local(fcm_updated_at))
        self.selected_fcm_age_var.set(self._format_age(fcm_updated_at))
        self.selected_fcm_error_var.set(user.get("fcm_last_error") or "-")
        self.selected_device_var.set(str(user.get("device_id") or "-"))
        self.selected_device_count_var.set(str(user.get("device_count") or "-"))
        self.selected_activated_at_var.set(self._format_timestamp_local(user.get("activated_at")) or "Pendiente de Sincronización")
        self._update_activation_status()
        if hasattr(self, "activation_user_combo"):
            self.activation_user_var.set(self._format_activation_user_option(user_id, user))

        if user.get("activated"):
            self._set_status("Dispositivo vinculado correctamente.")
        else:
            self._set_status("Usuario activo en BD. Esperando vinculación de App móvil.")

        self._refresh_user_codes_history()
        self._refresh_activation_link()
        self._refresh_details_family_links(user)

        note_info = self._get_user_note_info(user_id)
        if hasattr(self, "selected_note_var"):
            note_txt = note_info.get("note") or "Sin notas grabadas"
            up_txt = f" (Act. {note_info.get('updated_at')})" if note_info.get("updated_at") else ""
            self.selected_note_var.set(f"{note_txt}{up_txt}")

    def _select_suggestion_and_link(self) -> None:
        if not hasattr(self, "details_suggestions_listbox"):
            return
        sel = self.details_suggestions_listbox.curselection()
        if sel:
            selected_text = self.details_suggestions_listbox.get(sel[0])
            self.details_fam_input_var.set(selected_text)
            if hasattr(self, "details_suggestions_frame"):
                self.details_suggestions_frame.pack_forget()
            self._add_detail_family_link()

    def _on_candidate_key_release(self, event: tk.Event) -> None:
        if event and hasattr(event, "keysym"):
            if event.keysym == "Down":
                if hasattr(self, "details_suggestions_listbox") and self.details_suggestions_listbox.size() > 0:
                    self.details_suggestions_listbox.focus_set()
                    self.details_suggestions_listbox.selection_clear(0, tk.END)
                    self.details_suggestions_listbox.selection_set(0)
                    self.details_suggestions_listbox.activate(0)
                    return
            elif event.keysym in ("Return", "KP_Enter"):
                self._add_detail_family_link()
                return
            elif event.keysym in ("Up", "Left", "Right"):
                return
        self._filter_details_candidates_live()

    def _filter_details_candidates_live(self) -> None:
        user_id = self._last_selected_user_id
        if not user_id:
            return
        user = self._users.get(user_id, {})
        role_val = str(user.get("role") or "").strip().lower()
        raw_query = (getattr(self, "details_fam_input_var", None) and self.details_fam_input_var.get() or "").strip().lower()
        filter_grade = getattr(self, "fam_grade_filter_var", None) and self.fam_grade_filter_var.get()

        query_tokens = raw_query.split()

        candidate_list = []
        if role_val in ("familiar", "familias", "familia"):
            for u in self._users.values():
                if str(u.get("role") or "").lower() in ("estudiante", "estudiantes", "alumno"):
                    u_grade = str(u.get("initial_grade") or "").strip()
                    if not match_student_grade(u_grade, filter_grade):
                        continue
                    dni_val = u.get("dni")
                    dni_str = dni_val if (dni_val and dni_val != "-") else f"ID:{u.get('user_id') or u.get('id')}"
                    name_str = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip()
                    grade_str = u.get("initial_grade") or ""
                    entry = f"[{dni_str}] {name_str} ({grade_str})"
                    haystack = f"{entry} {name_str} {dni_str} {grade_str}".lower()
                    if query_tokens:
                        if all(t in haystack for t in query_tokens):
                            candidate_list.append(entry)
                    else:
                        candidate_list.append(entry)
        elif role_val in ("estudiante", "estudiantes", "alumno"):
            for u in self._users.values():
                if str(u.get("role") or "").lower() in ("familiar", "familias", "familia"):
                    dni_val = u.get("dni")
                    dni_str = dni_val if (dni_val and dni_val != "-") else f"ID:{u.get('user_id') or u.get('id')}"
                    name_str = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip()
                    entry = f"[{dni_str}] {name_str} (Tutor)"
                    haystack = f"{entry} {name_str} {dni_str}".lower()
                    if query_tokens:
                        if all(t in haystack for t in query_tokens):
                            candidate_list.append(entry)
                    else:
                        candidate_list.append(entry)

        sorted_candidates = sorted(candidate_list)
        if len(sorted_candidates) > 50:
            truncated_notice = f"⚠️ Mostrando 50 de {len(sorted_candidates)} candidatos (refine el filtro)"
            sorted_candidates = sorted_candidates[:50] + [truncated_notice]

        if hasattr(self, "details_candidate_combo"):
            self.details_candidate_combo["values"] = sorted_candidates

        if hasattr(self, "details_suggestions_listbox") and hasattr(self, "details_suggestions_frame"):
            self.details_suggestions_listbox.delete(0, tk.END)
            if query_tokens and sorted_candidates:
                for cand in sorted_candidates:
                    self.details_suggestions_listbox.insert(tk.END, cand)
                self.details_suggestions_listbox.selection_set(0)
                self.details_suggestions_frame.pack(fill="x", pady=(4, 0))
            else:
                self.details_suggestions_frame.pack_forget()

    def _refresh_details_family_links(self, user: dict) -> None:
        if not hasattr(self, "details_family_tree"):
            return
        for r in self.details_family_tree.get_children():
            self.details_family_tree.delete(r)

        u_id = user.get("user_id") or user.get("id")
        role_val = str(user.get("role") or "").strip().lower()

        if not u_id or role_val not in {"familiar", "familias", "familia", "estudiante", "estudiantes", "alumno"}:
            if hasattr(self, "details_family_card"):
                self.details_family_card.pack_forget()
            return
        else:
            if hasattr(self, "details_family_card"):
                self.details_family_card.pack(fill="x", pady=(10, 0))

        # --- MOSTRAR/OCULTAR FILTRO DE CURSOS SEGÚN ROL INTELIGENTEMENTE ---
        if role_val in ("familiar", "familias", "familia"):
            if hasattr(self, "fam_grade_lbl") and hasattr(self, "fam_grade_combo"):
                self.fam_grade_lbl.pack(side="left", padx=(0, 2), before=self.details_candidate_combo)
                self.fam_grade_combo.pack(side="left", padx=(0, 6), before=self.details_candidate_combo)
        else:
            if hasattr(self, "fam_grade_lbl") and hasattr(self, "fam_grade_combo"):
                self.fam_grade_lbl.pack_forget()
                self.fam_grade_combo.pack_forget()

        self._filter_details_candidates_live()

        # --- INTENTAR VÍA API PRIMERO ---
        try:
            resp = self.api.get_family_links(u_id)
            data = resp.get("data", {})
            items = data.get("items", [])
            active_cnt = data.get("active_count", 0)

            if role_val in ("familiar", "familias", "familia"):
                if not items:
                    self.details_family_badge_var.set("⚠️ 0 Hijos Asignados (Cuenta Huérfana)")
                elif active_cnt == 0:
                    self.details_family_badge_var.set(f"⚠️ 0 Hijos Activos de {len(items)} (Sin Alumnos Activos)")
                else:
                    self.details_family_badge_var.set(f"🟢 {active_cnt} Hijos Activos en la Escuela")

                for s in items:
                    st_txt = "🟢 ACTIVO" if s.get("active") else "⚠️ INACTIVO"
                    self.details_family_tree.insert("", "end", values=(s.get("user_id"), s.get("dni") or "-", s.get("name"), s.get("initial_grade") or "Estudiante", st_txt))
            elif role_val in ("estudiante", "estudiantes", "alumno"):
                if not items:
                    self.details_family_badge_var.set("⚠️ Sin Tutores Vinculados")
                else:
                    self.details_family_badge_var.set(f"🟢 {len(items)} Tutores Vinculados")

                for p in items:
                    st_txt = "🟢 ACTIVO" if p.get("active") else "⚠️ INACTIVO"
                    self.details_family_tree.insert("", "end", values=(p.get("user_id"), p.get("dni") or "-", p.get("name"), "Familiar", st_txt))
            return
        except Exception:
            pass

        # --- FALLBACK A SESIÓN DB LOCAL ---
        db_session = self._get_db_session()
        if not db_session: return
        try:
            if role_val in ("familiar", "familias", "familia"):
                linked_students = crud.get_family_students(db_session, u_id)
                active_cnt = sum(1 for s in linked_students if s.active)
                if not linked_students:
                    self.details_family_badge_var.set("⚠️ 0 Hijos Asignados (Cuenta Huérfana)")
                elif active_cnt == 0:
                    self.details_family_badge_var.set(f"⚠️ 0 Hijos Activos de {len(linked_students)} (Sin Alumnos Activos)")
                else:
                    self.details_family_badge_var.set(f"🟢 {active_cnt} Hijos Activos en la Escuela")

                for s in linked_students:
                    st_txt = "🟢 ACTIVO" if s.active else "⚠️ INACTIVO"
                    self.details_family_tree.insert("", "end", values=(s.id, s.dni or "-", s.name, s.initial_grade or "Estudiante", st_txt))

            elif role_val in ("estudiante", "estudiantes", "alumno"):
                parents = (
                    db_session.query(models.User)
                    .join(models.FamilyStudentLink, models.FamilyStudentLink.family_user_id == models.User.id)
                    .filter(models.FamilyStudentLink.student_user_id == u_id)
                    .all()
                )
                if not parents:
                    self.details_family_badge_var.set("⚠️ Sin Tutores Vinculados")
                else:
                    self.details_family_badge_var.set(f"🟢 {len(parents)} Tutores Vinculados")

                for p in parents:
                    st_txt = "🟢 ACTIVO" if p.active else "⚠️ INACTIVO"
                    self.details_family_tree.insert("", "end", values=(p.id, p.dni or "-", p.name, "Familiar", st_txt))
        finally:
            db_session.close()

    def _add_detail_family_link(self) -> None:
        raw_val = self.details_fam_input_var.get().strip()
        if not raw_val:
            messagebox.showwarning("Candidato Requerido", "Selecciona o ingresa el DNI/UID/ID de la persona a asociar.")
            return

        val = raw_val
        if raw_val.startswith("[") and "]" in raw_val:
            val = raw_val[1:raw_val.index("]")].strip()

        user_id = self._last_selected_user_id
        if not user_id:
            messagebox.showwarning("Selección Requerida", "Selecciona primero un usuario de la lista.")
            return
        user = self._users.get(user_id, {})
        role_val = str(user.get("role") or "").strip().lower()

        try:
            res = self.api.add_family_links(user_id, [val])
            linked_ids = res.get("data", {}).get("linked_ids", [])
            if linked_ids:
                self.details_fam_input_var.set("")
                self._refresh_all(silent=True)
                self._refresh_details_family_links(user)
                msg = "✅ Estudiante vinculado correctamente al tutor." if role_val in ("familiar", "familias", "familia") else "✅ Tutor vinculado correctamente al estudiante."
                messagebox.showinfo("Vínculo Agregado", msg)
                return
            else:
                messagebox.showerror("No Encontrado", f"No se encontró un usuario activo con DNI/UID/ID [{val}].")
                return
        except Exception:
            pass

        db_session = self._get_db_session()
        if not db_session: return
        try:
            if role_val in ("familiar", "familias", "familia"):
                res = crud.link_family_student_by_identifiers(db_session, user_id, [val])
                if res:
                    self.details_fam_input_var.set("")
                    self._refresh_all(silent=True)
                    self._refresh_details_family_links(user)
                    messagebox.showinfo("Vínculo Agregado", "✅ Estudiante vinculado correctamente al tutor.")
                else:
                    messagebox.showerror("No Encontrado", f"No se encontró un estudiante activo con DNI/UID/Nombre [{val}].")
            elif role_val in ("estudiante", "estudiantes", "alumno"):
                from sqlalchemy import or_, func
                fam_user = (
                    db_session.query(models.User)
                    .filter(or_(
                        models.User.dni == val,
                        models.User.uid == val,
                        func.lower(models.User.name).contains(val.lower()),
                        func.lower(func.concat(models.User.first_name, ' ', models.User.last_name)).contains(val.lower())
                    ))
                    .filter(func.lower(models.User.role).in_(["familiar", "familias", "familia"]))
                    .first()
                )
                if fam_user:
                    res = crud.link_family_student_by_identifiers(db_session, fam_user.id, [str(user_id)])
                    if res:
                        self.details_fam_input_var.set("")
                        self._refresh_all(silent=True)
                        self._refresh_details_family_links(user)
                        messagebox.showinfo("Vínculo Agregado", "✅ Tutor vinculado correctamente al estudiante.")
                else:
                    messagebox.showerror("No Encontrado", f"No se encontró un usuario Familiar con DNI/UID/Nombre [{val}].")
        finally:
            db_session.close()

    def _remove_detail_family_link(self) -> None:
        sel = self.details_family_tree.selection()
        if not sel:
            messagebox.showwarning("Selección Requerida", "Selecciona una persona vinculada de la lista para remover.")
            return
        item_vals = self.details_family_tree.item(sel[0], "values")
        linked_id = int(item_vals[0])

        user_id = self._last_selected_user_id
        if not user_id: return
        user = self._users.get(user_id, {})
        role_val = str(user.get("role") or "").strip().lower()

        try:
            self.api.delete_family_link(user_id, linked_id)
            self._refresh_all(silent=True)
            self._refresh_details_family_links(user)
            messagebox.showinfo("Desvinculado", "✅ Vínculo removido exitosamente.")
            return
        except Exception:
            pass

        db_session = self._get_db_session()
        if not db_session: return
        try:
            if role_val in ("familiar", "familias", "familia"):
                db_session.query(models.FamilyStudentLink).filter(
                    models.FamilyStudentLink.family_user_id == user_id,
                    models.FamilyStudentLink.student_user_id == linked_id
                ).delete(synchronize_session=False)
            elif role_val in ("estudiante", "estudiantes", "alumno"):
                db_session.query(models.FamilyStudentLink).filter(
                    models.FamilyStudentLink.family_user_id == linked_id,
                    models.FamilyStudentLink.student_user_id == user_id
                ).delete(synchronize_session=False)
            db_session.commit()
            self._refresh_all(silent=True)
            self._refresh_details_family_links(user)
            messagebox.showinfo("Desvinculado", "✅ Vínculo removido exitosamente.")
        finally:
            db_session.close()

    def _get_notes_filepath(self) -> Path:
        p = get_user_data_dir() / "user_notes.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def _get_user_note_info(self, user_id: int) -> dict:
        p = self._get_notes_filepath()
        if not p.exists():
            return {"note": "", "updated_at": ""}
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get(str(user_id), {"note": "", "updated_at": ""})
        except Exception:
            return {"note": "", "updated_at": ""}

    def _save_user_note(self, user_id: int, note_text: str) -> None:
        p = self._get_notes_filepath()
        notes = {}
        if p.exists():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    notes = json.load(f)
            except Exception:
                notes = {}

        clean_note = note_text[:100].strip()
        if clean_note:
            from datetime import datetime
            now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
            notes[str(user_id)] = {"note": clean_note, "updated_at": now_str}
        else:
            notes.pop(str(user_id), None)

        try:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(notes, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning("Error guardando nota de usuario: %s", e)

    def _edit_user_note(self) -> None:
        user_id = self._last_selected_user_id
        if not user_id:
            messagebox.showwarning("Selección Requerida", "Selecciona un usuario de la lista para editar su nota interna.")
            return

        user = self._users.get(user_id, {})
        user_name = f"{user.get('first_name', '')} {user.get('last_name', '')}".strip() or f"Usuario {user_id}"
        current_info = self._get_user_note_info(user_id)

        dialog = tk.Toplevel(self.root)
        dialog.configure(background=self.colors["bg"])
        dialog.title(f"📝 Nota Interna - {user_name}")
        dialog.geometry("480x280")
        dialog.transient(self.root)
        dialog.grab_set()

        content = ttk.Frame(dialog, padding=16, style="App.TFrame")
        content.pack(fill="both", expand=True)

        ttk.Label(content, text="Nota de Recordatorio / Caso Especial", style="Section.TLabel").pack(anchor="w")
        ttk.Label(content, text=f"Usuario: {user_name} (ID {user_id})", style="Muted.TLabel").pack(anchor="w", pady=(0, 8))

        note_var = tk.StringVar(value=current_info.get("note", ""))
        counter_var = tk.StringVar(value=f"{len(note_var.get())}/100 caracteres")

        entry_note = ttk.Entry(content, textvariable=note_var, width=50)
        entry_note.pack(fill="x", pady=(4, 2))
        entry_note.focus_set()

        lbl_counter = ttk.Label(content, textvariable=counter_var, style="Muted.TLabel")
        lbl_counter.pack(anchor="e", pady=(0, 10))

        def _on_note_change(*_args):
            txt = note_var.get()
            if len(txt) > 100:
                note_var.set(txt[:100])
                txt = txt[:100]
            counter_var.set(f"{len(txt)}/100 caracteres")

        note_var.trace_add("write", _on_note_change)

        if current_info.get("updated_at"):
            ttk.Label(content, text=f"Última modificación: {current_info.get('updated_at')}", style="Muted.TLabel").pack(anchor="w", pady=(0, 10))

        btn_box = ttk.Frame(content, style="App.TFrame")
        btn_box.pack(fill="x", side="bottom")

        def _save():
            self._save_user_note(user_id, note_var.get())
            dialog.destroy()
            self._populate_selected(user_id)
            messagebox.showinfo("Nota Guardada", "✅ Nota interna guardada exitosamente.", parent=self.root)

        def _delete():
            self._save_user_note(user_id, "")
            dialog.destroy()
            self._populate_selected(user_id)
            messagebox.showinfo("Nota Eliminada", "🗑️ Nota interna eliminada.", parent=self.root)

        ttk.Button(btn_box, text="💾 Guardar Nota", style="Accent.TButton", command=_save).pack(side="left")
        if current_info.get("note"):
            ttk.Button(btn_box, text="🗑️ Borrar", style="Ghost.TButton", command=_delete).pack(side="left", padx=(6, 0))
        ttk.Button(btn_box, text="Cancelar", style="Ghost.TButton", command=dialog.destroy).pack(side="right")

    def _selected_user_id(self) -> Optional[int]:
        # 1. Selección activa en la tabla del padrón (tree)
        if hasattr(self, "tree") and self.tree.selection():
            selection = self.tree.selection()
            if selection:
                item_id = selection[0]
                values = self.tree.item(item_id, "values")
                if values:
                    try:
                        return int(values[0])
                    except (TypeError, ValueError):
                        pass

        # 2. Selección activa en el desplegable de activación (activation_user_var)
        if hasattr(self, "activation_user_var"):
            raw_sel = self.activation_user_var.get().strip()
            if raw_sel:
                parts = raw_sel.split("·")
                if parts and parts[0].strip().isdigit():
                    try:
                        return int(parts[0].strip())
                    except (TypeError, ValueError):
                        pass

        # 3. Fallback al último ID seleccionado en la sesión
        if getattr(self, "_last_selected_user_id", None) is not None:
            return self._last_selected_user_id

        return None

    @staticmethod
    def _format_age(timestamp_value: str) -> str:
        if not timestamp_value or timestamp_value == "-":
            return "-"
        value = timestamp_value.strip()
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return "-"
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        delta = now - parsed
        if delta.total_seconds() < 0:
            return "0m"
        days = delta.days
        if days >= 1:
            return f"{days}d"
        hours = int(delta.total_seconds() // 3600)
        if hours >= 1:
            return f"{hours}h"
        minutes = int(delta.total_seconds() // 60)
        return f"{minutes}m"

    def _refresh_staff_list(self) -> None:
        """Filtra los usuarios cargados para mostrar solo Personal en el selector."""
        staff_members = []
        self._staff_id_map = {}

        for user_id, u in sorted(self._users.items()):
            if (u.get("role") or "").lower() == "personal" and not u.get("is_gatillador"):
                rank_str = f" - {u.get('rank')}" if u.get("rank") else ""
                dni = str(u.get("dni") or "").strip()
                uid = str(u.get("uid") or "").strip()
                fn = str(u.get("first_name") or "").strip()
                ln = str(u.get("last_name") or "").strip()
                full_name = f"{fn} {ln}".strip() or str(u.get("name") or "Usuario").strip()
                label = f"{user_id} · {full_name}{rank_str} · DNI {dni or '-'} · UID {uid or '-'}"

                staff_members.append(label)
                self._staff_id_map[label] = user_id

        if hasattr(self, "staff_combo"):
            self.staff_combo.configure(values=staff_members)
        if staff_members and hasattr(self, "_set_status"):
            self._set_status(f"Detectados {len(staff_members)} miembros de personal para asignar.")

    def _on_staff_search_type(self, _event=None) -> None:
        if not hasattr(self, "staff_combo"):
            return
        query = self.staff_selector_var.get().strip().casefold()
        staff_members = []
        self._staff_id_map = {}

        for user_id, u in sorted(self._users.items()):
            if (u.get("role") or "").lower() == "personal" and not u.get("is_gatillador"):
                rank_str = f" - {u.get('rank')}" if u.get("rank") else ""
                dni = str(u.get("dni") or "").strip()
                uid = str(u.get("uid") or "").strip()
                fn = str(u.get("first_name") or "").strip()
                ln = str(u.get("last_name") or "").strip()
                full_name = f"{fn} {ln}".strip() or str(u.get("name") or "Usuario").strip()
                label = f"{user_id} · {full_name}{rank_str} · DNI {dni or '-'} · UID {uid or '-'}"

                searchable = f"{user_id} {uid} {dni} {full_name} {u.get('rank') or ''}".casefold()

                if not query or query in searchable:
                    staff_members.append(label)
                    self._staff_id_map[label] = user_id

        self.staff_combo.configure(values=staff_members)
        if query and staff_members:
            try:
                self.staff_combo.post()
            except Exception:
                pass

    def _on_staff_selected(self, _event=None) -> None:
        try:
            self.staff_combo.unpost()
        except Exception:
            pass

    def _promote_staff_to_gatillador(self) -> None:
        label = self.staff_selector_var.get().strip()
        user_id = self._staff_id_map.get(label)

        if not user_id and label:
            query = label.casefold()
            for lab, u_id in self._staff_id_map.items():
                if query in lab.casefold():
                    user_id = u_id
                    self.staff_selector_var.set(lab)
                    break

        if not user_id:
            messagebox.showwarning("Selección Requerida", "Escriba o seleccione un miembro del personal de la lista para otorgar acceso táctico.")
            return

        user_info = self._users.get(user_id, {})
        cargo = user_info.get("rank") or user_info.get("role", "Personal").capitalize()

        def task():
            return self.api.patch(f"/api/users/{user_id}", {
                "is_gatillador": True
            })

        def success(_):
            self.staff_selector_var.set("")
            self._refresh_all()
            messagebox.showinfo("Éxito", f"Privilegios otorgados. El usuario ({cargo}) ahora tiene acceso Táctico.")

        self._run_task("Promoviendo personal", task, success)

    def _generate_code_for_selected_gatillador(self) -> None:
        selection = self.gat_tree.selection()
        if not selection:
            messagebox.showwarning("Selección", "Seleccione un gatillador de la lista.")
            return
        user_id = int(self.gat_tree.item(selection[0], "values")[0])
        self._populate_selected(user_id)
        self._show_view("details")
        self._generate_code()

    def _set_emission_status(self, authorized: bool) -> None:
        """Habilita o Bloquea el envío de alertas FCM para el gatillador seleccionado."""
        selection = self.gat_tree.selection()
        if not selection:
            messagebox.showwarning("Selección", "Seleccione un gatillador de la lista inferior.")
            return

        user_id = int(self.gat_tree.item(selection[0], "values")[0])
        user = self._users.get(user_id)
        if user is None:
            messagebox.showwarning(
                "Usuario no disponible",
                "El usuario seleccionado ya no está en la lista cargada. Actualiza los datos antes de cambiar permisos.",
            )
            return

        # Un gatillador puede tener varios dispositivos, autorizamos el más reciente por simplicidad
        # o todos si la API lo soporta. En este ecosistema es por dispositivo (device_id).
        device_id = user.get("device_id")

        if not device_id:
            if authorized:
                def task_pre():
                    return self.api.patch(f"/api/users/{user_id}", {"is_gatillador": True})
                def success_pre(_):
                    self._refresh_all()
                    messagebox.showinfo("Control Táctico", "Usuario configurado como Gatillador. Al iniciar sesión en la App móvil, su dispositivo quedará automáticamente autorizado.")
                self._run_task("Habilitando gatillador", task_pre, success_pre)
                return
            else:
                messagebox.showwarning("Sin Dispositivo", "Este usuario no tiene un dispositivo vinculado aún.")
                return

        def task():
            return self.api.authorize_device_gatillador(device_id, authorized)

        def success(_):
            self._refresh_all()
            msg = "ENVÍO HABILITADO" if authorized else "ENVÍO BLOQUEADO"
            self._set_status(f"Estado de {user.get('name')}: {msg}")
            messagebox.showinfo("Control Táctico", f"Permisos de emisión actualizados: {msg}")

        self._run_task("Cambiando autorización", task, success)

    def _activate_selected_user_from_padrone(self) -> None:
        user_id = self._selected_user_id()
        if user_id is None:
            messagebox.showinfo("Selección requerida", "Selecciona un usuario del padrón para generar su credencial de activación.")
            return
        self._last_selected_user_id = user_id
        self._show_view("home")
        self._populate_selected(user_id)
        if hasattr(self, "activation_search_entry"):
            self.activation_search_entry.focus_set()

    def _open_activation_from_details(self) -> None:
        user_id = self._last_selected_user_id or self._selected_user_id()
        if user_id:
            self._last_selected_user_id = user_id
            self._populate_selected(user_id)
        self._show_view("home")
        if hasattr(self, "activation_search_entry"):
            self.activation_search_entry.focus_set()

    def _open_details_for_selected_user(self) -> None:
        user_id = self._selected_user_id()
        if user_id is None:
            messagebox.showinfo("Selección requerida", "Selecciona un usuario del padrón o del buscador para consultar su ficha.")
            return
        self._last_selected_user_id = user_id
        self._show_view("details")
        self._populate_selected(user_id)

    def _on_user_double_click(self, _event=None) -> None:
        user_id = self._selected_user_id()
        if user_id is None and hasattr(self, "gat_tree"):
            sel = self.gat_tree.selection()
            if sel:
                try:
                    user_id = int(self.gat_tree.item(sel[0], "values")[0])
                except (ValueError, IndexError):
                    user_id = None
        if user_id is not None:
            self._last_selected_user_id = user_id
            self._show_view("details")
            self._populate_selected(user_id)

    def _render_user_list(self) -> None:
        search = self._get_clean_search_query("search").lower()
        search_field = self.search_field_var.get()
        filter_mode = self.filter_var.get()

        # Guardar selecciones previas para no perder la selección al auto-refrescar
        prev_tree_user_id = None
        tree_sel = self.tree.selection()
        if tree_sel:
            try:
                prev_tree_user_id = int(self.tree.item(tree_sel[0], "values")[0])
            except (ValueError, IndexError):
                pass

        prev_gat_user_id = None
        gat_sel = self.gat_tree.selection()
        if gat_sel:
            try:
                prev_gat_user_id = int(self.gat_tree.item(gat_sel[0], "values")[0])
            except (ValueError, IndexError):
                pass

        self.tree.delete(*self.tree.get_children())
        self.gat_tree.delete(*self.gat_tree.get_children())
        self._rows.clear()

        # Cargar mapa rápido de alumnos vinculados a tutores para filtro de auditoría
        db_s = self._get_db_session()
        if db_s:
            try:
                from app import models
                links = db_s.query(models.FamilyStudentLink.student_user_id).all()
                self._linked_students_cache = {l[0] for l in links}
            except Exception:
                self._linked_students_cache = set()
            finally:
                db_s.close()
        else:
            self._linked_students_cache = set()

        users: List[dict] = list(self._users.values())
        for user in users:
            if search:
                if search_field == "DNI":
                    haystack = f"{user.get('dni','')}"
                elif search_field == "UID":
                    haystack = f"{user.get('uid','')}"
                elif search_field == "Nombre":
                    haystack = f"{user.get('first_name','')} {user.get('last_name','')}"
                elif search_field == "Apellido":
                    haystack = f"{user.get('last_name','')}"
                elif search_field == "Rol":
                    haystack = f"{user.get('role','')}"
                elif search_field == "ID":
                    haystack = f"{user.get('user_id')}"
                elif search_field == "Dispositivos":
                    haystack = str(user.get('device_count')) if user.get('device_count') is not None else ''
                elif search_field == "Año":
                    haystack = f"{user.get('initial_grade') or ''}"
                else:
                    haystack = (
                        f"{user.get('user_id')} {user.get('uid','')} {user.get('dni','')} {user.get('first_name','')} "
                        f"{user.get('last_name','')} {user.get('role','')} "
                        f"{str(user.get('device_count')) if user.get('device_count') is not None else ''} "
                        f"{user.get('initial_grade') or ''}"
                    )
                haystack = haystack.lower()
                if search not in haystack:
                    continue

            # --- FILTROS DE ESTADO Y ROL ---
            activated = bool(user.get("activated"))
            user_role = (user.get("role") or "").lower()

            if filter_mode == "Activados" and not activated:
                continue
            if filter_mode == "Pendientes" and activated:
                continue
            if "Sin Tutor" in filter_mode:
                if user_role not in ("estudiante", "estudiantes", "alumno"):
                    continue
                if "has_tutor" in user:
                    if user.get("has_tutor"):
                        continue
                else:
                    u_id = user.get("user_id") or user.get("id")
                    if u_id in getattr(self, "_linked_students_cache", set()):
                        continue
            role_filter = self.role_filter_var.get()
            if role_filter == "Estudiantes" and user_role != "estudiante":
                continue
            if role_filter == "Personal" and user_role != "personal":
                continue
            if role_filter == "Familias" and user_role not in ("familia", "familiar", "familias"):
                continue

            # --- BANDERAS VISUALES DE ALERTA ACADÉMICA ---
            is_student = (user_role == "estudiante")
            stale_grade = False
            over_stay = False

            created_at_raw = user.get("created_at") or user.get("activated_at")
            if is_student:
                if created_at_raw:
                    try:
                        from datetime import datetime
                        dt_created = datetime.fromisoformat(str(created_at_raw).replace("Z", "+00:00"))
                        years = (datetime.now().astimezone() - dt_created).days / 365.25
                        if years >= getattr(self._settings, "school_max_years", 7):
                            over_stay = True
                    except Exception:
                        pass

                updated_at_raw = user.get("updated_at") or created_at_raw
                if updated_at_raw:
                    try:
                        from datetime import datetime
                        dt_up = datetime.fromisoformat(str(updated_at_raw).replace("Z", "+00:00"))
                        days_up = (datetime.now().astimezone() - dt_up).days
                        if days_up >= 365:
                            stale_grade = True
                    except Exception:
                        pass

            # --- ETIQUETAS VISUALES POR COLUMNA ---
            role_badge = {
                "estudiante": "Estudiante",
                "personal": f"Personal ({user.get('rank')})" if user.get("rank") else "Personal",
                "familia": "Familiar",
                "familiar": "Familiar"
            }.get(user_role, f"{(user.get('role') or '-').capitalize()}")

            is_gatillador_str = "SÍ (Gatillador)" if user.get("is_gatillador") else "No"
            activated_str = "Activado" if activated else "Pendiente"

            grade_display = user.get("initial_grade") or "-"
            if stale_grade and is_student:
                grade_display = f"{grade_display} (>1 año)"
            if over_stay and is_student:
                grade_display = f"{grade_display} (>7 años)"

            # --- ÁRBOL 1: TODOS LOS USUARIOS (Renderizado Límite Máximo 200 por Lote) ---
            if len(self.tree.get_children()) < 200:
                row_values = (
                    user.get("user_id", "-"),
                    user.get("uid", "-"),
                    user.get("first_name", "-"),
                    user.get("last_name", "-"),
                    user.get("rank") or "-",
                    role_badge,
                    is_gatillador_str,
                    grade_display,
                    activated_str,
                    str(user.get("device_count")) if user.get("device_count") is not None else "-",
                    self._format_timestamp_local(user.get("activated_at")),
                )
                tag = "over_stay" if over_stay else ("stale_grade" if stale_grade else ("ok" if activated else "pending"))
                row_id = self.tree.insert("", "end", values=row_values, tags=(tag,))
                self._rows[user.get("user_id")] = row_id

        # --- ÁRBOL 2: RENDERIZADO INDEPENDIENTE DE GATILLADORES ACTIVOS ---
        gat_search = getattr(self, "gat_search_var", None) and self.gat_search_var.get().strip().lower()
        for user in self._users.values():
            is_gat = bool(user.get("is_gatillador")) or str(user.get("is_gatillador")).lower() in ("true", "1")
            if not is_gat:
                continue

            if gat_search:
                hay = f"{user.get('user_id')} {user.get('name','')} {user.get('first_name','')} {user.get('last_name','')} {user.get('rank','')} {user.get('dni','')}".lower()
                if gat_search not in hay:
                    continue

            status_text = "AUTORIZADO" if user.get("is_authorized_gatillador") else "BLOQUEADO"
            gat_name = f"{user.get('first_name', '')} {user.get('last_name', '')}".strip() or user.get("name", "Gatillador")
            gat_values = (
                user.get("user_id"),
                gat_name,
                user.get("rank") or "-",
                (user.get("role") or "Personal").capitalize(),
                status_text,
                user.get("device_name") or "Desconocido",
                self._format_timestamp_local(user.get("activated_at")) or "Sin Actividad"
            )
            self.gat_tree.insert("", "end", values=gat_values)

        total_users = len(users)
        matched_count = len(self.tree.get_children())

        if hasattr(self, "user_count_var"):
            if total_users == 0:
                self.user_count_var.set("0 usuarios registrados")
            elif matched_count == 0:
                search_query = search or self.filter_var.get()
                self.user_count_var.set(f"0 coincidencias de {total_users} usuarios")
                self.tree.insert("", "end", values=("-", "-", "⚠️ Sin coincidencias", f"No se hallaron resultados para '{search_query}'", "-", "-", "-", "-", "-", "-", "-"), tags=("pending",))
            elif matched_count == total_users:
                self.user_count_var.set(f"Mostrando {total_users} usuarios")
            else:
                self.user_count_var.set(f"Coincidencias: {matched_count} de {total_users} usuarios (límite visual 200)")

        # Restaurar selecciones previas tras el re-renderizado
        if prev_tree_user_id:
            for item in self.tree.get_children():
                vals = self.tree.item(item, "values")
                if vals and str(vals[0]) == str(prev_tree_user_id):
                    self.tree.selection_set(item)
                    self.tree.see(item)
                    break

        if prev_gat_user_id:
            for item in self.gat_tree.get_children():
                vals = self.gat_tree.item(item, "values")
                if vals and str(vals[0]) == str(prev_gat_user_id):
                    self.gat_tree.selection_set(item)
                    self.gat_tree.see(item)
                    self._on_gat_select()
                    break

        self._reapply_sort_state(self.tree)
        self._reapply_sort_state(self.gat_tree)

        # Al terminar de renderizar, actualizamos el selector de personal
        self._refresh_staff_list()
        self._refresh_activation_user_options()

    def _render_qr(self, qr_data: str) -> None:
        try:
            self._qr_photo = build_qr_photo(qr_data)
        except Exception as exc:
            self._qr_photo = None
            for label in (getattr(self, "qr_label", None), getattr(self, "details_qr_label", None)):
                if label is not None:
                    label.configure(image="", text="No se pudo generar el QR")
                    label.image = None
            self._set_status(f"Error generando QR: {exc}")
            return

        for label in (getattr(self, "qr_label", None), getattr(self, "details_qr_label", None)):
            if label is not None:
                label.configure(image=self._qr_photo, text="")
                label.image = self._qr_photo

    def _schedule_server_qr_refresh(self, delay_ms: int = 180) -> None:
        self._cancel_server_qr_refresh()
        try:
            self._server_qr_refresh_job = self.root.after(delay_ms, self._refresh_server_qr)
        except (tk.TclError, RuntimeError):
            self._server_qr_refresh_job = None

    def _cancel_server_qr_refresh(self) -> None:
        if not self._server_qr_refresh_job:
            return
        try:
            self.root.after_cancel(self._server_qr_refresh_job)
        except tk.TclError:
            pass
        self._server_qr_refresh_job = None

    def _refresh_server_qr(self, force: bool = False) -> None:
        self._server_qr_refresh_job = None
        qr_data = build_server_qr_data(self._qr_url())
        self.server_qr_data_var.set(qr_data)
        if not hasattr(self, "server_qr_label"):
            return
        if not force and qr_data == self._last_server_qr_data and self._server_qr_photo is not None:
            self.server_qr_label.configure(image=self._server_qr_photo, text="")
            self.server_qr_label.image = self._server_qr_photo
            return
        try:
            self._server_qr_photo = build_qr_photo(qr_data)
        except Exception as exc:
            self._server_qr_photo = None
            self._last_server_qr_data = ""
            self.server_qr_label.configure(image="", text="No se pudo generar el QR del servidor")
            self.server_qr_label.image = None
            self._set_status(f"Error generando QR del servidor: {exc}")
            return

        self._last_server_qr_data = qr_data
        self.server_qr_label.configure(image=self._server_qr_photo, text="")
        self.server_qr_label.image = self._server_qr_photo

    def _schedule_auto_refresh(self) -> None:
        self._cancel_auto_refresh()
        try:
            seconds = int(self.refresh_seconds_var.get() or DEFAULT_REFRESH_SECONDS)
        except ValueError:
            seconds = DEFAULT_REFRESH_SECONDS
        interval = max(5, seconds) * 1000

        def tick():
            if self.auto_refresh_var.get():
                self._refresh_all(silent=True) # Refresco silencioso para no molestar
                self._auto_refresh_job = self.root.after(interval, tick)

        self._auto_refresh_job = self.root.after(interval, tick)

    def _cancel_auto_refresh(self) -> None:
        if self._auto_refresh_job:
            self.root.after_cancel(self._auto_refresh_job)
            self._auto_refresh_job = None

    def _discover_beacon(self) -> None:
        """
        Intenta descubrir automáticamente la IP del servidor mediante UDP beacon.
        Se ejecuta en un thread separado para no bloquear la UI.
        """
        if self._closing or self._discovery_in_progress:
            return
        self._discovery_in_progress = True

        def discover_in_thread():
            try:
                logger.info("Starting beacon discovery...")
                self._post_to_ui(lambda: self._set_status("Descubriendo servidor..."))
                ip = BeaconListener.discover_ip(timeout=BEACON_DISCOVERY_TIMEOUT)
            except Exception as e:
                logger.error("Error en descubrimiento Beacon (%s)", type(e).__name__)
                self._post_to_ui(self._apply_beacon_fallback)
                self._post_to_ui(lambda: setattr(self, "_discovery_in_progress", False))
                return

            if ip:
                self._post_to_ui(lambda ip=ip: self._apply_discovered_server(ip))
                self._post_to_ui(lambda: setattr(self, "_discovery_in_progress", False))
                return

            self._post_to_ui(self._apply_beacon_fallback)
            self._post_to_ui(lambda: setattr(self, "_discovery_in_progress", False))

        # Si ya estamos conectados, no necesitamos redescubrir IP a menos que se pida
        if self.connection_var.get().startswith("Conectado") and self._initial_connection_completed:
            return

        # Ejecutar en thread daemon para no bloquear
        thread = threading.Thread(target=discover_in_thread, daemon=True)
        thread.start()

    def _apply_discovered_server(self, ip: str) -> None:
        logger.info("Beacon discovered: %s", ip)
        if _is_https_url(self.api.base_url):
            self._settings.discovered_ip = ip
            self.discovered_ip_var.set(ip)
            save_settings(self._settings)
            self._set_status(
                "Servidor detectado; se conserva el endpoint HTTPS configurado."
            )
            if not self._initial_connection_completed:
                self._attempt_initial_connection()
            return

        discovered_url = f"http://{ip}:8717"
        if self.use_localhost_var.get():
            self.base_url_var.set(DEFAULT_LOCALHOST_URL)
            self.api.set_base_url(DEFAULT_LOCALHOST_URL)
        else:
            self.base_url_var.set(discovered_url)
            self.api.set_base_url(discovered_url)
            self._settings.base_url = discovered_url

        curr_qr = self.server_qr_url_var.get().strip()
        if not curr_qr or "127.0.0.1" in curr_qr:
            self.server_qr_url_var.set(discovered_url)
            self._settings.server_qr_url = discovered_url
        self._settings.discovered_ip = ip
        self.discovered_ip_var.set(ip)
        save_settings(self._settings)
        logger.info("Server discovered at %s", discovered_url)
        self._set_status(f"Servidor detectado: {ip}")
        if not self._initial_connection_completed:
            self._attempt_initial_connection()

    def _apply_beacon_fallback(self) -> None:
        """
        Si no se encuentra beacon, intenta usar la última IP conocida.
        Si no hay última IP, usa el fallback hardcodeado.
        """
        if _is_https_url(self.api.base_url):
            self._set_status(
                "No se detectó Beacon; se conserva el endpoint HTTPS configurado."
            )
            if not self._initial_connection_completed:
                self._attempt_initial_connection()
            self._schedule_beacon_discovery()
            return

        # Intentar usar última IP conocida
        last_ip = self._settings.last_known_ip or ""
        if last_ip:
            logger.warning("Beacon not found. Trying last known IP: %s", last_ip)
            fallback_url = f"http://{last_ip}:8717"
            if self.use_localhost_var.get():
                self.base_url_var.set(DEFAULT_LOCALHOST_URL)
                self.api.set_base_url(DEFAULT_LOCALHOST_URL)
            else:
                self.base_url_var.set(fallback_url)
                self.api.set_base_url(fallback_url)
                self._settings.base_url = fallback_url

            curr_qr = self.server_qr_url_var.get().strip()
            if not curr_qr or "127.0.0.1" in curr_qr:
                self.server_qr_url_var.set(fallback_url)
                self._settings.server_qr_url = fallback_url
            self._settings.discovered_ip = ""
            self.discovered_ip_var.set(f"{last_ip} (guardada)")
            save_settings(self._settings)
            self._set_status(f"Usando IP guardada: {last_ip}")
            if not self._initial_connection_completed:
                self._attempt_initial_connection()

            # REINTENTO PROGRAMADO: Si seguimos desconectados, volver a buscar beacon en 30s
            self._schedule_beacon_discovery()
            return

        # Si no hay última IP, usar fallback hardcodeado
        logger.warning("Beacon not found, no last known IP. Using fallback: %s", BEACON_FALLBACK_IP)
        fallback_url = f"http://{BEACON_FALLBACK_IP}:8717"
        if self.use_localhost_var.get():
            self.base_url_var.set(DEFAULT_LOCALHOST_URL)
            self.api.set_base_url(DEFAULT_LOCALHOST_URL)
        else:
            self.base_url_var.set(fallback_url)
            self.api.set_base_url(fallback_url)
            self._settings.base_url = fallback_url

        curr_qr = self.server_qr_url_var.get().strip()
        if not curr_qr or "127.0.0.1" in curr_qr:
            self.server_qr_url_var.set(fallback_url)
            self._settings.server_qr_url = fallback_url
        self._settings.discovered_ip = ""
        self.discovered_ip_var.set("-")
        save_settings(self._settings)
        self._set_status(f"Usando IP respaldo: {BEACON_FALLBACK_IP}")
        if not self._initial_connection_completed:
            self._attempt_initial_connection()

        # REINTENTO PROGRAMADO: Si seguimos desconectados, volver a buscar beacon en 30s
        self._schedule_beacon_discovery()

    def _schedule_beacon_discovery(self) -> None:
        if hasattr(self, "_beacon_discovery_job") and self._beacon_discovery_job:
            try:
                self.root.after_cancel(self._beacon_discovery_job)
            except Exception:
                pass
            self._beacon_discovery_job = None
        if self.connection_var.get() == "Desconectado":
            self._beacon_discovery_job = self.root.after(30000, self._discover_beacon)

    def _save_successful_ip(self) -> None:
        """
        Guarda la IP actual como la última IP conocida que funcionó.
        Se debe llamar cuando la conexión es exitosa.
        """
        base_url = self.base_url_var.get().strip()
        if "://" in base_url:
            try:
                ip_part = base_url.split("://")[1].split(":")[0]
                if ip_part and ip_part != "localhost":
                    if self._settings.last_known_ip != ip_part:
                        self._settings.last_known_ip = ip_part
                        save_settings(self._settings)
                        logger.info("Saved successful IP: %s", ip_part)
            except Exception as e:
                logger.debug("Error saving IP: %s", e)

    def _schedule_initial_connection_attempts(self) -> None:
        self._cancel_initial_connection_attempts()
        self._initial_connection_completed = False
        self._initial_connection_in_progress = False
        for delay in (0, 10000, 20000):
            job_id = self.root.after(delay, self._attempt_initial_connection)
            self._initial_connection_job_ids.append(job_id)

    def _cancel_initial_connection_attempts(self) -> None:
        for job_id in self._initial_connection_job_ids:
            try:
                self.root.after_cancel(job_id)
            except tk.TclError:
                continue
        self._initial_connection_job_ids.clear()

    def _attempt_initial_connection(self) -> None:
        if self._initial_connection_completed or self._initial_connection_in_progress:
            return
        self._initial_connection_in_progress = True

        def on_success() -> None:
            self._initial_connection_completed = True
            self._initial_connection_in_progress = False
            self._cancel_initial_connection_attempts()
            self._refresh_all()

        def on_error(_exc: Exception) -> None:
            self._initial_connection_in_progress = False

        self._test_connection(silent=True, on_success=on_success, on_error=on_error)

    def _build_activity_view(self, frame: ttk.Frame) -> None:
        frame = self._build_scrollable_panel(frame)
        # Título y Subtítulo
        ttk.Label(frame, text="Peritaje y Auditoría de Activaciones", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(frame, text="Inspección forense de dispositivos, métodos de ingreso (Instantáneo Nube vs LAN Escolar) y detección de infiltrados.", style="PageMuted.TLabel").pack(anchor="w", pady=(0, 10))

        # --- TARJETAS DE MÉTRICAS DE AUDITORÍA DEL MES ---
        stats_frame = ttk.Frame(frame, style="App.TFrame")
        stats_frame.pack(fill="x", pady=(0, 10))
        for column in range(4):
            stats_frame.columnconfigure(column, weight=1, uniform="audit_stats")
        stat_cards = []

        # Tarjeta 1: Instantáneas Remotas Nube
        card_cloud = ttk.Frame(stats_frame, padding=10, style="Panel.TFrame")
        card_cloud.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        stat_cards.append(card_cloud)
        self.lbl_stat_cloud_val = ttk.Label(card_cloud, text="0", font=self.fonts["display"], foreground=self.colors["accent"])
        self.lbl_stat_cloud_val.pack(anchor="w")
        ttk.Label(card_cloud, text="Instantáneas Remotas (Nube)", style="Muted.TLabel").pack(anchor="w")

        # Tarjeta 2: Locales LAN
        card_lan = ttk.Frame(stats_frame, padding=10, style="Panel.TFrame")
        card_lan.grid(row=0, column=1, sticky="nsew", padx=2)
        stat_cards.append(card_lan)
        self.lbl_stat_lan_val = ttk.Label(card_lan, text="0", font=self.fonts["display"], foreground=self.colors["success"])
        self.lbl_stat_lan_val.pack(anchor="w")
        ttk.Label(card_lan, text="Servidor Local (LAN)", style="Muted.TLabel").pack(anchor="w")

        # Tarjeta 3: Sala de Espera / Pendientes
        card_pending = ttk.Frame(stats_frame, padding=10, style="Panel.TFrame")
        card_pending.grid(row=0, column=2, sticky="nsew", padx=2)
        stat_cards.append(card_pending)
        self.lbl_stat_pending_val = ttk.Label(card_pending, text="0", font=self.fonts["display"], foreground=self.colors["warning"])
        self.lbl_stat_pending_val.pack(anchor="w")
        ttk.Label(card_pending, text="Sala de Espera / Pendientes", style="Muted.TLabel").pack(anchor="w")

        # Tarjeta 4: Dispositivos Únicos Activos
        card_audit = ttk.Frame(stats_frame, padding=10, style="Panel.TFrame")
        card_audit.grid(row=0, column=3, sticky="nsew", padx=(4, 0))
        stat_cards.append(card_audit)
        self.lbl_stat_audit_val = ttk.Label(card_audit, text="0", font=self.fonts["display"], foreground=self.colors["text"])
        self.lbl_stat_audit_val.pack(anchor="w")
        ttk.Label(card_audit, text="Dispositivos Únicos Activos", style="Muted.TLabel").pack(anchor="w")

        def _on_stats_resize(event: tk.Event) -> None:
            if event.width < 1080:
                for column in range(4):
                    stats_frame.columnconfigure(column, weight=1 if column < 2 else 0, uniform="audit_stats")
                for index, card in enumerate(stat_cards):
                    card.grid_configure(
                        row=index // 2,
                        column=index % 2,
                        padx=(0 if index % 2 == 0 else 4, 0 if index % 2 else 4),
                        pady=(0, 4),
                    )
            else:
                for column in range(4):
                    stats_frame.columnconfigure(column, weight=1, uniform="audit_stats")
                for column, card in enumerate(stat_cards):
                    card.grid_configure(
                        row=0,
                        column=column,
                        padx=(0, 4) if column == 0 else ((4, 0) if column == 3 else 2),
                        pady=0,
                    )

        stats_frame.bind("<Configure>", _on_stats_resize)

        # --- BARRA DE FILTROS Y ACCIONES DE SEGURIDAD ---
        filter_bar = ttk.Frame(frame, padding=8, style="Panel.TFrame")
        filter_bar.pack(fill="x", pady=(0, 10))

        filters_row = ttk.Frame(filter_bar, style="Panel.TFrame")
        filters_row.pack(fill="x")
        ttk.Label(filters_row, text="Buscar:", style="Section.TLabel").pack(side="left", padx=(0, 4))
        self.audit_search_var = tk.StringVar()
        entry_search = ttk.Entry(filters_row, textvariable=self.audit_search_var, width=16)
        entry_search.pack(side="left", padx=(0, 12))
        entry_search.bind("<KeyRelease>", lambda _e: self._refresh_audit_table())

        ttk.Label(filters_row, text="Método:", style="Section.TLabel").pack(side="left", padx=(0, 4))
        self.audit_filter_method_var = tk.StringVar(value="Todos")
        combo_method = ttk.Combobox(
            filters_row,
            textvariable=self.audit_filter_method_var,
            state="readonly",
            width=18,
            values=["Todos", "Instantánea Remota (Nube)", "Servidor Local (LAN)", "Sala de Espera", "Autónomo Offline"]
        )
        combo_method.pack(side="left", padx=(0, 12))
        combo_method.bind("<<ComboboxSelected>>", lambda _e: self._refresh_audit_table())

        ttk.Label(filters_row, text="Rol:", style="Section.TLabel").pack(side="left", padx=(0, 4))
        self.audit_filter_role_var = tk.StringVar(value="Todos")
        combo_role = ttk.Combobox(
            filters_row,
            textvariable=self.audit_filter_role_var,
            state="readonly",
            width=14,
            values=["Todos", "Gatillador", "Personal", "Estudiante", "Familia"]
        )
        combo_role.pack(side="left", padx=(0, 12))
        combo_role.bind("<<ComboboxSelected>>", lambda _e: self._refresh_audit_table())

        actions_row = ttk.Frame(filter_bar, style="Panel.TFrame")
        actions_row.pack(fill="x", pady=(6, 0))
        btn_scan = ttk.Button(
            actions_row,
            text="Escanear Anti-Infiltrados",
            style="Accent.TButton",
            command=self._run_anti_infiltrated_scan
        )
        btn_scan.pack(side="left")
        self._tooltip_manager.bind(btn_scan, "Audita la base de datos buscando duplicados de teléfono, cuentas sospechosas o anomalías.")

        btn_refresh_audit = ttk.Button(
            actions_row,
            text="Actualizar Peritaje",
            style="Ghost.TButton",
            command=self._refresh_audit_table
        )
        btn_refresh_audit.pack(side="left", padx=(6, 0))

        # --- TABLA DE AUDITORÍA FORENSE TREEVIEW ---
        table_frame = ttk.Frame(frame, style="Panel.TFrame")
        table_frame.pack(fill="both", expand=True, pady=(0, 10))

        columns = ("datetime", "uid", "name", "role", "device_model", "uuid", "method", "security_status")
        audit_table = ttk.Frame(table_frame, style="Panel.TFrame")
        audit_table.pack(fill="both", expand=True, padx=4, pady=4)
        audit_table.rowconfigure(0, weight=1)
        audit_table.columnconfigure(0, weight=1)
        self.audit_tree = ttk.Treeview(audit_table, columns=columns, show="headings", height=8)

        self.audit_tree.heading("datetime", text="Fecha / Hora Local")
        self.audit_tree.heading("uid", text="UID")
        self.audit_tree.heading("name", text="Nombre y Apellido")
        self.audit_tree.heading("role", text="Rol")
        self.audit_tree.heading("device_model", text="Modelo Celular")
        self.audit_tree.heading("uuid", text="UUID Dispositivo")
        self.audit_tree.heading("method", text="Método Activación")
        self.audit_tree.heading("security_status", text="Estado de Seguridad")

        self.audit_tree.column("datetime", width=130, anchor="center")
        self.audit_tree.column("uid", width=90, anchor="center")
        self.audit_tree.column("name", width=140, anchor="w")
        self.audit_tree.column("role", width=100, anchor="center")
        self.audit_tree.column("device_model", width=140, anchor="w")
        self.audit_tree.column("uuid", width=110, anchor="center")
        self.audit_tree.column("method", width=150, anchor="center")
        self.audit_tree.column("security_status", width=130, anchor="center")

        sb_y = ttk.Scrollbar(audit_table, orient="vertical", command=self.audit_tree.yview)
        sb_x = ttk.Scrollbar(audit_table, orient="horizontal", command=self.audit_tree.xview)
        self.audit_tree.configure(yscrollcommand=sb_y.set, xscrollcommand=sb_x.set)
        self.audit_tree.grid(row=0, column=0, sticky="nsew")
        sb_y.grid(row=0, column=1, sticky="ns")
        sb_x.grid(row=1, column=0, sticky="ew")

        # --- BARRA DE PAGINACIÓN DEDICADA PARA AUDITORÍA ---
        audit_page_bar = ttk.Frame(table_frame, padding=4, style="Panel.TFrame")
        audit_page_bar.pack(fill="x", side="bottom")

        self.btn_audit_prev = ttk.Button(audit_page_bar, text="◀ Anterior", style="Ghost.TButton", command=self._prev_audit_page)
        self.btn_audit_prev.pack(side="left")

        self.audit_page_var = tk.StringVar(value="Página 1 de 1")
        ttk.Label(audit_page_bar, textvariable=self.audit_page_var, style="Muted.TLabel").pack(side="left", expand=True)

        self.btn_audit_next = ttk.Button(audit_page_bar, text="Siguiente ▶", style="Ghost.TButton", command=self._next_audit_page)
        self.btn_audit_next.pack(side="right")

        # --- LOG DEL SISTEMA EN SECCIÓN INFERIOR ---
        ttk.Label(frame, text="Bitácora de Eventos e Historial de Sistema", style="Section.TLabel").pack(anchor="w", pady=(4, 2))
        self.log_text = scrolledtext.ScrolledText(
            frame,
            height=5,
            wrap="word",
            font=self.fonts["mono"],
            background=self.colors["log_bg"],
            foreground=self.colors["log_fg"],
            insertbackground=self.colors["log_fg"],
            relief="flat",
            borderwidth=0,
            state="disabled",
        )
        self.log_text.pack(fill="x", expand=False)

    def _refresh_audit_table(self) -> None:
        if not hasattr(self, "audit_tree"):
            return

        for item in self.audit_tree.get_children():
            self.audit_tree.delete(item)

        method_filter = getattr(self, "audit_filter_method_var", None) and self.audit_filter_method_var.get() or "Todos"
        role_filter = getattr(self, "audit_filter_role_var", None) and self.audit_filter_role_var.get() or "Todos"
        search_query = getattr(self, "audit_search_var", None) and self.audit_search_var.get().strip().lower() or ""

        cloud_count = 0
        lan_count = 0
        pending_count = 0
        unique_devices = set()

        raw_records = []

        for user_id, u in self._users.items():
            uid = str(u.get("uid") or f"USR-{user_id}")
            name = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip() or "Sin Nombre"
            role = str(u.get("role") or "estudiante").capitalize()
            is_gat = u.get("is_gatillador", False)
            if is_gat:
                role = "Gatillador"

            activated = u.get("activated", False)
            device_name = str(u.get("device_name") or u.get("device_id") or "Móvil Estándar")
            device_uuid = str(u.get("device_uuid") or f"DEV-{uid[:8]}")
            updated_raw = u.get("activated_at") or u.get("updated_at") or u.get("created_at") or "-"
            formatted_date = self._format_timestamp_local(updated_raw)

            # Clasificación verídica de los 4 métodos oficiales
            source = str(u.get("source") or "").lower()
            fcm_state = str(u.get("fcm_state") or "").lower()

            if not activated or fcm_state == "pending":
                method = "Sala de Espera"
                sec_status = "Pendiente"
                pending_count += 1
            elif "LAN" in device_name.upper() or source == "server" or source == "lan":
                method = "Servidor Local (LAN)"
                sec_status = "Verificado Escolar"
                lan_count += 1
                unique_devices.add(device_uuid)
            elif source == "offline" or "OFFLINE" in uid or "OFFLINE" in device_name.upper():
                method = "Autónomo Offline"
                sec_status = "Código Local"
                unique_devices.add(device_uuid)
            else:
                method = "Instantánea Remota (Nube)"
                sec_status = "Verificado Nube"
                cloud_count += 1
                unique_devices.add(device_uuid)

            # Filtro por método
            if method_filter != "Todos" and method_filter not in method:
                continue
            # Filtro por rol
            if role_filter != "Todos" and role_filter.lower() not in role.lower():
                continue
            # Lupa de búsqueda dinámica
            if search_query:
                combined_text = f"{name} {uid} {role} {device_name} {device_uuid}".lower()
                if search_query not in combined_text:
                    continue

            # Parsing de timestamp para ordenamiento DESC
            timestamp_sort = 0
            if updated_raw and updated_raw != "-":
                try:
                    dt = self._parse_expires_at(updated_raw)
                    if dt:
                        timestamp_sort = dt.timestamp()
                except Exception:
                    pass

            raw_records.append({
                "sort_key": timestamp_sort,
                "values": (formatted_date, uid, name, role, device_name, device_uuid[:12], method, sec_status)
            })

        # Ordenamiento por fecha/hora descendente (los más recientes primero)
        raw_records.sort(key=lambda r: r["sort_key"], reverse=True)

        # --- CARGA GRADUAL Y PAGINACIÓN OPTIMIZADA (50 registros por página) ---
        import math
        page_size = 50
        total_records = len(raw_records)
        total_pages = max(1, math.ceil(total_records / page_size))

        if not hasattr(self, "audit_current_page"):
            self.audit_current_page = 1
        if self.audit_current_page > total_pages:
            self.audit_current_page = total_pages
        if self.audit_current_page < 1:
            self.audit_current_page = 1

        start_idx = (self.audit_current_page - 1) * page_size
        end_idx = min(start_idx + page_size, total_records)
        page_records = raw_records[start_idx:end_idx]

        for rec in page_records:
            self.audit_tree.insert("", "end", values=rec["values"])

        self._reapply_sort_state(self.audit_tree)

        if hasattr(self, "audit_page_var"):
            if total_records == 0:
                self.audit_page_var.set("0 registros de auditoría")
            else:
                self.audit_page_var.set(
                    f"Página {self.audit_current_page} de {total_pages} (Mostrando {start_idx + 1}-{end_idx} de {total_records} registros)"
                )

        if hasattr(self, "btn_audit_prev"):
            self.btn_audit_prev.configure(state="normal" if self.audit_current_page > 1 else "disabled")
        if hasattr(self, "btn_audit_next"):
            self.btn_audit_next.configure(state="normal" if self.audit_current_page < total_pages else "disabled")

        if hasattr(self, "lbl_stat_cloud_val"):
            self.lbl_stat_cloud_val.configure(text=str(cloud_count))
        if hasattr(self, "lbl_stat_lan_val"):
            self.lbl_stat_lan_val.configure(text=str(lan_count))
        if hasattr(self, "lbl_stat_pending_val"):
            self.lbl_stat_pending_val.configure(text=str(pending_count))
        if hasattr(self, "lbl_stat_audit_val"):
            self.lbl_stat_audit_val.configure(text=str(len(unique_devices)))

    def _prev_audit_page(self) -> None:
        if getattr(self, "audit_current_page", 1) > 1:
            self.audit_current_page -= 1
            self._refresh_audit_table()

    def _next_audit_page(self) -> None:
        self.audit_current_page = getattr(self, "audit_current_page", 1) + 1
        self._refresh_audit_table()

    def _run_anti_infiltrated_scan(self) -> None:
        self._refresh_audit_table()
        suspicious_list = []
        user_device_map = {}

        for user_id, u in self._users.items():
            uid = str(u.get("uid") or f"USR-{user_id}")
            name = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip()
            dev = str(u.get("device_uuid") or "")

            if dev:
                user_device_map.setdefault(uid, []).append((name, dev))

            if u.get("is_gatillador") and not u.get("active"):
                suspicious_list.append(f"{name} ({uid}): Cuenta inactiva marcando rol Gatillador.")

            if not name or len(name) < 3:
                suspicious_list.append(f"{uid}: Registrado sin nombre válido de usuario.")

        for uid, devs in user_device_map.items():
            if len(devs) > 1:
                suspicious_list.append(f"{devs[0][0]} ({uid}): Múltiples celulares vinculados ({len(devs)} dispositivos).")

        if suspicious_list:
            report = "\n".join(suspicious_list)
            messagebox.showwarning(
                "Informe de Auditoría Anti-Infiltrados",
                f"Se han detectado {len(suspicious_list)} advertencias de seguridad:\n\n{report}\n\nSe recomienda revisar la lista de usuarios y revocar los dispositivos sospechosos."
            )
        else:
            messagebox.showinfo(
                "Informe de Auditoría Anti-Infiltrados",
                "¡Escaneo Completo!\n\nNo se detectaron infiltrados, duplicados sospechosos ni anomalías en los dispositivos registrados del mes."
            )

    def _configure_logging(self) -> None:
        handler = TkLogHandler(self.log_text)
        formatter = logging.Formatter("[%(levelname)s] %(message)s")
        handler.setFormatter(formatter)
        logging.getLogger().addHandler(handler)
        logging.getLogger(__name__).info("Interfaz grafica lista.")


def match_student_grade(user_grade: str | None, filter_grade: str | None) -> bool:
    if not filter_grade or filter_grade in ("Todos", "TODOS", "ALL", ""):
        return True
    if not user_grade:
        return False

    u_str = str(user_grade).strip().upper()
    f_str = str(filter_grade).strip().upper()

    if u_str == f_str or f_str in u_str:
        return True

    import re
    u_match = re.search(r"(\d+)", u_str)
    f_match = re.search(r"(\d+)", f_str)

    if not u_match or not f_match:
        return f_str.lower() in u_str.lower()

    if u_match.group(1) != f_match.group(1):
        return False

    u_letters = "".join(ch for ch in u_str if ch.isalpha() and ch not in ("AÑOS", "AÑO", "GRADO", "CURSO", "ER", "RO", "TO", "VO"))
    f_letters = "".join(ch for ch in f_str if ch.isalpha() and ch not in ("AÑOS", "AÑO", "GRADO", "CURSO", "ER", "RO", "TO", "VO"))

    if f_letters and u_letters:
        return f_letters[0] == u_letters[0]

    return True
