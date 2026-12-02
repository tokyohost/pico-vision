"""SensorHost 生命周期和采集转换测试。"""

import unittest
import importlib.util
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from collectTask.tasks.win.sensor_host import SensorHostTask
from collectTask.tasks.win.windows_disk_space import WindowsDiskSpaceTask
from collectTask.tasks.disk_rate import DiskRateTask
from collectTask.tasks.disk_common import publish_disk_snapshot
from collectTask.tasks.gpu import GpuTask
from collectTask.tasks.power import PowerTask
from win.lhm_wmi import _snapshot as wmi_snapshot


def load_sensor_host_manager():
    """直接加载 SensorHost 模块，避免 win 包初始化引入托盘依赖。"""
    return load_sensor_host_module().SensorHostManager


def load_sensor_host_module():
    """加载 SensorHost 模块，便于测试模块级常量和依赖。"""
    module_path = Path(__file__).resolve().parents[1] / "win" / "sensor_host.py"
    spec = importlib.util.spec_from_file_location("sensor_host_under_test", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SensorHostTaskTest(unittest.TestCase):
    """验证 SensorHost 采集任务的标准字段转换。"""

    def test_wmi_temperatures_merge_by_physical_drive_and_clear_when_provider_stops(self):
        hardware = [
            SimpleNamespace(Identifier="/intelcpu/0", Name="CPU", HardwareType="Cpu"),
            SimpleNamespace(Identifier="/gpu-nvidia/0", Name="GPU", HardwareType="GpuNvidia"),
            SimpleNamespace(Identifier="/hdd/0", Name="Same model", HardwareType="Storage"),
            SimpleNamespace(Identifier="/nvme/1", Name="Same model", HardwareType="Storage"),
        ]
        sensors = [
            SimpleNamespace(Parent="/intelcpu/0", Name="CPU Package", SensorType="Temperature", Value=52),
            SimpleNamespace(Parent="/intelcpu/0", Name="CPU Package", SensorType="Power", Value=21),
            SimpleNamespace(Parent="/gpu-nvidia/0", Name="GPU Core", SensorType="Temperature", Value=61),
            SimpleNamespace(Parent="/gpu-nvidia/0", Name="GPU Power", SensorType="Power", Value=35),
            SimpleNamespace(Parent="/hdd/0", Name="Temperature", SensorType="Temperature", Value=30),
            SimpleNamespace(Parent="/nvme/1", Name="Temperature", SensorType="Temperature", Value=38),
        ]
        disks = [{"name": "DISK0", "total_bytes": 100}, {"name": "DISK1", "total_bytes": 200}]
        collector = SimpleNamespace(
            sensor_backend="lhm-wmi",
            sensor_host=mock.Mock(),
            sensor_host_metric_expirations={},
            history_states={},
            gpu_history=[],
            power_history=[],
            _disk_task_snapshot={"disk": {}, "disks": disks, "physical_disks": disks},
        )
        collector.mark_sensor_host_metric_available = lambda name: (
            collector.sensor_host_metric_expirations.update({name: 1})
        )
        collector.sensor_host.partial_snapshot = True
        collector.sensor_host.source = "lhm_wmi"
        snapshot = wmi_snapshot(hardware, sensors)
        collector.sensor_host.snapshot.side_effect = [snapshot, {}, snapshot, wmi_snapshot(hardware, sensors[:1])]
        task = SensorHostTask(collector)

        active = task.collect()
        self.assertNotIn("cpu", active)
        self.assertEqual(collector._sensor_host_cpu_fragment["temperature_c"], 52)
        self.assertEqual(active["gpu"]["temperature_c"], 61)
        self.assertEqual(active["power"]["watts"], 56)
        self.assertEqual(active["power"]["scope"], "cpu_gpu")
        self.assertEqual([disk["temperature_c"] for disk in active["physical_disks"]], [30, 38])
        self.assertEqual([disk["total_bytes"] for disk in active["disks"]], [100, 200])
        # 模拟速率任务在两次传感器采样之间发布新值，温度失效不得清除这些字段。
        publish_disk_snapshot(collector, physical_disks=[{"name": "DISK0", "read_bps": 4096}],
                              physical_fields=("read_bps",))
        stopped = task.collect()
        self.assertEqual(collector.sensor_host_metric_expirations, {})
        self.assertEqual(collector._sensor_host_cpu_fragment, {})
        self.assertEqual([disk["temperature_c"] for disk in stopped["physical_disks"]], [None, None])
        self.assertEqual(stopped["physical_disks"][0]["read_bps"], 4096)
        self.assertNotIn("gpu", stopped)
        self.assertNotIn("power", stopped)
        # 提供器退出后让原采集任务接管，避免传感器任务覆盖另一来源的有效值。
        collector.is_sensor_host_metric_available = lambda name: name in collector.sensor_host_metric_expirations
        collector.gpu_monitor = mock.Mock()
        collector.gpu_monitor.snapshot.return_value = (None, 0)
        collector.power_monitor = mock.Mock()
        collector.power_monitor.snapshot.return_value = {"watts": None, "source": "unavailable"}
        self.assertEqual(GpuTask(collector).collect(), {"gpu": None})
        self.assertIsNone(PowerTask(collector).collect()["power"]["watts"])
        self.assertEqual([disk["temperature_c"] for disk in task.collect()["physical_disks"]], [30, 38])
        partial = task.collect()
        self.assertNotIn("gpu", partial)
        self.assertEqual(set(collector.sensor_host_metric_expirations), {"cpu_temperature"})

    def test_collect_converts_snapshot_to_monitor_fragment(self):
        """确认 SensorHost 快照会转换为 CPU、GPU、功耗和磁盘字段。"""
        collector = SimpleNamespace(
            sensor_host=mock.Mock(),
            histories={"cpu": [], "memory": []},
            history_states={},
            gpu_history=[],
            power_history=[],
            mark_sensor_host_metric_available=mock.Mock(),
            _disk_task_snapshot={"disk": {}, "disks": [], "physical_disks": []},
        )
        collector.sensor_host.snapshot.return_value = {
            "cpu": {"percent": 12.3, "frequency_ghz": 4.2, "temperature_c": 55.0},
            "memory": {
                "physical": {"percent": 67.8, "used_bytes": 600, "available_bytes": 400},
                "virtual": {"percent": 75.0, "used_bytes": 1500, "available_bytes": 500},
            },
            "gpu": {
                "name": "GPU",
                "percent": 45,
                "temperature_c": 60,
                "dedicated_memory_used_bytes": 1024,
                "dedicated_memory_total_bytes": 2048,
            },
            "power": {"watts": 88.8, "source": "librehardwaremonitor", "scope": "cpu_gpu"},
            "disks": [{"name": "Disk0", "temperature_c": 40}],
        }

        fragment = SensorHostTask(collector).collect()

        self.assertEqual(fragment["cpu"]["temperature_c"], 55.0)
        self.assertEqual(fragment["memory"]["total_bytes"], 1000)
        self.assertEqual(fragment["memory"]["used_bytes"], 600)
        self.assertEqual(fragment["gpu"]["source"], "sensor_host")
        self.assertEqual(fragment["power"]["watts"], 88.8)
        self.assertEqual(fragment["disks"][0]["temperature_c"], 40.0)
        collector.mark_sensor_host_metric_available.assert_has_calls([
            mock.call("cpu"),
            mock.call("memory"),
            mock.call("gpu"),
            mock.call("power"),
        ])

    def test_sensor_host_disk_percent_does_not_publish_fake_capacity(self):
        """确认 SensorHost 只有占用百分比时不会伪造容量字节。"""
        collector = SimpleNamespace(
            sensor_host=mock.Mock(),
            histories={"cpu": [], "memory": []},
            history_states={},
            gpu_history=[],
            power_history=[],
            disk_io_histories={},
            mark_sensor_host_metric_available=mock.Mock(),
            _disk_task_snapshot={"disk": {}, "disks": [], "physical_disks": []},
        )
        collector.sensor_host.snapshot.return_value = {
            "disks": [{"name": "HP SSD FX700 1TB", "used_space_percent": 76.6}],
        }

        fragment = SensorHostTask(collector).collect()

        self.assertEqual(fragment["disk"], {"percent": 76.6})
        self.assertNotIn("used_bytes", fragment["disks"][0])
        self.assertNotIn("total_bytes", fragment["disks"][0])
        collector.mark_sensor_host_metric_available.assert_any_call("disk_space_percent")

    @mock.patch("monitor_core.collectors.disk.psutil.disk_io_counters")
    @mock.patch("monitor_core.collectors.disk.time.monotonic", return_value=10.0)
    def test_disk_rates_fall_back_when_sensor_host_rates_are_null(self, monotonic, counters):
        """确认磁盘传感器空值可由系统计数器补齐，恢复后重新采用 SensorHost 速率。"""
        from monitor_core.collectors.system_collector import SystemInformationCollector

        del monotonic
        collector = SystemInformationCollector.__new__(SystemInformationCollector)
        collector.sensor_host = mock.Mock()
        collector._cpu_frequency_ghz = mock.Mock(return_value=None)
        collector.sensor_host_metric_expirations = {}
        collector.disk_io_histories = {}
        collector.last_disk_io_time = 8.0
        collector.last_disk_io = {"PhysicalDrive0": SimpleNamespace(read_bytes=1000, write_bytes=2000)}
        counters.return_value = {"PhysicalDrive0": SimpleNamespace(read_bytes=5000, write_bytes=8000)}
        collector.sensor_host.snapshot.return_value = {
            "disks": [{
                "name": "DISK0", "temperature_c": 45,
                "used_space_percent": None, "health_percent": None,
                "read_bytes_per_second": None, "write_bytes_per_second": None,
            }],
        }
        sensor_task = SensorHostTask(collector)
        rate_task = DiskRateTask(collector)

        sensor_task.collect()
        self.assertFalse(collector.is_sensor_host_metric_available("disk_rate"))
        fragment = rate_task.collect()

        for field in ("disks", "physical_disks"):
            self.assertEqual(fragment[field][0]["read_bps"], 2000)
            self.assertEqual(fragment[field][0]["write_bps"], 3000)
            self.assertEqual(len(fragment[field][0]["read_history"]), 24)
            self.assertEqual(len(fragment[field][0]["write_history"]), 24)
        self.assertIsNone(fragment["disks"][0]["percent"])
        self.assertIsNone(fragment["disks"][0]["health"])
        self.assertEqual(fragment["physical_disks"][0]["temperature_c"], 45)

        collector.sensor_host.snapshot.return_value["disks"][0].update({
            "read_bytes_per_second": 1024, "write_bytes_per_second": 2048,
        })
        restored = sensor_task.collect()

        self.assertEqual(restored["physical_disks"][0]["read_bps"], 1024)
        self.assertEqual(restored["physical_disks"][0]["write_bps"], 2048)
        self.assertTrue(collector.is_sensor_host_metric_available("disk_rate"))
        self.assertEqual(rate_task.collect(), {})
        self.assertEqual(counters.call_count, 1)

    def test_cpu_frequency_uses_cores_average_clock_sensor(self):
        """确认 CPU 频率字段缺失时会从 Cores (Average) 时钟传感器补齐。"""
        collector = SimpleNamespace(
            sensor_host=mock.Mock(),
            histories={"cpu": [], "memory": []},
            history_states={},
            gpu_history=[],
            power_history=[],
            mark_sensor_host_metric_available=mock.Mock(),
            _disk_task_snapshot={"disk": {}, "disks": [], "physical_disks": []},
            _cpu_frequency_ghz=mock.Mock(return_value=3.6),
        )
        collector.sensor_host.snapshot.return_value = {
            "cpu": {"percent": 12.3},
            "hardware": [{
                "type": "Cpu",
                "sensors": [{"name": "Cores (Average)", "type": "Clock", "value": 4061, "unit": "MHz"}],
            }],
        }

        fragment = SensorHostTask(collector).collect()

        self.assertEqual(fragment["cpu"]["frequency_ghz"], 4.06)
        collector._cpu_frequency_ghz.assert_not_called()

    def test_cpu_frequency_falls_back_to_legacy_collector(self):
        """确认 SensorHost 传感器也缺失时会降级执行旧 CPU 速度采集。"""
        collector = SimpleNamespace(
            sensor_host=mock.Mock(),
            histories={"cpu": [], "memory": []},
            history_states={},
            gpu_history=[],
            power_history=[],
            mark_sensor_host_metric_available=mock.Mock(),
            _disk_task_snapshot={"disk": {}, "disks": [], "physical_disks": []},
            _cpu_frequency_ghz=mock.Mock(return_value=3.6),
        )
        collector.sensor_host.snapshot.return_value = {"cpu": {"percent": 12.3}, "hardware": []}

        fragment = SensorHostTask(collector).collect()

        self.assertEqual(fragment["cpu"]["frequency_ghz"], 3.6)
        collector._cpu_frequency_ghz.assert_called_once_with()

    def test_task_declares_windows_only_platform(self):
        """确认 SensorHost 任务只通过平台声明参与 Windows 调度。"""
        self.assertTrue(SensorHostTask.supports_current_platform("Windows"))
        self.assertFalse(SensorHostTask.supports_current_platform("Linux"))


class WindowsDiskSpaceTaskTest(unittest.TestCase):
    """验证 Windows 磁盘空间补齐任务。"""

    def test_collect_uses_wmi_total_size_and_sensor_host_percent(self):
        """确认任务会用 WMI 总容量和 SensorHost 占用率计算空间字段。"""
        collector = SimpleNamespace(
            _disk_task_snapshot={
                "disk": {"percent": 76.6},
                "disks": [{"name": "HP SSD FX700 1TB", "percent": 76.6, "health": 1}],
                "physical_disks": [{"name": "HP SSD FX700 1TB", "percent": 76.6, "health": 1}],
            },
            is_sensor_host_metric_available=lambda name: name == "disk_space_percent",
            mark_sensor_host_metric_available=mock.Mock(),
        )

        with mock.patch.object(
            WindowsDiskSpaceTask,
            "_disk_drive_sizes",
            return_value=[{"model": "HP SSD FX700 1TB", "total_bytes": 1000}],
        ):
            fragment = WindowsDiskSpaceTask(collector).collect()

        self.assertEqual(fragment["disk"], {
            "percent": 76.6,
            "used_bytes": 766,
            "total_bytes": 1000,
            "free_bytes": 234,
        })
        self.assertEqual(fragment["disks"][0]["used_bytes"], 766)
        self.assertEqual(fragment["disks"][0]["total_bytes"], 1000)
        self.assertEqual(fragment["disks"][0]["free_bytes"], 234)
        collector.mark_sensor_host_metric_available.assert_called_once_with("disk_capacity_health")


class SensorHostManagerPathTest(unittest.TestCase):
    """验证 SensorHost 可执行文件自动发现路径。"""

    def test_resolve_executable_path_prefers_latest_versioned_sensorhost(self):
        """确认自动发现优先使用 monitor/sensorhost 中版本号最高的可执行文件。"""
        sensor_host_manager = load_sensor_host_manager()
        with tempfile.TemporaryDirectory() as temporary_directory:
            monitor_directory = Path(temporary_directory)
            sensorhost_directory = monitor_directory / "sensorhost"
            sensorhost_directory.mkdir()
            (sensorhost_directory / "OmniWatch.SensorHost.exe").touch()
            (sensorhost_directory / "OmniWatch.SensorHost-v1.0.5.exe").touch()
            expected_path = sensorhost_directory / "OmniWatch.SensorHost-v1.0.10.exe"
            expected_path.touch()

            with mock.patch.object(sensor_host_manager, "_candidate_base_directories", return_value=[monitor_directory]):
                resolved_path = sensor_host_manager._resolve_executable_path(None)

        self.assertEqual(resolved_path, expected_path)


class SensorHostManagerStartupTest(unittest.TestCase):
    """验证 SensorHost 启动预热与进程健康检查。"""

    def _build_manager(self):
        """构造绕过平台依赖的 SensorHost 管理器实例。"""
        sensor_host_module = load_sensor_host_module()
        manager = sensor_host_module.SensorHostManager.__new__(sensor_host_module.SensorHostManager)
        manager.executable_path = Path("OmniWatch.SensorHost.exe")
        manager.pipe_name = sensor_host_module.DEFAULT_PIPE_NAME
        manager.process = None
        manager.job = None
        manager.process_started_at = None
        manager.dependency_unavailable_message = None
        manager.available = True
        manager._unavailable_logged = False
        manager._last_snapshot_log_at = None
        manager._hardware_access_warning_logged = False
        return sensor_host_module, manager

    def test_hardware_access_warning_is_logged_only_once(self):
        """确认子进程返回 PawnIO 异常时只输出一次明确告警。"""
        sensor_host_module, manager = self._build_manager()
        snapshot = {
            "hardware_access": {
                "backend": "pawnio",
                "pawn_io_installed": False,
                "pawn_io_version": None,
                "device_available": False,
                "process_elevated": True,
                "status": "pawnio_not_installed",
                "message": "未检测到 PawnIO 安装信息。",
            },
        }

        with mock.patch.object(sensor_host_module.LOGGER, "warning") as log_warning:
            manager._log_hardware_access_warning(snapshot)
            manager._log_hardware_access_warning(snapshot)

        log_warning.assert_called_once()
        self.assertIn("pawnio_not_installed", log_warning.call_args.args)

    def test_snapshot_result_log_is_immediate_and_rate_limited(self):
        """确认首次完整输出结果，五分钟内的后续快照不会刷屏。"""
        sensor_host_module, manager = self._build_manager()
        snapshot = {"cpu": {"temperature_c": None}, "hardware": [{"type": "Cpu"}]}

        with mock.patch.object(sensor_host_module.LOGGER, "isEnabledFor", return_value=False), \
                mock.patch.object(sensor_host_module.time, "monotonic", side_effect=(100.0, 101.0, 401.0)), \
                mock.patch.object(sensor_host_module.LOGGER, "info") as log_info:
            manager._log_snapshot_result(snapshot)
            manager._log_snapshot_result(snapshot)
            manager._log_snapshot_result(snapshot)

        self.assertEqual(log_info.call_count, 2)
        self.assertIn("SensorHost 获取结果", log_info.call_args_list[0].args[0])
        self.assertIn('"temperature_c":null', log_info.call_args_list[0].args[1])

    def test_dev_mode_logs_every_snapshot_result_directly(self):
        """确认开发模式下每次调用都会直接输出完整 SensorHost 结果。"""
        sensor_host_module, manager = self._build_manager()
        snapshots = ({"sequence": 1}, {"sequence": 2})

        with mock.patch.object(sensor_host_module.LOGGER, "isEnabledFor", return_value=True), \
                mock.patch.object(sensor_host_module.LOGGER, "debug") as log_debug, \
                mock.patch.object(sensor_host_module.LOGGER, "info") as log_info:
            for snapshot in snapshots:
                manager._log_snapshot_result(snapshot)

        self.assertEqual(log_debug.call_count, 2)
        self.assertIn("[DEV]", log_debug.call_args_list[0].args[0])
        self.assertIn('"sequence":2', log_debug.call_args_list[1].args[1])
        log_info.assert_not_called()

    def test_snapshot_skips_pipe_request_during_startup_grace(self):
        """确认刚启动的 SensorHost 不会立即连接命名管道。"""
        sensor_host_module, manager = self._build_manager()
        process = mock.Mock()
        process.pid = 1234
        process.poll.return_value = None

        with mock.patch.object(sensor_host_module.subprocess, "Popen", return_value=process), \
                mock.patch.object(manager, "_attach_job_object"), \
                mock.patch.object(manager, "_request") as request:
            snapshot = manager.snapshot()

        self.assertIsNone(snapshot)
        request.assert_not_called()

    def test_snapshot_requests_pipe_after_startup_grace(self):
        """确认 SensorHost 度过预热期后才请求快照。"""
        sensor_host_module, manager = self._build_manager()
        process = mock.Mock()
        process.poll.return_value = None
        manager.process = process
        manager.process_started_at = time_value = 100.0

        with mock.patch.object(sensor_host_module.time, "monotonic", return_value=time_value + 3.0), \
                mock.patch.object(manager, "_request", return_value={"ok": True}) as request:
            snapshot = manager.snapshot()

        self.assertEqual(snapshot, {"ok": True})
        request.assert_called_once_with("snapshot", sensor_host_module.DEFAULT_REQUEST_TIMEOUT_SECONDS)

    def test_snapshot_skips_pipe_request_when_process_exited(self):
        """确认 SensorHost 进程异常退出时不会继续探测命名管道。"""
        sensor_host_module, manager = self._build_manager()
        process = mock.Mock()
        process.poll.side_effect = [None, 1]
        manager.process = process
        manager.process_started_at = 100.0

        with mock.patch.object(sensor_host_module.time, "monotonic", return_value=103.0), \
                mock.patch.object(manager, "_request") as request:
            snapshot = manager.snapshot()

        self.assertIsNone(snapshot)
        request.assert_not_called()
        self.assertIsNone(manager.process)


if __name__ == "__main__":
    unittest.main()
