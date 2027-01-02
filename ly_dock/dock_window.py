"""Primary-Monitor macOS Liquid Glass Dock Window (`QOpenGLWidget`)."""

from __future__ import annotations

import ctypes
import math
import os
import threading
import time
from typing import Dict, List, Optional, Set, Tuple

import win32con
import win32gui

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QGuiApplication,
    QLinearGradient,
    QMouseEvent,
    QOpenGLContext,
    QPainter,
    QPen,
    QRadialGradient,
    QRegion,
    QScreen,
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from ly_dock.config import ConfigManager, DockConfig, DockItemConfig
from ly_dock.genie_effect import GENIE_DURATION_SEC, MacOSGenieHook
from ly_dock.icon_engine import SYSTEM_ITEM_LABELS, IconCacheService
from ly_dock.liquid_glass_gl import LiquidGlassGLRenderer, gl_clear_transparent
from ly_dock.web_icon_gen import (
    KNOWN_BROWSER_EXES,
    extract_browser_page_title,
    is_neutral_or_other_known_site_title,
    score_page_title_against_web_item,
)
from ly_dock.win32_native import (
    _EXCLUDED_WINDOW_CLASSES,
    GWL_EXSTYLE,
    WS_EX_TOOLWINDOW,
    DesktopBackdropCapturer,
    ProcessSnapshot,
    _GetWindowLongPtrW,
    _user32,
    apply_dock_window_styles,
    check_primary_screen_coverage,
    execute_system_action,
    is_foreground_window_covering_primary,
    is_passive_overlay_exstyle,
    is_recycle_bin_full,
    launch_path_safely,
    launch_web_url,
    resolve_effective_window_exe,
    resolve_item_exe_criteria,
    resolve_shortcut_or_file,
    set_dock_click_through,
    set_window_exclude_from_capture,
    supports_exclude_from_capture,
    try_activate_running_window,
)

SCREEN_EDGE_MARGIN = 16
CAPSULE_SHADOW_PAD = 14
HEADROOM_EXTRA = 106          # Generous headroom for high airy 82%..140% bounce + tooltip pill
LAUNCH_COOLDOWN_SEC = 0.50
SLIDE_SHOW_SEC = 0.105        # Brisk 105ms fast-out upward Dock reveal on minimize!
SLIDE_HIDE_SEC = 0.155        # Smooth 155ms downward Dock sink
MINIMIZE_SETTLE_SEC = 0.11    # Fallback settle when Windows native minimize animation is active

_ole32 = ctypes.WinDLL("ole32")
_ole32.CoInitialize.argtypes = [ctypes.c_void_p]
_ole32.CoInitialize.restype = ctypes.HRESULT
_ole32.CoUninitialize.argtypes = []
_ole32.CoUninitialize.restype = None


class _RenderSlot:
    """Transient per-icon layout & spring animation state."""

    __slots__ = (
        "key",
        "title",
        "is_system",
        "sys_id",
        "app_item",
        "running",
        "scale",
        "target_x",
        "visual_x",
        "drag_lift_y",
        "slot_rect",
        "icon_draw_rect",
        "dot_center",
    )

    def __init__(
        self,
        key: str,
        title: str,
        is_system: bool,
        sys_id: str = "",
        app_item: Optional[DockItemConfig] = None,
    ) -> None:
        self.key = key
        self.title = title
        self.is_system = is_system
        self.sys_id = sys_id
        self.app_item = app_item
        self.running: bool = False
        self.scale: float = 1.0
        self.target_x: float = 0.0
        self.visual_x: Optional[float] = None
        self.drag_lift_y: float = 0.0
        self.slot_rect: QRectF = QRectF()
        self.icon_draw_rect: QRectF = QRectF()
        self.dot_center: QPointF = QPointF()


def compute_rest_capsule_width(
    n_left: int,
    n_right: int,
    icon_size: float,
    spacing: float,
) -> float:
    pad_x = max(10.0, round(icon_size * 0.24))
    divider_zone = (spacing * 1.3 + 2.0) if (n_left > 0 and n_right > 0) else 0.0
    eff_right = n_right if n_right > 0 else 1
    if n_left > 0 and n_right == 0:
        divider_zone = spacing * 1.3 + 2.0

    left_w = n_left * icon_size + max(0, n_left - 1) * spacing
    right_w = eff_right * icon_size + max(0, eff_right - 1) * spacing
    return 2.0 * pad_x + left_w + divider_zone + right_w


class DockWindow(QOpenGLWidget):
    """Main floating Liquid Glass Dock strictly anchored to the Primary Monitor."""

    request_open_settings = Signal()
    items_changed = Signal()
    capacity_rejected = Signal(str)
    _async_launch_done = Signal(bool, str, bool)

    def __init__(self, cfg_mgr: ConfigManager, icons: IconCacheService) -> None:
        super().__init__(None)
        self.cfg_mgr = cfg_mgr
        self.icons = icons
        self.gl_renderer = LiquidGlassGLRenderer()
        self.capturer = DesktopBackdropCapturer()

        self.setWindowTitle("LY-Dock")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.Tool
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)

        self._slots: List[_RenderSlot] = []
        self._left_count: int = 0
        self._right_count: int = 0
        self._trash_full: bool = False
        self._running_keys: Set[str] = set()

        # Layout & hover states
        self._primary_geom: QRect = QRect(0, 0, 1920, 1080)
        self._dpr: float = 1.0
        self._eff_base_size: float = 50.0
        self._capsule_rect: QRectF = QRectF()
        self._divider_x: Optional[float] = None
        self._hover_local_x: Optional[float] = None
        self._hover_local_y: Optional[float] = None
        self._mouse_norm: Tuple[float, float] = (0.0, 0.0)

        # Single-click vs live spring drag-to-reorder states
        self._press_pos: Optional[QPointF] = None
        self._press_slot_idx: int = -1
        self._is_dragging_reorder: bool = False
        self._drag_right_origin_idx: int = -1
        self._drag_right_insert_idx: int = -1
        self._drag_cursor_x: float = 0.0
        self._drag_grab_offset_x: float = 0.0

        # Bounce, catch-cushion, cooldown, toast, web-window affinity & fullscreen states
        self._bounces: Dict[str, float] = {}
        self._catch_pulses: Dict[str, float] = {}
        self._last_launch_ts: Dict[str, float] = {}
        self._browser_hwnd_web_slot: Dict[int, str] = {}
        self._minimized_web_hwnds: Dict[str, int] = {}
        self._recent_web_launch: Optional[Tuple[str, float]] = None
        self._toast_text: str = ""
        self._toast_until: float = 0.0
        self._external_drag_active: bool = False

        self._hidden_by_coverage: bool = False
        self._peeking_over_maximized: bool = False
        self._visibility_t: float = 1.0
        self._target_visibility_t: float = 1.0
        self._vis_anim_last_ts: float = time.perf_counter()
        self._pending_hide_after_bounce: bool = False
        self._unhide_ready_at: float = 0.0
        self._preview_visible_until: float = 0.0
        self._genie_in_flight_until: float = 0.0
        self._genie_flight_seq: int = 0
        self._minimizing_hwnd_ignores: Dict[int, float] = {}
        self._initial_show_checked: bool = False
        self._post_show_scheduled: bool = False
        self._post_show_completed: bool = False
        self._shutting_down: bool = False
        self._last_proc_scan_ts: float = 0.0
        self._affinity_applied: bool = False
        self._bound_affinity_hwnd: int = 0
        self._bound_affinity_mode: Optional[bool] = None
        self._extra_own_hwnds: Set[int] = set()
        self._last_mask_sig: Tuple[int, ...] = ()
        self._captured_phys_screen_rect: QRect = QRect()

        self._async_launch_done.connect(self._on_async_launch_done)

        # Timers
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        self._capture_timer = QTimer(self)
        self._capture_timer.timeout.connect(self._on_capture_tick)

        # Fast 160ms coverage & edge-peek watchdog (process scan throttled to 1.8s inside)
        self._watchdog_timer = QTimer(self)
        self._watchdog_timer.setInterval(160)
        self._watchdog_timer.timeout.connect(self._on_watchdog_tick)

        self._bind_primary_screen_signals()
        qApp = QGuiApplication.instance()
        if qApp is not None:
            qApp.primaryScreenChanged.connect(lambda _: self._on_screen_changed())

        self.rebuild_slots_from_config()
        self.genie_hook = MacOSGenieHook(self)
        self._sync_timers_with_config()
        self._watchdog_timer.start()

    def _complete_post_show_init(self) -> None:
        """Warm up process dots & full-screen Genie overlay right AFTER Dock Frame 1 is visible."""
        if self._shutting_down or self._post_show_completed:
            return
        self._post_show_completed = True
        self._last_proc_scan_ts = time.perf_counter()
        self._refresh_process_states(force_no_update=False)
        self.genie_hook.set_mode(self.cfg.minimize_anim_mode)

    # ------------------------------------------------------------------
    # Screen & Capacity Management
    # ------------------------------------------------------------------
    def _bind_primary_screen_signals(self) -> None:
        sc: Optional[QScreen] = QGuiApplication.primaryScreen()
        if sc is not None:
            self._primary_geom = sc.geometry()
            self._dpr = float(sc.devicePixelRatio() or 1.0)
            try:
                sc.geometryChanged.connect(lambda _: self._on_screen_changed(), Qt.UniqueConnection)
                sc.logicalDotsPerInchChanged.connect(lambda _: self._on_screen_changed(), Qt.UniqueConnection)
            except Exception:
                pass

    def _on_screen_changed(self) -> None:
        self._bind_primary_screen_signals()
        self.capturer.release()
        self._recompute_window_and_layout(force_mask=True, snap_positions=True)
        if hasattr(self, "genie_hook"):
            self.genie_hook.sync_screen_geometry()
        self.update()

    def register_companion_hwnd(self, hwnd: int, active: bool = True) -> None:
        if active:
            self._extra_own_hwnds.add(int(hwnd))
        else:
            self._extra_own_hwnds.discard(int(hwnd))

    @property
    def cfg(self) -> DockConfig:
        return self.cfg_mgr.config

    @property
    def bounce_duration_sec(self) -> float:
        return max(0.30, float(self.cfg.bounce_duration_ms) / 1000.0)

    def max_allowed_capsule_width(self) -> float:
        return max(240.0, float(self._primary_geom.width() - SCREEN_EDGE_MARGIN))

    def current_rest_capsule_width(self, extra_right_items: int = 0, candidate_base_size: Optional[float] = None) -> float:
        bsize = float(candidate_base_size if candidate_base_size is not None else self.cfg.base_icon_size)
        n_left = len(self.cfg.left_system_items)
        n_right = len(self.cfg.right_items) + extra_right_items
        return compute_rest_capsule_width(n_left, n_right, bsize, float(self.cfg.icon_spacing))

    def can_add_more_items(self, count: int = 1) -> bool:
        return self.current_rest_capsule_width(extra_right_items=count) <= self.max_allowed_capsule_width()

    def capacity_usage_ratio(self) -> Tuple[int, int]:
        return int(round(self.current_rest_capsule_width(0))), int(round(self.max_allowed_capsule_width()))

    def show_toast(self, text: str, duration_sec: float = 2.2) -> None:
        self._toast_text = text
        self._toast_until = time.perf_counter() + duration_sec
        self._ensure_anim_running()
        self.update()

    # ------------------------------------------------------------------
    # Adding Apps & Web Direct Links
    # ------------------------------------------------------------------
    def add_web_shortcut(self, name: str, url: str, icon_png_path: str = "") -> Tuple[bool, str]:
        """Add a direct-launch website shortcut item to the right side of the Dock."""
        if not self.can_add_more_items(1):
            msg = "Dock 栏已伸长至主显示器宽度上限，无法再放入新图标"
            self.show_toast("已达主屏幕宽度上限，放不进去了")
            self.capacity_rejected.emit(msg)
            return False, msg

        norm_url = url.strip()
        for it in self.cfg.right_items:
            if it.item_type == "web" and it.path.strip().rstrip("/").lower() == norm_url.rstrip("/").lower():
                self.show_toast("该网址已在 Dock 栏中")
                return False, "该网址已存在于 Dock 栏中"

        new_item = DockItemConfig(
            name=name.strip() or "网页直达",
            path=norm_url,
            item_type="web",
            custom_icon_path=icon_png_path,
        )
        self.cfg.right_items.append(new_item)
        self.cfg_mgr.save()
        if self.cfg.bounce_enabled:
            self._bounces[f"app:{new_item.id}"] = time.perf_counter()
        self.rebuild_slots_from_config(preserve_visual_x=True)
        self._ensure_anim_running()
        self.items_changed.emit()
        self.show_toast(f"已添加直达网页：{new_item.name}")
        return True, ""

    def add_items_from_paths(self, paths: List[str]) -> Tuple[int, str]:
        added = 0
        skipped_dup = 0
        existing_norms = set()
        for it in self.cfg.right_items:
            for p_cand in (it.path, it.target_exe):
                if p_cand and "://" not in p_cand:
                    existing_norms.add(os.path.normcase(os.path.normpath(p_cand)))

        for raw_p in paths:
            p_str = str(raw_p).strip().strip('"')
            if not p_str or not os.path.exists(p_str):
                continue

            if not self.can_add_more_items(1):
                msg = f"Dock 栏已伸长至主显示器宽度上限，无法继续放入（本次已添加 {added} 个）"
                self.show_toast("已达主屏幕宽度上限，放不进去了")
                self.capacity_rejected.emit(msg)
                if added > 0:
                    self.cfg_mgr.save()
                    self.rebuild_slots_from_config(preserve_visual_x=True)
                    self.items_changed.emit()
                return added, msg

            meta = resolve_shortcut_or_file(p_str)
            norm_p = os.path.normcase(os.path.normpath(meta["path"]))
            norm_t = os.path.normcase(os.path.normpath(meta["target_exe"])) if meta["target_exe"] else ""
            if norm_p in existing_norms or (norm_t and norm_t.endswith(".exe") and norm_t in existing_norms):
                skipped_dup += 1
                continue

            new_item = DockItemConfig(
                name=meta["name"],
                path=meta["path"],
                target_exe=meta["target_exe"],
                working_dir=meta["working_dir"],
                arguments=meta["arguments"],
                item_type="app",
            )
            self.cfg.right_items.append(new_item)
            existing_norms.add(norm_p)
            if norm_t:
                existing_norms.add(norm_t)
            added += 1
            if self.cfg.bounce_enabled:
                self._bounces[f"app:{new_item.id}"] = time.perf_counter()

        if added > 0:
            self.cfg_mgr.save()
            self.rebuild_slots_from_config(preserve_visual_x=True)
            self._refresh_process_states(force_no_update=True)
            self._ensure_anim_running()
            self.items_changed.emit()
            self.show_toast(f"已添加 {added} 个应用")
            return added, f"成功添加 {added} 个应用" + (f"（跳过 {skipped_dup} 个已存在项）" if skipped_dup else "")

        if skipped_dup > 0:
            self.show_toast("该应用已在 Dock 栏中")
            return 0, "所选应用已存在于 Dock 栏中"
        return 0, "未找到可添加的有效文件"

    # ------------------------------------------------------------------
    # Slot Construction & Animated Spring Layout Engine
    # ------------------------------------------------------------------
    def rebuild_slots_from_config(self, preserve_visual_x: bool = False) -> None:
        old_map = {s.key: s for s in self._slots}

        def _init_slot(sl: _RenderSlot) -> _RenderSlot:
            if sl.key in old_map:
                sl.scale = old_map[sl.key].scale
                if preserve_visual_x:
                    sl.visual_x = old_map[sl.key].visual_x
                    sl.drag_lift_y = old_map[sl.key].drag_lift_y
            sl.running = (sl.key in self._running_keys)
            return sl

        left_s = [_init_slot(_RenderSlot(f"sys:{sid}", SYSTEM_ITEM_LABELS.get(sid, sid), True, sys_id=sid)) for sid in self.cfg.left_system_items]
        right_s = [_init_slot(_RenderSlot(f"app:{it.id}", it.name, False, app_item=it)) for it in self.cfg.right_items]
        self._left_count = len(left_s)
        self._right_count = len(right_s)
        self._slots = left_s + right_s

        self._bind_primary_screen_signals()
        self._recompute_window_and_layout(force_mask=True, snap_positions=(not preserve_visual_x))
        self.capturer.invalidate()
        self.update()

    def apply_live_config_update(self, refresh_icons: bool = False, preview_reveal: bool = False) -> None:
        if refresh_icons:
            self.icons.clear_memory_cache()
        if hasattr(self, "genie_hook") and (self._post_show_completed or self.isVisible()):
            self._post_show_completed = True
            self.genie_hook.set_mode(self.cfg.minimize_anim_mode)
        if preview_reveal:
            self._preview_visible_until = max(self._preview_visible_until, time.perf_counter() + 2.2)
            self._on_watchdog_tick()
        self._apply_native_hwnd_modes()
        self._sync_timers_with_config()
        self.rebuild_slots_from_config(preserve_visual_x=False)
        if self.isVisible() and self._visibility_t > 0.02:
            self._on_capture_tick(snap_immediate=True)
        self.update()

    def trigger_preview_bounce(self) -> None:
        """Preview bounce from Settings UI (temporarily reveals Dock if covered by maximized window)."""
        if not self._slots:
            return
        now = time.perf_counter()
        self._preview_visible_until = now + self.bounce_duration_sec + 0.45
        target_sl = self._slots[min(self._left_count, len(self._slots) - 1)]
        self._bounces[target_sl.key] = now
        self._on_watchdog_tick()
        self._ensure_anim_running()

    def _compute_effective_base_size(self) -> float:
        max_w = self.max_allowed_capsule_width()
        target_s = float(self.cfg.base_icon_size)
        if self.current_rest_capsule_width(0, target_s) <= max_w:
            return target_s
        lo, hi = 24.0, target_s
        for _ in range(16):
            mid = 0.5 * (lo + hi)
            if self.current_rest_capsule_width(0, mid) <= max_w:
                lo = mid
            else:
                hi = mid
        return math.floor(lo)

    def _recompute_window_and_layout(self, force_mask: bool = False, snap_positions: bool = False) -> bool:
        """Compute window geometry and spring-animated icon positions.

        Returns True if any slot's `visual_x` or `drag_lift_y` is still gliding toward its target.
        """
        sc_geom = self._primary_geom
        max_cap_w = self.max_allowed_capsule_width()
        eff_s = self._compute_effective_base_size()
        self._eff_base_size = eff_s
        spacing = float(self.cfg.icon_spacing)
        max_mag = float(self.cfg.hover_magnification)

        rest_w = compute_rest_capsule_width(self._left_count, self._right_count, eff_s, spacing)
        max_wave_extra = min(6.0, max(1, len(self._slots))) * eff_s * max(0.0, max_mag - 1.0) * 0.74
        desired_win_w = min(
            int(sc_geom.width()),
            int(math.ceil(min(max_cap_w, rest_w + max_wave_extra) + CAPSULE_SHADOW_PAD * 2 + 24)),
        )
        cap_h = round(eff_s + 15.0)
        max_icon_h = eff_s * max_mag
        max_bounce_h = eff_s * (float(self.cfg.bounce_height_pct) / 100.0)
        desired_win_h = int(math.ceil(cap_h + max(max_icon_h - eff_s, 0.0) + max_bounce_h + HEADROOM_EXTRA))

        ideal_win_x = sc_geom.left() + (sc_geom.width() - desired_win_w) // 2 + int(self.cfg.horizontal_offset)
        win_x = max(sc_geom.left(), min(sc_geom.left() + sc_geom.width() - desired_win_w, ideal_win_x))
        win_y = sc_geom.top() + sc_geom.height() - desired_win_h - int(self.cfg.bottom_offset) + CAPSULE_SHADOW_PAD
        win_y = max(sc_geom.top(), min(sc_geom.top() + sc_geom.height() - cap_h, win_y))

        cur_g = self.geometry()
        if (
            cur_g.x() != win_x
            or cur_g.y() != win_y
            or cur_g.width() != desired_win_w
            or cur_g.height() != desired_win_h
        ):
            self.setGeometry(win_x, win_y, desired_win_w, desired_win_h)
            self.capturer.invalidate()

        pad_x = max(10.0, round(eff_s * 0.24))
        has_left = self._left_count > 0
        divider_zone = (spacing * 1.3 + 2.0) if has_left else 0.0

        left_slots = self._slots[: self._left_count]
        right_slots = self._slots[self._left_count :]

        raw_left_w = sum(eff_s * sl.scale for sl in left_slots) + max(0, len(left_slots) - 1) * spacing
        raw_right_w = (
            sum(eff_s * sl.scale for sl in right_slots) + max(0, len(right_slots) - 1) * spacing
            if right_slots
            else eff_s
        )
        total_raw_cap_w = 2.0 * pad_x + raw_left_w + divider_zone + raw_right_w

        usable_win_cap_w = min(max_cap_w, float(desired_win_w - CAPSULE_SHADOW_PAD * 2))
        horiz_compress = 1.0
        if total_raw_cap_w > usable_win_cap_w and total_raw_cap_w > rest_w + 0.5:
            avail_extra = max(0.0, usable_win_cap_w - rest_w)
            cur_extra = total_raw_cap_w - rest_w
            horiz_compress = avail_extra / cur_extra

        def _slot_w(sl: _RenderSlot) -> float:
            return eff_s * (1.0 + (sl.scale - 1.0) * horiz_compress)

        left_w = sum(_slot_w(sl) for sl in left_slots) + max(0, len(left_slots) - 1) * spacing
        right_w = (
            sum(_slot_w(sl) for sl in right_slots) + max(0, len(right_slots) - 1) * spacing
            if right_slots
            else eff_s
        )
        cap_w = min(usable_win_cap_w, 2.0 * pad_x + left_w + divider_zone + right_w)

        cap_x = (desired_win_w - cap_w) / 2.0
        cap_y = float(desired_win_h - CAPSULE_SHADOW_PAD - cap_h)
        self._capsule_rect = QRectF(cap_x, cap_y, cap_w, float(cap_h))

        icon_baseline_y = self._capsule_rect.bottom() - 7.5
        dot_y = self._capsule_rect.bottom() - 3.6

        cursor_x = cap_x + pad_x
        now = time.perf_counter()
        still_gliding = False

        def _step_slot_row(slots: List[_RenderSlot], run_x: float, adaptive_lerp: bool) -> float:
            nonlocal still_gliding
            for i, sl in enumerate(slots):
                sw = _slot_w(sl)
                sl.target_x = run_x
                if snap_positions or sl.visual_x is None:
                    sl.visual_x = run_x
                else:
                    dx = sl.target_x - sl.visual_x
                    if abs(dx) > 0.25:
                        sl.visual_x += dx * ((0.25 if abs(dx) > 3.5 else 0.48) if adaptive_lerp else 0.42)
                        still_gliding = True
                    else:
                        sl.visual_x = sl.target_x
                if abs(sl.drag_lift_y) > 0.15:
                    sl.drag_lift_y *= 0.72
                    still_gliding = True
                else:
                    sl.drag_lift_y = 0.0
                ih = eff_s * sl.scale
                dy, sx, sy = self._eval_single_hop_bounce(sl.key, now, eff_s)
                dw, dh = ih * sx, ih * sy
                vx = sl.visual_x
                cx = vx + sw * 0.5
                sl.slot_rect = QRectF(vx, icon_baseline_y - ih, sw, ih + 8.0)
                sl.icon_draw_rect = QRectF(cx - dw * 0.5, icon_baseline_y - dh + dy + sl.drag_lift_y, dw, dh)
                sl.dot_center = QPointF(cx, dot_y)
                run_x += sw + (spacing if i < len(slots) - 1 else 0.0)
            return run_x

        cursor_x = _step_slot_row(left_slots, cursor_x, adaptive_lerp=False)

        if divider_zone > 0.0:
            self._divider_x = cursor_x + divider_zone * 0.5
            cursor_x += divider_zone
        else:
            self._divider_x = None

        right_zone_start = cursor_x
        right_zone_end = cap_x + cap_w - pad_x

        if self._is_dragging_reorder and 0 <= self._drag_right_origin_idx < len(right_slots):
            drag_sl = right_slots[self._drag_right_origin_idx]
            drag_sw = _slot_w(drag_sl)
            drag_left_clamped = max(
                right_zone_start,
                min(right_zone_end - drag_sw, self._drag_cursor_x - self._drag_grab_offset_x),
            )
            drag_center_x = drag_left_clamped + drag_sw * 0.5
            others = [s for i, s in enumerate(right_slots) if i != self._drag_right_origin_idx]

            probe_x = right_zone_start
            insert_idx = len(others)
            for k, osl in enumerate(others):
                osw = _slot_w(osl)
                if drag_center_x < probe_x + osw * 0.5:
                    insert_idx = k
                    break
                probe_x += osw + spacing
            self._drag_right_insert_idx = insert_idx

            run_x = right_zone_start
            for k, osl in enumerate(others):
                if k == insert_idx:
                    run_x += drag_sw + spacing
                osw = _slot_w(osl)
                osl.target_x = run_x
                if osl.visual_x is None:
                    osl.visual_x = run_x
                else:
                    dx = osl.target_x - osl.visual_x
                    if abs(dx) > 0.25:
                        osl.visual_x += dx * 0.24
                        still_gliding = True
                    else:
                        osl.visual_x = osl.target_x
                osl.drag_lift_y *= 0.72
                ih = eff_s * osl.scale
                vx = osl.visual_x
                cx = vx + osw * 0.5
                osl.slot_rect = QRectF(vx, icon_baseline_y - ih, osw, ih + 8.0)
                osl.icon_draw_rect = QRectF(cx - ih * 0.5, icon_baseline_y - ih + osl.drag_lift_y, ih, ih)
                osl.dot_center = QPointF(cx, dot_y)
                run_x += osw + spacing

            drag_sl.target_x = drag_left_clamped
            drag_sl.visual_x = drag_left_clamped
            if abs(-9.0 - drag_sl.drag_lift_y) > 0.2:
                drag_sl.drag_lift_y += (-9.0 - drag_sl.drag_lift_y) * 0.34
                still_gliding = True
            else:
                drag_sl.drag_lift_y = -9.0
            ih = eff_s * max(drag_sl.scale, 1.10)
            cx = drag_left_clamped + drag_sw * 0.5
            drag_sl.slot_rect = QRectF(drag_left_clamped, icon_baseline_y - ih, drag_sw, ih + 8.0)
            drag_sl.icon_draw_rect = QRectF(cx - ih * 0.5, icon_baseline_y - ih + drag_sl.drag_lift_y, ih, ih)
            drag_sl.dot_center = QPointF(cx, dot_y)
        else:
            _step_slot_row(right_slots, cursor_x, adaptive_lerp=True)

        self._update_click_through_mask(force=force_mask)
        return still_gliding

    def _eval_single_hop_bounce(self, key: str, now: float, base_size: float) -> Tuple[float, float, float]:
        """Airy, higher, smoother single-hop macOS jelly bounce (`560ms` default, `82%` height with apex hang-time)."""
        t0 = self._bounces.get(key)
        if t0 is None:
            cp_t0 = self._catch_pulses.get(key)
            if cp_t0 is None:
                return 0.0, 1.0, 1.0
            cp_p = (now - cp_t0) / 0.24
            if cp_p >= 1.0:
                self._catch_pulses.pop(key, None)
                return 0.0, 1.0, 1.0
            # Gentle elastic landing cushion when catching an incoming Genie window!
            sink = math.sin(cp_p * math.pi) * (1.0 - cp_p * 0.45)
            return base_size * 0.07 * sink, 1.0 + 0.065 * sink, 1.0 - 0.065 * sink
        dur = self.bounce_duration_sec
        p = (now - t0) / dur
        if p >= 1.0:
            self._bounces.pop(key, None)
            return 0.0, 1.0, 1.0

        jump_amp = base_size * (float(self.cfg.bounce_height_pct) / 100.0)

        if p < 0.11:
            # Gentle elastic pre-press before liftoff
            k = math.sin((p / 0.11) * (math.pi * 0.5))
            return 0.0, 1.0 + 0.075 * k, 1.0 - 0.075 * k
        if p < 0.77:
            # Lush projectile arc with natural gravity hang-time at the peak (`sin^0.82`)
            u = (p - 0.11) / 0.66
            arc = math.sin(u * math.pi) ** 0.82
            dy = -arc * jump_amp
            # Subtle stretch during ascent/descent, round at apex
            stretch = math.sin(u * math.pi * 2.0) * 0.045
            return dy, 1.0 - 0.045 * arc - stretch * 0.4, 1.0 + 0.055 * arc + stretch * 0.4

        # Soft landing jelly cushion & settle
        v = (p - 0.77) / 0.23
        settle = math.sin(v * math.pi) * (1.0 - v)
        return 0.0, 1.0 + 0.05 * settle, 1.0 - 0.05 * settle

    def _update_click_through_mask(self, force: bool = False) -> None:
        """Contiguous slit-free HWND mask:
        - NEVER cuts narrow vertical comb-teeth slits between adjacent magnified icons
          (completely eliminates Windows DWM OpenGL vertical black-line region seams!).
        - Empty headroom outside the active hover/bounce envelope remains 100% click-through!
        """
        cap = self._capsule_rect.toAlignedRect().adjusted(-CAPSULE_SHADOW_PAD, -6, CAPSULE_SHADOW_PAD, CAPSULE_SHADOW_PAD)
        reg = QRegion(cap)
        sig_list = [cap.x(), cap.y(), cap.width(), cap.height()]

        protruding_left = None
        protruding_right = None
        protruding_top = cap.top()

        if self._hover_local_x is not None or self._bounces or self._is_dragging_reorder:
            for sl in self._slots:
                ir = sl.icon_draw_rect.toAlignedRect()
                if ir.top() < cap.top() + 2:
                    protruding_top = min(protruding_top, ir.top() - 10)
                    protruding_left = ir.left() if protruding_left is None else min(protruding_left, ir.left())
                    protruding_right = ir.right() if protruding_right is None else max(protruding_right, ir.right())

        if protruding_left is not None and protruding_right is not None:
            # Quantize to 16px steps to minimize Win32 SetWindowRgn calls while forming ONE solid slit-free block!
            ql = (max(0, protruding_left - 24) // 16) * 16
            qr = min(self.width(), ((protruding_right + 39) // 16) * 16)
            qt = (max(0, protruding_top - 12) // 16) * 16
            envelope = QRect(ql, qt, max(16, qr - ql), max(16, cap.bottom() - qt))
            reg = reg.united(QRegion(envelope))
            sig_list.extend((envelope.x(), envelope.y(), envelope.width(), envelope.height()))

        sig = tuple(sig_list)
        if force or sig != self._last_mask_sig:
            self._last_mask_sig = sig
            self.setMask(reg)

    # ------------------------------------------------------------------
    # Native Win32 Setup & OpenGL Rendering
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_native_hwnd_modes()
        if not self._post_show_scheduled:
            self._post_show_scheduled = True
            QTimer.singleShot(0, self._complete_post_show_init)
        if not self._initial_show_checked:
            self._initial_show_checked = True
            if self.cfg.fullscreen_autohide:
                own = {int(self.winId())} | self._extra_own_hwnds
                covered, _ = check_primary_screen_coverage(own, hide_on_maximized=self.cfg.hide_on_maximized)
                if covered:
                    self._hidden_by_coverage = True
                    self._visibility_t = 0.0
                    self._target_visibility_t = 0.0
                    set_dock_click_through(int(self.winId()), True)
                    self._capture_timer.stop()
                    return
            self._sync_timers_with_config()

    def _apply_native_hwnd_modes(self) -> None:
        hwnd = int(self.winId())
        if not hwnd:
            return
        apply_dock_window_styles(hwnd)
        set_dock_click_through(hwnd, passthrough=(self._target_visibility_t < 0.5 or self._visibility_t < 0.15))
        want_liquid = (self.cfg.glass_engine == "liquid") and supports_exclude_from_capture()
        if hwnd != self._bound_affinity_hwnd or want_liquid != self._bound_affinity_mode:
            if want_liquid:
                self._affinity_applied = set_window_exclude_from_capture(hwnd, enable=True)
            else:
                set_window_exclude_from_capture(hwnd, enable=False)
                self._affinity_applied = False
            self._bound_affinity_hwnd = hwnd
            self._bound_affinity_mode = want_liquid

    def _sync_timers_with_config(self) -> None:
        use_liquid = (self.cfg.glass_engine == "liquid") and supports_exclude_from_capture()
        in_genie_flight = time.perf_counter() < self._genie_in_flight_until
        effectively_visible = (
            (self._target_visibility_t > 0.5)
            and (not self._pending_hide_after_bounce)
            and (not in_genie_flight)
        )
        if use_liquid and effectively_visible:
            interval = max(16, int(round(1000.0 / max(15, self.cfg.capture_fps))))
            self._capture_timer.setInterval(interval)
            if not self._capture_timer.isActive():
                self._capture_timer.start()
        else:
            self._capture_timer.stop()

    def initializeGL(self) -> None:
        if self.gl_renderer.initialize() and self._target_visibility_t > 0.5:
            self._capture_and_upload_backdrop(snap_immediate=True, context_already_current=True)

    def paintGL(self) -> None:
        dpr = float(self.devicePixelRatioF() or 1.0)
        win_phys_w = self.width() * dpr
        win_phys_h = self.height() * dpr

        gl_clear_transparent(int(win_phys_w), int(win_phys_h))
        if self._visibility_t <= 0.002:
            return

        t = max(0.0, min(1.0, self._visibility_t))
        if self._target_visibility_t >= 0.5:
            # Snappy quartic fast-out: 85% risen within the first ~50ms so Dock smoothly catches minimize!
            eased = 1.0 - ((1.0 - t) ** 3.8)
        else:
            eased = t * t * (3.0 - 2.0 * t)
        master_alpha = max(0.0, min(1.0, eased))

        cap = self._capsule_rect
        slide_dy_log = (1.0 - eased) * (cap.height() + CAPSULE_SHADOW_PAD + 18.0)
        slide_dy_phys = slide_dy_log * dpr

        cap_phys = QRectF(
            cap.x() * dpr,
            cap.y() * dpr + slide_dy_phys,
            cap.width() * dpr,
            cap.height() * dpr,
        )
        radius_phys = cap_phys.height() * 0.35

        capture_phys = cap_phys
        if not self._captured_phys_screen_rect.isEmpty():
            try:
                wl, wt, _, _ = win32gui.GetWindowRect(int(self.winId()))
                cr = self._captured_phys_screen_rect
                capture_phys = QRectF(float(cr.x() - wl), float(cr.y() - wt), float(cr.width()), float(cr.height()))
            except Exception:
                capture_phys = cap_phys

        use_liquid = (
            self.cfg.glass_engine == "liquid"
            and supports_exclude_from_capture()
            and self._affinity_applied
            and self.gl_renderer.is_ready
        )

        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)

        if self.gl_renderer.is_ready:
            p.beginNativePainting()
            self.gl_renderer.render_capsule(
                win_phys_w=win_phys_w,
                win_phys_h=win_phys_h,
                capsule_phys_rect=cap_phys,
                capture_phys_rect=capture_phys,
                radius_phys=radius_phys,
                refraction_strength=self.cfg.refraction_strength,
                aberration_strength=self.cfg.chromatic_aberration,
                blur_px=float(self.cfg.glass_blur) * 1.85 * dpr,
                saturation_pct=self.cfg.glass_saturation,
                tint_opacity_pct=self.cfg.glass_opacity,
                light_theme=(self.cfg.glass_theme == "light"),
                mouse_norm_x=self._mouse_norm[0],
                mouse_norm_y=self._mouse_norm[1],
                use_backdrop=use_liquid,
                master_alpha=master_alpha,
            )
            p.endNativePainting()
            p.setOpacity(master_alpha)
            p.translate(0.0, slide_dy_log)
        else:
            p.setOpacity(master_alpha)
            p.translate(0.0, slide_dy_log)
            self._paint_fallback_capsule(p)

        if self._external_drag_active:
            p.setPen(QPen(QColor(56, 189, 248, 220), 2.0))
            p.setBrush(QColor(56, 189, 248, 28))
            r_log = cap.height() * 0.35
            p.drawRoundedRect(cap.adjusted(1, 1, -1, -1), r_log, r_log)

        if self._divider_x is not None:
            div_h = self._eff_base_size * 0.62
            div_y1 = cap.center().y() - div_h * 0.5
            div_col = QColor(15, 23, 42, 72) if self.cfg.glass_theme == "light" else QColor(255, 255, 255, 88)
            p.setPen(QPen(div_col, 1.6, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(self._divider_x, div_y1), QPointF(self._divider_x, div_y1 + div_h))

        if self._right_count == 0:
            hint_x = (self._divider_x + 12.0) if self._divider_x is not None else (cap.center().x() - self._eff_base_size * 0.4)
            hint_sz = self._eff_base_size * 0.78
            hint_rect = QRectF(hint_x, cap.center().y() - hint_sz * 0.5, hint_sz, hint_sz)
            p.setPen(QPen(QColor(255, 255, 255, 110), 1.4, Qt.DashLine))
            p.setBrush(QColor(255, 255, 255, 18))
            p.drawRoundedRect(hint_rect, 11.0, 11.0)
            p.setPen(QColor(255, 255, 255, 165))
            f = p.font()
            f.setPixelSize(max(14, int(hint_sz * 0.42)))
            p.setFont(f)
            p.drawText(hint_rect, Qt.AlignCenter, "+")

        # Draw non-dragged icons first, then dragged icon on top so it glides cleanly in front!
        drag_global_idx = (
            (self._left_count + self._drag_right_origin_idx)
            if (self._is_dragging_reorder and self._drag_right_origin_idx >= 0)
            else -1
        )
        draw_order = [i for i in range(len(self._slots)) if i != drag_global_idx]
        if 0 <= drag_global_idx < len(self._slots):
            draw_order.append(drag_global_idx)

        for idx in draw_order:
            sl = self._slots[idx]
            if sl.is_system:
                qim = self.icons.get_system_icon(sl.sys_id, trash_full=self._trash_full)
            elif sl.app_item is not None:
                qim = self.icons.get_app_icon(
                    sl.app_item,
                    global_squircle=self.cfg.squircle_beautify_enabled,
                    plate_style=self.cfg.squircle_plate_style,
                )
            else:
                continue

            # Single-pass premultiplied icon draw (shadow is cleanly pre-baked inside 256x256 QImage!)
            p.drawImage(sl.icon_draw_rect, qim)

            if sl.running and idx != drag_global_idx:
                dc = sl.dot_center
                dot_r = 1.55
                glow = QRadialGradient(dc, dot_r * 2.5)
                if self.cfg.glass_theme == "light":
                    glow.setColorAt(0.0, QColor(15, 23, 42, 240))
                    glow.setColorAt(0.48, QColor(30, 58, 138, 140))
                    glow.setColorAt(1.0, QColor(56, 189, 248, 0))
                    core_col = QColor(15, 23, 42, 245)
                else:
                    glow.setColorAt(0.0, QColor(255, 255, 255, 250))
                    glow.setColorAt(0.45, QColor(186, 230, 253, 150))
                    glow.setColorAt(1.0, QColor(125, 211, 252, 0))
                    core_col = QColor(248, 250, 252, 252)

                p.setPen(Qt.NoPen)
                p.setBrush(glow)
                p.drawEllipse(dc, dot_r * 2.4, dot_r * 2.4)
                p.setBrush(core_col)
                p.drawEllipse(dc, dot_r, dot_r)

        now = time.perf_counter()
        if self._toast_text and now < self._toast_until:
            self._paint_pill_label(p, self._toast_text, cap.center().x(), cap.top() - 14.0)

        p.end()

    def _paint_fallback_capsule(self, p: QPainter) -> None:
        cap = self._capsule_rect
        r = cap.height() * 0.35
        grad = QLinearGradient(0, cap.top(), 0, cap.bottom())
        alpha = int(max(40, min(220, self.cfg.glass_opacity * 2.5)))
        if self.cfg.glass_theme == "light":
            grad.setColorAt(0.0, QColor(255, 255, 255, alpha))
            grad.setColorAt(1.0, QColor(230, 238, 248, min(240, alpha + 25)))
        else:
            grad.setColorAt(0.0, QColor(36, 40, 54, min(230, alpha + 45)))
            grad.setColorAt(1.0, QColor(18, 21, 30, min(240, alpha + 65)))
        p.setPen(QPen(QColor(255, 255, 255, 130), 1.2))
        p.setBrush(grad)
        p.drawRoundedRect(cap, r, r)

    def _paint_pill_label(self, p: QPainter, text: str, center_x: float, bottom_y: float) -> None:
        font = QFont("Microsoft YaHei UI", 9)
        font.setWeight(QFont.Medium)
        p.setFont(font)
        pw = p.fontMetrics().horizontalAdvance(text) + 22.0
        ph = 26.0
        px = max(6.0, min(float(self.width()) - pw - 6.0, center_x - pw * 0.5))
        rect = QRectF(px, max(2.0, bottom_y - ph), pw, ph)
        p.setPen(QPen(QColor(56, 189, 248, 165), 1.0))
        p.setBrush(QColor(20, 24, 34, 224))
        p.drawRoundedRect(rect, 8.5, 8.5)
        p.setPen(QColor(248, 250, 252, 250))
        p.drawText(rect, Qt.AlignCenter, text)

    # ------------------------------------------------------------------
    # Backdrop Capture, 60fps Physics & Fast Auto-Hide Watchdog
    # ------------------------------------------------------------------
    def _on_capture_tick(self, snap_immediate: bool = False) -> None:
        self._capture_and_upload_backdrop(snap_immediate=snap_immediate, context_already_current=False)

    def _capture_and_upload_backdrop(self, snap_immediate: bool = False, context_already_current: bool = False) -> None:
        if not self.isVisible():
            return
        if self.cfg.glass_engine != "liquid" or not self._affinity_applied:
            return
        if (not snap_immediate) and (self._target_visibility_t < 0.5 or self._pending_hide_after_bounce):
            return
        if (not snap_immediate) and self.cfg.fullscreen_autohide and (not self._peeking_over_maximized):
            now = time.perf_counter()
            if now >= self._preview_visible_until and now >= self._genie_in_flight_until:
                own = self._active_own_and_minimizing_hwnds(now)
                if is_foreground_window_covering_primary(own, hide_on_maximized=self.cfg.hide_on_maximized):
                    # Avoid polluting desktop glass texture with an incoming maximized/fullscreen app before watchdog hides Dock.
                    QTimer.singleShot(0, self._on_watchdog_tick)
                    return
        if not self.gl_renderer.is_ready:
            if not context_already_current:
                self.makeCurrent()
                self.gl_renderer.initialize()
                self.doneCurrent()
            if not self.gl_renderer.is_ready:
                return

        dpr = float(self.devicePixelRatioF() or 1.0)
        cap = self._capsule_rect
        if cap.width() < 10 or cap.height() < 10:
            return

        try:
            wl, wt, wr, _ = win32gui.GetWindowRect(int(self.winId()))
        except Exception:
            return

        mon_l = int(round(self._primary_geom.left() * dpr))
        mon_t = int(round(self._primary_geom.top() * dpr))
        mon_r = mon_l + int(round(self._primary_geom.width() * dpr))
        mon_b = mon_t + int(round(self._primary_geom.height() * dpr))

        pad_phys = int(round(22.0 * dpr))
        want_l = wl - pad_phys
        want_r = wr + pad_phys
        want_t = wt + int(round(cap.y() * dpr)) - pad_phys
        want_b = wt + int(round((cap.y() + cap.height()) * dpr)) + pad_phys

        cl = max(mon_l, want_l)
        ct = max(mon_t, want_t)
        cr = min(mon_r, want_r)
        cb = min(mon_b, want_b)
        cw, ch = cr - cl, cb - ct
        if cw <= 8 or ch <= 8:
            return

        gb = int(self.cfg.glass_blur)
        ds = 1 if gb <= 2 else (2 if gb <= 10 else (3 if gb <= 20 else 4))
        status, payload = self.capturer.capture_physical_rect(cl, ct, cw, ch, downsample=ds, force=snap_immediate)
        if status == "updated" and payload is not None:
            raw_bytes, tw, th = payload
            if not context_already_current:
                self.makeCurrent()
            if QOpenGLContext.currentContext() is None:
                if not context_already_current:
                    self.doneCurrent()
                self.capturer.invalidate()
                return
            self._captured_phys_screen_rect = QRect(cl, ct, cw, ch)
            fade_started = self.gl_renderer.upload_backdrop_bgra(raw_bytes, tw, th, snap_immediate=snap_immediate)
            if not context_already_current:
                self.doneCurrent()
                if fade_started:
                    self._ensure_anim_running()
                self.update()

    def _ensure_anim_running(self) -> None:
        if not self._anim_timer.isActive() and self.isVisible():
            self._vis_anim_last_ts = time.perf_counter()
            self._anim_timer.start()

    def _on_anim_tick(self) -> None:
        now = time.perf_counter()

        if self._hover_local_x is not None and not self._is_dragging_reorder:
            gpos = QCursor.pos()
            local = self.mapFromGlobal(gpos)
            interact_zone = self._capsule_rect.adjusted(-24, -self._eff_base_size * 1.15, 24, 22)
            if not interact_zone.contains(QPointF(local)):
                self._hover_local_x = None
                self._hover_local_y = None
                self._mouse_norm = (0.0, 0.0)

        max_mag = float(self.cfg.hover_magnification)
        radius = self._eff_base_size * 2.55
        any_scale_moving = False

        for sl in self._slots:
            target = 1.0
            if self._hover_local_x is not None and max_mag > 1.005 and not self._is_dragging_reorder:
                center_x = sl.slot_rect.center().x()
                dist = abs(self._hover_local_x - center_x)
                if dist < radius:
                    wave = math.cos((dist / radius) * (math.pi * 0.5))
                    target = 1.0 + (max_mag - 1.0) * (wave * wave)

            diff = target - sl.scale
            if abs(diff) > 0.0025:
                sl.scale += diff * 0.28
                any_scale_moving = True
            else:
                sl.scale = target

        dur = self.bounce_duration_sec
        expired = [k for k, t0 in self._bounces.items() if (now - t0) >= dur]
        for k in expired:
            self._bounces.pop(k, None)

        expired_cp = [k for k, t0 in self._catch_pulses.items() if (now - t0) >= 0.24]
        for k in expired_cp:
            self._catch_pulses.pop(k, None)

        # Bounce Grace Period complete -> seamlessly glide into bottom slide-hide!
        if self._pending_hide_after_bounce and not self._bounces:
            self._begin_smooth_hide(now)

        # Advance smooth slide-up / slide-down visibility transition
        dt = max(0.001, min(0.05, now - self._vis_anim_last_ts))
        self._vis_anim_last_ts = now
        vis_diff = self._target_visibility_t - self._visibility_t
        if abs(vis_diff) > 0.003:
            dur_slide = SLIDE_SHOW_SEC if vis_diff > 0 else SLIDE_HIDE_SEC
            step = dt / dur_slide
            if vis_diff > 0:
                self._visibility_t = min(1.0, self._visibility_t + step)
            else:
                self._visibility_t = max(0.0, self._visibility_t - step)
            vis_moving = True
        else:
            self._visibility_t = self._target_visibility_t
            vis_moving = False

        backdrop_fading = False
        if self._visibility_t > 0.002:
            backdrop_fading = self.gl_renderer.tick_backdrop_fade(now, self)

        toast_active = bool(self._toast_text and now < self._toast_until)
        if not toast_active and self._toast_text:
            self._toast_text = ""

        still_gliding = self._recompute_window_and_layout()
        self.update()

        if self._visibility_t <= 0.002 and self._target_visibility_t < 0.5:
            set_dock_click_through(int(self.winId()), True)
            self._capture_timer.stop()
            self.capturer.release()
            self._anim_timer.stop()
            return

        if (
            not any_scale_moving
            and not still_gliding
            and not vis_moving
            and not backdrop_fading
            and not self._bounces
            and not self._catch_pulses
            and not toast_active
            and self._hover_local_x is None
            and not self._is_dragging_reorder
        ):
            self._anim_timer.stop()

    def _begin_smooth_hide(self, now: Optional[float] = None) -> None:
        self._pending_hide_after_bounce = False
        self._unhide_ready_at = 0.0
        self._hover_local_x = None
        self._hover_local_y = None
        self._mouse_norm = (0.0, 0.0)
        self._is_dragging_reorder = False
        self._target_visibility_t = 0.0
        self._capture_timer.stop()
        set_dock_click_through(int(self.winId()), True)
        self._vis_anim_last_ts = now if now is not None else time.perf_counter()
        self._ensure_anim_running()

    def _begin_smooth_show(self, snap_backdrop: bool) -> None:
        self._pending_hide_after_bounce = False
        self._unhide_ready_at = 0.0
        self.capturer.invalidate()
        if snap_backdrop:
            # Pre-capture clean post-minimize desktop wallpaper BEFORE rising above 0.0!
            self._on_capture_tick(snap_immediate=True)
        self._target_visibility_t = 1.0
        set_dock_click_through(int(self.winId()), False)
        self._sync_timers_with_config()
        self._vis_anim_last_ts = time.perf_counter()
        self._ensure_anim_running()

    def _active_own_and_minimizing_hwnds(self, now: Optional[float] = None, extra_hwnd: int = 0) -> Set[int]:
        ts = now if now is not None else time.perf_counter()
        if self._minimizing_hwnd_ignores:
            expired = [h for h, until in self._minimizing_hwnd_ignores.items() if ts >= until]
            for h in expired:
                self._minimizing_hwnd_ignores.pop(h, None)
        own = {int(self.winId())} | self._extra_own_hwnds | set(self._minimizing_hwnd_ignores.keys())
        if extra_hwnd:
            own.add(int(extra_hwnd))
        return own

    def _on_watchdog_tick(self) -> None:
        now = time.perf_counter()
        own = self._active_own_and_minimizing_hwnds(now)

        covered, is_true_fs = False, False
        if self.cfg.fullscreen_autohide:
            covered, is_true_fs = check_primary_screen_coverage(
                own, hide_on_maximized=self.cfg.hide_on_maximized
            )

        preview_active = (now < self._preview_visible_until) or (now < self._genie_in_flight_until)

        # Bottom-edge cursor peek when covered by a Maximized desktop window (e.g. maximized Chrome!)
        want_peek = False
        if covered and (not is_true_fs) and self.cfg.edge_peek_on_maximized:
            gpos = QCursor.pos()
            pg = self._primary_geom
            if pg.contains(gpos):
                if self._peeking_over_maximized and self._target_visibility_t > 0.5:
                    keep_rect = self.geometry().adjusted(-30, -18, 30, 36)
                    keep_rect.setBottom(max(keep_rect.bottom(), pg.top() + pg.height()))
                    want_peek = keep_rect.contains(gpos)
                else:
                    # Trigger strip: bottom 4px of primary monitor within Dock horizontal span
                    near_bottom = gpos.y() >= (pg.top() + pg.height() - 4)
                    half_span = max(320, int(self.current_rest_capsule_width() * 0.65))
                    near_center = abs(gpos.x() - pg.center().x()) <= half_span
                    want_peek = near_bottom and near_center

        should_be_hidden = covered and (not want_peek) and (not preview_active)
        self._hidden_by_coverage = covered
        self._peeking_over_maximized = want_peek

        if should_be_hidden:
            self._unhide_ready_at = 0.0
            if self._target_visibility_t > 0.5:
                if self._bounces:
                    # Bounce Grace Period: freeze backdrop capture (no startup flash) & let active bounce finish landing!
                    self._pending_hide_after_bounce = True
                    self._hover_local_x = None
                    self._is_dragging_reorder = False
                    self._capture_timer.stop()
                    self._ensure_anim_running()
                else:
                    self._begin_smooth_hide(now)
        else:
            if not self.isVisible():
                self.show()
            if self._pending_hide_after_bounce:
                self._pending_hide_after_bounce = False
                self._sync_timers_with_config()
            if self._target_visibility_t < 0.5:
                if want_peek or preview_active or self._visibility_t > 0.08:
                    # Edge peek or mid-slide reversal: respond immediately!
                    self._begin_smooth_show(snap_backdrop=(self._visibility_t <= 0.08))
                else:
                    # Minimize / window close reveal: shorter 25ms settle when Windows native shrink is suppressed!
                    eff_settle = 0.025 if self.cfg.minimize_anim_mode != "off" else MINIMIZE_SETTLE_SEC
                    if self._unhide_ready_at <= 0.0:
                        self._unhide_ready_at = now + eff_settle
                        QTimer.singleShot(int(eff_settle * 1000) + 8, self._on_watchdog_tick)
                    elif now >= self._unhide_ready_at:
                        self._begin_smooth_show(snap_backdrop=True)
            elif (not self._capture_timer.isActive()) and (now >= self._genie_in_flight_until):
                # Self-healing guard: never leave Liquid Glass backdrop capture paused while visible!
                self._sync_timers_with_config()

        if self.isVisible() and self._visibility_t > 0.05 and (now - self._last_proc_scan_ts) >= 1.8:
            self._last_proc_scan_ts = now
            self._refresh_process_states(force_no_update=False)

    def _refresh_process_states(self, force_no_update: bool = False) -> None:
        snap = ProcessSnapshot.capture()
        new_running: Set[str] = set()

        if "explorer.exe" in snap.exe_names and self._has_open_explorer_folder_window():
            new_running.add("sys:folder")

        for it in self.cfg.right_items:
            if snap.is_item_running(it.target_exe, it.path, it.custom_process_name, item_type=it.item_type):
                new_running.add(f"app:{it.id}")

        # Light up running dot for standalone web shortcuts that currently own a live browser window!
        if self._browser_hwnd_web_slot or self._minimized_web_hwnds:
            try:
                valid_web_keys = {f"app:{it.id}" for it in self.cfg.right_items if it.item_type == "web"}
                for h, sk in list(self._browser_hwnd_web_slot.items()):
                    if not win32gui.IsWindow(h):
                        self._browser_hwnd_web_slot.pop(h, None)
                    elif sk in valid_web_keys:
                        new_running.add(sk)
                for sk, h in list(self._minimized_web_hwnds.items()):
                    if not win32gui.IsWindow(h):
                        self._minimized_web_hwnds.pop(sk, None)
                    elif sk in valid_web_keys:
                        new_running.add(sk)
            except Exception:
                pass

        trash_state = is_recycle_bin_full() if ("trash" in self.cfg.left_system_items) else False
        changed = (new_running != self._running_keys) or (trash_state != self._trash_full)
        self._running_keys = new_running
        self._trash_full = trash_state
        for sl in self._slots:
            sl.running = (sl.key in new_running)

        if changed and not force_no_update:
            self.update()

    @staticmethod
    def _has_open_explorer_folder_window() -> bool:
        found = []

        def _cb(hwnd: int, _) -> bool:
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) in ("CabinetWClass", "ExploreWClass"):
                found.append(hwnd)
                return False
            return True

        try:
            win32gui.EnumWindows(_cb, None)
        except Exception:
            pass
        return bool(found)

    # ------------------------------------------------------------------
    # Single-Click Launch & Live Spring Drag-to-Reorder
    # ------------------------------------------------------------------
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._target_visibility_t < 0.5 or self._visibility_t < 0.2:
            return
        pos = event.position()
        self._hover_local_x = pos.x()
        self._hover_local_y = pos.y()

        cap = self._capsule_rect
        if cap.width() > 1 and cap.height() > 1:
            nx = max(-1.0, min(1.0, ((pos.x() - cap.center().x()) / (cap.width() * 0.5))))
            ny = max(-1.0, min(1.0, ((pos.y() - cap.center().y()) / (cap.height() * 0.5))))
            self._mouse_norm = (nx, ny)

        if (event.buttons() & Qt.LeftButton) and self._press_pos is not None:
            if not self._is_dragging_reorder:
                # Start live drag-reorder once mouse drags > 8px on a right-side item
                if (
                    self._press_slot_idx >= self._left_count
                    and self._press_slot_idx < len(self._slots)
                    and (pos - self._press_pos).manhattanLength() > 8.0
                ):
                    self._is_dragging_reorder = True
                    self._drag_right_origin_idx = self._press_slot_idx - self._left_count
                    self._drag_right_insert_idx = self._drag_right_origin_idx
                    sl = self._slots[self._press_slot_idx]
                    vx = sl.visual_x if sl.visual_x is not None else sl.slot_rect.left()
                    self._drag_grab_offset_x = self._press_pos.x() - vx
                    self._drag_cursor_x = pos.x()
            else:
                self._drag_cursor_x = pos.x()

        self._ensure_anim_running()

    def leaveEvent(self, event) -> None:
        if not self._is_dragging_reorder:
            self._hover_local_x = None
            self._hover_local_y = None
            self._mouse_norm = (0.0, 0.0)
            self._ensure_anim_running()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._target_visibility_t < 0.5 or self._visibility_t < 0.2:
            return
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position()
            self._press_slot_idx = self._hit_test_slot(event.position())
            self._is_dragging_reorder = False

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.LeftButton:
            return

        was_dragging = self._is_dragging_reorder
        pressed_idx = self._press_slot_idx
        self._press_pos = None
        self._press_slot_idx = -1

        if was_dragging:
            origin = self._drag_right_origin_idx
            insert_at = self._drag_right_insert_idx
            self._is_dragging_reorder = False
            self._drag_right_origin_idx = -1
            self._drag_right_insert_idx = -1

            if 0 <= origin < len(self.cfg.right_items) and 0 <= insert_at < len(self.cfg.right_items) and origin != insert_at:
                moved = self.cfg.right_items.pop(origin)
                self.cfg.right_items.insert(insert_at, moved)
                self.cfg_mgr.save()
                # Preserve current `visual_x` so dropped icon & neighbors finish gliding smoothly without snapping!
                self.rebuild_slots_from_config(preserve_visual_x=True)
                self.items_changed.emit()
            self._ensure_anim_running()
            return

        # Clean single-click launch!
        rel_idx = self._hit_test_slot(event.position())
        if pressed_idx >= 0 and rel_idx == pressed_idx and rel_idx < len(self._slots):
            self._trigger_slot_action(self._slots[rel_idx])

    def _trigger_slot_action(self, sl: _RenderSlot) -> None:
        now = time.perf_counter()
        if now - self._last_launch_ts.get(sl.key, 0.0) < LAUNCH_COOLDOWN_SEC:
            return
        self._last_launch_ts[sl.key] = now

        if self.cfg.bounce_enabled:
            self._bounces[sl.key] = now
            self._ensure_anim_running()
            self.update()

        if sl.is_system:
            if sl.sys_id == "dock_settings":
                self.request_open_settings.emit()
            elif sl.sys_id in ("win", "mission", "search"):
                QTimer.singleShot(45, lambda sid=sl.sys_id: self._run_system_action(sid))
            else:
                sid = sl.sys_id
                threading.Thread(target=self._bg_run_system_action, args=(sid,), daemon=True).start()
        elif sl.app_item is not None:
            item = sl.app_item
            is_web = (item.item_type == "web") or item.path.lower().startswith(("http://", "https://"))
            restore_web_hwnd = 0
            if is_web:
                self._recent_web_launch = (sl.key, now)
                if self.cfg.activate_running_on_launch:
                    restore_web_hwnd = self._find_restorable_web_hwnd(sl)
            args_tuple = (
                item.name,
                item.path,
                item.arguments,
                item.working_dir,
                item.target_exe,
                item.custom_process_name,
                is_web,
                self.cfg.web_browser_path,
                bool(self.cfg.activate_running_on_launch and sl.running),
                restore_web_hwnd,
            )
            threading.Thread(target=self._bg_launch_item, args=args_tuple, daemon=True).start()

    def _bg_run_system_action(self, sys_id: str) -> None:
        _ole32.CoInitialize(None)
        try:
            ok, err = execute_system_action(sys_id)
            self._async_launch_done.emit(ok, err, sys_id == "folder")
        finally:
            _ole32.CoUninitialize()

    def _find_restorable_web_hwnd(self, sl: _RenderSlot) -> int:
        """If a browser window was minimized into this web icon and still holds that webpage, restore it!"""
        if sl.app_item is None:
            return 0
        cand_h = self._minimized_web_hwnds.get(sl.key, 0)
        if not cand_h:
            return 0
        try:
            if not win32gui.IsWindow(cand_h) or not _user32.IsIconic(ctypes.wintypes.HWND(cand_h)):
                self._minimized_web_hwnds.pop(sl.key, None)
                return 0
            page_t = extract_browser_page_title(win32gui.GetWindowText(cand_h) or "")
            if score_page_title_against_web_item(page_t, sl.app_item.name, sl.app_item.path) > 0:
                return cand_h
            if not is_neutral_or_other_known_site_title(page_t, sl.app_item.path):
                return cand_h
            self._minimized_web_hwnds.pop(sl.key, None)
        except Exception:
            pass
        return 0

    def _bg_launch_item(
        self,
        name: str,
        path: str,
        arguments: str,
        working_dir: str,
        target_exe: str,
        custom_proc: str,
        is_web: bool,
        browser_path: str,
        try_activate: bool,
        restore_web_hwnd: int = 0,
    ) -> None:
        _ole32.CoInitialize(None)
        try:
            if is_web and restore_web_hwnd:
                try:
                    win32gui.ShowWindow(restore_web_hwnd, win32con.SW_RESTORE)
                    win32gui.SetForegroundWindow(restore_web_hwnd)
                    self._minimized_web_hwnds.pop(
                        next((k for k, v in list(self._minimized_web_hwnds.items()) if v == restore_web_hwnd), ""),
                        None,
                    )
                    self._async_launch_done.emit(True, "", False)
                    return
                except Exception:
                    pass
            if (not is_web) and try_activate:
                if try_activate_running_window(target_exe, custom_proc, raw_path=path):
                    self._async_launch_done.emit(True, "", False)
                    return
            if is_web:
                ok, err = launch_web_url(path, browser_path)
            else:
                ok, err = launch_path_safely(path, arguments, working_dir)
            self._async_launch_done.emit(ok, err or ("" if ok else f"无法打开 {name}"), (ok and not is_web))
        finally:
            _ole32.CoUninitialize()

    def _on_async_launch_done(self, ok: bool, err: str, refresh_proc: bool) -> None:
        if not ok and err:
            self.show_toast(err)
        elif refresh_proc:
            QTimer.singleShot(900, lambda: self._refresh_process_states(force_no_update=False))

    def _run_system_action(self, sys_id: str) -> None:
        ok, err = execute_system_action(sys_id)
        if not ok and err:
            self.show_toast(err)

    def contextMenuEvent(self, event) -> None:
        event.ignore()

    def _hit_test_slot(self, pos: QPointF) -> int:
        for i, sl in enumerate(self._slots):
            hit_r = sl.slot_rect.united(sl.icon_draw_rect).adjusted(-3, -4, 3, 6)
            if hit_r.contains(pos):
                return i
        return -1

    # ------------------------------------------------------------------
    # Drag-and-Drop External Files onto Dock
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            if not self.can_add_more_items(1):
                self.show_toast("已达主屏幕宽度上限，放不进去了")
                event.ignore()
                return
            self._external_drag_active = True
            event.acceptProposedAction()
            self.update()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if event.mimeData().hasUrls() and self.can_add_more_items(1):
            self._hover_local_x = event.position().x()
            self._ensure_anim_running()
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._external_drag_active = False
        self._hover_local_x = None
        self._ensure_anim_running()
        self.update()

    def dropEvent(self, event: QDropEvent) -> None:
        self._external_drag_active = False
        urls = event.mimeData().urls()
        local_paths = [u.toLocalFile() for u in urls if u.isLocalFile()]
        if local_paths:
            self.add_items_from_paths(local_paths)
            event.acceptProposedAction()
        else:
            event.ignore()
        self.update()

    # ------------------------------------------------------------------
    # macOS Genie Window Matching & Catch Coordination
    # ------------------------------------------------------------------
    def find_matching_slot_for_hwnd(self, hwnd: int) -> Optional[Tuple[str, Tuple[int, int, int, int]]]:
        """Match `hwnd` strictly against items currently on LY-Dock.

        Returns `(slot_key, (phys_x, phys_y, phys_w, phys_h))` relative to Primary Monitor, or None.
        """
        if not hwnd:
            return None
        own = {int(self.winId())} | self._extra_own_hwnds
        if int(hwnd) in own:
            return None

        try:
            ex = _GetWindowLongPtrW(ctypes.wintypes.HWND(hwnd), GWL_EXSTYLE)
            if is_passive_overlay_exstyle(ex, hwnd) or (ex & WS_EX_TOOLWINDOW):
                return None
        except Exception:
            return None

        cls_low, exe_full = resolve_effective_window_exe(hwnd)
        if not exe_full or cls_low in _EXCLUDED_WINDOW_CLASSES:
            return None

        norm_exe = os.path.normcase(os.path.normpath(exe_full))
        exe_base = os.path.basename(norm_exe).lower()
        exe_dir = os.path.dirname(norm_exe)

        matched_slot: Optional[_RenderSlot] = None

        # 0. Priority Check for Browser Windows -> Match Standalone Dock Web Shortcuts FIRST!
        custom_brw_base = os.path.basename(self.cfg.web_browser_path).lower() if self.cfg.web_browser_path else ""
        if (exe_base in KNOWN_BROWSER_EXES) or (bool(custom_brw_base) and exe_base == custom_brw_base):
            matched_slot = self._match_browser_hwnd_to_web_slot(int(hwnd))

        # 1. Check Right User App Slots (fallback to browser icon or pinned native app)
        if matched_slot is None:
            for sl in self._slots[self._left_count :]:
                it = sl.app_item
                if it is None or (it.item_type == "web" and not it.custom_process_name):
                    continue
                norm_c, names_c, dir_c = resolve_item_exe_criteria(it.target_exe, it.path, it.custom_process_name)
                if (norm_c and norm_c == norm_exe) or (exe_base in names_c) or (dir_c and dir_c == exe_dir):
                    matched_slot = sl
                    break

        # 2. Check Left System Slots (File Explorer / Recycle Bin / Windows Settings)
        if matched_slot is None:
            left_by_id = {s.sys_id: s for s in self._slots[: self._left_count]}
            if exe_base == "explorer.exe" and cls_low in ("cabinetwclass", "explorewclass"):
                try:
                    title_low = (win32gui.GetWindowText(hwnd) or "").lower()
                except Exception:
                    title_low = ""
                if ("回收站" in title_low or "recycle bin" in title_low) and "trash" in left_by_id:
                    matched_slot = left_by_id["trash"]
                elif "folder" in left_by_id:
                    matched_slot = left_by_id["folder"]
            elif exe_base == "systemsettings.exe" and "win_settings" in left_by_id:
                matched_slot = left_by_id["win_settings"]

        if matched_slot is None:
            return None

        dpr = float(self.devicePixelRatioF() or 1.0)
        wg = self.geometry()
        pg = self._primary_geom
        ir = matched_slot.icon_draw_rect
        px = int(round((wg.x() + ir.x() - pg.left()) * dpr))
        py = int(round((wg.y() + ir.y() - pg.top()) * dpr))
        pw = max(16, int(round(ir.width() * dpr)))
        ph = max(16, int(round(ir.height() * dpr)))
        return matched_slot.key, (px, py, pw, ph)

    def _match_browser_hwnd_to_web_slot(self, hwnd: int) -> Optional[_RenderSlot]:
        """Match a browser window's active tab title / session affinity to a pinned Dock web shortcut."""
        web_slots = [
            sl for sl in self._slots[self._left_count :]
            if sl.app_item is not None and (sl.app_item.item_type == "web" or sl.app_item.path.lower().startswith(("http://", "https://")))
        ]
        if not web_slots:
            return None

        slot_by_key = {sl.key: sl for sl in web_slots}
        try:
            raw_title = win32gui.GetWindowText(hwnd) or ""
        except Exception:
            raw_title = ""
        page_title = extract_browser_page_title(raw_title)

        # 1. Direct active-tab page title match (highest specificity wins, e.g. AI Studio > Google)
        best_sl: Optional[_RenderSlot] = None
        best_score = 0
        for sl in web_slots:
            it = sl.app_item
            if it is None:
                continue
            sc = score_page_title_against_web_item(page_title, it.name, it.path)
            if sc > best_score:
                best_score = sc
                best_sl = sl

        if best_sl is not None:
            self._browser_hwnd_web_slot[hwnd] = best_sl.key
            return best_sl

        # 2. Session affinity for mid-conversation titles (e.g. ChatGPT renamed tab to conversation topic)
        prev_key = self._browser_hwnd_web_slot.get(hwnd, "")
        if prev_key and prev_key in slot_by_key:
            prev_sl = slot_by_key[prev_key]
            assert prev_sl.app_item is not None
            if is_neutral_or_other_known_site_title(page_title, prev_sl.app_item.path):
                # User switched tab to New Tab or another known non-pinned website -> release affinity!
                self._browser_hwnd_web_slot.pop(hwnd, None)
                self._minimized_web_hwnds.pop(prev_key, None)
            else:
                return prev_sl

        # 3. Fresh launch from Dock web icon within last 8s (tab still loading or opened directly to a subpage)
        if self._recent_web_launch is not None:
            l_key, l_ts = self._recent_web_launch
            if (time.perf_counter() - l_ts) <= 8.0 and l_key in slot_by_key:
                cand_sl = slot_by_key[l_key]
                assert cand_sl.app_item is not None
                if not page_title or not is_neutral_or_other_known_site_title(page_title, cand_sl.app_item.path):
                    self._browser_hwnd_web_slot[hwnd] = l_key
                    self._recent_web_launch = None
                    return cand_sl

        return None

    def _record_minimized_web_slot(self, slot_key: str, minimizing_hwnd: int) -> None:
        if minimizing_hwnd and slot_key:
            for sl in self._slots[self._left_count :]:
                if sl.key == slot_key and sl.app_item is not None and sl.app_item.item_type == "web":
                    self._minimized_web_hwnds[slot_key] = int(minimizing_hwnd)
                    break

    def should_suppress_minimize_effect(self, minimizing_hwnd: int, slot_key: str = "") -> bool:
        """Return True when another fullscreen/maximized window still covers primary screen after `minimizing_hwnd` minimizes."""
        now = time.perf_counter()
        if minimizing_hwnd:
            self._minimizing_hwnd_ignores[int(minimizing_hwnd)] = now + 0.65
            self._record_minimized_web_slot(slot_key, minimizing_hwnd)

        if not self.cfg.fullscreen_autohide or now < self._preview_visible_until:
            return False

        own = self._active_own_and_minimizing_hwnds(now, extra_hwnd=minimizing_hwnd)
        covered, _ = check_primary_screen_coverage(own, hide_on_maximized=self.cfg.hide_on_maximized)
        if not covered:
            return False

        if self._target_visibility_t > 0.5 and now >= self._genie_in_flight_until:
            self._on_watchdog_tick()
        return True

    def on_non_dock_window_minimizing(self, minimizing_hwnd: int) -> None:
        """Immediate notification when an unpinned maximized window minimizes so Dock reveals without 160ms poll lag."""
        now = time.perf_counter()
        if minimizing_hwnd:
            self._minimizing_hwnd_ignores[int(minimizing_hwnd)] = now + 0.50
        if self._target_visibility_t < 0.5:
            QTimer.singleShot(12, self._on_watchdog_tick)

    def on_genie_minimize_started(
        self,
        slot_key: str,
        duration_sec: float = GENIE_DURATION_SEC,
        minimizing_hwnd: int = 0,
        _already_checked_coverage: bool = False,
    ) -> None:
        """Briskly pop Dock up at 0ms with zero GDI contention during Genie/Scale flight!"""
        if (not _already_checked_coverage) and self.should_suppress_minimize_effect(minimizing_hwnd, slot_key=slot_key):
            return

        now = time.perf_counter()
        self._genie_flight_seq += 1
        flight_seq = self._genie_flight_seq

        if minimizing_hwnd:
            self._minimizing_hwnd_ignores[int(minimizing_hwnd)] = now + 0.65
            self._record_minimized_web_slot(slot_key, minimizing_hwnd)

        self._genie_in_flight_until = max(self._genie_in_flight_until, now + duration_sec + 0.04)
        self._capture_timer.stop()

        if self._target_visibility_t < 0.5 or self._visibility_t < 0.98:
            self._pending_hide_after_bounce = False
            self._unhide_ready_at = 0.0
            self._target_visibility_t = 1.0
            set_dock_click_through(int(self.winId()), False)
            self._vis_anim_last_ts = time.perf_counter()
            self._ensure_anim_running()
            self.update()

        # Once Windows finishes hiding the minimizing window (~30-50ms with iMinAnimate=0),
        # grab one clean post-minimize backdrop frame early so stale app backgrounds clear promptly.
        QTimer.singleShot(
            45,
            lambda seq=flight_seq, hwnd=int(minimizing_hwnd): self._refresh_backdrop_after_minimize_settled(
                seq, hwnd, retries_left=4
            ),
        )

        def _trigger_catch() -> None:
            self._catch_pulses[slot_key] = time.perf_counter()
            self._ensure_anim_running()

        QTimer.singleShot(max(110, int(duration_sec * 760)), _trigger_catch)
        QTimer.singleShot(
            int(duration_sec * 1000) + 45,
            lambda seq=flight_seq: self._after_genie_flight_finished(seq),
        )

    def _refresh_backdrop_after_minimize_settled(
        self,
        flight_seq: int,
        minimizing_hwnd: int,
        retries_left: int = 0,
    ) -> None:
        if flight_seq != self._genie_flight_seq or self._target_visibility_t < 0.5:
            return
        if minimizing_hwnd:
            try:
                still_on_screen = (
                    win32gui.IsWindow(minimizing_hwnd)
                    and win32gui.IsWindowVisible(minimizing_hwnd)
                    and (not _user32.IsIconic(ctypes.wintypes.HWND(minimizing_hwnd)))
                )
                if still_on_screen:
                    if retries_left > 0:
                        QTimer.singleShot(
                            35,
                            lambda seq=flight_seq, hwnd=minimizing_hwnd, r=retries_left - 1: (
                                self._refresh_backdrop_after_minimize_settled(seq, hwnd, retries_left=r)
                            ),
                        )
                    return
            except Exception:
                pass
        if self.cfg.fullscreen_autohide and (not self._peeking_over_maximized):
            own = self._active_own_and_minimizing_hwnds(extra_hwnd=minimizing_hwnd)
            covered, _ = check_primary_screen_coverage(own, hide_on_maximized=self.cfg.hide_on_maximized)
            if covered:
                return
        self.capturer.invalidate()
        self._on_capture_tick(snap_immediate=(not self.gl_renderer.has_backdrop or self._visibility_t < 0.15))

    def _after_genie_flight_finished(self, flight_seq: Optional[int] = None) -> None:
        if flight_seq is not None and flight_seq != self._genie_flight_seq:
            return
        self._genie_in_flight_until = 0.0
        self.capturer.invalidate()
        self._on_watchdog_tick()
        self._sync_timers_with_config()
        if self._target_visibility_t > 0.5 and self._visibility_t > 0.1:
            self._on_capture_tick(snap_immediate=False)

    def shutdown(self) -> None:
        self._shutting_down = True
        if hasattr(self, "genie_hook"):
            self.genie_hook.shutdown()
        self._anim_timer.stop()
        self._capture_timer.stop()
        self._watchdog_timer.stop()
        self.capturer.release()
        try:
            self.makeCurrent()
            self.gl_renderer.cleanup()
            self.doneCurrent()
        except Exception:
            pass
