import os
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import requests

from activator.api import ApiClient, explain_api_error
from activator.constants import _resolve_settings_path
from activator.settings import load_settings


class ApiClientOfflineTests(unittest.TestCase):
    def test_frozen_settings_use_user_data_and_preserve_legacy_settings(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            executable_dir = root / "app"
            executable_dir.mkdir()
            local_app_data = root / "user-data"
            with (
                patch("activator.constants.sys.frozen", True, create=True),
                patch("activator.constants.sys.executable", str(executable_dir / "activator.exe")),
                patch("activator.constants.sys.platform", "win32"),
                patch.dict(
                    os.environ,
                    {"LOCALAPPDATA": str(local_app_data)},
                    clear=True,
                ),
            ):
                self.assertEqual(
                    _resolve_settings_path(),
                    local_app_data / "AngelGuardian" / "Activador" / "settings.json",
                )
                legacy_settings = executable_dir / "settings.json"
                legacy_settings.write_text("{}", encoding="utf-8")
                self.assertEqual(_resolve_settings_path(), legacy_settings)

    def test_remote_http_is_rejected_before_any_request(self):
        client = ApiClient("http://192.168.10.20:8000", "test-token")
        try:
            with self.assertRaisesRegex(RuntimeError, "requiere HTTPS"):
                client._api_url("/api/users")
        finally:
            client.session.close()

    def test_remote_https_and_local_http_urls_are_accepted(self):
        secure_client = ApiClient("https://server.example.test", "test-token")
        local_client = ApiClient("http://localhost:8000", "test-token")
        try:
            self.assertEqual(
                secure_client._api_url("/api/users"),
                "https://server.example.test/api/users",
            )
            self.assertEqual(
                local_client._api_url("/api/users"),
                "http://localhost:8000/api/users",
            )
        finally:
            secure_client.session.close()
            local_client.session.close()

    def test_http_error_preserves_fastapi_detail(self):
        response = SimpleNamespace(
            status_code=400,
            text='{"detail":"Seleccione un destinatario"}',
            json=lambda: {"detail": "Seleccione un destinatario"},
        )

        with self.assertRaisesRegex(RuntimeError, "Seleccione un destinatario"):
            ApiClient._parse_response(response)

    def test_success_requires_a_valid_response_envelope(self):
        response = SimpleNamespace(
            status_code=200,
            text='{"status":"success","data":{"items":[]}}',
            json=lambda: {"status": "success", "data": {"items": []}},
        )

        self.assertEqual(
            ApiClient._parse_response(response),
            {"status": "success", "data": {"items": []}},
        )

    def test_connection_probe_uses_the_api_health_contract(self):
        response = SimpleNamespace(
            status_code=200,
            text='{"status":"success","data":{"version":"test"}}',
            json=lambda: {"status": "success", "data": {"version": "test"}},
        )
        client = ApiClient("http://localhost:8000", "test-token")
        try:
            with patch.object(client.session, "get", return_value=response) as get:
                client.test_connection()
            self.assertEqual(
                get.call_args.args[0],
                "http://localhost:8000/api/v1/status",
            )
        finally:
            client.session.close()

    def test_connection_probe_rejects_an_unrelated_http_server(self):
        response = SimpleNamespace(
            status_code=200,
            text="<html>not the Angel Guardian API</html>",
            json=lambda: [],
        )
        client = ApiClient("http://localhost:8000", "test-token")
        try:
            with patch.object(client.session, "get", return_value=response):
                with self.assertRaisesRegex(RuntimeError, "Respuesta invalida"):
                    client.test_connection()
        finally:
            client.session.close()

    def test_http_error_includes_status_for_actionable_diagnosis(self):
        response = SimpleNamespace(
            status_code=403,
            text='{"detail":"Forbidden"}',
            json=lambda: {"detail": "Forbidden"},
        )
        with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
            ApiClient._parse_response(response)

    def test_api_write_does_not_follow_redirects(self):
        response = SimpleNamespace(status_code=302, text="", headers={})
        client = ApiClient("http://localhost:8000", "test-token")
        try:
            with patch.object(client.session, "post", return_value=response) as post:
                with self.assertRaisesRegex(RuntimeError, "redirección"):
                    client.post("/api/users/1/activation", {"auto_approve": False})
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
        finally:
            client.session.close()

    def test_network_errors_have_operator_recommendations(self):
        diagnosis = explain_api_error(requests.exceptions.Timeout())
        self.assertIn("red", diagnosis)
        self.assertIn("reintentar", diagnosis)

    def test_invalid_settings_are_reported_and_boolean_strings_are_parsed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "settings.json"
            config_path.write_text(
                '{"auth_token":"configured","auto_refresh":"false",'
                '"refresh_seconds":0,"school_max_years":99}',
                encoding="utf-8",
            )
            with patch("activator.settings.SETTINGS_PATH", config_path):
                settings = load_settings()

        self.assertFalse(settings.auto_refresh)
        self.assertGreaterEqual(len(settings.configuration_issues), 2)
        self.assertTrue(any("refresh_seconds" in issue for issue in settings.configuration_issues))
        self.assertTrue(any("school_max_years" in issue for issue in settings.configuration_issues))


if __name__ == "__main__":
    unittest.main()
