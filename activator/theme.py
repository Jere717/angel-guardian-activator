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


def apply_theme(style: ttk.Style, root: tk.Tk) -> tuple[dict, dict]:
    fonts = _build_fonts(root)
    colors = {
        "bg": "#F2EFEA",
        "card": "#FFFFFF",
        "card_alt": "#F7F4EE",
        "accent": "#1E2A5A",
        "accent_dark": "#162047",
        "accent_soft": "#E6EAF4",
        "text": "#0E1116",
        "muted": "#5B6472",
        "success": "#1D6F42",
        "warning": "#B7791F",
        "danger": "#C73E1D",
        "header": "#122034",
        "header_start": "#122034",
        "header_end": "#135754",
        "header_orb_1": "#1B3D63",
        "header_orb_2": "#1F4C5A",
        "border": "#E2DDD3",
    }

    style.theme_use("clam")
    style.configure("App.TFrame", background=colors["bg"])
    style.configure("Card.TFrame", background=colors["card"])
    style.configure(
        "Header.TLabel",
        background=colors["header"],
        foreground="white",
        font=fonts["display"],
    )
    style.configure(
        "HeaderSub.TLabel",
        background=colors["header"],
        foreground="#D6E2F0",
        font=fonts["small"],
    )
    style.configure(
        "Section.TLabel",
        background=colors["card"],
        foreground=colors["text"],
        font=fonts["section"],
    )
    style.configure(
        "Muted.TLabel",
        background=colors["card"],
        foreground=colors["muted"],
        font=fonts["small"],
    )
    style.configure("TLabel", background=colors["card"], foreground=colors["text"], font=fonts["body"])
    style.configure(
        "TEntry",
        foreground=colors["text"],
        fieldbackground="#FFFFFF",
    )
    style.configure(
        "TCombobox",
        foreground=colors["text"],
        fieldbackground="#FFFFFF",
    )
    style.configure(
        "TCheckbutton",
        background=colors["card"],
        foreground=colors["text"],
        font=fonts["body"],
    )
    style.configure(
        "Accent.TButton",
        background=colors["accent"],
        foreground="white",
        font=fonts["body_bold"],
        padding=(12, 6),
    )
    style.map(
        "Accent.TButton",
        background=[("active", colors["accent_dark"]), ("!active", colors["accent"])],
        foreground=[("active", "white"), ("!active", "white")],
    )
    style.configure(
        "Ghost.TButton",
        background=colors["card"],
        foreground=colors["accent"],
        font=fonts["body_bold"],
        padding=(10, 5),
    )
    style.configure(
        "Status.TLabel",
        background=colors["bg"],
        foreground=colors["muted"],
        font=fonts["small"],
    )
    style.configure(
        "Treeview",
        background="#FFFFFF",
        fieldbackground="#FFFFFF",
        foreground=colors["text"],
        font=fonts["small"],
        rowheight=26,
        borderwidth=0,
    )
    style.configure(
        "Treeview.Heading",
        background=colors["bg"],
        foreground=colors["accent"],
        font=fonts["body_bold"],
        relief="flat",
    )
    style.map(
        "Treeview",
        background=[("selected", colors["accent"])],
        foreground=[("selected", "white")],
    )

    return colors, fonts
