"""Cross-platform virtual webcam output and aspect-ratio frame transforms."""

from __future__ import annotations

import platform

import cv2
import numpy as np

try:
    import pyvirtualcam
except ImportError:  # pragma: no cover
    pyvirtualcam = None  # type: ignore[assignment]

from abridge.driver import get_registered_driver_name


def crop_to_aspect(frame: np.ndarray, aspect_w: int, aspect_h: int) -> np.ndarray:
    """Center-crop a BGR frame to match the requested aspect ratio without stretching."""
    src_h, src_w = frame.shape[:2]
    if src_h <= 0 or src_w <= 0 or aspect_w <= 0 or aspect_h <= 0:
        return frame

    target_ratio = float(aspect_w) / float(aspect_h)
    src_ratio = float(src_w) / float(src_h)

    if abs(src_ratio - target_ratio) < 0.005:
        return frame

    if src_ratio > target_ratio:
        # Frame is wider than target -> crop left/right.
        new_w = max(2, int(round(src_h * target_ratio)))
        x0 = (src_w - new_w) // 2
        return frame[:, x0 : x0 + new_w]
    else:
        # Frame is taller than target -> crop top/bottom.
        new_h = max(2, int(round(src_w / target_ratio)))
        y0 = (src_h - new_h) // 2
        return frame[y0 : y0 + new_h, :]


def transform_frame(
    frame: np.ndarray,
    target_width: int,
    target_height: int,
    rotation: int = 0,
    mirror: bool = False,
    aspect_ratio: tuple[int, int] | None = None,
) -> np.ndarray:
    """Rotate, mirror, optionally center-crop to aspect ratio, and fit into (target_width, target_height)."""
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

    if aspect_ratio is not None:
        out = crop_to_aspect(out, aspect_ratio[0], aspect_ratio[1])

    src_h, src_w = out.shape[:2]
    if src_w == target_width and src_h == target_height:
        return out

    # Letterbox/pillarbox to preserve exact aspect ratio inside the virtual webcam output frame.
    scale = min(target_width / float(src_w), target_height / float(src_h))
    new_w = max(1, int(round(src_w * scale)))
    new_h = max(1, int(round(src_h * scale)))
    resized = cv2.resize(out, (new_w, new_h), interpolation=cv2.INTER_LINEAR)

    canvas = np.zeros((target_height, target_width, 3), dtype=np.uint8)
    offset_x = (target_width - new_w) // 2
    offset_y = (target_height - new_h) // 2
    canvas[offset_y : offset_y + new_h, offset_x : offset_x + new_w] = resized
    return canvas


class VirtualWebcam:
    """Wraps pyvirtualcam with clean startup/shutdown and OS-specific guidance."""

    def __init__(self, width: int, height: int, fps: int = 30) -> None:
        self.width = width
        self.height = height
        self.fps = fps
        self._cam = None
        self.device_name: str = ""
        self.error: str = ""

    @property
    def is_active(self) -> bool:
        return self._cam is not None

    def open(self) -> bool:
        """Open the virtual webcam device (prefers dedicated Abridge Webcam driver on Windows)."""
        if pyvirtualcam is None:
            self.error = "pyvirtualcam is not installed."
            return False

        system = platform.system()
        if system == "Windows":
            # Prefer our dedicated UnityCapture ('Abridge Webcam') backend over OBS Virtual Camera.
            last_exc: Exception | None = None
            for backend in ("unitycapture", "obs"):
                try:
                    self._cam = pyvirtualcam.Camera(
                        width=self.width,
                        height=self.height,
                        fps=self.fps,
                        fmt=pyvirtualcam.PixelFormat.BGR,
                        backend=backend,
                    )
                    if backend == "unitycapture":
                        self.device_name = get_registered_driver_name() or self._cam.device
                    else:
                        self.device_name = self._cam.device
                    self.error = ""
                    return True
                except Exception as exc:
                    last_exc = exc
                    self._cam = None

            self.error = (
                f"{last_exc} — Open Settings -> Install Driver to register Abridge Webcam."
            )
            return False

        try:
            self._cam = pyvirtualcam.Camera(
                width=self.width,
                height=self.height,
                fps=self.fps,
                fmt=pyvirtualcam.PixelFormat.BGR,
            )
            self.device_name = self._cam.device
            self.error = ""
            return True
        except Exception as exc:
            self._cam = None
            self.error = f"{exc} — Load v4l2loopback (`sudo modprobe v4l2loopback`)."
            return False

    def send(self, bgr_frame: np.ndarray) -> None:
        """Send a BGR frame matching (height, width, 3) to the virtual camera."""
        if self._cam is not None:
            self._cam.send(bgr_frame)

    def close(self) -> None:
        if self._cam is not None:
            try:
                self._cam.close()
            finally:
                self._cam = None
                self.device_name = ""
