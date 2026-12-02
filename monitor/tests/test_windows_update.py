"""验证 Windows GitHub Release 更新资源选择行为。"""

import io
import unittest
from unittest import mock

from windows_update import WindowsReleaseUpdater


class WindowsReleaseUpdaterTest(unittest.TestCase):
    def test_win7_selects_only_matching_architecture_installer(self):
        updater = WindowsReleaseUpdater("tokyohost/pico-vision", "1.0.0")
        for architecture, bits in (("x86", "32bit"), ("x64", "64bit")):
            name = "OmniWatch-windows-win7-{}-setup-v1.1.0.exe".format(architecture)
            with mock.patch("windows_update.win7_installation", return_value=True), \
                    mock.patch("windows_update.platform.architecture", return_value=(bits, "WindowsPE")):
                self.assertEqual(updater.select_monitor_asset([{"name": name}], "1.1.0")["name"], name)
                with self.assertRaisesRegex(RuntimeError, name):
                    updater.select_monitor_asset([{"name": "OmniWatch-windows-x64-setup-v1.1.0.exe"}], "1.1.0")

    """验证 Windows Monitor 与 Pico 联合更新器。"""

    def test_latest_release_returns_version_and_assets(self):
        """确认 latest 标签会移除版本号前缀。"""
        updater = WindowsReleaseUpdater("owner/repository", "1.0.0")
        assets = [{"name": "asset"}]
        with mock.patch.object(
            updater,
            "_request_json",
            return_value={"tag_name": "v1.1.0", "assets": assets},
        ):
            self.assertEqual(("1.1.0", assets), updater.latest_release("https://updates.example/latest"))

    def test_latest_release_can_return_release_notes(self):
        """确认设备固件检查可以同时取得 Release 更新说明。"""
        updater = WindowsReleaseUpdater("owner/repository", "1.0.0")
        assets = [{"name": "asset"}]
        with mock.patch.object(
            updater,
            "_request_json",
            return_value={"tag_name": "v1.1.0", "assets": assets, "body": "修复显示问题"},
        ):
            self.assertEqual(
                ("1.1.0", assets, "修复显示问题"),
                updater.latest_release("https://updates.example/latest", include_notes=True),
            )

    def test_preview_filter_and_developer_plan(self):
        """验证默认隐藏预览版本，加入计划后可发现预发布并跳过草稿。"""
        updater = WindowsReleaseUpdater("owner/repository", "1.0.0")
        preview = {"tag_name": "v2.0.0-preview.1", "assets": [{"name": "固件"}], "body": "预览说明"}
        with mock.patch.object(updater, "_request_json", return_value=preview):
            self.assertEqual(("1.0.0", [], ""), updater.latest_release(include_notes=True))
        updater.include_preview = True
        with mock.patch.object(updater, "_request_json", return_value=[
            {"tag_name": "v3.0.0-preview", "draft": True}, preview
        ]) as request:
            self.assertEqual(("2.0.0-preview.1", preview["assets"]), updater.latest_release())
            request.assert_called_once_with("https://api.github.com/repos/owner/repository/releases")
        updater.include_preview = False
        with mock.patch.object(updater, "_request_json", return_value=[preview, {"tag_name": "v1.5.0"}]):
            self.assertEqual(("1.5.0", []), updater.latest_release())

    def test_selects_matching_windows_and_pico_assets(self):
        """确认按进程位数和版本选择两个更新资源。"""
        assets = [
            {"name": "OmniWatch-windows-x64-setup-v1.1.0.exe"},
            {"name": "OmniWatch-pico-full-v1.1.0.zip"},
        ]
        updater = WindowsReleaseUpdater("owner/repository", "1.0.0")
        with mock.patch("windows_update.platform.architecture", return_value=("64bit", "WindowsPE")):
            self.assertEqual(
                "OmniWatch-windows-x64-setup-v1.1.0.exe",
                updater.select_monitor_asset(assets, "1.1.0")["name"],
            )
        self.assertEqual(
            "OmniWatch-pico-full-v1.1.0.zip",
            updater.select_pico_asset(assets, "1.1.0")["name"],
        )

    def test_selects_device_specific_pico_asset(self):
        """确认联合更新不会把默认屏幕固件写入其他硬件组合。"""
        name = "OmniWatch-pico-full-v1.1.0-esp32-s3-st7789-2.4inch-10pin-a.zip"
        updater = WindowsReleaseUpdater("owner/repository", "1.0.0")

        selected = updater.select_pico_asset(
            [{"name": name}],
            "1.1.0",
            "esp32-s3",
            "st7789-2.4inch-10pin-a",
        )

        self.assertEqual(name, selected["name"])

    def test_missing_update_url_is_rejected(self):
        """确认没有默认仓库和自定义地址时给出配置错误。"""
        updater = WindowsReleaseUpdater("", "development")
        with self.assertRaisesRegex(RuntimeError, "未配置更新地址"):
            updater.latest_release()

    def test_firmware_update_requires_newer_numeric_version(self):
        """确认固件检查只把更高数字版本识别为可用更新。"""
        self.assertTrue(WindowsReleaseUpdater.firmware_update_available("1.2.3", "1.3.0"))
        self.assertFalse(WindowsReleaseUpdater.firmware_update_available("1.3.0", "1.2.3"))
        self.assertFalse(WindowsReleaseUpdater.firmware_update_available("1.3", "1.3.0"))

    def test_download_reports_byte_progress(self):
        """确认安装包下载会从零开始持续报告已下载字节和总大小。"""
        updater = WindowsReleaseUpdater("owner/repository", "1.0.0")
        response = io.BytesIO(b"installer")
        response.headers = {"Content-Length": "9"}
        progress = []
        with mock.patch("windows_update.urllib.request.urlopen", return_value=response):
            path = updater.download(
                {"name": "setup.exe", "browser_download_url": "https://example/setup"},
                ".exe",
                progress_callback=lambda downloaded, total: progress.append(
                    (downloaded, total)
                ),
            )
        try:
            self.assertEqual([(0, 9), (9, 9)], progress)
        finally:
            updater.remove_file(path)


if __name__ == "__main__":
    unittest.main()
