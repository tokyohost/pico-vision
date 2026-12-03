"""验证 Win7 发行版能力、更新源和启动入口。"""

import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from desktop.common import platform
from desktop.common.ui_api.update_api import UpdateApiMixin
from desktop.common.ui_api.bridge import WebViewBridge
from desktop.win.update import WindowsReleaseUpdater
from build_info import GITHUB_REPOSITORY
import runtime_platform
from desktop.win.compatibility import WindowsStrategy, Win7Strategy, windows_strategy


class Win7PlatformTest(unittest.TestCase):
    def setUp(self):
        runtime_platform.runtime_platform.cache_clear()
        self.addCleanup(runtime_platform.runtime_platform.cache_clear)

    def test_legacy_capabilities_are_explicit(self):
        args = SimpleNamespace(sensor_backend=None, sensor_host_enabled=True)
        with mock.patch.object(runtime_platform, "_detect_runtime_platform",
                               return_value=runtime_platform.RuntimePlatform("win32", (6, 1, 7601))):
            platform.configure_collection(args)
        self.assertEqual(args.sensor_backend, "lhm-wmi")
        self.assertTrue(args.windows_legacy)
        self.assertTrue(args.fps_enabled)
        self.assertEqual(args.fps_backend, "rtss")
        self.assertFalse(args.sensor_host_enabled)

    def test_explicit_backend_is_preserved(self):
        args = SimpleNamespace(sensor_backend="off", sensor_host_enabled=True)
        with mock.patch.object(runtime_platform, "_detect_runtime_platform",
                               return_value=runtime_platform.RuntimePlatform("win32", (6, 1, 7601))):
            platform.configure_collection(args)
        self.assertEqual(args.sensor_backend, "off")

    def test_modern_windows_preserves_original_collection_and_ui(self):
        for version in ((6, 2, 9200), (6, 3, 9600), (10, 0, 19045), (10, 0, 22631)):
            with self.subTest(version=version), mock.patch.object(runtime_platform, "_detect_runtime_platform",
                    return_value=runtime_platform.RuntimePlatform("win32", version)), \
                    mock.patch.object(platform, "win7_installation", return_value=True):
                runtime_platform.runtime_platform.cache_clear()
                args = SimpleNamespace(sensor_backend=None, sensor_host_enabled=True)
                platform.configure_collection(args)
                self.assertIsNone(args.sensor_backend)
                self.assertTrue(args.sensor_host_enabled)
                self.assertTrue(args.fps_enabled)
                self.assertIsNone(args.fps_backend)
                self.assertFalse(args.windows_legacy)
                strategy = windows_strategy()
                self.assertIs(type(strategy), WindowsStrategy)
                app = mock.Mock()
                strategy.prepare_desktop(app)
                strategy.initialize_ui(app)
                strategy.run_ui(app)
                self.assertEqual(app.mock_calls, [mock.call._prepare_webview_runtime(),
                    mock.call._initialize_webview(), mock.call.icon.run_detached(), mock.call._start_webview_loop()])

    def test_win7_strategy_is_selected_without_installation_marker(self):
        with mock.patch.object(runtime_platform, "_detect_runtime_platform",
                return_value=runtime_platform.RuntimePlatform("win32", (6, 1, 7601))) as detect, \
                mock.patch.object(platform, "win7_installation", return_value=False):
            strategy = windows_strategy()
            self.assertIs(type(strategy), Win7Strategy)
            args = SimpleNamespace(sensor_backend=None, sensor_host_enabled=True)
            platform.configure_collection(args)
            self.assertIs(windows_strategy(), strategy)
            detect.assert_called_once_with()
            app = mock.Mock()
            strategy.prepare_desktop(app)
            strategy.initialize_ui(app)
            strategy.run_ui(app)
            self.assertEqual(app.mock_calls, [mock.call._prepare_win7_control_center(), mock.call.icon.run()])
            self.assertTrue(strategy.window_power_notifications)

    def test_runtime_version_uses_actual_platform_version_once(self):
        reported = mock.MagicMock(platform_version=(10, 0, 22631))
        system = SimpleNamespace(platform="win32", getwindowsversion=mock.Mock(return_value=reported))
        with mock.patch.object(runtime_platform, "sys", system):
            first = runtime_platform.runtime_platform()
            self.assertIs(runtime_platform.runtime_platform(), first)
            self.assertEqual(first.windows_version, (10, 0, 22631))
            system.getwindowsversion.assert_called_once_with()

    @unittest.skipUnless(sys.platform == "win32", "需要 Windows 原生桌面 API")
    def test_application_repository_does_not_change_firmware_repository(self):
        from desktop.win.tray import WindowsTrayApplication
        app = WindowsTrayApplication.__new__(WindowsTrayApplication)
        api = SimpleNamespace(_application=app)
        with mock.patch("desktop.win.tray.win7_installation", return_value=True):
            self.assertEqual(UpdateApiMixin._application_repository(api), "tokyohost/pico-vision")
        with mock.patch("desktop.win.tray.win7_installation", return_value=False):
            self.assertEqual(UpdateApiMixin._application_repository(api), GITHUB_REPOSITORY)
        self.assertEqual(GITHUB_REPOSITORY, "tokyohost/omniwatch-doc")

    @unittest.skipUnless(sys.platform == "win32", "需要 Windows 原生注册表 API")
    def test_restart_and_autostart_share_relocated_entry(self):
        from desktop.win.tray import WindowsTrayApplication
        from desktop.win.autostart import AutostartMixin
        executable = str(Path("C:/New location/python/pythonw.exe"))
        with mock.patch.object(platform.sys, "executable", executable), \
                mock.patch.object(platform.sys, "frozen", False, create=True), \
                mock.patch("desktop.win.tray.subprocess.Popen") as launch:
            command = platform.desktop_command()
            self.assertEqual(command[0], executable)
            self.assertEqual(command[-1], "--desktop")
            self.assertEqual(Path(command[1]).name, "pico_monitor.py")
            self.assertEqual(AutostartMixin._autostart_command(), subprocess.list2cmdline(command))
            WindowsTrayApplication._schedule_monitor_installer("download.exe")
            environment = launch.call_args.kwargs["env"]
            self.assertEqual(environment["PICO_UPDATE_TARGET"], command[0])
            self.assertEqual(environment["PICO_UPDATE_ARGUMENTS"], subprocess.list2cmdline(command[1:]))
            self.assertEqual(platform.desktop_command(["--desktop", "--dev"])[1:],
                             [command[1], "--desktop", "--dev"])

    @unittest.skipUnless(sys.platform == "win32", "需要 Windows 原生桌面 API")
    def test_application_check_reports_missing_win7_asset(self):
        from desktop.win.tray import WindowsTrayApplication
        app = WindowsTrayApplication.__new__(WindowsTrayApplication)
        app.settings = {}
        app._get_device_connection = lambda: {}
        with mock.patch("desktop.win.tray.win7_installation", return_value=True), \
                mock.patch("desktop.win.update.win7_installation", return_value=True), \
                mock.patch("desktop.win.update.platform.architecture", return_value=("32bit", "WindowsPE")), \
                mock.patch.object(WindowsReleaseUpdater, "latest_release", return_value=("99.0.0", [], "")):
            result = WebViewBridge(app)._check_update({"category": "application"})
        self.assertFalse(result["assetAvailable"])
        self.assertIn("OmniWatch-windows-win7-x86-setup-v99.0.0.exe", result["assetError"])


if __name__ == "__main__":
    unittest.main()
