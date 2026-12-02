"""Windows 系统休眠与唤醒通知适配。"""

import ctypes
import logging
import threading
from ctypes import wintypes


LOGGER = logging.getLogger("pico-monitor.windows-update")

DEVICE_NOTIFY_CALLBACK = 2
PBT_APMRESUMEAUTOMATIC = 0x0012


_CALLBACK_TYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    wintypes.ULONG,
    wintypes.LPVOID,
    wintypes.ULONG,
    wintypes.LPVOID,
)


class _DeviceNotifySubscribeParameters(ctypes.Structure):
    """描述 Windows 电源回调函数及其关联上下文。"""
    _fields_ = (
        ("callback", _CALLBACK_TYPE),
        ("context", wintypes.LPVOID),
    )


class WindowsPowerNotifications:
    """注册 Windows 自动恢复通知，唤醒后复用设备重探测回调。"""

    def __init__(self, on_resume, power_api=None, window_factory=None, use_window=False):
        """保存恢复处理器和可替换的原生电源 API。"""
        self.on_resume = on_resume
        self.power_api = power_api
        self.use_window = use_window
        self._window_factory = window_factory or _PowerBroadcastWindow
        self._window = None
        self.registration = wintypes.HANDLE()
        self._callback = _CALLBACK_TYPE(self._handle_notification)
        self._parameters = _DeviceNotifySubscribeParameters(
            self._callback,
            None,
        )

    def _handle_notification(self, context, event_type, setting):
        """仅处理自动唤醒事件，阻止 Python 异常穿过 Win32 回调边界。"""
        del context, setting
        if event_type == PBT_APMRESUMEAUTOMATIC:
            try:
                self.on_resume()
            except Exception:
                # 原生回调边界不能传播 Python 异常，否则可能终止系统消息处理。
                LOGGER.exception("Windows 恢复后的设备重新探测请求失败")
        return 0

    def start(self):
        """注册电源通知，不支持或注册失败时返回 False。"""
        if self.registration.value:
            return True
        if self._window is not None:
            return True
        if self.use_window:
            return self._start_window()
        api = self.power_api
        if api is None:
            try:
                api = ctypes.windll.powrprof
            except (AttributeError, OSError):
                return False
            self.power_api = api
        registration = wintypes.HANDLE()
        register = getattr(api, "PowerRegisterSuspendResumeNotification", None)
        if register is None:
            return self._start_window()
        try:
            result = register(DEVICE_NOTIFY_CALLBACK, ctypes.byref(self._parameters), ctypes.byref(registration))
        except (AttributeError, OSError):
            LOGGER.exception("注册 Windows 电源恢复通知失败")
            return False
        if result != 0:
            LOGGER.warning("注册 Windows 电源恢复通知失败：错误码=%s", result)
            return False
        self.registration = registration
        return True

    def _start_window(self):
        """创建 Win7 广播监听，注册失败不阻断桌面启动。"""
        try:
            window = self._window_factory(self._handle_notification)
            if window.start():
                self._window = window
                return True
        except Exception:
            LOGGER.exception("Windows 电源窗口监听注册异常")
        LOGGER.warning("Windows 电源窗口监听启动失败，继续启动桌面")
        return False

    def stop(self):
        """释放原生电源通知注册，支持重复关闭。"""
        if self._window is not None:
            self._window.stop()
            self._window = None
        if not self.registration.value or self.power_api is None:
            return
        try:
            result = self.power_api.PowerUnregisterSuspendResumeNotification(
                self.registration
            )
            if result != 0:
                LOGGER.warning("注销 Windows 电源恢复通知失败：错误码=%s", result)
        except (AttributeError, OSError):
            LOGGER.exception("注销 Windows 电源恢复通知失败")
        finally:
            self.registration = wintypes.HANDLE()


class _PowerBroadcastWindow:
    """在专用消息线程中接收 Win7 顶层窗口电源广播。"""

    def __init__(self, callback):
        self.callback = callback
        self.ready = threading.Event()
        self.window = None
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self._run, name="Windows电源通知", daemon=True)
        self.thread.start()
        self.ready.wait()
        return self.window is not None

    def _run(self):
        try:
            self._pump_messages()
        except Exception:
            LOGGER.exception("Windows 电源广播线程失败")
        finally:
            self.ready.set()

    def _pump_messages(self):
        """创建隐藏顶层窗口；消息窗口无法接收系统广播。"""
        import win32api
        import win32con
        import win32gui

        class_name = "OmniWatchPower{}".format(id(self))
        instance = win32api.GetModuleHandle(None)

        def handle(window, message, wparam, lparam):
            if message == win32con.WM_POWERBROADCAST:
                self.callback(None, wparam, None)
                return 1
            if message == win32con.WM_CLOSE:
                win32gui.DestroyWindow(window)
                return 0
            if message == win32con.WM_DESTROY:
                win32gui.PostQuitMessage(0)
                return 0
            return win32gui.DefWindowProc(window, message, wparam, lparam)

        registered = False
        try:
            window_class = win32gui.WNDCLASS()
            window_class.hInstance = instance
            window_class.lpszClassName = class_name
            window_class.lpfnWndProc = handle
            win32gui.RegisterClass(window_class)
            registered = True
            self.window = win32gui.CreateWindow(class_name, class_name, 0, 0, 0, 0, 0, 0, 0, instance, None)
            self.ready.set()
            win32gui.PumpMessages()
        except Exception:
            LOGGER.exception("Windows 电源广播窗口失败")
        finally:
            self.ready.set()
            if self.window and win32gui.IsWindow(self.window):
                win32gui.DestroyWindow(self.window)
            self.window = None
            if registered:
                win32gui.UnregisterClass(class_name, instance)

    def stop(self):
        import win32con
        import win32gui

        if self.window:
            win32gui.PostMessage(self.window, win32con.WM_CLOSE, 0, 0)
        if self.thread is not None:
            self.thread.join()
