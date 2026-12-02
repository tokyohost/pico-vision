# OmniWatch Monitor Windows 7 SP1

选择与系统位数一致的 EXE 安装程序。安装后从开始菜单启动 OmniWatch Monitor。程序请求管理员权限，并从通知区域打开控制中心。

控制中心在本机浏览器打开，使用只监听 127.0.0.1 的独立端口。请将支持现代 JavaScript 的 Win7 浏览器设为默认浏览器，例如 Chrome 109 或 Firefox ESR 115。单独启用设置中的 HTTP 管理选项，才会启动供局域网访问的管理服务。

安装包包含 Python 3.8、Tcl/Tk、插件环境所需的 Python 工具，以及供 MicroPython 和 ESP32-S3 固件更新使用的 mpremote 和 esptool。Win7 SP1 系统需要 Universal CRT 更新（KB2999226 或包含该更新的汇总包）。串口功能需要设备能在设备管理器中枚举为 COM 端口。Wi-Fi 连接独立于串口驱动。

Win7 版可读取已运行的 LibreHardwareMonitor 0.9.4 在 WMI 中提供的温度与功耗。基础采集在提供器不可用时仍会运行。高级传感器覆盖取决于硬件，PresentMon 和 ADLX FPS 采集在此版本关闭。

插件应支持 Python 3.8。应用更新从 `tokyohost/pico-vision` 选择与当前 Win7 安装位数匹配的 EXE 安装包；设备固件仍从 `tokyohost/omniwatch-doc` 获取。发布流程保持手动触发，开发构建仅保存在 Actions 产物中。

Win7 使用隐藏窗口接收系统唤醒广播并请求设备重新发现；通知注册失败会记录日志，桌面仍可启动。WMI 提供器关闭后传感器优先级会释放，缺失温度清空，基础采集继续运行；提供器恢复后自动重新读取。

## 验收范围

运行策略由启动时读取并缓存的真实 Windows 版本选择：Win7 使用新增的兼容策略，Windows 8 及以上继续使用原有 WebView、SensorHost 和 FPS 路径。`win7-installation` 仅标记发行渠道，用于选择更新仓库和安装包，不强制改变运行系统的行为。采集核心只接收入口传入的能力参数，不读取安装标记或导入桌面策略。Win7 安装包面向 Win7 系统；新版 Windows 应使用对应的常规安装包以获得完整依赖。

安装包 CI 在 GitHub Windows runner 上安装到含空格路径，检查运行时位数、固件工具、插件虚拟环境，并从正常桌面入口启动托盘、模拟设备 worker 和本机控制中心，退出后卸载。测试从平台探测入口注入 Win7 系统版本，使用真实电源窗口路径，用户数据位于临时目录。另有回归验证 Windows 8/8.1/10/11 继续调用原有路径。这些检查不等同于 Win7 硬件验收。

Win7 SP1 实机验收尚待执行：分别检查 x86/x64 安装与 UAC、登录自启、应用升级重启、休眠恢复、串口和 Wi-Fi 设备重连、LHM WMI 传感器、插件和固件刷写。记录系统补丁、浏览器版本、设备型号及结果后再进行手动发布。
