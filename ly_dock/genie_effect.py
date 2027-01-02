"""macOS Classic Genie & Scale Minimize Effects — Zero-Lag, Zero DLL Injection."""

from __future__ import annotations

import atexit
from collections import OrderedDict
import ctypes
from ctypes import byref, c_float, c_uint, wintypes
import time
from typing import TYPE_CHECKING, List, Optional, Tuple

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QOpenGLFunctions
from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from ly_dock.liquid_glass_gl import (
    GL_BLEND,
    GL_DEPTH_TEST,
    GL_FLOAT,
    GL_ONE,
    GL_ONE_MINUS_SRC_ALPHA,
    GL_TEXTURE0,
    GL_TEXTURE_2D,
    _gl,
    create_gl_texture_2d,
    gl_clear_transparent,
    upload_bgra_to_gl_tex,
)
from ly_dock.win32_native import (
    MONITOR_DEFAULTTOPRIMARY,
    MONITOR_DEFAULTTONEAREST,
    POINT,
    _user32,
    apply_dock_window_styles,
    capture_window_bgra_snapshot,
    get_primary_monitor_physical_rect,
    get_window_extended_frame_rect,
    is_window_cloaked,
    set_dock_click_through,
    set_system_minimize_animation,
    set_window_exclude_from_capture,
    supports_exclude_from_capture,
)

if TYPE_CHECKING:
    from ly_dock.dock_window import DockWindow

GL_TRIANGLES = 0x0004
MESH_GRID_N = 64
GENIE_DURATION_SEC = 0.29
SCALE_DURATION_SEC = 0.23
TEX_RING_SIZE = 3
SNAPSHOT_MAX_WIDTH = 960

EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_SYSTEM_MOVESIZEEND = 0x000B
EVENT_SYSTEM_MINIMIZESTART = 0x0016
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002
OBJID_WINDOW = 0

WINEVENTPROC = ctypes.WINFUNCTYPE(
    None,
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.HWND,
    wintypes.LONG,
    wintypes.LONG,
    wintypes.DWORD,
    wintypes.DWORD,
)

_user32.SetWinEventHook.argtypes = [
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HMODULE,
    WINEVENTPROC,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
]
_user32.SetWinEventHook.restype = wintypes.HANDLE
_user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
_user32.UnhookWinEvent.restype = wintypes.BOOL


GENIE_VERTEX_SHADER = """
#version 120
attribute vec2 a_uv;

uniform vec2 u_screen_size;   // Primary monitor physical size (w, h)
uniform vec4 u_src_rect;      // Source window physical rect (x, y, w, h) relative to primary monitor
uniform vec4 u_dst_rect;      // Target Dock icon physical rect (x, y, w, h) relative to primary monitor
uniform float u_progress;     // 0.0 -> 1.0
uniform int u_mode;           // 0 = Classic Genie S-Funnel, 1 = Fast Proportional Scale

varying vec2 v_uv;
varying float v_pinch;

float sstep(float e0, float e1, float x) {
    float t = clamp((x - e0) / max(0.0001, e1 - e0), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}

void main() {
    v_uv = a_uv;
    float u = a_uv.x;
    float v = a_uv.y;
    float t = clamp(u_progress, 0.0, 1.0);

    float wx = u_src_rect.x;
    float wy = u_src_rect.y;
    float ww = max(8.0, u_src_rect.z);
    float wh = max(8.0, u_src_rect.w);

    // Mode 1: macOS Scale Effect — instant fast-out proportional shrink right from frame 1!
    if (u_mode == 1) {
        float kx = 1.0 - pow(1.0 - t, 2.75);
        float ky = 1.0 - pow(1.0 - t, 3.15);
        float dl = u_dst_rect.x + u_dst_rect.z * 0.12;
        float dr = u_dst_rect.x + u_dst_rect.z * 0.88;
        float dt = u_dst_rect.y + u_dst_rect.w * 0.14;
        float db = u_dst_rect.y + u_dst_rect.w * 0.86;
        vec2 pos = vec2(
            mix(mix(wx, dl, kx), mix(wx + ww, dr, kx), u),
            mix(mix(wy, dt, ky), mix(wy + wh, db, ky), v)
        );
        v_pinch = ky * 0.35;
        vec2 ndc = vec2((pos.x / max(1.0, u_screen_size.x)) * 2.0 - 1.0, 1.0 - (pos.y / max(1.0, u_screen_size.y)) * 2.0);
        gl_Position = vec4(ndc, 0.0, 1.0);
        return;
    }

    float tx_l = u_dst_rect.x + u_dst_rect.z * 0.20;
    float tx_r = u_dst_rect.x + u_dst_rect.z * 0.80;
    float ty_b = u_dst_rect.y + u_dst_rect.w * 0.62;

    if (ty_b <= wy + 24.0) {
        float k = 1.0 - pow(1.0 - t, 2.8);
        float lx = mix(wx, tx_l, k);
        float rx = mix(wx + ww, tx_r, k);
        float ty = mix(wy, u_dst_rect.y + u_dst_rect.w * 0.25, k);
        float by = mix(wy + wh, ty_b, k);
        vec2 pos = vec2(mix(lx, rx, u), mix(ty, by, v));
        v_pinch = k;
        vec2 ndc = vec2((pos.x / max(1.0, u_screen_size.x)) * 2.0 - 1.0, 1.0 - (pos.y / max(1.0, u_screen_size.y)) * 2.0);
        gl_Position = vec4(ndc, 0.0, 1.0);
        return;
    }

    // Mode 0: Zero-Dead-Zone Classic Genie S-Funnel!
    // Fast-out initial pinch & immediate non-zero downward velocity right at t = 0ms (zero perceived pause!)
    float p_funnel = 1.0 - pow(1.0 - clamp(t / 0.25, 0.0, 1.0), 2.2);
    float p_reach  = 1.0 - pow(1.0 - clamp(t / 0.22, 0.0, 1.0), 2.4);
    float p_slide  = clamp(0.40 * t + 0.60 * (t * t), 0.0, 1.0);

    float cur_top_y = mix(wy, ty_b - max(4.0, u_dst_rect.w * 0.12), p_slide);
    float cur_bot_y = max(cur_top_y + 2.0, mix(wy + wh, ty_b, p_reach));
    float Y = mix(cur_top_y, cur_bot_y, v);

    // Stationary screen-space S-curve funnel envelope with immediate top-corner pull
    float top_pull = ww * 0.075 * p_funnel * (1.0 - p_slide * 0.5);
    float s = clamp((Y - wy) / max(1.0, ty_b - wy), 0.0, 1.0);
    float curve_s = sstep(0.02, 0.96, pow(s, 1.15));
    float funnel_l = mix(wx + top_pull, tx_l, curve_s);
    float funnel_r = mix(wx + ww - top_pull, tx_r, curve_s);

    float row_weight = mix(pow(v, 1.15), 1.0, p_funnel);
    float form_blend = clamp(p_funnel * (0.42 + 0.58 * row_weight) / max(0.35, 1.0 - 0.65 * p_funnel), 0.0, 1.0);
    if (t >= 0.25) {
        form_blend = 1.0;
    }

    float row_l = mix(wx, funnel_l, form_blend);
    float row_r = mix(wx + ww, funnel_r, form_blend);
    float X = mix(row_l, row_r, u);

    v_pinch = curve_s * form_blend;

    vec2 ndc = vec2(
        (X / max(1.0, u_screen_size.x)) * 2.0 - 1.0,
        1.0 - (Y / max(1.0, u_screen_size.y)) * 2.0
    );
    gl_Position = vec4(ndc, 0.0, 1.0);
}
"""

GENIE_FRAGMENT_SHADER = """
#version 120
varying vec2 v_uv;
varying float v_pinch;

uniform sampler2D u_tex;
uniform vec2 u_src_size;
uniform float u_progress;

void main() {
    vec3 rgb = texture2D(u_tex, clamp(v_uv, vec2(0.001), vec2(0.999))).bgr;

    vec2 px = v_uv * u_src_size;
    vec2 half_sz = u_src_size * 0.5;
    vec2 q = abs(px - half_sz) - half_sz + vec2(8.0);
    float dist = min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - 8.0;
    float corner_a = 1.0 - smoothstep(-0.8, 0.8, dist);

    float center_glow = (1.0 - abs(v_uv.x - 0.5) * 2.0) * v_pinch * 0.07;
    rgb = clamp(rgb * (1.0 - v_pinch * 0.08) + vec3(center_glow), 0.0, 1.0);

    float tail_fade = 1.0 - smoothstep(0.82, 1.0, u_progress);
    float a = corner_a * tail_fade;
    gl_FragColor = vec4(rgb * a, a);
}
"""


class _ActiveAnimJob:
    __slots__ = ("tex_id", "src_rect", "dst_rect", "start_ts", "duration_sec", "mode_int")

    def __init__(
        self,
        tex_id: int,
        src_rect: Tuple[int, int, int, int],
        dst_rect: Tuple[int, int, int, int],
        start_ts: float,
        duration_sec: float,
        mode_int: int,
    ) -> None:
        self.tex_id = tex_id
        self.src_rect = src_rect
        self.dst_rect = dst_rect
        self.start_ts = start_ts
        self.duration_sec = duration_sec
        self.mode_int = mode_int


def _build_grid_vertices(n: int = MESH_GRID_N) -> Tuple[bytes, int]:
    verts: List[float] = []
    inv = 1.0 / float(n)
    for iy in range(n):
        v0 = iy * inv
        v1 = (iy + 1) * inv
        for ix in range(n):
            u0 = ix * inv
            u1 = (ix + 1) * inv
            verts.extend((
                u0, v0,  u1, v0,  u0, v1,
                u1, v0,  u1, v1,  u0, v1,
            ))
    arr = (c_float * len(verts))(*verts)
    return bytes(arr), n * n * 6


class GenieOverlayWindow(QOpenGLWidget):
    """Full-primary-screen 100% click-through OpenGL canvas for macOS Genie & Scale minimize."""

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowTitle("LY-Dock-GenieOverlay")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.Tool
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._program: Optional[QOpenGLShaderProgram] = None
        self._vbo: Optional[QOpenGLBuffer] = None
        self._glf: Optional[QOpenGLFunctions] = None
        self._vert_count: int = 0
        self._ulocs: dict[str, int] = {}
        self._tex_ring: List[int] = []
        self._tex_dims: dict[int, Tuple[int, int]] = {}
        self._ring_cursor: int = 0
        self._gl_ready: bool = False
        self._gl_failed: bool = False
        self._affinity_bound_hwnd: int = 0

        self._jobs: List[_ActiveAnimJob] = []

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(16)
        self._tick_timer.timeout.connect(self._on_tick)

        self.sync_to_primary_screen()

    def sync_to_primary_screen(self) -> None:
        sc = QGuiApplication.primaryScreen()
        if sc is not None:
            g: QRect = sc.geometry()
            if self.geometry() != g:
                self.setGeometry(g)

    def _apply_native_overlay_styles(self) -> None:
        hwnd = int(self.winId())
        if not hwnd:
            return
        apply_dock_window_styles(hwnd)
        set_dock_click_through(hwnd, True)
        if hwnd != self._affinity_bound_hwnd:
            if supports_exclude_from_capture():
                set_window_exclude_from_capture(hwnd, True)
            self._affinity_bound_hwnd = hwnd

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_native_overlay_styles()

    def initializeGL(self) -> None:
        if self._gl_ready or self._gl_failed:
            return
        try:
            glf = QOpenGLFunctions()
            glf.initializeOpenGLFunctions()
            self._glf = glf

            prog = QOpenGLShaderProgram()
            if not prog.addShaderFromSourceCode(QOpenGLShader.Vertex, GENIE_VERTEX_SHADER):
                self._gl_failed = True
                return
            if not prog.addShaderFromSourceCode(QOpenGLShader.Fragment, GENIE_FRAGMENT_SHADER):
                self._gl_failed = True
                return
            if not prog.link():
                self._gl_failed = True
                return
            self._program = prog
            for u in ("u_screen_size", "u_src_rect", "u_dst_rect", "u_progress", "u_mode", "u_tex", "u_src_size"):
                self._ulocs[u] = prog.uniformLocation(u)

            raw_verts, vcount = _build_grid_vertices(MESH_GRID_N)
            vbo = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
            if not vbo.create():
                self._gl_failed = True
                return
            vbo.bind()
            vbo.allocate(raw_verts, len(raw_verts))
            vbo.release()
            self._vbo = vbo
            self._vert_count = vcount

            # Pre-allocate reusable texture ring so Frame 0 never calls glGenTextures/glDeleteTextures
            self._tex_ring = [tid for _ in range(TEX_RING_SIZE) if (tid := create_gl_texture_2d())]
            self._tex_dims = {tid: (0, 0) for tid in self._tex_ring}
            self._gl_ready = bool(self._tex_ring)
        except Exception:
            self._gl_failed = True

    def play_minimize(
        self,
        raw_bgra: bytes,
        tex_w: int,
        tex_h: int,
        src_phys_rect: Tuple[int, int, int, int],
        dst_phys_rect: Tuple[int, int, int, int],
        mode: str = "genie",
    ) -> None:
        self.sync_to_primary_screen()
        if not self.isVisible():
            self.show()
        self._apply_native_overlay_styles()

        self.makeCurrent()
        if not self._gl_ready and not self._gl_failed:
            self.initializeGL()
        if not self._gl_ready or not self._tex_ring:
            self.doneCurrent()
            return

        tid = self._tex_ring[self._ring_cursor % len(self._tex_ring)]
        self._ring_cursor += 1
        self._jobs = [j for j in self._jobs if j.tex_id != tid]
        old_w, old_h = self._tex_dims.get(tid, (0, 0))
        self._tex_dims[tid] = upload_bgra_to_gl_tex(tid, old_w, old_h, raw_bgra, int(tex_w), int(tex_h))
        self.doneCurrent()

        is_scale = (mode == "scale")
        dur = SCALE_DURATION_SEC if is_scale else GENIE_DURATION_SEC
        # Start clock AFTER texture upload finishes so Frame 1 renders immediately with zero lag!
        self._jobs.append(_ActiveAnimJob(tid, src_phys_rect, dst_phys_rect, time.perf_counter(), dur, 1 if is_scale else 0))
        if not self._tick_timer.isActive():
            self._tick_timer.start()
        self.repaint()

    def _on_tick(self) -> None:
        if not self._jobs:
            self._tick_timer.stop()
            self.update()
            return
        self.update()

    def paintGL(self) -> None:
        dpr = float(self.devicePixelRatioF() or 1.0)
        phys_w = max(1, int(round(self.width() * dpr)))
        phys_h = max(1, int(round(self.height() * dpr)))

        gl_clear_transparent(phys_w, phys_h)
        if not self._gl_ready or self._program is None or self._vbo is None or self._glf is None:
            return

        if not self._jobs:
            if self._tick_timer.isActive():
                self._tick_timer.stop()
            return

        now = time.perf_counter()
        alive: List[_ActiveAnimJob] = []

        _gl.glDisable(GL_DEPTH_TEST)
        _gl.glEnable(GL_BLEND)
        _gl.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)

        prog = self._program
        prog.bind()
        self._vbo.bind()
        uv_loc = prog.attributeLocation("a_uv")
        prog.enableAttributeArray(uv_loc)
        prog.setAttributeBuffer(uv_loc, GL_FLOAT, 0, 2, 0)

        ul = self._ulocs
        prog.setUniformValue(ul["u_screen_size"], float(phys_w), float(phys_h))
        prog.setUniformValue1i(ul["u_tex"], 0)

        for job in self._jobs:
            prog_t = (now - job.start_ts) / max(0.08, job.duration_sec)
            if prog_t >= 1.0:
                continue
            alive.append(job)

            p_clamped = max(0.0, min(1.0, prog_t))
            sx, sy, sw, sh = job.src_rect
            dx, dy, dw, dh = job.dst_rect

            self._glf.glActiveTexture(GL_TEXTURE0)
            _gl.glBindTexture(GL_TEXTURE_2D, job.tex_id)
            prog.setUniformValue(ul["u_src_rect"], float(sx), float(sy), float(sw), float(sh))
            prog.setUniformValue(ul["u_dst_rect"], float(dx), float(dy), float(dw), float(dh))
            prog.setUniformValue(ul["u_src_size"], float(sw), float(sh))
            prog.setUniformValue1f(ul["u_progress"], float(p_clamped))
            prog.setUniformValue1i(ul["u_mode"], int(job.mode_int))
            _gl.glDrawArrays(GL_TRIANGLES, 0, self._vert_count)

        _gl.glBindTexture(GL_TEXTURE_2D, 0)
        prog.disableAttributeArray(uv_loc)
        self._vbo.release()
        prog.release()

        self._jobs = alive
        if not self._jobs:
            self._tick_timer.stop()
            QTimer.singleShot(0, self.update)

    def shutdown(self) -> None:
        self._tick_timer.stop()
        self._jobs.clear()
        try:
            self.makeCurrent()
            for tid in self._tex_ring:
                if tid:
                    t = c_uint(tid)
                    _gl.glDeleteTextures(1, byref(t))
            self._tex_ring.clear()
            self._tex_dims.clear()
            if self._vbo is not None:
                self._vbo.destroy()
                self._vbo = None
            self._program = None
            self.doneCurrent()
        except Exception:
            pass
        self.close()


class MacOSGenieHook:
    """Coordinates WinEventHook, low-overhead foreground window cache, and Genie/Scale overlay."""

    name = "macos_minimize_anim"

    def __init__(self, dock: "DockWindow") -> None:
        self.dock = dock
        self.enabled: bool = False
        self.mode: str = "genie"  # "genie" | "scale" | "off"
        self._overlay: Optional[GenieOverlayWindow] = None
        self._hook_fg: int = 0
        self._hook_min: int = 0
        self._proc_ref: Optional[WINEVENTPROC] = None
        self._saved_win_min_anim: Optional[bool] = None

        self._cache: "OrderedDict[int, Tuple[bytes, int, int, Tuple[int, int, int, int], float]]" = OrderedDict()

        self._snap_timer = QTimer(dock)
        self._snap_timer.setSingleShot(True)
        self._snap_timer.timeout.connect(self._snapshot_active_foreground_if_dock_matched)

        self._refresh_timer = QTimer(dock)
        self._refresh_timer.setInterval(900)
        self._refresh_timer.timeout.connect(self._on_periodic_refresh_tick)

        atexit.register(self._restore_windows_anim_on_exit)

    def set_mode(self, mode: str) -> None:
        m = mode if mode in ("genie", "scale", "off") else "off"
        self.mode = m
        self.set_enabled(m != "off")

    def set_enabled(self, want_enabled: bool) -> None:
        want = bool(want_enabled)
        if want == self.enabled:
            return
        if want:
            self._start_hooks()
        else:
            self._stop_hooks()

    def _start_hooks(self) -> None:
        if self.enabled:
            return
        self.enabled = True

        prev = set_system_minimize_animation(False)
        if self._saved_win_min_anim is None and prev is not None:
            self._saved_win_min_anim = prev

        if self._overlay is None:
            self._overlay = GenieOverlayWindow()
            self._overlay.show()
            # Force initial GL shader link & texture pool warm-up at startup so first minimize has 0ms compile lag!
            self._overlay.grabFramebuffer()
            self.dock.register_companion_hwnd(int(self._overlay.winId()), True)

        if self._proc_ref is None:
            self._proc_ref = WINEVENTPROC(self._on_win_event)

        flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
        self._hook_fg = int(
            _user32.SetWinEventHook(
                EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None, self._proc_ref, 0, 0, flags
            )
            or 0
        )
        self._hook_min = int(
            _user32.SetWinEventHook(
                EVENT_SYSTEM_MOVESIZEEND, EVENT_SYSTEM_MINIMIZESTART, None, self._proc_ref, 0, 0, flags
            )
            or 0
        )
        self._refresh_timer.start()
        self._snap_timer.start(16)

    def _stop_hooks(self) -> None:
        if not self.enabled:
            return
        self.enabled = False
        self._snap_timer.stop()
        self._refresh_timer.stop()
        self._cache.clear()

        for attr in ("_hook_fg", "_hook_min"):
            h = getattr(self, attr, 0)
            if h:
                try:
                    _user32.UnhookWinEvent(wintypes.HANDLE(h))
                except Exception:
                    pass
                setattr(self, attr, 0)

        self._restore_windows_anim_on_exit()

    def _restore_windows_anim_on_exit(self) -> None:
        if self._saved_win_min_anim is not None:
            try:
                set_system_minimize_animation(self._saved_win_min_anim)
            except Exception:
                pass
            self._saved_win_min_anim = None

    def _is_primary_monitor_hwnd(self, hwnd: int) -> bool:
        hmon_p = _user32.MonitorFromPoint(POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
        hmon_w = _user32.MonitorFromWindow(wintypes.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
        return bool(hmon_p and hmon_w == hmon_p)

    def _on_periodic_refresh_tick(self) -> None:
        """Smart low-CPU cache refresh: fast-refresh when cursor nears titlebar/taskbar, lazy 4s refresh otherwise."""
        if not self.enabled:
            return
        fg = int(_user32.GetForegroundWindow() or 0)
        if not fg:
            return
        now = time.perf_counter()
        existing = self._cache.get(fg)
        if existing is not None:
            age = now - existing[4]
            if age < 3.8:
                # Only re-snap sooner if cursor is near top titlebar [-] button or bottom taskbar!
                pt = POINT()
                if ctypes.windll.user32.GetCursorPos(byref(pt)):
                    ml, mt, mr, mb = get_primary_monitor_physical_rect()
                    bounds = get_window_extended_frame_rect(fg)
                    win_top = bounds[1] if bounds is not None else mt
                    near_minimize_zone = (pt.y <= win_top + 88) or (pt.y >= mb - 88)
                    if not near_minimize_zone or age < 0.45:
                        return
                else:
                    return
        self._snapshot_active_foreground_if_dock_matched()

    def _snapshot_active_foreground_if_dock_matched(self) -> None:
        if not self.enabled:
            return
        fg = int(_user32.GetForegroundWindow() or 0)
        if not fg or _user32.IsIconic(wintypes.HWND(fg)) or is_window_cloaked(fg):
            return
        if not self._is_primary_monitor_hwnd(fg):
            return
        if self.dock.find_matching_slot_for_hwnd(fg) is None:
            return

        snap = capture_window_bgra_snapshot(fg, prefer_screen_blt=True, max_width=SNAPSHOT_MAX_WIDTH)
        if snap is not None:
            raw_bgra, tw, th, rel_rect = snap
            self._cache[fg] = (raw_bgra, tw, th, rel_rect, time.perf_counter())
            self._cache.move_to_end(fg)
            while len(self._cache) > 2:
                self._cache.popitem(last=False)

    def _on_win_event(
        self,
        _hhook: int,
        event: int,
        hwnd: int,
        id_object: int,
        id_child: int,
        _thread: int,
        _ms: int,
    ) -> None:
        if not self.enabled or self.mode == "off" or not hwnd or id_object != OBJID_WINDOW or id_child != 0:
            return
        hwnd_int = int(hwnd)

        if event == EVENT_SYSTEM_FOREGROUND:
            # 15ms fast pre-warm: already cached before Mouse-Up when clicking [-] on an unfocused window!
            self._snap_timer.start(15)
            return

        if event == EVENT_SYSTEM_MOVESIZEEND:
            self._snap_timer.start(30)
            return

        if event == EVENT_SYSTEM_MINIMIZESTART:
            if not self._is_primary_monitor_hwnd(hwnd_int):
                return
            match = self.dock.find_matching_slot_for_hwnd(hwnd_int)
            if match is None:
                self.dock.on_non_dock_window_minimizing(hwnd_int)
                return
            slot_key, dst_phys_rect = match
            if self.dock.should_suppress_minimize_effect(hwnd_int, slot_key=slot_key):
                self._cache.pop(hwnd_int, None)
                return

            cached = self._cache.pop(hwnd_int, None)
            if cached is not None:
                raw_bgra, tw, th, src_phys_rect, _ = cached
            else:
                # Avoid slow 100ms PrintWindow stall: grab 1ms screen StretchBlt if still visible on screen!
                still_vis = not bool(_user32.IsIconic(wintypes.HWND(hwnd_int)))
                snap = capture_window_bgra_snapshot(hwnd_int, prefer_screen_blt=still_vis, max_width=SNAPSHOT_MAX_WIDTH)
                if snap is None:
                    return
                raw_bgra, tw, th, src_phys_rect = snap

            cur_mode = "scale" if self.mode == "scale" else "genie"
            dur = SCALE_DURATION_SEC if cur_mode == "scale" else GENIE_DURATION_SEC
            if self._overlay is not None:
                self._overlay.play_minimize(raw_bgra, tw, th, src_phys_rect, dst_phys_rect, mode=cur_mode)
            self.dock.on_genie_minimize_started(
                slot_key,
                duration_sec=dur,
                minimizing_hwnd=hwnd_int,
                _already_checked_coverage=True,
            )

    def sync_screen_geometry(self) -> None:
        if self._overlay is not None:
            self._overlay.sync_to_primary_screen()

    def shutdown(self) -> None:
        self._stop_hooks()
        if self._overlay is not None:
            try:
                self.dock.register_companion_hwnd(int(self._overlay.winId()), False)
            except Exception:
                pass
            self._overlay.shutdown()
            self._overlay = None
