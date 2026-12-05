"""ADB helper for USB-tethered Android phones (Windows and Linux)."""

from __future__ import annotations

import platform
import shutil
import subprocess
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from abridge.paths import get_bundled_adb, get_bundled_apk, get_user_data_dir

LOCAL_TOOLS_DIR = get_user_data_dir() / "tools"
DEFAULT_APK_PATH = get_bundled_apk()
ANDROID_PACKAGE = "com.abridge.cam"
ANDROID_ACTIVITY = "com.abridge.cam/.MainActivity"

PLATFORM_TOOLS_URLS = {
    "Windows": "https://dl.google.com/android/repository/platform-tools-latest-windows.zip",
    "Linux": "https://dl.google.com/android/repository/platform-tools-latest-linux.zip",
    "Darwin": "https://dl.google.com/android/repository/platform-tools-latest-darwin.zip",
}


@dataclass(frozen=True)
class AndroidDevice:
    """Represents a connected Android device reported by `adb devices -l`."""

    serial: str
    state: str  # "device", "unauthorized", "offline", etc.
    model: str = ""

    @property
    def is_ready(self) -> bool:
        return self.state == "device"


def find_adb() -> str | None:
    """Locate adb executable in the bundle, local tools directory, or PATH."""
    bundled = get_bundled_adb()
    if bundled is not None:
        return str(bundled)

    exe_name = "adb.exe" if platform.system() == "Windows" else "adb"
    local_adb = LOCAL_TOOLS_DIR / "platform-tools" / exe_name
    if local_adb.is_file():
        return str(local_adb)

    return shutil.which("adb")


def install_platform_tools(dest_dir: Path = LOCAL_TOOLS_DIR) -> str:
    """Download and extract Google's official Android Platform Tools (adb)."""
    system = platform.system()
    url = PLATFORM_TOOLS_URLS.get(system)
    if not url:
        raise RuntimeError(f"Unsupported OS for automatic platform-tools download: {system}")

    dest_dir.mkdir(parents=True, exist_ok=True)
    zip_path = dest_dir / "platform-tools.zip"

    print(f"[Abridge] Downloading Android Platform Tools for {system}...")
    urllib.request.urlretrieve(url, zip_path)

    print(f"[Abridge] Extracting to {dest_dir}...")
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(dest_dir)
    zip_path.unlink(missing_ok=True)

    exe_name = "adb.exe" if system == "Windows" else "adb"
    adb_path = dest_dir / "platform-tools" / exe_name
    if not adb_path.is_file():
        raise RuntimeError(f"Expected adb binary not found after extraction: {adb_path}")

    if system != "Windows":
        adb_path.chmod(0o755)

    print(f"[Abridge] Installed adb at: {adb_path}")
    return str(adb_path)


def _run_adb(
    adb_path: str,
    args: list[str],
    serial: str | None = None,
    timeout: int = 20,
) -> subprocess.CompletedProcess[str]:
    cmd = [adb_path]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def list_devices(adb_path: str) -> list[AndroidDevice]:
    """Return connected Android devices."""
    proc = _run_adb(adb_path, ["devices", "-l"])
    if proc.returncode != 0:
        return []

    devices: list[AndroidDevice] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        model = ""
        for token in parts[2:]:
            if token.startswith("model:"):
                model = token.split(":", 1)[1].replace("_", " ")
                break
        devices.append(AndroidDevice(serial=serial, state=state, model=model))
    return devices


def _resolve_device(
    adb: str,
    serial: str | None = None,
) -> tuple[AndroidDevice | None, str]:
    devices = list_devices(adb)
    if not devices:
        return (
            None,
            "No Android device detected over USB. Connect your phone and enable USB Debugging.",
        )

    target = (
        next((d for d in devices if d.serial == serial), None)
        if serial
        else next((d for d in devices if d.is_ready), devices[0])
    )
    if target is None:
        return None, f"Requested device '{serial}' not found."
    if not target.is_ready:
        return (
            None,
            f"Device {target.serial} is '{target.state}'. "
            "Unlock your phone and accept the 'Allow USB debugging' prompt.",
        )
    return target, ""


def is_app_installed(adb_path: str, serial: str) -> bool:
    proc = _run_adb(adb_path, ["shell", "pm", "list", "packages", ANDROID_PACKAGE], serial=serial)
    return f"package:{ANDROID_PACKAGE}" in proc.stdout


def install_apk(
    apk_path: Path = DEFAULT_APK_PATH,
    adb_path: str | None = None,
    serial: str | None = None,
) -> tuple[bool, str]:
    """Install the native Abridge Cam APK onto the connected Android phone."""
    adb = adb_path or find_adb()
    if not adb:
        return False, "ADB not found. Run `python main.py --install-adb` first."
    if not apk_path.is_file():
        return False, f"APK not found at {apk_path}."

    target, err = _resolve_device(adb, serial)
    if target is None:
        return False, err

    proc = _run_adb(adb, ["install", "-r", str(apk_path)], serial=target.serial, timeout=60)
    if proc.returncode != 0:
        return False, f"adb install failed: {(proc.stderr or proc.stdout).strip()}"

    label = f"{target.model} ({target.serial})" if target.model else target.serial
    return True, f"Installed Abridge Cam on {label}"


def setup_native_usb_bridge(
    port: int = 9000,
    adb_path: str | None = None,
    serial: str | None = None,
    auto_install_apk: bool = True,
    launch_app: bool = True,
) -> tuple[bool, str]:
    """Forward TCP port 9000 over USB and launch the native Abridge Cam Android app."""
    adb = adb_path or find_adb()
    if not adb:
        return (
            False,
            "ADB not found. Run `python main.py --install-adb` to download Android Platform Tools.",
        )

    target, err = _resolve_device(adb, serial)
    if target is None:
        return False, err

    if auto_install_apk and not is_app_installed(adb, target.serial) and DEFAULT_APK_PATH.is_file():
        ok, install_msg = install_apk(DEFAULT_APK_PATH, adb_path=adb, serial=target.serial)
        if not ok:
            return False, install_msg

    fwd = _run_adb(adb, ["forward", f"tcp:{port}", f"tcp:{port}"], serial=target.serial)
    if fwd.returncode != 0:
        return False, f"adb forward failed: {(fwd.stderr or fwd.stdout).strip()}"

    if launch_app:
        _run_adb(adb, ["shell", "am", "start", "-n", ANDROID_ACTIVITY], serial=target.serial)

    label = f"{target.model} ({target.serial})" if target.model else target.serial
    return True, f"Native H.264 USB bridge ready for {label} (tcp:{port})"


def setup_usb_bridge(
    port: int,
    adb_path: str | None = None,
    serial: str | None = None,
    open_browser: bool = True,
) -> tuple[bool, str]:
    """Fallback browser mode: `adb reverse tcp:<port> tcp:<port>` + open localhost in Chrome."""
    adb = adb_path or find_adb()
    if not adb:
        return (
            False,
            "ADB not found. Run `python main.py --install-adb` to download Android Platform Tools.",
        )

    target, err = _resolve_device(adb, serial)
    if target is None:
        return False, err

    rev = _run_adb(adb, ["reverse", f"tcp:{port}", f"tcp:{port}"], serial=target.serial)
    if rev.returncode != 0:
        return False, f"adb reverse failed: {(rev.stderr or rev.stdout).strip()}"

    label = f"{target.model} ({target.serial})" if target.model else target.serial
    url = f"http://localhost:{port}"

    if open_browser:
        _run_adb(
            adb,
            ["shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url],
            serial=target.serial,
        )

    return True, f"Browser USB bridge ready for {label} -> {url}"
