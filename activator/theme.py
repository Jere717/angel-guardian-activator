from __future__ import annotations

from tkinter import ttk


def apply_theme(style: ttk.Style) -> dict:
    colors = {
        "bg": "#F4F6F9",
        "card": "#FFFFFF",
        "accent": "#1E5AA8",
        "accent_dark": "#16457F",
        "text": "#1F2937",
        "muted": "#6B7280",
        "success": "#1B9C85",
        "warning": "#F59E0B",
        "danger": "#E74C3C",
        "header": "#0F2540",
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
        "Accent.TButton",
        background=colors["accent"],
        foreground="white",
        font=("Segoe UI Semibold", 10),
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
    )
    style.configure(
        "Status.TLabel",
        background=colors["bg"],
        foreground=colors["muted"],
        font=("Segoe UI", 9),
    )
    style.configure("Treeview", font=("Segoe UI", 9), rowheight=26)
    style.configure("Treeview.Heading", font=("Segoe UI Semibold", 9))

    return colors
