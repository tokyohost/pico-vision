"""进程级平台信息；启动时读取一次，平台策略共享同一份结果。"""

import sys
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional, Tuple


@dataclass(frozen=True)
class RuntimePlatform:
    """保存真实运行平台，与安装包发行渠道无关。"""

    name: str
    windows_version: Optional[Tuple[int, int, int]] = None


@lru_cache(maxsize=1)
def runtime_platform():
    """启动时初始化，此后返回同一个不可变的平台描述。"""
    return _detect_runtime_platform()


def _detect_runtime_platform():
    """platform_version 避免应用清单导致的版本兼容返回值。"""
    version = None
    if sys.platform == "win32":
        reported = sys.getwindowsversion()
        version = tuple(getattr(reported, "platform_version", reported[:3]))
    return RuntimePlatform(sys.platform, version)
