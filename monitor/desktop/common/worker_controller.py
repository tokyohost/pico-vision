"""跨平台后台监控进程控制器。"""

import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
from pathlib import Path

from serial.tools import list_ports

from .constants import APPLICATION_NAME, MONITOR_DIRECTORY
from .settings import apply_worker_arguments
from .platform import console_python, open_path, subprocess_flags

LOGGER = logging.getLogger("pico-monitor.windows-update")

# 主运行日志允许占用的最大磁盘空间，超限后仅保留末尾的最新内容。
MAXIMUM_LOG_SIZE = 15 * 1024 * 1024
WORKER_RESTART_DELAY_SECONDS = 5.0


class WorkerControllerMixin:
    """为托盘应用提供独立的业务能力。"""

    @staticmethod
    def _parse_device_connection(line):
        """从串口或 WebSocket 握手日志中解析已连接设备快照。"""
        connection = re.search(
            r"\[(串口|WebSocket)\s*连接\]\s+(.+?)\s+握手成功：开发板=(.*?)(?:，设备UUID=(.*?))?，LCD=(.*)，屏幕方案=(.*)，固件版本=(.*?)(?:，SDK版本=(.*?))?，分辨率=(.*?)(?:，Wi-Fi支持=(是|否))?(?:，SDK刷写支持=(是|否))?$",
            line.strip(),
        )
        if connection is None:
            return None
        return {
            "connected": True,
            "transport": connection.group(1),
            "address": connection.group(2),
            "board_model": connection.group(3),
            "device_id": connection.group(4),
            "lcd_device_type": connection.group(5),
            "screen_color_profile": connection.group(6),
            "firmware_version": connection.group(7),
            "sdk_version": connection.group(8),
            "screen_resolution": connection.group(9),
            "wifi_supported": connection.group(10) == "是",
            "sdk_update_supported": connection.group(11) == "是",
        }

    @staticmethod
    def _parse_worker_result(line, prefix, fallback_message):
        """从后台输出行中解析结构化 JSON 结果，兼容后续日志粘连到同一行的情况。"""
        payload = line[len(prefix):].strip()
        try:
            result, _ = json.JSONDecoder().raw_decode(payload)
        except json.JSONDecodeError:
            return {"status": "error", "message": fallback_message}
        if not isinstance(result, dict):
            return {"status": "error", "message": fallback_message}
        return result

    def _apply_device_config_change(self, result):
        """保存设备按键修改的配置，并刷新托盘与 Web 界面。"""
        key = str(result.get("key") or "").strip()
        if key not in (
            "lcd_style",
            "lcd_brightness",
            "screen_rotation",
            "network_unit",
        ):
            return False
        value = result.get("value")
        self.settings[key] = value
        self.settings_store.save(self.settings)
        if self.icon is not None:
            self.icon.update_menu()
        window = getattr(self, "webview_window", None)
        if window is not None:
            try:
                window.evaluate_js(
                    "window.__omniwatchConfigChangeReady ? "
                    "window.dispatchEvent(new CustomEvent("
                    "'omniwatch:config-change', {detail: %s})) : "
                    "(window.clearTimeout(window.__omniwatchConfigReloadTimer),"
                    " window.__omniwatchConfigReloadTimer = window.setTimeout("
                    "() => window.location.reload(), 300))"
                    % json.dumps({"key": key, "value": value})
                )
            except Exception as error:
                LOGGER.debug("向 Web 界面同步设备样式失败：%s", error)
        return True

    def _worker_command(self):
        """构造应用当前托盘配置后的后台监控命令。"""
        arguments = apply_worker_arguments(self.worker_arguments, self.settings)
        if getattr(sys, "frozen", False):
            return [sys.executable, *arguments]
        return [console_python(), str(MONITOR_DIRECTORY / "pico_monitor.py"), *arguments]

    @staticmethod
    def _is_probable_repl_port(port):
        """根据复合 USB CDC 描述判断端口是否为 MicroPython REPL。"""
        interface = str(getattr(port, "interface", "") or "").lower()
        description = str(getattr(port, "description", "") or "").lower()
        hwid = str(getattr(port, "hwid", "") or "").lower()
        location = str(getattr(port, "location", "") or "").lower()
        if "fn vision data" in interface or "mi_02" in hwid:
            return False
        return (
            "repl" in interface
            or "repl" in description
            or "mi_00" in hwid
            or location.endswith(".0")
        )

    @staticmethod
    def _serial_port_physical_location(port):
        """移除 Windows 复合 USB 接口编号，保留实际物理插口位置。"""
        location = str(getattr(port, "location", "") or "").strip().lower()
        return location.split(":", 1)[0] if location else ""

    @classmethod
    def _mpremote_repl_port(cls, connection, ports=None):
        """从 Monitor 的 Data CDC 连接定位同一 USB 设备的 REPL CDC。"""
        data_device = str((connection or {}).get("address") or "").strip()
        if str((connection or {}).get("transport") or "") != "串口" or not data_device:
            raise RuntimeError("mpremote 固件更新仅支持有效的 USB 串口连接")
        available = list(list_ports.comports() if ports is None else ports)
        source = next(
            (
                item for item in available
                if str(getattr(item, "device", "") or "").upper() == data_device.upper()
            ),
            None,
        )
        if source is None:
            raise RuntimeError("未找到 Monitor 当前使用的 USB Data 串口：{}".format(data_device))
        if cls._is_probable_repl_port(source):
            return str(source.device)

        source_location = cls._serial_port_physical_location(source)
        source_serial = str(getattr(source, "serial_number", "") or "")
        source_vid = getattr(source, "vid", None)
        source_pid = getattr(source, "pid", None)
        peer_ports = [item for item in available if item is not source]
        repl_ports = [
            item for item in peer_ports if cls._is_probable_repl_port(item)
        ]

        # Windows 有时只给 Data CDC 提供 location/interface，而同设备的
        # REPL CDC 只剩通用“USB 串行设备”描述。此时稳定序列号加 VID/PID
        # 比接口描述更可靠，也能区分同时插入的多块开发板。
        if source_serial:
            same_device = [
                item for item in peer_ports
                if str(getattr(item, "serial_number", "") or "") == source_serial
                and getattr(item, "vid", None) == source_vid
                and getattr(item, "pid", None) == source_pid
            ]
            if len(same_device) == 1:
                return str(same_device[0].device)
            classified = [
                item for item in same_device if cls._is_probable_repl_port(item)
            ]
            if len(classified) == 1:
                return str(classified[0].device)

        if source_location:
            located = [
                item for item in repl_ports
                if cls._serial_port_physical_location(item) == source_location
            ]
            if len(located) == 1:
                return str(located[0].device)
            if len(located) > 1:
                repl_ports = located
        if source_serial:
            serialized = [
                item for item in repl_ports
                if str(getattr(item, "serial_number", "") or "") == source_serial
            ]
            if len(serialized) == 1:
                return str(serialized[0].device)
            if len(serialized) > 1:
                repl_ports = serialized
        if len(repl_ports) == 1:
            return str(repl_ports[0].device)
        raise RuntimeError(
            "无法唯一识别与 {} 同设备的 REPL 串口，请断开其他开发板后重试".format(
                data_device
            )
        )

    def _device_probe_command(self, websocket_url=None):
        """构造单次设备探测命令，并可覆盖或清除已保存的 WebSocket 地址。"""
        command = [argument for argument in self._worker_command() if argument != "--worker"]
        if websocket_url is not None:
            filtered = []
            index = 0
            while index < len(command):
                if command[index] == "--websocket-url":
                    index += 2
                    continue
                filtered.append(command[index])
                index += 1
            command = filtered
            if websocket_url:
                command.extend(("--websocket-url", str(websocket_url)))
        return command + ["--pico-info"]

    def _request_device_probe(self):
        """通知常驻工作进程立即探测设备并保留成功建立的连接。"""
        return self._write_worker_command("PROBE_NOW\n")

    def _sdk_flasher_command(self, port, image_path, before=None):
        """构造复用当前 EXE 或 Python 入口的隔离 SDK 刷写子进程命令。"""
        arguments = [
            "--sdk-flasher",
            "--port", str(port),
            "--image", str(image_path),
        ]
        if before:
            arguments.extend(("--before", str(before)))
        if getattr(sys, "frozen", False):
            return [sys.executable, *arguments]
        return [
            console_python(),
            str(MONITOR_DIRECTORY / "pico_monitor.py"),
            *arguments,
        ]

    def _start_worker(self):
        """启动后台监控进程，并创建日志收集线程。"""
        environment = os.environ.copy()
        environment.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"})
        environment["PICO_MONITOR_SETTINGS_PATH"] = str(self.settings_store.path)
        if sys.platform != "win32":
            environment.setdefault("PICO_MONITOR_DATA_ROOT", str(self.data_directory))
        environment["PICO_MONITOR_SCREENSHOT_DIR"] = str(self.screenshot_directory)
        environment["PICO_MONITOR_ERROR_LOG_PATH"] = str(
            self.data_directory / "pico-monitor-error.log"
        )
        process = subprocess.Popen(
            self._worker_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            creationflags=subprocess_flags(), env=environment,
        )
        self.worker_process = process
        threading.Thread(
            target=self._collect_output,
            args=(process,),
            name="日志收集",
            daemon=True,
        ).start()

    def _stop_worker(self):
        """优雅停止后台监控，超时后再逐级终止并回收进程句柄。"""
        process = self.worker_process
        if process is None or process.poll() is not None:
            self.worker_process = None
            return
        try:
            if process.stdin is not None:
                process.stdin.write("EXIT\n")
                process.stdin.flush()
            process.wait(timeout=5)
        except (BrokenPipeError, OSError, subprocess.TimeoutExpired):
            try:
                process.terminate()
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                    process.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    LOGGER.warning("后台监控进程无法在退出期限内结束：PID=%s", process.pid)
        finally:
            if process.stdin is not None:
                try:
                    process.stdin.close()
                except OSError:
                    pass
            # stdout 由日志收集线程独占读取并关闭，避免此处关闭时打断迭代器。
            self.worker_process = None

    def _restart_worker(self):
        """停止并重新启动后台监控进程。"""
        self._stop_worker()
        if not self.stopping.is_set():
            self._start_worker()

    def _apply_display_settings(self):
        """向运行中的 Monitor 下发显示配置，避免重启后台进程。"""
        process = self.worker_process
        if process is None or process.poll() is not None or process.stdin is None:
            return False
        payload = {
            "locale": self.settings.get("locale", "zh-CN"),
            "lcd_style": self.settings["lcd_style"],
            "idle_enabled": self.settings["idle_enabled"],
            "idle_style": self.settings["idle_style"],
            "idle_timeout": self.settings["idle_timeout"],
            "screen_rotation": self.settings["screen_rotation"],
            "lcd_brightness": self.settings["lcd_brightness"],
            "network_unit": self.settings["network_unit"],
        }
        try:
            process.stdin.write(
                "DISPLAY_CONFIG:{}\n".format(
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                )
            )
            process.stdin.flush()
            return True
        except (BrokenPipeError, OSError):
            return False

    def _apply_runtime_settings(self, wait=False, timeout=10.0):
        """向工作进程下发完整配置，并可等待热更新确认。"""
        messages = self.runtime_config_messages
        while True:
            try:
                messages.get_nowait()
            except queue.Empty:
                break
        payload = json.dumps(
            self.settings,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        if not self._write_worker_command(
            "RUNTIME_CONFIG:{}\n".format(payload)
        ):
            return False
        if not wait:
            return True
        try:
            result = messages.get(timeout=max(0.1, float(timeout)))
        except queue.Empty as error:
            raise RuntimeError("等待后台监控热更新确认超时") from error
        if result.get("status") != "ok":
            raise RuntimeError(
                result.get("message") or "后台监控热更新配置失败"
            )
        return True

    def _apply_dev_settings(self):
        """向运行中的 Monitor 下发开发模式配置，避免重启后台进程。"""
        process = self.worker_process
        if process is None or process.poll() is not None or process.stdin is None:
            return False
        payload = {"enabled": bool(self.settings.get("dev"))}
        try:
            process.stdin.write(
                "DEV_CONFIG:{}\n".format(
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                )
            )
            process.stdin.flush()
            return True
        except (BrokenPipeError, OSError):
            return False

    def _activate_custom_data_plugin(self, name):
        """通知运行中的 Monitor 将指定自定义数据插件加入采集任务。"""
        process = self.worker_process
        if process is None or process.poll() is not None or process.stdin is None:
            return False
        payload = {"name": name}
        try:
            process.stdin.write(
                "CUSTOM_DATA_ACTIVATE:{}\n".format(
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                )
            )
            process.stdin.flush()
            return True
        except (BrokenPipeError, OSError):
            return False

    def _collect_output(self, process):
        """收集指定工作进程日志，并在退出时安全回收其输出流。"""
        self.log_path.touch(exist_ok=True)
        try:
            with self.log_path.open("r+b") as log_file:
                log_file.seek(0, os.SEEK_END)
                try:
                    for line in process.stdout:
                        with self.log_file_lock:
                            # 清空日志可能改变文件长度，每次写入前重新定位到真实文件末尾。
                            log_file.seek(0, os.SEEK_END)
                            log_file.write(line.encode("utf-8"))
                            log_file.flush()
                            self._truncate_log_file(log_file)
                        if self.custom_style_upload_active.is_set():
                            self.custom_style_upload_logs.put(line.rstrip("\r\n"))
                        if "STYLE_CATALOG_UPDATED" in line:
                            self._reload_style_catalog()
                            if self.icon is not None:
                                self.icon.update_menu()
                        if line.startswith("DEVICE_REBOOT_RESULT:"):
                            result = self._parse_worker_result(
                                line, "DEVICE_REBOOT_RESULT:", "设备返回了无效响应",
                            )
                            self.device_management_messages.put(result)
                        if line.startswith("RUNTIME_CONFIG_RESULT:"):
                            result = self._parse_worker_result(
                                line,
                                "RUNTIME_CONFIG_RESULT:",
                                "后台监控返回了无效的热更新响应",
                            )
                            self.runtime_config_messages.put(result)
                        if "CONFIG_CHANGE_RESULT:" in line:
                            config_event_line = line[
                                line.index("CONFIG_CHANGE_RESULT:"):
                            ]
                            result = self._parse_worker_result(
                                config_event_line,
                                "CONFIG_CHANGE_RESULT:",
                                "设备返回了无效的配置变化事件",
                            )
                            if result.get("status") == "ok":
                                self._apply_device_config_change(result)
                        if line.startswith("SDK_BOOTLOADER_RESULT:"):
                            result = self._parse_worker_result(
                                line,
                                "SDK_BOOTLOADER_RESULT:",
                                "设备返回了无效的 SDK 下载模式响应",
                            )
                            self.sdk_flash_messages.put(result)
                        if line.startswith("WIFI_RESULT:"):
                            result = self._parse_worker_result(
                                line, "WIFI_RESULT:", "设备返回了无效 Wi-Fi 响应",
                            )
                            self.wifi_messages.put(result)
                        if line.startswith("WEBSOCKET_CLIENT_RESULT:"):
                            result = self._parse_worker_result(
                                line,
                                "WEBSOCKET_CLIENT_RESULT:",
                                "设备返回了无效 WebSocket 客户端响应",
                            )
                            self.websocket_client_messages.put(result)
                        if line.startswith("CUSTOM_STYLE_LIST_RESULT:"):
                            result = self._parse_worker_result(
                                line, "CUSTOM_STYLE_LIST_RESULT:", "设备返回了无效响应",
                            )
                            self.custom_style_messages.put(result)
                        if line.startswith("CUSTOM_STYLE_UPLOAD_RESULT:"):
                            result = self._parse_worker_result(
                                line, "CUSTOM_STYLE_UPLOAD_RESULT:", "设备返回了无效响应",
                            )
                            self.custom_style_upload_messages.put(result)
                            self.custom_style_upload_active.clear()
                        if line.startswith("CUSTOM_STYLE_DELETE_RESULT:"):
                            result = self._parse_worker_result(
                                line, "CUSTOM_STYLE_DELETE_RESULT:", "设备返回了无效响应",
                            )
                            self.custom_style_delete_messages.put(result)
                        if line.startswith("SCREENSHOT_RESULT:"):
                            result = self._parse_worker_result(
                                line, "SCREENSHOT_RESULT:", "设备返回了无效截图响应",
                            )
                            self._handle_screenshot_result(result)
                        # 已退出的旧进程只能补写日志，不能覆盖新进程的设备状态。
                        if process is not self.worker_process:
                            continue
                        if "[串口关闭]" in line:
                            self._update_device_connection({"connected": None}, announce=False)
                        if "监控通信异常：" in line:
                            detail = line.split("监控通信异常：", 1)[1].split("；准备重新连接", 1)[0].strip()
                            self._update_device_connection({
                                "connected": False,
                                "message": detail,
                            })
                        connection = self._parse_device_connection(line)
                        if connection is not None:
                            self._update_device_connection(connection)
                except (OSError, ValueError) as error:
                    if process.poll() is None:
                        LOGGER.warning("读取后台监控输出失败：%s", error)
        finally:
            if process.stdout is not None:
                try:
                    process.stdout.close()
                except (OSError, ValueError):
                    pass
        return_code = process.wait()
        if (
            not self.stopping.is_set()
            and process is self.worker_process
            and self.icon is not None
        ):
            self.icon.notify(
                "后台监控异常退出，{} 秒后自动恢复，返回码：{}".format(
                    int(WORKER_RESTART_DELAY_SECONDS), return_code,
                ),
                APPLICATION_NAME,
            )
            LOGGER.warning(
                "后台监控异常退出，%.0f 秒后自动拉起：返回码=%s",
                WORKER_RESTART_DELAY_SECONDS,
                return_code,
            )
            if not self.stopping.wait(WORKER_RESTART_DELAY_SECONDS) and process is self.worker_process:
                self._start_worker()

    @staticmethod
    def _truncate_log_file(log_file, maximum_size=MAXIMUM_LOG_SIZE):
        """在日志超过限制时删除最旧内容，并保留完整 UTF-8 编码的最新内容。"""
        if log_file.tell() <= maximum_size:
            return
        log_file.seek(-maximum_size, os.SEEK_END)
        latest_content = log_file.read(maximum_size)
        while latest_content and latest_content[0] & 0xC0 == 0x80:
            latest_content = latest_content[1:]
        log_file.seek(0)
        log_file.write(latest_content)
        log_file.truncate()
        log_file.seek(0, os.SEEK_END)

    def _update_device_connection(self, connection, announce=True):
        """保存设备连接快照，并在状态变化时同步窗口和托盘通知。"""
        snapshot = dict(connection)
        with self.device_connection_lock:
            previous = dict(self.current_device_connection)
            self.current_device_connection = snapshot
        settings = getattr(self, "settings", None)
        websocket_url = snapshot.get("address")
        if (
            snapshot.get("connected")
            and snapshot.get("transport") == "WebSocket"
            and websocket_url
            and isinstance(settings, dict)
            and settings.get("websocket_url") != websocket_url
        ):
            settings["websocket_url"] = websocket_url
            try:
                self.settings_store.save(settings)
            except OSError as error:
                LOGGER.warning("保存重新发现的 Wi-Fi 设备地址失败：%s", error)
        self.device_connection_messages.put(snapshot)
        if not announce or previous.get("connected") == snapshot.get("connected"):
            return
        icon = getattr(self, "icon", None)
        if icon is None:
            return
        if snapshot.get("connected"):
            target = snapshot.get("address") or snapshot.get("board_model") or "OmniWatch 设备"
            icon.notify("设备连接成功：{}".format(target), APPLICATION_NAME)
            return
        detail = snapshot.get("message") or "未找到可用设备"
        title = "设备连接已断开" if previous.get("connected") else "设备连接失败"
        icon.notify("{}：{}".format(title, detail), APPLICATION_NAME)

    def _handle_screenshot_result(self, result):
        """提示截图结果，并在成功时打开截图目录。"""
        if result.get("status") != "ok":
            if self.icon is not None:
                self.icon.notify(
                    "屏幕截图失败：{}".format(result.get("message", "未知错误")),
                    APPLICATION_NAME,
                )
            return
        path = Path(result["path"])
        try:
            open_path(path.parent)
        except OSError as error:
            LOGGER.warning("打开截图目录失败：%s", error)
        if self.icon is not None:
            self.icon.notify("屏幕截图已保存：{}".format(path.name), APPLICATION_NAME)

    def _take_screenshot(self, icon=None, item=None):
        """通知 Monitor 工作进程向 Pico 下发 screenshot 命令。"""
        del item
        icon = getattr(self, "icon", None) or icon
        process = self.worker_process
        if process is None or process.poll() is not None or process.stdin is None:
            if icon is not None:
                icon.notify("后台监控未运行，无法截图", APPLICATION_NAME)
            return
        try:
            process.stdin.write("SCREENSHOT\n")
            process.stdin.flush()
            if icon is not None:
                icon.notify("正在截取 LCD 屏幕", APPLICATION_NAME)
        except (BrokenPipeError, OSError) as error:
            if icon is not None:
                icon.notify("截图请求失败：{}".format(error), APPLICATION_NAME)

    def _get_device_connection(self):
        """返回当前设备连接状态的独立快照。"""
        with self.device_connection_lock:
            return dict(self.current_device_connection)

    def _request_wifi_list(self):
        """通知后台 Monitor 扫描设备附近的无线网络。"""
        return self._write_worker_command("WIFI_LIST\n")

    def _request_wifi_connect(self, ssid, password):
        """通知后台 Monitor 使用指定名称和密钥连接无线网络。"""
        payload = json.dumps(
            {"ssid": ssid, "password": password},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return self._write_worker_command("WIFI_CONNECT:{}\n".format(payload))

    def _request_wifi_forget(self, ssid):
        """请求后台工作进程忘记指定的已保存 Wi-Fi。"""
        payload = json.dumps(
            {"ssid": str(ssid)},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return self._write_worker_command("WIFI_FORGET:{}\n".format(payload))

    def _request_websocket_client_list(self):
        """通知后台 Monitor 查询设备记录的 WebSocket 客户端。"""
        return self._write_worker_command("WEBSOCKET_CLIENT_LIST\n")

    def _request_websocket_client_update(self, client_id, enabled=None, priority=None):
        """通知后台 Monitor 更新指定 WebSocket 客户端策略。"""
        payload = {"id": str(client_id)}
        if enabled is not None:
            payload["enabled"] = bool(enabled)
        if priority is not None:
            payload["priority"] = int(priority)
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        return self._write_worker_command("WEBSOCKET_CLIENT_UPDATE:{}\n".format(encoded))

    def _write_worker_command(self, command):
        """向运行中的 Monitor 写入一条完整控制命令。"""
        process = self.worker_process
        if process is None or process.poll() is not None or process.stdin is None:
            return False
        try:
            process.stdin.write(command)
            process.stdin.flush()
            return True
        except (BrokenPipeError, OSError):
            return False
