# Windows FPS 采集

主后端使用 PresentMon 的 ETW 事件，AMD ADLX 是可选回退。采集器只统计前台进程最活跃的 SwapChain，不写 CSV、不采集 GPU 时序和输入延迟。

## 部署 PresentMon

仓库已包含官方 PresentMon 2.4.1 64 位控制台程序（SHA-256：`D74183E7AE630F72CD3690BE0373ECBFDC6CBB86578148AAB8FA2A7166068F34`）。也可以通过环境变量 `PICO_MONITOR_PRESENTMON` 指定其他版本，或把它加入 `PATH`。未安装时 JSON 中 `fps.source` 为 `unavailable`，不会影响其他指标。

PresentMon ETW 会持续接收帧事件；JSON 和 history 每秒更新一次。部分 Windows 账户需要管理员权限或加入 `Performance Log Users` 用户组才能启动 ETW 会话。

## 可选 AMD ADLX

Python 端使用稳定的三函数 C ABI，桥接库应导出：

```c
int adlx_fps_initialize(void);
int adlx_fps_current(int* fps);
void adlx_fps_shutdown(void);
```

仓库的 `bridge/adlx_fps_bridge.cpp` 已实现该接口。安装 Visual Studio C++ 和 CMake 后，在 `bridge` 目录执行：

```text
cmake -S . -B build -A x64 -DADLX_SDK_ROOT=D:/SDK/ADLX/SDK
cmake --build build --config Release
```

产物会进入 `monitor/win/fps/bin`，也可以通过 `PICO_MONITOR_ADLX_BRIDGE` 指定其他位置。桥接库及 ADLX 运行库必须按照 AMD ADLX SDK 的许可要求分发。

## JSON

```json
"fps": {
  "value": 60.0,
  "history": [0, 0, 59.0, 60.0],
  "source": "presentmon_etw",
  "process_id": 1234,
  "process_name": "game.exe"
}
```
## Windows 7 RTSS 接入

启动平台策略在 Windows 7 上选择 `RtssBackend`，其他 Windows 保留 PresentMon → ADLX。
用户需要自行安装兼容系统的 RivaTuner Statistics Server 并启用目标应用检测；本程序不捆绑、安装、启动 RTSS，也不修改它的配置。
“关于”中的 RTSS 卡片支持重新检测安装文件、共享内存和当前后端。注册表与常见路径未找到文件不代表未安装，自定义目录运行的 RTSS 仍可连接。

后端只读打开 `RTSSSharedMemoryV2`，按 SDK v2 的头部偏移和记录步长读取应用表。
使用 `1000 * dwFrames / (dwTime1 - dwTime0)` 计算帧率，支持 DWORD 时钟回绕。
优先匹配前台 PID，再匹配同名关联进程；不会使用无关后台游戏的帧率。
条目连续读取不一致、进程退出或数据超过 3 秒时不发布读数；连接不可用时每 5 秒重试。
RTSS 可连接不等于当前应用可采样，实际兼容性取决于 RTSS 版本、目标程序和检测配置。

协议参考：RTSS SDK 的 `RTSSSharedMemory.h`（RTSS 安装目录 SDK 示例）。
`test_rtss.py` 使用固定 SDK 前缀验证解析及生命周期，Win7 x86/x64 安装冒烟另外创建独立名称的模拟映射验证原生指针与只读访问。
CI 在现代 Windows 上运行兼容运行时；Win7 SP1 实机游戏捕获仍需单独验收。
