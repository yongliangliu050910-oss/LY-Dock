"""Direct-Web-Shortcut URL helper, Favicon fetcher, Web-Window Matcher & Vector Icon Generator."""

from __future__ import annotations

import hashlib
import io
import math
from pathlib import Path
import re
from typing import TYPE_CHECKING, Dict, Optional, Tuple
from urllib.parse import urlparse
import urllib.request

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)

if TYPE_CHECKING:
    from PIL import Image

# Popular website recognition table: domain keyword -> (Suggested Title, Brand Key)
KNOWN_WEB_BRANDS: Dict[str, Tuple[str, str]] = {
    "chatgpt.com": ("ChatGPT", "chatgpt"),
    "openai.com": ("ChatGPT", "chatgpt"),
    "claude.ai": ("Claude", "claude"),
    "deepseek.com": ("DeepSeek", "deepseek"),
    "gemini.google.com": ("Gemini", "gemini"),
    "aistudio.google.com": ("AI Studio", "gemini"),
    "github.com": ("GitHub", "github"),
    "bilibili.com": ("Bilibili", "bilibili"),
    "youtube.com": ("YouTube", "youtube"),
    "google.com": ("Google", "google"),
    "baidu.com": ("百度", "baidu"),
    "zhihu.com": ("知乎", "zhihu"),
    "notion.so": ("Notion", "notion"),
    "x.com": ("X", "x_dark"),
    "twitter.com": ("X", "x_dark"),
    "grok.com": ("Grok", "x_dark"),
    "kimi.moonshot.cn": ("Kimi", "kimi"),
    "kimi.com": ("Kimi", "kimi"),
    "doubao.com": ("豆包", "doubao"),
    "yuanbao.tencent.com": ("腾讯元宝", "chatgpt"),
}

APPLE_GRADIENT_PALETTES: Tuple[Tuple[Tuple[int, int, int], Tuple[int, int, int]], ...] = (
    ((16, 163, 127), (11, 99, 78)),     # 0: Emerald Teal (ChatGPT style)
    ((56, 189, 248), (37, 99, 235)),    # 1: Ocean Azure (Safari / DeepSeek style)
    ((139, 92, 246), (79, 70, 229)),    # 2: Aurora Indigo (Gemini / AI style)
    ((249, 115, 22), (194, 65, 12)),    # 3: Warm Terracotta (Claude style)
    ((251, 113, 133), (225, 29, 72)),   # 4: Coral Rose (Bilibili / Media style)
    ((51, 65, 85), (15, 23, 42)),       # 5: Space Obsidian (GitHub / X / Dev style)
)


def normalize_web_url(raw_url: str) -> str:
    s = (raw_url or "").strip()
    if not s:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+\-.]*://", s):
        s = "https://" + s
    return s


def suggest_title_and_brand(raw_url: str) -> Tuple[str, str]:
    url = normalize_web_url(raw_url)
    if not url:
        return "", ""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    if host.startswith("www."):
        host = host[4:]

    for domain_key, (title, brand) in KNOWN_WEB_BRANDS.items():
        if host == domain_key or host.endswith("." + domain_key):
            return title, brand

    if not host:
        return "网页直达", ""
    core = host.split(".")[0]
    return (core[:1].upper() + core[1:]) if core else host, ""


def qimage_to_pil(qim: QImage) -> Image.Image:
    from PIL import Image

    rgba = qim.convertToFormat(QImage.Format_RGBA8888)
    return Image.frombuffer("RGBA", (rgba.width(), rgba.height()), bytes(rgba.constBits()), "raw", "RGBA", 0, 1).copy()


def make_qt_squircle_path(x: float, y: float, size: float, exponent: float = 5.0) -> QPainterPath:
    path = QPainterPath()
    half = size * 0.5
    cx, cy = x + half, y + half
    steps = 140
    inv_n = 2.0 / exponent
    for i in range(steps):
        th = (2.0 * math.pi * i) / steps
        ct, st = math.cos(th), math.sin(th)
        px = cx + half * (1.0 if ct >= 0 else -1.0) * (abs(ct) ** inv_n)
        py = cy + half * (1.0 if st >= 0 else -1.0) * (abs(st) ** inv_n)
        if i == 0:
            path.moveTo(px, py)
        else:
            path.lineTo(px, py)
    path.closeSubpath()
    return path


def generate_vector_web_icon_qimage(
    url: str,
    title: str = "",
    palette_index: Optional[int] = None,
) -> QImage:
    """Render a crisp 2x-supersampled (512->256) zero-white-fringe macOS squircle web icon as QImage (zero PIL)."""
    suggested_title, brand = suggest_title_and_brand(url)
    disp_title = (title or suggested_title or "Web").strip()

    # Render at 512x512 and downsample to 256x256 for razor-sharp edges with zero white fringe
    S = 512
    P = 38.0
    B = S - 2.0 * P  # 436.0
    qim = QImage(S, S, QImage.Format_ARGB32_Premultiplied)
    qim.fill(Qt.transparent)

    p = QPainter(qim)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)

    # Subtle outer drop shadow underneath squircle
    p.setPen(Qt.NoPen)
    for sh_off, sh_pad, sh_a in ((9.0, -4.0, 26), (5.0, -1.0, 38)):
        sh_path = make_qt_squircle_path(P - sh_pad, P - sh_pad + sh_off, B + 2 * sh_pad)
        p.fillPath(sh_path, QColor(0, 0, 0, sh_a))

    sq = make_qt_squircle_path(P, P, B)

    # Pick brand colors or deterministic/selected Apple palette
    brand_palettes: Dict[str, Tuple[Tuple[int, int, int], Tuple[int, int, int]]] = {
        "chatgpt": ((18, 168, 131), (10, 108, 84)),
        "claude": ((217, 119, 87), (176, 82, 52)),
        "deepseek": ((59, 130, 246), (29, 78, 216)),
        "gemini": ((99, 102, 241), (168, 85, 247)),
        "github": ((45, 51, 63), (18, 21, 28)),
        "bilibili": ((251, 114, 153), (229, 72, 118)),
        "youtube": ((248, 58, 58), (190, 18, 30)),
        "google": ((66, 133, 244), (25, 103, 210)),
        "baidu": ((59, 115, 245), (30, 64, 195)),
        "zhihu": ((37, 128, 255), (15, 92, 215)),
        "notion": ((55, 58, 64), (24, 26, 30)),
        "x_dark": ((38, 42, 50), (12, 14, 18)),
        "kimi": ((56, 189, 248), (30, 58, 138)),
        "doubao": ((59, 130, 246), (37, 99, 235)),
    }

    if palette_index is not None:
        c_top, c_bot = APPLE_GRADIENT_PALETTES[palette_index % len(APPLE_GRADIENT_PALETTES)]
    elif brand in brand_palettes:
        c_top, c_bot = brand_palettes[brand]
    else:
        hval = int(hashlib.md5((url or disp_title).encode("utf-8", errors="ignore")).hexdigest()[:6], 16)
        c_top, c_bot = APPLE_GRADIENT_PALETTES[hval % len(APPLE_GRADIENT_PALETTES)]

    bg = QLinearGradient(P, P, P + B * 0.35, P + B)
    bg.setColorAt(0.0, QColor(*c_top))
    bg.setColorAt(1.0, QColor(*c_bot))
    p.fillPath(sq, bg)

    # Strictly CLIP inside squircle so inner sheen NEVER bleeds white pixels outside the silhouette!
    p.save()
    p.setClipPath(sq)

    # Soft top glass ambient sheen
    sheen = QLinearGradient(0, P, 0, P + B * 0.48)
    sheen.setColorAt(0.0, QColor(255, 255, 255, 52))
    sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillRect(QRectF(P, P, B, B * 0.5), sheen)

    # Inset top-only 1.5px directional inner highlight (fades to 0 at bottom -> zero white halo!)
    rim_grad = QLinearGradient(0, P, 0, P + B)
    rim_grad.setColorAt(0.0, QColor(255, 255, 255, 115))
    rim_grad.setColorAt(0.45, QColor(255, 255, 255, 28))
    rim_grad.setColorAt(1.0, QColor(255, 255, 255, 10))
    inner_sq = make_qt_squircle_path(P + 2.0, P + 2.0, B - 4.0)
    p.setPen(QPen(rim_grad, 3.0))
    p.setBrush(Qt.NoBrush)
    p.drawPath(inner_sq)

    # Draw bespoke vector motif for flagship brands OR clean monogram + globe badge
    if brand == "chatgpt" and palette_index is None:
        # Clean geometric 6-petal OpenAI-inspired knot emblem
        p.setPen(QPen(QColor(255, 255, 255, 242), 18.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        cx, cy = 256.0, 256.0
        for k in range(6):
            ang = math.radians(k * 60.0)
            ox = cx + math.cos(ang) * 44.0
            oy = cy + math.sin(ang) * 44.0
            p.drawRoundedRect(QRectF(ox - 54, oy - 54, 108, 108), 38, 38)
    elif brand == "gemini" and palette_index is None:
        # Crisp 4-point Gemini sparkle star
        star = QPainterPath()
        cx, cy, R = 256.0, 256.0, 136.0
        star.moveTo(cx, cy - R)
        star.quadTo(cx, cy, cx + R, cy)
        star.quadTo(cx, cy, cx, cy + R)
        star.quadTo(cx, cy, cx - R, cy)
        star.quadTo(cx, cy, cx, cy - R)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 245))
        p.drawPath(star)
    elif brand == "claude" and palette_index is None:
        # Warm sunburst / asterisk rays emblem
        p.setPen(QPen(QColor(255, 248, 240, 244), 22.0, Qt.SolidLine, Qt.RoundCap))
        cx, cy = 256.0, 256.0
        for k in range(10):
            ang = math.radians(k * 36.0 - 12.0)
            r_in = 24.0
            r_out = 118.0 if (k % 2 == 0) else 92.0
            p.drawLine(
                QPointF(cx + math.cos(ang) * r_in, cy + math.sin(ang) * r_in),
                QPointF(cx + math.cos(ang) * r_out, cy + math.sin(ang) * r_out),
            )
    elif brand == "youtube" and palette_index is None:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 245))
        tri = QPainterPath()
        tri.moveTo(212, 184)
        tri.lineTo(324, 256)
        tri.lineTo(212, 328)
        tri.closeSubpath()
        p.drawPath(tri)
    elif brand == "bilibili" and palette_index is None:
        # Cute minimal TV screen + antenna ears
        p.setPen(QPen(QColor(255, 255, 255, 245), 18.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(195, 146), QPointF(228, 178))
        p.drawLine(QPointF(317, 146), QPointF(284, 178))
        p.drawRoundedRect(QRectF(146, 178, 220, 156), 36, 36)
        p.drawLine(QPointF(206, 242), QPointF(222, 258))
        p.drawLine(QPointF(306, 242), QPointF(290, 258))
    else:
        # Elegant typographic monogram + subtle top-right globe meridian badge
        # Subtle globe watermark in top-right corner
        p.setPen(QPen(QColor(255, 255, 255, 58), 5.0))
        p.setBrush(Qt.NoBrush)
        gx, gy, gr = 382.0, 128.0, 32.0
        p.drawEllipse(QPointF(gx, gy), gr, gr)
        p.drawEllipse(QPointF(gx, gy), gr * 0.48, gr)
        p.drawLine(QPointF(gx - gr, gy), QPointF(gx + gr, gy))

        # Extract clean 1~2 char monogram (supports both Chinese characters & English initials)
        clean = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]", "", disp_title)
        if not clean:
            label = "W"
        elif "\u4e00" <= clean[0] <= "\u9fff":
            label = clean[0]
        else:
            label = clean[:2].capitalize() if len(clean) >= 2 else clean[0].upper()

        font = QFont("Microsoft YaHei UI")
        font.setBold(True)
        font.setPixelSize(196 if len(label) == 1 else 164)
        p.setFont(font)

        # Soft text drop shadow
        p.setPen(QColor(0, 0, 0, 58))
        p.drawText(QRectF(P, P + 10, B, B), Qt.AlignCenter, label)
        p.setPen(QColor(255, 255, 255, 248))
        p.drawText(QRectF(P, P + 2, B, B), Qt.AlignCenter, label)

    p.restore()
    p.end()
    return qim.scaled(256, 256, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def generate_vector_web_icon(
    url: str,
    title: str = "",
    palette_index: Optional[int] = None,
) -> Image.Image:
    """Render vector web icon as PIL RGBA Image for callers/dialogs expecting PIL."""
    return qimage_to_pil(generate_vector_web_icon_qimage(url, title=title, palette_index=palette_index))


def try_fetch_website_favicon(raw_url: str, timeout_sec: float = 2.6) -> Optional[Image.Image]:
    """Try fetching a high-res official site icon (`apple-touch-icon` / Google S2 256px / `/favicon.ico`).

    Returns raw PIL RGBA Image (>= 48x48) if reachable, or None cleanly on timeout/offline.
    """
    from PIL import Image
    url = normalize_web_url(raw_url)
    if not url:
        return None
    try:
        parsed = urlparse(url)
        host = parsed.hostname or ""
        scheme = parsed.scheme or "https"
        if not host:
            return None
    except Exception:
        return None

    origin = f"{scheme}://{host}"
    candidates = [
        f"https://www.google.com/s2/favicons?domain={host}&sz=256",
        f"https://icons.duckduckgo.com/ip3/{host}.ico",
        f"{origin}/apple-touch-icon.png",
        f"{origin}/favicon.ico",
    ]
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    best_img: Optional[Image.Image] = None
    for cand_url in candidates:
        try:
            req = urllib.request.Request(cand_url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                data = resp.read(512 * 1024)
            if not data or len(data) < 64:
                continue
            im = Image.open(io.BytesIO(data))
            # If ICO has multiple sizes, pick largest frame!
            if getattr(im, "format", "") == "ICO" and hasattr(im, "ico"):
                try:
                    sizes = sorted(im.ico.sizes(), key=lambda s: s[0] * s[1], reverse=True)
                    if sizes:
                        im = im.ico.getimage(sizes[0])
                except Exception:
                    pass
            rgba = im.convert("RGBA")
            if rgba.width >= 64 and rgba.getchannel("A").getbbox() is not None:
                return rgba
            if best_img is None and rgba.width >= 32 and rgba.getchannel("A").getbbox() is not None:
                best_img = rgba
        except Exception:
            continue
    return best_img


# ---------------------------------------------------------------------------
# Browser Window -> Standalone Dock Web Shortcut Matcher
# ---------------------------------------------------------------------------
KNOWN_BROWSER_EXES = {
    "chrome.exe", "msedge.exe", "quark.exe", "firefox.exe", "brave.exe",
    "vivaldi.exe", "opera.exe", "arc.exe", "doubao.exe", "qqbrowser.exe",
    "360chrome.exe", "360chrx.exe", "360se.exe", "liebao.exe", "maxthon.exe",
    "centbrowser.exe", "waterfox.exe", "zen.exe", "thorium.exe", "ungoogled-chromium.exe",
}

_DOMAIN_TITLE_ALIASES: Dict[str, Tuple[str, ...]] = {
    "chatgpt.com": ("chatgpt",), "openai.com": ("chatgpt", "openai"),
    "claude.ai": ("claude",), "deepseek.com": ("deepseek", "深度求索"),
    "aistudio.google.com": ("ai studio", "google ai studio"), "gemini.google.com": ("gemini",),
    "github.com": ("github",), "bilibili.com": ("bilibili", "哔哩哔哩"),
    "youtube.com": ("youtube",), "google.com": ("google",),
    "baidu.com": ("百度", "baidu"), "zhihu.com": ("知乎", "zhihu"),
    "notion.so": ("notion",), "x.com": ("x", "twitter"), "twitter.com": ("twitter", "x"),
    "grok.com": ("grok",), "kimi.moonshot.cn": ("kimi",), "kimi.com": ("kimi",),
    "doubao.com": ("豆包", "doubao"), "yuanbao.tencent.com": ("腾讯元宝", "元宝"),
    "feishu.cn": ("飞书", "lark"), "weibo.com": ("微博", "weibo"),
    "xiaohongshu.com": ("小红书",), "douyin.com": ("抖音",),
    "taobao.com": ("淘宝",), "jd.com": ("京东",),
}

_NEUTRAL_BROWSER_TITLES = {
    "新标签页", "新建标签页", "new tab", "空白页", "无标题", "untitled", "about:blank",
    "主页", "起始页", "start page", "设置", "settings", "历史记录", "history",
    "下载", "下载内容", "downloads", "扩展程序", "extensions", "书签", "bookmarks",
}

_ZW_CHARS_RE = re.compile(r"[\u200b\u200c\u200d\u200e\u200f\ufeff]")
_BROWSER_SUFFIX_RE = re.compile(
    r"\s*[-–—]\s*(?:google\s+chrome|microsoft\s*edge|mozilla\s+firefox|firefox|"
    r"brave|vivaldi|opera|arc|quark|夸克(?:浏览器)?|豆包(?:浏览器)?|qq浏览器|"
    r"360(?:极速|安全)?浏览器|chromium|waterfox|zen\s+browser|cent\s+browser)\s*$",
    flags=re.IGNORECASE,
)
_EDGE_EXTRA_PAGES_RE = re.compile(
    r"\s*[-–—]\s*(?:和另外\s*\d+\s*个页面|and\s+\d+\s+more\s+pages?)\s*$",
    flags=re.IGNORECASE,
)
_EDGE_PROFILE_RE = re.compile(
    r"\s*[-–—]\s*(?:个人|工作|用户配置\s*\d+|Personal|Work|Profile\s*\d+|InPrivate|无痕模式|隐私模式)\s*$",
    flags=re.IGNORECASE,
)
_GENERIC_HOST_STEMS = {"www", "chat", "mail", "docs", "app", "web", "home", "portal", "login", "auth", "m"}


def _extract_host(raw_url: str) -> str:
    url = normalize_web_url(raw_url)
    if not url:
        return ""
    try:
        h = (urlparse(url).hostname or "").lower()
    except Exception:
        return ""
    return h[4:] if h.startswith("www.") else h


def extract_browser_page_title(raw_win_title: str) -> str:
    """Strip trailing browser/profile suffixes (e.g. ' - Google Chrome', ' - 个人 - Microsoft Edge')."""
    s = _ZW_CHARS_RE.sub("", (raw_win_title or "")).strip()
    if not s:
        return ""
    s = _BROWSER_SUFFIX_RE.sub("", s).strip()
    s = _EDGE_PROFILE_RE.sub("", s).strip()
    s = _EDGE_EXTRA_PAGES_RE.sub("", s).strip()
    return s


def _title_contains_token(pt_low: str, token: str) -> bool:
    tok = token.strip().lower()
    if not tok or not pt_low:
        return False
    is_ascii = all(ord(c) < 128 for c in tok)
    if is_ascii:
        if len(tok) == 1:
            return pt_low == tok or pt_low.endswith((" / " + tok, " - " + tok, " | " + tok))
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", pt_low))
    return tok in pt_low


def score_page_title_against_web_item(page_title: str, item_name: str, item_url: str) -> int:
    """Return match specificity score (`> 0` if `page_title` belongs to `(item_name, item_url)`)."""
    pt = (page_title or "").strip()
    pt_low = pt.lower()
    if not pt_low or pt_low in _NEUTRAL_BROWSER_TITLES or pt_low.startswith(("chrome://", "edge://", "about:")):
        return 0

    host = _extract_host(item_url)
    tokens: list[str] = []

    clean_name = (item_name or "").strip().lower()
    if clean_name and clean_name not in ("网页直达", "未命名应用", "web"):
        tokens.append(clean_name)

    if host:
        tokens.append(host)
        for d_key, aliases in _DOMAIN_TITLE_ALIASES.items():
            if host == d_key or host.endswith("." + d_key):
                tokens.extend(aliases)
                break
        stem = host.split(".")[0]
        if len(stem) >= 4 and stem not in _GENERIC_HOST_STEMS:
            tokens.append(stem)

    best = 0
    sub_bonus = host.count(".") * 15 if host else 0
    for tok in tokens:
        tl = tok.strip().lower()
        if not tl:
            continue
        if pt_low == tl:
            best = max(best, 1000 + len(tl) * 12 + sub_bonus)
        elif _title_contains_token(pt_low, tl):
            if pt_low.endswith((" - " + tl, " · " + tl, " | " + tl, "_" + tl, " / " + tl)):
                best = max(best, 620 + len(tl) * 12 + sub_bonus)
            else:
                best = max(best, 220 + len(tl) * 12 + sub_bonus)
    return best


def is_neutral_or_other_known_site_title(page_title: str, bound_item_url: str) -> bool:
    """Return True if `page_title` is a blank/new-tab page or clearly belongs to a different known website."""
    pt_low = (page_title or "").strip().lower()
    if not pt_low or pt_low in _NEUTRAL_BROWSER_TITLES or pt_low.startswith(("chrome://", "edge://", "about:")):
        return True

    bound_host = _extract_host(bound_item_url)
    bound_root = ".".join(bound_host.split(".")[-2:]) if bound_host else ""

    for d_key, aliases in _DOMAIN_TITLE_ALIASES.items():
        d_root = ".".join(d_key.split(".")[-2:])
        if bound_root and d_root == bound_root:
            continue
        for al in aliases:
            if _title_contains_token(pt_low, al):
                return True
    return False
