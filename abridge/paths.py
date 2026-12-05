"""Path helpers that work identically in source mode and PyInstaller frozen bundles."""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"))


def get_bundle_dir() -> Path:
    """Directory containing read-only bundled assets (adb, apk, driver dll, html)."""
    if is_frozen():
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


def get_user_data_dir() -> Path:
    """Writable directory for user config and registered driver copies."""
    if not is_frozen():
        return Path(__file__).resolve().parent.parent

    if platform.system() == "Windows":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "Abridge"
        return Path.home() / "AppData" / "Roaming" / "Abridge"
    return Path.home() / ".config" / "abridge"


def get_config_path() -> Path:
    return get_user_data_dir() / "config.json"


def get_bundled_adb() -> Path | None:
    exe = "adb.exe" if platform.system() == "Windows" else "adb"
    candidates = [
        get_bundle_dir() / "tools" / "platform-tools" / exe,
        get_bundle_dir() / "platform-tools" / exe,
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def get_bundled_apk() -> Path:
    candidates = [
        get_bundle_dir() / "dist" / "abridge-cam.apk",
        get_bundle_dir() / "assets" / "abridge-cam.apk",
        get_bundle_dir() / "abridge-cam.apk",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


def get_bundled_driver_dll() -> Path:
    return get_bundle_dir() / "drivers" / "UnityCaptureFilter64.dll"


def get_bundled_yunet_model() -> Path:
    return get_bundle_dir() / "models" / "face_detection_yunet_2023mar.onnx"


def get_bundled_logo() -> Path:
    for name in ("logo.jpg", "assets_abridge.ico"):
        p = get_bundle_dir() / name
        if p.is_file():
            return p
    return get_bundle_dir() / "logo.jpg"


def get_reactions_dirs() -> list[Path]:
    """Return directories to search for reaction GIFs/images."""
    dirs = [
        get_user_data_dir() / "reactions",
        get_bundle_dir() / "reactions",
        Path(__file__).resolve().parent.parent / "reactions",
    ]
    # Deduplicate while preserving order
    unique: list[Path] = []
    for d in dirs:
        if d not in unique:
            unique.append(d)
    return unique


def get_phone_html() -> Path:
    candidates = [
        get_bundle_dir() / "abridge" / "static" / "phone.html",
        Path(__file__).resolve().parent / "static" / "phone.html",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]
