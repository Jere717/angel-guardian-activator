from __future__ import annotations

import json
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Dict, Optional

import requests
import qrcode
from PIL import Image, ImageTk

DEFAULT_BASE_URL = "http://localhost:8000"
QR_SIZE = 220
REQUEST_TIMEOUT = 8


class ActivationProgramApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Angel Guardian - Programador de Activacion")
        self.root.minsize(980, 640)

        self.base_url_var = tk.StringVar(value=DEFAULT_BASE_URL)
        self.name_var = tk.StringVar()
        self.role_var = tk.StringVar(value="student")

        self.code_var = tk.StringVar(value="-")
        self.expires_var = tk.StringVar(value="-")
        self.qr_data_var = tk.StringVar(value="-")

        self._qr_photo: Optional[ImageTk.PhotoImage] = None
        self._users: Dict[int, dict] = {}
        self._rows: Dict[int, str] = {}

        self._build_ui()

    def _build_ui(self) -> None:
        main = ttk.Frame(self.root, padding=16)
        main.pack(fill="both", expand=True)

        top = ttk.Frame(main)
        top.pack(fill="x")

        ttk.Label(top, text="Servidor API").pack(side="left")
        ttk.Entry(top, textvariable=self.base_url_var, width=40).pack(side="left", padx=(8, 12))
        ttk.Button(top, text="Probar conexion", command=self._test_connection).pack(side="left")

        form = ttk.Frame(main, padding=(0, 16, 0, 0))
        form.pack(fill="x")

        ttk.Label(form, text="Nombre").grid(row=0, column=0, sticky="w")
        ttk.Entry(form, textvariable=self.name_var, width=30).grid(row=1, column=0, sticky="w", padx=(0, 16))

        ttk.Label(form, text="Rol").grid(row=0, column=1, sticky="w")
        ttk.Combobox(
            form,
            textvariable=self.role_var,
            values=["student", "staff"],
            state="readonly",
            width=12,
        ).grid(row=1, column=1, sticky="w")

        ttk.Button(form, text="Crear usuario", command=self._create_user).grid(
            row=1, column=2, sticky="w", padx=(16, 0)
        )

        body = ttk.Frame(main, padding=(0, 16, 0, 0))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=2)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        self._build_user_table(body)
        self._build_qr_panel(body)

        actions = ttk.Frame(main, padding=(0, 12, 0, 0))
        actions.pack(fill="x")
        ttk.Button(actions, text="Generar codigo", command=self._generate_code).pack(side="left")
        ttk.Button(actions, text="Actualizar seleccionado", command=self._refresh_selected).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="Actualizar todos", command=self._refresh_all).pack(side="left", padx=(8, 0))

    def _build_user_table(self, parent: ttk.Frame) -> None:
        frame = ttk.Frame(parent)
        frame.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        columns = (
            "user_id",
            "name",
            "role",
            "active",
            "device_id",
            "activated_at",
        )
        self.tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
        self.tree.heading("user_id", text="ID")
        self.tree.heading("name", text="Nombre")
        self.tree.heading("role", text="Rol")
        self.tree.heading("active", text="Activo")
        self.tree.heading("device_id", text="Device ID")
        self.tree.heading("activated_at", text="Activated At")

        self.tree.column("user_id", width=60, anchor="center")
        self.tree.column("name", width=160)
        self.tree.column("role", width=80, anchor="center")
        self.tree.column("active", width=80, anchor="center")
        self.tree.column("device_id", width=100, anchor="center")
        self.tree.column("activated_at", width=160)

        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")

    def _build_qr_panel(self, parent: ttk.Frame) -> None:
        panel = ttk.Frame(parent)
        panel.grid(row=0, column=1, sticky="nsew")

        ttk.Label(panel, text="Codigo actual").pack(anchor="w")
        ttk.Label(panel, textvariable=self.code_var, font=("Segoe UI", 16, "bold")).pack(anchor="w")

        ttk.Label(panel, text="Expira").pack(anchor="w", pady=(8, 0))
        ttk.Label(panel, textvariable=self.expires_var).pack(anchor="w")

        ttk.Label(panel, text="QR data").pack(anchor="w", pady=(8, 0))
        ttk.Label(panel, textvariable=self.qr_data_var, wraplength=260, justify="left").pack(anchor="w")

        ttk.Label(panel, text="QR Code").pack(anchor="w", pady=(12, 0))
        self.qr_label = ttk.Label(panel)
        self.qr_label.pack(anchor="w", pady=(4, 0))

    def _api_url(self, path: str) -> str:
        base = self.base_url_var.get().strip().rstrip("/")
        if not base:
            base = DEFAULT_BASE_URL
        return f"{base}{path}"

    def _api_post(self, path: str, payload: dict) -> dict:
        url = self._api_url(path)
        resp = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT)
        return self._parse_response(resp)

    def _api_get(self, path: str) -> dict:
        url = self._api_url(path)
        resp = requests.get(url, timeout=REQUEST_TIMEOUT)
        return self._parse_response(resp)

    def _parse_response(self, resp: requests.Response) -> dict:
        try:
            data = resp.json()
        except json.JSONDecodeError:
            raise RuntimeError(f"Respuesta invalida ({resp.status_code}).")

        if resp.status_code >= 400:
            message = data.get("message", "Error") if isinstance(data, dict) else "Error"
            raise RuntimeError(message)

        if isinstance(data, dict) and data.get("status") not in {"success", "partial"}:
            raise RuntimeError(data.get("message", "Error"))
        return data

    def _test_connection(self) -> None:
        try:
            url = self._api_url("/docs")
            resp = requests.get(url, timeout=REQUEST_TIMEOUT)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}")
        except Exception as exc:
            messagebox.showerror("Error", f"No se pudo conectar: {exc}")
            return
        messagebox.showinfo("OK", "Conexion correcta con el servidor.")

    def _create_user(self) -> None:
        name = self.name_var.get().strip()
        role = self.role_var.get().strip()
        if not name:
            messagebox.showwarning("Nombre requerido", "Completa el nombre del usuario.")
            return

        try:
            payload = {"name": name, "role": role}
            response = self._api_post("/api/users", payload)
            user_id = response.get("data", {}).get("user_id")
            if not user_id:
                raise RuntimeError("Respuesta sin user_id")
            self._users[user_id] = {
                "user_id": user_id,
                "name": name,
                "role": role,
                "active": False,
                "device_id": "-",
                "activated_at": "-",
            }
            self._upsert_user_row(user_id)
            self.name_var.set("")
            self._refresh_user(user_id)
        except Exception as exc:
            messagebox.showerror("Error", str(exc))

    def _refresh_user(self, user_id: int) -> None:
        try:
            response = self._api_get(f"/api/users/{user_id}")
            data = response.get("data", {})
            if not data:
                return
            active = "Si" if data.get("activated") else "No"
            self._users[user_id] = {
                "user_id": data.get("user_id", user_id),
                "name": data.get("name", "-"),
                "role": data.get("role", "-"),
                "active": active,
                "device_id": data.get("device_id") or "-",
                "activated_at": data.get("activated_at") or "-",
            }
            self._upsert_user_row(user_id)
        except Exception as exc:
            messagebox.showerror("Error", str(exc))

    def _refresh_selected(self) -> None:
        user_id = self._selected_user_id()
        if user_id is None:
            messagebox.showinfo("Seleccionar", "Selecciona un usuario en la lista.")
            return
        self._refresh_user(user_id)

    def _refresh_all(self) -> None:
        for user_id in list(self._users.keys()):
            self._refresh_user(user_id)

    def _generate_code(self) -> None:
        user_id = self._selected_user_id()
        if user_id is None:
            messagebox.showinfo("Seleccionar", "Selecciona un usuario en la lista.")
            return
        try:
            response = self._api_post(f"/api/users/{user_id}/activation", {})
            data = response.get("data", {})
            code = data.get("code")
            expires = data.get("expires_at", "-")
            if not code:
                raise RuntimeError("Respuesta sin codigo")
            qr_data = data.get("qr_data") or f"angelguardian://activate?user={user_id}&code={code}"

            self.code_var.set(code)
            self.expires_var.set(expires)
            self.qr_data_var.set(qr_data)
            self._render_qr(qr_data)
        except Exception as exc:
            messagebox.showerror("Error", str(exc))

    def _render_qr(self, qr_data: str) -> None:
        qr = qrcode.QRCode(box_size=6, border=2)
        qr.add_data(qr_data)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
        img = img.resize((QR_SIZE, QR_SIZE), Image.LANCZOS)
        self._qr_photo = ImageTk.PhotoImage(img)
        self.qr_label.configure(image=self._qr_photo)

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

    def _upsert_user_row(self, user_id: int) -> None:
        user = self._users.get(user_id)
        if not user:
            return
        values = (
            user.get("user_id", "-"),
            user.get("name", "-"),
            user.get("role", "-"),
            user.get("active", "No"),
            user.get("device_id", "-"),
            user.get("activated_at", "-"),
        )
        if user_id in self._rows:
            self.tree.item(self._rows[user_id], values=values)
        else:
            row_id = self.tree.insert("", "end", values=values)
            self._rows[user_id] = row_id


def main() -> None:
    root = tk.Tk()
    ActivationProgramApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
