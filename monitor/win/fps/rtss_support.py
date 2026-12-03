"""RTSS 安装与运行状态检测，供桌面展示，不改变采集器状态。"""

import os
import sys
from pathlib import Path

from .rtss import RtssMapping

DOWNLOAD_URL = "https://www.guru3d.com/download/rtss-rivatuner-statistics-server-download/"


def installation_path():
    """检查两个注册表视图和常见目录；缺失结果仅表示未检测到。"""
    candidates = []
    if sys.platform != "win32":
        return ""
    import winreg

    uninstall = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(root, uninstall, 0, winreg.KEY_READ | view) as parent:
                    for index in range(winreg.QueryInfoKey(parent)[0]):
                        try:
                            with winreg.OpenKey(parent, winreg.EnumKey(parent, index)) as key:
                                name = str(winreg.QueryValueEx(key, "DisplayName")[0]).lower()
                                if "rivatuner statistics server" not in name and name != "rtss":
                                    continue
                                location = str(winreg.QueryValueEx(key, "InstallLocation")[0]).strip('"')
                                if location:
                                    candidates.append(Path(os.path.expandvars(location)) / "RTSS.exe")
                        except OSError:
                            continue
            except OSError:
                continue
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "ProgramW6432"):
        directory = os.environ.get(variable)
        if directory:
            candidates.append(Path(directory) / "RivaTuner Statistics Server" / "RTSS.exe")
    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return ""


def support_status(selected_backend=False):
    """短暂探测映射；可读仅说明服务可连接，不保证每个游戏能采样。"""
    result = {"installationPath": "", "installationDetected": False,
              "sharedMemoryReadable": False, "selectedBackend": False,
              "status": "unsupported", "downloadUrl": DOWNLOAD_URL}
    if sys.platform != "win32":
        return result
    result["selectedBackend"] = selected_backend
    result["installationPath"] = installation_path()
    result["installationDetected"] = bool(result["installationPath"])
    try:
        mapping = RtssMapping()
        mapping.close()
        result["sharedMemoryReadable"] = True
        result["status"] = "ready"
    except (OSError, ValueError, AttributeError) as error:
        result["status"] = ("access_denied" if getattr(error, "winerror", None) == 5
                            else "incompatible" if isinstance(error, ValueError)
                            else "not_running")
    return result
