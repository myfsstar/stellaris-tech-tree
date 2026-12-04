#!/usr/bin/env python3
"""Universal incremental sync & WebP icon transcoder for Stellaris and Victoria 3.

Automatically discovers Steam installations and library folders across drives
(via Windows Registry / standard macOS & Linux Steam paths + libraryfolders.vdf
+ appmanifest_<appid>.acf), then incrementally mirrors gameplay scripts,
localization files, version metadata, and web-ready WebP icons.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")

DEFAULT_TARGET_ROOT = Path(__file__).resolve().parent / "data"
WEBP_QUALITY = 85
CACHE_FILENAME = ".icon_cache.json"
MANIFEST_FILENAME = "manifest.json"

GAMES: dict[str, dict[str, Any]] = {
    "stellaris": {
        "display_name": "Stellaris",
        "app_id": "281990",
        "steam_folder": "Stellaris",
        "env_var": "STELLARIS_DIR",
        "version_file": "launcher-settings.json",
        "text_mirrors": [
            {"src": "common", "dst": "common", "exclude_dirs": []},
            {"src": "events", "dst": "events", "exclude_dirs": []},
            {
                "src": "interface",
                "dst": "interface_gfx",
                "files": ["*.gfx"],
                "exclude_dirs": [],
            },
            {
                "src": "localisation/simp_chinese",
                "dst": "localisation/simp_chinese",
                "exclude_dirs": [],
            },
            {
                "src": "localisation/english",
                "dst": "localisation/english",
                "exclude_dirs": [],
            },
        ],
        "icon_root": "gfx/interface/icons",
        "icon_dirs": [
            "technologies",
            "buildings",
            "districts",
            "ship_parts",
            "modules",
            "megastructures",
            "megastructure_modules",
            "traditions",
            "ascension_perks",
            "decisions",
            "resolutions",
            "mutations",
            "deposits",
            "traits",
            "jobs",
        ],
    },
    "victoria3": {
        "display_name": "Victoria 3",
        "app_id": "529340",
        "steam_folder": "Victoria 3",
        "env_var": "VICTORIA3_DIR",
        "version_file": "launcher/launcher-settings.json",
        "text_mirrors": [
            {
                "src": "game/common",
                "dst": "common",
                "exclude_dirs": [
                    "dna_data",
                    "coat_of_arms",
                    "ethnicities",
                    "genes",
                    "character_templates",
                ],
            },
            {"src": "game/events", "dst": "events", "exclude_dirs": []},
            {
                "src": "game/localization/simp_chinese",
                "dst": "localization/simp_chinese",
                "exclude_dirs": [],
            },
            {
                "src": "game/localization/english",
                "dst": "localization/english",
                "exclude_dirs": [],
            },
        ],
        "icon_root": "game/gfx/interface/icons",
        "icon_dirs": [
            "goods_icons",
            "building_icons",
            "production_method_icons",
            "company_icons",
            "invention_icons",
            "ig_icons",
            "ig_trait_icons",
            "ideology_icons",
            "law_icons",
            "institution_icons",
            "pops_icons",
            "principles_icons",
        ],
    },
}


# ---------------------------------------------------------------------------
# Valve VDF / ACF parser & Steam library auto-discovery
# ---------------------------------------------------------------------------

_VDF_TOKEN_RE = re.compile(r'"((?:[^"\\]|\\.)*)"|(\{)|(\})')


def _unescape_vdf(value: str) -> str:
    return value.replace("\\\\", "\\").replace('\\"', '"')


def parse_vdf(text: str) -> dict[str, Any]:
    """Parse Valve KeyValues (.vdf / .acf) into nested dicts (keys lowercased)."""
    tokens: list[tuple[str, str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("//"):
            continue
        for m in _VDF_TOKEN_RE.finditer(stripped):
            if m.group(1) is not None:
                tokens.append(("STR", _unescape_vdf(m.group(1))))
            elif m.group(2) is not None:
                tokens.append(("LBRACE", "{"))
            elif m.group(3) is not None:
                tokens.append(("RBRACE", "}"))

    idx = 0
    n = len(tokens)

    def parse_block() -> dict[str, Any]:
        nonlocal idx
        obj: dict[str, Any] = {}
        while idx < n:
            kind, val = tokens[idx]
            if kind == "RBRACE":
                idx += 1
                break
            if kind != "STR":
                idx += 1
                continue
            key = val.lower()
            idx += 1
            if idx >= n:
                break
            next_kind, next_val = tokens[idx]
            if next_kind == "LBRACE":
                idx += 1
                obj[key] = parse_block()
            elif next_kind == "STR":
                idx += 1
                obj[key] = next_val
        return obj

    return parse_block()


def discover_steam_roots(extra_steam_dir: Path | None = None) -> list[Path]:
    """Locate Steam installation roots on Windows, macOS, and Linux."""
    candidates: list[Path] = []

    if extra_steam_dir:
        candidates.append(extra_steam_dir)
    env_steam = os.environ.get("STEAM_DIR")
    if env_steam:
        candidates.append(Path(env_steam))

    if sys.platform == "win32":
        try:
            import winreg

            reg_locations = [
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamExe"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
            ]
            for hive, subkey, value_name in reg_locations:
                try:
                    with winreg.OpenKey(hive, subkey) as k:
                        raw, _ = winreg.QueryValueEx(k, value_name)
                        if isinstance(raw, str) and raw.strip():
                            p = Path(raw)
                            if value_name == "SteamExe":
                                p = p.parent
                            candidates.append(p)
                except OSError:
                    continue
        except ImportError:
            pass

        for default_win in (
            Path(r"C:\Program Files (x86)\Steam"),
            Path(r"C:\Program Files\Steam"),
        ):
            candidates.append(default_win)
    elif sys.platform == "darwin":
        candidates.append(Path.home() / "Library/Application Support/Steam")
    else:
        candidates.extend(
            [
                Path.home() / ".local/share/Steam",
                Path.home() / ".steam/steam",
                Path.home() / ".steam/root",
                Path.home() / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
            ]
        )

    seen: set[str] = set()
    roots: list[Path] = []
    for c in candidates:
        try:
            resolved = c.expanduser().resolve()
        except OSError:
            continue
        key = str(resolved).lower() if sys.platform == "win32" else str(resolved)
        if key not in seen and resolved.exists():
            seen.add(key)
            roots.append(resolved)
    return roots


def discover_steam_libraries(extra_steam_dir: Path | None = None) -> list[Path]:
    """Return all Steam library root directories (containing steamapps/)."""
    libraries: list[Path] = []
    seen: set[str] = set()

    def add_lib(path: Path) -> None:
        try:
            resolved = path.expanduser().resolve()
        except OSError:
            return
        # Normalize if user passed .../steamapps or .../steamapps/common directly
        if resolved.name.lower() == "common" and resolved.parent.name.lower() == "steamapps":
            resolved = resolved.parent.parent
        elif resolved.name.lower() == "steamapps":
            resolved = resolved.parent
        key = str(resolved).lower() if sys.platform == "win32" else str(resolved)
        if key not in seen and resolved.exists():
            seen.add(key)
            libraries.append(resolved)

    for root in discover_steam_roots(extra_steam_dir):
        add_lib(root)
        for vdf_rel in ("steamapps/libraryfolders.vdf", "config/libraryfolders.vdf"):
            vdf_path = root / vdf_rel
            if not vdf_path.is_file():
                continue
            try:
                parsed = parse_vdf(vdf_path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            lf = parsed.get("libraryfolders", parsed)
            if not isinstance(lf, dict):
                continue
            for entry in lf.values():
                if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                    add_lib(Path(entry["path"]))
                elif isinstance(entry, str) and ("/" in entry or "\\" in entry):
                    add_lib(Path(entry))

    return libraries


def _is_valid_game_dir(path: Path, cfg: dict[str, Any]) -> bool:
    if not path.is_dir():
        return False
    first_mirror_src = path / cfg["text_mirrors"][0]["src"]
    return first_mirror_src.is_dir()


def resolve_game_dir(
    game_key: str,
    cfg: dict[str, Any],
    libraries: list[Path],
    *,
    explicit_dir: Path | None = None,
    extra_steam_dir: Path | None = None,
) -> tuple[Path | None, str]:
    """Resolve a game's installation directory. Returns (path, source_description)."""
    # 1. Explicit CLI flag
    if explicit_dir is not None:
        p = explicit_dir.expanduser().resolve()
        if _is_valid_game_dir(p, cfg):
            return p, "Specified via CLI argument"
        return None, f"Invalid path specified via CLI argument: {p}"

    # 2. Environment variable
    env_val = os.environ.get(cfg["env_var"])
    if env_val:
        p = Path(env_val).expanduser().resolve()
        if _is_valid_game_dir(p, cfg):
            return p, f"Environment variable {cfg['env_var']}"

    # 3. Direct common folder if user passed --steam-dir pointing at steamapps/common
    if extra_steam_dir is not None:
        direct = extra_steam_dir.expanduser().resolve() / cfg["steam_folder"]
        if _is_valid_game_dir(direct, cfg):
            return direct, "Direct match via --steam-dir"

    app_id = cfg["app_id"]

    # 4. Steam appmanifest_<appid>.acf across all discovered Steam libraries
    for lib in libraries:
        acf = lib / "steamapps" / f"appmanifest_{app_id}.acf"
        if acf.is_file():
            try:
                data = parse_vdf(acf.read_text(encoding="utf-8", errors="replace"))
                app_state = data.get("appstate", data)
                installdir = app_state.get("installdir") if isinstance(app_state, dict) else None
                if isinstance(installdir, str) and installdir.strip():
                    candidate = lib / "steamapps" / "common" / installdir
                    if _is_valid_game_dir(candidate, cfg):
                        return candidate, f"Auto-detected from Steam config (AppID {app_id})"
            except OSError:
                pass

    # 5. Fallback: probe <library>/steamapps/common/<steam_folder>
    for lib in libraries:
        candidate = lib / "steamapps" / "common" / cfg["steam_folder"]
        if _is_valid_game_dir(candidate, cfg):
            return candidate, "Auto-detected from Steam library"

    return None, "Installation not found in any Steam library"


# ---------------------------------------------------------------------------
# Directory mirroring (robocopy on Windows, pure Python on macOS/Linux)
# ---------------------------------------------------------------------------


def mirror_directory(
    src: Path,
    dst: Path,
    *,
    files: list[str] | None = None,
    exclude_dirs: list[str] | None = None,
    dry_run: bool = False,
) -> tuple[bool, str]:
    """Incrementally mirror src -> dst. Returns (changed, status_text)."""
    if not src.exists():
        return False, "Source directory not found, skipped"

    if sys.platform == "win32" and shutil.which("robocopy"):
        if not dry_run:
            dst.mkdir(parents=True, exist_ok=True)
        cmd = ["robocopy", str(src), str(dst)]
        if files:
            cmd.extend(files)
        cmd.extend(["/MIR", "/FFT", "/R:2", "/W:1", "/MT:8", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"])
        if exclude_dirs:
            cmd.append("/XD")
            cmd.extend(exclude_dirs)
        if dry_run:
            cmd.append("/L")

        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode >= 8:
            raise RuntimeError(
                f"robocopy failed (exit={proc.returncode}): {src} -> {dst}\n{proc.stdout}\n{proc.stderr}"
            )
        if proc.returncode == 0:
            return False, "No changes"
        return True, f"Synced (code={proc.returncode})"

    # Pure-Python cross-platform incremental mirror (macOS / Linux)
    exclude_set = {d.lower() for d in (exclude_dirs or [])}
    copied = 0
    removed = 0
    expected_rel: set[Path] = set()

    for root_str, dirnames, filenames in os.walk(src):
        root_path = Path(root_str)
        dirnames[:] = [d for d in dirnames if d.lower() not in exclude_set]
        rel_root = root_path.relative_to(src)
        for fname in filenames:
            if files and not any(fnmatch.fnmatch(fname.lower(), pat.lower()) for pat in files):
                continue
            rel_file = rel_root / fname
            expected_rel.add(rel_file)
            src_file = root_path / fname
            dst_file = dst / rel_file
            need_copy = True
            if dst_file.exists():
                s_st = src_file.stat()
                d_st = dst_file.stat()
                if s_st.st_size == d_st.st_size and abs(s_st.st_mtime - d_st.st_mtime) <= 2.0:
                    need_copy = False
            if need_copy:
                if not dry_run:
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_file, dst_file)
                copied += 1

    if dst.exists():
        for existing in list(dst.rglob("*")):
            if existing.is_file():
                rel = existing.relative_to(dst)
                if rel not in expected_rel:
                    if not dry_run:
                        existing.unlink(missing_ok=True)
                    removed += 1
        if not dry_run:
            for d in sorted(
                (p for p in dst.rglob("*") if p.is_dir()),
                key=lambda p: len(p.parts),
                reverse=True,
            ):
                try:
                    d.rmdir()
                except OSError:
                    pass

    if copied == 0 and removed == 0:
        return False, "No changes"
    return True, f"Synced (+{copied} / -{removed})"


# ---------------------------------------------------------------------------
# Metadata & incremental DDS -> WebP icon conversion
# ---------------------------------------------------------------------------


def find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    if sys.platform == "win32":
        winget_root = Path.home() / "AppData/Local/Microsoft/WinGet/Packages"
        if winget_root.exists():
            for exe in winget_root.glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe"):
                return str(exe)
    return None


def has_pillow() -> bool:
    try:
        import PIL.Image  # noqa: F401

        return True
    except ImportError:
        return False


def read_version_info(version_path: Path) -> dict[str, Any]:
    if not version_path.exists():
        return {}
    try:
        data = json.loads(version_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    keys = ("version", "rawVersion", "modsCompatibilityVersion", "gameId")
    return {k: data[k] for k in keys if k in data}


def load_cache(cache_path: Path) -> dict[str, dict[str, Any]]:
    if not cache_path.exists():
        return {}
    try:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_cache(cache_path: Path, cache: dict[str, dict[str, Any]]) -> None:
    tmp = cache_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(cache_path)


def convert_single_icon(
    backend: str,
    ffmpeg_exe: str | None,
    pillow_available: bool,
    src_file: Path,
    dst_file: Path,
    tmp_dir: Path,
    quality: int,
) -> tuple[str, str]:
    """Convert one icon to WebP. Returns (status, detail) where status is 'ok'|'unsupported'|'error'."""
    dst_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = tmp_dir / f"{uuid.uuid4().hex}.webp"
    ffmpeg_err = ""

    if backend == "ffmpeg" and ffmpeg_exe:
        cmd = [
            ffmpeg_exe,
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(src_file),
            "-c:v",
            "libwebp",
            "-lossless",
            "0",
            "-quality",
            str(quality),
            str(tmp_out),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode == 0 and tmp_out.exists():
            shutil.copyfile(tmp_out, dst_file)
            tmp_out.unlink(missing_ok=True)
            return "ok", ""
        if tmp_out.exists():
            tmp_out.unlink(missing_ok=True)
        ffmpeg_err = (proc.stderr or f"ffmpeg exit={proc.returncode}").strip().splitlines()[0]

    if backend == "pillow" or pillow_available:
        try:
            from PIL import Image

            with Image.open(src_file) as img:
                img.save(tmp_out, format="WEBP", quality=quality, method=4)
            shutil.copyfile(tmp_out, dst_file)
            tmp_out.unlink(missing_ok=True)
            return "ok", ""
        except Exception as exc:
            if tmp_out.exists():
                tmp_out.unlink(missing_ok=True)
            if not ffmpeg_err:
                ffmpeg_err = str(exc)

    if "unsupported dxgi format" in ffmpeg_err.lower() or "unsupported" in ffmpeg_err.lower():
        return "unsupported", ffmpeg_err
    return "error", ffmpeg_err or "no icon encoder available"


def sync_icons(
    game_key: str,
    game_src: Path,
    game_dst: Path,
    icon_root_rel: str,
    icon_dirs: list[str],
    cache: dict[str, dict[str, Any]],
    *,
    backend: str,
    ffmpeg_exe: str | None,
    pillow_available: bool,
    workers: int,
    quality: int,
    force: bool,
    dry_run: bool,
) -> dict[str, Any]:
    src_icon_root = game_src / icon_root_rel
    dst_icon_root = game_dst / "icons"
    encoder_sig = f"{backend}+pil" if (backend == "ffmpeg" and pillow_available) else backend

    jobs: list[tuple[str, str, Path, Path, int, int]] = []
    expected_outputs: set[Path] = set()
    skipped = 0
    unsupported_cached = 0
    unsupported_list: list[str] = []

    for sub in icon_dirs:
        sub_src = src_icon_root / sub
        if not sub_src.exists():
            print(f"  [SKIP] Icon directory not found: {sub}")
            continue
        for src_file in sub_src.rglob("*"):
            if not src_file.is_file():
                continue
            ext = src_file.suffix.lower()
            if ext not in {".dds", ".tga", ".png"}:
                continue
            rel_in_sub = src_file.relative_to(sub_src)
            src_rel_display = (Path(sub) / rel_in_sub).as_posix()
            dst_rel = Path(sub) / rel_in_sub.with_suffix(".webp")
            dst_file = dst_icon_root / dst_rel
            expected_outputs.add(dst_file.resolve())

            st = src_file.stat()
            cache_key = f"{game_key}/icons/{dst_rel.as_posix()}"
            prev = cache.get(cache_key)
            if not force and prev is not None and prev.get("size") == st.st_size and prev.get("mtime_ns") == st.st_mtime_ns:
                prev_status = prev.get("status", "ok")
                if prev_status == "ok" and prev.get("quality") == quality and dst_file.exists():
                    skipped += 1
                    continue
                if prev_status == "unsupported" and prev.get("encoder") == encoder_sig:
                    unsupported_cached += 1
                    unsupported_list.append(f"{src_rel_display}: {prev.get('reason', 'unsupported')}")
                    continue
            jobs.append((cache_key, src_rel_display, src_file, dst_file, st.st_size, st.st_mtime_ns))

    removed = 0
    if dst_icon_root.exists():
        for existing in list(dst_icon_root.rglob("*.webp")):
            if existing.resolve() not in expected_outputs:
                if not dry_run:
                    existing.unlink(missing_ok=True)
                removed += 1
        if not dry_run:
            for d in sorted(
                (p for p in dst_icon_root.rglob("*") if p.is_dir()),
                key=lambda p: len(p.parts),
                reverse=True,
            ):
                try:
                    d.rmdir()
                except OSError:
                    pass

    converted = 0
    unsupported_new = 0
    failed = 0
    failures: list[str] = []

    if dry_run:
        return {
            "total": len(expected_outputs),
            "converted": len(jobs),
            "skipped": skipped,
            "unsupported": unsupported_cached,
            "removed": removed,
            "failed": 0,
            "unsupported_files": sorted(unsupported_list)[:20],
            "failures": [],
        }

    if jobs:
        with tempfile.TemporaryDirectory(prefix="pdx_webp_") as tmp_str:
            tmp_dir = Path(tmp_str)
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                future_map = {
                    pool.submit(
                        convert_single_icon,
                        backend,
                        ffmpeg_exe,
                        pillow_available,
                        src,
                        dst,
                        tmp_dir,
                        quality,
                    ): (
                        key,
                        rel_display,
                        size,
                        mtime_ns,
                    )
                    for (key, rel_display, src, dst, size, mtime_ns) in jobs
                }
                done_count = 0
                total_jobs = len(jobs)
                for fut in concurrent.futures.as_completed(future_map):
                    key, rel_display, size, mtime_ns = future_map[fut]
                    status, detail = fut.result()
                    done_count += 1
                    if status == "ok":
                        converted += 1
                        cache[key] = {
                            "status": "ok",
                            "size": size,
                            "mtime_ns": mtime_ns,
                            "quality": quality,
                        }
                    elif status == "unsupported":
                        unsupported_new += 1
                        unsupported_list.append(f"{rel_display}: {detail}")
                        cache[key] = {
                            "status": "unsupported",
                            "size": size,
                            "mtime_ns": mtime_ns,
                            "encoder": encoder_sig,
                            "reason": detail,
                        }
                    else:
                        failed += 1
                        failures.append(f"{rel_display}: {detail}")
                    if done_count % 300 == 0 or done_count == total_jobs:
                        print(
                            f"    Icon conversion progress: {done_count}/{total_jobs} "
                            f"(unsupported: {unsupported_new}, failed: {failed})"
                        )

    prefix = f"{game_key}/icons/"
    valid_keys = {
        f"{game_key}/icons/{p.relative_to(dst_icon_root.resolve()).as_posix()}"
        for p in expected_outputs
    }
    for k in list(cache.keys()):
        if k.startswith(prefix) and k not in valid_keys:
            del cache[k]

    return {
        "total": len(expected_outputs),
        "converted": converted,
        "skipped": skipped,
        "unsupported": unsupported_cached + unsupported_new,
        "removed": removed,
        "failed": failed,
        "unsupported_files": sorted(unsupported_list)[:20],
        "failures": sorted(failures)[:20],
    }


def measure_dir(path: Path) -> tuple[int, float]:
    if not path.exists():
        return 0, 0.0
    total_bytes = 0
    count = 0
    for f in path.rglob("*"):
        if f.is_file():
            count += 1
            total_bytes += f.stat().st_size
    return count, round(total_bytes / (1024 * 1024), 2)


def sync_game(
    game_key: str,
    cfg: dict[str, Any],
    game_src: Path,
    detect_source: str,
    target_root: Path,
    cache: dict[str, dict[str, Any]],
    *,
    icon_backend: str | None,
    ffmpeg_exe: str | None,
    pillow_available: bool,
    sync_icons_flag: bool,
    force_icons: bool,
    workers: int,
    quality: int,
    dry_run: bool,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    game_dst = target_root / game_key

    print(f"\n=== Syncing {cfg['display_name']} ===")
    print(f"  Source: {detect_source} -> {game_src}")

    if not dry_run:
        game_dst.mkdir(parents=True, exist_ok=True)

    src_ver = game_src / cfg["version_file"]
    dst_ver = game_dst / "launcher-settings.json"
    ver_info = read_version_info(src_ver)
    if src_ver.exists() and not dry_run:
        shutil.copy2(src_ver, dst_ver)
    print(f"  Version: {ver_info.get('version', 'unknown')}")

    for m in cfg["text_mirrors"]:
        src = game_src / m["src"]
        dst = game_dst / m["dst"]
        _, status = mirror_directory(
            src,
            dst,
            files=m.get("files"),
            exclude_dirs=m.get("exclude_dirs"),
            dry_run=dry_run,
        )
        print(f"  [TEXT] {m['dst']}: {status}")

    icon_stats: dict[str, Any] = {"enabled": False}
    if sync_icons_flag:
        if not icon_backend:
            print(
                "  [WARN] Neither ffmpeg nor Pillow found; skipping icon conversion."
                " (Recommended: winget install Gyan.FFmpeg / brew install ffmpeg)"
            )
            icon_stats = {"enabled": False, "reason": "no encoder (ffmpeg/pillow) found"}
        else:
            print(
                f"  [ICON] Checking and incrementally converting WebP "
                f"(backend={icon_backend}, quality={quality}, workers={workers})..."
            )
            icon_stats = sync_icons(
                game_key,
                game_src,
                game_dst,
                cfg["icon_root"],
                cfg["icon_dirs"],
                cache,
                backend=icon_backend,
                ffmpeg_exe=ffmpeg_exe,
                pillow_available=pillow_available,
                workers=workers,
                quality=quality,
                force=force_icons,
                dry_run=dry_run,
            )
            icon_stats["enabled"] = True
            icon_stats["format"] = "webp"
            icon_stats["directories"] = cfg["icon_dirs"]
            extra = (
                f" | skipped unsupported {icon_stats['unsupported']}"
                if icon_stats.get("unsupported")
                else ""
            )
            print(
                f"  [ICON] Done: {icon_stats['total']} total | "
                f"converted {icon_stats['converted']} | unchanged {icon_stats['skipped']}{extra} | "
                f"removed {icon_stats['removed']} | failed {icon_stats['failed']}"
            )

    file_count, size_mb = measure_dir(game_dst) if not dry_run else (0, 0.0)
    elapsed = round(time.perf_counter() - t0, 1)
    print(f"  Completed in {elapsed}s | Target total: {file_count} files / {size_mb} MB")

    return {
        "display_name": cfg["display_name"],
        "app_id": cfg["app_id"],
        "version": ver_info,
        "files": file_count,
        "size_mb": size_mb,
        "elapsed_sec": elapsed,
        "text_directories": [m["dst"] for m in cfg["text_mirrors"]],
        "icons": icon_stats,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Auto-detect Steam libraries and incrementally sync Paradox game data and WebP icons"
    )
    parser.add_argument(
        "--game",
        choices=["all", "stellaris", "victoria3"],
        default="all",
        help="Select which game to sync (default: all; skips uninstalled games)",
    )
    parser.add_argument(
        "--steam-dir",
        type=Path,
        default=None,
        help="Optional: manually specify Steam root, SteamLibrary, or steamapps/common path",
    )
    parser.add_argument(
        "--stellaris-dir",
        type=Path,
        default=None,
        help="Optional: manually specify Stellaris installation directory (overrides Steam auto-detection)",
    )
    parser.add_argument(
        "--victoria3-dir",
        type=Path,
        default=None,
        help="Optional: manually specify Victoria 3 installation directory (overrides Steam auto-detection)",
    )
    parser.add_argument(
        "--target-dir",
        type=Path,
        default=DEFAULT_TARGET_ROOT,
        help="Output target root directory (default: data/ next to this script)",
    )
    parser.add_argument("--detect-only", action="store_true", help="Detect Steam libraries and game paths only, without syncing")
    parser.add_argument("--no-icons", action="store_true", help="Skip icon conversion, sync scripts and text only")
    parser.add_argument("--force-icons", action="store_true", help="Ignore icon cache and force full re-conversion")
    parser.add_argument("--quality", type=int, default=WEBP_QUALITY, help="WebP quality 1-100 (default: 85)")
    parser.add_argument(
        "--workers",
        type=int,
        default=min(16, max(4, (os.cpu_count() or 8) // 2)),
        help="Number of parallel worker threads for icon conversion",
    )
    parser.add_argument("--dry-run", action="store_true", help="Dry-run mode; do not write any files")
    args = parser.parse_args()

    libraries = discover_steam_libraries(args.steam_dir)
    explicit_map = {
        "stellaris": args.stellaris_dir,
        "victoria3": args.victoria3_dir,
    }
    selected = list(GAMES.keys()) if args.game == "all" else [args.game]

    print(f"Detected Steam libraries ({len(libraries)}):")
    if libraries:
        for lib in libraries:
            print(f"  - {lib}")
    else:
        print("  (No Steam libraries detected; specify paths via --stellaris-dir / --victoria3-dir)")

    resolved_games: dict[str, tuple[Path, str]] = {}
    for g in selected:
        g_path, reason = resolve_game_dir(
            g,
            GAMES[g],
            libraries,
            explicit_dir=explicit_map[g],
            extra_steam_dir=args.steam_dir,
        )
        if g_path is not None:
            resolved_games[g] = (g_path, reason)
            ver = read_version_info(g_path / GAMES[g]["version_file"]).get("version", "unknown")
            print(f"[FOUND] {GAMES[g]['display_name']}: {g_path} ({reason}, {ver})")
        else:
            print(f"[NOT FOUND] {GAMES[g]['display_name']}: {reason}")

    if args.detect_only:
        return 0 if resolved_games else 1

    if not resolved_games:
        print("\n[ERROR] No syncable game directories found. Verify installation or use --stellaris-dir / --victoria3-dir.")
        return 1
    if args.game != "all" and args.game not in resolved_games:
        return 1

    ffmpeg_exe = None if args.no_icons else find_ffmpeg()
    pillow_available = False if args.no_icons else has_pillow()
    icon_backend: str | None = None
    if not args.no_icons:
        if ffmpeg_exe:
            icon_backend = "ffmpeg"
        elif pillow_available:
            icon_backend = "pillow"

    target_root: Path = args.target_dir.resolve()
    if not args.dry_run:
        target_root.mkdir(parents=True, exist_ok=True)
    cache_path = target_root / CACHE_FILENAME
    manifest_path = target_root / MANIFEST_FILENAME

    print(f"\nTarget directory: {target_root}")
    if not args.no_icons:
        if icon_backend == "ffmpeg":
            print(f"Icon converter: ffmpeg ({ffmpeg_exe})")
        elif icon_backend == "pillow":
            print("Icon converter: Pillow (PIL)")
        else:
            print("Icon converter: neither ffmpeg nor Pillow found")
    if args.dry_run:
        print("[DRY RUN] No files will be modified.")

    cache = load_cache(cache_path)
    existing_manifest: dict[str, Any] = {}
    if manifest_path.exists():
        try:
            existing_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            existing_manifest = {}

    games_report: dict[str, Any] = dict(existing_manifest.get("games", {}))

    t_all = time.perf_counter()
    for g, (g_path, reason) in resolved_games.items():
        games_report[g] = sync_game(
            g,
            GAMES[g],
            g_path,
            reason,
            target_root,
            cache,
            icon_backend=icon_backend,
            ffmpeg_exe=ffmpeg_exe,
            pillow_available=pillow_available,
            sync_icons_flag=not args.no_icons,
            force_icons=args.force_icons,
            workers=args.workers,
            quality=args.quality,
            dry_run=args.dry_run,
        )

    if not args.dry_run:
        save_cache(cache_path, cache)
        manifest = {
            "schema_version": 1,
            "synced_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "icon_format": "webp",
            "icon_quality": args.quality,
            "games": games_report,
        }
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    total_sec = round(time.perf_counter() - t_all, 1)
    total_mb = round(sum(v.get("size_mb", 0.0) for v in games_report.values()), 2)
    print(f"\nAll done! Total time: {total_sec}s | Target data total: {total_mb} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
