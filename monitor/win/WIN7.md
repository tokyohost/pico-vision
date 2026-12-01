# OmniWatch Monitor Windows 7 SP1

选择与系统位数一致的 EXE 安装程序。安装后从开始菜单启动 OmniWatch Monitor。程序请求管理员权限，并从通知区域打开控制中心。

控制中心在本机浏览器打开，使用只监听 127.0.0.1 的独立端口。请将支持现代 JavaScript 的 Win7 浏览器设为默认浏览器，例如 Chrome 109 或 Firefox ESR 115。单独启用设置中的 HTTP 管理选项，才会启动供局域网访问的管理服务。

安装包包含 Python 3.8、Tcl/Tk、插件环境所需的 Python 工具，以及供 MicroPython 和 ESP32-S3 固件更新使用的 mpremote 和 esptool。Win7 SP1 系统需要 Universal CRT 更新（KB2999226 或包含该更新的汇总包）。串口功能需要设备能在设备管理器中枚举为 COM 端口。Wi-Fi 连接独立于串口驱动。

Win7 版可读取已运行的 LibreHardwareMonitor 0.9.4 在 WMI 中提供的温度与功耗。基础采集在提供器不可用时仍会运行。高级传感器覆盖取决于硬件，PresentMon 和 ADLX FPS 采集在此版本关闭。

插件应支持 Python 3.8。应用更新只选择与当前 Win7 安装位数匹配的发布资产。
