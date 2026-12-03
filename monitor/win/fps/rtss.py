"""只读 RTSS SDK v2 共享内存；不启动服务或修改游戏配置。"""

import ctypes
import struct
import time
from ctypes import wintypes

from .foreground import foreground_process_id, related_process_ids, process_name

MAPPING_NAME = "RTSSSharedMemoryV2"
HEADER_SIZE = 20
ENTRY_SIZE = 284
MAX_MAPPING_SIZE = 64 * 1024 * 1024


def layout(header):
    """验证 SDK v2 固定前缀，接受保留此前缀的后续小版本。"""
    signature, version, stride, offset, count = struct.unpack("<5I", header)
    if signature != 0x52545353 or version >> 16 != 2:
        raise ValueError("invalid RTSS signature or version")
    if stride < ENTRY_SIZE or offset < HEADER_SIZE or count > 4096:
        raise ValueError("invalid RTSS application array")
    size = offset + stride * count
    if size > MAX_MAPPING_SIZE:
        raise ValueError("RTSS mapping exceeds size limit")
    return stride, offset, count, size


class RtssMapping:
    """使用显式指针签名兼容 x86/x64；不存在时绝不创建映射。"""

    def __init__(self, name=MAPPING_NAME):
        self.handle = None
        self.view = None
        self.size = 0
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        self.api.OpenFileMappingW.restype = wintypes.HANDLE
        self.api.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                         wintypes.DWORD, ctypes.c_size_t]
        self.api.MapViewOfFile.restype = ctypes.c_void_p
        self.api.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        self.api.UnmapViewOfFile.restype = wintypes.BOOL
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.api.CloseHandle.restype = wintypes.BOOL
        try:
            self.handle = self.api.OpenFileMappingW(4, False, name)  # FILE_MAP_READ
            if not self.handle:
                raise ctypes.WinError(ctypes.get_last_error())
            self._map(HEADER_SIZE)
            header = self.read(0, HEADER_SIZE)
            size = layout(header)[3]
            self.api.UnmapViewOfFile(self.view)
            self.view = None
            self._map(size)
            if self.read(0, HEADER_SIZE) != header:
                raise ValueError("RTSS layout changed during mapping")
        except Exception:
            self.close()
            raise

    def _map(self, size):
        self.view = self.api.MapViewOfFile(self.handle, 4, 0, 0, size)
        if not self.view:
            raise ctypes.WinError(ctypes.get_last_error())
        self.size = size

    def read(self, offset, size):
        if not self.view or offset < 0 or size < 0 or offset + size > self.size:
            raise ValueError("RTSS read outside mapping")
        return ctypes.string_at(self.view + offset, size)

    def close(self):
        if self.view:
            self.api.UnmapViewOfFile(self.view)
            self.view = None
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


def tick_count():
    """与 RTSS 的 DWORD 毫秒时钟保持同一时基。"""
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.GetTickCount.restype = wintypes.DWORD
    return int(api.GetTickCount())


class RtssBackend:
    """优先匹配前台进程；服务晚启动、退出及重启均可恢复。"""

    def __init__(self, mapping_factory=RtssMapping, clock=time.monotonic,
                 ticks=tick_count, foreground=foreground_process_id,
                 related=related_process_ids, name=process_name):
        self._factory, self._clock, self._ticks = mapping_factory, clock, ticks
        self._foreground, self._related, self._name = foreground, related, name
        self._mapping = None
        self._retry_at = 0
        self._started = False
        self.diagnostic_reason = "not_started"

    def start(self):
        if not self._started:
            self._started = True
            self._retry_at = 0
            self._connect()

    def _connect(self):
        if self._mapping is None and self._clock() >= self._retry_at:
            self._retry_at = self._clock() + 5
            try:
                self._mapping = self._factory()
                self.diagnostic_reason = "ready"
            except (OSError, ValueError, AttributeError) as error:
                self.diagnostic_reason = ("access_denied" if getattr(error, "winerror", None) == 5
                                          else "incompatible" if isinstance(error, ValueError)
                                          else "not_running")

    def _disconnect(self):
        if self._mapping is not None:
            self._mapping.close()
            self._mapping = None
        self._retry_at = self._clock() + 5

    def snapshot(self):
        if not self._started:
            return None
        self._connect()
        if self._mapping is None:
            return None
        try:
            stride, offset, count, size = layout(self._mapping.read(0, HEADER_SIZE))
            if size > self._mapping.size:
                raise ValueError("RTSS layout exceeds mapped view")
            foreground = self._foreground()
            related = self._related(foreground) if foreground else set()
            now = self._ticks()
            candidates = []
            fresh = False
            for index in range(count):
                position = offset + stride * index
                entry = None
                for _ in range(2):
                    first = self._mapping.read(position, ENTRY_SIZE)
                    second = self._mapping.read(position, ENTRY_SIZE)
                    if first == second:
                        entry = first
                        break
                if entry is None:
                    continue
                pid = struct.unpack_from("<I", entry)[0]
                start, end, frames = struct.unpack_from("<3I", entry, 268)
                duration = (end - start) & 0xFFFFFFFF
                age = (now - end) & 0xFFFFFFFF
                if not pid or not start or not 0 < duration < 0x80000000 or age > 3000:
                    continue
                fresh = True
                if pid in related:
                    name = self._name(pid)
                    if name:  # 已退出的进程不能继续发布旧值。
                        candidates.append((pid != foreground, age, pid, name, 1000.0 * frames / duration))
            if candidates:
                _, _, pid, name, fps = min(candidates)
                self.diagnostic_reason = "ready"
                return {"value": fps, "source": "rtss", "process_id": pid, "process_name": name}
            self.diagnostic_reason = "no_foreground_sample"
            if not fresh:
                self._disconnect()  # 不持有已退出服务的旧映射。
            return None
        except (OSError, ValueError, struct.error):
            self.diagnostic_reason = "incompatible"
            self._disconnect()
            return None

    def close(self):
        self._disconnect()
        self._started = False
        self.diagnostic_reason = "not_started"
