"""Main Abridge application: Android H.264/Browser/URL stream -> Virtual Webcam + Clean Desktop App."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import cv2
import numpy as np

from abridge.adb import setup_native_usb_bridge, setup_usb_bridge
from abridge.ai_director import AIHypeDirector
from abridge.config import AbridgeConfig, DEFAULT_CONFIG_PATH
from abridge.driver import install_unity_capture_driver
from abridge.h264_source import H264UsbSource
from abridge.hype_edit import GlobalHotkeyListener, HypeEditEngine
from abridge.nametag import NametagOverlay
from abridge.server import PhoneBridgeServer
from abridge.stream_source import StreamSource
from abridge.ui import AbridgeDesktopWindow, UiState
from abridge.virtual_cam import VirtualWebcam, crop_to_aspect, transform_frame


def _prepare_preview_frame(
    frame: np.ndarray,
    rotation: int,
    mirror: bool,
    aspect_tuple: tuple[int, int],
) -> np.ndarray:
    """Rotate, mirror, and center-crop a frame to the selected aspect ratio for the preview canvas."""
    out = frame
    rot = rotation % 360
    if rot == 90:
        out = cv2.rotate(out, cv2.ROTATE_90_CLOCKWISE)
    elif rot == 180:
        out = cv2.rotate(out, cv2.ROTATE_180)
    elif rot == 270:
        out = cv2.rotate(out, cv2.ROTATE_90_COUNTERCLOCKWISE)
    if mirror:
        out = cv2.flip(out, 1)
    return crop_to_aspect(out, aspect_tuple[0], aspect_tuple[1])


def run_bridge(
    config: AbridgeConfig,
    config_path: Path = DEFAULT_CONFIG_PATH,
    auto_adb: bool = True,
    device_serial: str | None = None,
) -> int:
    """Run the Abridge phone-to-webcam bridge."""
    mode = "url" if config.stream_url else config.mode
    h264_source: H264UsbSource | None = None

    if mode == "url":
        source: H264UsbSource | PhoneBridgeServer | StreamSource = StreamSource(config.stream_url)
        source.start()
        print(f"[Abridge] Connecting to stream URL: {config.stream_url}")
    elif mode == "browser":
        source = PhoneBridgeServer(host=config.host, port=config.port)
        source.start()
        print(f"[Abridge] Browser fallback server listening at {source.url}")
        if auto_adb:
            _, msg = setup_usb_bridge(port=config.port, serial=device_serial, open_browser=True)
            print(f"[Abridge] ADB: {msg}")
    else:
        if auto_adb:
            _, msg = setup_native_usb_bridge(
                port=config.port,
                serial=device_serial,
                auto_install_apk=True,
                launch_app=True,
            )
            print(f"[Abridge] ADB: {msg}")
        h264_source = H264UsbSource(host=config.host, port=config.port)
        source = h264_source
        source.start()
        print(f"[Abridge] Listening on {config.host}:{config.port}")

    out_w, out_h = config.output_dimensions
    vcam: VirtualWebcam | None = None
    if config.virtual_cam:
        vcam = VirtualWebcam(width=out_w, height=out_h, fps=config.fps)
        if vcam.open():
            print(f"[Abridge] Virtual webcam active: {vcam.device_name} ({out_w}x{out_h})")
        else:
            print(f"[Abridge] Virtual webcam unavailable: {vcam.error}")

    state_lock = threading.Lock()
    latest_preview: np.ndarray | None = None
    stop_event = threading.Event()
    reopen_vcam_event = threading.Event()
    nametag_overlay = NametagOverlay()
    hype_engine = HypeEditEngine(fps=config.fps, buffer_seconds=3.0)

    def trigger_hype_edit(
        caption: str | None = None,
        clip_seconds: float = 1.5,
        reaction_file: Path | None = None,
    ) -> bool:
        if not config.hype_enabled:
            return False
        return hype_engine.trigger(
            caption=caption or config.hype_caption or None,
            clip_seconds=clip_seconds,
            reaction_file=reaction_file,
        )

    hotkey_listener = GlobalHotkeyListener(on_trigger=lambda: trigger_hype_edit())
    hotkey_listener.start()

    ai_director = AIHypeDirector(
        get_buffer=hype_engine.get_buffer_snapshot,
        is_edit_playing=lambda: hype_engine.is_playing,
        on_trigger=lambda cap, secs, rfile: trigger_hype_edit(
            caption=cap,
            clip_seconds=secs,
            reaction_file=rfile,
        ),
    )
    ai_director.configure(
        enabled=config.ai_director_enabled,
        backend=config.ai_backend,
        api_key=config.ai_api_key,
        ollama_model=config.ai_ollama_model,
    )
    ai_director.start()

    def vcam_pump() -> None:
        nonlocal latest_preview, vcam
        interval = 1.0 / max(1, config.fps)
        cur_w, cur_h = config.output_dimensions
        blank_frame = np.full((cur_h, cur_w, 3), 17, dtype=np.uint8)

        while not stop_event.is_set():
            t0 = time.monotonic()

            if reopen_vcam_event.is_set():
                reopen_vcam_event.clear()
                new_w, new_h = config.output_dimensions
                if (new_w, new_h) != (cur_w, cur_h) and config.virtual_cam:
                    if vcam is not None:
                        vcam.close()
                    candidate = VirtualWebcam(width=new_w, height=new_h, fps=config.fps)
                    if candidate.open():
                        vcam = candidate
                        cur_w, cur_h = new_w, new_h
                        blank_frame = np.full((cur_h, cur_w, 3), 17, dtype=np.uint8)
                        print(f"[Abridge] Virtual webcam resized: {vcam.device_name} ({cur_w}x{cur_h})")
                    else:
                        vcam = None

            raw, _ = source.get_latest_frame()
            if raw is not None:
                aspect = config.aspect_tuple
                preview_frame = _prepare_preview_frame(
                    raw,
                    rotation=config.rotation,
                    mirror=config.mirror,
                    aspect_tuple=aspect,
                )
                if config.mtag_enabled:
                    nametag_overlay.apply(
                        preview_frame,
                        nametag=config.mtag_name,
                        offset_y=config.mtag_offset_y,
                    )

                if config.hype_enabled:
                    preview_frame = hype_engine.process(preview_frame)

                with state_lock:
                    latest_preview = preview_frame

                if vcam is not None and vcam.is_active:
                    vcam_frame = cv2.resize(
                        preview_frame,
                        (cur_w, cur_h),
                        interpolation=cv2.INTER_LINEAR,
                    )
                    vcam.send(vcam_frame)
            else:
                with state_lock:
                    latest_preview = None
                if vcam is not None and vcam.is_active:
                    vcam.send(blank_frame)

            dt = time.monotonic() - t0
            if dt < interval:
                stop_event.wait(interval - dt)

    pump_thread = threading.Thread(target=vcam_pump, name="abridge-vcam-pump", daemon=True)
    pump_thread.start()

    def get_frame_for_ui() -> tuple[np.ndarray | None, bool]:
        with state_lock:
            frame_copy = None if latest_preview is None else latest_preview.copy()
        connected = source.is_phone_connected and frame_copy is not None
        return frame_copy, connected

    def on_set_aspect(ratio: str) -> None:
        config.aspect_ratio = ratio
        config.save(config_path)
        reopen_vcam_event.set()

    def on_set_rotation(deg: int) -> None:
        config.rotation = deg
        config.save(config_path)

    def on_set_mirror(mir: bool) -> None:
        config.mirror = mir
        config.save(config_path)

    def on_reconnect() -> str:
        if mode == "native":
            _, msg = setup_native_usb_bridge(
                port=config.port,
                serial=device_serial,
                auto_install_apk=True,
                launch_app=True,
            )
        elif mode == "browser":
            _, msg = setup_usb_bridge(port=config.port, serial=device_serial, open_browser=True)
        else:
            msg = "Stream URL mode active."
        print(f"[Abridge] ADB: {msg}")
        return msg

    def on_install_driver() -> tuple[bool, str]:
        nonlocal vcam
        ok, msg = install_unity_capture_driver()
        if not ok:
            return False, msg
        time.sleep(0.8)
        if vcam is not None:
            vcam.close()
        candidate = VirtualWebcam(width=config.width, height=config.height, fps=config.fps)
        if candidate.open():
            vcam = candidate
            return True, vcam.device_name
        return False, "Driver registered — restart Abridge to activate."

    def on_set_mtag(enabled: bool, name: str, offset_y: int) -> None:
        was_enabled = config.mtag_enabled
        config.mtag_enabled = enabled
        config.mtag_name = name
        config.mtag_offset_y = offset_y
        config.save(config_path)
        if not enabled and was_enabled:
            nametag_overlay.reset()

    def on_set_hype(enabled: bool, caption: str) -> None:
        config.hype_enabled = enabled
        config.hype_caption = caption
        config.save(config_path)
        if not enabled:
            hype_engine.clear()

    def on_set_ai(enabled: bool, backend: str, api_key: str, ollama_model: str) -> None:
        config.ai_director_enabled = enabled
        config.ai_backend = backend
        config.ai_api_key = api_key
        config.ai_ollama_model = ollama_model
        config.save(config_path)
        ai_director.configure(
            enabled=enabled,
            backend=backend,
            api_key=api_key,
            ollama_model=ollama_model,
        )

    def on_set_camera(front: bool) -> None:
        if h264_source is not None:
            h264_source.send_command("CAMERA:FRONT" if front else "CAMERA:BACK")

    def on_set_1080p(full_hd: bool) -> None:
        config.width = 1920 if full_hd else 1280
        config.height = 1080 if full_hd else 720
        config.save(config_path)
        if h264_source is not None:
            h264_source.send_command("RES:1080P" if full_hd else "RES:720P")
        reopen_vcam_event.set()

    def on_set_torch(on: bool) -> None:
        if h264_source is not None:
            h264_source.send_command("TORCH:ON" if on else "TORCH:OFF")

    try:
        if config.show_preview:
            ui_state = UiState(
                aspect_ratio=config.aspect_ratio,
                rotation=config.rotation,
                mirror=config.mirror,
                is_front_camera=False,
                is_1080p=(config.width >= 1920),
                torch_on=False,
                vcam_device=vcam.device_name if (vcam is not None and vcam.is_active) else "",
                mtag_enabled=config.mtag_enabled,
                mtag_name=config.mtag_name,
                mtag_offset_y=config.mtag_offset_y,
                hype_enabled=config.hype_enabled,
                hype_caption=config.hype_caption,
                ai_director_enabled=config.ai_director_enabled,
                ai_backend=config.ai_backend,
                ai_api_key=config.ai_api_key,
                ai_ollama_model=config.ai_ollama_model,
                ai_status=ai_director.last_status,
            )
            window = AbridgeDesktopWindow(
                initial_state=ui_state,
                native_mode=(h264_source is not None),
                get_frame=get_frame_for_ui,
                on_set_aspect=on_set_aspect,
                on_set_rotation=on_set_rotation,
                on_set_mirror=on_set_mirror,
                on_reconnect=on_reconnect,
                on_install_driver=on_install_driver,
                on_set_mtag=on_set_mtag,
                on_set_hype=on_set_hype,
                on_trigger_hype=trigger_hype_edit,
                on_set_ai=on_set_ai,
                get_ai_status=lambda: ai_director.last_status,
                on_set_camera=on_set_camera if h264_source is not None else None,
                on_set_1080p=on_set_1080p if h264_source is not None else None,
                on_set_torch=on_set_torch if h264_source is not None else None,
            )
            window.run()
        else:
            print("[Abridge] Running headless. Press Ctrl+C to stop.")
            while True:
                time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        ai_director.stop()
        hotkey_listener.stop()
        stop_event.set()
        pump_thread.join(timeout=3.0)
        if vcam is not None:
            vcam.close()
        source.stop()

    return 0
