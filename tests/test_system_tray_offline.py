import unittest
from unittest.mock import Mock, patch

from activator.system_tray import SystemTray
from activator.ui import ActivationProgramApp


class SystemTrayOfflineTests(unittest.TestCase):
    def test_tray_action_is_queued_on_tk_thread(self):
        root = Mock()
        callback = Mock()
        tray = SystemTray.__new__(SystemTray)
        tray.root = root

        action = tray._dispatch(callback)
        action(None, None)

        root.after.assert_called_once_with(0, callback)
        callback.assert_not_called()

    def test_tray_backend_failure_does_not_prevent_gui_start(self):
        mock_pystray = Mock()
        mock_pystray.Icon.return_value.run_detached.side_effect = RuntimeError("no tray host")
        with patch("activator.system_tray.pystray", mock_pystray), patch("activator.system_tray.sys.platform", "win32"):
            tray = SystemTray(
                Mock(),
                on_open=Mock(),
                on_refresh=Mock(),
                on_connection_status=Mock(),
                on_exit=Mock(),
            )
        self.assertFalse(tray.available)

    def test_tray_is_unavailable_until_backend_setup_completes(self):
        mock_pystray = Mock()
        with patch("activator.system_tray.pystray", mock_pystray), patch("activator.system_tray.sys.platform", "win32"):
            tray = SystemTray(
                Mock(),
                on_open=Mock(),
                on_refresh=Mock(),
                on_connection_status=Mock(),
                on_exit=Mock(),
            )

            self.assertFalse(tray.available)
            icon = Mock()
            mock_pystray.Icon.return_value.run_detached.call_args.kwargs["setup"](icon)
            self.assertTrue(icon.visible)
            self.assertTrue(tray.available)

    def test_linux_does_not_start_unverified_tray_backend(self):
        mock_pystray = Mock()
        with patch("activator.system_tray.pystray", mock_pystray), patch("activator.system_tray.sys.platform", "linux"):
            tray = SystemTray(
                Mock(),
                on_open=Mock(),
                on_refresh=Mock(),
                on_connection_status=Mock(),
                on_exit=Mock(),
            )

        self.assertFalse(tray.available)
        mock_pystray.Icon.assert_not_called()

    def test_close_hides_window_when_tray_is_available(self):
        app = ActivationProgramApp.__new__(ActivationProgramApp)
        app._system_tray = Mock(available=True)
        app.root = Mock()
        app._on_close = Mock()

        app._hide_to_tray()

        app.root.withdraw.assert_called_once_with()
        app._on_close.assert_not_called()

    def test_close_exits_normally_without_tray(self):
        app = ActivationProgramApp.__new__(ActivationProgramApp)
        app._system_tray = Mock(available=False)
        app.root = Mock()
        app._on_close = Mock()

        app._hide_to_tray()

        app.root.withdraw.assert_not_called()
        app._on_close.assert_called_once_with()

    def test_enabling_low_resource_mode_reschedules_active_refresh(self):
        app = ActivationProgramApp.__new__(ActivationProgramApp)
        app.low_resource_var = Mock()
        app.low_resource_var.get.return_value = True
        app.refresh_seconds_var = Mock()
        app.auto_refresh_var = Mock()
        app.auto_refresh_var.get.return_value = True
        app._set_status = Mock()
        app._save_settings = Mock()
        app._schedule_auto_refresh = Mock()

        app._on_low_resource_toggle()

        app.refresh_seconds_var.set.assert_called_once_with("30")
        app._save_settings.assert_called_once_with()
        app._schedule_auto_refresh.assert_called_once_with()

    def test_low_resource_toggle_does_not_start_disabled_auto_refresh(self):
        app = ActivationProgramApp.__new__(ActivationProgramApp)
        app.low_resource_var = Mock()
        app.low_resource_var.get.return_value = True
        app.refresh_seconds_var = Mock()
        app.auto_refresh_var = Mock()
        app.auto_refresh_var.get.return_value = False
        app._set_status = Mock()
        app._save_settings = Mock()
        app._schedule_auto_refresh = Mock()

        app._on_low_resource_toggle()

        app._schedule_auto_refresh.assert_not_called()


if __name__ == "__main__":
    unittest.main()
