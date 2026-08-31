from __future__ import annotations

import json
import logging
import select
import socket
import time

import requests

from activator.constants import (
    DEFAULT_BASE_URL,
    REQUEST_TIMEOUT,
    BEACON_PORT,
    BEACON_DISCOVERY_TIMEOUT,
    BEACON_SERVICE_NAME,
)

logger = logging.getLogger(__name__)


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

    def authorize_device_gatillador(self, device_id: int, authorized: bool) -> dict:
        # Pasa el parámetro authorized como query param según el endpoint de FastAPI
        return self.patch(f"/api/devices/{device_id}/gatillador?authorized={str(authorized).lower()}", {})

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


class BeaconListener:
    """
    Escucha beacons UDP del servidor Angel Guardian para descubrir su IP
    automáticamente en la red local.
    """

    @staticmethod
    def discover_ip(timeout: int = BEACON_DISCOVERY_TIMEOUT) -> str | None:
        """
        Escucha un beacon UDP durante timeout segundos.
        
        Retorna:
            La IP del servidor si encuentra un beacon válido, None si timeout/error
        """
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        
        try:
            sock.bind(("0.0.0.0", BEACON_PORT))
            logger.debug(f"Beacon listener bound to port {BEACON_PORT}")
        except OSError as e:
            logger.warning(f"Failed to bind beacon socket: {e}")
            sock.close()
            return None

        sock.setblocking(False)
        start_time = time.monotonic()
        
        try:
            while True:
                # Calcular tiempo restante
                elapsed = time.monotonic() - start_time
                remaining = timeout - elapsed
                
                if remaining <= 0:
                    logger.debug(f"Beacon discovery timeout ({timeout}s)")
                    return None

                # Usar select para esperar con timeout
                ready = select.select([sock], [], [], remaining)
                if not ready[0]:
                    continue

                try:
                    data, addr = sock.recvfrom(1024)
                    logger.debug(f"Received beacon from {addr}")
                    
                    # Parsear JSON
                    try:
                        payload = json.loads(data.decode("utf-8"))
                    except (json.JSONDecodeError, UnicodeDecodeError) as e:
                        logger.debug(f"Invalid beacon JSON: {e}")
                        continue

                    # Validar estructura
                    if payload.get("service") != BEACON_SERVICE_NAME:
                        logger.debug(f"Beacon service mismatch: {payload.get('service')}")
                        continue

                    ip = payload.get("ip")
                    if not ip:
                        logger.debug("Beacon missing IP field")
                        continue

                    # Validar que sea IPv4 válida
                    try:
                        socket.inet_aton(ip)  # Valida IPv4
                    except (socket.error, TypeError):
                        logger.debug(f"Invalid IP in beacon: {ip}")
                        continue

                    logger.info(f"Beacon discovered: {ip}:{payload.get('port', 8000)}")
                    return ip

                except socket.error as e:
                    logger.debug(f"Socket error: {e}")
                    continue

        except Exception as e:
            logger.warning(f"Unexpected error in beacon discovery: {e}")
            return None
        finally:
            sock.close()
