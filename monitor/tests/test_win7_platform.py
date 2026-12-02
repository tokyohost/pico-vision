"""验证 Win7 发行版能力、更新源和启动入口。"""

import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from desktop.common import platform
from desktop.common.ui_api.update_api import UpdateApiMixin
from desktop.common.ui_api.bridge import WebViewBridge
from desktop.win.update import WindowsReleaseUpdater
from desktop.win.tray import WindowsTrayApplication
from desktop.win.autostart import AutostartMixin
from build_info import GITHUB_REPOSITORY


class Win7PlatformTest(unittest.TestCase):
    def test_legacy_capabilities_are_explicit(self):
        args = SimpleNamespace(sensor_backend=None, sensor_host_enabled=True)
        with mock.patch.object(platform, "win7_installation", return_value=True):
            platform.configure_collection(args)
        self.assertEqual(args.sensor_backend, "lhm-wmi")
        self.assertTrue(args.windows_legacy)
        self.assertFalse(args.fps_enabled)
        self.assertFalse(args.sensor_host_enabled)

    def test_explicit_backend_is_preserved(self):
        args = SimpleNamespace(sensor_backend="off", sensor_host_enabled=True)
        with mock.patch.object(platform, "win7_installation", return_value=True):
            platform.configure_collection(args)
        self.assertEqual(args.sensor_backend, "off")

    def test_application_repository_does_not_change_firmware_repository(self):
        app = WindowsTrayApplication.__new__(WindowsTrayApplication)
        api = SimpleNamespace(_application=app)
        with mock.patch("desktop.win.tray.win7_installation", return_value=True):
            self.assertEqual(UpdateApiMixin._application_repository(api), "tokyohost/pico-vision")
        with mock.patch("desktop.win.tray.win7_installation", return_value=False):
            self.assertEqual(UpdateApiMixin._application_repository(api), GITHUB_REPOSITORY)
        self.assertEqual(GITHUB_REPOSITORY, "tokyohost/omniwatch-doc")

    def test_restart_and_autostart_share_relocated_entry(self):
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

    def test_application_check_reports_missing_win7_asset(self):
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
