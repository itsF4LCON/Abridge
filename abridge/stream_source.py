"""Optional MJPEG/RTSP stream source (e.g., Android IP Webcam app over Wi-Fi or USB)."""

from __future__ import annotations

import threading
import time

import cv2
import numpy as np


class StreamSource:
    """Continuously reads frames from an HTTP MJPEG / RTSP URL in a background thread."""

    def __init__(self, url: str) -> None:
        self.url = url
        self._lock = threading.Lock()
        self._latest_frame: np.ndarray | None = None
        self._frame_seq = 0
        self._connected = False
        self._fps_timestamps: list[float] = []
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_phone_connected(self) -> bool:
        with self._lock:
            return self._connected

    @property
    def rx_fps(self) -> float:
        now = time.monotonic()
        with self._lock:
            self._fps_timestamps = [t for t in self._fps_timestamps if now - t <= 1.0]
            return float(len(self._fps_timestamps))

    def get_latest_frame(self) -> tuple[np.ndarray | None, int]:
        with self._lock:
            if self._latest_frame is None:
                return None, self._frame_seq
            return self._latest_frame.copy(), self._frame_seq

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="abridge-stream", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def _run(self) -> None:
        while not self._stop_event.is_set():
            cap = cv2.VideoCapture(self.url)
            if not cap.isOpened():
                with self._lock:
                    self._connected = False
                cap.release()
                self._stop_event.wait(1.5)
                continue

            with self._lock:
                self._connected = True

            try:
                while not self._stop_event.is_set():
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        break
                    now = time.monotonic()
                    with self._lock:
                        self._latest_frame = frame
                        self._frame_seq += 1
                        self._fps_timestamps.append(now)
            finally:
                cap.release()
                with self._lock:
                    self._connected = False

            if not self._stop_event.is_set():
                self._stop_event.wait(1.0)
