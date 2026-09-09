from __future__ import annotations

from datetime import datetime, timezone
import logging
import threading
import queue
import tkinter as tk
from tkinter import messagebox, ttk, scrolledtext
from typing import Dict, List, Optional

from PIL import ImageTk

from activator.api import ApiClient, BeaconListener
from activator.constants import (
    APP_TITLE,
    DEFAULT_BASE_URL,
    DEFAULT_LOCALHOST_URL,
    DEFAULT_REFRESH_SECONDS,
    BEACON_DISCOVERY_TIMEOUT,
    BEACON_FALLBACK_IP,
    FIELD_DESCRIPTIONS,
)
from activator.qr import build_activation_qr_data, build_qr_photo, build_server_qr_data
from activator.settings import AppSettings, load_settings, save_settings
from activator.utils import get_local_ip
from activator.theme import apply_theme

logger = logging.getLogger(__name__)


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

    def bind(self, widget: tk.Widget, text: str, delay: int = 500) -> None:
        if not text:
            return

        self._tooltips[widget] = {"text": text, "delay": max(0, int(delay))}
        bindings = [
            ("<Enter>", widget.bind("<Enter>", lambda _event, w=widget: self._on_enter(w), add="+")),
            ("<Leave>", widget.bind("<Leave>", lambda _event, w=widget: self._on_leave(w), add="+")),
            ("<Motion>", widget.bind("<Motion>", lambda event, w=widget: self._on_motion(w, event), add="+")),
            ("<Destroy>", widget.bind("<Destroy>", lambda _event, w=widget: self._on_destroy(w), add="+")),
        ]
        self._bindings[widget] = [(sequence, bind_id) for sequence, bind_id in bindings if bind_id]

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

    def set_palette(self, palette: Dict[str, str]) -> None:
        self._palette = {
            "tooltip_bg": palette.get("tooltip_bg", self._palette["tooltip_bg"]),
            "tooltip_fg": palette.get("tooltip_fg", self._palette["tooltip_fg"]),
            "tooltip_border": palette.get("tooltip_border", self._palette["tooltip_border"]),
        }
        if self.label is not None:
            try:
                self.label.configure(
                    background=self._palette["tooltip_bg"],
                    foreground=self._palette["tooltip_fg"],
                    highlightbackground=self._palette["tooltip_border"],
                    highlightcolor=self._palette["tooltip_border"],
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
                font=("Segoe UI", 9),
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
        self._active_widget = None
        if self.tipwindow is None:
            return
        try:
            if self.tipwindow.winfo_exists():
                self.tipwindow.withdraw()
        except tk.TclError:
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
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(APP_TITLE)
        self.root.minsize(1080, 720)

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
        self.search_var = tk.StringVar()
        self.search_field_var = tk.StringVar(value="Todos")
        self.filter_var = tk.StringVar(value="Todos")
        self.auto_refresh_var = tk.BooleanVar(value=self._settings.auto_refresh)
        self.refresh_seconds_var = tk.StringVar(value=str(self._settings.refresh_seconds))

        self.code_var = tk.StringVar(value="-")
        self.expires_var = tk.StringVar(value="-")
        self.qr_data_var = tk.StringVar(value="-")
        self.server_qr_data_var = tk.StringVar(value=build_server_qr_data(starting_url))
        self.status_var = tk.StringVar(value="Listo")
        self.connection_var = tk.StringVar(value="Desconectado")
        self.discovered_ip_var = tk.StringVar(value=self._settings.discovered_ip or "-")

        self.selected_id_var = tk.StringVar(value="-")
        self.selected_uid_var = tk.StringVar(value="-")
        self.selected_dni_var = tk.StringVar(value="-")
        self.selected_first_name_var = tk.StringVar(value="-")
        self.selected_last_name_var = tk.StringVar(value="-")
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
        self._auto_refresh_job: Optional[str] = None
        self._discovery_in_progress = False # NUEVO: Evitar multiples hilos de beacon
        self._initial_connection_job_ids: List[str] = []
        self._initial_connection_completed = False
        self._initial_connection_in_progress = False

        self._build_styles()
        self._build_ui()
        self._configure_logging()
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
        self._tooltip_manager.set_palette(self.colors)

    def _build_ui(self) -> None:
        # Inicialización de diccionarios de navegación v8.0.1 (Fix crash)
        self._views = {}
        self._nav_buttons = {}
        self._current_view = None

        main = ttk.Frame(self.root, style="App.TFrame")
        main.pack(fill="both", expand=True)

        header = tk.Canvas(main, height=70, highlightthickness=0, bg=self.colors["bg"])
        header.pack(fill="x")
        header.bind("<Configure>", self._draw_header)
        self.header = header

        # Contenedor para Sidebar + Contenido
        body_container = ttk.Frame(main, style="App.TFrame")
        body_container.pack(fill="both", expand=True)

        # BARRA LATERAL (v8.0)
        nav = ttk.Frame(body_container, width=200, padding=(10, 20), style="Nav.TFrame")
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

        self._show_view("home")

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
        nav_items = [
            ("home", "🏠 Inicio"),
            ("users", "👥 Usuarios"),
            ("gatilladores", "🛡️ Gatilladores"),
            ("details", "🔍 Detalle/QR"),
            ("config", "⚙️ Configuración"),
            ("activity", "📋 Actividad"),
        ]
        for idx, (key, label) in enumerate(nav_items):
            btn = ttk.Button(
                frame,
                text=label,
                style="Nav.TButton",
                command=lambda k=key: self._show_view(k),
            )
            btn.pack(side="top", fill="x", pady=2)
            self._nav_buttons[key] = btn

    def _show_view(self, key: str) -> None:
        view = self._views.get(key)
        if not view:
            return
        view.tkraise()
        self._current_view = key
        for view_key, button in self._nav_buttons.items():
            style = "NavActive.TButton" if view_key == key else "Nav.TButton"
            button.configure(style=style)

    def _create_view(self, key: str, padding: int) -> ttk.Frame:
        frame = ttk.Frame(self._view_stack, padding=padding, style="App.TFrame")
        frame.grid(row=0, column=0, sticky="nsew")
        self._views[key] = frame
        return frame

    def _build_home_view(self, frame: ttk.Frame) -> None:
        ttk.Label(frame, text="Inicio", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            frame,
            text="Accesos rapidos para las tareas principales.",
            style="PageMuted.TLabel",
        ).pack(anchor="w", pady=(0, 12))

        status_card = ttk.Frame(frame, padding=14, style="Panel.TFrame")
        status_card.pack(fill="x", pady=(0, 12))
        ttk.Label(status_card, text="Estado de conexion", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Button(
            status_card,
            text="Reintentar conexion",
            style="Ghost.TButton",
            command=self._manual_connection_refresh,
        ).grid(row=0, column=1, sticky="e")
        ttk.Label(status_card, textvariable=self.connection_var, style="Section.TLabel").grid(
            row=1, column=0, sticky="w", pady=(4, 0)
        )
        status_card.columnconfigure(0, weight=1)

        cards = ttk.Frame(frame, style="App.TFrame")
        cards.pack(fill="x")
        for col in range(3):
            cards.columnconfigure(col, weight=1, uniform="home")

        card_defs = [
            ("Usuarios", "Crear, buscar y gestionar usuarios.", "users"),
            ("Detalle/QR", "Ver detalles y generar codigos.", "details"),
            ("Configuracion", "Servidor, auto refresco y ajustes.", "config"),
            ("Actividad", "Consulta el log reciente.", "activity"),
        ]
        for idx, (title, subtitle, key) in enumerate(card_defs):
            row = idx // 3
            col = idx % 3
            self._build_home_card(cards, row, col, title, subtitle, key)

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
        create_panel = ttk.Frame(parent, padding=14, style="Panel.TFrame")
        create_panel.pack(fill="x")
        ttk.Label(create_panel, text="Crear usuario", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(create_panel, text="Registra estudiantes, personal o familiar para generar codigos.", style="Muted.TLabel").grid(
            row=1, column=0, columnspan=6, sticky="w", pady=(0, 6)
        )

        ttk.Label(create_panel, text="DNI").grid(row=2, column=0, sticky="w")
        self.dni_entry = ttk.Entry(create_panel, textvariable=self.dni_var, width=18)
        self.dni_entry.grid(row=3, column=0, sticky="w")

        ttk.Label(create_panel, text="Nombre").grid(row=2, column=1, sticky="w", padx=(12, 0))
        ttk.Entry(create_panel, textvariable=self.first_name_var, width=22).grid(row=3, column=1, sticky="w", padx=(12, 0))

        ttk.Label(create_panel, text="Apellido").grid(row=2, column=2, sticky="w", padx=(12, 0))
        ttk.Entry(create_panel, textvariable=self.last_name_var, width=22).grid(row=3, column=2, sticky="w", padx=(12, 0))

        ttk.Label(create_panel, text="Rol").grid(row=2, column=3, sticky="w", padx=(12, 0))
        ttk.Combobox(
            create_panel,
            textvariable=self.role_var,
            values=["estudiante", "personal", "familiar"],
            state="readonly",
            width=12,
        ).grid(row=3, column=3, sticky="w", padx=(12, 0))

        self.grade_label = ttk.Label(create_panel, text="Año inicial")
        self.grade_label.grid(row=2, column=4, sticky="w", padx=(12, 0))
        self.grade_entry = ttk.Entry(create_panel, textvariable=self.grade_var, width=8)
        self.grade_entry.grid(row=3, column=4, sticky="w", padx=(12, 0))

        # --- NUEVO: CARGO PARA PERSONAL v7.1.4 ---
        self.rank_label = ttk.Label(create_panel, text="Cargo")
        self.rank_label.grid(row=2, column=4, sticky="w", padx=(12, 0))
        self.rank_var = tk.StringVar(value="Maestro")
        self.rank_combo = ttk.Combobox(create_panel, textvariable=self.rank_var, state="readonly", width=15)
        self.rank_combo["values"] = ["Director", "Vicedirector", "Maestro", "Preceptor", "Portero", "Administrativo", "Seguridad", "Mantenimiento"]
        self.rank_combo.grid(row=3, column=4, sticky="w", padx=(12, 0))

        self.grade_counter_var = tk.StringVar(value="0/3")
        self.grade_counter_label = ttk.Label(create_panel, textvariable=self.grade_counter_var, style="Muted.TLabel")
        # El contador se posiciona al lado del campo de grado
        self.grade_counter_label.grid(row=3, column=5, sticky="w", padx=(4, 0))

        def limit_grade(*args):
            val = self.grade_var.get().upper()
            if len(val) > 3:
                val = val[:3]
                self.grade_var.set(val)
            self.grade_counter_var.set(f"{len(val)}/3")

        self.grade_var.trace_add("write", limit_grade)

        self.grade_hint = ttk.Label(create_panel, text="(Ej: 7A)", style="Muted.TLabel")
        self.grade_hint.grid(row=3, column=6, sticky="w", padx=(4, 0))

        ttk.Button(create_panel, text="Crear usuario", style="Accent.TButton", command=self._create_user).grid(
            row=3, column=7, sticky="w", padx=(16, 0)
        )

        list_card = ttk.Frame(parent, padding=14, style="Panel.TFrame")
        list_card.pack(fill="both", expand=True, pady=(12, 0))
        self._build_user_list(list_card)

    def _build_gatilladores_view(self, parent: ttk.Frame) -> None:
        ttk.Label(parent, text="Gestión de Gatilladores", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            parent,
            text="Panel de mando para autorizar al personal a emitir alertas críticas.",
            style="PageMuted.TLabel",
        ).pack(anchor="w", pady=(0, 12))

        # --- PANEL DE ASIGNACIÓN (v6.5) ---
        assign_panel = ttk.Frame(parent, padding=14, style="Panel.TFrame")
        assign_panel.pack(fill="x", pady=(0, 12))
        ttk.Label(assign_panel, text="Asignar Nuevo Gatillador", style="Section.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")

        ttk.Label(assign_panel, text="Seleccionar Personal:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.staff_selector_var = tk.StringVar()
        self.staff_combo = ttk.Combobox(assign_panel, textvariable=self.staff_selector_var, state="readonly", width=35)
        self.staff_combo.grid(row=2, column=0, sticky="w")

        ttk.Button(assign_panel, text="↻", width=3, command=self._refresh_staff_list).grid(row=2, column=1, sticky="w", padx=4)

        # --- NUEVO: SELECTOR DE CARGO TÁCTICO v7.1.1 ---
        ttk.Label(assign_panel, text="Cargo Institucional:").grid(row=1, column=2, sticky="w", padx=(12, 0), pady=(8, 0))
        self.gat_rank_var = tk.StringVar(value="Maestro")
        self.gat_rank_combo = ttk.Combobox(assign_panel, textvariable=self.gat_rank_var, state="readonly", width=15)
        self.gat_rank_combo["values"] = ["Director", "Vicedirector", "Maestro", "Preceptor", "Portero", "Administrativo", "Seguridad", "Mantenimiento"]
        self.gat_rank_combo.grid(row=2, column=2, sticky="w", padx=(12, 0))

        self.gat_pass_var = tk.StringVar()
        ttk.Label(assign_panel, text="Contraseña Táctica:").grid(row=1, column=3, sticky="w", padx=(12, 0), pady=(8, 0))
        ttk.Entry(assign_panel, textvariable=self.gat_pass_var, show="*", width=15).grid(row=2, column=3, sticky="w", padx=(12, 0))

        ttk.Button(
            assign_panel,
            text="OTORGAR PRIVILEGIOS",
            style="Accent.TButton",
            command=self._promote_staff_to_gatillador
        ).grid(row=2, column=4, sticky="w", padx=(16, 0))

        # --- LISTA DE GATILLADORES ACTIVOS ---
        list_card = ttk.Frame(parent, padding=14, style="Panel.TFrame")
        list_card.pack(fill="both", expand=True)

        ttk.Label(list_card, text="Personal con Acceso Táctico", style="Section.TLabel").pack(anchor="w", pady=(0, 8))

        columns = ("id", "name", "role", "emission_status", "device", "last_activity")
        self.gat_tree = ttk.Treeview(list_card, columns=columns, show="headings", selectmode="browse", height=10)

        headers = {
            "id": "ID", "name": "Nombre y Apellido", "role": "Cargo",
            "emission_status": "Estado de Envío", "device": "Dispositivo", "last_activity": "Vigilancia"
        }
        for col, text in headers.items():
            self.gat_tree.heading(col, text=text)
            self.gat_tree.column(col, width=100 if col != "name" else 200, anchor="center" if col != "name" else "w")

        self.gat_tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(list_card, orient="vertical", command=self.gat_tree.yview)
        self.gat_tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")

        # --- BOTONES DE ACCIÓN RÁPIDA (v6.5) ---
        actions = ttk.Frame(parent, style="App.TFrame")
        actions.pack(fill="x", pady=(12, 0))

        # Botones Izquierda: Control de permisos
        btn_allow = ttk.Button(actions, text="✅ HABILITAR ENVÍO", style="Accent.TButton", command=lambda: self._set_emission_status(True))
        btn_allow.pack(side="left")
        self._tooltip_manager.bind(btn_allow, "Permite que este profesor pueda disparar alertas de emergencia desde su App.")

        btn_block = ttk.Button(actions, text="🚫 BLOQUEAR ENVÍO", style="Ghost.TButton", command=lambda: self._set_emission_status(False))
        btn_block.pack(side="left", padx=(8, 0))
        self._tooltip_manager.bind(btn_block, "Revoca el permiso de disparo. El profesor seguirá recibiendo alertas pero no podrá enviarlas.")

        # Botones Derecha: Gestión
        ttk.Button(actions, text="📱 GESTIONAR SESIONES", style="Ghost.TButton", command=self._open_device_manager).pack(side="right")
        ttk.Button(actions, text="🗑️ QUITAR ROL GATILLADOR", style="Ghost.TButton", command=self._demote_gatillador).pack(side="right", padx=(0, 8))

    def _build_details_view(self, parent: ttk.Frame) -> None:
        container = ttk.Frame(parent, style="App.TFrame")
        container.pack(fill="both", expand=True)
        body = self._build_scrollable_panel(container)
        self._build_details_panel(body)

    def _build_details_view(self, parent: ttk.Frame) -> None:
        """v8.0.1: Construye el contenedor con scroll para los detalles."""
        container = ttk.Frame(parent, style="App.TFrame")
        container.pack(fill="both", expand=True)
        body = self._build_scrollable_panel(container)
        self._build_details_panel(body)

    def _build_config_view(self, parent: ttk.Frame) -> None:
        # Use a scrollable body so the config panel shows a scrollbar when content overflows
        body = self._build_scrollable_panel(parent)
        conn = ttk.Frame(body, padding=14, style="Panel.TFrame")
        conn.pack(fill="x")
        ttk.Label(conn, text="Servidor API", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(conn, textvariable=self.connection_var, style="Muted.TLabel").grid(row=0, column=1, sticky="w", padx=(8, 0))

        ttk.Entry(conn, textvariable=self.base_url_var, width=42).grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Button(conn, text="Probar", style="Ghost.TButton", command=self._test_connection).grid(
            row=1, column=1, sticky="w", padx=(8, 0), pady=(8, 0)
        )
        ttk.Button(conn, text="Guardar", style="Accent.TButton", command=self._save_settings).grid(
            row=1, column=2, sticky="w", padx=(8, 0), pady=(8, 0)
        )
        ttk.Checkbutton(conn, text="Auto refrescar", variable=self.auto_refresh_var, command=self._toggle_auto_refresh).grid(
            row=1, column=3, sticky="w", padx=(16, 0), pady=(8, 0)
        )
        ttk.Checkbutton(
            conn,
            text="Usar mismo equipo (localhost)",
            variable=self.use_localhost_var,
            command=self._on_use_localhost_toggled,
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))

        profile_card = ttk.Frame(body, padding=14, style="Panel.TFrame")
        profile_card.pack(fill="x", pady=(12, 0))
        ttk.Label(profile_card, text="Perfiles de servidor", style="Section.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(
            profile_card,
            text="Selecciona un perfil y guarda sus URLs para cambiar de red sin editar la URL principal manualmente.",
            style="Muted.TLabel",
            wraplength=760,
            justify="left",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 8))
        ttk.Label(profile_card, text="Perfil").grid(row=2, column=0, sticky="w")
        ttk.Combobox(
            profile_card,
            textvariable=self.server_profile_var,
            values=list(self.server_profile_names.values()),
            state="readonly",
            width=24,
        ).grid(row=2, column=1, sticky="w", padx=(8, 0), pady=(0, 8))
        ttk.Label(profile_card, text="URL activa:", style="Muted.TLabel").grid(row=2, column=2, sticky="w", padx=(16, 0))
        ttk.Label(profile_card, textvariable=self.base_url_var, background=self.colors["card"]).grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(0, 12)
        )

        ttk.Label(profile_card, text="Personal/Maestros").grid(row=4, column=0, sticky="w")
        self.personal_maestros_entry = ttk.Entry(profile_card, textvariable=self.personal_maestros_url_var, width=42)
        self.personal_maestros_entry.grid(row=4, column=1, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(profile_card, text="Estudiantes").grid(row=5, column=0, sticky="w", pady=(8, 0))
        self.estudiantes_entry = ttk.Entry(profile_card, textvariable=self.estudiantes_url_var, width=42)
        self.estudiantes_entry.grid(row=5, column=1, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(profile_card, text="Familias").grid(row=6, column=0, sticky="w", pady=(8, 0))
        self.familias_entry = ttk.Entry(profile_card, textvariable=self.familias_url_var, width=42)
        self.familias_entry.grid(row=6, column=1, columnspan=2, sticky="w", pady=(4, 0))

        ttk.Label(profile_card, text="URL para QR móvil").grid(row=7, column=0, sticky="w", pady=(16, 0))
        self.server_qr_url_entry = ttk.Entry(profile_card, textvariable=self.server_qr_url_var, width=42)
        self.server_qr_url_entry.grid(row=7, column=1, sticky="w", pady=(16, 0))
        ttk.Button(profile_card, text="Detectar IP de PC", style="Ghost.TButton", command=self._fill_local_ip_for_qr).grid(
            row=7, column=2, sticky="w", padx=(8, 0), pady=(16, 0)
        )

        self._setup_entry_placeholder(self.personal_maestros_entry, "Ej. http://192.168.1.100:8000")
        self._setup_entry_placeholder(self.estudiantes_entry, "Ej. http://192.168.1.101:8000")
        self._setup_entry_placeholder(self.familias_entry, "Ej. http://192.168.1.102:8000")
        self._setup_entry_placeholder(self.server_qr_url_entry, "Ej. http://10.0.20.240:8000")
        ttk.Label(conn, text="cada", style="Muted.TLabel").grid(row=1, column=4, sticky="w", padx=(6, 0), pady=(8, 0))
        ttk.Entry(conn, textvariable=self.refresh_seconds_var, width=6).grid(row=1, column=5, sticky="w", pady=(8, 0))
        ttk.Label(conn, text="seg", style="Muted.TLabel").grid(row=1, column=6, sticky="w", padx=(4, 0), pady=(8, 0))

        ttk.Frame(body, height=1, style="App.TFrame").pack(fill="x", pady=12)

        server_card = ttk.Frame(body, padding=14, style="Panel.TFrame")
        server_card.pack(fill="x")
        ttk.Label(server_card, text="QR del Servidor", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            server_card,
            text="Paso 1: escanea este QR una sola vez para sincronizar la app movil con el servidor.",
            style="Muted.TLabel",
            wraplength=760,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(server_card, text="IP descubierta por beacon", style="Muted.TLabel").pack(anchor="w")
        ttk.Label(server_card, textvariable=self.discovered_ip_var, background=self.colors["card"]).pack(anchor="w")
        ttk.Label(server_card, text="QR data", style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
        ttk.Label(
            server_card,
            textvariable=self.server_qr_data_var,
            wraplength=760,
            justify="left",
            background=self.colors["card"],
        ).pack(anchor="w")
        ttk.Label(server_card, text="QR Code", style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
        self.server_qr_label = tk.Label(
            server_card,
            background=self.colors["card"],
            foreground=self.colors["muted"],
        )
        self.server_qr_label.pack(anchor="w", pady=(4, 0))
        self._refresh_server_qr(force=True)

    def _build_user_list(self, parent: ttk.Frame) -> None:
        ttk.Label(parent, text="Usuarios", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(parent, text="Selecciona para ver detalles o generar QR.", style="Muted.TLabel").grid(
            row=1, column=0, columnspan=6, sticky="w", pady=(0, 8)
        )

        search_frame = ttk.Frame(parent, style="Toolbar.TFrame")
        search_frame.grid(row=2, column=0, columnspan=6, sticky="ew")
        ttk.Entry(search_frame, textvariable=self.search_var, width=30).pack(side="left")
        ttk.Label(search_frame, text="Buscar por:", style="Muted.TLabel").pack(side="left", padx=(8, 4))
        ttk.Combobox(
            search_frame,
            textvariable=self.search_field_var,
            values=["Todos", "UID", "DNI", "Nombre", "Apellido", "Rol", "ID", "Dispositivos", "Año"],
            state="readonly",
            width=12,
        ).pack(side="left")
        ttk.Label(search_frame, text="Estado:", style="Muted.TLabel").pack(side="left", padx=(8, 4))
        ttk.Combobox(
            search_frame,
            textvariable=self.filter_var,
            values=["Todos", "Activados", "Pendientes"],
            state="readonly",
            width=12,
        ).pack(side="left")
        ttk.Button(search_frame, text="Actualizar", style="Ghost.TButton", command=self._refresh_all).pack(
            side="left", padx=(8, 0)
        )

        columns = (
            "user_id",
            "uid",
            "first_name",
            "last_name",
            "role",
            "initial_grade",
            "activated",
            "device_count",
            "activated_at",
        )
        self.tree = ttk.Treeview(parent, columns=columns, show="headings", selectmode="browse")
        self.tree.heading("user_id", text="ID")
        self.tree.heading("uid", text="UID")
        self.tree.heading("first_name", text="Nombre")
        self.tree.heading("last_name", text="Apellido")
        self.tree.heading("role", text="Rol")
        self.tree.heading("initial_grade", text="Año inicial")
        self.tree.heading("activated", text="Activado")
        self.tree.heading("device_count", text="Dispositivos")
        self.tree.heading("activated_at", text="Fecha activacion")

        self.tree.column("user_id", width=60, anchor="center")
        self.tree.column("uid", width=220, anchor="w")
        self.tree.column("first_name", width=140)
        self.tree.column("last_name", width=140)
        self.tree.column("role", width=120, anchor="center") # Aumentado para cargos
        self.tree.column("initial_grade", width=80, anchor="center")
        self.tree.column("activated", width=90, anchor="center")
        self.tree.column("device_count", width=90, anchor="center")
        self.tree.column("activated_at", width=160)

        self.tree.tag_configure("ok", background=self.colors["ok_soft"])
        self.tree.tag_configure("pending", background=self.colors["pending_soft"])

        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.tree.grid(row=3, column=0, columnspan=5, sticky="nsew", pady=(8, 0))
        scrollbar.grid(row=3, column=5, sticky="ns", pady=(8, 0))

        actions = ttk.Frame(parent, style="Toolbar.TFrame")
        actions.grid(row=4, column=0, columnspan=5, sticky="ew", pady=(8, 0))
        self.refresh_btn = ttk.Button(actions, text="Refrescar todo", style="Ghost.TButton", command=self._refresh_all)
        self.refresh_btn.pack(side="left")
        self.edit_btn = ttk.Button(actions, text="Editar", style="Ghost.TButton", command=self._open_edit_dialog)
        self.edit_btn.pack(side="left", padx=(8, 0))
        self.delete_btn = ttk.Button(actions, text="Eliminar", style="Ghost.TButton", command=self._delete_user)
        self.delete_btn.pack(side="left", padx=(8, 0))
        self.manage_devices_btn = ttk.Button(actions, text="Gestionar Dispositivos", style="Ghost.TButton", command=self._open_device_manager)
        self.manage_devices_btn.pack(side="left", padx=(8, 0))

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
        dialog.transient(self.root)
        dialog.grab_set()

        frame = ttk.Frame(dialog, padding=20, style="App.TFrame")
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text=f"Gestión de Sesiones Remotas", style="Section.TLabel").pack(anchor="w")
        ttk.Label(frame, text="Eliminar un dispositivo cerrará la sesión en ese equipo.", style="Muted.TLabel").pack(anchor="w", pady=(0, 15))

        columns = ("id", "name", "uuid", "auth", "date")
        tree = ttk.Treeview(frame, columns=columns, show="headings", height=8)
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

        tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")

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
        ttk.Button(btn_row, text="ELIMINAR DISPOSITIVO", style="Accent.TButton", command=delete_device).pack(side="right")

        refresh_devices()

    def _on_mousewheel(self, event):
        # Existing mousewheel logic...
        pass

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
        ttk.Label(parent, text="Detalle de usuario", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(parent, text="Usa este panel para generar o reactivar codigos de usuario.", style="PageMuted.TLabel").pack(
            anchor="w", pady=(0, 8)
        )

        card = ttk.Frame(parent, padding=16, style="Panel.TFrame")
        card.pack(fill="x")

        self._detail_line(card, "ID", self.selected_id_var, 0)

        # --- LÍNEA DE UID CON BOTÓN COPIAR ---
        uid_frame = ttk.Frame(card, style="Row.TFrame")
        uid_frame.grid(row=1, column=0, columnspan=2, sticky="ew")
        ttk.Label(uid_frame, text="UID", style="Muted.TLabel").pack(side="left")
        ttk.Label(uid_frame, textvariable=self.selected_uid_var).pack(side="left", padx=(12, 0))
        btn_copy_uid = ttk.Button(uid_frame, text="📋", width=3, style="Ghost.TButton",
                                 command=lambda: self._copy_to_clipboard(self.selected_uid_var.get(), "UID"))
        btn_copy_uid.pack(side="right")
        self._tooltip_manager.bind(btn_copy_uid, "Copiar UID al portapapeles")

        self._detail_line(card, "DNI", self.selected_dni_var, 2)
        self._detail_line(card, "Nombre", self.selected_first_name_var, 3)
        self._detail_line(card, "Apellido", self.selected_last_name_var, 4)
        self._detail_line(card, "Rol", self.selected_role_var, 5)
        self._detail_line(card, "Grado inicial", self.selected_grade_var, 6)
        self._detail_line(card, "Cuenta activa", self.selected_account_var, 7, FIELD_DESCRIPTIONS.get("Cuenta activa"))
        self._detail_line(card, "Dispositivo activado", self.selected_active_var, 8, FIELD_DESCRIPTIONS.get("Dispositivo activado"))
        self._detail_line(card, "FCM activo", self.selected_fcm_var, 9, FIELD_DESCRIPTIONS.get("FCM activo"))
        self._detail_line(card, "FCM actualizado", self.selected_fcm_updated_at_var, 10, FIELD_DESCRIPTIONS.get("FCM actualizado"))
        self._detail_line(card, "FCM antiguedad", self.selected_fcm_age_var, 11, FIELD_DESCRIPTIONS.get("FCM antiguedad"))
        self._detail_line(card, "FCM error", self.selected_fcm_error_var, 12, FIELD_DESCRIPTIONS.get("FCM error"))
        self._detail_line(card, "Device ID", self.selected_device_var, 13, FIELD_DESCRIPTIONS.get("Device ID"))
        self._detail_line(card, "Dispositivos registrados", self.selected_device_count_var, 14, FIELD_DESCRIPTIONS.get("Dispositivos registrados"))
        self._detail_line(card, "Fecha activacion", self.selected_activated_at_var, 15)

        button_row = ttk.Frame(parent, style="App.TFrame")
        button_row.pack(fill="x", pady=(8, 0))
        self.generate_btn = ttk.Button(
            button_row,
            text="Generar QR de Usuario",
            style="Accent.TButton",
            command=self._generate_code,
        )
        self.generate_btn.pack(side="left")
        self.clear_btn = ttk.Button(button_row, text="Limpiar QR", style="Ghost.TButton", command=self._clear_qr)
        self.clear_btn.pack(side="left", padx=(8, 0))

        ttk.Frame(parent, height=1, style="App.TFrame").pack(fill="x", pady=12)

        ttk.Label(parent, text="QR de Activacion de Usuario", style="PageSection.TLabel").pack(anchor="w")
        qr_card = ttk.Frame(parent, padding=16, style="Panel.TFrame")
        qr_card.pack(fill="both", expand=True)

        # --- SECCIÓN DE CÓDIGO CON BOTÓN COPIAR ---
        code_header = ttk.Frame(qr_card, style="App.TFrame")
        code_header.pack(fill="x")
        ttk.Label(code_header, text="Codigo", style="Muted.TLabel").pack(side="left")
        btn_copy_code = ttk.Button(code_header, text="📋 Copiar para WhatsApp", width=18, style="Ghost.TButton",
                                  command=self._copy_activation_package)
        btn_copy_code.pack(side="right")
        self._tooltip_manager.bind(btn_copy_code, "Copia el UID y el Código en un solo mensaje para enviar.")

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
        self.qr_label = tk.Label(qr_card, background=self.colors["card"], foreground=self.colors["muted"])
        self.qr_label.pack(anchor="w", pady=(4, 0))
        self._clear_qr()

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
            text="Panel de Activación Táctica",
            anchor="w",
            fill="#FFFFFF",
            font=self.fonts["display"],
        )
        canvas.create_text(
            24,
            50,
            text="SISTEMA ÁNGEL GUARDIÁN - IDENTIDAD AGROTÉCNICA",
            anchor="w",
            fill=self.colors["header_subtext"],
            font=self.fonts["small"],
        )

    def _detail_line(
        self, parent: ttk.Frame, label: str, var: tk.StringVar, row: int, description: Optional[str] = None
    ) -> None:
        label_frame = ttk.Frame(parent, style="Row.TFrame")
        label_frame.grid(row=row, column=0, sticky="w")
        
        ttk.Label(label_frame, text=label, style="Muted.TLabel").pack(side="left")
        
        if description:
            help_icon = tk.Label(
                label_frame,
                text="?",
                font=("Segoe UI", 9, "bold"),
                foreground=self.colors["accent_dark"],
                background=self.colors["card"],
                width=2,
                cursor="hand2",
            )
            help_icon.pack(side="left", padx=(4, 0))
            self._tooltip_manager.bind(help_icon, description, delay=300)
        
        ttk.Label(parent, textvariable=var).grid(row=row, column=1, sticky="w", padx=(12, 0))
        parent.columnconfigure(1, weight=1)

    def _bind_events(self) -> None:
        self.tree.bind("<<TreeviewSelect>>", self._on_select_user)
        self.tree.bind("<Double-1>", lambda _e: self._generate_code())
        self.search_var.trace_add("write", lambda *_: self._render_user_list())
        self.search_field_var.trace_add("write", lambda *_: self._render_user_list())
        self.filter_var.trace_add("write", lambda *_: self._render_user_list())
        self.role_var.trace_add("write", lambda *_: self._toggle_grade_field())
        self.base_url_var.trace_add("write", lambda *_: self._schedule_server_qr_refresh())
        self.server_qr_url_var.trace_add("write", lambda *_: self._schedule_server_qr_refresh())
        self.server_profile_var.trace_add("write", lambda *_: self._on_server_profile_selected())
        self.personal_maestros_url_var.trace_add("write", lambda *_: self._on_profile_url_change("personal_maestros"))
        self.estudiantes_url_var.trace_add("write", lambda *_: self._on_profile_url_change("estudiantes"))
        self.familias_url_var.trace_add("write", lambda *_: self._on_profile_url_change("familias"))
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _toggle_grade_field(self) -> None:
        role = self.role_var.get().strip().lower()
        is_student = role == "estudiante"
        is_personal = role == "personal"

        # Lógica para Estudiantes (Grado)
        self.grade_entry.configure(state="normal" if is_student else "disabled")
        if is_student:
            self.grade_label.grid()
            self.grade_entry.grid()
            self.grade_counter_label.grid()
            self.grade_hint.grid()
        else:
            self.grade_label.grid_remove()
            self.grade_entry.grid_remove()
            self.grade_counter_label.grid_remove()
            self.grade_hint.grid_remove()
            self.grade_var.set("")

        # Lógica para Personal (Cargo/Rank)
        if is_personal:
            self.rank_label.grid()
            self.rank_combo.grid()
        else:
            self.rank_label.grid_remove()
            self.rank_combo.grid_remove()

    def _profile_key_from_label(self, label: str) -> str:
        return self.server_profile_label_to_key.get(label, "personal_maestros")

    def _profile_url(self, profile_key: str) -> str:
        if profile_key == "personal_maestros":
            url = self.personal_maestros_url_var.get().strip()
            if url == "Ej. http://192.168.1.100:8000":
                return ""
            return url
        if profile_key == "estudiantes":
            url = self.estudiantes_url_var.get().strip()
            if url == "Ej. http://192.168.1.101:8000":
                return ""
            return url
        if profile_key == "familias":
            url = self.familias_url_var.get().strip()
            if url == "Ej. http://192.168.1.102:8000":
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
        if not local_ip:
            messagebox.showwarning(
                "IP no encontrada",
                "No se pudo detectar la IP local. Asegúrate de que la computadora esté conectada a la red y vuelve a intentarlo.",
            )
            return
        self.server_qr_url_var.set(f"http://{local_ip}:8000")
        self._refresh_server_qr(force=True)

    # -------------------- Settings --------------------
    def _save_settings(self) -> None:
        try:
            refresh_seconds = int(self.refresh_seconds_var.get().strip())
        except ValueError:
            refresh_seconds = DEFAULT_REFRESH_SECONDS
        if refresh_seconds <= 0:
            refresh_seconds = DEFAULT_REFRESH_SECONDS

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
        )
        save_settings(settings)
        self._settings = settings
        self.api.set_base_url(settings.base_url)
        self._refresh_server_qr(force=True)
        self._set_status("Configuracion guardada.")

    def _on_close(self) -> None:
        self._save_settings()
        self._cancel_server_qr_refresh()
        self._tooltip_manager.destroy()
        self._cancel_initial_connection_attempts()
        self.root.destroy()

    def _toggle_auto_refresh(self) -> None:
        if self.auto_refresh_var.get():
            self._schedule_auto_refresh()
        else:
            self._cancel_auto_refresh()

    # -------------------- Background tasks --------------------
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
        if set_status:
            self._set_status(label)
        if disable_buttons:
            self._set_buttons_state("disabled")

        def task() -> None:
            try:
                result = func()
            except Exception as exc:  # pragma: no cover - UI feedback
                self.root.after(
                    0,
                    lambda exc=exc: self._on_task_error(
                        label,
                        exc,
                        on_error=on_error,
                        show_error=show_error,
                        disable_buttons=disable_buttons,
                    ),
                )
                return
            self.root.after(
                0,
                lambda: self._on_task_success(
                    label,
                    result,
                    on_success,
                    disable_buttons=disable_buttons,
                    set_status=set_status,
                ),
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
            on_success(result)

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

        error_msg = str(exc)
        self._set_status(f"{label} - Error")
        self._log(error_msg, level="ERROR") # Loguear siempre el error en la barra de estado

        if on_error:
            on_error(exc)

        # SOLO mostrar ventana de error si no es un refresco automático
        if show_error:
            messagebox.showerror("Error", error_msg)

    def _set_buttons_state(self, state: str) -> None:
        for btn in (self.refresh_btn, self.edit_btn, self.delete_btn, self.generate_btn, self.clear_btn, self.manage_devices_btn):
            btn.configure(state=state)

    def _set_status(self, text: str) -> None:
        self.status_var.set(text)

    # -------------------- Actions --------------------
    def _manual_connection_refresh(self) -> None:
        self._test_connection(on_success=self._refresh_all)

    def _test_connection(self, silent: bool = False, on_success=None, on_error=None) -> None:
        def task():
            self.api.set_base_url(self.base_url_var.get().strip())
            self.api.test_connection()
            return True

        def _success(_):
            self.connection_var.set("Conectado")
            self._save_successful_ip()  # ← Guardar IP exitosa
            if on_success:
                on_success()

        def _error(_exc: Exception) -> None:
            self.connection_var.set("Desconectado")
            if on_error:
                on_error(_exc)

        self._run_task(
            "Probando conexion",
            task,
            on_success=_success,
            on_error=_error,
            show_error=not silent,
            disable_buttons=not silent,
            set_status=True,
        )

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

        def task():
            payload = {
                "dni": dni,
                "first_name": first_name,
                "last_name": last_name,
                "role": role,
                "initial_grade": grade,
                "rank": self.rank_var.get() if role == "personal" else None
            }
            return self.api.post("/api/users", payload)

        def on_success(response):
            user_id = response.get("data", {}).get("user_id")
            if not user_id:
                raise RuntimeError("Respuesta sin user_id")
            self.dni_var.set("")
            self.first_name_var.set("")
            self.last_name_var.set("")
            self.grade_var.set("")
            self._refresh_user(user_id)

        self._run_task("Creando usuario", task, on_success)

    def _refresh_user(self, user_id: int) -> None:
        def task():
            return self.api.get(f"/api/users/{user_id}")

        def on_success(response):
            data = response.get("data", {})
            if not data:
                return
            self._users[user_id] = data
            self._render_user_list()
            if self._selected_user_id() == user_id:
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

        self._run_task("Actualizando lista", task, on_success, on_error=on_error, show_error=not silent)

    def _generate_code(self) -> None:
        user_id = self._selected_user_id() or self._last_selected_user_id
        if user_id is None:
            messagebox.showinfo("Seleccionar", "Selecciona un usuario en la lista o panel de detalles.")
            return

        user = self._users.get(user_id, {})
        if user.get("activated"):
            confirm = messagebox.askyesno(
                "Usuario activado",
                "Este usuario ya esta activado. Deseas generar un nuevo QR?",
            )
            if not confirm:
                return

        def task():
            return self.api.post(f"/api/users/{user_id}/activation", {})

        def on_success(response):
            data = response.get("data", {})
            code = data.get("code")
            expires = data.get("expires_at", "-")
            if not code:
                raise RuntimeError("Respuesta sin codigo")

            uid = str(user.get("uid") or "").strip()
            qr_data = build_activation_qr_data(uid, code)

            self.code_var.set(code)
            self._set_qr_expiration(expires)
            self.qr_data_var.set(qr_data)
            self._render_qr(qr_data)

        self._run_task("Generando codigo", task, on_success)

    def _clear_qr(self) -> None:
        self.code_var.set("-")
        self._stop_qr_countdown()
        self.expires_var.set("-")
        self.qr_data_var.set("-")
        self.qr_label.configure(image="", text="Sin QR disponible")
        self.qr_label.image = None
        self._qr_photo = None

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
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def _update_qr_countdown(self) -> None:
        if not self._qr_expires_at:
            self.expires_var.set("-")
            return
        now = datetime.now(timezone.utc)
        remaining = int((self._qr_expires_at - now).total_seconds())
        if remaining <= 0:
            self.expires_var.set("Expirado")
            self._qr_expires_at = None
            self._qr_countdown_job = None
            return
        minutes, seconds = divmod(remaining, 60)
        self.expires_var.set(f"{minutes:02d}:{seconds:02d}")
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
        dialog.resizable(False, False)

        dni_var = tk.StringVar(value=user.get("dni", ""))
        first_name_var = tk.StringVar(value=user.get("first_name", ""))
        last_name_var = tk.StringVar(value=user.get("last_name", ""))
        role_var = tk.StringVar(value=user.get("role", "estudiante"))
        grade_var = tk.StringVar(value=str(user.get("initial_grade") or ""))
        active_var = tk.BooleanVar(value=bool(user.get("active", True)))

        ttk.Label(dialog, text="DNI").grid(row=0, column=0, sticky="w", padx=12, pady=(12, 0))
        ttk.Entry(dialog, textvariable=dni_var, width=22).grid(row=1, column=0, padx=12)

        ttk.Label(dialog, text="Nombre").grid(row=2, column=0, sticky="w", padx=12, pady=(8, 0))
        ttk.Entry(dialog, textvariable=first_name_var, width=22).grid(row=3, column=0, padx=12)

        ttk.Label(dialog, text="Apellido").grid(row=4, column=0, sticky="w", padx=12, pady=(8, 0))
        ttk.Entry(dialog, textvariable=last_name_var, width=22).grid(row=5, column=0, padx=12)

        ttk.Label(dialog, text="Rol").grid(row=6, column=0, sticky="w", padx=12, pady=(8, 0))
        role_combo = ttk.Combobox(
            dialog,
            textvariable=role_var,
            values=["estudiante", "personal", "familiar"],
            state="readonly",
        )
        role_combo.grid(row=7, column=0, padx=12)

        ttk.Label(dialog, text="Año inicial").grid(row=8, column=0, sticky="w", padx=12, pady=(8, 0))
        grade_container = ttk.Frame(dialog)
        grade_container.grid(row=9, column=0, sticky="w", padx=12)

        grade_entry = ttk.Entry(grade_container, textvariable=grade_var, width=8)
        grade_entry.pack(side="left")

        # --- NUEVO: EDITAR CARGO v7.1.4 ---
        ttk.Label(dialog, text="Cargo (Solo Personal)").grid(row=10, column=0, sticky="w", padx=12, pady=(8, 0))
        edit_rank_var = tk.StringVar(value=user.get("rank", "Maestro"))
        edit_rank_combo = ttk.Combobox(dialog, textvariable=edit_rank_var, state="readonly", values=["Director", "Vicedirector", "Maestro", "Preceptor", "Portero", "Administrativo", "Seguridad", "Mantenimiento"])
        edit_rank_combo.grid(row=11, column=0, padx=12)

        edit_counter_var = tk.StringVar(value=f"{len(grade_var.get())}/3")
        edit_counter_label = ttk.Label(grade_container, textvariable=edit_counter_var, style="Muted.TLabel")
        edit_counter_label.pack(side="left", padx=4)

        def toggle_grade(*_args):
            role_val = role_var.get().strip().lower()
            is_student = role_val == "estudiante"
            is_personal = role_val == "personal"

            grade_entry.configure(state="normal" if is_student else "disabled")
            edit_rank_combo.configure(state="readonly" if is_personal else "disabled")

            if not is_student:
                grade_var.set("")

            # Lógica de conteo para edición
            val = grade_var.get().upper()
            if len(val) > 3:
                val = val[:3]
                grade_var.set(val)
            edit_counter_var.set(f"{len(val)}/3")

        role_combo.bind("<<ComboboxSelected>>", toggle_grade)
        grade_var.trace_add("write", toggle_grade)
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

        ttk.Button(dialog, text="Guardar", style="Accent.TButton", command=save).grid(
            row=11, column=0, padx=12, pady=12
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

    def _copy_to_clipboard(self, text: str, label: str) -> None:
        """Copia un texto al portapapeles y notifica al usuario."""
        if not text or text == "-":
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._set_status(f"✅ {label} copiado al portapapeles.")

    def _copy_activation_package(self) -> None:
        """Copia UID y Código formateados para enviar por WhatsApp."""
        uid = self.selected_uid_var.get()
        code = self.code_var.get()
        name = self.selected_first_name_var.get()

        if not uid or uid == "-" or not code or code == "-":
            messagebox.showwarning("Sin datos", "Genere un código de activación primero.")
            return

        message = (
            f"🛡️ *Ángel Guardián: Activación*\n\n"
            f"Hola {name}, para activar tu App utiliza estos datos:\n\n"
            f"🆔 *UID:* `{uid}`\n"
            f"🔑 *Código:* `{code}`\n\n"
            f"Recuerda que el código expira en 5 minutos."
        )

        self.root.clipboard_clear()
        self.root.clipboard_append(message)
        self._set_status("✅ Mensaje de activación copiado para WhatsApp.")
        messagebox.showinfo("WhatsApp Ready", "Se ha copiado un mensaje formateado con el UID y el Código.")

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
            return dt_local.strftime("%d/%m/%y %H:%M:%S")
        except Exception:
            return value

    def _populate_selected(self, user_id: int) -> None:
        self._last_selected_user_id = user_id # Actualizar rastro
        user = self._users.get(user_id, {})
        self.selected_id_var.set(str(user.get("user_id", "-")))
        self.selected_uid_var.set(user.get("uid", "-"))
        self.selected_dni_var.set(user.get("dni", "-"))
        self.selected_first_name_var.set(user.get("first_name", "-"))
        self.selected_last_name_var.set(user.get("last_name", "-"))
        self.selected_role_var.set(user.get("role", "-"))
        grade = user.get("initial_grade")
        self.selected_grade_var.set(str(grade) if grade is not None else "-")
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

        if user.get("activated"):
            self._clear_qr()
            self._set_status("Dispositivo vinculado correctamente.")
        else:
            self._set_status("Usuario activo en BD. Esperando vinculación de App móvil.")

    def _selected_user_id(self) -> Optional[int]:
        selection = self.tree.selection()
        if not selection:
            return None
        item_id = selection[0]
        values = self.tree.item(item_id, "values")
        if not values:
            return None
        try:
            return int(values[0])
        except (TypeError, ValueError):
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

        for u in self._users.values():
            if (u.get("role") or "").lower() == "personal" and not u.get("is_gatillador"):
                label = f"{u.get('name')} (ID: {u.get('user_id')})"
                staff_members.append(label)
                self._staff_id_map[label] = u.get("user_id")

        self.staff_combo["values"] = sorted(staff_members)
        if staff_members:
            self._set_status(f"Detectados {len(staff_members)} miembros de personal para asignar.")
        else:
            self._set_status("No hay personal disponible para nuevos gatilladores.")

    def _promote_staff_to_gatillador(self) -> None:
        label = self.staff_selector_var.get()
        user_id = self._staff_id_map.get(label)
        password = self.gat_pass_var.get().strip()
        cargo = self.gat_rank_var.get()

        if not user_id:
            messagebox.showwarning("Selección", "Seleccione un miembro del personal de la lista.")
            return
        if not password:
            messagebox.showwarning("Contraseña", "Debe definir una contraseña táctica.")
            return

        def task():
            # v7.1.2: El rol técnico se mantiene como 'personal' para no romper FCM/Filtros.
            # El cargo (Director, etc) se guarda en la nueva columna 'rank'.
            return self.api.patch(f"/api/users/{user_id}", {
                "is_gatillador": True,
                "password": password,
                "rank": cargo
            })

        def success(_):
            self.gat_pass_var.set("")
            self.staff_selector_var.set("")
            self._refresh_all()
            messagebox.showinfo("Éxito", f"Privilegios otorgados. El usuario ahora es {cargo} con acceso Táctico.")

        self._run_task("Promoviendo personal", task, success)

    def _set_emission_status(self, authorized: bool) -> None:
        """Habilita o Bloquea el envío de alertas FCM para el gatillador seleccionado."""
        selection = self.gat_tree.selection()
        if not selection:
            messagebox.showwarning("Selección", "Seleccione un gatillador de la lista inferior.")
            return

        user_id = int(self.gat_tree.item(selection[0], "values")[0])
        user = self._users.get(user_id)

        # Un gatillador puede tener varios dispositivos, autorizamos el más reciente por simplicidad
        # o todos si la API lo soporta. En este ecosistema es por dispositivo (device_id).
        device_id = user.get("device_id")

        if not device_id:
            messagebox.showwarning("Sin Dispositivo", "Este usuario no tiene un dispositivo vinculado aún. Debe activar la App móvil primero.")
            return

        def task():
            return self.api.authorize_device_gatillador(device_id, authorized)

        def success(_):
            self._refresh_all()
            msg = "ENVÍO HABILITADO" if authorized else "ENVÍO BLOQUEADO"
            self._set_status(f"Estado de {user.get('name')}: {msg}")
            messagebox.showinfo("Control Táctico", f"Permisos de emisión actualizados: {msg}")

        self._run_task("Cambiando autorización", task, success)

    def _render_user_list(self) -> None:
        search = self.search_var.get().strip().lower()
        search_field = self.search_field_var.get()
        filter_mode = self.filter_var.get()

        self.tree.delete(*self.tree.get_children())
        self.gat_tree.delete(*self.gat_tree.get_children())
        self._rows.clear()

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

            # --- ÁRBOL 1: TODOS LOS USUARIOS ---
            activated = bool(user.get("activated"))
            display_role = user.get("rank") or user.get("role", "-") # v7.1.4: Mostrar cargo si existe
            row_values = (
                user.get("user_id", "-"),
                user.get("uid", "-"),
                user.get("first_name", "-"),
                user.get("last_name", "-"),
                display_role,
                user.get("initial_grade") or "-",
                "Si" if activated else "No",
                str(user.get("device_count")) if user.get("device_count") is not None else "-",
                self._format_timestamp_local(user.get("activated_at")),
            )
            tag = "ok" if activated else "pending"
            row_id = self.tree.insert("", "end", values=row_values, tags=(tag,))
            self._rows[user.get("user_id")] = row_id

            # --- ÁRBOL 2: GATILLADORES ACTIVOS ---
            if user.get("is_gatillador"):
                status_text = "🟢 AUTORIZADO" if user.get("is_authorized_gatillador") else "🔴 BLOQUEADO"
                gat_values = (
                    user.get("user_id"),
                    user.get("name"),
                    user.get("role"),
                    status_text,
                    user.get("device_count") or "0",
                    user.get("activated_at") or "Sin Actividad"
                )
                self.gat_tree.insert("", "end", values=gat_values)

        # Al terminar de renderizar, actualizamos el selector de personal
        self._refresh_staff_list()

    def _render_qr(self, qr_data: str) -> None:
        try:
            self._qr_photo = build_qr_photo(qr_data)
        except Exception as exc:
            self._qr_photo = None
            self.qr_label.configure(image="", text="No se pudo generar el QR")
            self.qr_label.image = None
            self._set_status(f"Error generando QR: {exc}")
            return

        self.qr_label.configure(image=self._qr_photo, text="")
        self.qr_label.image = self._qr_photo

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
        if self._discovery_in_progress:
            return

        def discover_in_thread():
            self._discovery_in_progress = True
            try:
                logger.info("Starting beacon discovery...")
                self.root.after(0, lambda: self._set_status("Descubriendo servidor..."))
                ip = BeaconListener.discover_ip(timeout=BEACON_DISCOVERY_TIMEOUT)
            except Exception as e:
                logger.error(f"Error in beacon discovery: {e}")
                self.root.after(0, self._apply_beacon_fallback)
                self._discovery_in_progress = False
                return

            self._discovery_in_progress = False
            if ip:
                self.root.after(0, lambda ip=ip: self._apply_discovered_server(ip))
                return

            self.root.after(0, self._apply_beacon_fallback)

        # Si ya estamos conectados, no necesitamos redescubrir IP a menos que se pida
        if self.connection_var.get() == "Conectado" and self._initial_connection_completed:
            return

        # Ejecutar en thread daemon para no bloquear
        thread = threading.Thread(target=discover_in_thread, daemon=True)
        thread.start()

    def _apply_discovered_server(self, ip: str) -> None:
        logger.info("Beacon discovered: %s", ip)
        discovered_url = f"http://{ip}:8000"
        if self.use_localhost_var.get():
            self.base_url_var.set(DEFAULT_LOCALHOST_URL)
            self.api.set_base_url(DEFAULT_LOCALHOST_URL)
        else:
            self.base_url_var.set(discovered_url)
            self.api.set_base_url(discovered_url)
            self._settings.base_url = discovered_url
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
        # Intentar usar última IP conocida
        last_ip = self._settings.last_known_ip or ""
        if last_ip:
            logger.warning("Beacon not found. Trying last known IP: %s", last_ip)
            fallback_url = f"http://{last_ip}:8000"
            if self.use_localhost_var.get():
                self.base_url_var.set(DEFAULT_LOCALHOST_URL)
                self.api.set_base_url(DEFAULT_LOCALHOST_URL)
            else:
                self.base_url_var.set(fallback_url)
                self.api.set_base_url(fallback_url)
                self._settings.base_url = fallback_url
            self.server_qr_url_var.set(fallback_url)
            self._settings.server_qr_url = fallback_url
            self._settings.discovered_ip = ""
            self.discovered_ip_var.set(f"{last_ip} (guardada)")
            save_settings(self._settings)
            self._set_status(f"Usando IP guardada: {last_ip}")
            if not self._initial_connection_completed:
                self._attempt_initial_connection()

            # REINTENTO PROGRAMADO: Si seguimos desconectados, volver a buscar beacon en 30s
            if self.connection_var.get() == "Desconectado":
                self.root.after(30000, self._discover_beacon)
            return
        
        # Si no hay última IP, usar fallback hardcodeado
        logger.warning("Beacon not found, no last known IP. Using fallback: %s", BEACON_FALLBACK_IP)
        fallback_url = f"http://{BEACON_FALLBACK_IP}:8000"
        if self.use_localhost_var.get():
            self.base_url_var.set(DEFAULT_LOCALHOST_URL)
            self.api.set_base_url(DEFAULT_LOCALHOST_URL)
        else:
            self.base_url_var.set(fallback_url)
            self.api.set_base_url(fallback_url)
            self._settings.base_url = fallback_url
        self.server_qr_url_var.set(fallback_url)
        self._settings.server_qr_url = fallback_url
        self._settings.discovered_ip = ""
        self.discovered_ip_var.set("-")
        save_settings(self._settings)
        self._set_status(f"Usando IP respaldo: {BEACON_FALLBACK_IP}")
        if not self._initial_connection_completed:
            self._attempt_initial_connection()

        # REINTENTO PROGRAMADO: Si seguimos desconectados, volver a buscar beacon en 30s
        if self.connection_var.get() == "Desconectado":
            self.root.after(30000, self._discover_beacon)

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
        ttk.Label(frame, text="Actividad reciente", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(frame, text="Historial completo de eventos y errores del sistema.", style="PageMuted.TLabel").pack(anchor="w", pady=(0, 12))

        self.log_text = scrolledtext.ScrolledText(
            frame,
            height=15,
            wrap="word",
            font=self.fonts["mono"],
            background=self.colors["log_bg"],
            foreground=self.colors["log_fg"],
            insertbackground=self.colors["log_fg"],
            relief="flat",
            borderwidth=0,
            state="disabled",
        )
        self.log_text.pack(fill="both", expand=True)

    def _configure_logging(self) -> None:
        handler = TkLogHandler(self.log_text)
        formatter = logging.Formatter("[%(levelname)s] %(message)s")
        handler.setFormatter(formatter)
        logging.getLogger().addHandler(handler)
        logging.getLogger(__name__).info("Interfaz grafica lista.")
