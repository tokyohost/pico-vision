"""监控程序命令行参数定义与校验。"""

import argparse
import os

from i18n import SUPPORTED_LOCALES

from .config import (
    parse_disk_smart_interval,
    config_flag,
    config_value,
    load_monitor_config,
    parse_collection_task_intervals,
    parse_custom_data_configs,
    parse_custom_data_enabled,
)
from .console import MonitorVersionAction

def create_argument_parser(config=None):
    """创建监控程序统一命令行参数解析器。"""
    config = config or {}
    parser = argparse.ArgumentParser(description="Pico LCD 系统硬件监控程序")
    parser.add_argument(
        "--version",
        action=MonitorVersionAction,
        nargs=0,
        help="显示 Monitor 版本号并退出",
    )
    parser.add_argument("--config", default=None, help="YAML 配置文件路径，DEB 服务使用 /etc/pico-monitor/config.yaml，兼容手动指定旧配置路径")
    parser.add_argument("--port", default=config_value(config, "PICO_MONITOR_PORT") or None, help="固定串口名称，留空时自动发现")
    parser.add_argument("--websocket-url", default=config_value(config, "PICO_MONITOR_WEBSOCKET_URL") or None, help="固定 WebSocket 地址，例如 ws://192.168.1.20:8765/pv1；设置后使用 Wi-Fi 模式")
    usb_cdc_group = parser.add_mutually_exclusive_group()
    usb_cdc_group.add_argument("--force-usb-cdc", dest="force_usb_cdc", action="store_true", help="强制使用 USB-CDC，并停止 WebSocket 直连与局域网主动搜索")
    usb_cdc_group.add_argument("--no-force-usb-cdc", dest="force_usb_cdc", action="store_false", help="允许按已保存地址连接或主动搜索 WebSocket 设备")
    parser.set_defaults(force_usb_cdc=config_flag(config, "PICO_MONITOR_FORCE_USB_CDC", False))
    parser.add_argument("--websocket-client-name", default=config_value(config, "PICO_MONITOR_WEBSOCKET_CLIENT_NAME") or None, help="WebSocket 握手携带的本机设备名称")
    parser.add_argument("--websocket-client-id", default=config_value(config, "PICO_MONITOR_WEBSOCKET_CLIENT_ID") or None, help="WebSocket 客户端稳定标识；留空时根据设备名称和网卡标识生成")
    parser.add_argument("--wifi-discovery-strategy", choices=("announcement", "scan"), default=config_value(config, "PICO_MONITOR_WIFI_DISCOVERY_STRATEGY", "announcement"), help="Wi-Fi 发现策略：announcement 优先监听 ESP32 UDP 组播/广播公告并以网段扫描兜底，scan 直接扫描网段")
    parser.add_argument("--wifi-announcement-port", type=int, default=int(config_value(config, "PICO_MONITOR_WIFI_ANNOUNCEMENT_PORT", "37856")), help="ESP32 UDP 主动公告监听端口")
    parser.add_argument("--wifi-announcement-group", default=config_value(config, "PICO_MONITOR_WIFI_ANNOUNCEMENT_GROUP", "239.255.77.77"), help="ESP32 UDP 主动公告组播地址")
    parser.add_argument("--wifi-announcement-timeout", type=float, default=float(config_value(config, "PICO_MONITOR_WIFI_ANNOUNCEMENT_TIMEOUT", "3.0")), help="等待 ESP32 主动公告的最长秒数，超时后使用网段扫描兜底")
    parser.add_argument("--ping-target", default=config_value(config, "PICO_MONITOR_PING_TARGET", "www.baidu.com"), help="网络延迟检测目标")
    parser.add_argument("--interval", type=float, default=float(config_value(config, "PICO_MONITOR_INTERVAL", "0.5")), help="采集和发送间隔，单位为秒")
    parser.add_argument("--json-chunk-size", type=int, choices=(512, 1024, 2048, 4096, 8192, 16384), default=int(config_value(config, "PICO_MONITOR_JSON_CHUNK_SIZE", 4096)), help="JSONB 二进制分片大小（字节），不超过设备上限")
    adaptive_group = parser.add_mutually_exclusive_group()
    adaptive_group.add_argument("--adaptive-transmit", dest="adaptive_transmit", action="store_true", help="根据 Pico JSON ACK 耗时调整发送间隔，并在拥塞时合并为最新快照")
    adaptive_group.add_argument("--no-adaptive-transmit", dest="adaptive_transmit", action="store_false", help="关闭发送间隔自适应并使用固定采集周期；仍保留 JSON ACK 背压")
    parser.set_defaults(adaptive_transmit=config_flag(config, "PICO_MONITOR_ADAPTIVE_TRANSMIT", True))
    disk_group = parser.add_mutually_exclusive_group()
    disk_group.add_argument("--disk-allow-wakeup", dest="disk_allow_wakeup", action="store_true", help="允许主动查询磁盘，可能唤醒磁盘")
    disk_group.add_argument("--no-disk-allow-wakeup", dest="disk_allow_wakeup", action="store_false", help="保护磁盘休眠")
    parser.set_defaults(disk_allow_wakeup=config_flag(config, "PICO_MONITOR_DISK_ALLOW_WAKEUP", True))
    parser.add_argument("--disk-smart-interval-minutes", type=parse_disk_smart_interval, default=parse_disk_smart_interval(config_value(config, "PICO_MONITOR_DISK_SMART_INTERVAL_MINUTES", 30)), help="SMART 周期，正整数分钟，默认 30")
    parser.add_argument("--collection-task-intervals", type=parse_collection_task_intervals, default=parse_collection_task_intervals(config_value(config, "PICO_MONITOR_COLLECTION_TASK_INTERVALS")), help="各系统采集任务频率 JSON 或 YAML 对象，键为英文任务标识，值为支持小数的秒数，例如 0.8")
    parser.add_argument("--custom-data-configs", type=parse_custom_data_configs, default=parse_custom_data_configs(config_value(config, "PICO_MONITOR_CUSTOM_DATA_CONFIGS")), help="各自定义数据插件的面板配置 JSON 对象")
    parser.add_argument("--custom-data-enabled", type=parse_custom_data_enabled, default=parse_custom_data_enabled(config_value(config, "PICO_MONITOR_CUSTOM_DATA_ENABLED")), help="由 Monitor 管理的自定义数据插件启用状态 JSON 对象")
    collection_task_logs_group = parser.add_mutually_exclusive_group()
    collection_task_logs_group.add_argument("--collection-task-logs", dest="collection_task_logs", action="store_true", help="开启采集任务提交、开始、完成和线程池状态日志")
    collection_task_logs_group.add_argument("--no-collection-task-logs", dest="collection_task_logs", action="store_false", help="关闭采集任务常规运行日志，错误和告警仍会输出")
    parser.set_defaults(collection_task_logs=config_flag(config, "PICO_MONITOR_COLLECTION_TASK_LOGS", False))
    parser.add_argument("--reconnect-interval", type=float, default=float(config_value(config, "PICO_MONITOR_RECONNECT_INTERVAL", "3.0")), help="设备断线后的重连间隔，单位为秒")
    parser.add_argument("--serial-probe-interval", type=float, default=float(config_value(config, "PICO_MONITOR_SERIAL_PROBE_INTERVAL", "3.0")), help="串口探测 PING 的发送间隔，单位为秒")
    parser.add_argument("--lan-probe-port", type=int, default=int(config_value(config, "PICO_MONITOR_LAN_PROBE_PORT", "8765")), help="Wi-Fi 设备局域网扫描端口")
    parser.add_argument("--lan-probe-path", default=config_value(config, "PICO_MONITOR_LAN_PROBE_PATH", "/pv1"), help="Wi-Fi 设备 WebSocket 扫描路径")
    parser.add_argument("--lan-probe-timeout", type=float, default=float(config_value(config, "PICO_MONITOR_LAN_PROBE_TIMEOUT", "0.3")), help="Wi-Fi 设备单地址扫描超时，单位为秒")
    parser.add_argument("--lan-probe-max-workers", type=int, default=int(config_value(config, "PICO_MONITOR_LAN_PROBE_MAX_WORKERS", "256")), help="Wi-Fi 设备局域网扫描最大并发数")
    parser.add_argument("--screen-rotation", type=int, choices=(0, 180), default=int(config_value(config, "PICO_MONITOR_SCREEN_ROTATION", "0")), help="Pico 屏幕旋转角度，可选 0 或 180")
    parser.add_argument("--lcd-brightness", type=int, choices=range(1, 101), default=int(config_value(config, "PICO_MONITOR_LCD_BRIGHTNESS", "50")), help="Pico LCD 背光亮度百分比，范围为 1 至 100")
    configured_locale = config_value(config, "PICO_MONITOR_LOCALE", "zh-CN")
    parser.add_argument("--locale", choices=SUPPORTED_LOCALES, default=configured_locale if configured_locale in SUPPORTED_LOCALES else "zh-CN", help="界面与小屏语言")
    parser.add_argument("--network-unit", choices=("MB", "Mbps"), default=config_value(config, "PICO_MONITOR_NETWORK_UNIT", "MB"), help="网络速率模式：MB 自动使用 B/KB/MB/GB，Mbps 自动使用 bps/Kbps/Mbps/Gbps")
    parser.add_argument("--lcd-style", default=config_value(config, "PICO_MONITOR_LCD_STYLE", "horizontal_disk4x"), help="Pico LCD 界面样式名称")
    idle_group = parser.add_mutually_exclusive_group()
    idle_group.add_argument("--idle-enabled", dest="idle_enabled", action="store_true", help="允许 Pico 在空闲超时后进入待机样式")
    idle_group.add_argument("--no-idle", dest="idle_enabled", action="store_false", help="禁止 Pico 进入待机样式")
    parser.set_defaults(idle_enabled=config_flag(config, "PICO_MONITOR_IDLE_ENABLED", True))
    parser.add_argument("--idle-style", default=config_value(config, "PICO_MONITOR_IDLE_STYLE", "idle"), help="Pico LCD 待机样式名称")
    parser.add_argument("--idle-timeout", type=int, default=int(config_value(config, "PICO_MONITOR_IDLE_TIMEOUT", "30")), help="连续未收到 JSON 后进入待机的秒数")
    parser.add_argument("--log-level", type=lambda value: str(value).upper(), choices=("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"), default=str(config_value(config, "PICO_MONITOR_LOG_LEVEL", "INFO")).upper(), help="日志输出级别，默认 INFO；排障时可设为 DEBUG")
    parser.add_argument("--thread-diagnostics", action="store_true", default=config_flag(config, "PICO_MONITOR_THREAD_DIAGNOSTICS", False), help="开启线程诊断，周期输出 threading.enumerate() 摘要和 faulthandler 全线程栈")
    parser.add_argument("--thread-diagnostics-interval", type=float, default=float(config_value(config, "PICO_MONITOR_THREAD_DIAGNOSTICS_INTERVAL", "10.0")), help="线程诊断输出间隔，单位为秒")
    sensor_host_group = parser.add_mutually_exclusive_group()
    sensor_host_group.add_argument("--sensor-host-enabled", dest="sensor_host_enabled", action="store_true", help="开启 Windows SensorHost 外置硬件传感器采集")
    sensor_host_group.add_argument("--no-sensor-host", dest="sensor_host_enabled", action="store_false", help="关闭 Windows SensorHost 外置硬件传感器采集")
    parser.set_defaults(sensor_host_enabled=config_flag(config, "PICO_MONITOR_SENSOR_HOST_ENABLED", True))
    sensor_host_group.add_argument("--sensor-backend", choices=("lhm-wmi",),
                                   help="读取已运行的 LibreHardwareMonitor WMI 传感器")
    parser.add_argument("--sensor-host-path", default=config_value(config, "PICO_MONITOR_SENSOR_HOST_PATH") or None, help="SensorHost 可执行文件路径，留空时自动从打包目录查找")
    parser.add_argument("--sensor-host-pipe", default=config_value(config, "PICO_MONITOR_SENSOR_HOST_PIPE", "omniwatch.sensorhost"), help="SensorHost Named Pipe 名称")
    qbittorrent_group = parser.add_mutually_exclusive_group()
    qbittorrent_group.add_argument("--qbittorrent-enabled", dest="qbittorrent_enabled", action="store_true", help="开启 qBittorrent 指标采集")
    qbittorrent_group.add_argument("--no-qbittorrent", dest="qbittorrent_enabled", action="store_false", help="关闭 qBittorrent 指标采集")
    parser.set_defaults(qbittorrent_enabled=config_flag(config, "PICO_MONITOR_QBITTORRENT_ENABLED"))
    parser.add_argument("--qbittorrent-address", default=config_value(config, "PICO_MONITOR_QBITTORRENT_ADDRESS") or None, help="qBittorrent Web UI 地址")
    parser.add_argument("--qbittorrent-username", default=config_value(config, "PICO_MONITOR_QBITTORRENT_USERNAME") or None, help="qBittorrent Web UI 账号")
    parser.add_argument("--qbittorrent-password", default=config_value(config, "PICO_MONITOR_QBITTORRENT_PASSWORD") or None, help="qBittorrent Web UI 密码")
    parser.add_argument("--qbittorrent-interval", type=float, default=float(config_value(config, "PICO_MONITOR_QBITTORRENT_INTERVAL", "2.0")), help="qBittorrent 指标采集间隔，单位为秒")
    parser.add_argument("--dev", action="store_true", default=config_flag(config, "PICO_MONITOR_DEV", False), help="开发模式：未发现 Pico 时仍打印待发送的 JSON 协议行")
    parser.add_argument("--disk-health-test-index", type=int, default=int(config_value(config, "PICO_MONITOR_DISK_HEALTH_TEST_INDEX", "0")), help="磁盘健康显示测试：指定从 1 开始的磁盘序号，0 表示关闭")
    parser.add_argument("--disk-health-test-level", type=int, choices=range(6), default=int(config_value(config, "PICO_MONITOR_DISK_HEALTH_TEST_LEVEL", "3")), help="磁盘健康显示测试等级，范围为 0 至 5，默认 3")
    parser.add_argument("--once", action="store_true", help="仅成功发送一次数据")
    parser.add_argument("--pico-info", action="store_true", help="连接 Pico，显示开发板型号、屏幕方案和固件版本后退出")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--desktop", action="store_true", help="显式启动桌面控制中心；Linux 默认保持无桌面服务模式")
    parser.add_argument("--upgrade-pico", action="store_true", help="下载当前 Monitor 版本的 Pico 全量固件包并执行更新")
    parser.add_argument("--upgrade-url", default=config_value(config, "PICO_MONITOR_UPGRADE_URL") or None, help="覆盖 Pico 全量固件包下载地址")
    parser.add_argument("--upgrade-sha256", default=config_value(config, "PICO_MONITOR_UPGRADE_SHA256") or None, help="可选的全量固件包 SHA-256 摘要")
    parser.add_argument("--update", action="store_true", help="从 GitHub 最新 Release 下载并安装当前架构的 Linux DEB")
    parser.add_argument("--market-url", default=config_value(config, "PICO_MONITOR_MARKET_URL", "https://omni.mzlblog.com"), help="插件市场地址；HTTP 管理页面从该地址加载插件市场")
    http_group = parser.add_mutually_exclusive_group()
    http_group.add_argument("--http-enabled", dest="http_enabled", action="store_true", help="启用 HTTP 管理页面")
    http_group.add_argument("--no-http", dest="http_enabled", action="store_false", help="关闭 HTTP 管理页面")
    parser.set_defaults(http_enabled=config_flag(config, "PICO_MONITOR_HTTP_ENABLED", False))
    parser.add_argument("--http-host", default=config_value(config, "PICO_MONITOR_HTTP_HOST", "0.0.0.0"), help="HTTP 管理页面监听地址")
    parser.add_argument("--http-port", type=int, default=int(config_value(config, "PICO_MONITOR_HTTP_PORT", "9876")), help="HTTP 管理页面监听端口")
    parser.add_argument("--http-auth", default=str(config_value(config, "PICO_MONITOR_HTTP_AUTH", "") or ""), help="HTTP 管理页面鉴权密钥；留空时启动时随机生成")
    return parser



def validate_arguments(arguments):
    """校验通用间隔以及启用 qBittorrent 后的必填连接参数。"""
    arguments.log_level = str(arguments.log_level).strip().upper()
    if not 1 <= int(arguments.http_port) <= 65535:
        raise SystemExit("HTTP 管理页面端口必须在 1 至 65535 之间")
    exclusive_actions = sum(bool(value) for value in (
        arguments.pico_info, arguments.upgrade_pico, arguments.update,
    ))
    if exclusive_actions > 1:
        raise SystemExit("--pico-info、--upgrade-pico 和 --update 不能同时使用")
    if (arguments.interval < 0.3 or arguments.reconnect_interval <= 0
            or arguments.serial_probe_interval <= 0
            or arguments.lan_probe_timeout <= 0
            or arguments.wifi_announcement_timeout <= 0
            or not 1 <= arguments.wifi_announcement_port <= 65535
            or not 1 <= arguments.lan_probe_port <= 65535
            or arguments.lan_probe_max_workers <= 0
            or arguments.qbittorrent_interval <= 0
            or arguments.idle_timeout <= 0
            or arguments.thread_diagnostics_interval <= 0):
        raise SystemExit("采集间隔不得低于 0.3 秒，其他重连和任务间隔必须大于 0")
    if any(interval <= 0 for interval in arguments.collection_task_intervals.values()):
        raise SystemExit("采集任务频率必须大于 0")
    if arguments.pico_info:
        return
    if not arguments.qbittorrent_enabled:
        return
    required = (
        ("--qbittorrent-address", arguments.qbittorrent_address),
        ("--qbittorrent-username", arguments.qbittorrent_username),
        ("--qbittorrent-password", arguments.qbittorrent_password),
    )
    missing = [name for name, value in required if not str(value or "").strip()]
    if missing:
        raise SystemExit("开启 qBittorrent 采集后必须配置：" + "、".join(missing))


def parse_monitor_arguments(argv=None):
    """先读取配置文件，再用完整解析器合并命令行参数。"""
    preliminary_parser = argparse.ArgumentParser(add_help=False)
    preliminary_parser.add_argument("--config")
    preliminary_arguments, _ = preliminary_parser.parse_known_args(argv)
    config_path = (
        preliminary_arguments.config
        or os.getenv("PICO_MONITOR_CONFIG")
        or os.getenv("PICO_MONITOR_CONFIG_PATH")
    )
    config = load_monitor_config(config_path)
    arguments = create_argument_parser(config).parse_args(argv)
    arguments.config = config_path
    return arguments
