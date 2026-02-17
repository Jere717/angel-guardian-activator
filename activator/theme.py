from __future__ import annotations

from tkinter import ttk


def apply_theme(style: ttk.Style) -> dict:
    colors = {
        "bg": "#EEF2F7",
        "card": "#FFFFFF",
        "card_alt": "#F8FAFC",
        "accent": "#2563EB",
        "accent_dark": "#1D4ED8",
        "accent_soft": "#DBEAFE",
        "text": "#0F172A",
        "muted": "#64748B",
        "success": "#16A34A",
        "warning": "#F59E0B",
        "danger": "#EF4444",
        "header": "#0B1B33",
        "border": "#E2E8F0",
    }

    style.theme_use("clam")
    style.configure("App.TFrame", background=colors["bg"])
    style.configure("Card.TFrame", background=colors["card"])
    style.configure(
        "Header.TLabel",
        background=colors["header"],
        foreground="white",
        font=("Segoe UI", 16, "bold"),
    )
    style.configure(
        "HeaderSub.TLabel",
        background=colors["header"],
        foreground="#C7D2FE",
        font=("Segoe UI", 10),
    )
    style.configure(
        "Section.TLabel",
        background=colors["card"],
        foreground=colors["text"],
        font=("Segoe UI Semibold", 11),
    )
    style.configure(
        "Muted.TLabel",
        background=colors["card"],
        foreground=colors["muted"],
        font=("Segoe UI", 9),
    )
    style.configure(
        "TLabel",
        background=colors["card"],
        foreground=colors["text"],
        font=("Segoe UI", 9),
    )
    style.configure(
        "TEntry",
        foreground=colors["text"],
        fieldbackground=colors["card"],
        bordercolor=colors["border"],
        padding=6,
    )
    style.configure(
        "TCombobox",
        foreground=colors["text"],
        fieldbackground=colors["card"],
        bordercolor=colors["border"],
        padding=6,
    )
    style.configure(
        "TCheckbutton",
        background=colors["card"],
        foreground=colors["text"],
    )
    style.configure(
        "Accent.TButton",
        background=colors["accent"],
        foreground="white",
        font=("Segoe UI Semibold", 10),
        padding=(12, 6),
    )
    style.map(
        "Accent.TButton",
        background=[("active", colors["accent_dark"])],
    )
    style.configure(
        "Ghost.TButton",
        background=colors["card"],
        foreground=colors["accent"],
        font=("Segoe UI Semibold", 10),
        borderwidth=1,
        padding=(12, 6),
        relief="ridge",
    )
    style.map(
        "Ghost.TButton",
        background=[("active", colors["accent_soft"])],
        foreground=[("active", colors["accent_dark"])],
    )
    style.configure(
        "Status.TLabel",
        background=colors["bg"],
        foreground=colors["muted"],
        font=("Segoe UI", 9),
    )
    style.configure(
        "Treeview",
        background=colors["card"],
        fieldbackground=colors["card"],
        foreground=colors["text"],
        font=("Segoe UI", 9),
        rowheight=28,
        bordercolor=colors["border"],
    )
    style.configure(
        "Treeview.Heading",
        background=colors["card_alt"],
        foreground=colors["text"],
        font=("Segoe UI Semibold", 9),
    )
    style.map(
        "Treeview",
        background=[("selected", colors["accent"])],
        foreground=[("selected", "white")],
    )

    return colors
