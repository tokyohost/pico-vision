"""Regression tests for device rediscovery after Windows resumes."""

import ctypes
import threading
import unittest
from unittest import mock

from monitor_core.service import MonitorService
from monitor_core.tray_commands import _dispatch_tray_command
from win.power_events import (
    PBT_APMRESUMEAUTOMATIC,
    WindowsPowerNotifications,
)
from win.tray import WindowsTrayApplication


class FakePowerApi:
    def __init__(self):
        self.register_calls = 0
        self.unregister_calls = []

    def PowerRegisterSuspendResumeNotification(
        self, flags, parameters, registration
    ):
        del parameters
        self.register_calls += 1
        self.flags = flags
        ctypes.cast(
            registration,
            ctypes.POINTER(ctypes.c_void_p),
        ).contents.value = 123
        return 0

    def PowerUnregisterSuspendResumeNotification(self, registration):
        self.unregister_calls.append(registration.value)
        return 0


class WindowsPowerResumeTest(unittest.TestCase):
    def test_win7_strategy_does_not_access_modern_power_api(self):
        api = mock.Mock()
        factory = mock.Mock()
        listener = WindowsPowerNotifications(mock.Mock(), power_api=api, window_factory=factory, use_window=True)
        self.assertTrue(listener.start())
        listener.stop()
        api.PowerRegisterSuspendResumeNotification.assert_not_called()
        factory.return_value.stop.assert_called_once_with()

    def test_window_factory_exception_does_not_prevent_desktop_startup(self):
        listener = WindowsPowerNotifications(mock.Mock(), use_window=True,
                                             window_factory=mock.Mock(side_effect=OSError("窗口不可用")))
        self.assertFalse(listener.start())
        listener.stop()

    def test_missing_api_uses_window_and_supports_repeated_lifecycle(self):
        """Win7 缺少回调 API 时接收窗口通知，重复启停不泄漏监听器。"""
        callback = mock.Mock()
        factory = mock.Mock()
        listener = WindowsPowerNotifications(callback, power_api=object(), window_factory=factory)
        for _ in range(2):
            self.assertTrue(listener.start())
            self.assertTrue(listener.start())
            handler = factory.call_args.args[0]
            handler(None, 4, None)
            handler(None, PBT_APMRESUMEAUTOMATIC, None)
            listener.stop()
            listener.stop()
        self.assertEqual(factory.call_count, 2)
        self.assertEqual(factory.return_value.stop.call_count, 2)
        self.assertEqual(callback.call_count, 2)

    def test_window_registration_failure_is_nonfatal(self):
        window = mock.Mock()
        window.start.return_value = False
        listener = WindowsPowerNotifications(mock.Mock(), power_api=object(), window_factory=lambda _: window)
        self.assertFalse(listener.start())
        listener.stop()
        window.stop.assert_not_called()

    def test_native_registration_failure_is_nonfatal(self):
        api = mock.Mock()
        api.PowerRegisterSuspendResumeNotification.return_value = 5
        listener = WindowsPowerNotifications(mock.Mock(), power_api=api)
        self.assertFalse(listener.start())
        listener.stop()
        api.PowerUnregisterSuspendResumeNotification.assert_not_called()

    def test_native_resume_notification_invokes_callback(self):
        callback = mock.Mock()
        api = FakePowerApi()
        notifications = WindowsPowerNotifications(callback, power_api=api)

        self.assertTrue(notifications.start())
        notifications._handle_notification(None, 4, None)
        callback.assert_not_called()
        notifications._handle_notification(
            None, PBT_APMRESUMEAUTOMATIC, None
        )
        callback.assert_called_once_with()

        notifications.stop()
        self.assertEqual(api.unregister_calls, [123])

    def test_tray_forwards_resume_to_worker(self):
        application = WindowsTrayApplication.__new__(WindowsTrayApplication)
        application._write_worker_command = mock.Mock(return_value=True)

        application._handle_windows_resume()

        application._write_worker_command.assert_called_once_with(
            "RESUME_PROBE\n"
        )

    def test_resume_command_requests_forced_probe(self):
        service = mock.Mock()

        self.assertFalse(_dispatch_tray_command(service, "RESUME_PROBE"))

        service.request_resume_probe.assert_called_once_with()

    def test_resume_probe_discards_stale_connected_transport(self):
        service = MonitorService.__new__(MonitorService)
        service.client = mock.Mock()
        service.client.is_connected = True
        service.runtime_reconnect_requested = threading.Event()
        service.active_probe_requested = threading.Event()
        service.resume_probe_requested = threading.Event()
        service._stop_transmit_worker = mock.Mock()

        service.request_resume_probe()
        service._apply_pending_runtime_reconnect()

        service._stop_transmit_worker.assert_called_once_with(wait=True)
        service.client.close.assert_called_once_with()
        self.assertTrue(service.active_probe_requested.is_set())
        self.assertFalse(service.resume_probe_requested.is_set())
        self.assertFalse(service.runtime_reconnect_requested.is_set())


if __name__ == "__main__":
    unittest.main()
