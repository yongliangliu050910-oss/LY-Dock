"""LY-Dock Application Entrypoint.

Features:
- Safe `--noconsole` stream redirection & crash logging (`user_data/logs/crash.log`)
- Per-Monitor DPI V2 awareness & 8-bit translucent OpenGL surface configuration
- Single-instance kernel mutex + IPC wake-up:
  * 1st launch -> runs low-power Liquid Glass Dock on Primary Monitor
  * 2nd launch (user re-opens `LY-Dock.exe`) -> pops open Preferences Settings UI on running instance!
- Self-healing startup registry path when portable `.exe` folder is moved
- On-demand Preferences UI (`WA_DeleteOnClose`) so idle background RAM stays minimal
"""

from __future__ import annotations

import gc
import io
import os
import sys
import traceback
from datetime import datetime
from typing import Optional

from ly_dock.config import ConfigManager, get_log_dir
from ly_dock.win32_native import enable_per_monitor_dpi_awareness, heal_autostart_path_if_needed
from version import APP_DISPLAY_NAME, APP_VERSION


def _setup_safe_streams_and_crash_hook() -> None:
    """Prevent PyInstaller `--noconsole` crashes when `sys.stdout` / `sys.stderr` are None."""
    if sys.stdout is None:
        sys.stdout = io.StringIO()
    if sys.stderr is None:
        sys.stderr = io.StringIO()

    def _excepthook(exc_type, exc_value, exc_tb) -> None:
        try:
            log_file = get_log_dir() / "crash.log"
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            text = f"\n[{stamp}] {APP_DISPLAY_NAME} v{APP_VERSION} Unhandled Exception:\n" + "".join(
                traceback.format_exception(exc_type, exc_value, exc_tb)
            )
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(text)
        except Exception:
            pass

    sys.excepthook = _excepthook


class LYDockApplicationController:
    """Coordinates DockWindow, on-demand SettingsWindow, SingleInstance IPC, and Tray icon."""

    def __init__(self, app, guard) -> None:
        from PySide6.QtGui import QAction, QIcon, QPixmap
        from PySide6.QtWidgets import QMenu, QSystemTrayIcon

        from ly_dock.dock_window import DockWindow
        from ly_dock.icon_engine import IconCacheService

        self.app = app
        self.guard = guard
        self.cfg_mgr = ConfigManager()
        heal_autostart_path_if_needed(self.cfg_mgr.config.auto_start)

        self.icons = IconCacheService()
        self.dock = DockWindow(self.cfg_mgr, self.icons)
        self.dock.request_open_settings.connect(self.open_settings)
        self._settings_win = None

        # Lightweight optional system tray icon & unified app window icon
        brand_icon = QIcon(QPixmap.fromImage(self.icons.get_app_brand_icon()))
        self.app.setWindowIcon(brand_icon)
        self._tray = QSystemTrayIcon(self.app)
        self._tray.setIcon(brand_icon)
        self._tray.setToolTip(f"{APP_DISPLAY_NAME} v{APP_VERSION}（单击打开偏好设置）")

        tray_menu = QMenu()
        act_open = QAction("打开 LY-Dock 偏好设置", tray_menu)
        act_open.triggered.connect(self.open_settings)
        act_quit = QAction("退出 LY-Dock", tray_menu)
        act_quit.triggered.connect(self.quit_application)
        tray_menu.addAction(act_open)
        tray_menu.addSeparator()
        tray_menu.addAction(act_quit)
        self._tray.setContextMenu(tray_menu)
        self._tray.activated.connect(self._on_tray_activated)
        self.set_tray_visible(self.cfg_mgr.config.show_tray_icon)

        self.guard.set_open_settings_callback(self.open_settings)
        self.guard.start_ipc_server()

    def _on_tray_activated(self, reason) -> None:
        from PySide6.QtWidgets import QSystemTrayIcon

        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.open_settings()

    def set_tray_visible(self, visible: bool) -> None:
        from PySide6.QtWidgets import QSystemTrayIcon

        if QSystemTrayIcon.isSystemTrayAvailable():
            self._tray.setVisible(bool(visible))

    def open_settings(self) -> None:
        from ly_dock.settings_window import SettingsWindow

        if self._settings_win is not None:
            try:
                self._settings_win.showNormal()
                self._settings_win.raise_()
                self._settings_win.activateWindow()
                return
            except RuntimeError:
                self._settings_win = None

        win = SettingsWindow(
            cfg_mgr=self.cfg_mgr,
            dock=self.dock,
            icons=self.icons,
            on_quit_app=self.quit_application,
            on_tray_toggled=self.set_tray_visible,
        )
        win.destroyed.connect(self._on_settings_destroyed)
        self._settings_win = win
        win.show()
        win.raise_()
        win.activateWindow()

    def _on_settings_destroyed(self, _obj=None) -> None:
        self._settings_win = None
        gc.collect()

    def start(self, open_settings_initially: bool = False) -> None:
        self.dock.show()
        self.dock.repaint()
        if open_settings_initially:
            self.open_settings()

    def quit_application(self) -> None:
        try:
            if self._settings_win is not None:
                self._settings_win.close()
                self._settings_win = None
        except Exception:
            pass
        try:
            self._tray.hide()
        except Exception:
            pass
        self.dock.shutdown()
        self.dock.close()
        self.guard.release()
        self.app.quit()


def main(argv: Optional[list[str]] = None) -> int:
    _setup_safe_streams_and_crash_hook()
    enable_per_monitor_dpi_awareness()

    args = argv if argv is not None else sys.argv[1:]

    from ly_dock.ipc import SingleInstanceGuard, notify_existing_instance

    guard = SingleInstanceGuard()
    if not guard.is_primary:
        # Already running -> wake up existing instance's Preferences Settings UI without loading Qt!
        notify_existing_instance("OPEN_SETTINGS")
        guard.release()
        return 0

    from PySide6.QtGui import QSurfaceFormat
    from PySide6.QtWidgets import QApplication

    fmt = QSurfaceFormat()
    fmt.setAlphaBufferSize(8)
    fmt.setSwapBehavior(QSurfaceFormat.DoubleBuffer)
    QSurfaceFormat.setDefaultFormat(fmt)

    app = QApplication(sys.argv)
    app.setApplicationName("LY-Dock")
    app.setApplicationVersion(APP_VERSION)
    # Critical: closing on-demand SettingsWindow must NOT terminate background Dock!
    app.setQuitOnLastWindowClosed(False)

    controller = LYDockApplicationController(app, guard)
    want_settings = ("--settings" in args)
    controller.start(open_settings_initially=want_settings)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
