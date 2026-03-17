from __future__ import annotations

import json

import requests

from activator.constants import DEFAULT_BASE_URL, REQUEST_TIMEOUT


class ApiClient:
    def __init__(self, base_url: str, auth_token: str = None) -> None:
        self.base_url = base_url
        self.auth_token = auth_token
        self.session = requests.Session()
        if self.auth_token:
            self.session.headers.update({"Authorization": f"Bearer {self.auth_token}"})

    def set_auth_token(self, token: str) -> None:
        self.auth_token = token
        if token:
            self.session.headers.update({"Authorization": f"Bearer {token}"})
        else:
            self.session.headers.pop("Authorization", None)

    def set_base_url(self, base_url: str) -> None:
        self.base_url = base_url

    def _api_url(self, path: str) -> str:
        base = (self.base_url or "").strip().rstrip("/") or DEFAULT_BASE_URL
        return f"{base}{path}"

    def get(self, path: str) -> dict:
        resp = self.session.get(self._api_url(path), timeout=REQUEST_TIMEOUT)
        return self._parse_response(resp)

    def post(self, path: str, payload: dict) -> dict:
        resp = self.session.post(self._api_url(path), json=payload, timeout=REQUEST_TIMEOUT)
        return self._parse_response(resp)

    def patch(self, path: str, payload: dict) -> dict:
        resp = self.session.patch(self._api_url(path), json=payload, timeout=REQUEST_TIMEOUT)
        return self._parse_response(resp)

    def delete(self, path: str) -> dict:
        resp = self.session.delete(self._api_url(path), timeout=REQUEST_TIMEOUT)
        return self._parse_response(resp)

    def test_connection(self) -> None:
        resp = self.session.get(self._api_url("/docs"), timeout=REQUEST_TIMEOUT)
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}")

    @staticmethod
    def _parse_response(resp: requests.Response) -> dict:
        if resp.status_code == 204:
            return {"status": "success", "data": {}}

        text = (resp.text or "").strip()
        if not text:
            if resp.status_code >= 400:
                raise RuntimeError(f"Respuesta vacia ({resp.status_code}).")
            return {"status": "success", "data": {}}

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
