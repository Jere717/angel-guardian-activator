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
    colors = {
        "bg": "#F3F5F8",
        "card": "#FFFFFF",
        "card_alt": "#FAF7F4",
        "accent": "#C46A45",
        "accent_dark": "#A55231",
        "accent_soft": "#F3E1D6",
        "accent_tint": "#FBF2EC",
        "text": "#17212B",
        "muted": "#667085",
        "success": "#2F855A",
        "warning": "#B7791F",
        "danger": "#C53030",
        "header": "#9D553B",
        "header_start": "#6D3525",
        "header_end": "#B96A47",
        "header_orb_1": "#C7825E",
        "header_orb_2": "#E6C0A8",
        "header_subtext": "#F5E4D8",
        "border": "#D9E2EC",
        "nav_bg": "#EDF2F7",
        "nav_active": "#C46A45",
        "nav_active_fg": "#FFFFFF",
        "nav_inactive": "#FFFFFF",
        "nav_inactive_fg": "#7A4634",
        "input_bg": "#FBFCFE",
        "ok_soft": "#ECFDF3",
        "pending_soft": "#FFF7E5",
        "tooltip_bg": "#FFFFFF",
        "tooltip_fg": "#243444",
        "tooltip_border": "#D8E1EA",
        "log_bg": "#1E1E1E",
        "log_fg": "#D4D4D4",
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
        background=colors["nav_inactive"],
        foreground=colors["nav_inactive_fg"],
        font=fonts["body_bold"],
        padding=(16, 8),
        borderwidth=0,
    )
    style.map(
        "Nav.TButton",
        background=[("active", colors["accent_tint"]), ("!active", colors["nav_inactive"])],
        foreground=[("active", colors["accent_dark"]), ("!active", colors["nav_inactive_fg"])],
    )
    style.configure(
        "NavActive.TButton",
        background=colors["nav_active"],
        foreground=colors["nav_active_fg"],
        font=fonts["body_bold"],
        padding=(16, 8),
        borderwidth=0,
    )
    style.map(
        "NavActive.TButton",
        background=[("active", colors["accent_dark"]), ("!active", colors["nav_active"])],
        foreground=[("active", colors["nav_active_fg"]), ("!active", colors["nav_active_fg"])],
    )

    _configure_panel_style(style, "HomeCard.TFrame", colors["card"], colors["border"])
    style.configure("HomeTitle.TLabel", background=colors["card"], foreground=colors["text"], font=fonts["title"])
    style.configure("HomeBody.TLabel", background=colors["card"], foreground=colors["muted"], font=fonts["body"])

    style.configure("Header.TLabel", background=colors["header"], foreground="#FFFFFF", font=fonts["display"])
    style.configure(
        "HeaderSub.TLabel",
        background=colors["header"],
        foreground=colors["header_subtext"],
        font=fonts["small"],
    )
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
    style.configure("Subtle.TLabel", background=colors["card_alt"], foreground=colors["text"], font=fonts["body"])
    style.configure(
        "SubtleMuted.TLabel",
        background=colors["card_alt"],
        foreground=colors["muted"],
        font=fonts["small"],
    )
    style.configure("Toolbar.TLabel", background=colors["card"], foreground=colors["text"], font=fonts["body"])
    style.configure(
        "ToolbarMuted.TLabel",
        background=colors["card"],
        foreground=colors["muted"],
        font=fonts["small"],
    )
    style.configure("Status.TLabel", background=colors["bg"], foreground=colors["muted"], font=fonts["small"])
    style.configure("TLabel", background=colors["card"], foreground=colors["text"], font=fonts["body"])

    style.configure(
        "TEntry",
        foreground=colors["text"],
        fieldbackground=colors["input_bg"],
        background=colors["input_bg"],
        bordercolor=colors["border"],
        lightcolor=colors["border"],
        darkcolor=colors["border"],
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
    style.configure("TCheckbutton", background=colors["card"], foreground=colors["text"], font=fonts["body"])
    style.map(
        "TCheckbutton",
        background=[("active", colors["card"])],
        foreground=[("active", colors["text"])],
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
        background=colors["card_alt"],
        foreground=colors["accent_dark"],
        font=fonts["body_bold"],
        padding=(11, 6),
        borderwidth=0,
    )
    style.map(
        "Ghost.TButton",
        background=[("active", colors["accent_soft"]), ("!active", colors["card_alt"])],
        foreground=[("active", colors["accent_dark"]), ("!active", colors["accent_dark"])],
    )

    style.configure(
        "Treeview",
        background=colors["card"],
        fieldbackground=colors["card"],
        foreground=colors["text"],
        font=fonts["small"],
        rowheight=32,
        borderwidth=0,
    )
    style.configure(
        "Treeview.Heading",
        background=colors["card_alt"],
        foreground=colors["text"],
        font=fonts["body_bold"],
        relief="flat",
        padding=(8, 8),
    )
    style.map(
        "Treeview",
        background=[("selected", colors["accent"])],
        foreground=[("selected", "#FFFFFF")],
    )
    style.map(
        "Treeview.Heading",
        background=[("active", colors["accent_tint"]), ("!active", colors["card_alt"])],
        foreground=[("active", colors["accent_dark"]), ("!active", colors["text"])],
    )
    style.configure(
        "Vertical.TScrollbar",
        background=colors["card_alt"],
        troughcolor=colors["bg"],
        arrowcolor=colors["accent_dark"],
        bordercolor=colors["border"],
        lightcolor=colors["card_alt"],
        darkcolor=colors["card_alt"],
    )

    return colors, fonts
