"""只读接入已运行的 LibreHardwareMonitor WMI 提供器。"""

import logging
import re

from collectTask.strategy.base import number


LOGGER = logging.getLogger("pico-monitor.lhm-wmi")
GPU_TYPES = {"gpunvidia", "gpuamd", "gpuintel"}


def _reading(hardware, kind, *names):
    for name in names:
        value = hardware["readings"].get((kind, name.casefold()))
        if value is not None:
            return value
    return None


def _snapshot(hardware_rows, sensor_rows):
    hardware = {
        row.Identifier: {"name": row.Name, "type": row.HardwareType, "readings": {}}
        for row in hardware_rows
    }
    for row in sensor_rows:
        parent = hardware.get(row.Parent)
        value = number(row.Value)
        if parent is not None and row.Name and value is not None:
            parent["readings"][(str(row.SensorType).casefold(), row.Name.casefold())] = value

    raw_hardware = []
    disks = []
    gpu = None
    gpu_watts = None
    cpu_packages = []
    for identifier, item in hardware.items():
        kind = str(item["type"]).casefold()
        readings = item["readings"]
        if kind in {"cpu", "motherboard", "superio", "embeddedcontroller"}:
            raw_hardware.append({
                "type": item["type"],
                "sensors": [
                    {"type": sensor_type, "name": name, "value": value}
                    for (sensor_type, name), value in readings.items()
                    if sensor_type == "temperature"
                ],
            })
        if kind == "cpu":
            watts = _reading(item, "power", "CPU Package", "Package")
            if watts is not None and watts >= 0:
                cpu_packages.append(watts)
        if kind in GPU_TYPES and gpu is None:
            temperature = _reading(item, "temperature", "GPU Core", "GPU Temperature")
            percent = _reading(item, "load", "GPU Core")
            watts = _reading(item, "power", "GPU Board Power", "GPU Package", "GPU Power")
            if any(value is not None for value in (temperature, percent, watts)):
                gpu_watts = watts if watts is not None and watts >= 0 else None
                gpu = {"name": item["name"], "temperature_c": temperature,
                       "percent": percent, "power_watts": gpu_watts}
        if kind in {"storage", "hdd"}:
            temperature = _reading(item, "temperature", "Temperature", "Drive Temperature", "Composite Temperature")
            # LHM 0.9.4 的存储标识末尾是 Windows 物理盘编号，不能用型号区分同型盘。
            drive = re.fullmatch(r"/[^/]+/(\d+)", identifier)
            if drive and temperature is not None:
                disks.append({"name": "DISK" + drive[1],
                              "temperature_c": temperature})

    power = None
    if cpu_packages:
        power = {"watts": sum(cpu_packages), "scope": "cpu_package", "source": "lhm_wmi"}
    if gpu_watts is not None:
        power = {"watts": sum(cpu_packages) + gpu_watts,
                 "scope": "cpu_gpu" if cpu_packages else "gpu", "source": "lhm_wmi"}
    return {"hardware": raw_hardware, "gpu": gpu, "disks": disks, "power": power}


class LhmWmiBackend:
    """在采集调用所在的线程建立并释放 COM 会话。"""

    partial_snapshot = True
    source = "lhm_wmi"

    def __init__(self):
        self._reported_failure = False

    def start(self):
        """WMI 提供器由用户启动。"""

    def close(self):
        """每次查询结束时已释放 COM 会话。"""

    def snapshot(self):
        try:
            import pythoncom
            import pywintypes
            from win32com.client import Dispatch
        except (ImportError, OSError) as error:
            return self._unavailable(error)

        pythoncom.CoInitialize()
        try:
            service = Dispatch("WbemScripting.SWbemLocator").ConnectServer(
                ".", r"root\LibreHardwareMonitor"
            )
            result = _snapshot(
                service.ExecQuery("SELECT Identifier, Name, HardwareType FROM Hardware"),
                service.ExecQuery("SELECT Parent, Name, SensorType, Value FROM Sensor"),
            )
        except pywintypes.com_error as error:
            return self._unavailable(error)
        finally:
            service = None
            pythoncom.CoUninitialize()
        self._reported_failure = False
        return result

    def _unavailable(self, error):
        if not self._reported_failure:
            LOGGER.warning("LibreHardwareMonitor WMI 不可用：%s", error)
            self._reported_failure = True
        return {}
