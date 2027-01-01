"""Apple macOS Sequoia Light-Theme Preferences Center & Direct-Web-Shortcut Builder."""

from __future__ import annotations

import os
from pathlib import Path
import threading
from typing import TYPE_CHECKING, Callable, List, Optional, Tuple
import uuid

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QFont, QGuiApplication, QIcon, QPixmap

if TYPE_CHECKING:
    from PIL import Image
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ly_dock.config import VALID_SYSTEM_IDS, ConfigManager, get_data_dir, get_web_icons_dir
from ly_dock.dock_window import DockWindow
from ly_dock.icon_engine import SYSTEM_ITEM_LABELS, IconCacheService, beautify_app_icon_pil, pil_to_qimage
from ly_dock.web_icon_gen import (
    APPLE_GRADIENT_PALETTES,
    generate_vector_web_icon,
    normalize_web_url,
    suggest_title_and_brand,
    try_fetch_website_favicon,
)
from ly_dock.win32_native import (
    detect_installed_browsers,
    launch_path_safely,
    resolve_shortcut_or_file,
    set_autostart_enabled,
    supports_exclude_from_capture,
)
from version import APP_DISPLAY_NAME, APP_VERSION

# Crisp Apple macOS Sequoia Light StyleSheet (using valid Qt `[role="..."]` attribute selectors!)
LIGHT_MACOS_QSS = """
QWidget#SettingsRoot, QDialog#WebAddDialog {
    background-color: #F5F5F7;
    color: #18181B;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QWidget#ScrollPage {
    background-color: transparent;
}
QFrame#SidebarFrame {
    background-color: #EAEAEF;
    border-right: 1px solid #D4D4DC;
}
QLabel {
    color: #18181B;
    background: transparent;
}
QLabel[role="section"] {
    font-size: 17px;
    font-weight: 700;
    color: #0F172A;
}
QLabel[role="title"] {
    font-size: 13px;
    font-weight: 600;
    color: #18181B;
}
QLabel[role="hint"] {
    font-size: 12px;
    color: #52525B;
}
QFrame[role="card"] {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 11px;
}
QPushButton[role="nav"] {
    text-align: left;
    padding: 9px 14px;
    border-radius: 8px;
    border: none;
    background-color: transparent;
    color: #27272A;
    font-size: 13px;
    font-weight: 500;
}
QPushButton[role="nav"]:hover {
    background-color: #DCDCE4;
    color: #0F172A;
}
QPushButton[role="nav"][active="true"] {
    background-color: #007AFF;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton[role="primary"] {
    background-color: #007AFF;
    color: #FFFFFF;
    border: none;
    border-radius: 7px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton[role="primary"]:hover {
    background-color: #0062CC;
}
QPushButton[role="accent"] {
    background-color: #0D9488;
    color: #FFFFFF;
    border: none;
    border-radius: 7px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton[role="accent"]:hover {
    background-color: #0F766E;
}
QPushButton[role="secondary"] {
    background-color: #F1F5F9;
    color: #1E293B;
    border: 1px solid #CBD5E1;
    border-radius: 7px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton[role="secondary"]:hover {
    background-color: #E2E8F0;
    color: #0F172A;
}
QPushButton[role="secondary"]:disabled {
    background-color: #F8FAFC;
    color: #94A3B8;
    border: 1px solid #E2E8F0;
}
QPushButton[role="pill"] {
    background-color: #EEF2FF;
    color: #3730A3;
    border: 1px solid #C7D2FE;
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton[role="pill"]:hover {
    background-color: #E0E7FF;
}
QPushButton[role="danger"] {
    background-color: #E11D48;
    color: #FFFFFF;
    border: none;
    border-radius: 7px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton[role="danger"]:hover {
    background-color: #BE123C;
}
QCheckBox {
    color: #18181B;
    spacing: 8px;
    font-size: 13px;
}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 5px 8px;
    selection-background-color: #007AFF;
    selection-color: #FFFFFF;
}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {
    border: 1px solid #007AFF;
}
QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    selection-background-color: #007AFF;
    selection-color: #FFFFFF;
}
QSlider::groove:horizontal {
    height: 5px;
    background: #CBD5E1;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: #007AFF;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #FFFFFF;
    border: 1px solid #94A3B8;
    width: 15px;
    height: 15px;
    margin: -6px 0;
    border-radius: 8px;
}
QListWidget {
    background-color: #F8FAFC;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 9px;
    padding: 5px;
    outline: none;
    font-size: 13px;
}
QListWidget::item {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #E2E8F0;
    border-radius: 7px;
    padding: 6px 8px;
    margin-bottom: 4px;
}
QListWidget::item:hover {
    background-color: #F1F5F9;
}
QListWidget::item:selected {
    background-color: #DBEAFE;
    color: #0C4A6E;
    border: 1px solid #38BDF8;
}
QProgressBar {
    background-color: #E2E8F0;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    text-align: center;
    color: #0F172A;
    font-weight: 600;
    height: 18px;
    font-size: 11px;
}
QProgressBar::chunk {
    background-color: #007AFF;
    border-radius: 5px;
}
QScrollArea { border: none; background: transparent; }
"""


def _make_btn(text: str, role: str, on_click: Callable) -> QPushButton:
    b = QPushButton(text)
    b.setProperty("role", role)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(on_click)
    return b


def _make_chk(text: str, checked: bool, on_toggle: Optional[Callable[[bool], None]] = None, style: str = "") -> QCheckBox:
    c = QCheckBox(text)
    c.setChecked(checked)
    if style:
        c.setStyleSheet(style)
    if on_toggle is not None:
        c.toggled.connect(on_toggle)
    return c


class WebShortcutDialog(QDialog):
    """Modal builder for adding a click-direct webpage shortcut with auto-generated or live-fetched icon."""

    _favicon_ready = Signal(object)

    def __init__(self, parent: QWidget, plate_style: str = "white_jade") -> None:
        super().__init__(parent)
        self.setObjectName("WebAddDialog")
        self.setWindowTitle("添加直达网页到 Dock 栏")
        self.setModal(True)
        self.resize(520, 390)
        self.setStyleSheet(LIGHT_MACOS_QSS)

        self._plate_style = plate_style
        self._palette_cycle: Optional[int] = None
        self._title_manually_edited: bool = False
        self._current_pil_icon: Optional[Image.Image] = None
        self._is_custom_or_fetched: bool = False
        self._dialog_closed: bool = False

        self.result_name: str = ""
        self.result_url: str = ""
        self.result_icon_path: str = ""

        self._favicon_ready.connect(self._on_favicon_fetched)
        self._build_ui()
        self._regenerate_vector_preview()

    def done(self, r: int) -> None:
        self._dialog_closed = True
        super().done(r)

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        hdr = QLabel("🌐 添加直达网页（无需下载客户端，单击图标直达浏览器）")
        hdr.setProperty("role", "section")
        lay.addWidget(hdr)

        # Quick 1-click preset pills
        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        p_lbl = QLabel("常用快填:")
        p_lbl.setProperty("role", "hint")
        preset_row.addWidget(p_lbl)
        presets = [
            ("ChatGPT", "https://chatgpt.com"),
            ("Gemini", "https://gemini.google.com"),
            ("Claude", "https://claude.ai"),
            ("DeepSeek", "https://chat.deepseek.com"),
            ("GitHub", "https://github.com"),
            ("Bilibili", "https://www.bilibili.com"),
        ]
        for pname, purl in presets:
            preset_row.addWidget(_make_btn(pname, "pill", lambda _=False, n=pname, u=purl: self._apply_preset(n, u)))
        preset_row.addStretch(1)
        lay.addLayout(preset_row)

        # Form card
        card = QFrame()
        card.setProperty("role", "card")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(16, 14, 16, 14)
        c_lay.setSpacing(10)

        u_lbl = QLabel("目标网址 (URL)：")
        u_lbl.setProperty("role", "title")
        self._url_edit = QLineEdit("https://chatgpt.com")
        self._url_edit.setPlaceholderText("例如：https://chatgpt.com 或 bilibili.com")
        self._url_edit.textChanged.connect(self._on_url_changed)
        c_lay.addWidget(u_lbl)
        c_lay.addWidget(self._url_edit)

        n_lbl = QLabel("Dock 悬浮显示名称：")
        n_lbl.setProperty("role", "title")
        self._name_edit = QLineEdit("ChatGPT")
        self._name_edit.setPlaceholderText("例如：ChatGPT")
        self._name_edit.textEdited.connect(self._on_name_edited_by_user)
        c_lay.addWidget(n_lbl)
        c_lay.addWidget(self._name_edit)

        # Icon Preview + Generator Controls
        ico_row = QHBoxLayout()
        ico_row.setSpacing(14)

        self._preview_lbl = QLabel()
        self._preview_lbl.setFixedSize(84, 84)
        self._preview_lbl.setAlignment(Qt.AlignCenter)
        self._preview_lbl.setStyleSheet(
            "background-color: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 16px;"
        )
        ico_row.addWidget(self._preview_lbl)

        ico_btns = QVBoxLayout()
        ico_btns.setSpacing(6)
        self._status_lbl = QLabel("已根据网址自动生成 macOS 圆角高清图标")
        self._status_lbl.setProperty("role", "hint")
        ico_btns.addWidget(self._status_lbl)

        b_row = QHBoxLayout()
        self._btn_fetch = _make_btn("🌐 抓取网站官方图标", "secondary", self._start_fetch_favicon)
        b_row.addWidget(_make_btn("✨ 自动生成图标 / 换配色", "secondary", self._cycle_generated_palette))
        b_row.addWidget(self._btn_fetch)
        b_row.addWidget(_make_btn("🖼️ 自选本地图片", "secondary", self._pick_local_image))
        ico_btns.addLayout(b_row)
        ico_row.addLayout(ico_btns, 1)
        c_lay.addLayout(ico_row)
        lay.addWidget(card)

        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(_make_btn("取消", "secondary", self.reject))
        foot.addWidget(_make_btn("添加到 Dock 栏", "primary", self._on_confirm))
        lay.addLayout(foot)

    def _apply_preset(self, name: str, url: str) -> None:
        self._title_manually_edited = False
        self._palette_cycle = None
        self._is_custom_or_fetched = False
        self._url_edit.setText(url)
        self._name_edit.setText(name)
        self._regenerate_vector_preview()

    def _on_url_changed(self, text: str) -> None:
        if not self._title_manually_edited:
            suggested, _ = suggest_title_and_brand(text)
            if suggested:
                self._name_edit.setText(suggested)
        if not self._is_custom_or_fetched:
            self._palette_cycle = None
            self._regenerate_vector_preview()

    def _on_name_edited_by_user(self, _text: str) -> None:
        self._title_manually_edited = True
        if not self._is_custom_or_fetched:
            self._regenerate_vector_preview()

    def _cycle_generated_palette(self) -> None:
        self._is_custom_or_fetched = False
        if self._palette_cycle is None:
            self._palette_cycle = 0
        else:
            self._palette_cycle = (self._palette_cycle + 1) % (len(APPLE_GRADIENT_PALETTES) + 1)
            if self._palette_cycle == len(APPLE_GRADIENT_PALETTES):
                self._palette_cycle = None
        self._regenerate_vector_preview()
        self._status_lbl.setText("已切换自动生成的 macOS 圆角图标配色")

    def _regenerate_vector_preview(self) -> None:
        im = generate_vector_web_icon(
            self._url_edit.text().strip(),
            self._name_edit.text().strip(),
            palette_index=self._palette_cycle,
        )
        self._current_pil_icon = im
        self._update_preview_pixmap(im)

    def _update_preview_pixmap(self, pil_im: Image.Image) -> None:
        qim = pil_to_qimage(pil_im)
        pix = QPixmap.fromImage(qim).scaled(68, 68, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self._preview_lbl.setPixmap(pix)

    def _start_fetch_favicon(self) -> None:
        url = normalize_web_url(self._url_edit.text())
        if not url:
            return
        self._btn_fetch.setEnabled(False)
        self._status_lbl.setText("正在联网获取网站高清官方图标...")

        def _bg_fetch() -> None:
            im = try_fetch_website_favicon(url, timeout_sec=2.6)
            if not self._dialog_closed:
                try:
                    self._favicon_ready.emit(im)
                except RuntimeError:
                    pass

        threading.Thread(target=_bg_fetch, daemon=True).start()

    def _on_favicon_fetched(self, raw_im: Optional[Image.Image]) -> None:
        if self._dialog_closed:
            return
        self._btn_fetch.setEnabled(True)
        if raw_im is not None:
            beautified = beautify_app_icon_pil(raw_im, enable_squircle=True, plate_style=self._plate_style)
            self._current_pil_icon = beautified
            self._is_custom_or_fetched = True
            self._update_preview_pixmap(beautified)
            self._status_lbl.setText("✅ 已成功抓取网站官方图标并套用 macOS 圆角底座！")
        else:
            self._status_lbl.setText("未能连上该站点图标（可能需代理或内网），已保留本地高清生成图标")

    def _pick_local_image(self) -> None:
        fp, _ = QFileDialog.getOpenFileName(
            self, "选择自定义图标图片", str(Path.home() / "Desktop"), "图片文件 (*.png *.ico *.jpg *.jpeg *.webp)"
        )
        if not fp:
            return
        try:
            from PIL import Image

            raw = Image.open(fp).convert("RGBA")
            beautified = beautify_app_icon_pil(raw, enable_squircle=True, plate_style=self._plate_style)
            self._current_pil_icon = beautified
            self._is_custom_or_fetched = True
            self._update_preview_pixmap(beautified)
            self._status_lbl.setText("✅ 已载入本地图片并套用 macOS 圆角底座")
        except Exception as exc:
            QMessageBox.warning(self, "读取图片失败", str(exc))

    def _on_confirm(self) -> None:
        url = normalize_web_url(self._url_edit.text())
        if not url or "." not in url and "localhost" not in url:
            QMessageBox.warning(self, "网址格式提示", "请输入有效的网址（如 chatgpt.com 或 https://...）")
            return
        name = self._name_edit.text().strip()
        if not name:
            name, _ = suggest_title_and_brand(url)

        if self._current_pil_icon is None:
            self._regenerate_vector_preview()

        prefix = "custom_" if self._is_custom_or_fetched else "gen_"
        out_path = get_web_icons_dir() / f"{prefix}{uuid.uuid4().hex[:12]}.png"
        try:
            assert self._current_pil_icon is not None
            self._current_pil_icon.save(str(out_path), format="PNG")
            self.result_icon_path = str(out_path)
        except Exception:
            self.result_icon_path = ""

        self.result_name = name or "网页直达"
        self.result_url = url
        self.accept()


class SettingsWindow(QWidget):
    """High-contrast Apple Light-Theme Preferences window (`WA_DeleteOnClose`)."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        dock: DockWindow,
        icons: IconCacheService,
        on_quit_app: Callable[[], None],
        on_tray_toggled: Optional[Callable[[bool], None]] = None,
    ) -> None:
        super().__init__(None)
        self.cfg_mgr = cfg_mgr
        self.dock = dock
        self.icons = icons
        self._on_quit_app = on_quit_app
        self._on_tray_toggled = on_tray_toggled
        self._updating_ui = False

        self.setObjectName("SettingsRoot")
        self.setWindowTitle(f"{APP_DISPLAY_NAME} - 偏好设置 (v{APP_VERSION})")
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setAcceptDrops(True)
        self.resize(900, 620)
        self.setMinimumSize(840, 540)
        self.setStyleSheet(LIGHT_MACOS_QSS)
        self.setWindowIcon(QIcon(QPixmap.fromImage(self.icons.get_app_brand_icon())))

        self._nav_buttons: List[QPushButton] = []
        self._stack = QStackedWidget()
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(220)
        self._save_timer.timeout.connect(self._flush_pending_save)
        self._save_pending: bool = False

        self._build_ui()
        self._center_on_primary_screen()
        self.dock.items_changed.connect(self._refresh_apps_list_and_capacity)
        self.dock.capacity_rejected.connect(self._on_capacity_rejected)

    @property
    def cfg(self):
        return self.cfg_mgr.config

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.dock.register_companion_hwnd(int(self.winId()), True)
        # Ensure Dock shows live underneath while adjusting settings!
        self.dock._on_watchdog_tick()
        self._refresh_apps_list_and_capacity()

    def _flush_pending_save(self) -> None:
        if self._save_pending:
            self._save_pending = False
            self.cfg_mgr.save()

    def closeEvent(self, event) -> None:
        self._save_timer.stop()
        self._flush_pending_save()
        try:
            self.dock.items_changed.disconnect(self._refresh_apps_list_and_capacity)
        except Exception:
            pass
        try:
            self.dock.capacity_rejected.disconnect(self._on_capacity_rejected)
        except Exception:
            pass
        self.dock.register_companion_hwnd(int(self.winId()), False)
        self.dock._on_watchdog_tick()
        super().closeEvent(event)

    def _center_on_primary_screen(self) -> None:
        sc = QGuiApplication.primaryScreen()
        if sc is not None:
            g = sc.geometry()
            x = g.left() + (g.width() - self.width()) // 2
            y = g.top() + max(36, (g.height() - self.height()) // 2 - 48)
            self.move(x, y)

    # ------------------------------------------------------------------
    # Main UI Layout
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("SidebarFrame")
        sidebar.setFixedWidth(202)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(12, 18, 12, 14)
        sb_lay.setSpacing(5)

        brand = QLabel("LY-Dock")
        brand.setFont(QFont("Microsoft YaHei UI", 16, QFont.Bold))
        brand.setStyleSheet("color: #0F172A; padding-left: 6px;")
        sub = QLabel(f"液态玻璃程序坞 v{APP_VERSION}")
        sub.setStyleSheet("color: #64748B; font-size: 12px; padding-left: 6px; margin-bottom: 10px;")
        sb_lay.addWidget(brand)
        sb_lay.addWidget(sub)

        tabs = [
            ("✨ 液态玻璃与外观", self._build_page_appearance()),
            ("📐 尺寸、弹跳与位置", self._build_page_position()),
            ("🗂️ 软件与网页直达", self._build_page_apps()),
            ("🧭 左侧系统栏定制", self._build_page_left_system()),
            ("⚙️ 系统、自启与退出", self._build_page_system()),
        ]
        for idx, (label, page_widget) in enumerate(tabs):
            btn = _make_btn(label, "nav", lambda _=False, i=idx: self._switch_page(i))
            sb_lay.addWidget(btn)
            self._nav_buttons.append(btn)
            self._stack.addWidget(self._wrap_scroll(page_widget))

        sb_lay.addStretch(1)
        sb_lay.addWidget(_make_btn("安全退出 Dock", "danger", self._confirm_quit))

        root.addWidget(sidebar)
        root.addWidget(self._stack, 1)
        self._switch_page(0)

    @staticmethod
    def _wrap_scroll(content: QWidget) -> QScrollArea:
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content.setObjectName("ScrollPage")
        sa.setWidget(content)
        return sa

    def _switch_page(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        for i, b in enumerate(self._nav_buttons):
            b.setProperty("active", "true" if i == index else "false")
            b.style().unpolish(b)
            b.style().polish(b)

    @staticmethod
    def _make_card() -> Tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setProperty("role", "card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        return card, lay

    def _make_slider_spin_row(
        self,
        parent_lay: QVBoxLayout,
        title: str,
        hint: str,
        min_v: int,
        max_v: int,
        init_v: int,
        suffix: str,
        on_change: Callable[[int], None],
    ) -> Tuple[QSlider, QSpinBox]:
        row = QHBoxLayout()
        txt_col = QVBoxLayout()
        txt_col.setSpacing(2)
        lbl = QLabel(title)
        lbl.setProperty("role", "title")
        txt_col.addWidget(lbl)
        if hint:
            hl = QLabel(hint)
            hl.setProperty("role", "hint")
            hl.setWordWrap(True)
            txt_col.addWidget(hl)
        row.addLayout(txt_col, 1)

        slider = QSlider(Qt.Horizontal)
        slider.setRange(min_v, max_v)
        slider.setValue(init_v)
        slider.setFixedWidth(165)

        spin = QSpinBox()
        spin.setRange(min_v, max_v)
        spin.setValue(init_v)
        spin.setSuffix(suffix)
        spin.setFixedWidth(86)

        def _from_slider(val: int) -> None:
            if self._updating_ui:
                return
            self._updating_ui = True
            spin.setValue(val)
            self._updating_ui = False
            on_change(val)

        def _from_spin(val: int) -> None:
            if self._updating_ui:
                return
            self._updating_ui = True
            slider.setValue(val)
            self._updating_ui = False
            on_change(val)

        slider.valueChanged.connect(_from_slider)
        spin.valueChanged.connect(_from_spin)

        row.addWidget(slider)
        row.addWidget(spin)
        parent_lay.addLayout(row)
        return slider, spin

    # ------------------------------------------------------------------
    # Page 1: Liquid Glass & Squircle Icon Beautifier
    # ------------------------------------------------------------------
    def _build_page_appearance(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        hdr = QLabel("液态光学玻璃与图标美化")
        hdr.setProperty("role", "section")
        lay.addWidget(hdr)

        c1, l1 = self._make_card()
        r_eng = QHBoxLayout()
        t_eng = QVBoxLayout()
        lbl_e = QLabel("底层毛玻璃渲染引擎")
        lbl_e.setProperty("role", "title")
        sup_note = "当前系统原生支持穿透采样，动态壁纸流过 Dock 下方时实时弯曲折射" if supports_exclude_from_capture() else "当前系统已启用兼容半透明毛玻璃模式"
        h_e = QLabel(sup_note)
        h_e.setProperty("role", "hint")
        t_eng.addWidget(lbl_e)
        t_eng.addWidget(h_e)
        r_eng.addLayout(t_eng, 1)

        cmb_engine = QComboBox()
        cmb_engine.addItem("Liquid Glass 液态光学折射 (推荐)", "liquid")
        cmb_engine.addItem("经典纯净半透明毛玻璃 (极简模式)", "native_dwm")
        cmb_engine.setCurrentIndex(0 if self.cfg.glass_engine == "liquid" else 1)
        cmb_engine.currentIndexChanged.connect(
            lambda _: self._save_and_apply(setattr(self.cfg, "glass_engine", cmb_engine.currentData()))
        )
        r_eng.addWidget(cmb_engine)
        l1.addLayout(r_eng)

        r_theme = QHBoxLayout()
        lbl_th = QLabel("Dock 玻璃底色主题")
        lbl_th.setProperty("role", "title")
        r_theme.addWidget(lbl_th, 1)
        cmb_theme = QComboBox()
        cmb_theme.addItem("深邃暗晶玻璃 (适合绝大多数壁纸)", "dark")
        cmb_theme.addItem("冰透浅晶玻璃 (适合明亮清新壁纸)", "light")
        cmb_theme.setCurrentIndex(0 if self.cfg.glass_theme == "dark" else 1)
        cmb_theme.currentIndexChanged.connect(
            lambda _: self._save_and_apply(setattr(self.cfg, "glass_theme", cmb_theme.currentData()))
        )
        r_theme.addWidget(cmb_theme)
        l1.addLayout(r_theme)

        self._make_slider_spin_row(
            l1, "边缘水滴凸透镜折射强度", "控制玻璃胶囊圆角边缘对背后壁纸的非线性弯曲折射幅度",
            0, 100, self.cfg.refraction_strength, "",
            lambda v: self._save_and_apply(setattr(self.cfg, "refraction_strength", v)),
        )
        self._make_slider_spin_row(
            l1, "水晶棱镜微色散强度", "边缘折射处的 RGB 光谱微分离质感",
            0, 100, self.cfg.chromatic_aberration, "",
            lambda v: self._save_and_apply(setattr(self.cfg, "chromatic_aberration", v)),
        )
        self._make_slider_spin_row(
            l1, "玻璃磨砂模糊柔化度", "0px 为全透明纯净水滴透镜，调高至 20~32px 呈现深邃奶油磨砂毛玻璃",
            0, 32, self.cfg.glass_blur, " px",
            lambda v: self._save_and_apply(setattr(self.cfg, "glass_blur", v)),
        )
        self._make_slider_spin_row(
            l1, "背景透色鲜艳度", "20% 为黑白烟熏灰玻璃，100% 为原色，180%~300% 为高通透绚丽流光",
            20, 300, self.cfg.glass_saturation, " %",
            lambda v: self._save_and_apply(setattr(self.cfg, "glass_saturation", v)),
        )
        self._make_slider_spin_row(
            l1, "玻璃底色浓度", "4% 极度通透如清澈水膜，调高至 70%~92% 呈现厚重高对比实心磨砂底",
            4, 92, self.cfg.glass_opacity, " %",
            lambda v: self._save_and_apply(setattr(self.cfg, "glass_opacity", v)),
        )
        self._make_slider_spin_row(
            l1, "动态壁纸折射刷新帧率", "静态壁纸自动 0% CPU 休眠；全屏隐藏时自动暂停",
            15, 60, self.cfg.capture_fps, " fps",
            lambda v: self._save_and_apply(setattr(self.cfg, "capture_fps", v)),
        )
        lay.addWidget(c1)

        c2, l2 = self._make_card()
        l2.addWidget(_make_chk(
            "右侧软件图标自动套用 macOS 超椭圆圆角底座美化（零白边抗锯齿）",
            self.cfg.squircle_beautify_enabled,
            lambda checked: self._save_and_apply(setattr(self.cfg, "squircle_beautify_enabled", checked), refresh_icons=True),
            "font-weight: 600;",
        ))

        hint_sq = QLabel("已内置 MSIX 无底色原图直提（完美支持 Kazumi 等应用，告别 Win10 蓝底磁贴）；不规则镂空图标自动居中垫底座并防白撞色，实心方块直接重塑苹果圆角。")
        hint_sq.setProperty("role", "hint")
        hint_sq.setWordWrap(True)
        l2.addWidget(hint_sq)

        r_plate = QHBoxLayout()
        lbl_pl = QLabel("不规则镂空图标默认底座风格")
        lbl_pl.setProperty("role", "title")
        r_plate.addWidget(lbl_pl, 1)
        cmb_plate = QComboBox()
        cmb_plate.addItem("苹果经典白玉立体底 (遇浅白图标自动切暗底)", "white_jade")
        cmb_plate.addItem("深邃暗晶磨砂底 (统一暗色底座)", "obsidian")
        cmb_plate.addItem("智能提取图标主色柔和渐变底", "adaptive_tint")
        idx_p = {"white_jade": 0, "obsidian": 1, "adaptive_tint": 2}.get(self.cfg.squircle_plate_style, 0)
        cmb_plate.setCurrentIndex(idx_p)
        cmb_plate.currentIndexChanged.connect(
            lambda _: self._save_and_apply(setattr(self.cfg, "squircle_plate_style", cmb_plate.currentData()), refresh_icons=True)
        )
        r_plate.addWidget(cmb_plate)
        l2.addLayout(r_plate)

        lay.addWidget(c2)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Page 2: Size, Bounce Feel & Fine Position
    # ------------------------------------------------------------------
    def _build_page_position(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        hdr = QLabel("尺寸缩放、果冻弹跳手感与像素级位置微调")
        hdr.setProperty("role", "section")
        lay.addWidget(hdr)

        c1, l1 = self._make_card()
        self._make_slider_spin_row(
            l1, "图标基础大小 (底部玻璃同步缩放)", "调节时图标、分隔竖线与底部玻璃胶囊同步等比缩放，且不超过主屏宽度",
            32, 84, self.cfg.base_icon_size, " px",
            lambda v: self._save_and_apply(setattr(self.cfg, "base_icon_size", v)),
        )

        r_mag = QHBoxLayout()
        tc = QVBoxLayout()
        lm = QLabel("鼠标悬停波浪联动放大倍率")
        lm.setProperty("role", "title")
        hm = QLabel("设为 1.00x 即关闭悬停放大；放大时玻璃胶囊宽度会实时丝滑伸缩")
        hm.setProperty("role", "hint")
        tc.addWidget(lm)
        tc.addWidget(hm)
        r_mag.addLayout(tc, 1)

        sl_mag = QSlider(Qt.Horizontal)
        sl_mag.setRange(100, 200)
        sl_mag.setValue(int(round(self.cfg.hover_magnification * 100)))
        sl_mag.setFixedWidth(165)

        sp_mag = QDoubleSpinBox()
        sp_mag.setRange(1.00, 2.00)
        sp_mag.setSingleStep(0.05)
        sp_mag.setDecimals(2)
        sp_mag.setSuffix(" x")
        sp_mag.setValue(self.cfg.hover_magnification)
        sp_mag.setFixedWidth(86)

        def _mag_sl(v: int) -> None:
            if self._updating_ui:
                return
            self._updating_ui = True
            sp_mag.setValue(v / 100.0)
            self._updating_ui = False
            self._save_and_apply(setattr(self.cfg, "hover_magnification", round(v / 100.0, 2)))

        def _mag_sp(v: float) -> None:
            if self._updating_ui:
                return
            self._updating_ui = True
            sl_mag.setValue(int(round(v * 100)))
            self._updating_ui = False
            self._save_and_apply(setattr(self.cfg, "hover_magnification", round(v, 2)))

        sl_mag.valueChanged.connect(_mag_sl)
        sp_mag.valueChanged.connect(_mag_sp)
        r_mag.addWidget(sl_mag)
        r_mag.addWidget(sp_mag)
        l1.addLayout(r_mag)

        self._make_slider_spin_row(
            l1, "图标间距", "相邻两个图标之间的水平间隔",
            4, 24, self.cfg.icon_spacing, " px",
            lambda v: self._save_and_apply(setattr(self.cfg, "icon_spacing", v)),
        )
        lay.addWidget(c1)

        cb_card, l_b = self._make_card()
        top_b = QHBoxLayout()
        top_b.addWidget(_make_chk(
            "开启单击启动时的果冻抛物线弹跳动画",
            self.cfg.bounce_enabled,
            lambda c: self._save_and_apply(setattr(self.cfg, "bounce_enabled", c)),
            "font-weight: 600;",
        ), 1)
        top_b.addWidget(_make_btn("🎯 点此测试弹跳手感", "primary", self._preview_bounce_on_dock))
        l_b.addLayout(top_b)

        self._make_slider_spin_row(
            l_b, "弹跳跳跃高度", "相对于图标高度的百分比（可下探至 8% 轻巧微跳，默认 82%）",
            8, 160, self.cfg.bounce_height_pct, " %",
            lambda v: self._save_and_apply(setattr(self.cfg, "bounce_height_pct", v)),
        )
        self._make_slider_spin_row(
            l_b, "弹跳动画时长 (速度控制)", "数值越大跳得越从容舒展、滞空感越强（默认 560 ms）",
            320, 950, self.cfg.bounce_duration_ms, " ms",
            lambda v: self._save_and_apply(setattr(self.cfg, "bounce_duration_ms", v)),
        )

        self._chk_min_genie = QCheckBox("✨ 开启 macOS 经典神灯曲面最小化动画（漏斗曲面丝滑吸入对应图标）")
        self._chk_min_genie.setChecked(self.cfg.minimize_anim_mode == "genie")
        self._chk_min_genie.setStyleSheet("font-weight: 600; margin-top: 6px;")

        self._chk_min_scale = QCheckBox("🔽 开启 macOS 极简缩放最小化动画（零变形等比极速缩入对应图标）")
        self._chk_min_scale.setChecked(self.cfg.minimize_anim_mode == "scale")
        self._chk_min_scale.setStyleSheet("font-weight: 600;")

        min_hint = QLabel("仅对 Dock 栏上已有的软件生效；上述两种最小化动画互斥，全部取消勾选即关闭最小化接管。")
        min_hint.setProperty("role", "hint")
        min_hint.setWordWrap(True)

        self._chk_min_genie.toggled.connect(lambda c: self._on_minimize_mode_toggled("genie", c))
        self._chk_min_scale.toggled.connect(lambda c: self._on_minimize_mode_toggled("scale", c))

        l_b.addWidget(self._chk_min_genie)
        l_b.addWidget(self._chk_min_scale)
        l_b.addWidget(min_hint)
        lay.addWidget(cb_card)

        # Card 3: Fine Position
        c2, l2 = self._make_card()
        self._sl_bottom, self._sp_bottom = self._make_slider_spin_row(
            l2, "距离主屏幕底部高度 (1px 精细微调)", "觉得太贴近底部可向上调高；右侧数字框支持上下箭头逐像素微调",
            0, 220, self.cfg.bottom_offset, " px",
            lambda v: self._save_and_apply(setattr(self.cfg, "bottom_offset", v)),
        )
        self._sl_offx, self._sp_offx = self._make_slider_spin_row(
            l2, "水平左右偏移微调 (默认 0px 正居中)", "严格钳制在主显示器边界内，绝不越界到副屏",
            -800, 800, self.cfg.horizontal_offset, " px",
            lambda v: self._save_and_apply(setattr(self.cfg, "horizontal_offset", v)),
        )

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_row.addWidget(_make_btn("恢复主屏底部正居中 (底部 10px / 水平 0px)", "secondary", self._reset_position_defaults))
        l2.addLayout(btn_row)

        lay.addWidget(c2)
        lay.addStretch(1)
        return page

    def _preview_bounce_on_dock(self) -> None:
        self.dock.trigger_preview_bounce()

    def _on_minimize_mode_toggled(self, which: str, checked: bool) -> None:
        if self._updating_ui:
            return
        self._updating_ui = True
        try:
            if checked:
                self.cfg.minimize_anim_mode = which
                if which == "genie":
                    self._chk_min_scale.setChecked(False)
                else:
                    self._chk_min_genie.setChecked(False)
            else:
                if not self._chk_min_genie.isChecked() and not self._chk_min_scale.isChecked():
                    self.cfg.minimize_anim_mode = "off"
        finally:
            self._updating_ui = False
        self._save_and_apply()

    def _reset_position_defaults(self) -> None:
        self._updating_ui = True
        self._sl_bottom.setValue(10)
        self._sp_bottom.setValue(10)
        self._sl_offx.setValue(0)
        self._sp_offx.setValue(0)
        self._updating_ui = False
        self.cfg.bottom_offset = 10
        self.cfg.horizontal_offset = 0
        self._save_and_apply()

    # ------------------------------------------------------------------
    # Page 3: Software, Locked Folder & Direct Web Shortcuts
    # ------------------------------------------------------------------
    def _build_page_apps(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)

        hdr = QLabel("右侧软件管理、文件夹添加与直达网页")
        hdr.setProperty("role", "section")
        lay.addWidget(hdr)

        c_cap, l_cap = self._make_card()
        cap_top = QHBoxLayout()
        cap_lbl = QLabel("主显示器宽度容量占用（达上限自动阻止放入）")
        cap_lbl.setProperty("role", "title")
        self._cap_text_lbl = QLabel("")
        self._cap_text_lbl.setProperty("role", "hint")
        cap_top.addWidget(cap_lbl)
        cap_top.addStretch(1)
        cap_top.addWidget(self._cap_text_lbl)
        l_cap.addLayout(cap_top)

        self._cap_bar = QProgressBar()
        self._cap_bar.setRange(0, 100)
        l_cap.addWidget(self._cap_bar)
        lay.addWidget(c_cap)

        c_fld, l_fld = self._make_card()
        self._folder_status_lbl = QLabel()
        self._folder_status_lbl.setProperty("role", "hint")
        self._folder_status_lbl.setWordWrap(True)
        l_fld.addWidget(self._folder_status_lbl)

        btn_bar = QHBoxLayout()
        btn_bar.addWidget(_make_btn("📂 从快捷方式文件夹添加", "primary", self._on_add_from_locked_folder_clicked))
        btn_bar.addWidget(_make_btn("🌐 + 添加直达网页 (自动生图)", "accent", self._on_add_web_shortcut_clicked))
        self._btn_change_folder = _make_btn("更换锁定文件夹", "secondary", self._on_change_locked_folder_clicked)
        btn_bar.addWidget(self._btn_change_folder)
        btn_bar.addWidget(_make_btn("+ 浏览任意软件", "secondary", self._on_add_arbitrary_files_clicked))
        btn_bar.addStretch(1)
        l_fld.addLayout(btn_bar)
        lay.addWidget(c_fld)

        c_brw, l_brw = self._make_card()
        brw_row = QHBoxLayout()
        brw_lbl = QLabel("🌐 直达网页打开浏览器：")
        brw_lbl.setProperty("role", "title")
        brw_row.addWidget(brw_lbl)

        self._browser_combo = QComboBox()
        self._browser_combo.setMinimumWidth(260)
        self._browser_combo.currentIndexChanged.connect(self._on_browser_combo_changed)
        brw_row.addWidget(self._browser_combo, 1)
        brw_row.addWidget(_make_btn("浏览其他浏览器...", "secondary", self._on_pick_custom_browser_clicked))
        l_brw.addLayout(brw_row)

        self._browser_hint_lbl = QLabel()
        self._browser_hint_lbl.setProperty("role", "hint")
        self._browser_hint_lbl.setWordWrap(True)
        l_brw.addWidget(self._browser_hint_lbl)
        lay.addWidget(c_brw)
        self._populate_browser_combo()

        c_list, l_list = self._make_card()
        lt = QLabel("当前右侧图标列表（在 Dock 上按住图标左右拖动即可触发丝滑挤开排序动画）")
        lt.setProperty("role", "title")
        l_list.addWidget(lt)

        self._apps_list = QListWidget()
        self._apps_list.setIconSize(QSize(36, 36))
        self._apps_list.setMinimumHeight(205)
        l_list.addWidget(self._apps_list)

        act_bar = QHBoxLayout()
        act_bar.setSpacing(6)
        for text, handler in (
            ("▲ 上移", lambda: self._move_selected_app(-1)),
            ("▼ 下移", lambda: self._move_selected_app(1)),
            ("改名/网址", self._edit_selected_app),
            ("换图标", self._change_selected_app_icon),
            ("圆角底座", self._cycle_selected_app_squircle),
            ("绑定进程", self._bind_selected_app_process),
        ):
            act_bar.addWidget(_make_btn(text, "secondary", handler))

        act_bar.addStretch(1)
        act_bar.addWidget(_make_btn("移除所选", "danger", self._remove_selected_app))
        l_list.addLayout(act_bar)

        lay.addWidget(c_list)
        self._refresh_folder_banner()
        self._refresh_apps_list_and_capacity()
        return page

    def _populate_browser_combo(self) -> None:
        self._updating_ui = True
        try:
            self._browser_combo.clear()
            detected = detect_installed_browsers()
            cur_path = (self.cfg.web_browser_path or "").strip()
            cur_norm = os.path.normcase(os.path.normpath(cur_path)) if cur_path else ""
            matched_idx = 0

            for idx, (label, exe_path) in enumerate(detected):
                disp = label if not exe_path else f"{label} ({os.path.basename(exe_path)})"
                self._browser_combo.addItem(disp, exe_path)
                if exe_path and cur_norm and os.path.normcase(os.path.normpath(exe_path)) == cur_norm:
                    matched_idx = idx

            if cur_path and matched_idx == 0:
                disp_custom = f"自定义浏览器 ({os.path.basename(cur_path)})"
                self._browser_combo.addItem(disp_custom, cur_path)
                matched_idx = self._browser_combo.count() - 1

            self._browser_combo.setCurrentIndex(matched_idx)
            self._update_browser_hint_label()
        finally:
            self._updating_ui = False

    def _update_browser_hint_label(self) -> None:
        bp = (self.cfg.web_browser_path or "").strip()
        if not bp:
            self._browser_hint_lbl.setText("当前：跟随 Windows 系统默认浏览器打开所有「网页直达」图标")
        elif os.path.isfile(bp):
            self._browser_hint_lbl.setText(f"当前指定浏览器：{bp}")
        else:
            self._browser_hint_lbl.setText(f"⚠️ 当前指定浏览器路径不存在：{bp}（请重新选择）")

    def _on_browser_combo_changed(self, idx: int) -> None:
        if self._updating_ui or idx < 0:
            return
        chosen = str(self._browser_combo.itemData(idx) or "").strip()
        self.cfg.web_browser_path = chosen
        self.cfg_mgr.save()
        self._update_browser_hint_label()

    def _on_pick_custom_browser_clicked(self) -> None:
        start_dir = str(Path(self.cfg.web_browser_path).parent) if (self.cfg.web_browser_path and Path(self.cfg.web_browser_path).parent.exists()) else r"C:\Program Files"
        fp, _ = QFileDialog.getOpenFileName(
            self,
            "选择用于打开直达网页的浏览器程序 (.exe 或快捷方式 .lnk)",
            start_dir,
            "浏览器程序 (*.exe *.lnk)",
        )
        if not fp:
            return
        resolved = fp
        if fp.lower().endswith(".lnk"):
            meta = resolve_shortcut_or_file(fp)
            if meta.get("target_exe") and os.path.isfile(meta["target_exe"]):
                resolved = meta["target_exe"]
        if not os.path.isfile(resolved):
            QMessageBox.warning(self, "无效路径", f"未找到有效的浏览器可执行文件：\n{resolved}")
            return
        self.cfg.web_browser_path = resolved
        self.cfg_mgr.save()
        self._populate_browser_combo()

    def _on_add_web_shortcut_clicked(self) -> None:
        if not self.dock.can_add_more_items(1):
            QMessageBox.warning(self, "容量已达主屏幕上限", "Dock 栏已伸长至主显示器宽度上限，无法再放入新图标。")
            return
        dlg = WebShortcutDialog(self, plate_style=self.cfg.squircle_plate_style)
        if dlg.exec() == QDialog.Accepted and dlg.result_url:
            ok, msg = self.dock.add_web_shortcut(dlg.result_name, dlg.result_url, dlg.result_icon_path)
            self._refresh_apps_list_and_capacity()
            if not ok and msg:
                QMessageBox.information(self, "提示", msg)

    def _refresh_folder_banner(self) -> None:
        fld = (self.cfg.shortcut_folder or "").strip()
        if fld and os.path.isdir(fld):
            self._folder_status_lbl.setText(f"🔒 已锁定快捷方式文件夹：{fld}（点击下方按钮直接跳转至此目录挑选添加）")
            self._btn_change_folder.setEnabled(True)
        else:
            self._folder_status_lbl.setText("提示：尚未锁定快捷方式文件夹。第一次点击「从快捷方式文件夹添加」会先让您锁定专属目录，之后每次点击都会直接跳转到该目录！")
            self._btn_change_folder.setEnabled(bool(fld))

    def _on_add_from_locked_folder_clicked(self) -> None:
        if not self.dock.can_add_more_items(1):
            QMessageBox.warning(self, "容量已达主屏幕上限", "Dock 栏已伸长至主显示器宽度上限，无法再放入新图标。")
            return

        fld = (self.cfg.shortcut_folder or "").strip()
        if not fld or not os.path.isdir(fld):
            chosen_dir = QFileDialog.getExistingDirectory(
                self, "首次使用：请选择并锁定您的快捷方式文件夹", str(Path.home() / "Desktop")
            )
            if not chosen_dir:
                return
            self.cfg.shortcut_folder = os.path.normpath(chosen_dir)
            self.cfg_mgr.save()
            self._refresh_folder_banner()
            fld = self.cfg.shortcut_folder

        files, _ = QFileDialog.getOpenFileNames(
            self,
            f"从已锁定的快捷方式文件夹添加 ({fld})",
            fld,
            "快捷方式与应用程序 (*.lnk *.exe *.url);;所有文件 (*.*)",
        )
        if files:
            added, msg = self.dock.add_items_from_paths(files)
            self._refresh_apps_list_and_capacity()
            if added == 0 and msg:
                QMessageBox.information(self, "添加提示", msg)

    def _on_change_locked_folder_clicked(self) -> None:
        start_dir = self.cfg.shortcut_folder if os.path.isdir(self.cfg.shortcut_folder) else str(Path.home() / "Desktop")
        chosen_dir = QFileDialog.getExistingDirectory(self, "重新选择并锁定快捷方式文件夹", start_dir)
        if chosen_dir:
            self.cfg.shortcut_folder = os.path.normpath(chosen_dir)
            self.cfg_mgr.save()
            self._refresh_folder_banner()

    def _on_add_arbitrary_files_clicked(self) -> None:
        if not self.dock.can_add_more_items(1):
            QMessageBox.warning(self, "容量已达主屏幕上限", "Dock 栏已伸长至主显示器宽度上限，无法再放入新图标。")
            return
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "选择要添加到 Dock 右侧的软件或快捷方式",
            str(Path.home() / "Desktop"),
            "程序与快捷方式 (*.exe *.lnk *.url);;所有文件 (*.*)",
        )
        if files:
            self.dock.add_items_from_paths(files)
            self._refresh_apps_list_and_capacity()

    def _on_capacity_rejected(self, msg: str) -> None:
        self._refresh_apps_list_and_capacity()
        if self.isVisible():
            QMessageBox.warning(self, "已达主显示器宽度上限", msg)

    def _update_capacity_bar_only(self) -> None:
        used_px, max_px = self.dock.capacity_usage_ratio()
        pct = min(100, int(round(used_px * 100.0 / max(1, max_px))))
        can_more = self.dock.can_add_more_items(1)
        self._cap_bar.setValue(pct)
        status_tag = "可继续添加" if can_more else "已满（无法继续放入）"
        self._cap_text_lbl.setText(f"{used_px} px / {max_px} px ({pct}% · {status_tag}) · 共 {len(self.cfg.right_items)} 项")
        if not can_more:
            self._cap_bar.setStyleSheet("QProgressBar::chunk { background-color: #E11D48; border-radius: 5px; }")
        else:
            self._cap_bar.setStyleSheet("")

    def _refresh_apps_list_and_capacity(self) -> None:
        self._update_capacity_bar_only()
        cur_row = self._apps_list.currentRow()
        self._apps_list.clear()
        for it in self.cfg.right_items:
            qim = self.icons.get_app_icon(it, self.cfg.squircle_beautify_enabled, self.cfg.squircle_plate_style)
            type_badge = "🌐 网页直达" if it.item_type == "web" else "💻 本地应用"
            sq_tag = "跟随全局" if it.use_squircle is None else ("强制圆角底座" if it.use_squircle else "保持原图标")
            proc_tag = f" · 进程: {it.custom_process_name}" if it.custom_process_name else ""
            item_widget = QListWidgetItem(
                QIcon(QPixmap.fromImage(qim)),
                f"{it.name}    [{type_badge} · {sq_tag}{proc_tag}]\n{it.path}",
            )
            item_widget.setForeground(QColor("#0F172A"))
            item_widget.setData(Qt.UserRole, it.id)
            self._apps_list.addItem(item_widget)
        if 0 <= cur_row < self._apps_list.count():
            self._apps_list.setCurrentRow(cur_row)

    def _selected_app_index(self) -> int:
        row = self._apps_list.currentRow()
        return row if 0 <= row < len(self.cfg.right_items) else -1

    def _move_selected_app(self, delta: int) -> None:
        idx = self._selected_app_index()
        new_idx = idx + delta
        if idx < 0 or new_idx < 0 or new_idx >= len(self.cfg.right_items):
            return
        it = self.cfg.right_items.pop(idx)
        self.cfg.right_items.insert(new_idx, it)
        self._save_and_apply()
        self._refresh_apps_list_and_capacity()
        self._apps_list.setCurrentRow(new_idx)

    def _edit_selected_app(self) -> None:
        idx = self._selected_app_index()
        if idx < 0:
            return
        it = self.cfg.right_items[idx]
        text, ok = QInputDialog.getText(self, "修改显示名称", "应用/网页名称：", text=it.name)
        if ok and text.strip():
            it.name = text.strip()
            if it.item_type == "web":
                url_txt, ok_u = QInputDialog.getText(self, "修改直达网址", "目标网址 (URL)：", text=it.path)
                if ok_u and url_txt.strip():
                    it.path = normalize_web_url(url_txt)
            self._save_and_apply(refresh_icons=True)
            self._refresh_apps_list_and_capacity()

    def _change_selected_app_icon(self) -> None:
        idx = self._selected_app_index()
        if idx < 0:
            return
        it = self.cfg.right_items[idx]
        fp, _ = QFileDialog.getOpenFileName(
            self,
            f"为「{it.name}」选择自定义图标（留空取消可保持默认）",
            str(Path.home() / "Desktop"),
            "图标与图片 (*.png *.ico *.jpg *.jpeg *.webp)",
        )
        if not fp:
            return
        try:
            from PIL import Image

            raw = Image.open(fp).convert("RGBA")
            out_path = get_web_icons_dir() / f"custom_{it.id}_{uuid.uuid4().hex[:6]}.png"
            raw.save(str(out_path), format="PNG")
            it.custom_icon_path = str(out_path)
            self._save_and_apply(refresh_icons=True)
            self._refresh_apps_list_and_capacity()
        except Exception as exc:
            QMessageBox.warning(self, "更换图标失败", str(exc))

    def _cycle_selected_app_squircle(self) -> None:
        idx = self._selected_app_index()
        if idx < 0:
            return
        it = self.cfg.right_items[idx]
        if it.use_squircle is None:
            it.use_squircle = True
        elif it.use_squircle is True:
            it.use_squircle = False
        else:
            it.use_squircle = None
        self._save_and_apply(refresh_icons=True)
        self._refresh_apps_list_and_capacity()

    def _bind_selected_app_process(self) -> None:
        idx = self._selected_app_index()
        if idx < 0:
            return
        it = self.cfg.right_items[idx]
        text, ok = QInputDialog.getText(
            self,
            "自定义后台运行检测进程名",
            "针对极少数套壳启动器软件，可手动填写其实际驻留进程名（如 AppMain.exe，留空则自动识别）：",
            text=it.custom_process_name,
        )
        if ok:
            it.custom_process_name = text.strip()
            self._save_and_apply()
            self.dock._refresh_process_states(force_no_update=False)
            self._refresh_apps_list_and_capacity()

    def _remove_selected_app(self) -> None:
        idx = self._selected_app_index()
        if idx < 0:
            return
        self.cfg.right_items.pop(idx)
        self._save_and_apply()
        self._refresh_apps_list_and_capacity()

    # ------------------------------------------------------------------
    # Page 4: Left System Bar Customizer
    # ------------------------------------------------------------------
    def _build_page_left_system(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        hdr = QLabel("分割线左侧 · 系统快捷栏定制")
        hdr.setProperty("role", "section")
        lay.addWidget(hdr)

        desc = QLabel("全套系统图标均已采用 512px 双倍超采样零白边重绘（冰晶琉璃 Windows 开始键 + 暖金黄色版 macOS 立体文件夹）。勾选即显示在短竖线左侧：")
        desc.setProperty("role", "hint")
        desc.setWordWrap(True)
        lay.addWidget(desc)

        c1, l1 = self._make_card()
        descriptions = {
            "win": "重绘苹果冰晶琉璃底座 + 3D 立体 Windows 四格开始键（单击呼出开始菜单，不抢焦点）",
            "folder": "重绘暖金琥珀黄色版 macOS 原生立体圆角文件夹（单击打开此电脑 / 资源管理器）",
            "trash": "macOS 银白拉丝金属废纸篓（自动感应回收站空 / 满纸团状态，单击打开回收站）",
            "mission": "macOS 风格多任务调度中心（触发 Win + Tab 多桌面与窗口总览）",
            "search": "macOS Spotlight 风格全局聚焦搜索（触发 Win + S 搜索）",
            "win_settings": "打开 Windows 系统设置面板（ms-settings:）",
            "dock_settings": "在 Dock 左侧保留「LY-Dock 偏好设置」金属齿轮图标（默认隐藏，平时直接再次运行软件即可调设置）",
        }

        for sid in VALID_SYSTEM_IDS:
            row = QHBoxLayout()
            pix = QPixmap.fromImage(self.icons.get_system_icon(sid)).scaled(38, 38, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            ico_lbl = QLabel()
            ico_lbl.setPixmap(pix)
            ico_lbl.setFixedSize(42, 42)
            row.addWidget(ico_lbl)

            chk = QCheckBox(SYSTEM_ITEM_LABELS[sid])
            chk.setChecked(sid in self.cfg.left_system_items)
            chk.setStyleSheet("font-weight: 600;")
            chk.toggled.connect(lambda checked, s=sid, cb=chk: self._on_toggle_left_system_item(s, checked, cb))

            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(chk)
            sub_l = QLabel(descriptions.get(sid, ""))
            sub_l.setProperty("role", "hint")
            sub_l.setWordWrap(True)
            col.addWidget(sub_l)
            row.addLayout(col, 1)
            l1.addLayout(row)

        lay.addWidget(c1)
        lay.addStretch(1)
        return page

    def _on_toggle_left_system_item(self, sys_id: str, checked: bool, checkbox: QCheckBox) -> None:
        if checked:
            if sys_id not in self.cfg.left_system_items:
                if not self.dock.can_add_more_items(1):
                    checkbox.blockSignals(True)
                    checkbox.setChecked(False)
                    checkbox.blockSignals(False)
                    QMessageBox.warning(self, "容量已满", "Dock 已达主显示器宽度上限，无法再增加左侧图标。")
                    return
                ordered = [s for s in VALID_SYSTEM_IDS if (s in self.cfg.left_system_items or s == sys_id)]
                self.cfg.left_system_items = ordered
        else:
            self.cfg.left_system_items = [s for s in self.cfg.left_system_items if s != sys_id]
        self._save_and_apply()

    # ------------------------------------------------------------------
    # Page 5: System Behavior, Auto-Start & Safe Exit
    # ------------------------------------------------------------------
    def _build_page_system(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        hdr = QLabel("开机自启、全屏/最大化避让与系统行为")
        hdr.setProperty("role", "section")
        lay.addWidget(hdr)

        c1, l1 = self._make_card()
        l1.addWidget(_make_chk(
            "开机自动启动 LY-Dock（写入当前用户注册表，免管理员弹窗，移动文件夹自动修复路径）",
            self.cfg.auto_start, self._on_autostart_toggled, "font-weight: 600;",
        ))
        l1.addWidget(_make_chk(
            "主屏幕打开全屏游戏 / 视频时自动隐藏 Dock 并挂起渲染（0% 占用，自动排除动态壁纸）",
            self.cfg.fullscreen_autohide,
            lambda c: self._save_and_apply(setattr(self.cfg, "fullscreen_autohide", c)),
            "font-weight: 600;",
        ))
        l1.addWidget(_make_chk(
            "浏览器或软件「窗口最大化」铺满主屏幕时也自动隐藏 Dock（默认开启，不挡网页底部内容）",
            self.cfg.hide_on_maximized,
            lambda c: self._save_and_apply(setattr(self.cfg, "hide_on_maximized", c)),
            "font-weight: 600;",
        ))
        l1.addWidget(_make_chk(
            "窗口最大化隐藏 Dock 时，将鼠标移到主屏幕最底边可临时唤出 Dock（默认关闭，防止全屏/最大化时划过底边跳出）",
            self.cfg.edge_peek_on_maximized,
            lambda c: self._save_and_apply(setattr(self.cfg, "edge_peek_on_maximized", c)),
        ))
        l1.addWidget(_make_chk(
            "单击已运行的软件图标时，优先将其最小化/后台窗口唤回前台（避免重复多开）",
            self.cfg.activate_running_on_launch,
            lambda c: self._save_and_apply(setattr(self.cfg, "activate_running_on_launch", c)),
        ))
        l1.addWidget(_make_chk(
            "在右下角系统托盘保留小图标（单击托盘图标或再次双击 LY-Dock.exe 均可打开本设置界面）",
            self.cfg.show_tray_icon, self._on_tray_checkbox_changed,
        ))
        lay.addWidget(c1)

        c2, l2 = self._make_card()
        info_lbl = QLabel(
            f"版本信息：{APP_DISPLAY_NAME} v{APP_VERSION}\n"
            f"便携配置与网页图标目录：{get_data_dir()}\n"
            "操作方式：Dock 图标支持「单击即启动/唤出」，在右侧图标上「按住左键左右拖动」即可触发丝滑挤开排序动画。"
        )
        info_lbl.setProperty("role", "hint")
        info_lbl.setWordWrap(True)
        l2.addWidget(info_lbl)

        b_row = QHBoxLayout()
        b_row.addWidget(_make_btn("打开配置数据目录", "secondary", lambda: launch_path_safely(str(get_data_dir()))))
        b_row.addStretch(1)
        b_row.addWidget(_make_btn("完全退出 LY-Dock", "danger", self._confirm_quit))
        l2.addLayout(b_row)

        lay.addWidget(c2)
        lay.addStretch(1)
        return page

    def _on_autostart_toggled(self, checked: bool) -> None:
        ok, err = set_autostart_enabled(checked)
        if not ok:
            QMessageBox.warning(self, "设置开机自启失败", f"无法写入注册表：{err}")
            return
        self.cfg.auto_start = checked
        self.cfg_mgr.save()

    def _on_tray_checkbox_changed(self, checked: bool) -> None:
        self.cfg.show_tray_icon = checked
        self.cfg_mgr.save()
        if self._on_tray_toggled:
            self._on_tray_toggled(checked)

    def _save_and_apply(self, _unused=None, refresh_icons: bool = False) -> None:
        self._save_pending = True
        self._save_timer.start()
        self.dock.apply_live_config_update(refresh_icons=refresh_icons, preview_reveal=True)
        if refresh_icons or self._stack.currentIndex() == 2:
            self._refresh_apps_list_and_capacity()
        else:
            self._update_capacity_bar_only()

    def _confirm_quit(self) -> None:
        self._on_quit_app()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.dock.add_items_from_paths(paths)
            self._refresh_apps_list_and_capacity()
            event.acceptProposedAction()
