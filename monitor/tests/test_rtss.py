"""RTSS SDK v2 前缀、前台筛选、生命周期及只读原生映射回归。"""

import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from win.fps.rtss import RtssBackend, layout
from win.fps.monitor import FpsMonitor
from win.fps import rtss_support


def fixture(entries, version=0x20007):
    # SDK RTSS_SHARED_MEMORY / APP_ENTRY: DWORD PID, char name[MAX_PATH],
    # flags, dwTime0, dwTime1, dwFrames, dwFrameTime. 扩展字段由 stride 跳过。
    data = bytearray(64 + 512 * len(entries))
    struct.pack_into("<5I", data, 0, 0x52545353, version, 512, 64, len(entries))
    for index, (pid, start, end, frames) in enumerate(entries):
        offset = 64 + 512 * index
        struct.pack_into("<I260s5I", data, offset, pid, b"game.exe", 0x1000,
                         start, end, frames, 16667)
    return data


class Memory:
    def __init__(self, data):
        self.data, self.size, self.closed = data, len(data), False

    def read(self, offset, size):
        if offset + size > self.size:
            raise ValueError("out of bounds")
        return bytes(self.data[offset:offset + size])

    def close(self):
        self.closed = True


class RtssTest(unittest.TestCase):
    def backend(self, entries, **options):
        self.memory = Memory(fixture(entries))
        defaults = dict(mapping_factory=lambda: self.memory, clock=lambda: 10,
                        ticks=lambda: 2000, foreground=lambda: 42,
                        related=lambda pid: {pid, 43}, name=lambda pid: "game.exe")
        defaults.update(options)
        backend = RtssBackend(**defaults)
        backend.start()
        self.addCleanup(backend.close)
        return backend

    def test_sdk_prefix_and_foreground_priority(self):
        backend = self.backend([(42, 900, 1900, 60), (43, 1000, 2000, 100), (9, 1000, 2000, 200)])
        self.assertEqual(backend.snapshot(), {"value": 60, "source": "rtss",
                                            "process_id": 42, "process_name": "game.exe"})

    def test_related_process_and_unrelated_background(self):
        backend = self.backend([(43, 1000, 2000, 80), (9, 1000, 2000, 200)])
        self.assertEqual(backend.snapshot()["process_id"], 43)
        backend._related = lambda pid: {pid}
        self.assertIsNone(backend.snapshot())
        backend._foreground = lambda: None
        self.assertIsNone(backend.snapshot())

    def test_missing_exited_stale_and_zero_interval(self):
        for row in ((42, 1000, 1000, 60), (42, 0, 2000, 60), (42, 1, 100, 60),
                    (0, 1000, 2000, 60)):
            with self.subTest(row=row):
                backend = self.backend([row], ticks=lambda: 5000)
                self.assertIsNone(backend.snapshot())
        backend = self.backend([(42, 1000, 2000, 60)], name=lambda pid: "")
        self.assertIsNone(backend.snapshot())

    def test_dword_wrap(self):
        backend = self.backend([(42, 0xFFFFFF00, 744, 60)], ticks=lambda: 800)
        self.assertEqual(backend.snapshot()["value"], 60)

    def test_reject_invalid_header_and_bounds(self):
        for field, value in ((0, 0xDEAD), (1, 0x30000), (2, 280), (3, 0),
                             (4, 5000), (2, 0xFFFFFFFF)):
            data = fixture([(42, 1000, 2000, 60)])
            struct.pack_into("<I", data, field * 4, value)
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                layout(data[:20])
        backend = self.backend([(42, 1000, 2000, 60)])
        struct.pack_into("<I", self.memory.data, 16, 2)
        self.assertIsNone(backend.snapshot())
        self.assertTrue(self.memory.closed)

    def test_torn_entry_is_discarded(self):
        backend = self.backend([(42, 1000, 2000, 60)])
        read = self.memory.read
        def changing(offset, size):
            if offset:
                self.memory.data[offset + 276] += 1
            return read(offset, size)
        self.memory.read = changing
        self.assertIsNone(backend.snapshot())

    def test_late_start_retry_shutdown_recovery_and_repeated_close(self):
        clock = [0]
        old = Memory(fixture([(42, 1000, 2000, 60)]))
        new = Memory(fixture([(42, 1000, 2000, 90)]))
        factory = mock.Mock(side_effect=[OSError("missing"), old, new])
        backend = self.backend([], mapping_factory=factory, clock=lambda: clock[0])
        backend.start()
        self.assertIsNone(backend.snapshot())
        self.assertEqual(factory.call_count, 1)
        clock[0] = 5
        self.assertEqual(backend.snapshot()["value"], 60)
        struct.pack_into("<I", old.data, 0, 0xDEAD)
        self.assertIsNone(backend.snapshot())
        self.assertTrue(old.closed)
        clock[0] = 10
        self.assertEqual(backend.snapshot()["value"], 90)
        backend.close()
        backend.close()
        self.assertTrue(new.closed)
        self.assertIsNone(backend.snapshot())

    def test_monitor_keeps_modern_backends_and_selects_rtss_explicitly(self):
        with mock.patch("win.fps.monitor.platform.system", return_value="Windows"), \
                mock.patch("win.fps.monitor.PresentMonBackend") as presentmon, \
                mock.patch("win.fps.monitor.AdlxBackend") as adlx, \
                mock.patch("win.fps.rtss.RtssBackend") as rtss:
            FpsMonitor()
            presentmon.assert_called_once_with()
            adlx.assert_called_once_with()
            rtss.assert_not_called()
            FpsMonitor(backend="rtss")
            rtss.assert_called_once_with()
            self.assertEqual(presentmon.call_count, 1)

    def test_status_accepts_running_custom_install_and_closes_probe(self):
        with mock.patch.object(rtss_support.sys, "platform", "win32"), \
                mock.patch.object(rtss_support, "installation_path", return_value=""), \
                mock.patch.object(rtss_support, "RtssMapping") as mapping:
            result = rtss_support.support_status(selected_backend=True)
            self.assertFalse(result["installationDetected"])
            self.assertTrue(result["sharedMemoryReadable"])
            self.assertTrue(result["selectedBackend"])
            mapping.return_value.close.assert_called_once_with()

    @unittest.skipUnless(sys.platform == "win32", "需要 Windows 共享内存 API")
    def test_native_mapping(self):
        from tools.smoke_win7 import smoke_rtss
        smoke_rtss()

    def test_status_failures_are_nonfatal(self):
        denied = OSError("denied")
        denied.winerror = 5
        for error, status in ((denied, "access_denied"), (OSError("missing"), "not_running"),
                              (ValueError("version"), "incompatible")):
            with self.subTest(status=status), mock.patch.object(rtss_support.sys, "platform", "win32"), \
                    mock.patch.object(rtss_support, "installation_path", return_value="C:/RTSS/RTSS.exe"), \
                    mock.patch.object(rtss_support, "RtssMapping", side_effect=error):
                result = rtss_support.support_status()
                self.assertEqual(result["status"], status)
                self.assertTrue(result["installationDetected"])
                self.assertFalse(result["sharedMemoryReadable"])
                self.assertFalse(result["selectedBackend"])

    @unittest.skipUnless(sys.platform == "win32", "需要 Windows 注册表 API")
    def test_detection_requires_existing_file_and_checks_both_views(self):
        import winreg
        with mock.patch.object(winreg, "OpenKey", side_effect=OSError("missing")) as registry, \
                mock.patch.dict(rtss_support.os.environ, {"ProgramFiles": "C:/Apps"}, clear=True), \
                mock.patch.object(Path, "is_file", return_value=False):
            self.assertEqual(rtss_support.installation_path(), "")
            self.assertEqual(registry.call_count, 4)
            views = {call.args[3] for call in registry.call_args_list}
            self.assertEqual(views, {winreg.KEY_READ | winreg.KEY_WOW64_32KEY,
                                     winreg.KEY_READ | winreg.KEY_WOW64_64KEY})
            with mock.patch.object(Path, "is_file", return_value=True):
                self.assertTrue(rtss_support.installation_path().endswith("RTSS.exe"))


if __name__ == "__main__":
    unittest.main()
