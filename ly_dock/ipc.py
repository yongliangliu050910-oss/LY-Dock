"""Single-instance guardian & lightweight Win32 IPC wake-up channel (zero QtNetwork dependency)."""

from __future__ import annotations

import ctypes
from ctypes import POINTER, Structure, byref, c_int, c_size_t, c_ssize_t, wintypes
from typing import Callable, Optional

from version import IPC_SERVER_NAME, SINGLE_INSTANCE_MUTEX

ERROR_ALREADY_EXISTS = 183
HWND_MESSAGE = wintypes.HWND(-3)
WM_LYDOCK_OPEN_SETTINGS = 0x8000 + 0x4C59
SMTO_ABORTIFHUNG = 0x0002
IPC_WND_CLASS = "LYDockIPCMessageWnd_v1"

LRESULT = c_ssize_t
WPARAM = c_size_t
LPARAM = c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)


class WNDCLASSEXW(Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", c_int),
        ("cbWndExtra", c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.RegisterClassExW.argtypes = [POINTER(WNDCLASSEXW)]
_user32.RegisterClassExW.restype = wintypes.ATOM
_user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    c_int, c_int, c_int, c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
_user32.CreateWindowExW.restype = wintypes.HWND
_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.DestroyWindow.restype = wintypes.BOOL
_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
_user32.DefWindowProcW.restype = LRESULT
_user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_user32.FindWindowExW.restype = wintypes.HWND
_user32.SendMessageTimeoutW.argtypes = [
    wintypes.HWND, wintypes.UINT, WPARAM, LPARAM, wintypes.UINT, wintypes.UINT, POINTER(c_size_t),
]
_user32.SendMessageTimeoutW.restype = LRESULT


def notify_existing_instance(command: str = "OPEN_SETTINGS", timeout_ms: int = 1500) -> bool:
    """Send a wake-up command to an already running LY-Dock instance and wait for ACK."""
    if command != "OPEN_SETTINGS":
        return False
    hwnd = _user32.FindWindowExW(HWND_MESSAGE, None, IPC_WND_CLASS, IPC_SERVER_NAME)
    if not hwnd:
        return False
    ack = c_size_t(0)
    ok = _user32.SendMessageTimeoutW(
        hwnd,
        WM_LYDOCK_OPEN_SETTINGS,
        0,
        0,
        SMTO_ABORTIFHUNG,
        max(100, int(timeout_ms)),
        byref(ack),
    )
    return bool(ok and ack.value == 1)


class SingleInstanceGuard:
    """Holds kernel mutex and listens on a zero-overhead Win32 message-only window."""

    def __init__(self, on_open_settings: Optional[Callable[[], None]] = None, parent: object = None) -> None:
        self._mutex_handle: Optional[int] = None
        self._is_primary: bool = False
        self._hwnd: Optional[int] = None
        self._wndproc_ref: Optional[WNDPROC] = None
        self._on_open_settings = on_open_settings

        handle = _kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX)
        last_err = ctypes.get_last_error()
        if handle:
            self._mutex_handle = handle
            self._is_primary = (last_err != ERROR_ALREADY_EXISTS)

    @property
    def is_primary(self) -> bool:
        return self._is_primary

    def set_open_settings_callback(self, cb: Callable[[], None]) -> None:
        self._on_open_settings = cb

    def start_ipc_server(self) -> None:
        if not self._is_primary or self._hwnd:
            return

        def _wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == WM_LYDOCK_OPEN_SETTINGS:
                if self._on_open_settings is not None:
                    try:
                        self._on_open_settings()
                    except Exception:
                        pass
                return 1
            return int(_user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        self._wndproc_ref = WNDPROC(_wnd_proc)
        hinst = _kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = IPC_WND_CLASS
        _user32.RegisterClassExW(byref(wc))

        hwnd = _user32.CreateWindowExW(
            0, IPC_WND_CLASS, IPC_SERVER_NAME, 0,
            0, 0, 0, 0, HWND_MESSAGE, None, hinst, None,
        )
        if hwnd:
            self._hwnd = int(hwnd)

    def release(self) -> None:
        if self._hwnd:
            try:
                _user32.DestroyWindow(wintypes.HWND(self._hwnd))
            except Exception:
                pass
            self._hwnd = None
        self._wndproc_ref = None
        if self._mutex_handle:
            _kernel32.CloseHandle(self._mutex_handle)
            self._mutex_handle = None
