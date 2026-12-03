"""验证已安装 Win7 运行时、插件环境和正常桌面生命周期。"""

import argparse
import json
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from unittest import mock


def smoke_rtss():
    """使用独立名称模拟 SDK 内存，验证安装后 x86/x64 指针和只读采集。"""
    import mmap
    import uuid
    from win.fps.rtss import RtssBackend, RtssMapping, tick_count

    name = "PicoMonitorRtssSmoke_" + uuid.uuid4().hex
    data = bytearray(1024)
    struct.pack_into("<5I", data, 0, 0x52545353, 0x20000, 284, 64, 1)
    now = tick_count()
    struct.pack_into("<I260s5I", data, 64, 42, b"game.exe", 0x1000,
                     (now - 1000) & 0xFFFFFFFF, now, 60, 16667)
    with mmap.mmap(-1, len(data), tagname=name) as publisher:
        publisher.write(data)
        backend = RtssBackend(mapping_factory=lambda: RtssMapping(name),
                              foreground=lambda: 42, related=lambda pid: {pid},
                              name=lambda pid: "game.exe")
        try:
            backend.start()
            assert backend.snapshot()["value"] == 60
            assert publisher[:] == data, "读取 RTSS 不应修改共享内存"
        finally:
            backend.close()
            backend.close()
    try:
        RtssMapping(name)
    except OSError:
        pass
    else:
        raise AssertionError("不存在的映射不得被重新创建")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bits", type=int, required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "monitor"))
    launcher = [sys.executable, "-B", str(root / "monitor" / "pico_monitor.py")]
    version = subprocess.check_output(launcher + ["--version"], encoding="utf-8").strip()
    assert version == "pico-monitor " + args.version, version
    for command in (["--help"], ["--sdk-flasher", "--help"], ["--mpremote-cli", "--help"]):
        subprocess.run(launcher + command, check=True, stdout=subprocess.DEVNULL)
    assert struct.calcsize("P") * 8 == args.bits
    smoke_rtss()
    import aiohttp
    import esptool
    import mpremote
    import psutil
    import serial
    import tkinter
    import yaml
    from PIL import Image
    from win32com.client import Dispatch
    assert psutil.virtual_memory().total > 0
    service = Dispatch("WbemScripting.SWbemLocator").ConnectServer(".", r"root\cimv2")
    assert next(iter(service.ExecQuery("SELECT Version FROM Win32_OperatingSystem"))).Version
    with tempfile.TemporaryDirectory() as temp:
        from custom_data import CustomDataManager
        from custom_data.runtime import CustomDataWorker
        directory = Path(temp)
        plugin = directory / "source"
        plugin.mkdir()
        (plugin / "plugin.json").write_text(json.dumps({
            "name": "smoke", "version": "1.0.0", "entry": "main.py",
            "key": "smoke_json", "task": "smoke_task", "zh_name": "安装验收", "interval": 1,
        }), encoding="utf-8")
        (plugin / "main.py").write_text("def collect():\n    return {'value': 42}\n", encoding="utf-8")
        manager = CustomDataManager(directory / "plugins", directory / "envs")
        worker = None
        try:
            definition = manager.import_plugin(plugin)
            manager.install_dependencies(definition.name)
            plugin_python = definition.environment_directory / "Scripts" / "python.exe"
            subprocess.run([str(plugin_python), "-m", "pip", "--version"], check=True)
            worker = CustomDataWorker(definition)
            assert worker.collect() == {"value": 42}
        finally:
            if worker is not None:
                worker.stop()
            manager.close()

    import pico_monitor
    import runtime_platform
    from desktop.win.tray import WindowsTrayApplication
    from desktop.win.power_events import WindowsPowerNotifications

    original_run = WindowsTrayApplication.run
    original_power = WindowsPowerNotifications.start
    failures = []

    def power_start(listener):
        listener.power_api = object()
        result = original_power(listener)
        assert result, "Win7 电源广播窗口未启动"
        return result

    def run(application):
        def verify():
            try:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    icon = application.icon
                    worker = application.worker_process
                    if icon is not None and getattr(icon, "visible", False) and worker is not None:
                        break
                    time.sleep(0.1)
                else:
                    raise AssertionError("托盘或 worker 未启动")
                assert worker.poll() is None
                server = application._win7_control_center
                response = urllib.request.urlopen("http://127.0.0.1:{}/".format(server.port), timeout=10)
                assert response.status == 200
            except BaseException as error:
                failures.append(error)
            finally:
                if application.icon is not None:
                    application._exit(application.icon, None)
        verifier = threading.Thread(target=verify, daemon=True)
        verifier.start()
        result = original_run(application)
        verifier.join(35)
        assert not verifier.is_alive()
        assert application.worker_process is None or application.worker_process.poll() is not None
        return result

    # 保留完整进程管理与管道路径，模拟设备 worker 避免 CI 访问真实设备。
    worker_command = [sys.executable, "-u", "-c", "import sys; [None for line in sys.stdin]"]
    # Hosted runner 是新版 Windows；从全局探测入口模拟 Win7，不让发行标记决定运行策略。
    runtime_platform.runtime_platform.cache_clear()
    with mock.patch.object(WindowsTrayApplication, "_worker_command", return_value=worker_command), \
            mock.patch.object(runtime_platform, "_detect_runtime_platform",
                              return_value=runtime_platform.RuntimePlatform("win32", (6, 1, 7601))), \
            mock.patch.object(WindowsTrayApplication, "run", run), \
            mock.patch.object(WindowsPowerNotifications, "start", power_start), \
            mock.patch.object(sys, "argv", ["pico_monitor.py", "--desktop"]):
        assert pico_monitor.main() == 0
    runtime_platform.runtime_platform.cache_clear()
    if failures:
        raise failures[0]


if __name__ == "__main__":
    main()
