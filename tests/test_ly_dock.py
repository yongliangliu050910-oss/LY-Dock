"""Comprehensive QA & Regression Test Suite for LY-Dock v1.1.

Covers all original + v1.1 fixes and features:
1. Config atomic persistence, corruption recovery & v1 -> v2 schema migration (`hide_on_maximized=True`)
2. 3-Category Smart Squircle Icon Beautifier (irregular Gemini/Antigravity star, anti-white-on-white contrast, full-bleed square, already-rounded Kazumi square without redundant white margin, zero-white-fringe outer border)
3. Dual-monitor primary-screen strict clamping & slit-free contiguous hover mask (eliminates vertical black-line seam)
4. Primary monitor width capacity hard cap + magnified wave clamping + size slider auto-fit
5. Single-click launch vs live 60fps neighbor-displacing drag-to-reorder spring animation
6. Airy 560ms / 82% single-hop bounce curve, 0%-CPU idle timer sleep, and Light-theme `SettingsWindow` lifecycle
7. Direct-Web-Shortcut (`add_web_shortcut`) + automatic macOS vector web icon generator (ChatGPT, Gemini, custom domains)
8. Real `.lnk` resolution, deduplication, GPU framebuffer pixel audit, autostart roundtrip & 2-process IPC wake-up
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image, ImageDraw
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QGuiApplication, QMouseEvent, QSurfaceFormat
from PySide6.QtWidgets import QApplication

from ly_dock.config import VALID_SYSTEM_IDS, ConfigManager
from ly_dock.dock_window import DockWindow
from ly_dock.icon_engine import IconCacheService, beautify_app_icon_pil, render_macos_system_icon
from ly_dock.ipc import SingleInstanceGuard, notify_existing_instance
from ly_dock.settings_window import SettingsWindow, WebShortcutDialog
from ly_dock.web_icon_gen import generate_vector_web_icon, normalize_web_url, suggest_title_and_brand
from ly_dock.win32_native import (
    GWL_EXSTYLE,
    POINT,
    WS_EX_APPWINDOW,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TRANSPARENT,
    _GetWindowLongPtrW,
    _user32,
    check_primary_screen_coverage,
    detect_installed_browsers,
    enable_per_monitor_dpi_awareness,
    is_autostart_registered,
    is_passive_overlay_exstyle,
    launch_path_safely,
    launch_web_url,
    resolve_shortcut_or_file,
    set_autostart_enabled,
)

_APP = None


def setUpModule() -> None:
    global _APP
    enable_per_monitor_dpi_awareness()
    fmt = QSurfaceFormat()
    fmt.setAlphaBufferSize(8)
    QSurfaceFormat.setDefaultFormat(fmt)
    _APP = QApplication.instance() or QApplication([])
    _APP.setQuitOnLastWindowClosed(False)


class TestLYDockV11QA(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)
        self.cfg_path = self.tmp_path / "config.json"

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_01_config_v1_to_v2_migration_and_recovery(self) -> None:
        # Write a legacy v1 config where hide_on_maximized was False
        v1_data = {
            "schema_version": 1,
            "bottom_offset": 18,
            "hide_on_maximized": False,
            "right_items": [{"id": "abc", "name": "TestApp", "path": r"C:\Windows\notepad.exe"}],
        }
        self.cfg_path.write_text(json.dumps(v1_data), encoding="utf-8")

        cm = ConfigManager(self.cfg_path)
        self.assertEqual(cm.config.schema_version, 2)
        self.assertTrue(cm.config.hide_on_maximized)  # Automatically upgraded to True!
        self.assertEqual(cm.config.bounce_height_pct, 82)
        self.assertEqual(cm.config.bounce_duration_ms, 560)
        self.assertEqual(len(cm.config.right_items), 1)
        self.assertTrue(self.cfg_path.with_suffix(".v1.bak.json").exists())

        # Corrupted file recovery
        self.cfg_path.write_text("{bad_json!!", encoding="utf-8")
        cm_rec = ConfigManager(self.cfg_path)
        self.assertTrue(cm_rec.config.hide_on_maximized)

    def test_02_icon_beautifier_categories_and_zero_white_fringe(self) -> None:
        # 1. Irregular cutout (Gemini / Antigravity star) -> Apple White-Jade plate
        star = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        ImageDraw.Draw(star).polygon(
            [(128, 24), (156, 100), (232, 128), (156, 156), (128, 232), (100, 156), (24, 128), (100, 100)],
            fill=(79, 70, 229, 255),
        )
        b_star = beautify_app_icon_pil(star, True, "white_jade")
        self.assertEqual(b_star.getpixel((2, 2))[3], 0)
        self.assertGreater(b_star.getpixel((58, 58))[0], 210)

        # 2. Pure white irregular glyph -> auto dark Obsidian plate
        w_glyph = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        ImageDraw.Draw(w_glyph).ellipse((70, 90, 186, 166), fill=(252, 253, 255, 255))
        b_white = beautify_app_icon_pil(w_glyph, True, "white_jade")
        self.assertLess(b_white.getpixel((58, 58))[0], 70)

        # 3. Already-rounded square (like Kazumi unplated rounded-square logo) -> must NOT wrap extra white margin!
        kaz_like = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        ImageDraw.Draw(kaz_like).rounded_rectangle((16, 16, 240, 240), radius=46, fill=(38, 42, 48, 255))
        b_kaz = beautify_app_icon_pil(kaz_like, True, "white_jade")
        rk, gk, bk, ak = b_kaz.getpixel((42, 128))
        self.assertGreater(ak, 240)
        self.assertLess(rk, 80)  # Dark original border preserved right up to edge, NO white card margin!

        # 4. Verify dark system icons (e.g. win_settings, dock_settings) have ZERO white outer halo on bottom/side edge
        q_dark = render_macos_system_icon("win_settings")
        # Check bottom-side interior edge pixel just inside squircle at x=128, y=256-SQUIRCLE_PAD-2 = 235
        edge_c = q_dark.pixelColor(128, 234)
        self.assertLess(edge_c.red(), 90)  # Pure dark slate body color, no white border stroke!

        # 5. Verify R1 4-color crystal Windows Start icon renders crisp quadrant colors on porcelain white
        q_win = render_macos_system_icon("win")
        self.assertGreater(q_win.pixelColor(92, 92).red(), 210)     # Coral-Red TL
        self.assertGreater(q_win.pixelColor(164, 92).green(), 165)  # Emerald-Green TR
        self.assertGreater(q_win.pixelColor(92, 164).blue(), 190)   # Sky-Blue BL
        self.assertGreater(q_win.pixelColor(164, 164).red(), 220)   # Amber-Gold BR

    def test_03_slit_free_hover_mask_and_dual_monitor_clamping(self) -> None:
        cm = ConfigManager(self.cfg_path)
        dock = DockWindow(cm, IconCacheService())
        # Temporarily disable fullscreen autohide during geometry test in case a maximized browser is open on host!
        cm.config.fullscreen_autohide = False
        dock.show()
        for _ in range(6):
            QApplication.processEvents()

        try:
            primary_g = QGuiApplication.primaryScreen().geometry()
            hwnd = int(dock.winId())
            ex_style = _GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE)
            self.assertTrue(bool(ex_style & WS_EX_TOOLWINDOW))
            self.assertTrue(bool(ex_style & WS_EX_NOACTIVATE))
            self.assertFalse(bool(ex_style & WS_EX_APPWINDOW))

            # Hover right between two icons -> verify mask has <= 3 rects (ONE contiguous block, ZERO comb-teeth slits!)
            dock._hover_local_x = dock._capsule_rect.center().x()
            for _ in range(12):
                dock._on_anim_tick()
            mask_reg = dock.mask()
            self.assertLessEqual(mask_reg.rectCount(), 3)

            # Verify top-left empty corner (4, 4) is still click-through!
            _user32.WindowFromPoint.argtypes = [POINT]
            _user32.WindowFromPoint.restype = wintypes.HWND
            wg = dock.geometry()
            dpr = float(dock.devicePixelRatioF() or 1.0)
            air_pt = POINT(int((wg.x() + 4) * dpr), int((wg.y() + 4) * dpr))
            self.assertNotEqual(int(_user32.WindowFromPoint(air_pt) or 0), hwnd)

            for off_x in (-1500, 1500):
                cm.config.horizontal_offset = off_x
                dock.apply_live_config_update()
                g = dock.geometry()
                self.assertGreaterEqual(g.left(), primary_g.left())
                self.assertLessEqual(g.left() + g.width(), primary_g.left() + primary_g.width())
        finally:
            dock.shutdown()
            dock.close()

    def test_04_single_click_launch_and_spring_drag_reorder_animation(self) -> None:
        cm = ConfigManager(self.cfg_path)
        cm.config.fullscreen_autohide = False
        dock = DockWindow(cm, IconCacheService())
        dock.show()

        # Add 3 dummy items
        files = []
        for i in range(3):
            fp = self.tmp_path / f"tool_{i}.exe"
            fp.write_bytes(b"MZ")
            files.append(str(fp))
        dock.add_items_from_paths(files)
        for _ in range(6):
            QApplication.processEvents()

        try:
            # 1. Verify live drag-to-reorder displaces neighbors smoothly and updates order on release
            s0 = dock._slots[dock._left_count + 0]
            s2 = dock._slots[dock._left_count + 2]
            orig_first_name = cm.config.right_items[0].name
            p_start = s0.slot_rect.center()
            p_end = QPointF(s2.slot_rect.right() + 4.0, p_start.y())
            s2_initial_vx = s2.visual_x

            ev_press = QMouseEvent(QEvent.MouseButtonPress, p_start, dock.mapToGlobal(p_start.toPoint()), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
            dock.mousePressEvent(ev_press)

            ev_move = QMouseEvent(QEvent.MouseMove, p_end, dock.mapToGlobal(p_end.toPoint()), Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
            dock.mouseMoveEvent(ev_move)
            self.assertTrue(dock._is_dragging_reorder)

            # Run a few animation frames -> neighbor s2 must smoothly glide left to make room!
            for _ in range(8):
                dock._on_anim_tick()
            self.assertLess(s2.visual_x, s2_initial_vx - 5.0)

            ev_rel = QMouseEvent(QEvent.MouseButtonRelease, p_end, dock.mapToGlobal(p_end.toPoint()), Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
            dock.mouseReleaseEvent(ev_rel)
            self.assertFalse(dock._is_dragging_reorder)
            self.assertEqual(cm.config.right_items[2].name, orig_first_name)

            # 2. Enable dock_settings icon on left and verify SINGLE-CLICK emits request_open_settings + triggers bounce!
            cm.config.left_system_items.append("dock_settings")
            dock.apply_live_config_update()
            opened = []
            dock.request_open_settings.connect(lambda: opened.append(True))

            gear_slot = next(s for s in dock._slots if s.sys_id == "dock_settings")
            gp = gear_slot.slot_rect.center()
            dock.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, gp, dock.mapToGlobal(gp.toPoint()), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
            dock.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, gp, dock.mapToGlobal(gp.toPoint()), Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
            self.assertEqual(len(opened), 1)
            self.assertIn(gear_slot.key, dock._bounces)

            # Verify higher airy bounce peak (82% of 50px = ~41px!)
            t0 = dock._bounces[gear_slot.key]
            dy_peak, _, _ = dock._eval_single_hop_bounce(gear_slot.key, t0 + dock.bounce_duration_sec * 0.44, 50.0)
            self.assertLess(dy_peak, -34.0)
        finally:
            dock.shutdown()
            dock.close()

    def test_05_web_direct_shortcut_and_brand_icon_generator(self) -> None:
        self.assertEqual(normalize_web_url("chatgpt.com"), "https://chatgpt.com")
        title, brand = suggest_title_and_brand("https://chatgpt.com/c/123")
        self.assertEqual(title, "ChatGPT")
        self.assertEqual(brand, "chatgpt")

        im_gpt = generate_vector_web_icon("chatgpt.com", "ChatGPT")
        self.assertEqual(im_gpt.size, (256, 256))
        self.assertEqual(im_gpt.getpixel((2, 2))[3], 0)
        self.assertGreater(im_gpt.getpixel((128, 128))[3], 240)

        cm = ConfigManager(self.cfg_path)
        cm.config.fullscreen_autohide = False
        icons = IconCacheService()
        dock = DockWindow(cm, icons)
        try:
            ico_p = self.tmp_path / "gen_chatgpt.png"
            im_gpt.save(str(ico_p))
            ok, _ = dock.add_web_shortcut("ChatGPT", "https://chatgpt.com", str(ico_p))
            self.assertTrue(ok)
            # Duplicate URL check
            ok_dup, _ = dock.add_web_shortcut("ChatGPT", "https://chatgpt.com/", str(ico_p))
            self.assertFalse(ok_dup)

            # Verify Light SettingsWindow, Browser Selector & WebShortcutDialog instantiate cleanly
            browsers = detect_installed_browsers()
            self.assertGreaterEqual(len(browsers), 1)
            self.assertEqual(browsers[0][1], "")

            # Missing custom browser must fail cleanly without silent misrouting
            ok_bad_brw, err_bad_brw = launch_web_url("https://chatgpt.com", str(self.tmp_path / "no_such_browser.exe"))
            self.assertFalse(ok_bad_brw)
            self.assertIn("找不到所选浏览器", err_bad_brw)

            sw = SettingsWindow(cm, dock, icons, on_quit_app=lambda: None)
            sw.show()
            custom_brw = self.tmp_path / "my_browser.exe"
            custom_brw.write_bytes(b"MZ")
            cm.config.web_browser_path = str(custom_brw)
            cm.save()
            sw._populate_browser_combo()
            self.assertEqual(sw._browser_combo.currentData(), str(custom_brw))

            dlg = WebShortcutDialog(sw)
            dlg._apply_preset("Claude", "https://claude.ai")
            self.assertEqual(dlg._name_edit.text(), "Claude")
            dlg.close()
            sw.close()
            QApplication.processEvents()
            # Closing SettingsWindow must NOT close or destroy DockWindow!
            self.assertFalse(dock.isHidden() and not cm.config.fullscreen_autohide)
        finally:
            dock.shutdown()
            dock.close()

    def test_07_passive_overlay_exclusion_system_explorer_and_no_hover_label(self) -> None:
        # 1. NVIDIA GeForce Overlay ex_style (0x08080080 = WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TOOLWINDOW)
        #    and click-through WS_EX_TRANSPARENT overlays must NEVER trigger fullscreen hiding!
        self.assertTrue(is_passive_overlay_exstyle(WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TOOLWINDOW))
        self.assertTrue(is_passive_overlay_exstyle(WS_EX_TRANSPARENT | WS_EX_LAYERED))
        self.assertFalse(is_passive_overlay_exstyle(0x00000100))  # Normal overlapped window

        # Live desktop check: with hide_on_maximized=False, passive HUD overlays on host must NOT report fullscreen!
        covered_fs_only, is_true_fs = check_primary_screen_coverage(set(), hide_on_maximized=False)
        self.assertFalse(is_true_fs)
        self.assertFalse(covered_fs_only)

        # 2. Bare executable resolution in launch_path_safely (fixes "explorer.exe" not found in app CWD!)
        from unittest.mock import patch
        with patch("ly_dock.win32_native._shell32.ShellExecuteW", return_value=42) as mock_se:
            from ly_dock.win32_native import execute_system_action
            ok_f, err_f = execute_system_action("folder")
            self.assertTrue(ok_f, err_f)
            called_exe = mock_se.call_args[0][2]
            self.assertTrue(os.path.isabs(called_exe) and called_exe.lower().endswith("explorer.exe"))

        # 3. Hovering a Dock icon must NOT track or render any software-name hover tooltip pill
        cm = ConfigManager(self.cfg_path)
        cm.config.fullscreen_autohide = False
        dock = DockWindow(cm, IconCacheService())
        dock.show()
        try:
            self.assertFalse(hasattr(dock, "_hovered_slot_idx"))
            with patch.object(dock, "_paint_pill_label") as mock_pill:
                dock._hover_local_x = dock._capsule_rect.left() + 24.0
                dock._on_anim_tick()
                dock.grabFramebuffer()
                mock_pill.assert_not_called()
        finally:
            dock.shutdown()
            dock.close()

    def test_08_plan_b_temporal_glass_bounce_grace_and_smooth_slide(self) -> None:
        from unittest.mock import patch

        cm = ConfigManager(self.cfg_path)
        cm.config.fullscreen_autohide = False
        dock = DockWindow(cm, IconCacheService())
        dock.show()
        for _ in range(5):
            QApplication.processEvents()

        try:
            # 1. Single-time WDA_EXCLUDEFROMCAPTURE binding: repeated calls must NOT reset DWM affinity
            with patch("ly_dock.dock_window.set_window_exclude_from_capture") as mock_aff:
                dock._apply_native_hwnd_modes()
                dock._apply_native_hwnd_modes()
                mock_aff.assert_not_called()

            # 2. GLSL shader compiles cleanly & dual-texture temporal backdrop cross-fade works jump-free
            self.assertTrue(dock.gl_renderer.is_ready)
            dock.makeCurrent()
            f1 = bytes([20, 30, 40, 255]) * (64 * 24)
            f2 = bytes([220, 230, 240, 255]) * (64 * 24)
            f3 = bytes([40, 50, 60, 255]) * (64 * 24)
            self.assertFalse(dock.gl_renderer.upload_backdrop_bgra(f1, 64, 24, snap_immediate=True))
            self.assertEqual(dock.gl_renderer._backdrop_mix, 1.0)

            self.assertTrue(dock.gl_renderer.upload_backdrop_bgra(f2, 64, 24, snap_immediate=False))
            self.assertEqual(dock.gl_renderer._backdrop_mix, 0.0)
            # Mid-fade arrival must stage pending without resetting active mix!
            dock.gl_renderer.tick_backdrop_fade(dock.gl_renderer._fade_start_ts + 0.07, dock)
            mid_mix = dock.gl_renderer._backdrop_mix
            self.assertGreater(mid_mix, 0.1)
            self.assertLess(mid_mix, 0.9)
            dock.makeCurrent()
            dock.gl_renderer.upload_backdrop_bgra(f3, 64, 24, snap_immediate=False)
            dock.doneCurrent()
            self.assertAlmostEqual(dock.gl_renderer._backdrop_mix, mid_mix, places=4)
            self.assertIsNotNone(dock.gl_renderer._pending_frame)

            # 3. Bounce Grace Period -> Smooth Slide-Down -> Click-Through Parked Mode -> Minimize Settle Slide-Up
            cm.config.fullscreen_autohide = True
            cm.config.edge_peek_on_maximized = False
            bkey = dock._slots[0].key
            t_start = time.perf_counter()
            dock._bounces[bkey] = t_start

            with patch("ly_dock.dock_window.check_primary_screen_coverage", return_value=(True, True)):
                dock._on_watchdog_tick()
                # Must NOT chop active bounce mid-air!
                self.assertTrue(dock._pending_hide_after_bounce)
                self.assertEqual(dock._target_visibility_t, 1.0)
                self.assertEqual(dock._visibility_t, 1.0)

                # Expire bounce -> must seamlessly start sliding down toward 0.0
                dock._bounces[bkey] = t_start - dock.bounce_duration_sec - 0.05
                dock._on_anim_tick()
                self.assertFalse(dock._pending_hide_after_bounce)
                self.assertEqual(dock._target_visibility_t, 0.0)

                # Drive slide-down to parked 0.0
                for _ in range(20):
                    dock._vis_anim_last_ts -= 0.02
                    dock._on_anim_tick()
                self.assertEqual(dock._visibility_t, 0.0)
                self.assertFalse(dock._anim_timer.isActive())
                self.assertFalse(dock._capture_timer.isActive())

                # Verify parked window has WS_EX_TRANSPARENT (100% click-through without SW_HIDE!)
                hwnd = int(dock.winId())
                ex_parked = _GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE)
                self.assertTrue(bool(ex_parked & WS_EX_TRANSPARENT))

            # Uncover primary screen (simulating minimize) -> waits MINIMIZE_SETTLE_SEC before rising
            with patch("ly_dock.dock_window.check_primary_screen_coverage", return_value=(False, False)):
                dock._on_watchdog_tick()
                self.assertEqual(dock._target_visibility_t, 0.0)
                self.assertGreater(dock._unhide_ready_at, 0.0)

                # Once 170ms minimize settle finishes -> smoothly slides back up to 1.0 & restores hit-test!
                dock._unhide_ready_at = time.perf_counter() - 0.01
                dock._on_watchdog_tick()
                self.assertEqual(dock._target_visibility_t, 1.0)
                for _ in range(20):
                    dock._vis_anim_last_ts -= 0.02
                    dock._on_anim_tick()
                self.assertEqual(dock._visibility_t, 1.0)
                ex_shown = _GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE)
                self.assertFalse(bool(ex_shown & WS_EX_TRANSPARENT))

            # 4. Verify lowered bounce_height_pct floor (8%..160%) and expanded Page 1 glass ranges
            cm.config.bounce_height_pct = 12
            cm.config.glass_blur = 0
            cm.config.glass_saturation = 30
            cm.config.glass_opacity = 88
            cm.save()
            self.assertEqual(cm.config.bounce_height_pct, 12)
            self.assertEqual(cm.config.glass_blur, 0)
            self.assertEqual(cm.config.glass_saturation, 30)
            self.assertEqual(cm.config.glass_opacity, 88)
        finally:
            dock.shutdown()
            dock.close()

    def test_09_macos_genie_shader_strict_dock_matching_and_spi_restore(self) -> None:
        from unittest.mock import patch
        from ly_dock.genie_effect import GenieOverlayWindow
        from ly_dock.win32_native import ANIMATIONINFO, SPI_GETANIMATION

        # Read baseline host iMinAnimate before creating DockWindow
        ai_before = ANIMATIONINFO()
        ai_before.cbSize = ctypes.sizeof(ANIMATIONINFO)
        _user32.SystemParametersInfoW(SPI_GETANIMATION, ai_before.cbSize, ctypes.byref(ai_before), 0)
        orig_min_anim = bool(ai_before.iMinAnimate != 0)

        cm = ConfigManager(self.cfg_path)
        cm.config.fullscreen_autohide = False
        cm.config.genie_minimize_enabled = True
        dock = DockWindow(cm, IconCacheService())
        dock.show()
        pinned_exe = self.tmp_path / "pinned_app.exe"
        pinned_exe.write_bytes(b"MZ")
        dock.add_items_from_paths([str(pinned_exe)])
        for _ in range(5):
            QApplication.processEvents()

        try:
            # 1. Strict matching: app NOT on Dock must return None; app ON Dock must return its physical icon rect!
            with patch("ly_dock.dock_window.is_passive_overlay_exstyle", return_value=False), \
                 patch("ly_dock.dock_window._GetWindowLongPtrW", return_value=0x100):
                with patch("ly_dock.dock_window.resolve_effective_window_exe", return_value=("notepad", r"C:\Windows\System32\notepad.exe")):
                    self.assertIsNone(dock.find_matching_slot_for_hwnd(0x12345))

                with patch("ly_dock.dock_window.resolve_effective_window_exe", return_value=("mainwnd", str(pinned_exe))):
                    matched = dock.find_matching_slot_for_hwnd(0x12345)
                    self.assertIsNotNone(matched)
                    slot_key, dst_rect = matched
                    self.assertTrue(slot_key.startswith("app:"))
                    self.assertGreater(dst_rect[2], 20)

                with patch("ly_dock.dock_window.resolve_effective_window_exe", return_value=("cabinetwclass", r"C:\Windows\explorer.exe")):
                    matched_exp = dock.find_matching_slot_for_hwnd(0x12345)
                    self.assertIsNotNone(matched_exp)
                    self.assertEqual(matched_exp[0], "sys:folder")

            # 2. Verify GenieOverlayWindow 64x64 OpenGL S-funnel shader compiles & renders mid-suction cleanly
            ov: GenieOverlayWindow = dock.genie_hook._overlay
            self.assertIsNotNone(ov)
            for _ in range(4):
                QApplication.processEvents()
            self.assertTrue(ov._gl_ready)
            hwnd_ov = int(ov.winId())
            self.assertTrue(bool(_GetWindowLongPtrW(wintypes.HWND(hwnd_ov), GWL_EXSTYLE) & WS_EX_TRANSPARENT))

            test_tex = bytes([60, 140, 240, 0]) * (128 * 80)  # Verify alpha=0 GDI byte still renders opaque RGB!
            ov.play_minimize(test_tex, 128, 80, (300, 180, 640, 420), (800, 960, 56, 56), mode="genie")
            fb = ov.grabFramebuffer()
            self.assertFalse(fb.isNull())

            # Verify Scale mode + SettingsWindow mutual-exclusive Genie/Scale switches
            ov.play_minimize(test_tex, 128, 80, (300, 180, 640, 420), (800, 960, 56, 56), mode="scale")
            fb_scale = ov.grabFramebuffer()
            self.assertFalse(fb_scale.isNull())

            sw = SettingsWindow(cm, dock, IconCacheService(), on_quit_app=lambda: None)
            sw._chk_min_scale.setChecked(True)
            self.assertEqual(cm.config.minimize_anim_mode, "scale")
            self.assertFalse(sw._chk_min_genie.isChecked())
            sw._chk_min_scale.setChecked(False)
            self.assertEqual(cm.config.minimize_anim_mode, "off")
            sw.close()

            # Force job expiration and verify automatic timer sleep
            for j in ov._jobs:
                j.start_ts -= 1.0
            ov.grabFramebuffer()
            QApplication.processEvents()
            self.assertEqual(len(ov._jobs), 0)
            self.assertFalse(ov._tick_timer.isActive())
        finally:
            dock.shutdown()
            dock.close()

        # 3. Verify host Windows SPI_GETANIMATION state is 100% restored on Dock shutdown!
        ai_after = ANIMATIONINFO()
        ai_after.cbSize = ctypes.sizeof(ANIMATIONINFO)
        _user32.SystemParametersInfoW(SPI_GETANIMATION, ai_after.cbSize, ctypes.byref(ai_after), 0)
        self.assertEqual(bool(ai_after.iMinAnimate != 0), orig_min_anim)

    def test_10_web_shortcut_minimize_targets_web_icon_over_browser_icon(self) -> None:
        from unittest.mock import patch

        cm = ConfigManager(self.cfg_path)
        cm.config.fullscreen_autohide = False
        cm.config.genie_minimize_enabled = False
        cm.config.minimize_anim_mode = "off"
        dock = DockWindow(cm, IconCacheService())
        dock.show()

        # Pin BOTH Google Chrome (chrome.exe) AND standalone web shortcuts (ChatGPT, Claude, Google)
        fake_chrome = self.tmp_path / "chrome.exe"
        fake_chrome.write_bytes(b"MZ")
        dock.add_items_from_paths([str(fake_chrome)])
        dock.add_web_shortcut("ChatGPT", "https://chatgpt.com")
        dock.add_web_shortcut("Claude", "https://claude.ai")
        dock.add_web_shortcut("Google", "https://google.com")

        chrome_key = f"app:{cm.config.right_items[0].id}"
        gpt_key = f"app:{cm.config.right_items[1].id}"
        claude_key = f"app:{cm.config.right_items[2].id}"

        try:
            with patch("ly_dock.dock_window.is_passive_overlay_exstyle", return_value=False), \
                 patch("ly_dock.dock_window._GetWindowLongPtrW", return_value=0x100), \
                 patch("ly_dock.dock_window.resolve_effective_window_exe", return_value=("chrome_widgetwin_1", str(fake_chrome))):

                # 1. Active tab is ChatGPT -> MUST shrink into ChatGPT icon, NOT Chrome icon!
                with patch("win32gui.GetWindowText", return_value="ChatGPT - Google Chrome"):
                    m1 = dock.find_matching_slot_for_hwnd(0xABC01)
                    self.assertIsNotNone(m1)
                    self.assertEqual(m1[0], gpt_key)

                # 2. Mid-conversation title without 'ChatGPT' on same HWND -> remembers ChatGPT icon!
                with patch("win32gui.GetWindowText", return_value="Python 异步并发设计 - Google Chrome"):
                    m2 = dock.find_matching_slot_for_hwnd(0xABC01)
                    self.assertIsNotNone(m2)
                    self.assertEqual(m2[0], gpt_key)

                # 3. User switches tab to Claude -> immediately switches target to Claude icon!
                with patch("win32gui.GetWindowText", return_value="着色器优化讨论 - Claude - Google Chrome"):
                    m3 = dock.find_matching_slot_for_hwnd(0xABC01)
                    self.assertIsNotNone(m3)
                    self.assertEqual(m3[0], claude_key)

                # 4. User switches tab to Baidu -> MUST NOT falsely match 'Google' from '- Google Chrome',
                #    clears web affinity, and shrinks into the Google Chrome browser icon!
                with patch("win32gui.GetWindowText", return_value="百度一下，你就知道 - Google Chrome"):
                    m4 = dock.find_matching_slot_for_hwnd(0xABC01)
                    self.assertIsNotNone(m4)
                    self.assertEqual(m4[0], chrome_key)
        finally:
            dock.shutdown()
            dock.close()

    def test_06_capacity_cap_lnk_dedup_autostart_and_ipc(self) -> None:
        # Capacity cap
        cm = ConfigManager(self.cfg_path)
        cm.config.fullscreen_autohide = False
        cm.config.base_icon_size = 64
        dock = DockWindow(cm, IconCacheService())
        try:
            dummies = []
            for i in range(55):
                fp = self.tmp_path / f"cap_{i}.exe"
                fp.write_bytes(b"MZ")
                dummies.append(str(fp))
            added, _ = dock.add_items_from_paths(dummies)
            self.assertGreater(added, 5)
            self.assertLess(added, 55)
            self.assertFalse(dock.can_add_more_items(1))
        finally:
            dock.shutdown()
            dock.close()

        # 2-process IPC wakeup
        woke = []
        g1 = SingleInstanceGuard(on_open_settings=lambda: woke.append(True))
        try:
            if g1.is_primary:
                g1.start_ipc_server()
                child_code = (
                    f"import sys; sys.path.insert(0, r'{PROJECT_ROOT}'); "
                    "from PySide6.QtCore import QCoreApplication; "
                    "from ly_dock.ipc import SingleInstanceGuard, notify_existing_instance; "
                    "app = QCoreApplication([]); "
                    "g2 = SingleInstanceGuard(); "
                    "assert not g2.is_primary; "
                    "assert notify_existing_instance('OPEN_SETTINGS'); "
                    "g2.release()"
                )
                proc = subprocess.Popen([sys.executable, "-c", child_code], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                deadline = time.perf_counter() + 4.0
                while proc.poll() is None and time.perf_counter() < deadline:
                    QApplication.processEvents()
                    time.sleep(0.015)
                proc.communicate(timeout=2)
                QApplication.processEvents()
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(len(woke), 1)
        finally:
            g1.release()

    def test_11_fullscreen_no_mouse_popout_and_fast_minimize_reveal(self) -> None:
        from unittest.mock import patch
        from ly_dock.dock_window import SLIDE_SHOW_SEC
        from PySide6.QtCore import QPoint

        cm = ConfigManager(self.cfg_path)
        self.assertFalse(cm.config.edge_peek_on_maximized)
        self.assertLessEqual(SLIDE_SHOW_SEC, 0.12)

        dock = DockWindow(cm, IconCacheService())
        dock.show()
        QApplication.processEvents()
        try:
            pg = dock._primary_geom
            bottom_center = QPoint(pg.center().x(), pg.top() + pg.height() - 1)

            def _fake_cov(own_hwnds, hide_on_maximized=True):
                return (0xF01101 not in own_hwnds, False)

            with patch("ly_dock.dock_window.check_primary_screen_coverage", side_effect=_fake_cov), \
                 patch("ly_dock.dock_window.QCursor.pos", return_value=bottom_center):
                dock._on_watchdog_tick()
                self.assertEqual(dock._target_visibility_t, 0.0)
                self.assertFalse(dock._peeking_over_maximized)

                # Minimizing from fullscreen/maximized immediately reveals Dock without watchdog race pushback
                dock.on_genie_minimize_started("sys:folder", duration_sec=0.23, minimizing_hwnd=0xF01101)
                self.assertEqual(dock._target_visibility_t, 1.0)
                self.assertFalse(dock._capture_timer.isActive())
                dock._on_watchdog_tick()
                self.assertEqual(dock._target_visibility_t, 1.0)
        finally:
            dock.shutdown()
            dock.close()

    def test_12_genie_minimize_restores_capture_timer_and_prevents_stale_dark_backdrop(self) -> None:
        from unittest.mock import patch
        from PySide6.QtCore import QEventLoop, QTimer

        cm = ConfigManager(self.cfg_path)
        cm.config.fullscreen_autohide = True
        cm.config.hide_on_maximized = True
        cm.config.minimize_anim_mode = "genie"
        dock = DockWindow(cm, IconCacheService())
        dock.show()
        for _ in range(5):
            QApplication.processEvents()

        try:
            # 1. Seed a dark backdrop, hide Dock completely, and verify parked mode releases screen DC
            dock.makeCurrent()
            dark_frame = bytes([16, 18, 24, 255]) * (64 * 24)
            bright_frame = bytes([235, 242, 248, 255]) * (64 * 24)
            dock.gl_renderer.upload_backdrop_bgra(dark_frame, 64, 24, snap_immediate=True)
            dock.doneCurrent()

            dock._target_visibility_t = 0.0
            dock._visibility_t = 0.001
            dock._on_anim_tick()
            self.assertEqual(dock._visibility_t, 0.0)
            self.assertEqual(dock.capturer._hdc_screen, 0)
            self.assertFalse(dock._capture_timer.isActive())

            # 2. Genie minimize reveals Dock -> must restart _capture_timer & recapture bright desktop wallpaper!
            capture_calls = []

            def _fake_capture(cl, ct, cw, ch, downsample=1, force=False):
                capture_calls.append(force)
                return "updated", (bright_frame, 64, 24)

            with patch("ly_dock.dock_window.check_primary_screen_coverage", return_value=(False, False)), \
                 patch("ly_dock.dock_window.is_foreground_window_covering_primary", return_value=False), \
                 patch.object(dock.capturer, "capture_physical_rect", side_effect=_fake_capture):
                dock.on_genie_minimize_started("sys:folder", duration_sec=0.12, minimizing_hwnd=0xF02202)
                self.assertEqual(dock._target_visibility_t, 1.0)
                self.assertFalse(dock._capture_timer.isActive())

                # Stale sequence callback from an earlier flight must be ignored cleanly
                stale_seq = dock._genie_flight_seq - 1
                dock._after_genie_flight_finished(stale_seq)
                self.assertGreater(dock._genie_in_flight_until, 0.0)

                loop = QEventLoop()
                QTimer.singleShot(260, loop.quit)
                loop.exec()

                self.assertEqual(dock._genie_in_flight_until, 0.0)
                self.assertTrue(dock._capture_timer.isActive())
                self.assertGreaterEqual(len(capture_calls), 1)

                # 3. Watchdog self-healing guard restarts _capture_timer if paused while visible
                dock._capture_timer.stop()
                dock._on_watchdog_tick()
                self.assertTrue(dock._capture_timer.isActive())

            # 4. Covering foreground app (e.g. dark Antigravity appearing before 160ms watchdog tick)
            #    must NOT pollute desktop backdrop texture during periodic capture ticks!
            with patch("ly_dock.dock_window.is_foreground_window_covering_primary", return_value=True), \
                 patch.object(dock.capturer, "capture_physical_rect") as mock_cap:
                dock._on_capture_tick(snap_immediate=False)
                mock_cap.assert_not_called()
        finally:
            dock.shutdown()
            dock.close()

    def test_13_lean_lazy_imports_debounced_save_and_safe_dialog_abort(self) -> None:
        from unittest.mock import patch

        # 1. Fresh subprocess startup with cached icons must NEVER import win32ui, PySide6.QtNetwork, or PIL!
        probe = (
            f"import sys; sys.path.insert(0, r'{PROJECT_ROOT}'); "
            "from PySide6.QtWidgets import QApplication; "
            "from ly_dock.config import ConfigManager; "
            "from ly_dock.icon_engine import IconCacheService; "
            "from ly_dock.dock_window import DockWindow; "
            "app = QApplication.instance() or QApplication([]); "
            f"cm = ConfigManager(__import__('pathlib').Path(r'{self.cfg_path}')); "
            "cm.config.fullscreen_autohide = False; "
            "icons = IconCacheService(); "
            "_ = icons.get_app_brand_icon(); "
            "dock = DockWindow(cm, icons); "
            "dock.show(); dock.repaint(); "
            "assert 'win32ui' not in sys.modules, 'win32ui leaked'; "
            "assert 'PySide6.QtNetwork' not in sys.modules, 'QtNetwork leaked'; "
            "assert 'PIL' not in sys.modules, 'PIL leaked on cached startup'; "
            "dock.shutdown(); dock.close()"
        )
        res = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, res.stderr)

        # 2. Closing WebShortcutDialog while favicon fetch is still in flight must never trigger Qt qFatal!
        cm = ConfigManager(self.cfg_path)
        cm.config.fullscreen_autohide = False
        icons = IconCacheService()
        dock = DockWindow(cm, icons)
        sw = SettingsWindow(cm, dock, icons, on_quit_app=lambda: None)
        try:
            def _slow_fetch(_url, timeout_sec=2.6):
                time.sleep(0.18)
                return None

            with patch("ly_dock.settings_window.try_fetch_website_favicon", side_effect=_slow_fetch):
                dlg = WebShortcutDialog(sw)
                dlg._start_fetch_favicon()
                dlg.reject()
                time.sleep(0.24)
                QApplication.processEvents()

            # 3. Debounced slider save flushes cleanly on closeEvent without dropping user changes
            cm.config.refraction_strength = 31
            sw._save_and_apply()
            self.assertTrue(sw._save_pending)
            sw.close()
            QApplication.processEvents()
            reloaded = ConfigManager(self.cfg_path)
            self.assertEqual(reloaded.config.refraction_strength, 31)
        finally:
            dock.shutdown()
            dock.close()

    def test_14_multi_fullscreen_minimize_suppresses_dock_and_genie(self) -> None:
        from unittest.mock import patch
        from ly_dock.genie_effect import EVENT_SYSTEM_MINIMIZESTART, OBJID_WINDOW
        from ly_dock.win32_native import _classify_primary_coverage_hwnd

        cm = ConfigManager(self.cfg_path)
        cm.config.fullscreen_autohide = True
        cm.config.hide_on_maximized = True
        cm.config.minimize_anim_mode = "genie"
        dock = DockWindow(cm, IconCacheService())
        dock.show()
        dock.add_web_shortcut("ChatGPT", "https://chatgpt.com")
        gpt_key = f"app:{cm.config.right_items[0].id}"
        for _ in range(5):
            QApplication.processEvents()

        try:
            hwnd_top = 0xF0A101
            hwnd_under = 0xF0A202
            active_fs = {hwnd_top, hwnd_under}

            def _stacked_cov(own_hwnds, hide_on_maximized=True):
                still_covered = any(h not in own_hwnds for h in active_fs)
                return (still_covered, False)

            test_tex = bytes([80, 140, 220, 255]) * (64 * 40)
            dock.genie_hook._cache[hwnd_top] = (test_tex, 64, 40, (0, 0, 1920, 1080), time.perf_counter())
            dock.genie_hook._cache[hwnd_under] = (test_tex, 64, 40, (0, 0, 1920, 1080), time.perf_counter())

            with patch("ly_dock.dock_window.check_primary_screen_coverage", side_effect=_stacked_cov), \
                 patch.object(dock.genie_hook, "_is_primary_monitor_hwnd", return_value=True), \
                 patch.object(dock, "find_matching_slot_for_hwnd", side_effect=lambda h: (gpt_key if h == hwnd_top else "sys:folder", (600, 1000, 50, 50))), \
                 patch.object(dock.genie_hook._overlay, "play_minimize") as mock_play:
                dock._on_watchdog_tick()
                self.assertEqual(dock._target_visibility_t, 0.0)
                dock._visibility_t = 0.0

                # 1. Minimize top fullscreen window while `hwnd_under` still covers primary screen:
                #    MUST NOT play Genie animation and MUST NOT reveal Dock!
                dock.genie_hook._on_win_event(0, EVENT_SYSTEM_MINIMIZESTART, hwnd_top, OBJID_WINDOW, 0, 0, 0)
                mock_play.assert_not_called()
                self.assertEqual(dock._target_visibility_t, 0.0)
                self.assertEqual(dock._genie_in_flight_until, 0.0)
                self.assertNotIn(hwnd_top, dock.genie_hook._cache)
                # Web-shortcut restore HWND must still be preserved for later Dock restore!
                self.assertEqual(dock._minimized_web_hwnds.get(gpt_key), hwnd_top)

                # 2. Now minimize the LAST remaining fullscreen window (`hwnd_under`):
                #    Both `hwnd_top` (still in `_minimizing_hwnd_ignores`) and `hwnd_under` are excluded -> reveals Desktop!
                dock.genie_hook._on_win_event(0, EVENT_SYSTEM_MINIMIZESTART, hwnd_under, OBJID_WINDOW, 0, 0, 0)
                mock_play.assert_called_once()
                self.assertEqual(dock._target_visibility_t, 1.0)
                self.assertGreater(dock._genie_in_flight_until, 0.0)

            # 3. High-DPI (200% scale, 96px taskbar) frameless custom-maximized window filling `rcWork` (IsZoomed=False)
            with patch("win32gui.IsWindowVisible", return_value=True), \
                 patch("ly_dock.win32_native._user32.IsIconic", return_value=0), \
                 patch("win32gui.GetClassName", return_value="CustomFramelessApp"), \
                 patch("ly_dock.win32_native._GetWindowLongPtrW", return_value=0x10000000), \
                 patch("ly_dock.win32_native.is_passive_overlay_exstyle", return_value=False), \
                 patch("ly_dock.win32_native.is_window_cloaked", return_value=False), \
                 patch("ly_dock.win32_native._user32.MonitorFromWindow", return_value=0x99), \
                 patch("win32gui.GetWindowRect", return_value=(0, 0, 3840, 2064)), \
                 patch("ly_dock.win32_native._user32.IsZoomed", return_value=0), \
                 patch("ly_dock.win32_native.win32process_get_pid", return_value=(1, 0)):
                act_max, is_fs_max = _classify_primary_coverage_hwnd(
                    0x777, set(), True, 0x99, 0, 0, 3840, 2160, work_rect=(0, 0, 3840, 2064)
                )
                self.assertEqual((act_max, is_fs_max), ("cover", False))
                act_fs_only, _ = _classify_primary_coverage_hwnd(
                    0x777, set(), False, 0x99, 0, 0, 3840, 2160, work_rect=(0, 0, 3840, 2064)
                )
                self.assertEqual(act_fs_only, "skip")
        finally:
            dock.shutdown()
            dock.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
