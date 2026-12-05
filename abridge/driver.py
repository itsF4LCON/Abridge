"""Windows virtual camera driver installer (registers UnityCaptureFilter64.dll as 'Abridge Webcam')."""

from __future__ import annotations

import ctypes
import platform
import shutil
import subprocess
from pathlib import Path

from abridge.paths import get_bundled_driver_dll, get_user_data_dir

CAMERA_DISPLAY_NAME = "Abridge Webcam"
# DirectShow Video Capture Category + UnityCaptureFilter CLSID
_DSHOW_INSTANCE_KEY = (
    r"HKLM\SOFTWARE\Classes\CLSID\{860BB310-5D01-11d0-BD3B-00A0C911CE86}"
    r"\Instance\{5C2CD55C-92AD-4999-8666-912BD3E70010}"
)
_CLSID_KEY = r"HKLM\SOFTWARE\Classes\CLSID\{5C2CD55C-92AD-4999-8666-912BD3E70010}"


def _persistent_driver_path() -> Path:
    return get_user_data_dir() / "drivers" / "UnityCaptureFilter64.dll"


def _is_admin() -> bool:
    if platform.system() != "Windows":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def is_abridge_driver_registered() -> bool:
    """Check whether the Abridge Webcam DirectShow filter is registered in Windows."""
    if platform.system() != "Windows":
        return False
    proc = subprocess.run(
        ["reg", "query", _DSHOW_INSTANCE_KEY, "/v", "FriendlyName"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def get_registered_driver_name() -> str:
    """Read the DirectShow FriendlyName of the installed Abridge driver, if present."""
    if platform.system() != "Windows":
        return ""
    proc = subprocess.run(
        ["reg", "query", _DSHOW_INSTANCE_KEY, "/v", "FriendlyName"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    for line in proc.stdout.splitlines():
        if "FriendlyName" in line and "REG_SZ" in line:
            return line.split("REG_SZ", 1)[1].strip()
    return CAMERA_DISPLAY_NAME


def install_unity_capture_driver() -> tuple[bool, str]:
    """Copy UnityCaptureFilter64.dll to a stable path, register it, and name it 'Abridge Webcam'."""
    if platform.system() != "Windows":
        return False, "On Linux, load v4l2loopback (`sudo modprobe v4l2loopback card_label=\"Abridge Webcam\"`)."

    src = get_bundled_driver_dll()
    if not src.is_file():
        return False, f"Bundled driver DLL not found: {src}"

    dest = _persistent_driver_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.resolve() != dest.resolve():
        shutil.copy2(src, dest)

    if _is_admin():
        r1 = subprocess.run(["regsvr32", "/s", str(dest)], capture_output=True, text=True, check=False)
        if r1.returncode != 0:
            return False, f"regsvr32 failed: {(r1.stderr or r1.stdout).strip()}"
        r2 = subprocess.run(
            ["reg", "add", _DSHOW_INSTANCE_KEY, "/v", "FriendlyName", "/t", "REG_SZ", "/d", CAMERA_DISPLAY_NAME, "/f"],
            capture_output=True,
            text=True,
            check=False,
        )
        r3 = subprocess.run(
            ["reg", "add", _CLSID_KEY, "/ve", "/t", "REG_SZ", "/d", CAMERA_DISPLAY_NAME, "/f"],
            capture_output=True,
            text=True,
            check=False,
        )
        if r2.returncode != 0 or r3.returncode != 0:
            return False, f"Registry rename failed: {(r2.stderr or r3.stderr).strip()}"
    else:
        ps_cmd = (
            f'regsvr32 /s "{dest}"; '
            f'reg add "{_DSHOW_INSTANCE_KEY}" /v FriendlyName /t REG_SZ /d "{CAMERA_DISPLAY_NAME}" /f; '
            f'reg add "{_CLSID_KEY}" /ve /t REG_SZ /d "{CAMERA_DISPLAY_NAME}" /f'
        )
        rc = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            "powershell.exe",
            f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"',
            None,
            0,
        )
        if rc <= 32:
            return False, "Driver registration was cancelled or failed (UAC declined)."

    return True, CAMERA_DISPLAY_NAME


def uninstall_unity_capture_driver() -> tuple[bool, str]:
    """Unregister UnityCaptureFilter64.dll via Windows UAC + regsvr32 /u."""
    if platform.system() != "Windows":
        return False, "Driver uninstaller is Windows-only."

    dest = _persistent_driver_path()
    target = dest if dest.is_file() else get_bundled_driver_dll()
    if not target.is_file():
        return False, "Driver DLL not found."

    if _is_admin():
        proc = subprocess.run(["regsvr32", "/s", "/u", str(target)], check=False)
        if proc.returncode != 0:
            return False, "Driver uninstall failed."
    else:
        rc = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            "regsvr32.exe",
            f'/s /u "{target}"',
            None,
            0,
        )
        if rc <= 32:
            return False, "Driver uninstall was cancelled or failed."

    return True, "Virtual camera driver unregistered."
