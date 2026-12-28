from __future__ import annotations

import json
import ipaddress
import logging
import select
import socket
import threading
import time
from urllib.parse import urlsplit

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
    def __init__(self, base_url: str, auth_token: str | None = None) -> None:
        self.base_url = base_url
        self.auth_token = auth_token
        self.session = requests.Session()
        self._session_lock = threading.RLock()
        if self.auth_token:
            self.session.headers.update({"Authorization": f"Bearer {self.auth_token}"})

    def set_auth_token(self, token: str | None) -> None:
        with self._session_lock:
            self.auth_token = token
            if token:
                self.session.headers.update({"Authorization": f"Bearer {token}"})
            else:
                self.session.headers.pop("Authorization", None)

    def set_base_url(self, base_url: str) -> None:
        with self._session_lock:
            self.base_url = base_url

    def _api_url(self, path: str) -> str:
        base = (self.base_url or "").strip().rstrip("/") or DEFAULT_BASE_URL
        try:
            parsed = urlsplit(base)
            host = parsed.hostname
            if (
                parsed.scheme not in {"http", "https"}
                or not host
                or parsed.username is not None
                or parsed.password is not None
            ):
                raise ValueError
            port = parsed.port
        except ValueError as exc:
            raise RuntimeError("La URL del servidor no es válida.") from exc

        is_loopback = host.rstrip(".").lower() == "localhost"
        if not is_loopback:
            try:
                is_loopback = ipaddress.ip_address(host).is_loopback
            except ValueError:
                is_loopback = False

        if parsed.scheme == "http" and not is_loopback:
            raise RuntimeError(
                "La conexión a servidores remotos requiere HTTPS con certificado válido. "
                "HTTP solo está permitido para localhost."
            )
        if port is not None and not 1 <= port <= 65535:
            raise RuntimeError("El puerto configurado para el servidor no es válido.")
        return f"{base}{path}"

    def get(self, path: str) -> dict:
        with self._session_lock:
            resp = self.session.get(
                self._api_url(path),
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            )
        return self._parse_response(resp)

    def post(self, path: str, payload: dict) -> dict:
        with self._session_lock:
            resp = self.session.post(
                self._api_url(path),
                json=payload,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            )
        return self._parse_response(resp)

    def patch(self, path: str, payload: dict) -> dict:
        with self._session_lock:
            resp = self.session.patch(
                self._api_url(path),
                json=payload,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            )
        return self._parse_response(resp)

    def delete(self, path: str) -> dict:
        with self._session_lock:
            resp = self.session.delete(
                self._api_url(path),
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            )
        return self._parse_response(resp)

    def authorize_device_gatillador(self, device_id: int, authorized: bool) -> dict:
        # Pasa el parámetro authorized como query param según el endpoint de FastAPI
        return self.patch(f"/api/devices/{device_id}/gatillador?authorized={str(authorized).lower()}", {})

    def get_family_links(self, user_id: int) -> dict:
        return self.get(f"/api/users/{user_id}/family")

    def add_family_links(self, user_id: int, identifiers: list[str]) -> dict:
        return self.post(f"/api/users/{user_id}/family", {"identifiers": identifiers})

    def delete_family_link(self, user_id: int, linked_user_id: int) -> dict:
        return self.delete(f"/api/users/{user_id}/family/{linked_user_id}")

    def test_connection(self) -> dict:
        with self._session_lock:
            response = self.session.get(
                self._api_url("/api/v1/status"),
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            )
        result = self._parse_response(response)
        data = result.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("version"), str):
            raise RuntimeError("Respuesta invalida (formato de estado del servidor).")
        return data

    def download_system_backup(self, destination_path: str) -> str:
        with self._session_lock:
            resp = self.session.get(
                self._api_url("/api/v1/system/backup"),
                timeout=REQUEST_TIMEOUT * 4,
                allow_redirects=False,
                stream=True,
            )
        if resp.status_code >= 400:
            message = "Error en el servidor al solicitar el respaldo."
            try:
                err_data = resp.json()
                message = err_data.get("detail", err_data.get("message", message))
            except Exception:
                pass
            raise RuntimeError(f"HTTP {resp.status_code}: {message}")

        with open(destination_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)
        return destination_path

    @staticmethod
    def _parse_response(resp: requests.Response) -> dict:
        if 300 <= resp.status_code < 400:
            raise RuntimeError(
                "El servidor devolvió una redirección HTTP no permitida. "
                "Revisa la URL base y la configuración HTTPS."
            )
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

        if not isinstance(data, dict):
            raise RuntimeError(f"Respuesta invalida ({resp.status_code}).")

        if resp.status_code >= 400:
            message = data.get("detail", data.get("message", "Error"))
            raise RuntimeError(f"HTTP {resp.status_code}: {message}")

        if data.get("status") not in {"success", "partial"}:
            raise RuntimeError(str(data.get("detail", data.get("message", "Error"))))
        return data


def explain_api_error(error: Exception) -> str:
    """Return an operator-facing diagnosis without exposing request credentials."""
    if isinstance(error, requests.exceptions.SSLError):
        return (
            "No se pudo validar el certificado HTTPS. Comprueba la fecha/hora de Windows "
            "y que el servidor use un certificado vigente y confiable."
        )
    if isinstance(error, requests.exceptions.Timeout):
        return (
            "El servidor tardó demasiado en responder. Comprueba que esté encendido, "
            "la conexión de red y las reglas del Firewall; el Activador puede reintentar."
        )
    if isinstance(error, requests.exceptions.ConnectionError):
        return (
            "No se pudo establecer conexión. Comprueba que la URL y el puerto sean correctos, "
            "que el servidor esté iniciado y que el Firewall permita el acceso."
        )

    message = str(error)
    if "requiere HTTPS" in message:
        return (
            "La URL remota usa HTTP sin cifrado. Configura HTTPS con certificado confiable; "
            "HTTP solo está permitido en localhost."
        )
    if "URL del servidor no es válida" in message or "puerto configurado" in message:
        return (
            "La dirección del servidor no es válida. Revisa esquema (http/https), nombre/IP "
            "y puerto en Configuración."
        )
    if message.startswith("HTTP 401") or message.startswith("HTTP 403"):
        return (
            "El servidor rechazó la autenticación. Verifica que el token del Activador coincida "
            "con el token configurado en el servidor; no lo compartas por canales inseguros."
        )
    if message.startswith("HTTP 404"):
        return (
            "El servidor respondió, pero la ruta no existe. Confirma la URL base y que el "
            "Activador y la API sean de versiones compatibles."
        )
    if message.startswith("HTTP 5"):
        return (
            "El servidor informó un error interno. Revisa su registro operativo y PostgreSQL; "
            "no repitas una operación de escritura hasta confirmar si fue aplicada."
        )
    if "Respuesta invalida" in message or "Respuesta vacia" in message:
        return (
            "La respuesta del servidor no tiene el formato esperado. Confirma que la URL apunte "
            "a la API Ángel Guardián y revisa sus registros."
        )
    if message.startswith("HTTP 4"):
        return f"El servidor rechazó la solicitud: {message}. Revisa los datos ingresados."
    return (
        f"No se completó la operación ({type(error).__name__}). Revisa la configuración "
        "y el registro del Activador; no repitas operaciones sensibles sin verificar su estado."
    )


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
                    if not isinstance(payload, dict):
                        logger.debug("Invalid beacon payload: expected a JSON object")
                        continue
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

                    logger.info(f"Beacon discovered: {ip}:{payload.get('port', 8717)}")
                    return ip

                except socket.error as e:
                    logger.debug(f"Socket error: {e}")
                    continue

        except Exception as e:
            logger.warning(f"Unexpected error in beacon discovery: {e}")
            return None
        finally:
            sock.close()
