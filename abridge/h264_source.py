"""Ultra-low-latency H.264 USB TCP client + PyAV decoder for the native Abridge Cam Android app."""

from __future__ import annotations

import socket
import struct
import threading
import time

import av
import numpy as np


def _recv_exact(sock: socket.socket, n: int) -> bytes | None:
    """Read exactly n bytes from a TCP socket, or return None on EOF."""
    chunks: list[bytes] = []
    remaining = n
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


class H264UsbSource:
    """Connects to Abridge Cam on Android (via adb forward tcp:9000) and decodes H.264 with PyAV."""

    def __init__(self, host: str = "127.0.0.1", port: int = 9000) -> None:
        self.host = host
        self.port = port

        self._lock = threading.Lock()
        self._latest_frame: np.ndarray | None = None
        self._frame_seq = 0
        self._connected = False
        self._fps_timestamps: list[float] = []

        self._sock_lock = threading.Lock()
        self._sock: socket.socket | None = None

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

    def send_command(self, command: str) -> bool:
        """Send a newline-terminated control command (e.g. 'CAMERA:FRONT', 'RES:1080P') to the phone."""
        payload = (command.strip() + "\n").encode("utf-8")
        with self._sock_lock:
            sock = self._sock
            if sock is None:
                return False
            try:
                sock.sendall(payload)
                return True
            except OSError:
                return False

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="abridge-h264-usb", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._sock_lock:
            if self._sock is not None:
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def _run(self) -> None:
        while not self._stop_event.is_set():
            sock: socket.socket | None = None
            try:
                sock = socket.create_connection((self.host, self.port), timeout=2.0)
                sock.settimeout(3.0)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                with self._lock:
                    self._connected = False
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
                self._stop_event.wait(0.8)
                continue

            with self._sock_lock:
                self._sock = sock
            with self._lock:
                self._connected = True

            codec = av.CodecContext.create("h264", "r")
            codec.thread_type = "SLICE"
            last_keyframe_req = 0.0

            try:
                while not self._stop_event.is_set():
                    try:
                        header = _recv_exact(sock, 4)
                    except socket.timeout:
                        continue
                    if header is None:
                        break

                    (length,) = struct.unpack(">I", header)
                    if length <= 0 or length > 8 * 1024 * 1024:
                        break

                    try:
                        payload = _recv_exact(sock, length)
                    except socket.timeout:
                        break
                    if payload is None:
                        break

                    packet = av.Packet(payload)
                    try:
                        frames = codec.decode(packet)
                    except av.FFmpegError:
                        # Wait for SPS/PPS + next IDR keyframe (normal on initial connect).
                        now = time.monotonic()
                        if now - last_keyframe_req >= 0.5:
                            last_keyframe_req = now
                            self.send_command("KEYFRAME")
                        continue

                    for frame in frames:
                        bgr = frame.to_ndarray(format="bgr24")
                        now = time.monotonic()
                        with self._lock:
                            self._latest_frame = bgr
                            self._frame_seq += 1
                            self._fps_timestamps.append(now)
            except OSError:
                pass
            finally:
                with self._sock_lock:
                    if self._sock is sock:
                        self._sock = None
                try:
                    sock.close()
                except OSError:
                    pass
                with self._lock:
                    self._connected = False

            if not self._stop_event.is_set():
                self._stop_event.wait(0.6)
