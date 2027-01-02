"""Windows 10/11 native API integration layer (64-bit ctypes + pywin32)."""

from __future__ import annotations

import configparser
import ctypes
from ctypes import POINTER, Structure, byref, c_int, c_int64, c_long, c_size_t, c_uint, c_void_p, wintypes
import os
from pathlib import Path
import re
import shutil
import sys
from typing import TYPE_CHECKING, Dict, List, Optional, Set, Tuple
import winreg
import zlib

import win32api
import win32con
import win32gui

from version import APP_STATE_REGISTRY_KEY, AUTORUN_REGISTRY_KEY, AUTORUN_TASK_NAME, AUTORUN_VALUE_NAME

if TYPE_CHECKING:
    from PIL import Image

# ---------------------------------------------------------------------------
# Win32 Constants & 64-bit Safe ctypes Signatures
# ---------------------------------------------------------------------------
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_MAXIMIZE = 0x01000000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
LWA_ALPHA = 0x00000002

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
PW_RENDERFULLCONTENT = 0x00000002
SPI_GETANIMATION = 0x0048
SPI_SETANIMATION = 0x0049

MONITOR_DEFAULTTOPRIMARY = 1
MONITOR_DEFAULTTONEAREST = 2

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

SHGFI_SYSICONINDEX = 0x000004000
SHIL_JUMBO = 0x0004
SHIL_EXTRALARGE = 0x0002
ILD_TRANSPARENT = 0x00000001

VK_LWIN = 0x5B
VK_TAB = 0x09
VK_S = 0x53
KEYEVENTF_KEYUP = 0x0002

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

_user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.SetWindowDisplayAffinity.restype = wintypes.BOOL

_GetWindowLongPtrW = getattr(_user32, "GetWindowLongPtrW", _user32.GetWindowLongW)
_SetWindowLongPtrW = getattr(_user32, "SetWindowLongPtrW", _user32.SetWindowLongW)
_GetWindowLongPtrW.argtypes = [wintypes.HWND, c_int]
_GetWindowLongPtrW.restype = c_size_t
_SetWindowLongPtrW.argtypes = [wintypes.HWND, c_int, c_size_t]
_SetWindowLongPtrW.restype = c_size_t

_user32.IsZoomed.argtypes = [wintypes.HWND]
_user32.IsZoomed.restype = wintypes.BOOL
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.IsIconic.restype = wintypes.BOOL
_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_user32.FindWindowExW.restype = wintypes.HWND
_user32.GetLayeredWindowAttributes.argtypes = [
    wintypes.HWND,
    POINTER(wintypes.COLORREF),
    POINTER(wintypes.BYTE),
    POINTER(wintypes.DWORD),
]
_user32.GetLayeredWindowAttributes.restype = wintypes.BOOL

_shell32.ShellExecuteW.argtypes = [
    wintypes.HWND,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    c_int,
]
_shell32.ShellExecuteW.restype = c_size_t

_dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, c_void_p, wintypes.DWORD]
_dwmapi.DwmGetWindowAttribute.restype = ctypes.HRESULT


class POINT(Structure):
    _fields_ = [("x", c_long), ("y", c_long)]


class RECT(Structure):
    _fields_ = [("left", c_long), ("top", c_long), ("right", c_long), ("bottom", c_long)]


class MONITORINFO(Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


_user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.MonitorFromWindow.restype = wintypes.HANDLE
_user32.MonitorFromPoint.argtypes = [POINT, wintypes.DWORD]
_user32.MonitorFromPoint.restype = wintypes.HANDLE
_user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, POINTER(MONITORINFO)]
_user32.GetMonitorInfoW.restype = wintypes.BOOL
_user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, c_uint]
_user32.PrintWindow.restype = wintypes.BOOL
_user32.SystemParametersInfoW.argtypes = [c_uint, c_uint, c_void_p, c_uint]
_user32.SystemParametersInfoW.restype = wintypes.BOOL


class ANIMATIONINFO(Structure):
    _fields_ = [
        ("cbSize", c_uint),
        ("iMinAnimate", c_int),
    ]

_gdi32.SetStretchBltMode.argtypes = [wintypes.HDC, c_int]
_gdi32.SetStretchBltMode.restype = c_int
_gdi32.StretchBlt.argtypes = [
    wintypes.HDC, c_int, c_int, c_int, c_int,
    wintypes.HDC, c_int, c_int, c_int, c_int, wintypes.DWORD,
]
_gdi32.StretchBlt.restype = wintypes.BOOL
_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, c_int, c_int]
_gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
_gdi32.SelectObject.restype = wintypes.HANDLE
_gdi32.DeleteDC.argtypes = [wintypes.HDC]
_gdi32.DeleteDC.restype = wintypes.BOOL

_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD

STRETCH_COLORONCOLOR = 3


# ---------------------------------------------------------------------------
# DPI & OS Capability Checks
# ---------------------------------------------------------------------------
def enable_per_monitor_dpi_awareness() -> None:
    try:
        _user32.SetProcessDpiAwarenessContext(c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            _user32.SetProcessDPIAware()
        except Exception:
            pass


def supports_exclude_from_capture() -> bool:
    try:
        ver = sys.getwindowsversion()
        return (ver.major > 10) or (ver.major == 10 and ver.build >= 19041)
    except Exception:
        return False


def set_window_exclude_from_capture(hwnd: int, enable: bool = True) -> bool:
    if not hwnd or not supports_exclude_from_capture():
        return False
    flag = WDA_EXCLUDEFROMCAPTURE if enable else WDA_NONE
    return bool(_user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), wintypes.DWORD(flag)))


def apply_dock_window_styles(hwnd: int) -> None:
    if not hwnd:
        return
    ex = _GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE)
    new_ex = (ex | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & (~WS_EX_APPWINDOW)
    if new_ex != ex:
        _SetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE, new_ex)


def set_dock_click_through(hwnd: int, passthrough: bool) -> None:
    """Toggle WS_EX_TRANSPARENT so parked/sliding Dock passes 100% of clicks through without SW_HIDE."""
    if not hwnd:
        return
    ex = _GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE)
    new_ex = (ex | WS_EX_TRANSPARENT) if passthrough else (ex & (~WS_EX_TRANSPARENT))
    if new_ex != ex:
        _SetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE, new_ex)


def is_window_cloaked(hwnd: int) -> bool:
    """Detect DWM-cloaked background windows (suspended UWP apps / other virtual desktops)."""
    cloaked = c_int(0)
    hr = _dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), DWMWA_CLOAKED, byref(cloaked), ctypes.sizeof(cloaked))
    return (hr == 0) and (cloaked.value != 0)


def set_system_minimize_animation(enable: bool) -> Optional[bool]:
    """Session-only toggle of Windows' default min/max taskbar zoom (`fWinIni=0`, registry untouched).

    Returns the previous `iMinAnimate` boolean state so it can be restored cleanly on exit.
    """
    try:
        cur = ANIMATIONINFO()
        cur.cbSize = ctypes.sizeof(ANIMATIONINFO)
        prev: Optional[bool] = None
        if _user32.SystemParametersInfoW(SPI_GETANIMATION, cur.cbSize, byref(cur), 0):
            prev = bool(cur.iMinAnimate != 0)
        new_ai = ANIMATIONINFO()
        new_ai.cbSize = ctypes.sizeof(ANIMATIONINFO)
        new_ai.iMinAnimate = 1 if enable else 0
        _user32.SystemParametersInfoW(SPI_SETANIMATION, new_ai.cbSize, byref(new_ai), 0)
        return prev
    except Exception:
        return None


def get_primary_monitor_physical_rect() -> Tuple[int, int, int, int]:
    hmon = _user32.MonitorFromPoint(POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
    if hmon:
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if _user32.GetMonitorInfoW(hmon, byref(mi)):
            r = mi.rcMonitor
            return int(r.left), int(r.top), int(r.right), int(r.bottom)
    return 0, 0, 1920, 1080


def get_window_extended_frame_rect(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    """Return exact visible DWM frame `(left, top, right, bottom)` excluding invisible Win10 shadow margins."""
    try:
        rc = RECT()
        hr = _dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS, byref(rc), ctypes.sizeof(rc)
        )
        if hr == 0 and (rc.right - rc.left) > 16 and (rc.bottom - rc.top) > 16:
            return int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)
        wl, wt, wr, wb = win32gui.GetWindowRect(hwnd)
        if (wr - wl) > 16 and (wb - wt) > 16:
            return int(wl), int(wt), int(wr), int(wb)
    except Exception:
        pass
    return None


def resolve_effective_window_exe(hwnd: int) -> Tuple[str, str]:
    """Return `(cls_low, exe_full)` resolving UWP `ApplicationFrameHost.exe` child `CoreWindow`."""
    try:
        cls_low = (win32gui.GetClassName(hwnd) or "").strip().lower()
        _, pid = win32process_get_pid(hwnd)
        exe_full = get_process_image_path(pid) if pid else ""
        if exe_full and os.path.basename(exe_full).lower() == "applicationframehost.exe":
            child = int(_user32.FindWindowExW(wintypes.HWND(hwnd), None, "Windows.UI.Core.CoreWindow", None) or 0)
            if child:
                _, cpid = win32process_get_pid(child)
                cexe = get_process_image_path(cpid) if cpid else ""
                if cexe:
                    exe_full = cexe
        return cls_low, exe_full
    except Exception:
        return "", ""


def _make_topdown_bmi(width: int, height: int) -> "BITMAPINFOHEADER":
    bmi = BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.biWidth = int(width)
    bmi.biHeight = -int(height)
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bmi.biCompression = 0
    return bmi


def capture_window_bgra_snapshot(
    hwnd: int,
    prefer_screen_blt: bool = True,
    max_width: int = 1280,
) -> Optional[Tuple[bytes, int, int, Tuple[int, int, int, int]]]:
    """Capture a window's visible pixels into BGRA bytes + primary-monitor-relative physical rect `(x, y, w, h)`."""
    bounds = get_window_extended_frame_rect(hwnd)
    if bounds is None:
        return None
    ml, mt, mr, mb = get_primary_monitor_physical_rect()
    bl, bt, br, bb = bounds

    cl = max(ml, bl)
    ct = max(mt, bt)
    cr = min(mr, br)
    cb = min(mb, bb)
    cw, ch = cr - cl, cb - ct
    if cw < 32 or ch < 32:
        return None

    scale = min(1.0, float(max_width) / float(cw))
    tw = max(32, int(round(cw * scale)))
    th = max(32, int(round(ch * scale)))

    hdc_screen = 0
    mem_dc = 0
    old_bmp = 0
    bmp = 0
    src_full_dc = 0
    old_src_bmp = 0
    src_full_bmp = 0
    try:
        hdc_screen = win32gui.GetDC(0)
        if not hdc_screen:
            return None
        mem_dc = _gdi32.CreateCompatibleDC(hdc_screen)
        if not mem_dc:
            return None
        _gdi32.SetStretchBltMode(mem_dc, STRETCH_COLORONCOLOR)
        bmp = _gdi32.CreateCompatibleBitmap(hdc_screen, tw, th)
        if not bmp:
            return None
        old_bmp = _gdi32.SelectObject(mem_dc, bmp)

        ok = False
        if prefer_screen_blt:
            ok = bool(_gdi32.StretchBlt(mem_dc, 0, 0, tw, th, hdc_screen, cl, ct, cw, ch, win32con.SRCCOPY))
        else:
            wl, wt, wr, wb = win32gui.GetWindowRect(hwnd)
            ww, wh = max(1, wr - wl), max(1, wb - wt)
            src_full_dc = _gdi32.CreateCompatibleDC(hdc_screen)
            src_full_bmp = _gdi32.CreateCompatibleBitmap(hdc_screen, ww, wh)
            if src_full_dc and src_full_bmp:
                old_src_bmp = _gdi32.SelectObject(src_full_dc, src_full_bmp)
                if _user32.PrintWindow(wintypes.HWND(hwnd), src_full_dc, PW_RENDERFULLCONTENT):
                    off_x = max(0, cl - wl)
                    off_y = max(0, ct - wt)
                    ok = bool(
                        _gdi32.StretchBlt(
                            mem_dc, 0, 0, tw, th,
                            src_full_dc, off_x, off_y, min(cw, ww - off_x), min(ch, wh - off_y),
                            win32con.SRCCOPY,
                        )
                    )

        if not ok:
            return None
        bmi = _make_topdown_bmi(tw, th)
        buf = ctypes.create_string_buffer(tw * th * 4)
        if _gdi32.GetDIBits(hdc_screen, bmp, 0, th, buf, byref(bmi), 0) <= 0:
            return None
        return buf.raw, tw, th, (cl - ml, ct - mt, cw, ch)
    except Exception:
        return None
    finally:
        if mem_dc and old_bmp:
            _gdi32.SelectObject(mem_dc, old_bmp)
        if src_full_dc and old_src_bmp:
            _gdi32.SelectObject(src_full_dc, old_src_bmp)
        if bmp:
            _gdi32.DeleteObject(bmp)
        if src_full_bmp:
            _gdi32.DeleteObject(src_full_bmp)
        if mem_dc:
            _gdi32.DeleteDC(mem_dc)
        if src_full_dc:
            _gdi32.DeleteDC(src_full_dc)
        if hdc_screen:
            try:
                win32gui.ReleaseDC(0, hdc_screen)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Zero-Leak Desktop Strip Capturer (Pure GDI32 ctypes, Zero MFC win32ui)
# ---------------------------------------------------------------------------
class DesktopBackdropCapturer:
    def __init__(self) -> None:
        self._hdc_screen: int = 0
        self._mem_dc: int = 0
        self._bmp: int = 0
        self._old_bmp: int = 0
        self._pixel_buf = None
        self._bmi = None
        self._buf_w: int = 0
        self._buf_h: int = 0
        self._last_checksum: int = -1

    def _ensure_buffers(self, target_w: int, target_h: int) -> bool:
        if self._bmp and self._buf_w == target_w and self._buf_h == target_h:
            return True
        self.release()
        try:
            self._hdc_screen = win32gui.GetDC(0)
            if not self._hdc_screen:
                return False
            self._mem_dc = int(_gdi32.CreateCompatibleDC(self._hdc_screen) or 0)
            if not self._mem_dc:
                self.release()
                return False
            _gdi32.SetStretchBltMode(self._mem_dc, STRETCH_COLORONCOLOR)
            self._bmp = int(_gdi32.CreateCompatibleBitmap(self._hdc_screen, target_w, target_h) or 0)
            if not self._bmp:
                self.release()
                return False
            self._old_bmp = int(_gdi32.SelectObject(self._mem_dc, self._bmp) or 0)
            self._pixel_buf = ctypes.create_string_buffer(target_w * target_h * 4)
            self._bmi = _make_topdown_bmi(target_w, target_h)
            self._buf_w = target_w
            self._buf_h = target_h
            self._last_checksum = -1
            return True
        except Exception:
            self.release()
            return False

    def capture_physical_rect(
        self,
        phys_x: int,
        phys_y: int,
        phys_w: int,
        phys_h: int,
        downsample: int = 1,
        force: bool = False,
    ) -> Tuple[str, Optional[Tuple[bytes, int, int]]]:
        if phys_w <= 8 or phys_h <= 8:
            return "unchanged", None

        ds = max(1, int(downsample))
        out_w = max(16, phys_w // ds)
        out_h = max(12, phys_h // ds)

        for attempt in range(2):
            if not self._ensure_buffers(out_w, out_h):
                return "unchanged", None

            try:
                ok = _gdi32.StretchBlt(
                    self._mem_dc, 0, 0, out_w, out_h,
                    self._hdc_screen, int(phys_x), int(phys_y), int(phys_w), int(phys_h),
                    win32con.SRCCOPY,
                )
                if not ok or _gdi32.GetDIBits(self._hdc_screen, self._bmp, 0, out_h, self._pixel_buf, byref(self._bmi), 0) <= 0:
                    self.release()
                    if attempt == 0:
                        continue
                    return "unchanged", None

                chk = zlib.adler32(self._pixel_buf)
                if not force and chk == self._last_checksum:
                    return "unchanged", None

                self._last_checksum = chk
                return "updated", (self._pixel_buf.raw, out_w, out_h)
            except Exception:
                self.release()
                if attempt == 0:
                    continue
                return "unchanged", None
        return "unchanged", None

    def invalidate(self) -> None:
        self._last_checksum = -1

    def release(self) -> None:
        if self._mem_dc and self._old_bmp:
            try:
                _gdi32.SelectObject(self._mem_dc, self._old_bmp)
            except Exception:
                pass
        if self._bmp:
            try:
                _gdi32.DeleteObject(self._bmp)
            except Exception:
                pass
        if self._mem_dc:
            try:
                _gdi32.DeleteDC(self._mem_dc)
            except Exception:
                pass
        if self._hdc_screen:
            try:
                win32gui.ReleaseDC(0, self._hdc_screen)
            except Exception:
                pass
        self._old_bmp = 0
        self._bmp = 0
        self._mem_dc = 0
        self._hdc_screen = 0
        self._pixel_buf = None
        self._bmi = None
        self._buf_w = 0
        self._buf_h = 0
        self._last_checksum = -1


# ---------------------------------------------------------------------------
# Z-Order + DWM-Cloak Aware Dual-Monitor Primary-Screen Coverage Detector
# ---------------------------------------------------------------------------
_EXCLUDED_WINDOW_CLASSES = {
    "progman",
    "workerw",
    "shell_traywnd",
    "shell_secondarytraywnd",
    "windows.ui.core.corewindow",
    "xamlexplorerhostislandwindow",
    "multitaskingviewframe",
    "foregroundstaging",
    "cef-osc-widget",
    "edgeuiinputtopwndclass",
    "dummydwmlistenerwindow",
}

_EXCLUDED_EXE_BASENAMES = {
    "wallpaper32.exe",
    "wallpaper64.exe",
    "searchapp.exe",
    "searchui.exe",
    "searchhost.exe",
    "startmenuexperiencehost.exe",
    "shellexperiencehost.exe",
    "lockapp.exe",
    "textinputhost.exe",
    "nvidia overlay.exe",
    "nvidia share.exe",
    "gamebar.exe",
    "gamebarftserver.exe",
}


def is_passive_overlay_exstyle(ex_style: int, hwnd: int = 0) -> bool:
    """Return True for non-activating / click-through / tool-overlay HUDs (e.g. NVIDIA GeForce Overlay)."""
    if (ex_style & WS_EX_TRANSPARENT) or (ex_style & WS_EX_NOACTIVATE):
        return True
    if (ex_style & WS_EX_TOOLWINDOW) and not (ex_style & WS_EX_APPWINDOW):
        return True
    if hwnd and (ex_style & WS_EX_LAYERED):
        cr = wintypes.COLORREF(0)
        alpha = wintypes.BYTE(255)
        flags = wintypes.DWORD(0)
        if _user32.GetLayeredWindowAttributes(wintypes.HWND(hwnd), byref(cr), byref(alpha), byref(flags)):
            if (flags.value & LWA_ALPHA) and alpha.value <= 5:
                return True
    return False


class PROCESSENTRY32W(Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, POINTER(PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, POINTER(PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, POINTER(wintypes.DWORD)]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL


def get_process_image_path(pid: int) -> str:
    if pid <= 4:
        return ""
    hproc = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not hproc:
        return ""
    try:
        buf_len = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if _kernel32.QueryFullProcessImageNameW(hproc, 0, buf, byref(buf_len)):
            return buf.value
        return ""
    finally:
        _kernel32.CloseHandle(hproc)


def win32process_get_pid(hwnd: int) -> Tuple[int, int]:
    pid = wintypes.DWORD(0)
    tid_val = _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), byref(pid))
    return int(tid_val), int(pid.value)


def _classify_primary_coverage_hwnd(
    hwnd: int,
    own_hwnds: Set[int],
    hide_on_maximized: bool,
    hmon_primary: int,
    ml: int,
    mt: int,
    mr: int,
    mb: int,
    work_rect: Optional[Tuple[int, int, int, int]] = None,
) -> Tuple[str, bool]:
    """Inspect a single top-level window for primary-monitor coverage.

    Returns `(action, is_true_fullscreen)` where `action` is:
    - `"stop_desktop"`: desktop shell layer reached (`Progman` / `WorkerW` with `SHELLDLL_DefView`)
    - `"cover"`: window covers primary monitor and should hide the Dock
    - `"skip"`: ignore this window and continue scanning
    """
    if not hwnd or hwnd in own_hwnds or not win32gui.IsWindowVisible(hwnd) or _user32.IsIconic(wintypes.HWND(hwnd)):
        return "skip", False

    cls_raw = win32gui.GetClassName(hwnd) or ""
    cls_low = cls_raw.strip().lower()

    if cls_low == "progman":
        return "stop_desktop", False
    if cls_low == "workerw":
        def_view = _user32.FindWindowExW(wintypes.HWND(hwnd), None, "SHELLDLL_DefView", None)
        if def_view:
            return "stop_desktop", False
        return "skip", False

    if cls_low in _EXCLUDED_WINDOW_CLASSES:
        return "skip", False

    ex_style = _GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE)
    if is_passive_overlay_exstyle(ex_style, hwnd):
        return "skip", False

    if is_window_cloaked(hwnd):
        return "skip", False

    hmon_w = _user32.MonitorFromWindow(wintypes.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
    if hmon_w != hmon_primary:
        return "skip", False

    mon_w = max(1, mr - ml)
    mon_h = max(1, mb - mt)
    wl, wt, wr, wb = win32gui.GetWindowRect(hwnd)
    inter_w = min(wr, mr) - max(wl, ml)
    inter_h = min(wb, mb) - max(wt, mt)
    is_zoomed = bool(_user32.IsZoomed(wintypes.HWND(hwnd)))
    covers_work = False
    if work_rect is not None:
        wk_l, wk_t, wk_r, wk_b = work_rect
        wk_w = max(1, wk_r - wk_l)
        wk_h = max(1, wk_b - wk_t)
        covers_work = (min(wr, wk_r) - max(wl, wk_l) >= wk_w - 4) and (min(wb, wk_b) - max(wt, wk_t) >= wk_h - 4)
    covers_monitor = ((inter_w >= mon_w - 4) and (inter_h >= mon_h - 52)) or covers_work

    if not (is_zoomed or covers_monitor):
        return "skip", False

    _, pid = win32process_get_pid(hwnd)
    if pid:
        exe_full = get_process_image_path(pid)
        if exe_full:
            exe_base = os.path.basename(exe_full).lower()
            if exe_base in _EXCLUDED_EXE_BASENAMES:
                return "skip", False
            if exe_base == "explorer.exe" and cls_low not in ("cabinetwclass", "explorewclass"):
                return "skip", False

    style = _GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_STYLE)
    has_caption = (style & WS_CAPTION) == WS_CAPTION
    has_thick = (style & WS_THICKFRAME) != 0
    exact_full = (wl <= ml + 2 and wt <= mt + 2 and wr >= mr - 2 and wb >= mb - 2)

    if exact_full and not (is_zoomed and has_caption and has_thick):
        return "cover", True

    if (is_zoomed or covers_monitor) and hide_on_maximized:
        return "cover", False

    return "skip", False


def is_foreground_window_covering_primary(
    own_hwnds: Set[int],
    hide_on_maximized: bool = True,
) -> bool:
    """Fast O(1) check whether the current foreground window covers the primary monitor."""
    try:
        fg = int(_user32.GetForegroundWindow() or 0)
        if not fg:
            return False
        hmon_primary = _user32.MonitorFromPoint(POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
        if not hmon_primary:
            return False
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if not _user32.GetMonitorInfoW(hmon_primary, byref(mi)):
            return False
        ml, mt, mr, mb = mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right, mi.rcMonitor.bottom
        wk_rect = (mi.rcWork.left, mi.rcWork.top, mi.rcWork.right, mi.rcWork.bottom)
        action, _ = _classify_primary_coverage_hwnd(
            fg, own_hwnds, hide_on_maximized, hmon_primary, ml, mt, mr, mb, work_rect=wk_rect
        )
        return action == "cover"
    except Exception:
        return False


def check_primary_screen_coverage(
    own_hwnds: Set[int],
    hide_on_maximized: bool = True,
) -> Tuple[bool, bool]:
    """Inspect top-to-bottom Z-order on the PRIMARY monitor.

    Returns:
        `(should_hide_dock, is_true_borderless_fullscreen)`
    - Stops scanning once the Windows Desktop shell (`Progman` or `WorkerW` containing `SHELLDLL_DefView`) is reached
      so pressing `Win + D` (Show Desktop) cleanly keeps the Dock visible on the desktop!
    - Ignores DWM-cloaked UWP background windows, Wallpaper Engine, Start Menu, and secondary-monitor windows.
    - Detects BOTH maximized apps (e.g. Chrome maximized across 2560x1440!) AND true fullscreen games/videos/F11!
    """
    try:
        hmon_primary = _user32.MonitorFromPoint(POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
        if not hmon_primary:
            return False, False

        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if not _user32.GetMonitorInfoW(hmon_primary, byref(mi)):
            return False, False

        ml, mt, mr, mb = mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right, mi.rcMonitor.bottom
        wk_rect = (mi.rcWork.left, mi.rcWork.top, mi.rcWork.right, mi.rcWork.bottom)

        state = {"hide": False, "true_fs": False, "stop": False}

        def _z_enum(hwnd: int, _) -> bool:
            if state["stop"]:
                return False
            action, is_fs = _classify_primary_coverage_hwnd(
                hwnd, own_hwnds, hide_on_maximized, hmon_primary, ml, mt, mr, mb, work_rect=wk_rect
            )
            if action == "stop_desktop":
                state["stop"] = True
                return False
            if action == "cover":
                state["hide"] = True
                state["true_fs"] = is_fs
                state["stop"] = True
                return False
            return True

        try:
            win32gui.EnumWindows(_z_enum, None)
        except Exception:
            pass
        return state["hide"], state["true_fs"]
    except Exception:
        return False, False


# ---------------------------------------------------------------------------
# Fast Background Process Scanner & Existing Window Activator
# ---------------------------------------------------------------------------
_GENERIC_PARENT_DIRS = {
    r"c:\windows", r"c:\windows\system32", r"c:\windows\syswow64",
    r"c:\program files", r"c:\program files (x86)",
}
_GENERIC_INTERPRETERS = {"python.exe", "pythonw.exe", "javaw.exe", "cmd.exe", "powershell.exe", "explorer.exe"}


def resolve_item_exe_criteria(target_exe: str, raw_path: str, custom_proc: str = "") -> Tuple[str, Set[str], str]:
    """Return `(norm_full_exe, matchable_exe_basenames, specific_app_dir)` for an app item."""
    names: Set[str] = set()
    if custom_proc:
        cp = custom_proc.strip().lower()
        names.add(cp if cp.endswith(".exe") else cp + ".exe")

    cand = (target_exe or "").strip()
    if not cand and raw_path and raw_path.lower().endswith(".lnk"):
        cand, _ = resolve_msix_package_from_lnk(raw_path)
    if not cand:
        cand = (raw_path or "").strip()
    if not cand or "://" in cand:
        return "", names, ""

    norm = os.path.normcase(os.path.normpath(cand))
    base = os.path.basename(norm).lower()
    app_dir = ""
    if base.endswith(".exe"):
        if base not in _GENERIC_INTERPRETERS:
            names.add(base)
        parent = os.path.dirname(norm)
        if parent and parent not in _GENERIC_PARENT_DIRS and len(parent) > 14:
            app_dir = parent
    return norm, names, app_dir


_PID_PATH_CACHE: Dict[Tuple[int, str], str] = {}


class ProcessSnapshot:
    def __init__(self) -> None:
        self.exe_names: Set[str] = set()
        self.full_paths: Set[str] = set()
        self.app_dirs: Set[str] = set()

    @classmethod
    def capture(cls) -> "ProcessSnapshot":
        snap = cls()
        hsnap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not hsnap or hsnap == wintypes.HANDLE(-1).value:
            return snap
        live_keys: Set[Tuple[int, str]] = set()
        try:
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = _kernel32.Process32FirstW(hsnap, byref(pe))
            while ok:
                name = (pe.szExeFile or "").strip().lower()
                pid = int(pe.th32ProcessID)
                if name:
                    snap.exe_names.add(name)
                ckey = (pid, name)
                live_keys.add(ckey)
                norm_full = _PID_PATH_CACHE.get(ckey)
                if norm_full is None:
                    raw_full = get_process_image_path(pid)
                    norm_full = os.path.normcase(os.path.normpath(raw_full)) if raw_full else ""
                    _PID_PATH_CACHE[ckey] = norm_full
                if norm_full:
                    snap.full_paths.add(norm_full)
                    parent = os.path.dirname(norm_full)
                    if parent and parent not in _GENERIC_PARENT_DIRS and len(parent) > 12:
                        snap.app_dirs.add(parent)
                ok = _kernel32.Process32NextW(hsnap, byref(pe))
        finally:
            _kernel32.CloseHandle(hsnap)
            if len(_PID_PATH_CACHE) > len(live_keys) + 32:
                for dead_k in list(_PID_PATH_CACHE.keys()):
                    if dead_k not in live_keys:
                        _PID_PATH_CACHE.pop(dead_k, None)
        return snap

    def is_item_running(self, target_exe: str, raw_path: str, custom_proc: str = "", item_type: str = "app") -> bool:
        if item_type == "web" and not custom_proc:
            return False
        norm, names, app_dir = resolve_item_exe_criteria(target_exe, raw_path, custom_proc)
        return bool(
            (norm and norm in self.full_paths)
            or (names and (names & self.exe_names))
            or (app_dir and app_dir in self.app_dirs)
        )


def try_activate_running_window(target_exe: str, custom_proc: str = "", raw_path: str = "") -> bool:
    norm_c, cand_names, dir_c = resolve_item_exe_criteria(target_exe, raw_path, custom_proc)
    if not norm_c and not cand_names and not dir_c:
        return False

    matched_hwnds: List[int] = []

    def _enum_cb(hwnd: int, _) -> bool:
        if not win32gui.IsWindowVisible(hwnd) or is_window_cloaked(hwnd) or not win32gui.GetWindowText(hwnd):
            return True
        if _GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return True
        _, pid = win32process_get_pid(hwnd)
        full = get_process_image_path(pid) if pid else ""
        if full:
            n_full = os.path.normcase(os.path.normpath(full))
            if (norm_c and n_full == norm_c) or (os.path.basename(n_full).lower() in cand_names) or (dir_c and os.path.dirname(n_full) == dir_c):
                matched_hwnds.append(hwnd)
        return True

    try:
        win32gui.EnumWindows(_enum_cb, None)
        if not matched_hwnds:
            return False
        target_hwnd = matched_hwnds[0]
        if _user32.IsIconic(wintypes.HWND(target_hwnd)):
            win32gui.ShowWindow(target_hwnd, win32con.SW_RESTORE)
        else:
            win32gui.ShowWindow(target_hwnd, win32con.SW_SHOW)
        try:
            win32gui.SetForegroundWindow(target_hwnd)
        except Exception:
            pass
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Native MSIX / AppX / Microsoft Store Shortcut Resolver (Fixes Kazumi Blue Tile!)
# ---------------------------------------------------------------------------
_MSIX_CACHE: Dict[str, Tuple[str, str]] = {}


def _score_msix_logo_variant(p: Path) -> int:
    """Rank MSIX PNG assets: strongly prefer unplated 256px high-DPI transparent app icons!"""
    n = p.name.lower()
    score = 0
    if "unplated" in n and "lightunplated" not in n:
        score += 1200
    elif "lightunplated" in n:
        score += 1050
    if "targetsize-256" in n:
        score += 900
    elif "targetsize-96" in n or "targetsize-80" in n:
        score += 550
    elif "scale-400" in n:
        score += 750
    elif "scale-200" in n:
        score += 600
    elif "scale-150" in n:
        score += 400
    if "square44x44" in n:
        score += 200
    elif "square150x150" in n:
        score += 100
    return score


def resolve_msix_package_from_lnk(lnk_path: str) -> Tuple[str, str]:
    """Resolve an MSIX/UWP `.lnk` shortcut into `(target_exe_path, best_unplated_png_logo_path)`.

    Bypasses Windows 10's legacy SHIL_JUMBO solid-blue `#0078D7` Start Menu tile placeholder!
    """
    norm_key = os.path.normcase(os.path.normpath(lnk_path))
    if norm_key in _MSIX_CACHE:
        return _MSIX_CACHE[norm_key]

    res_exe, res_logo = "", ""
    try:
        raw = Path(lnk_path).read_bytes()
        pfn = ""
        for decoded in (
            raw.decode("utf-16le", errors="ignore"),
            raw[1:].decode("utf-16le", errors="ignore"),
            raw.decode("latin1", errors="ignore"),
        ):
            m = re.search(r"([A-Za-z0-9.\-]+_[A-Za-z0-9]{10,16})", decoded)
            if m:
                pfn = m.group(1)
                break

        if pfn and "_" in pfn:
            pkg_prefix = pfn.rsplit("_", 1)[0].lower() + "_"
            pkg_suffix = "_" + pfn.rsplit("_", 1)[1].lower()
            reg_path = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
            root_folder = ""
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path) as k:
                idx = 0
                while True:
                    try:
                        sub_name = winreg.EnumKey(k, idx)
                        idx += 1
                        low = sub_name.lower()
                        if low.startswith(pkg_prefix) and low.endswith(pkg_suffix):
                            with winreg.OpenKey(k, sub_name) as sk:
                                val, _ = winreg.QueryValueEx(sk, "PackageRootFolder")
                                if val and os.path.isdir(val):
                                    root_folder = str(val)
                                    break
                    except OSError:
                        break

            if root_folder:
                root_p = Path(root_folder)
                manifest = root_p / "AppxManifest.xml"
                if manifest.exists():
                    txt = manifest.read_text(encoding="utf-8", errors="ignore")
                    exes = re.findall(r'Executable="([^"]+)"', txt)
                    for ex_rel in exes:
                        cand_exe = root_p / ex_rel
                        if cand_exe.exists():
                            res_exe = str(cand_exe)
                            break

                    logos = re.findall(r'(?:Square44x44Logo|Square150x150Logo|Logo)="([^"]+)"', txt)
                    candidates: List[Path] = []
                    for lg_rel in logos:
                        lp = root_p / lg_rel
                        if lp.exists():
                            candidates.append(lp)
                        if lp.parent.exists():
                            candidates.extend(lp.parent.glob(f"{lp.stem}*{lp.suffix}"))
                    if candidates:
                        best = max(candidates, key=_score_msix_logo_variant)
                        res_logo = str(best)
    except Exception:
        pass

    _MSIX_CACHE[norm_key] = (res_exe, res_logo)
    return res_exe, res_logo


# ---------------------------------------------------------------------------
# Shortcut (.lnk / .url / .exe) Resolution & Safe ShellExecuteW Launch
# ---------------------------------------------------------------------------
def resolve_shortcut_or_file(file_path: str) -> Dict[str, str]:
    p = Path(file_path)
    name = p.stem if p.suffix.lower() in (".lnk", ".exe", ".url") else p.name
    # Strip trailing " - 快捷方式" cleanly for prettier Dock tooltips!
    name = re.sub(r"\s*-\s*快捷方式$", "", name).strip() or name
    result = {
        "name": name or str(p),
        "path": str(p),
        "target_exe": str(p) if p.suffix.lower() == ".exe" else "",
        "working_dir": str(p.parent) if p.parent.exists() else "",
        "arguments": "",
        "icon_location": "",
    }

    ext = p.suffix.lower()
    if ext == ".lnk" and p.exists():
        try:
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
            shell = win32com.client.Dispatch("WScript.Shell")
            sc = shell.CreateShortcut(str(p))
            target = os.path.expandvars(str(sc.TargetPath or "").strip())
            args = str(sc.Arguments or "").strip()
            wdir = os.path.expandvars(str(sc.WorkingDirectory or "").strip())
            icon_loc = os.path.expandvars(str(sc.IconLocation or "").strip())
            if target:
                result["target_exe"] = target
                if not wdir and Path(target).parent.exists():
                    wdir = str(Path(target).parent)
            if wdir:
                result["working_dir"] = wdir
            result["arguments"] = args
            if icon_loc and icon_loc != ",0":
                result["icon_location"] = icon_loc
        except Exception:
            pass

        # MSIX / Microsoft Store shortcut fallback (TargetPath is empty in WScript.Shell!)
        if not result["target_exe"]:
            msix_exe, msix_logo = resolve_msix_package_from_lnk(str(p))
            if msix_exe:
                result["target_exe"] = msix_exe
            if msix_logo and not result["icon_location"]:
                result["icon_location"] = msix_logo

    elif ext == ".url" and p.exists():
        try:
            cp = configparser.ConfigParser(interpolation=None)
            cp.read(str(p), encoding="utf-8", errors="ignore")
            if cp.has_section("InternetShortcut"):
                icon_file = cp.get("InternetShortcut", "IconFile", fallback="").strip()
                icon_idx = cp.get("InternetShortcut", "IconIndex", fallback="0").strip()
                if icon_file:
                    result["icon_location"] = f"{icon_file},{icon_idx}"
        except Exception:
            pass

    return result


def _get_system_explorer_exe() -> str:
    found = shutil.which("explorer.exe")
    if found and os.path.isfile(found):
        return found
    cand = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe")
    return cand if os.path.isfile(cand) else "explorer.exe"


def launch_path_safely(path: str, arguments: str = "", working_dir: str = "") -> Tuple[bool, str]:
    if not path or not path.strip():
        return False, "启动路径为空"

    expanded = os.path.expandvars(path.strip().strip('"'))
    low = expanded.lower()

    if "://" in expanded or low.startswith(("ms-", "shell:", "::{")):
        try:
            args_ptr = arguments if arguments else None
            rc = _shell32.ShellExecuteW(None, "open", expanded, args_ptr, None, win32con.SW_SHOWNORMAL)
            if rc <= 32 and low.startswith(("shell:", "::{")):
                exp_exe = _get_system_explorer_exe()
                rc = _shell32.ShellExecuteW(None, "open", exp_exe, expanded, None, win32con.SW_SHOWNORMAL)
            return (rc > 32), ("" if rc > 32 else f"系统无法打开链接 (错误码 {rc})")
        except Exception as exc:
            return False, str(exc)

    p = Path(expanded)
    if not p.exists() and not p.is_absolute():
        which_p = shutil.which(expanded)
        if which_p:
            p = Path(which_p)

    if not p.exists():
        return False, f"找不到目标文件：{p}"

    if p.suffix.lower() in (".lnk", ".url") or p.is_dir():
        wdir = working_dir if (working_dir and os.path.isdir(working_dir)) else str(p.parent)
        rc = _shell32.ShellExecuteW(None, "open", str(p), None, wdir, win32con.SW_SHOWNORMAL)
    else:
        wdir = working_dir if (working_dir and os.path.isdir(working_dir)) else str(p.parent)
        args_ptr = arguments if arguments else None
        rc = _shell32.ShellExecuteW(None, "open", str(p), args_ptr, wdir, win32con.SW_SHOWNORMAL)

    if rc <= 32:
        if rc == 5:
            return False, "用户取消了管理员权限请求或访问被拒绝"
        return False, f"启动失败 (Windows Shell 错误码: {rc})"
    return True, ""


def _extract_exe_from_command(cmd: str) -> str:
    s = os.path.expandvars((cmd or "").strip())
    if not s:
        return ""
    if s.startswith('"'):
        end_q = s.find('"', 1)
        cand = s[1:end_q] if end_q > 1 else s.strip('"')
    else:
        m = re.match(r"^(.+?\.exe)\b", s, flags=re.IGNORECASE)
        cand = m.group(1) if m else s.split()[0]
    cand = cand.strip().strip('"')
    return cand if (cand and os.path.isfile(cand)) else ""


def detect_installed_browsers() -> List[Tuple[str, str]]:
    """Return `[("跟随系统默认浏览器", ""), (display_name, exe_path), ...]` deduplicated."""
    browsers: List[Tuple[str, str]] = [("跟随系统默认浏览器", "")]
    seen_exes: Set[str] = set()

    def _add(label: str, exe_path: str) -> None:
        if not exe_path or not os.path.isfile(exe_path):
            return
        base_low = os.path.basename(exe_path).lower()
        if base_low == "iexplore.exe":
            return
        norm = os.path.normcase(os.path.normpath(exe_path))
        if norm in seen_exes:
            return
        seen_exes.add(norm)
        browsers.append((label.strip() or Path(exe_path).stem, exe_path))

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for sub in (r"SOFTWARE\Clients\StartMenuInternet", r"SOFTWARE\WOW6432Node\Clients\StartMenuInternet"):
            try:
                with winreg.OpenKey(root, sub) as k:
                    idx = 0
                    while True:
                        try:
                            bkey = winreg.EnumKey(k, idx)
                            idx += 1
                        except OSError:
                            break
                        disp = bkey
                        try:
                            with winreg.OpenKey(k, bkey) as bk:
                                v, _ = winreg.QueryValueEx(bk, "")
                                if v and not str(v).startswith("@"):
                                    disp = str(v)
                        except OSError:
                            pass
                        try:
                            with winreg.OpenKey(k, bkey + r"\Capabilities") as ck:
                                v, _ = winreg.QueryValueEx(ck, "ApplicationName")
                                if v and not str(v).startswith("@"):
                                    disp = str(v)
                        except OSError:
                            pass
                        try:
                            with winreg.OpenKey(k, bkey + r"\shell\open\command") as cmdk:
                                raw_cmd, _ = winreg.QueryValueEx(cmdk, "")
                                exe_p = _extract_exe_from_command(str(raw_cmd))
                                _add(disp, exe_p)
                        except OSError:
                            pass
            except OSError:
                pass

    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pfx86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    lad = os.environ.get("LOCALAPPDATA", "")
    common_candidates = [
        ("Google Chrome", os.path.join(pf, r"Google\Chrome\Application\chrome.exe")),
        ("Google Chrome", os.path.join(lad, r"Google\Chrome\Application\chrome.exe")),
        ("Microsoft Edge", os.path.join(pfx86, r"Microsoft\Edge\Application\msedge.exe")),
        ("Microsoft Edge", os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe")),
        ("Mozilla Firefox", os.path.join(pf, r"Mozilla Firefox\firefox.exe")),
        ("Brave", os.path.join(pf, r"BraveSoftware\Brave-Browser\Application\brave.exe")),
        ("Brave", os.path.join(lad, r"BraveSoftware\Brave-Browser\Application\brave.exe")),
        ("Vivaldi", os.path.join(lad, r"Vivaldi\Application\vivaldi.exe")),
        ("Opera", os.path.join(lad, r"Programs\Opera\opera.exe")),
        ("夸克浏览器", os.path.join(lad, r"Quark\Application\quark.exe")),
        ("豆包浏览器", os.path.join(lad, r"Doubao\Application\doubao.exe")),
        ("QQ浏览器", os.path.join(pfx86, r"Tencent\QQBrowser\QQBrowser.exe")),
        ("360极速浏览器", os.path.join(lad, r"360Chrome\Chrome\Application\360chrome.exe")),
    ]
    for label, cand in common_candidates:
        _add(label, cand)

    return browsers


def launch_web_url(url: str, browser_path: str = "") -> Tuple[bool, str]:
    """Open `url` in user-selected `browser_path` (or Windows default browser if empty)."""
    clean_url = (url or "").strip()
    if not clean_url:
        return False, "网址为空"
    if "://" not in clean_url and not clean_url.lower().startswith(("about:", "edge:", "chrome:")):
        clean_url = "https://" + clean_url

    bp_raw = (browser_path or "").strip().strip('"')
    if not bp_raw:
        return launch_path_safely(clean_url)

    bp = Path(os.path.expandvars(bp_raw))
    if bp.suffix.lower() == ".lnk" and bp.exists():
        meta = resolve_shortcut_or_file(str(bp))
        if meta.get("target_exe"):
            bp = Path(meta["target_exe"])

    if not bp.is_file():
        return False, f"找不到所选浏览器：{bp.name}，请在设置中重新选择"

    safe_url = clean_url.replace('"', "%22")
    try:
        rc = _shell32.ShellExecuteW(None, "open", str(bp), f'"{safe_url}"', str(bp.parent), win32con.SW_SHOWNORMAL)
        return (rc > 32), ("" if rc > 32 else f"启动浏览器失败 (错误码 {rc})")
    except Exception as exc:
        return False, str(exc)


# ---------------------------------------------------------------------------
# High-DPI 256x256 Icon Extraction
# ---------------------------------------------------------------------------
class SHFILEINFOW(Structure):
    _fields_ = [
        ("hIcon", wintypes.HICON),
        ("iIcon", c_int),
        ("dwAttributes", wintypes.DWORD),
        ("szDisplayName", wintypes.WCHAR * 260),
        ("szTypeName", wintypes.WCHAR * 80),
    ]


class ICONINFO(Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


class BITMAP(Structure):
    _fields_ = [
        ("bmType", c_long),
        ("bmWidth", c_long),
        ("bmHeight", c_long),
        ("bmWidthBytes", c_long),
        ("bmPlanes", wintypes.WORD),
        ("bmBitsPixel", wintypes.WORD),
        ("bmBits", c_void_p),
    ]


class BITMAPINFOHEADER(Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", c_long),
        ("biHeight", c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", c_long),
        ("biYPelsPerMeter", c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class GUID(Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


IID_IImageList = GUID(0x46EB5926, 0x582E, 0x4017, (ctypes.c_ubyte * 8)(0x9F, 0xDF, 0xE8, 0x99, 0x8D, 0xAA, 0x09, 0x50))

_shell32.SHGetFileInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, POINTER(SHFILEINFOW), c_uint, c_uint]
_shell32.SHGetFileInfoW.restype = c_size_t
_shell32.SHGetImageList.argtypes = [c_int, POINTER(GUID), POINTER(c_void_p)]
_shell32.SHGetImageList.restype = ctypes.HRESULT
_shell32.ExtractIconExW.argtypes = [wintypes.LPCWSTR, c_int, POINTER(wintypes.HICON), POINTER(wintypes.HICON), c_uint]
_shell32.ExtractIconExW.restype = c_uint
_user32.GetIconInfo.argtypes = [wintypes.HICON, POINTER(ICONINFO)]
_user32.GetIconInfo.restype = wintypes.BOOL
_user32.DestroyIcon.argtypes = [wintypes.HICON]
_user32.DestroyIcon.restype = wintypes.BOOL
_gdi32.GetObjectW.argtypes = [wintypes.HANDLE, c_int, c_void_p]
_gdi32.GetObjectW.restype = c_int
_gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, c_uint, c_uint, c_void_p, POINTER(BITMAPINFOHEADER), c_uint]
_gdi32.GetDIBits.restype = c_int
_gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
_gdi32.DeleteObject.restype = wintypes.BOOL


def _hicon_to_pil_rgba(hicon: int) -> Optional[Image.Image]:
    if not hicon:
        return None
    from PIL import Image

    ii = ICONINFO()
    if not _user32.GetIconInfo(wintypes.HICON(hicon), byref(ii)):
        return None
    try:
        if not ii.hbmColor:
            return None
        bmp = BITMAP()
        if not _gdi32.GetObjectW(ii.hbmColor, ctypes.sizeof(BITMAP), byref(bmp)):
            return None
        w, h = int(bmp.bmWidth), int(bmp.bmHeight)
        if w <= 0 or h <= 0:
            return None

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0

        buf = ctypes.create_string_buffer(w * h * 4)
        hdc = win32gui.GetDC(0)
        try:
            lines = _gdi32.GetDIBits(hdc, ii.hbmColor, 0, h, buf, byref(bmi), 0)
            if lines <= 0:
                return None
            img = Image.frombuffer("RGBA", (w, h), buf.raw, "raw", "BGRA", 0, 1).copy()

            extrema_a = img.getchannel("A").getextrema()
            if extrema_a == (0, 0) and ii.hbmMask:
                mask_buf = ctypes.create_string_buffer(w * h * 4)
                if _gdi32.GetDIBits(hdc, ii.hbmMask, 0, h, mask_buf, byref(bmi), 0) > 0:
                    mask_im = Image.frombuffer("RGBA", (w, h), mask_buf.raw, "raw", "BGRA", 0, 1)
                    alpha = mask_im.getchannel("R").point(lambda p: 0 if p > 127 else 255)
                    img.putalpha(alpha)
            return img
        finally:
            win32gui.ReleaseDC(0, hdc)
    finally:
        if ii.hbmColor:
            _gdi32.DeleteObject(ii.hbmColor)
        if ii.hbmMask:
            _gdi32.DeleteObject(ii.hbmMask)


def _extract_jumbo_hicon_via_imagelist(target_path: str, size_tier: int = SHIL_JUMBO) -> Optional[Image.Image]:
    sfi = SHFILEINFOW()
    res = _shell32.SHGetFileInfoW(target_path, 0, byref(sfi), ctypes.sizeof(SHFILEINFOW), SHGFI_SYSICONINDEX)
    if not res:
        return None

    himl_ptr = c_void_p()
    hr = _shell32.SHGetImageList(size_tier, byref(IID_IImageList), byref(himl_ptr))
    if hr != 0 or not himl_ptr.value:
        return None

    vtable_ptr = ctypes.cast(himl_ptr, POINTER(POINTER(c_void_p))).contents
    GetIconProto = ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, c_int, c_uint, POINTER(wintypes.HICON))
    ReleaseProto = ctypes.WINFUNCTYPE(wintypes.ULONG, c_void_p)
    get_icon_fn = GetIconProto(vtable_ptr[10])
    release_fn = ReleaseProto(vtable_ptr[2])

    hicon = wintypes.HICON()
    try:
        hr_icon = get_icon_fn(himl_ptr, sfi.iIcon, ILD_TRANSPARENT, byref(hicon))
        if hr_icon != 0 or not hicon.value:
            return None
        try:
            return _hicon_to_pil_rgba(hicon.value)
        finally:
            _user32.DestroyIcon(hicon)
    finally:
        release_fn(himl_ptr)


def extract_high_res_icon(path: str, target_exe: str = "", icon_location: str = "") -> Optional[Image.Image]:
    """Extract highest-clarity 256x256 RGBA icon (with native MSIX unplated PNG fast-path!)."""
    from PIL import Image

    # 0. Native MSIX / AppX unplated PNG fast-path (eliminates Windows 10 blue tile on Kazumi / Store apps!)
    if path and path.lower().endswith(".lnk") and os.path.exists(path):
        msix_exe, msix_logo = resolve_msix_package_from_lnk(path)
        if msix_logo and os.path.exists(msix_logo):
            try:
                im = Image.open(msix_logo).convert("RGBA")
                if im.getchannel("A").getbbox() is not None:
                    return im
            except Exception:
                pass
        if not target_exe and msix_exe:
            target_exe = msix_exe

    # 1. Explicit custom icon location from .lnk / .url if valid
    if icon_location and icon_location != ",0":
        parts = icon_location.rsplit(",", 1)
        ico_file = parts[0].strip().strip('"')
        ico_idx = 0
        if len(parts) == 2 and not os.path.exists(icon_location):
            try:
                ico_idx = int(parts[1].strip())
            except ValueError:
                ico_idx = 0
        else:
            ico_file = icon_location.strip().strip('"')

        if ico_file and os.path.exists(ico_file):
            if ico_file.lower().endswith((".ico", ".png")) and ico_idx == 0:
                try:
                    im = Image.open(ico_file)
                    if getattr(im, "format", "") == "ICO" and hasattr(im, "ico"):
                        sizes = sorted(im.ico.sizes(), key=lambda s: s[0] * s[1], reverse=True)
                        if sizes:
                            im = im.ico.getimage(sizes[0])
                    rgba = im.convert("RGBA")
                    if rgba.width >= 48 and rgba.getchannel("A").getbbox() is not None:
                        return rgba
                except Exception:
                    pass
            h_large = wintypes.HICON()
            if _shell32.ExtractIconExW(ico_file, ico_idx, byref(h_large), None, 1) > 0 and h_large.value:
                try:
                    im = _hicon_to_pil_rgba(h_large.value)
                    if im and im.width >= 64:
                        return im
                finally:
                    _user32.DestroyIcon(h_large)

    # 2. Prefer resolved target_exe first (avoids `.lnk` shortcut overlay arrows or tile plates!), then original path
    ordered_candidates = []
    if target_exe and os.path.exists(target_exe):
        ordered_candidates.append(target_exe)
    if path and os.path.exists(path) and path not in ordered_candidates:
        ordered_candidates.append(path)

    for candidate in ordered_candidates:
        for tier in (SHIL_JUMBO, SHIL_EXTRALARGE):
            try:
                im = _extract_jumbo_hicon_via_imagelist(candidate, tier)
                if im and im.getchannel("A").getbbox() is not None:
                    return im
            except Exception:
                pass

    return None


# ---------------------------------------------------------------------------
# System Quick Actions, Recycle Bin State & Auto-Start Registry
# ---------------------------------------------------------------------------
class SHQUERYRBINFO(Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("i64Size", c_int64),
        ("i64NumItems", c_int64),
    ]


_shell32.SHQueryRecycleBinW.argtypes = [wintypes.LPCWSTR, POINTER(SHQUERYRBINFO)]
_shell32.SHQueryRecycleBinW.restype = ctypes.HRESULT


def is_recycle_bin_full() -> bool:
    try:
        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
        if _shell32.SHQueryRecycleBinW(None, byref(info)) == 0:
            return info.i64NumItems > 0
    except Exception:
        pass
    return False


def _tap_winkey_chord(extra_vk: Optional[int] = None) -> None:
    win32api.keybd_event(VK_LWIN, 0, 0, 0)
    if extra_vk is not None:
        win32api.keybd_event(extra_vk, 0, 0, 0)
        win32api.keybd_event(extra_vk, 0, KEYEVENTF_KEYUP, 0)
    win32api.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)


def execute_system_action(sys_id: str) -> Tuple[bool, str]:
    if sys_id == "win":
        _tap_winkey_chord(None)
        return True, ""
    if sys_id == "folder":
        return launch_path_safely(_get_system_explorer_exe(), arguments="::{20D04FE0-3AEA-1069-A2D8-08002B30309D}")
    if sys_id == "trash":
        return launch_path_safely(_get_system_explorer_exe(), arguments="::{645FF040-5081-101B-9F08-00AA002F954E}")
    if sys_id == "mission":
        _tap_winkey_chord(VK_TAB)
        return True, ""
    if sys_id == "search":
        _tap_winkey_chord(VK_S)
        return True, ""
    if sys_id == "win_settings":
        return launch_path_safely("ms-settings:")
    return False, f"未知系统快捷项: {sys_id}"


def build_autostart_target_and_args() -> Tuple[str, str]:
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return str(exe), "--autostart"
    py_exe = Path(sys.executable).resolve()
    pyw = py_exe.with_name("pythonw.exe")
    runner = pyw if pyw.exists() else py_exe
    main_script = (Path(__file__).resolve().parent.parent / "main.py").resolve()
    return str(runner), f'"{main_script}" --autostart'


def build_autostart_command() -> str:
    exe, args = build_autostart_target_and_args()
    return f'"{exe}" {args}'


def _delete_legacy_run_autostart() -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTORUN_REGISTRY_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, AUTORUN_VALUE_NAME)
    except Exception:
        pass


def _write_autostart_stamp(cmd_val: str) -> None:
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, APP_STATE_REGISTRY_KEY) as key:
            if cmd_val:
                winreg.SetValueEx(key, "AutostartTaskCmd", 0, winreg.REG_SZ, cmd_val)
            else:
                try:
                    winreg.DeleteValue(key, "AutostartTaskCmd")
                except FileNotFoundError:
                    pass
    except Exception:
        pass


def _read_autostart_stamp() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APP_STATE_REGISTRY_KEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, "AutostartTaskCmd")
            return str(val or "")
    except Exception:
        return ""


def _set_logon_scheduled_task(enabled: bool) -> Tuple[bool, str]:
    """Register or remove zero-delay non-elevated current-user ONLOGON task (bypasses Explorer 35s Run queue)."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    try:
        svc = win32com.client.Dispatch("Schedule.Service")
        svc.Connect()
        root = svc.GetFolder("\\")
        if not enabled:
            try:
                root.DeleteTask(AUTORUN_TASK_NAME, 0)
            except Exception:
                pass
            return True, ""

        exe_path, args_str = build_autostart_target_and_args()
        work_dir = str(Path(exe_path).parent)
        task_def = svc.NewTask(0)
        task_def.RegistrationInfo.Description = "Instant user-logon startup for LY-Dock"

        principal = task_def.Principal
        user_name = os.environ.get("USERNAME", "").strip()
        user_domain = os.environ.get("USERDOMAIN", "").strip()
        uid = f"{user_domain}\\{user_name}" if (user_domain and user_name) else user_name
        if uid:
            principal.UserId = uid
        principal.LogonType = 3  # TASK_LOGON_INTERACTIVE_TOKEN (no password needed, zero UAC)
        principal.RunLevel = 0   # TASK_RUNLEVEL_LUA (preserves Explorer drag-and-drop onto Dock)

        settings = task_def.Settings
        settings.Enabled = True
        settings.DisallowStartIfOnBatteries = False
        settings.StopIfGoingOnBatteries = False
        settings.ExecutionTimeLimit = "PT0S"
        settings.MultipleInstances = 2  # TASK_INSTANCES_IGNORE_NEW
        settings.Priority = 5           # Normal interactive priority (avoids default Priority=7 I/O throttling)

        trig = task_def.Triggers.Create(9)  # TASK_TRIGGER_LOGON
        if uid:
            trig.UserId = uid
        trig.Delay = "PT0S"
        trig.Enabled = True

        act = task_def.Actions.Create(0)  # TASK_ACTION_EXEC
        act.Path = exe_path
        act.Arguments = args_str
        act.WorkingDirectory = work_dir

        root.RegisterTaskDefinition(AUTORUN_TASK_NAME, task_def, 6, None, None, 3)
        return True, ""
    except Exception as exc:
        return False, str(exc)


def set_autostart_enabled(enabled: bool) -> Tuple[bool, str]:
    if enabled:
        ok_task, _ = _set_logon_scheduled_task(True)
        if ok_task:
            _delete_legacy_run_autostart()
            _write_autostart_stamp(build_autostart_command())
            return True, ""
        # Fallback if Windows Task Scheduler service is disabled on host
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTORUN_REGISTRY_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, AUTORUN_VALUE_NAME, 0, winreg.REG_SZ, build_autostart_command())
            _write_autostart_stamp("")
            return True, ""
        except Exception as exc:
            return False, str(exc)

    _set_logon_scheduled_task(False)
    _delete_legacy_run_autostart()
    _write_autostart_stamp("")
    return True, ""


def is_autostart_registered() -> bool:
    if _read_autostart_stamp():
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTORUN_REGISTRY_KEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, AUTORUN_VALUE_NAME)
            if val:
                return True
    except Exception:
        pass
    try:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        svc = win32com.client.Dispatch("Schedule.Service")
        svc.Connect()
        svc.GetFolder("\\").GetTask(AUTORUN_TASK_NAME)
        return True
    except Exception:
        return False


def heal_autostart_path_if_needed(config_autostart: bool) -> None:
    if not config_autostart:
        return
    expected = build_autostart_command()
    has_legacy_run = False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTORUN_REGISTRY_KEY, 0, winreg.KEY_READ) as key:
            cur_run, _ = winreg.QueryValueEx(key, AUTORUN_VALUE_NAME)
            has_legacy_run = bool(cur_run)
    except Exception:
        has_legacy_run = False

    # Fast 0.02ms registry stamp path: zero win32com import when scheduled task is already up-to-date
    if (not has_legacy_run) and (_read_autostart_stamp() == expected):
        return
    set_autostart_enabled(True)
