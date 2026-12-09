import ctypes
import os
import socket
from ctypes import wintypes
from time import monotonic, sleep

from ..contracts import ContractError


def _process_api():
    if os.name != "nt":
        raise ContractError("专用 Chrome 窗口管理当前支持 Windows")
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    api.OpenProcess.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.GetProcessTimes.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4)]
    api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    api.WaitForSingleObject.restype = wintypes.DWORD
    return api


def process_birth(pid):
    api = _process_api()
    handle = api.OpenProcess(0x101000, False, pid)
    if not handle:
        return None
    try:
        if api.WaitForSingleObject(handle, 0) != 0x102:
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not api.GetProcessTimes(handle, *(ctypes.byref(item) for item in times)):
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        api.CloseHandle(handle)


def startup_info():
    import subprocess

    info = subprocess.STARTUPINFO()
    info.dwFlags = subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 7  # 以最小化方式显示且不激活窗口。
    return info


class Tcp4Listener(ctypes.Structure):
    _fields_ = [(name, wintypes.DWORD) for name in
                ("state", "address", "port", "remote", "remote_port", "pid")]


class Tcp6Listener(ctypes.Structure):
    _fields_ = [("address", ctypes.c_ubyte * 16), ("scope", wintypes.DWORD),
                ("port", wintypes.DWORD), ("remote", ctypes.c_ubyte * 16),
                ("remote_scope", wintypes.DWORD), ("remote_port", wintypes.DWORD),
                ("state", wintypes.DWORD), ("pid", wintypes.DWORD)]


def tcp_listeners(family, row_type):
    api = ctypes.WinDLL("iphlpapi", use_last_error=True)
    query = api.GetExtendedTcpTable
    query.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
                      wintypes.DWORD, ctypes.c_int, wintypes.DWORD]
    query.restype = wintypes.DWORD
    size = wintypes.DWORD()
    buffer = None
    for _ in range(4):
        result = query(buffer, ctypes.byref(size), False, family, 3, 0)
        if result == 0:
            count = wintypes.DWORD.from_buffer(buffer).value
            return (row_type * count).from_buffer_copy(buffer, ctypes.sizeof(wintypes.DWORD))
        if result != 122:
            break
        buffer = ctypes.create_string_buffer(size.value)
    raise ContractError("无法核对 Chrome 调试端口的本机监听归属")


def owns_loopback_listener(pid, port):
    ipv4 = tcp_listeners(socket.AF_INET, Tcp4Listener)
    ipv6 = tcp_listeners(socket.AF_INET6, Tcp6Listener)
    listeners = [row for row in ipv4 if row.pid == pid and socket.ntohs(row.port & 0xffff) == port]
    loopback = socket.inet_aton("127.0.0.1")
    if not listeners or any(row.address.to_bytes(4, "little") != loopback for row in listeners):
        return False
    return all(bytes(row.address) == socket.inet_pton(socket.AF_INET6, "::1")
               for row in ipv6 if row.pid == pid and socket.ntohs(row.port & 0xffff) == port)


def is_foreground(pid):
    api = ctypes.WinDLL("user32", use_last_error=True)
    api.GetForegroundWindow.restype = wintypes.HWND
    api.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    owner = wintypes.DWORD()
    handle = api.GetForegroundWindow()
    if handle:
        api.GetWindowThreadProcessId(handle, ctypes.byref(owner))
    return owner.value == pid


def set_window_state(pid, birth, show, timeout=4):
    api = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    api.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    api.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    api.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    for name in ("IsWindowVisible", "IsIconic", "SetForegroundWindow"):
        getattr(api, name).argtypes = [wintypes.HWND]
    api.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    api.GetForegroundWindow.restype = wintypes.HWND
    api.GetForegroundWindow.argtypes = []
    handles = []

    @callback_type
    def collect(handle, _):
        owner = wintypes.DWORD()
        api.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and api.IsWindowVisible(handle):
            name = ctypes.create_unicode_buffer(128)
            api.GetClassNameW(handle, name, len(name))
            if name.value == "Chrome_WidgetWin_1":
                handles.append(handle)
        return True

    deadline = monotonic() + timeout
    while not handles and monotonic() < deadline:
        if process_birth(pid) != birth:
            raise ContractError("专用 Chrome 已退出")
        api.EnumWindows(collect, 0)
        if not handles:
            sleep(0.05)
    if not handles:
        raise ContractError("未找到专用 Chrome 窗口")
    for handle in handles:
        owner = wintypes.DWORD()
        api.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value != pid or process_birth(pid) != birth:
            raise ContractError("Chrome 窗口归属已变化")
        api.ShowWindowAsync(handle, 9 if show else 6)
    while monotonic() < deadline:
        if all(bool(api.IsIconic(handle)) == (not show) for handle in handles):
            if show and process_birth(pid) == birth:
                api.SetForegroundWindow(handles[0])
            return {"minimized": not show, "foreground": api.GetForegroundWindow() in handles}
        sleep(0.05)
    raise ContractError("Windows 未在时限内更新 Chrome 窗口状态")
