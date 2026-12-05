"""Build a standalone Windows Abridge.exe bundle (includes adb, abridge-cam.apk, and UnityCapture driver)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> int:
    adb_dir = ROOT / "tools" / "platform-tools"
    apk_path = ROOT / "dist" / "abridge-cam.apk"
    driver_dll = ROOT / "drivers" / "UnityCaptureFilter64.dll"
    phone_html = ROOT / "abridge" / "static" / "phone.html"
    yunet_model = ROOT / "models" / "face_detection_yunet_2023mar.onnx"
    icon_file = ROOT / "assets_abridge.ico"

    required = [
        adb_dir / "adb.exe",
        adb_dir / "AdbWinApi.dll",
        adb_dir / "AdbWinUsbApi.dll",
        apk_path,
        driver_dll,
        phone_html,
        yunet_model,
    ]
    missing = [str(p) for p in required if not p.is_file()]
    if missing:
        print("[build] Missing required files:")
        for m in missing:
            print("  -", m)
        return 1

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name",
        "Abridge",
        *(["--icon", str(icon_file)] if icon_file.is_file() else []),
        "--add-binary",
        f"{adb_dir / 'adb.exe'};platform-tools",
        "--add-binary",
        f"{adb_dir / 'AdbWinApi.dll'};platform-tools",
        "--add-binary",
        f"{adb_dir / 'AdbWinUsbApi.dll'};platform-tools",
        "--add-data",
        f"{apk_path};assets",
        "--add-binary",
        f"{driver_dll};drivers",
        "--add-data",
        f"{phone_html};abridge/static",
        "--add-data",
        f"{yunet_model};models",
        *(["--add-data", f"{ROOT / 'reactions'};reactions"] if (ROOT / "reactions").is_dir() else []),
        *(["--add-data", f"{ROOT / 'logo.jpg'};."] if (ROOT / "logo.jpg").is_file() else []),
        "--collect-submodules",
        "av",
        "--collect-binaries",
        "av",
        "--collect-binaries",
        "pyvirtualcam",
        "--collect-submodules",
        "pystray",
        str(ROOT / "main.py"),
    ]

    print("[build] Running PyInstaller...")
    proc = subprocess.run(cmd, cwd=str(ROOT), check=False)
    if proc.returncode != 0:
        return proc.returncode

    exe_path = ROOT / "dist" / "Abridge" / "Abridge.exe"
    print(f"[build] Success! Standalone bundle ready at: {exe_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
