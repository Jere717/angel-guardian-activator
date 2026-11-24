from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk


FONT_FAMILIES = (
    "Segoe UI",
    "Aptos",
    "Arial",
    "Inter",
    "Noto Sans",
    "DejaVu Sans",
)
MONO_FONT_FAMILIES = (
    "Cascadia Mono",
    "JetBrains Mono",
    "Consolas",
    "DejaVu Sans Mono",
    "Courier New",
)
TYPE_SCALE = {
    "display": 20,
    "title": 14,
    "section": 12,
    "body": 10,
    "small": 9,
}


def _pick_font(available: set[str], candidates: list[str], fallback: str) -> str:
    for name in candidates:
        if name in available:
            return name
    return fallback


def _build_fonts(root: tk.Tk) -> dict[str, tuple]:
    available = set(tkfont.families(root))
    default_font = tkfont.nametofont("TkDefaultFont", root=root).actual("family")
    ui_font = _pick_font(available, list(FONT_FAMILIES), default_font)
    mono_font = _pick_font(available, list(MONO_FONT_FAMILIES), default_font)

    return {
        "display": (ui_font, TYPE_SCALE["display"], "bold"),
        "title": (ui_font, TYPE_SCALE["title"], "bold"),
        "section": (ui_font, TYPE_SCALE["section"], "bold"),
        "body": (ui_font, TYPE_SCALE["body"]),
        "body_bold": (ui_font, TYPE_SCALE["body"], "bold"),
        "small": (ui_font, TYPE_SCALE["small"]),
        "small_bold": (ui_font, TYPE_SCALE["small"], "bold"),
        "mono": (mono_font, TYPE_SCALE["small"]),
    }


def _configure_panel_style(style: ttk.Style, name: str, background: str, border: str) -> None:
    style.configure(
        name,
        background=background,
        relief="solid",
        borderwidth=1,
        bordercolor=border,
        lightcolor=border,
        darkcolor=border,
    )


def apply_theme(style: ttk.Style, root: tk.Tk) -> tuple[dict, dict]:
    fonts = _build_fonts(root)
    # --- Identidad clara de activación ---
    colors = {
        "bg": "#F5F7FA",
        "card": "#FFFFFF",
        "card_alt": "#F8FAFC",
        "card_hover": "#F1F5F9",
        "border": "#E2E8F0",
        "border_dark": "#CBD5E1",
        "text": "#172B45",
        "muted": "#64748B",
        "brand_blue": "#2563EB",
        "brand_blue_light": "#60A5FA",
        "brand_orange": "#EA8A32",
        "accent": "#EA8A32",
        "accent_dark": "#C45E0B",
        "accent_soft": "#FFF4E8",
        "accent_tint": "#FFE3C2",
        "accent_glow": "#F5A24A",
        "activation": "#F59E0B",
        "activation_soft": "#FFF7ED",
        "academic_active": "#0284C7",
        "academic_soft": "#E0F2FE",
        "academic_dark": "#075985",
        "warning_outdated": "#CA8A04",
        "warning_soft": "#FEF9C3",
        "warning_dark": "#854D0E",
        "danger_legacy": "#DC2626",
        "danger_soft": "#FEE2E2",
        "danger_dark": "#B91C1C",
        "success_promoted": "#16A34A",
        "success_soft": "#DCFCE7",
        "success_dark": "#166534",
        "personal": "#7C3AED",
        "personal_light": "#F5F3FF",
        "estudiantes": "#2563EB",
        "estudiantes_light": "#EFF6FF",
        "familiar": "#16A34A",
        "familiar_light": "#F0FDF4",
        "all": "#1E293B",
        "success": "#16A34A",
        "warning": "#D97706",
        "danger": "#DC2626",
        "info": "#0EA5E9",
        "neutral": "#64748B",
        "header_start": "#18253A",
        "header_end": "#263A55",
        "header_orb_1": "#3A4B66",
        "header_orb_2": "#405875",
        "header_subtext": "#E7EEF7",
        "nav_bg": "#F8F9FB",
        "nav_active": "#FFFFFF",
        "nav_active_fg": "#C45E0B",
        "nav_inactive": "transparent",
        "nav_inactive_fg": "#64748B",
        "input_bg": "#FFFFFF",
        "ok_soft": "#DCFCE7",
        "pending_soft": "#FEF3C7",
        "tooltip_bg": "#1E293B",
        "tooltip_fg": "#FFFFFF",
        "tooltip_border": "#EA7A16",
        "log_bg": "#FFFFFF",
        "log_fg": "#1E293B",
    }

    style.theme_use("clam")
    root.option_add("*TCombobox*Listbox.background", colors["input_bg"])
    root.option_add("*TCombobox*Listbox.foreground", colors["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", colors["accent_tint"])
    root.option_add("*TCombobox*Listbox.selectForeground", colors["text"])
    root.option_add("*Text.background", colors["log_bg"])
    root.option_add("*Text.foreground", colors["log_fg"])
    root.option_add("*Text.insertBackground", colors["accent_dark"])
    root.option_add("*Text.selectBackground", colors["accent_tint"])
    root.option_add("*Text.selectForeground", colors["text"])
    root.option_add("*Listbox.background", colors["input_bg"])
    root.option_add("*Listbox.foreground", colors["text"])
    root.option_add("*Listbox.selectBackground", colors["accent_tint"])
    root.option_add("*Listbox.selectForeground", colors["text"])
    root.option_add("*Toplevel.background", colors["bg"])
    style.configure("App.TFrame", background=colors["bg"])
    _configure_panel_style(style, "Panel.TFrame", colors["card"], colors["border"])
    _configure_panel_style(style, "ActivationCard.TFrame", colors["activation_soft"], colors["activation"])
    _configure_panel_style(style, "EstudianteCard.TFrame", colors["estudiantes_light"], colors["estudiantes"])
    _configure_panel_style(style, "PersonalCard.TFrame", colors["personal_light"], colors["personal"])
    _configure_panel_style(style, "FamiliarCard.TFrame", colors["familiar_light"], colors["familiar"])
    style.configure("Card.TFrame", background=colors["card"], relief="flat", borderwidth=0)
    style.configure("Toolbar.TFrame", background=colors["card"], relief="flat", borderwidth=0)
    style.configure("Subtle.TFrame", background=colors["card_alt"], relief="flat", borderwidth=0)
    style.configure("Activation.TFrame", background=colors["activation_soft"], relief="flat", borderwidth=0)
    style.configure("Row.TFrame", background=colors["card"], relief="flat", borderwidth=0)
    style.configure("Nav.TFrame", background=colors["nav_bg"])
    style.configure(
        "NavSection.TLabel",
        background=colors["nav_bg"],
        foreground=colors["muted"],
        font=fonts["body_bold"],
    )

    style.configure(
        "Nav.TButton",
        background=colors["nav_bg"],
        foreground=colors["nav_inactive_fg"],
        font=fonts["body_bold"],
        padding=(10, 8),
        borderwidth=0,
        anchor="w",
    )
    style.map(
        "Nav.TButton",
        background=[("active", colors["accent_tint"]), ("!active", colors["nav_bg"])],
        foreground=[("active", colors["accent_dark"]), ("!active", colors["nav_inactive_fg"])],
    )
    style.configure(
        "NavActive.TButton",
        background=colors["nav_active"],
        foreground=colors["nav_active_fg"],
        font=fonts["body_bold"],
        padding=(10, 8),
        borderwidth=0,
        anchor="w",
    )
    style.map(
        "NavActive.TButton",
        background=[("active", colors["nav_active"]), ("!active", colors["nav_active"])],
        foreground=[("active", colors["nav_active_fg"]), ("!active", colors["nav_active_fg"])],
    )

    _configure_panel_style(style, "HomeCard.TFrame", colors["card"], colors["border"])
    style.configure("HomeTitle.TLabel", background=colors["card"], foreground=colors["text"], font=fonts["title"])
    style.configure("HomeBody.TLabel", background=colors["card"], foreground=colors["muted"], font=fonts["body"])
    style.configure("CardTitle.TLabel", background=colors["card"], foreground=colors["text"], font=fonts["section"])
    style.configure("Step.TLabel", background=colors["card_alt"], foreground=colors["muted"], font=fonts["body_bold"], padding=(10, 7))
    style.configure("StepActive.TLabel", background=colors["accent_soft"], foreground=colors["accent_dark"], font=fonts["body_bold"], padding=(10, 7))
    style.configure("Activation.TLabel", background=colors["activation_soft"], foreground="#92400E", font=fonts["body_bold"], padding=(8, 4))
    style.configure(
        "QRCode.TFrame",
        background=colors["card"],
        relief="solid",
        borderwidth=1,
        bordercolor=colors["border_dark"],
        lightcolor=colors["border_dark"],
        darkcolor=colors["border_dark"],
    )
    style.configure("SuccessBadge.TLabel", background=colors["success_soft"], foreground=colors["success_dark"], font=fonts["body_bold"], padding=(8, 4))
    style.configure("NeutralBadge.TLabel", background=colors["card_alt"], foreground=colors["muted"], font=fonts["body_bold"], padding=(8, 4))
    style.configure("Credential.TLabel", background=colors["card"], foreground=colors["text"], font=fonts["display"])
    style.configure("Status.TLabel", background=colors["bg"], foreground=colors["muted"], font=fonts["small"])

    style.configure("Header.TLabel", background=colors["header_start"], foreground="#FFFFFF", font=fonts["display"])
    style.configure(
        "PageTitle.TLabel",
        background=colors["bg"],
        foreground=colors["text"],
        font=fonts["display"],
    )
    style.configure(
        "PageMuted.TLabel",
        background=colors["bg"],
        foreground=colors["muted"],
        font=fonts["small"],
    )
    style.configure(
        "PageSection.TLabel",
        background=colors["bg"],
        foreground=colors["text"],
        font=fonts["section"],
    )
    style.configure("Section.TLabel", background=colors["card"], foreground=colors["text"], font=fonts["section"])
    style.configure("Muted.TLabel", background=colors["card"], foreground=colors["muted"], font=fonts["small"])
    style.configure("TLabel", background=colors["card"], foreground=colors["text"], font=fonts["body"])
    style.configure(
        "TLabelframe",
        background=colors["card"],
        bordercolor=colors["border"],
        relief="solid",
        borderwidth=1,
    )
    style.configure(
        "TLabelframe.Label",
        background=colors["card"],
        foreground=colors["accent_dark"],
        font=fonts["body_bold"],
    )
    style.configure("TSeparator", background=colors["border"])

    style.configure(
        "TEntry",
        foreground=colors["text"],
        fieldbackground=colors["input_bg"],
        background=colors["input_bg"],
        bordercolor=colors["border"],
        lightcolor=colors["border"],
        darkcolor=colors["border"],
        insertcolor=colors["text"],
        padding=(8, 7),
        focusthickness=1,
        focuscolor=colors["accent"],
    )
    style.configure(
        "TButton",
        background=colors["card"],
        foreground=colors["text"],
        font=fonts["body_bold"],
        padding=(10, 7),
        bordercolor=colors["border"],
        focusthickness=1,
        focuscolor=colors["accent"],
    )
    style.map(
        "TButton",
        background=[("disabled", colors["card_alt"]), ("pressed", colors["accent_tint"]), ("active", colors["card_hover"])],
        foreground=[("disabled", colors["muted"]), ("pressed", colors["text"]), ("active", colors["text"])],
    )
    style.configure(
        "TCheckbutton",
        background=colors["card"],
        foreground=colors["text"],
        font=fonts["body"],
        padding=(3, 4),
        indicatorcolor=colors["card_alt"],
        focuscolor=colors["accent"],
    )
    style.map(
        "TCheckbutton",
        background=[("active", colors["card"])],
        foreground=[("disabled", colors["muted"])],
        indicatorcolor=[("selected", colors["accent"]), ("active", colors["card_hover"])],
    )
    style.configure(
        "TCombobox",
        foreground=colors["text"],
        fieldbackground=colors["input_bg"],
        background=colors["input_bg"],
        bordercolor=colors["border"],
        lightcolor=colors["border"],
        darkcolor=colors["border"],
        arrowsize=14,
        padding=(7, 6),
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", colors["input_bg"])],
        foreground=[("readonly", colors["text"])],
    )
    style.configure(
        "TRadiobutton",
        background=colors["card"],
        foreground=colors["text"],
        font=fonts["body"],
        padding=(3, 4),
        indicatorcolor=colors["card_alt"],
        focuscolor=colors["accent"],
    )
    style.map(
        "TRadiobutton",
        background=[("active", colors["card"])],
        foreground=[("disabled", colors["muted"])],
        indicatorcolor=[("selected", colors["accent"]), ("active", colors["card_hover"])],
    )

    style.configure(
        "Accent.TButton",
        background=colors["accent_dark"],
        foreground="#FFFFFF",
        font=fonts["body_bold"],
        padding=(12, 8),
        borderwidth=0,
    )
    style.map(
        "Accent.TButton",
        background=[("disabled", colors["border_dark"]), ("active", colors["accent_dark"]), ("!active", colors["accent_dark"])],
        foreground=[("active", "#FFFFFF"), ("!active", "#FFFFFF")],
    )
    style.configure(
        "Ghost.TButton",
        background=colors["card"],
        foreground=colors["accent_dark"],
        font=fonts["body_bold"],
        padding=(10, 7),
        borderwidth=1,
    )
    style.map(
        "Ghost.TButton",
        background=[("active", colors["accent_soft"]), ("!active", colors["card"])],
        foreground=[("active", colors["accent_dark"]), ("!active", colors["accent_dark"])],
    )

    style.configure(
        "Tertiary.TButton",
        background=colors["card"],
        foreground=colors["muted"],
        font=fonts["body_bold"],
        padding=(8, 6),
        borderwidth=0,
    )
    style.map(
        "Tertiary.TButton",
        background=[("disabled", colors["card"]), ("active", colors["card_hover"]), ("!active", colors["card"])],
        foreground=[("disabled", colors["neutral"]), ("active", colors["text"]), ("!active", colors["muted"])],
    )
    style.configure(
        "Danger.TButton",
        background=colors["danger_dark"],
        foreground="#FFFFFF",
        font=fonts["body_bold"],
        padding=(12, 8),
        borderwidth=0,
    )
    style.map(
        "Danger.TButton",
        background=[("disabled", colors["border_dark"]), ("pressed", colors["danger"]), ("active", colors["danger"])],
        foreground=[("disabled", colors["muted"]), ("pressed", "#FFFFFF"), ("active", "#FFFFFF")],
    )

    style.configure(
        "Treeview",
        background=colors["card"],
        fieldbackground=colors["card"],
        foreground=colors["text"],
        font=fonts["body"],
        rowheight=34,
        borderwidth=0,
    )
    style.configure(
        "Treeview.Heading",
        background=colors["card_alt"],
        foreground=colors["text"],
        font=fonts["small_bold"],
        relief="flat",
        padding=(8, 8),
    )
    style.map(
        "Treeview",
        background=[("selected", colors["accent_dark"])],
        foreground=[("selected", "#FFFFFF")],
    )
    style.configure(
        "Vertical.TScrollbar",
        background=colors["card_alt"],
        troughcolor=colors["bg"],
        bordercolor=colors["bg"],
        arrowcolor=colors["muted"],
        width=11,
    )
    style.configure(
        "Horizontal.TScrollbar",
        background=colors["card_alt"],
        troughcolor=colors["bg"],
        bordercolor=colors["bg"],
        arrowcolor=colors["muted"],
    )

    # --- ESTILOS DE ROLES v8.3 (Colores Distintivos) ---
    style.configure("Estudiante.TButton", background="#2563EB", foreground="#FFFFFF", font=fonts["body_bold"])
    style.configure("Personal.TButton", background="#9D553B", foreground="#FFFFFF", font=fonts["body_bold"])
    style.configure("Familiar.TButton", background="#16A34A", foreground="#FFFFFF", font=fonts["body_bold"])

    return colors, fonts
