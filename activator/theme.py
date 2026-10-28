from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk


def _pick_font(available: set[str], candidates: list[str], fallback: str) -> str:
    for name in candidates:
        if name in available:
            return name
    return fallback


def _build_fonts(root: tk.Tk) -> dict[str, tuple]:
    available = set(tkfont.families(root))
    display_font = _pick_font(
        available,
        ["Montserrat", "Fira Sans", "Source Sans 3", "Avenir Next", "Avenir", "Ubuntu", "Noto Sans"],
        "Segoe UI",
    )
    body_font = _pick_font(
        available,
        ["Fira Sans", "Source Sans 3", "Montserrat", "Avenir Next", "Avenir", "Ubuntu", "Noto Sans"],
        "Segoe UI",
    )
    mono_font = _pick_font(
        available,
        ["JetBrains Mono", "Fira Code", "Cascadia Mono", "Consolas", "Courier New"],
        "Consolas",
    )

    return {
        "display": (display_font, 20, "bold"),
        "title": (display_font, 14, "bold"),
        "section": (display_font, 12, "bold"),
        "body": (body_font, 10),
        "body_bold": (body_font, 10, "bold"),
        "small": (body_font, 9),
        "mono": (mono_font, 9),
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
    # --- PALETA TÁCTICA EXPANDIDA "NARANJA GESTIÓN" v8.3.5 (Identidad Activador) ---
    colors = {
        # --- SUPERFICIES SLATE PREMIUN ---
        "bg": "#F8FAFC",          # Slate 50
        "card": "#FFFFFF",        # Blanco puro
        "card_alt": "#F1F5F9",    # Slate 100
        "card_hover": "#E2E8F0",  # Slate 200
        "border": "#CBD5E1",      # Slate 300
        "border_dark": "#94A3B8", # Slate 400
        "text": "#0F172A",        # Slate 900
        "muted": "#64748B",       # Slate 500

        # --- IDENTIDAD GESTIÓN Y ACTIVACIÓN (NARANJA TÁCTICO) ---
        "accent": "#F97316",      # Orange 500
        "accent_dark": "#EA580C", # Orange 600
        "accent_soft": "#FFF7ED", # Orange 50
        "accent_tint": "#FFEDD5", # Orange 100
        "accent_glow": "#FB923C", # Orange 400

        # --- BANDERAS TÁCTICAS Y ACADÉMICAS ---
        "academic_active": "#0284C7",  # Sky 600 (Promoción/Cursos)
        "academic_soft": "#E0F2FE",    # Sky 100
        "academic_dark": "#075985",    # Sky 800
        "warning_outdated": "#CA8A04", # Yellow 600 (Curso desactualizado)
        "warning_soft": "#FEF9C3",     # Yellow 100
        "warning_dark": "#854D0E",     # Yellow 800
        "danger_legacy": "#DC2626",    # Red 600 (Estudiante >7 años)
        "danger_soft": "#FEE2E2",      # Red 100
        "danger_dark": "#991B1B",      # Red 800
        "success_promoted": "#16A34A",  # Green 600
        "success_soft": "#DCFCE7",     # Green 100
        "success_dark": "#166534",     # Green 800

        # --- ROLES TÁCTICOS ---
        "personal": "#9D553B",        # Marrón Tierra
        "personal_light": "#FFF7F5",
        "estudiantes": "#2563EB",     # Azul Eléctrico
        "estudiantes_light": "#EFF6FF",
        "familiar": "#16A34A",        # Verde Esmeralda
        "familiar_light": "#F0FDF4",
        "all": "#0F172A",

        # --- ESTADOS GENERALES Y CONTROLES ---
        "success": "#16A34A",
        "warning": "#D97706",
        "danger": "#DC2626",
        "header_start": "#F97316",
        "header_end": "#EA580C",
        "header_orb_1": "#FB923C",
        "header_orb_2": "#FFEDD5",
        "header_subtext": "#FFEDD5",
        "nav_bg": "#F1F5F9",
        "nav_active": "#FFFFFF",
        "nav_active_fg": "#F97316",
        "nav_inactive": "transparent",
        "nav_inactive_fg": "#64748B",
        "input_bg": "#FFFFFF",
        "ok_soft": "#DCFCE7",
        "pending_soft": "#FEF3C7",
        "tooltip_bg": "#0F172A",
        "tooltip_fg": "#FFFFFF",
        "tooltip_border": "#F97316",
        "log_bg": "#FFFFFF",
        "log_fg": "#0F172A",
    }

    style.theme_use("clam")
    style.configure("App.TFrame", background=colors["bg"])
    _configure_panel_style(style, "Panel.TFrame", colors["card"], colors["border"])
    style.configure("Card.TFrame", background=colors["card"], relief="flat", borderwidth=0)
    style.configure("Toolbar.TFrame", background=colors["card"], relief="flat", borderwidth=0)
    style.configure("Subtle.TFrame", background=colors["card_alt"], relief="flat", borderwidth=0)
    style.configure("Row.TFrame", background=colors["card"], relief="flat", borderwidth=0)
    style.configure("Nav.TFrame", background=colors["nav_bg"])

    style.configure(
        "Nav.TButton",
        background=colors["nav_bg"],
        foreground=colors["nav_inactive_fg"],
        font=fonts["body_bold"],
        padding=(16, 12),
        borderwidth=0,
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
        padding=(16, 12),
        borderwidth=0,
    )
    style.map(
        "NavActive.TButton",
        background=[("active", colors["nav_active"]), ("!active", colors["nav_active"])],
        foreground=[("active", colors["nav_active_fg"]), ("!active", colors["nav_active_fg"])],
    )

    _configure_panel_style(style, "HomeCard.TFrame", colors["card"], colors["border"])
    style.configure("HomeTitle.TLabel", background=colors["card"], foreground=colors["text"], font=fonts["title"])
    style.configure("HomeBody.TLabel", background=colors["card"], foreground=colors["muted"], font=fonts["body"])

    style.configure("Header.TLabel", background=colors["accent"], foreground="#FFFFFF", font=fonts["display"])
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
        "TEntry",
        foreground=colors["text"],
        fieldbackground=colors["input_bg"],
        background=colors["input_bg"],
        bordercolor=colors["border"],
        lightcolor=colors["border"],
        darkcolor=colors["border"],
        insertcolor=colors["text"]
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
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", colors["input_bg"])],
        foreground=[("readonly", colors["text"])],
    )

    style.configure(
        "Accent.TButton",
        background=colors["accent"],
        foreground="#FFFFFF",
        font=fonts["body_bold"],
        padding=(12, 7),
        borderwidth=0,
    )
    style.map(
        "Accent.TButton",
        background=[("active", colors["accent_dark"]), ("!active", colors["accent"])],
        foreground=[("active", "#FFFFFF"), ("!active", "#FFFFFF")],
    )
    style.configure(
        "Ghost.TButton",
        background=colors["card"],
        foreground=colors["accent"],
        font=fonts["body_bold"],
        padding=(11, 6),
        borderwidth=1,
    )
    style.map(
        "Ghost.TButton",
        background=[("active", colors["accent_soft"]), ("!active", colors["card"])],
        foreground=[("active", colors["accent_dark"]), ("!active", colors["accent"])],
    )

    style.configure(
        "Treeview",
        background=colors["card"],
        fieldbackground=colors["card"],
        foreground=colors["text"],
        font=fonts["small"],
        rowheight=35,
        borderwidth=0,
    )
    style.configure(
        "Treeview.Heading",
        background=colors["card_alt"],
        foreground=colors["text"],
        font=fonts["body_bold"],
        relief="flat",
        padding=(8, 10),
    )
    style.map(
        "Treeview",
        background=[("selected", colors["accent"])],
        foreground=[("selected", "#FFFFFF")],
    )

    # --- ESTILOS DE ROLES v8.3 (Colores Distintivos) ---
    style.configure("Estudiante.TButton", background="#2563EB", foreground="#FFFFFF", font=fonts["body_bold"])
    style.configure("Personal.TButton", background="#9D553B", foreground="#FFFFFF", font=fonts["body_bold"])
    style.configure("Familiar.TButton", background="#16A34A", foreground="#FFFFFF", font=fonts["body_bold"])

    return colors, fonts


