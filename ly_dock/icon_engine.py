"""macOS Sequoia Icon Rendering & Zero-White-Fringe Smart Squircle Beautifier Engine."""

from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
from typing import TYPE_CHECKING, Dict, Optional, Tuple

from PySide6.QtCore import QFileInfo, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QFileIconProvider

from ly_dock.config import DockItemConfig, get_icon_cache_dir
from ly_dock.web_icon_gen import generate_vector_web_icon_qimage, make_qt_squircle_path, qimage_to_pil
from ly_dock.win32_native import extract_high_res_icon

if TYPE_CHECKING:
    from PIL import Image

ICON_CANVAS = 256
SQUIRCLE_PAD = 19  # Leaves clean room for baked soft macOS drop shadow inside 256x256 canvas

SYSTEM_ITEM_LABELS: Dict[str, str] = {
    "win": "Windows 开始",
    "folder": "文件资源管理器",
    "trash": "废纸篓",
    "mission": "多任务调度中心",
    "search": "全局聚焦搜索",
    "win_settings": "Windows 系统设置",
    "dock_settings": "LY-Dock 偏好设置",
}


def pil_to_qimage(im: Image.Image) -> QImage:
    """Convert PIL RGBA to premultiplied ARGB32 QImage (eliminates OpenGL bilinear dark seams!)."""
    rgba = im.convert("RGBA")
    raw = rgba.tobytes("raw", "RGBA")
    qim = QImage(raw, rgba.width, rgba.height, rgba.width * 4, QImage.Format_RGBA8888).copy()
    return qim.convertToFormat(QImage.Format_ARGB32_Premultiplied)


def qpixmap_to_pil(pix: QPixmap) -> Image.Image:
    return qimage_to_pil(pix.toImage())


# ---------------------------------------------------------------------------
# Continuous-Curvature Apple Superellipse Mask & Zero-White-Fringe Bevel
# ---------------------------------------------------------------------------
_MASK_CACHE: Dict[Tuple[int, int, float], Image.Image] = {}


def build_superellipse_mask(canvas_size: int = ICON_CANVAS, pad: int = SQUIRCLE_PAD, exponent: float = 5.0) -> Image.Image:
    from PIL import Image, ImageDraw

    key = (canvas_size, pad, exponent)
    if key in _MASK_CACHE:
        return _MASK_CACHE[key]

    ss = 4
    W = canvas_size * ss
    half = (canvas_size / 2.0 - pad) * ss
    cx = W / 2.0
    cy = W / 2.0

    poly = []
    steps = 280
    inv_n = 2.0 / exponent
    for i in range(steps):
        theta = (2.0 * math.pi * i) / steps
        ct = math.cos(theta)
        st = math.sin(theta)
        x = cx + half * (1.0 if ct >= 0 else -1.0) * (abs(ct) ** inv_n)
        y = cy + half * (1.0 if st >= 0 else -1.0) * (abs(st) ** inv_n)
        poly.append((x, y))

    hi = Image.new("L", (W, W), 0)
    ImageDraw.Draw(hi).polygon(poly, fill=255)
    mask = hi.resize((canvas_size, canvas_size), Image.Resampling.LANCZOS)
    _MASK_CACHE[key] = mask
    return mask


def _add_inset_specular_sheen(base_rgba: Image.Image, mask: Image.Image, light_plate: bool = True) -> Image.Image:
    """Add subtle top-only inner sheen strictly ERODED inside `mask` -> ZERO outer white fringe!"""
    from PIL import Image, ImageChops, ImageFilter

    S = base_rgba.width
    # Erode 1 step inward FIRST so the outer anti-aliased boundary pixels are NEVER touched by white!
    inward_outer = mask.filter(ImageFilter.MinFilter(3))
    inward_core = inward_outer.filter(ImageFilter.MinFilter(3))
    rim_alpha = ImageChops.subtract(inward_outer, inward_core)

    grad_1d = Image.new("RGBA", (1, S), (0, 0, 0, 0))
    gpx = grad_1d.load()
    top_alpha = 155 if light_plate else 78
    for y in range(S):
        t = y / max(1, S - 1)
        # Fade completely to 0 below 55% height so bottom & side dark edges never get a white border!
        fade = max(0.0, 1.0 - t / 0.55) ** 1.6
        gpx[0, y] = (255, 255, 255, int(top_alpha * fade))

    grad = grad_1d.resize((S, S), Image.Resampling.BILINEAR)
    grad.putalpha(ImageChops.multiply(grad.getchannel("A"), rim_alpha))
    return Image.alpha_composite(base_rgba, grad)


def _bake_outer_drop_shadow(fg_rgba: Image.Image) -> Image.Image:
    """Bake a clean soft macOS drop shadow underneath the 256x256 icon so runtime needs only 1 premultiplied draw."""
    from PIL import Image, ImageFilter

    S = fg_rgba.width
    alpha = fg_rgba.getchannel("A")
    sh_alpha = alpha.point(lambda a: int(a * 0.28))
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    tint = Image.new("RGBA", (S, S), (8, 12, 20, 255))
    tint.putalpha(sh_alpha)
    sh.paste(tint, (0, 5))
    sh = sh.filter(ImageFilter.GaussianBlur(radius=5.2))
    return Image.alpha_composite(sh, fg_rgba)


# ---------------------------------------------------------------------------
# Smart 3-Category Windows App Icon Classifier & Squircle Plate Compositor
# ---------------------------------------------------------------------------
def _analyze_icon_category(cropped: Image.Image) -> Tuple[str, float, Tuple[int, int, int]]:
    from PIL import Image

    small = cropped.resize((64, 64), Image.Resampling.BILINEAR)
    a = small.getchannel("A")
    apx = a.load()
    rgb_px = small.load()

    corner_coords = [
        (x, y)
        for cx0, cy0 in ((0, 0), (58, 0), (0, 58), (58, 58))
        for y in range(cy0, cy0 + 6)
        for x in range(cx0, cx0 + 6)
    ]
    corner_opaque = sum(1 for x, y in corner_coords if apx[x, y] > 180) / len(corner_coords)

    edge_mid_coords = (
        [(x, 1) for x in range(20, 44)]
        + [(x, 62) for x in range(20, 44)]
        + [(1, y) for y in range(20, 44)]
        + [(62, y) for y in range(20, 44)]
    )
    edge_mid_opaque = sum(1 for x, y in edge_mid_coords if apx[x, y] > 180) / len(edge_mid_coords)

    total_opaque = 0.0
    r_sum = g_sum = b_sum = 0.0
    sat_w_sum = 0.0
    sr_sum = sg_sum = sb_sum = 0.0
    for y in range(64):
        for x in range(64):
            r, g, b, al = rgb_px[x, y]
            if al > 60:
                w = al / 255.0
                total_opaque += w
                r_sum += r * w
                g_sum += g * w
                b_sum += b * w
                mx, mn = max(r, g, b), min(r, g, b)
                sat = (mx - mn) / 255.0 + 0.12
                sw = w * sat
                sat_w_sum += sw
                sr_sum += r * sw
                sg_sum += g * sw
                sb_sum += b * sw

    fill_ratio = total_opaque / (64.0 * 64.0)
    if total_opaque > 0:
        mean_r, mean_g, mean_b = r_sum / total_opaque, g_sum / total_opaque, b_sum / total_opaque
        lum = (0.299 * mean_r + 0.587 * mean_g + 0.114 * mean_b) / 255.0
    else:
        lum = 0.5

    if sat_w_sum > 0:
        dom_rgb = (int(sr_sum / sat_w_sum), int(sg_sum / sat_w_sum), int(sb_sum / sat_w_sum))
    else:
        dom_rgb = (70, 130, 210)

    aspect = cropped.width / max(1.0, float(cropped.height))
    is_near_square = 0.88 <= aspect <= 1.13

    if is_near_square and fill_ratio > 0.86 and corner_opaque > 0.55 and edge_mid_opaque > 0.85:
        return "full_square", lum, dom_rgb
    # Rounded-square icons have flat straight mid-edges (edge_mid_opaque >= 0.78, unlike circles <= 0.50) & transparent corners
    if is_near_square and fill_ratio >= 0.74 and corner_opaque < 0.30 and edge_mid_opaque >= 0.78:
        return "already_rounded", lum, dom_rgb
    return "irregular", lum, dom_rgb


def _build_plate_background(
    size: int,
    mask: Image.Image,
    style: str,
    icon_luminance: float,
    dom_rgb: Tuple[int, int, int],
) -> Tuple[Image.Image, bool]:
    from PIL import Image

    effective_style = style
    if effective_style == "white_jade" and icon_luminance > 0.84:
        effective_style = "obsidian"

    if effective_style == "obsidian":
        top_c = (44, 50, 66)
        bot_c = (20, 24, 34)
        is_light = False
    elif effective_style == "adaptive_tint":
        dr, dg, db = dom_rgb
        top_c = (min(255, int(dr * 0.48 + 42)), min(255, int(dg * 0.48 + 44)), min(255, int(db * 0.48 + 52)))
        bot_c = (max(12, int(dr * 0.24 + 14)), max(14, int(dg * 0.24 + 16)), max(18, int(db * 0.24 + 22)))
        is_light = False
    else:
        top_c = (255, 255, 255)
        bot_c = (232, 238, 247)
        is_light = True

    grad_1d = Image.new("RGBA", (1, size))
    gpx = grad_1d.load()
    for y in range(size):
        t = y / max(1, size - 1)
        r = int(top_c[0] * (1.0 - t) + bot_c[0] * t)
        g = int(top_c[1] * (1.0 - t) + bot_c[1] * t)
        b = int(top_c[2] * (1.0 - t) + bot_c[2] * t)
        gpx[0, y] = (r, g, b, 255)
    plate = grad_1d.resize((size, size), Image.Resampling.BILINEAR)
    plate.putalpha(mask)
    plate = _add_inset_specular_sheen(plate, mask, light_plate=is_light)
    return plate, is_light


def beautify_app_icon_pil(
    raw_im: Image.Image,
    enable_squircle: bool = True,
    plate_style: str = "white_jade",
) -> Image.Image:
    from PIL import Image, ImageChops, ImageFilter

    im = raw_im.convert("RGBA")
    bbox = im.getchannel("A").getbbox()
    if not bbox:
        return Image.new("RGBA", (ICON_CANVAS, ICON_CANVAS), (0, 0, 0, 0))

    cropped = im.crop(bbox)
    active_box = ICON_CANVAS - 2 * SQUIRCLE_PAD  # 218px

    if not enable_squircle:
        scale = min(active_box / max(1, cropped.width), active_box / max(1, cropped.height))
        nw = max(1, int(round(cropped.width * scale)))
        nh = max(1, int(round(cropped.height * scale)))
        resized = cropped.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (ICON_CANVAS, ICON_CANVAS), (0, 0, 0, 0))
        canvas.paste(resized, ((ICON_CANVAS - nw) // 2, (ICON_CANVAS - nh) // 2), resized)
        return _bake_outer_drop_shadow(canvas)

    category, lum, dom_rgb = _analyze_icon_category(cropped)
    mask = build_superellipse_mask(ICON_CANVAS, SQUIRCLE_PAD)

    if category == "full_square":
        filled = cropped.resize((active_box, active_box), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (ICON_CANVAS, ICON_CANVAS), (0, 0, 0, 0))
        canvas.paste(filled, (SQUIRCLE_PAD, SQUIRCLE_PAD))
        canvas.putalpha(ImageChops.multiply(canvas.getchannel("A"), mask))
        canvas = _add_inset_specular_sheen(canvas, mask, light_plate=(lum > 0.6))
        return _bake_outer_drop_shadow(canvas)

    if category == "already_rounded":
        resized = cropped.resize((active_box, active_box), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (ICON_CANVAS, ICON_CANVAS), (0, 0, 0, 0))
        canvas.paste(resized, (SQUIRCLE_PAD, SQUIRCLE_PAD), resized)
        return _bake_outer_drop_shadow(canvas)

    # Category A: Irregular / cutout glyph (Antigravity, Gemini, Kazumi cat, Chrome, VS Code, etc.)
    plate, is_light = _build_plate_background(ICON_CANVAS, mask, plate_style, lum, dom_rgb)

    glyph_target = int(round(active_box * 0.70))
    scale = min(glyph_target / max(1, cropped.width), glyph_target / max(1, cropped.height))
    gw = max(1, int(round(cropped.width * scale)))
    gh = max(1, int(round(cropped.height * scale)))
    glyph = cropped.resize((gw, gh), Image.Resampling.LANCZOS)

    gx = (ICON_CANVAS - gw) // 2
    gy = (ICON_CANVAS - gh) // 2 - 1

    shadow_layer = Image.new("RGBA", (ICON_CANVAS, ICON_CANVAS), (0, 0, 0, 0))
    shadow_alpha = glyph.getchannel("A").point(lambda a: int(a * (0.20 if is_light else 0.42)))
    shadow_tint = Image.new("RGBA", (gw, gh), (15, 23, 42, 255))
    shadow_tint.putalpha(shadow_alpha)
    shadow_layer.paste(shadow_tint, (gx, gy + 5))
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=4.2))
    shadow_layer.putalpha(ImageChops.multiply(shadow_layer.getchannel("A"), mask))

    out = Image.alpha_composite(plate, shadow_layer)
    glyph_layer = Image.new("RGBA", (ICON_CANVAS, ICON_CANVAS), (0, 0, 0, 0))
    glyph_layer.paste(glyph, (gx, gy), glyph)
    composed = Image.alpha_composite(out, glyph_layer)
    return _bake_outer_drop_shadow(composed)


# ---------------------------------------------------------------------------
# 2x-Supersampled Zero-White-Fringe (`零白边`) macOS Vector System Icons
# ---------------------------------------------------------------------------
def _draw_clipped_inner_sheen(p: QPainter, sq_path: QPainterPath, P: float, B: float, top_alpha: int = 85) -> None:
    """Draw a delicate top-only inner sheen strictly INSIDE `sq_path` -> ZERO outer white fringe!"""
    p.save()
    p.setClipPath(sq_path)
    inner_sq = make_qt_squircle_path(P + 2.5, P + 2.5, B - 5.0)
    rg = QLinearGradient(0, P, 0, P + B * 0.65)
    rg.setColorAt(0.0, QColor(255, 255, 255, top_alpha))
    rg.setColorAt(0.55, QColor(255, 255, 255, int(top_alpha * 0.18)))
    rg.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.setPen(QPen(rg, 3.2))
    p.setBrush(Qt.NoBrush)
    p.drawPath(inner_sq)
    p.restore()


def _make_asymmetric_round_rect(
    x: float,
    y: float,
    w: float,
    h: float,
    r_tl: float,
    r_tr: float,
    r_br: float,
    r_bl: float,
) -> QPainterPath:
    """Build a crisp asymmetric rounded rectangle (outer-curved / inner-taut Win11 pane)."""
    path = QPainterPath()
    path.moveTo(x + r_tl, y)
    path.lineTo(x + w - r_tr, y)
    if r_tr > 0:
        path.quadTo(x + w, y, x + w, y + r_tr)
    path.lineTo(x + w, y + h - r_br)
    if r_br > 0:
        path.quadTo(x + w, y + h, x + w - r_br, y + h)
    path.lineTo(x + r_bl, y + h)
    if r_bl > 0:
        path.quadTo(x, y + h, x, y + h - r_bl)
    path.lineTo(x, y + r_tl)
    if r_tl > 0:
        path.quadTo(x, y, x + r_tl, y)
    path.closeSubpath()
    return path


def render_macos_system_icon(sys_id: str, trash_full: bool = False) -> QImage:
    """Render 512x512 -> 256x256 supersampled premultiplied macOS system icon with zero white halo."""
    # 2x supersampled coordinate space (512x512, scaled by 2.0 from 256 grid)
    HI = 512
    img_hi = QImage(HI, HI, QImage.Format_ARGB32_Premultiplied)
    img_hi.fill(Qt.transparent)

    p = QPainter(img_hi)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    p.scale(2.0, 2.0)

    S = 256.0
    P = float(SQUIRCLE_PAD)
    B = S - 2.0 * P  # 218.0

    # Baked soft outer drop shadow for squircle-based system icons
    if sys_id not in ("folder", "trash"):
        p.setPen(Qt.NoPen)
        for dy_s, ex_s, al_s in ((5.0, 1.5, 26), (2.5, 0.4, 38)):
            sh_sq = make_qt_squircle_path(P - ex_s, P - ex_s + dy_s, B + 2 * ex_s)
            p.fillPath(sh_sq, QColor(6, 10, 18, al_s))

    if sys_id == "win":
        # Porcelain-White Squircle Base + Crisp 4-Color Crystal Windows Emblem (R1 taut outer shoulders)
        sq = make_qt_squircle_path(P, P, B)
        bg = QLinearGradient(0, P, 0, P + B)
        bg.setColorAt(0.0, QColor(255, 255, 255))
        bg.setColorAt(0.65, QColor(249, 250, 252))
        bg.setColorAt(1.0, QColor(237, 241, 247))
        p.fillPath(sq, bg)
        _draw_clipped_inner_sheen(p, sq, P, B, top_alpha=195)

        pane_size = 63.5
        gap = 7.2
        outer_r = 10.5
        inner_r = 2.2
        tot = pane_size * 2.0 + gap
        sx = (S - tot) / 2.0
        sy = 127.4 - tot / 2.0  # Subtle -0.6px optical lift for proud upright posture

        pane_specs = [
            (sx, sy, outer_r, inner_r, inner_r, inner_r, QColor(255, 110, 78), QColor(234, 56, 56)),
            (sx + pane_size + gap, sy, inner_r, outer_r, inner_r, inner_r, QColor(58, 218, 118), QColor(14, 176, 116)),
            (sx, sy + pane_size + gap, inner_r, inner_r, inner_r, outer_r, QColor(62, 198, 250), QColor(10, 152, 232)),
            (sx + pane_size + gap, sy + pane_size + gap, inner_r, inner_r, outer_r, inner_r, QColor(255, 210, 54), QColor(242, 152, 8)),
        ]
        p.setPen(Qt.NoPen)
        for px, py, rtl, rtr, rbr, rbl, _, _ in pane_specs:
            sh_path = _make_asymmetric_round_rect(px, py + 3.0, pane_size, pane_size, rtl, rtr, rbr, rbl)
            p.fillPath(sh_path, QColor(15, 23, 42, 28))

        for idx, (px, py, rtl, rtr, rbr, rbl, c_top, c_bot) in enumerate(pane_specs):
            pane_path = _make_asymmetric_round_rect(px, py, pane_size, pane_size, rtl, rtr, rbr, rbl)
            pg = QLinearGradient(px, py, px + pane_size, py + pane_size)
            pg.setColorAt(0.0, c_top)
            pg.setColorAt(1.0, c_bot)
            p.fillPath(pane_path, pg)

            p.save()
            p.setClipPath(pane_path)
            sg = QLinearGradient(0, py, 0, py + pane_size * 0.36)
            sg.setColorAt(0.0, QColor(255, 255, 255, 76 if idx < 2 else 48))
            sg.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(QRectF(px, py, pane_size, pane_size * 0.36), sg)
            p.restore()

    elif sys_id == "folder":
        # Golden-Yellow macOS 3D Rounded Folder (zero white outer border!)
        fx, fy, fw, fh = 20.0, 38.0, 216.0, 182.0

        # Soft folder shadow
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(8, 12, 20, 46))
        p.drawRoundedRect(QRectF(fx + 2, fy + 56, fw - 4, fh - 50), 32.0, 32.0)

        back = QPainterPath()
        back.moveTo(fx, fy + 28)
        back.quadTo(fx, fy, fx + 28, fy)
        back.lineTo(fx + 74, fy)
        back.cubicTo(fx + 86, fy, fx + 92, fy + 5, fx + 100, fy + 15)
        back.lineTo(fx + 106, fy + 21)
        back.lineTo(fx + fw - 28, fy + 21)
        back.quadTo(fx + fw, fy + 21, fx + fw, fy + 49)
        back.lineTo(fx + fw, fy + fh - 28)
        back.quadTo(fx + fw, fy + fh, fx + fw - 28, fy + fh)
        back.lineTo(fx + 28, fy + fh)
        back.quadTo(fx, fy + fh, fx, fy + fh - 28)
        back.closeSubpath()

        g_back = QLinearGradient(0, fy, 0, fy + fh)
        g_back.setColorAt(0.0, QColor(245, 158, 11))
        g_back.setColorAt(1.0, QColor(180, 83, 9))
        p.fillPath(back, g_back)

        # Inner white document sheet
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 252, 240, 242))
        p.drawRoundedRect(QRectF(fx + 16, fy + 33, fw - 32, 42), 13.0, 13.0)

        p.setBrush(QColor(120, 53, 15, 46))
        p.drawRoundedRect(QRectF(fx + 2, fy + 46, fw - 4, 24), 16.0, 16.0)

        # Front honey-gold pocket (strictly clipped interior highlight -> zero white fringe!)
        pocket_rect = QRectF(fx, fy + 51, fw, fh - 51)
        pocket_path = QPainterPath()
        pocket_path.addRoundedRect(pocket_rect, 31.0, 31.0)
        g_front = QLinearGradient(0, pocket_rect.top(), 0, pocket_rect.bottom())
        g_front.setColorAt(0.0, QColor(253, 224, 71))
        g_front.setColorAt(0.14, QColor(250, 204, 21))
        g_front.setColorAt(0.68, QColor(245, 158, 11))
        g_front.setColorAt(1.0, QColor(217, 119, 6))
        p.fillPath(pocket_path, g_front)

        p.save()
        p.setClipPath(pocket_path)
        p.setPen(QPen(QColor(255, 252, 210, 195), 2.4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(fx + 22, pocket_rect.top() + 5.0), QPointF(fx + fw - 22, pocket_rect.top() + 5.0))
        p.restore()

    elif sys_id == "trash":
        # Soft basket drop shadow
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(8, 12, 20, 50))
        p.drawEllipse(QRectF(72, 218, 112, 20))

        body = QPainterPath()
        body.moveTo(58, 60)
        body.lineTo(198, 60)
        body.lineTo(182, 215)
        body.quadTo(180, 230, 162, 230)
        body.lineTo(94, 230)
        body.quadTo(76, 230, 74, 215)
        body.closeSubpath()

        g_metal = QLinearGradient(58, 60, 198, 220)
        g_metal.setColorAt(0.0, QColor(226, 232, 240))
        g_metal.setColorAt(0.35, QColor(241, 245, 249))
        g_metal.setColorAt(0.70, QColor(186, 198, 214))
        g_metal.setColorAt(1.0, QColor(130, 145, 166))
        p.fillPath(body, g_metal)

        p.save()
        p.setClipPath(body)
        p.setPen(QPen(QColor(71, 85, 105, 95), 3.0, Qt.SolidLine, Qt.RoundCap))
        for rx_top, rx_bot in ((92, 98), (116, 118), (140, 138), (164, 158)):
            p.drawLine(QPointF(rx_top, 84), QPointF(rx_bot, 206))
        p.restore()

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(212, 220, 232))
        p.drawEllipse(QRectF(56, 44, 144, 30))
        p.setBrush(QColor(58, 70, 88))
        p.drawEllipse(QRectF(66, 49, 124, 20))

        if trash_full:
            for cx, cy, rad, col in (
                (104, 54, 17, QColor(241, 245, 249)),
                (132, 50, 20, QColor(250, 252, 255)),
                (156, 56, 15, QColor(218, 226, 236)),
                (118, 60, 14, QColor(232, 238, 246)),
            ):
                p.setBrush(col)
                p.setPen(QPen(QColor(100, 116, 139, 120), 1.2))
                p.drawEllipse(QPointF(cx, cy), rad, rad * 0.78)

    elif sys_id == "mission":
        sq = make_qt_squircle_path(P, P, B)
        bg = QLinearGradient(P, P, P + B, P + B)
        bg.setColorAt(0.0, QColor(56, 189, 248))
        bg.setColorAt(0.52, QColor(99, 102, 241))
        bg.setColorAt(1.0, QColor(30, 27, 75))
        p.fillPath(sq, bg)
        _draw_clipped_inner_sheen(p, sq, P, B, top_alpha=90)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 238))
        p.drawRoundedRect(QRectF(49, 61, 85, 55), 12, 12)
        p.setBrush(QColor(186, 230, 253, 225))
        p.drawRoundedRect(QRectF(146, 69, 59, 47), 11, 11)
        p.setBrush(QColor(224, 231, 255, 240))
        p.drawRoundedRect(QRectF(66, 134, 124, 57), 13, 13)

    elif sys_id == "search":
        sq = make_qt_squircle_path(P, P, B)
        bg = QLinearGradient(0, P, 0, P + B)
        bg.setColorAt(0.0, QColor(74, 152, 248))
        bg.setColorAt(1.0, QColor(29, 78, 216))
        p.fillPath(sq, bg)
        _draw_clipped_inner_sheen(p, sq, P, B, top_alpha=95)

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 245), 15.0, Qt.SolidLine, Qt.RoundCap))
        p.drawEllipse(QPointF(114, 114), 39, 39)
        p.drawLine(QPointF(143, 143), QPointF(181, 181))

    elif sys_id == "win_settings":
        sq = make_qt_squircle_path(P, P, B)
        bg = QLinearGradient(0, P, 0, P + B)
        bg.setColorAt(0.0, QColor(78, 92, 114))
        bg.setColorAt(1.0, QColor(28, 36, 52))
        p.fillPath(sq, bg)
        _draw_clipped_inner_sheen(p, sq, P, B, top_alpha=75)

        for cy, knob_x, accent in ((86, 158, QColor(56, 189, 248)), (128, 96, QColor(148, 163, 184)), (170, 152, QColor(52, 211, 153))):
            p.setPen(Qt.NoPen)
            p.setBrush(accent)
            p.drawRoundedRect(QRectF(62, cy - 12, 132, 24), 12, 12)
            p.setBrush(QColor(255, 255, 255))
            p.drawEllipse(QPointF(knob_x, cy), 10, 10)

    else:
        # dock_settings: Brushed Dark-Titanium macOS System Settings Gear (zero white border!)
        sq = make_qt_squircle_path(P, P, B)
        bg = QLinearGradient(0, P, 0, P + B)
        bg.setColorAt(0.0, QColor(136, 148, 166))
        bg.setColorAt(1.0, QColor(54, 65, 82))
        p.fillPath(sq, bg)
        _draw_clipped_inner_sheen(p, sq, P, B, top_alpha=90)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(26, 33, 46, 225))
        p.drawEllipse(QPointF(128, 128), 76, 76)

        p.setPen(QPen(QColor(238, 242, 248), 13.5, Qt.SolidLine, Qt.RoundCap))
        for deg in range(0, 360, 30):
            rad = math.radians(deg)
            p.drawLine(
                QPointF(128 + math.cos(rad) * 43, 128 + math.sin(rad) * 43),
                QPointF(128 + math.cos(rad) * 62, 128 + math.sin(rad) * 62),
            )
        rg = QRadialGradient(128, 118, 50)
        rg.setColorAt(0.0, QColor(248, 250, 252))
        rg.setColorAt(1.0, QColor(148, 163, 184))
        p.setPen(Qt.NoPen)
        p.setBrush(rg)
        p.drawEllipse(QPointF(128, 128), 45, 45)
        p.setBrush(QColor(30, 41, 59))
        p.drawEllipse(QPointF(128, 128), 17, 17)

    p.end()
    return img_hi.scaled(ICON_CANVAS, ICON_CANVAS, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def render_ly_dock_app_icon(size: int = ICON_CANVAS) -> QImage:
    """Render the official LY-Dock Liquid Glass brand emblem (2x supersampled, zero white edge)."""
    hi = max(512, int(size) * 2)
    scale = hi / 256.0
    img_hi = QImage(hi, hi, QImage.Format_ARGB32_Premultiplied)
    img_hi.fill(Qt.transparent)

    p = QPainter(img_hi)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
    p.scale(scale, scale)

    P = float(SQUIRCLE_PAD)
    B = float(ICON_CANVAS - 2 * SQUIRCLE_PAD)
    rect = QRectF(P, P, B, B)
    sq = make_qt_squircle_path(P, P, B)

    # Glossy Apple sky-cyan -> electric cobalt -> indigo Liquid Glass squircle body
    body = QLinearGradient(rect.topLeft(), rect.bottomRight())
    body.setColorAt(0.0, QColor(96, 198, 250))
    body.setColorAt(0.46, QColor(74, 140, 248))
    body.setColorAt(1.0, QColor(92, 102, 242))
    p.fillPath(sq, body)

    # Soft inner specular top dome sheen strictly clipped inside squircle
    p.save()
    p.setClipPath(sq)
    sheen_rect = QRectF(P + 3.0, P + 3.0, B - 6.0, B * 0.56)
    sh_grad = QLinearGradient(0.0, rect.top(), 0.0, rect.center().y())
    sh_grad.setColorAt(0.0, QColor(255, 255, 255, 138))
    sh_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(sh_grad)
    p.drawRoundedRect(sheen_rect, B * 0.21, B * 0.21)

    # Crisp glass rim highlight strictly inside squircle boundary (zero outer halo!)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 185), 4.0))
    p.drawPath(sq)
    p.restore()

    # Bold centered "LY" brand monogram in upper glass field (crisp geometric bold without cold font-table scan)
    font = QFont("Segoe UI")
    font.setWeight(QFont.ExtraBold)
    font.setPixelSize(68)
    font.setLetterSpacing(QFont.AbsoluteSpacing, -2.0)
    p.setFont(font)
    p.setPen(QColor(24, 52, 130, 72))
    p.drawText(QRectF(P, P + B * 0.09 + 2.8, B, B * 0.45), Qt.AlignCenter, "LY")
    p.setPen(QColor(255, 255, 255, 252))
    p.drawText(QRectF(P, P + B * 0.09, B, B * 0.45), Qt.AlignCenter, "LY")

    # Sculpted translucent Liquid Glass mini-Dock capsule in lower half
    pill_w = B * 0.74
    pill_h = B * 0.255
    cx = P + B * 0.5
    cy = P + B * 0.5
    pill_rect = QRectF(cx - pill_w * 0.5, cy + B * 0.135, pill_w, pill_h)
    p.setBrush(QColor(255, 255, 255, 86))
    p.setPen(QPen(QColor(255, 255, 255, 232), 2.8))
    p.drawRoundedRect(pill_rect, pill_h * 0.46, pill_h * 0.46)

    # 4 crystalline rounded mini app tiles resting inside the mini-Dock pill
    ic_sz = pill_h * 0.62
    gap = pill_w * 0.058
    start_x = cx - (4.0 * ic_sz + 3.0 * gap) * 0.5
    tile_cols = [
        QColor(255, 255, 255, 245),
        QColor(186, 230, 253, 245),
        QColor(224, 231, 255, 245),
        QColor(255, 255, 255, 245),
    ]
    p.setPen(Qt.NoPen)
    for idx, col in enumerate(tile_cols):
        ix = start_x + idx * (ic_sz + gap)
        iy = pill_rect.center().y() - ic_sz * 0.5
        p.setBrush(col)
        p.drawRoundedRect(QRectF(ix, iy, ic_sz, ic_sz), 7.2, 7.2)

    p.end()
    return img_hi.scaled(int(size), int(size), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


# ---------------------------------------------------------------------------
# High-Level Cached Icon Provider
# ---------------------------------------------------------------------------
class IconCacheService:
    def __init__(self) -> None:
        self._mem_cache: Dict[str, QImage] = {}
        self._sys_cache: Dict[Tuple[str, bool], QImage] = {}
        self._app_brand_icon: Optional[QImage] = None
        self._qt_provider: Optional[QFileIconProvider] = None

    def get_app_brand_icon(self) -> QImage:
        if self._app_brand_icon is None:
            brand_cache = get_icon_cache_dir() / "app_brand_v1.png"
            if brand_cache.exists():
                qim = QImage(str(brand_cache))
                if not qim.isNull():
                    self._app_brand_icon = qim.convertToFormat(QImage.Format_ARGB32_Premultiplied)
                    return self._app_brand_icon
            rendered = render_ly_dock_app_icon(ICON_CANVAS)
            try:
                rendered.save(str(brand_cache), "PNG")
            except Exception:
                pass
            self._app_brand_icon = rendered
        return self._app_brand_icon

    def get_system_icon(self, sys_id: str, trash_full: bool = False) -> QImage:
        key = (sys_id, trash_full if sys_id == "trash" else False)
        if key not in self._sys_cache:
            self._sys_cache[key] = render_macos_system_icon(sys_id, trash_full=key[1])
        return self._sys_cache[key]

    def get_app_icon(
        self,
        item: DockItemConfig,
        global_squircle: bool,
        plate_style: str,
    ) -> QImage:
        eff_squircle = global_squircle if item.use_squircle is None else bool(item.use_squircle)
        cust_mtime = ""
        if item.custom_icon_path and os.path.exists(item.custom_icon_path):
            try:
                cust_mtime = str(int(os.path.getmtime(item.custom_icon_path)))
            except Exception:
                cust_mtime = "1"

        raw_sig = f"{item.item_type}|{item.path}|{item.target_exe}|{item.custom_icon_path}:{cust_mtime}|sq={int(eff_squircle)}|st={plate_style}|v3"
        digest = hashlib.sha1(raw_sig.encode("utf-8", errors="ignore")).hexdigest()[:20]

        if digest in self._mem_cache:
            return self._mem_cache[digest]

        cache_file: Path = get_icon_cache_dir() / f"{digest}.png"
        if cache_file.exists():
            qim = QImage(str(cache_file))
            if not qim.isNull():
                qim = qim.convertToFormat(QImage.Format_ARGB32_Premultiplied)
                self._mem_cache[digest] = qim
                return qim

        def _cache_pil(im: Image.Image, save_disk: bool = True) -> QImage:
            if save_disk:
                try:
                    im.save(str(cache_file), format="PNG")
                except Exception:
                    pass
            out_qim = pil_to_qimage(im)
            self._mem_cache[digest] = out_qim
            return out_qim

        # 1. Custom icon file (e.g. generated web icon, fetched favicon, or user-chosen PNG/ICO)
        if item.custom_icon_path and os.path.exists(item.custom_icon_path):
            try:
                from PIL import Image

                cust_im = Image.open(item.custom_icon_path).convert("RGBA")
                if item.item_type == "web" and cust_im.size == (256, 256) and "gen_" in os.path.basename(item.custom_icon_path):
                    return _cache_pil(cust_im)
                return _cache_pil(beautify_app_icon_pil(cust_im, enable_squircle=eff_squircle, plate_style=plate_style))
            except Exception:
                pass

        # 2. Direct Web URL item without custom icon on disk (pure Qt fast-path, zero PIL import)
        if item.item_type == "web" or item.path.lower().startswith(("http://", "https://")):
            web_qim = generate_vector_web_icon_qimage(item.path, item.name)
            try:
                web_qim.save(str(cache_file), "PNG")
            except Exception:
                pass
            self._mem_cache[digest] = web_qim
            return web_qim

        # 3. Local Windows App / Shortcut / MSIX Package
        pil_raw = extract_high_res_icon(item.path, item.target_exe)
        if pil_raw is None:
            if self._qt_provider is None:
                self._qt_provider = QFileIconProvider()
            target = item.path if os.path.exists(item.path) else item.target_exe
            if target and os.path.exists(target):
                pix = self._qt_provider.icon(QFileInfo(target)).pixmap(256, 256)
                if not pix.isNull():
                    pil_raw = qpixmap_to_pil(pix)

        if pil_raw is None:
            fb_qim = generate_vector_web_icon_qimage(item.name, item.name, palette_index=5)
            self._mem_cache[digest] = fb_qim
            return fb_qim

        return _cache_pil(beautify_app_icon_pil(pil_raw, enable_squircle=eff_squircle, plate_style=plate_style))

    def clear_memory_cache(self) -> None:
        self._mem_cache.clear()
        self._sys_cache.clear()
