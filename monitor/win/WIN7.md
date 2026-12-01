# Pico Monitor for Windows 7 SP1

Choose x86 for 32-bit Windows or x64 for 64-bit Windows. Extract the ZIP and open an administrator Command Prompt in the extracted directory. Install the Windows 7 SP1 Universal CRT updates if Windows cannot load the bundled Python.

```bat
monitor.cmd --version
monitor.cmd --port COM3
monitor.cmd --websocket-url ws://192.168.1.20:8765/pv1
```

Run one connection command at a time. Use `Ctrl+C` to stop Monitor. The USB device must appear as a COM port in Device Manager. Wi-Fi can be used independently of the USB driver.

This portable edition provides command-line monitoring and device output. Use `monitor.cmd --help` for connection and configuration options.

## Optional sensors

If LibreHardwareMonitor 0.9.4 is already running and publishing sensors through WMI, append `--sensor-backend lhm-wmi` to the connection command. CPU, GPU and drive temperatures and power depend on the readings exposed by the hardware. Basic monitoring continues if the provider becomes unavailable.
