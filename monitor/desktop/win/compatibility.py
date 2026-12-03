"""根据进程启动时的 Windows 版本选择增量兼容策略。"""

from runtime_platform import runtime_platform


class WindowsStrategy:
    """保留现有 Windows 的 WebView、SensorHost 和 FPS 路径。"""

    window_power_notifications = False
    elevate_source_desktop = False
    browser_control_center = False
    fps_backend = None

    def configure_collection(self, arguments):
        """默认策略不修改用户选择的采集后端。"""
        arguments.windows_legacy = False
        arguments.fps_enabled = True
        arguments.fps_backend = self.fps_backend

    def prepare_desktop(self, application):
        application._prepare_webview_runtime()

    def initialize_ui(self, application):
        application._initialize_webview()

    def run_ui(self, application):
        application.icon.run_detached()
        application._start_webview_loop()


class Win7Strategy(WindowsStrategy):
    """通过 Win7 可用的接口提供相同的桌面和采集功能。"""

    window_power_notifications = True
    elevate_source_desktop = True
    browser_control_center = True
    fps_backend = "rtss"

    def configure_collection(self, arguments):
        arguments.windows_legacy = True
        arguments.fps_enabled = True
        arguments.fps_backend = self.fps_backend
        if getattr(arguments, "sensor_host_enabled", True) and not getattr(arguments, "sensor_backend", None):
            arguments.sensor_backend = "lhm-wmi"
        arguments.sensor_host_enabled = False

    def prepare_desktop(self, application):
        application._prepare_win7_control_center()

    def initialize_ui(self, application):
        """浏览器由用户打开，桌面启动时无需创建 WebView 窗口。"""

    def run_ui(self, application):
        application.icon.run()


_WINDOWS_STRATEGY = WindowsStrategy()
_WIN7_STRATEGY = Win7Strategy()


def windows_strategy():
    """只按系统版本选择策略，安装包标记不参与能力判断。"""
    runtime = runtime_platform()
    if runtime.name == "win32" and runtime.windows_version[:2] < (6, 2):
        return _WIN7_STRATEGY
    return _WINDOWS_STRATEGY
