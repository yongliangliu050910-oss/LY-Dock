"""Portable configuration & state manager with atomic writes and schema migration.

Guarantees:
1. All paths anchor to the `.exe` directory when packaged (immune to Windows startup `C:\\Windows\\System32` CWD).
2. Atomic write via `.tmp` + `os.replace` so unexpected power loss never corrupts `config.json`.
3. Schema versioning (v1 -> v2) + automatic `.bak` backup before migrations.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Dict, List, Optional
import uuid

from version import CONFIG_SCHEMA_VERSION

VALID_SYSTEM_IDS = ("win", "folder", "trash", "mission", "search", "win_settings", "dock_settings")


def get_app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    d = get_app_root() / "user_data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_icon_cache_dir() -> Path:
    d = get_data_dir() / "icon_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_web_icons_dir() -> Path:
    d = get_data_dir() / "web_icons"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_log_dir() -> Path:
    d = get_data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _migrate_v1_to_v2(raw: dict) -> dict:
    """Upgrade v1 config seamlessly: enable fullscreen/maximized auto-hide & airy bounce defaults."""
    out = dict(raw)
    out["hide_on_maximized"] = True
    out.setdefault("edge_peek_on_maximized", False)
    out.setdefault("bounce_height_pct", 82)
    out.setdefault("bounce_duration_ms", 560)
    return out


@dataclass
class DockItemConfig:
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str = ""
    path: str = ""                 # .lnk / .exe / .url / folder OR https://... web URL
    target_exe: str = ""           # Resolved executable path for background process matching
    working_dir: str = ""
    arguments: str = ""
    custom_process_name: str = ""
    use_squircle: Optional[bool] = None
    item_type: str = "app"         # "app" | "web"
    custom_icon_path: str = ""     # Custom generated/fetched PNG icon path (for web links or custom overrides)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "DockItemConfig":
        raw_path = str(d.get("path") or "")
        inferred_type = "web" if raw_path.lower().startswith(("http://", "https://")) else "app"
        itype = str(d.get("item_type") or inferred_type)
        if itype not in ("app", "web"):
            itype = inferred_type
        return cls(
            id=str(d.get("id") or uuid.uuid4().hex[:12]),
            name=str(d.get("name") or "未命名应用"),
            path=raw_path,
            target_exe=str(d.get("target_exe") or ""),
            working_dir=str(d.get("working_dir") or ""),
            arguments=str(d.get("arguments") or ""),
            custom_process_name=str(d.get("custom_process_name") or ""),
            use_squircle=d.get("use_squircle", None) if isinstance(d.get("use_squircle"), bool) else None,
            item_type=itype,
            custom_icon_path=str(d.get("custom_icon_path") or ""),
        )


@dataclass
class DockConfig:
    schema_version: int = CONFIG_SCHEMA_VERSION

    # Liquid Glass & visual appearance
    glass_engine: str = "liquid"            # "liquid" | "native_dwm"
    refraction_strength: int = 52           # 0..100
    chromatic_aberration: int = 45          # 0..100
    glass_blur: int = 8                     # 0..32 px
    glass_saturation: int = 180             # 20..300 %
    glass_opacity: int = 20                 # 4..92 %
    glass_theme: str = "dark"               # "dark" | "light"
    capture_fps: int = 30                   # 15..60 fps

    # Smart macOS Squircle Icon Beautifier
    squircle_beautify_enabled: bool = True
    squircle_plate_style: str = "white_jade"  # "white_jade" | "obsidian" | "adaptive_tint"

    # Sizing, magnification, bounce physics & fine-grained pixel positioning
    base_icon_size: int = 50                # 32..84 px
    hover_magnification: float = 1.48       # 1.00..2.00 x
    icon_spacing: int = 10                  # 4..24 px
    bottom_offset: int = 10                 # 0..220 px
    horizontal_offset: int = 0              # -1000..+1000 px
    bounce_enabled: bool = True
    bounce_height_pct: int = 82             # 8..160 % of base_icon_size
    bounce_duration_ms: int = 560           # 320..950 ms single-hop duration

    # Left System Quick Zone
    left_system_items: List[str] = field(default_factory=lambda: ["win", "folder"])

    # Right User Apps Zone & Locked Shortcut Folder
    shortcut_folder: str = ""
    web_browser_path: str = ""              # "" = follow Windows default browser; or path to browser .exe
    right_items: List[DockItemConfig] = field(default_factory=list)

    # System & lifecycle behavior
    minimize_anim_mode: str = "genie"       # "genie" (classic funnel) | "scale" (direct shrink) | "off"
    genie_minimize_enabled: bool = True     # Synced legacy boolean
    auto_start: bool = False
    fullscreen_autohide: bool = True        # Auto-hide when primary screen is covered
    hide_on_maximized: bool = True          # Default True: hide when browser/app is maximized covering screen!
    edge_peek_on_maximized: bool = False    # Default False: never pop out when mouse passes bottom area in fullscreen/maximized
    activate_running_on_launch: bool = True
    show_tray_icon: bool = True

    def clamp_and_sanitize(self) -> None:
        if self.glass_engine not in ("liquid", "native_dwm"):
            self.glass_engine = "liquid"
        self.refraction_strength = max(0, min(100, int(self.refraction_strength)))
        self.chromatic_aberration = max(0, min(100, int(self.chromatic_aberration)))
        self.glass_blur = max(0, min(32, int(self.glass_blur)))
        self.glass_saturation = max(20, min(300, int(self.glass_saturation)))
        self.glass_opacity = max(4, min(92, int(self.glass_opacity)))
        if self.glass_theme not in ("dark", "light"):
            self.glass_theme = "dark"
        self.capture_fps = max(15, min(60, int(self.capture_fps)))

        if self.squircle_plate_style not in ("white_jade", "obsidian", "adaptive_tint"):
            self.squircle_plate_style = "white_jade"

        self.base_icon_size = max(32, min(84, int(self.base_icon_size)))
        self.hover_magnification = max(1.0, min(2.0, round(float(self.hover_magnification), 2)))
        self.icon_spacing = max(4, min(24, int(self.icon_spacing)))
        self.bottom_offset = max(0, min(240, int(self.bottom_offset)))
        self.horizontal_offset = max(-1000, min(1000, int(self.horizontal_offset)))
        self.bounce_height_pct = max(8, min(160, int(self.bounce_height_pct)))
        self.bounce_duration_ms = max(320, min(950, int(self.bounce_duration_ms)))
        if self.minimize_anim_mode not in ("genie", "scale", "off"):
            self.minimize_anim_mode = "genie" if self.genie_minimize_enabled else "off"
        self.genie_minimize_enabled = (self.minimize_anim_mode != "off")
        self.web_browser_path = str(self.web_browser_path or "").strip()

        seen_sys = []
        for sid in self.left_system_items:
            if sid in VALID_SYSTEM_IDS and sid not in seen_sys:
                seen_sys.append(sid)
        self.left_system_items = seen_sys


class ConfigManager:
    def __init__(self, config_path: Optional[Path] = None) -> None:
        self.path: Path = config_path or (get_data_dir() / "config.json")
        self.config: DockConfig = self.load()

    def load(self) -> DockConfig:
        if not self.path.exists():
            cfg = DockConfig()
            cfg.clamp_and_sanitize()
            self.save(cfg)
            return cfg

        try:
            raw_text = self.path.read_text(encoding="utf-8")
            raw = json.loads(raw_text)
            if not isinstance(raw, dict):
                raise ValueError("Root JSON is not an object")

            old_ver = int(raw.get("schema_version", 1))
            migrated = False
            if old_ver < CONFIG_SCHEMA_VERSION:
                bak = self.path.with_suffix(f".v{old_ver}.bak.json")
                try:
                    shutil.copy2(self.path, bak)
                except Exception:
                    pass
                if old_ver <= 1:
                    raw = _migrate_v1_to_v2(raw)
                raw["schema_version"] = CONFIG_SCHEMA_VERSION
                migrated = True

            items = [DockItemConfig.from_dict(x) for x in raw.get("right_items", []) if isinstance(x, dict)]
            if "minimize_anim_mode" not in raw and "genie_minimize_enabled" in raw:
                raw["minimize_anim_mode"] = "genie" if bool(raw.get("genie_minimize_enabled")) else "off"
            kwargs = {k: v for k, v in raw.items() if k in DockConfig.__dataclass_fields__ and k != "right_items"}
            cfg = DockConfig(**kwargs, right_items=items)
            cfg.clamp_and_sanitize()
            if migrated:
                self.save(cfg)
            return cfg
        except Exception:
            try:
                corrupt_bak = self.path.with_suffix(".corrupt.bak.json")
                shutil.copy2(self.path, corrupt_bak)
            except Exception:
                pass
            cfg = DockConfig()
            cfg.clamp_and_sanitize()
            self.save(cfg)
            return cfg

    def save(self, cfg: Optional[DockConfig] = None) -> None:
        target = cfg or self.config
        target.clamp_and_sanitize()
        self.config = target
        self.path.parent.mkdir(parents=True, exist_ok=True)

        payload = asdict(target)
        tmp_path = self.path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, self.path)
