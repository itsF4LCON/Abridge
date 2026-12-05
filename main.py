"""CLI entry point for Abridge."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from abridge.adb import (
    DEFAULT_APK_PATH,
    find_adb,
    install_apk,
    install_platform_tools,
    list_devices,
)
from abridge.app import run_bridge
from abridge.config import AbridgeConfig, DEFAULT_CONFIG_PATH
from abridge.driver import install_unity_capture_driver, uninstall_unity_capture_driver


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="abridge",
        description="Turn an old Android phone into an integrated hardware H.264 USB webcam.",
    )
    parser.add_argument(
        "--install-adb",
        action="store_true",
        help="Download Google's official Android Platform Tools (adb) into ./tools/platform-tools.",
    )
    parser.add_argument(
        "--install-app",
        action="store_true",
        help="Install the native Abridge Cam APK onto the connected Android phone via ADB.",
    )
    parser.add_argument(
        "--install-driver",
        action="store_true",
        help="Register the bundled Unity Video Capture virtual webcam driver (Windows, no OBS needed).",
    )
    parser.add_argument(
        "--uninstall-driver",
        action="store_true",
        help="Unregister the Unity Video Capture virtual webcam driver.",
    )
    parser.add_argument(
        "--devices",
        action="store_true",
        help="List connected Android devices via ADB and exit.",
    )
    parser.add_argument(
        "--serial",
        type=str,
        default=None,
        help="Target a specific Android device serial (from --devices).",
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="Use legacy browser camera fallback instead of the native H.264 Android app.",
    )
    parser.add_argument(
        "--url",
        type=str,
        default=None,
        help="Optional MJPEG/RTSP stream URL instead of the native USB H.264 bridge.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="TCP port (default: 9000 for native H.264, 8765 for browser mode).",
    )
    parser.add_argument(
        "--1080p",
        dest="full_hd",
        action="store_true",
        help="Set virtual webcam output to 1920x1080.",
    )
    parser.add_argument(
        "--rotate",
        type=int,
        choices=[0, 90, 180, 270],
        default=None,
        help="Rotate incoming video clockwise (degrees).",
    )
    parser.add_argument(
        "--mirror",
        action="store_true",
        help="Mirror the incoming video horizontally.",
    )
    parser.add_argument(
        "--no-vcam",
        action="store_true",
        help="Disable virtual webcam output (preview only).",
    )
    parser.add_argument(
        "--headless",
        "--no-preview",
        dest="no_preview",
        action="store_true",
        help="Run headless like an integrated webcam driver (no preview window).",
    )
    parser.add_argument(
        "--no-adb",
        action="store_true",
        help="Skip automatic ADB forwarding / app launch on startup.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to config.json.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.install_adb:
        install_platform_tools()
        return 0

    if args.install_app:
        ok, msg = install_apk(DEFAULT_APK_PATH, serial=args.serial)
        print(f"[Abridge] {msg}")
        return 0 if ok else 1

    if args.install_driver:
        ok, msg = install_unity_capture_driver()
        print(f"[Abridge] {msg}")
        return 0 if ok else 1

    if args.uninstall_driver:
        ok, msg = uninstall_unity_capture_driver()
        print(f"[Abridge] {msg}")
        return 0 if ok else 1

    if args.devices:
        adb = find_adb()
        if not adb:
            print("[Abridge] ADB not found. Run `python main.py --install-adb` first.")
            return 1
        devices = list_devices(adb)
        if not devices:
            print("[Abridge] No Android devices detected over USB.")
            return 0
        for dev in devices:
            label = f" ({dev.model})" if dev.model else ""
            print(f"  {dev.serial}{label}  [{dev.state}]")
        return 0

    config = AbridgeConfig.load(args.config)
    if args.browser:
        config.mode = "browser"
        if args.port is None and config.port == 9000:
            config.port = 8765
    if args.url is not None:
        config.stream_url = args.url.strip()
        config.mode = "url"
    if args.port is not None:
        config.port = args.port
    if args.full_hd:
        config.width = 1920
        config.height = 1080
    if args.rotate is not None:
        config.rotation = args.rotate
    if args.mirror:
        config.mirror = True
    if args.no_vcam:
        config.virtual_cam = False
    if args.no_preview:
        config.show_preview = False

    return run_bridge(
        config=config,
        config_path=args.config,
        auto_adb=not args.no_adb,
        device_serial=args.serial,
    )


if __name__ == "__main__":
    sys.exit(main())
