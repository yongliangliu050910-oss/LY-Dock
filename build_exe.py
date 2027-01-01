"""One-click lean `.exe` builder for LY-Dock (Anaconda-safe, bloat-free).

Usage:
    python build_exe.py            # Recommended: instant-startup portable folder `dist/LY-Dock/LY-Dock.exe`
    python build_exe.py --zip      # Also package clean shareable archive `dist/LY-dock.zip`
    python build_exe.py --onefile  # Optional: single-file `dist/LY-Dock.exe`

Automatically:
1. Renders a crisp multi-resolution (16..256px) `assets/ly_dock.ico` application icon.
2. Strips out heavy unrelated Anaconda scientific packages & unused Qt6 modules (Qml/WebEngine/3D/PyQt5/numpy).
3. Packages `LY-Dock.exe` in `--noconsole` GUI mode ready to copy to any Windows 10 / 11 PC.
"""

from __future__ import annotations

import ctypes
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parent


def generate_app_ico() -> Path:
    """Render official LY-Dock Liquid Glass brand icon (`assets/ly_dock.ico`)."""
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication

    from ly_dock.icon_engine import qpixmap_to_pil, render_ly_dock_app_icon

    _app = QApplication.instance() or QApplication([])
    qim = render_ly_dock_app_icon(256)
    pil_im = qpixmap_to_pil(QPixmap.fromImage(qim))

    assets_dir = ROOT / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    ico_path = assets_dir / "ly_dock.ico"
    pil_im.save(
        str(ico_path),
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return ico_path


# Heavy modules commonly preinstalled in Anaconda that LY-Dock never uses
EXCLUDED_MODULES = [
    "PyQt5",
    "PyQt6",
    "PyQtWebEngine",
    "tkinter",
    "numpy",
    "scipy",
    "pandas",
    "matplotlib",
    "PIL.ImageQt",
    "IPython",
    "jupyter",
    "notebook",
    "pytest",
    "unittest",
    "sqlite3",
    "sqlalchemy",
    "cryptography",
    "lxml",
    "zmq",
    "numba",
    "sklearn",
    "cv2",
    "torch",
    "tensorflow",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtMultimedia",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtNetwork",
    "PySide6.QtPdf",
    "PySide6.QtSql",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "win32ui",
]


def _read_pe_imports(pe_path: Path) -> set[str]:
    """Return lowercase DLL names directly imported by a PE binary."""
    try:
        data = pe_path.read_bytes()
        if len(data) < 0x100 or data[:2] != b"MZ":
            return set()
        pe_off = int.from_bytes(data[0x3C:0x40], "little")
        magic = int.from_bytes(data[pe_off + 24 : pe_off + 26], "little")
        is_64 = (magic == 0x20B)
        num_sec = int.from_bytes(data[pe_off + 6 : pe_off + 8], "little")
        opt_size = int.from_bytes(data[pe_off + 20 : pe_off + 22], "little")
        dd_off = pe_off + 24 + (112 if is_64 else 96)
        imp_rva = int.from_bytes(data[dd_off + 8 : dd_off + 12], "little")
        if imp_rva == 0:
            return set()
        sec_off = pe_off + 24 + opt_size
        secs = []
        for i in range(num_sec):
            so = sec_off + i * 40
            vsize = int.from_bytes(data[so + 8 : so + 12], "little")
            va = int.from_bytes(data[so + 12 : so + 16], "little")
            rsize = int.from_bytes(data[so + 16 : so + 20], "little")
            rptr = int.from_bytes(data[so + 20 : so + 24], "little")
            secs.append((va, max(vsize, rsize), rptr))

        def _rva_to_off(rva: int):
            for va, sz, rptr in secs:
                if va <= rva < va + sz:
                    return rptr + (rva - va)
            return None

        off = _rva_to_off(imp_rva)
        if off is None:
            return set()
        out: set[str] = set()
        while off + 20 <= len(data):
            name_rva = int.from_bytes(data[off + 12 : off + 16], "little")
            if name_rva == 0:
                break
            noff = _rva_to_off(name_rva)
            if noff is not None:
                end = data.find(b"\x00", noff)
                if end > noff:
                    out.add(data[noff:end].decode("ascii", errors="ignore").lower())
            off += 20
        return out
    except Exception:
        return set()


def _prune_unused_bundle_bloat(staged_dir: Path) -> None:
    """Remove unused Qt plugins & unreferenced heavy DLLs verified via PE import table."""
    internal = staged_dir / "_internal"
    if not internal.is_dir():
        return

    unused_rel_paths = [
        "PySide6/plugins/imageformats/qpdf.dll",
        "PySide6/plugins/imageformats/qsvg.dll",
        "PySide6/plugins/iconengines/qsvgicon.dll",
        "PySide6/plugins/platforms/qdirect2d.dll",
        "PySide6/plugins/platforms/qminimal.dll",
        "PySide6/plugins/platforms/qoffscreen.dll",
        "PySide6/plugins/generic/qtuiotouchplugin.dll",
        "PySide6/plugins/networkinformation",
        "PySide6/plugins/tls",
        "win32/win32ui.pyd",
    ]
    for rel in unused_rel_paths:
        p = internal / rel
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        elif p.is_file():
            p.unlink(missing_ok=True)

    candidate_dlls = [
        "Qt6Pdf.dll",
        "Qt6Svg.dll",
        "Qt6Network.dll",
        "gio-2.0-0.dll",
        "gmodule-2.0-0.dll",
        "gobject-2.0-0.dll",
        "glib-2.0-0.dll",
        "gthread-2.0-0.dll",
        "win32/mfc140u.dll",
        "mfc140u.dll",
    ]
    for _ in range(3):
        all_imported: set[str] = set()
        for bin_f in staged_dir.rglob("*"):
            if bin_f.is_file() and bin_f.suffix.lower() in (".exe", ".pyd", ".dll"):
                all_imported |= _read_pe_imports(bin_f)
        removed_any = False
        for cand in candidate_dlls:
            cp = internal / cand
            if cp.is_file() and cp.name.lower() not in all_imported:
                cp.unlink(missing_ok=True)
                removed_any = True
        if not removed_any:
            break


def _sync_tree_preserving_userdata(staged_dir: Path, target_dir: Path) -> None:
    """Sync PyInstaller output into `target_dir` while pruning stale `_internal` files and preserving `user_data`."""
    target_dir.mkdir(parents=True, exist_ok=True)
    target_internal = target_dir / "_internal"
    staged_internal = staged_dir / "_internal"
    if target_internal.is_dir() and staged_internal.is_dir():
        for existing in sorted(target_internal.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            rel = existing.relative_to(target_internal)
            staged_eq = staged_internal / rel
            if existing.is_file() and not staged_eq.is_file():
                try:
                    existing.unlink()
                except OSError:
                    pass
            elif existing.is_dir() and not staged_eq.is_dir():
                try:
                    existing.rmdir()
                except OSError:
                    pass

    for src in staged_dir.rglob("*"):
        rel = src.relative_to(staged_dir)
        dst = target_dir / rel
        if src.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(str(src), str(dst))
        except PermissionError:
            # Unchanged Qt/CRT DLL still mapped by Windows handle -> safe if identical byte size
            if dst.is_file() and dst.stat().st_size == src.stat().st_size:
                continue
            raise


def build(onefile: bool = False, clean: bool = True, make_zip: bool = False) -> int:
    print("[1/2] Generating multi-resolution LY-Dock icon...")
    ico_path = generate_app_ico()
    print(f"      Icon saved to: {ico_path}")

    # Stop running LY-Dock.exe first so LY-Dock.exe itself can be replaced
    subprocess.run(["taskkill", "/F", "/T", "/IM", "LY-Dock.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.4)

    staging_root = Path(tempfile.mkdtemp(prefix="ly_dock_pyi_dist_"))
    try:
        mode_flag = "--onefile" if onefile else "--onedir"
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--distpath",
            str(staging_root),
        ]
        if clean:
            cmd.append("--clean")
        cmd.extend([
            "--noconsole",
            mode_flag,
            "--name",
            "LY-Dock",
            "--icon",
            str(ico_path),
        ])
        for mod in EXCLUDED_MODULES:
            cmd.extend(["--exclude-module", mod])

        # Ensure pywin32 COM shortcut/scheduler & lazy Pillow modules bundle cleanly across PCs
        for hidden in (
            "win32com",
            "win32com.client",
            "pythoncom",
            "pywintypes",
            "PIL.Image",
            "PIL.ImageChops",
            "PIL.ImageDraw",
            "PIL.ImageFilter",
        ):
            cmd.extend(["--hidden-import", hidden])

        cmd.append(str(ROOT / "main.py"))

        print(f"[2/2] Running PyInstaller ({mode_flag})...")
        res = subprocess.run(cmd, cwd=str(ROOT))
        if res.returncode != 0:
            return res.returncode

        dist_root = ROOT / "dist"
        dist_root.mkdir(parents=True, exist_ok=True)
        if onefile:
            out_target = dist_root / "LY-Dock.exe"
            shutil.copy2(str(staging_root / "LY-Dock.exe"), str(out_target))
        else:
            staged_app = staging_root / "LY-Dock"
            _prune_unused_bundle_bloat(staged_app)
            out_target = dist_root / "LY-Dock" / "LY-Dock.exe"
            _sync_tree_preserving_userdata(staged_app, dist_root / "LY-Dock")
            if make_zip or (dist_root / "LY-dock.zip").exists():
                for old_z in dist_root.glob("*.zip"):
                    try:
                        old_z.unlink()
                    except OSError:
                        pass
                zip_out = dist_root / "LY-dock.zip"
                print(f"[3/3] Packaging clean shareable archive: {zip_out} ...")
                with zipfile.ZipFile(str(zip_out), "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                    for f in staged_app.rglob("*"):
                        if f.is_file():
                            arcname = Path("LY-dock") / f.relative_to(staged_app)
                            zf.write(str(f), str(arcname))
                print(f"      Clean shareable zip ready: {zip_out}")

        try:
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
        except Exception:
            pass

        print(f"\nBuild succeeded! Executable ready at:\n  {out_target}")
        return 0
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)


if __name__ == "__main__":
    use_onefile = "--onefile" in sys.argv[1:]
    do_clean = "--no-clean" not in sys.argv[1:]
    want_zip = "--zip" in sys.argv[1:]
    sys.exit(build(onefile=use_onefile, clean=do_clean, make_zip=want_zip))
