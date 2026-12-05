"""Live Hype Edit engine: rolling webcam buffer -> speed-ramp slow-mo -> flash -> freeze-frame edit."""

from __future__ import annotations

import collections
import ctypes
import ctypes.wintypes
import platform
import random
import threading
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from abridge.paths import get_user_data_dir

if platform.system() == "Windows":
    import winsound
else:  # pragma: no cover
    winsound = None  # type: ignore[assignment]

DEFAULT_HYPE_CAPTIONS = [
    "AURA +1000",
    "TOO COLD",
    "LOCKED IN",
    "MAIN CHARACTER",
    "DIFFERENT BREED",
    "NO WAY HE JUST DID THAT",
    "CINEMA.",
    "UNREAL.",
]


def _apply_zoom(frame: np.ndarray, zoom: float, dx: int = 0, dy: int = 0) -> np.ndarray:
    """Zoom into the center of a BGR frame with optional shake offset (dx, dy)."""
    h, w = frame.shape[:2]
    if zoom <= 1.001 and dx == 0 and dy == 0:
        return frame

    crop_w = max(2, int(round(w / zoom)))
    crop_h = max(2, int(round(h / zoom)))
    x0 = (w - crop_w) // 2 + dx
    y0 = (h - crop_h) // 2 + dy
    x0 = max(0, min(w - crop_w, x0))
    y0 = max(0, min(h - crop_h, y0))

    cropped = frame[y0 : y0 + crop_h, x0 : x0 + crop_w]
    return cv2.resize(cropped, (w, h), interpolation=cv2.INTER_LINEAR)


def _apply_phonk_grade(frame: np.ndarray, chroma_shift: int = 6) -> np.ndarray:
    """High-contrast crushed B&W + subtle RGB chromatic aberration split + dark vignette."""
    h, w = frame.shape[:2]

    # High-contrast B&W base
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    # S-curve contrast crush
    lut = np.clip((np.arange(256, dtype=np.float32) - 115.0) * 1.65 + 122.0, 0, 255).astype(np.uint8)
    crushed = cv2.LUT(gray, lut)

    # Chromatic aberration split (shift red right, blue left)
    b = np.roll(crushed, -chroma_shift, axis=1)
    g = crushed
    r = np.roll(crushed, chroma_shift, axis=1)
    styled = cv2.merge([b, g, r])

    # Subtle radial vignette
    yy, xx = np.ogrid[:h, :w]
    cy, cx = h * 0.5, w * 0.5
    dist_sq = ((xx - cx) / max(1.0, cx)) ** 2 + ((yy - cy) / max(1.0, cy)) ** 2
    vignette = np.clip(1.0 - 0.42 * dist_sq, 0.35, 1.0).astype(np.float32)
    styled = (styled.astype(np.float32) * vignette[:, :, None]).astype(np.uint8)
    return styled


def _draw_hype_caption(frame: np.ndarray, caption: str) -> np.ndarray:
    """Draw bold impact-style caption centered near the lower third of the frame."""
    text = caption.strip().upper()
    if not text:
        return frame

    out = frame.copy()
    h, w = out.shape[:2]
    font = cv2.FONT_HERSHEY_DUPLEX
    scale = max(0.9, min(2.4, w / 560.0))
    thickness = max(3, int(round(scale * 2.5)))

    # Shrink font if caption is long (e.g. AI-generated sentences)
    (tw, th), _ = cv2.getTextSize(text, font, scale, thickness)
    max_w = int(w * 0.88)
    while tw > max_w and scale > 0.55:
        scale *= 0.88
        thickness = max(2, int(round(scale * 2.5)))
        (tw, th), _ = cv2.getTextSize(text, font, scale, thickness)

    x = (w - tw) // 2
    y = int(h * 0.84)

    # Thick black outline + crisp white fill
    cv2.putText(out, text, (x, y), font, scale, (10, 10, 10), thickness + 6, cv2.LINE_AA)
    cv2.putText(out, text, (x, y), font, scale, (255, 255, 255), thickness, cv2.LINE_AA)
    return out


class HypeEditEngine:
    """Maintains a rolling webcam ring buffer and plays instant live hype edits on demand."""

    def __init__(self, fps: int = 30, buffer_seconds: float = 3.0) -> None:
        self.fps = max(10, fps)
        self._max_frames = max(30, int(round(self.fps * buffer_seconds)))
        self._lock = threading.Lock()
        self._ring: collections.deque[np.ndarray] = collections.deque(maxlen=self._max_frames)
        self._playback: collections.deque[np.ndarray] = collections.deque()

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return len(self._playback) > 0

    def clear(self) -> None:
        with self._lock:
            self._ring.clear()
            self._playback.clear()

    def process(self, live_frame: np.ndarray) -> np.ndarray:
        """Record live_frame into the rolling buffer, or return the next edit playback frame."""
        with self._lock:
            if self._playback:
                return self._playback.popleft()
            self._ring.append(live_frame.copy())
            return live_frame

    def trigger(self, caption: str | None = None) -> bool:
        """Build and queue a live hype edit from the rolling buffer. Returns False if buffer is too short."""
        with self._lock:
            if self._playback:
                return False
            frames = list(self._ring)

        if len(frames) < 12:
            return False

        chosen_caption = (caption or "").strip() or random.choice(DEFAULT_HYPE_CAPTIONS)
        sequence = self._build_edit_sequence(frames, chosen_caption)

        with self._lock:
            self._playback = collections.deque(sequence)
        self._play_optional_sound()
        return True

    def _build_edit_sequence(self, frames: list[np.ndarray], caption: str) -> list[np.ndarray]:
        """Build speed-ramp slow-mo -> white flash -> freeze-frame phonk edit."""
        # Pick peak frame slightly before the keypress (~0.3s back) so we catch the pose/action.
        peak_offset = min(len(frames) - 1, max(3, int(self.fps * 0.30)))
        peak_idx = len(frames) - 1 - peak_offset
        start_idx = max(0, peak_idx - int(self.fps * 1.6))
        clip = frames[start_idx : peak_idx + 1]
        if not clip:
            clip = frames[-1:]

        out: list[np.ndarray] = []

        # Phase 1: Speed-ramped replay (~1.0s = ~28 frames) easing into slow-mo with subtle zoom-in
        ramp_steps = max(16, int(self.fps * 0.95))
        n = len(clip)
        for i in range(ramp_steps):
            t = i / max(1.0, float(ramp_steps - 1))
            # Ease-out curve: fast at the start, dramatic slow-mo approaching the peak frame
            eased = 1.0 - (1.0 - t) ** 2.4
            src_i = min(n - 1, int(round(eased * (n - 1))))
            zoom = 1.0 + 0.14 * t
            out.append(_apply_zoom(clip[src_i], zoom))

        peak_frame = clip[-1]
        h, w = peak_frame.shape[:2]

        # Phase 2: Impact white flash (2 frames)
        white = np.full((h, w, 3), 255, dtype=np.uint8)
        out.append(white)
        out.append(cv2.addWeighted(white, 0.55, peak_frame, 0.45, 0.0))

        # Phase 3: Freeze-frame phonk edit (~1.4s = ~42 frames) with decaying bass-drop shake
        styled_peak = _apply_phonk_grade(peak_frame, chroma_shift=max(4, w // 180))
        styled_peak = _draw_hype_caption(styled_peak, caption)
        freeze_steps = max(24, int(self.fps * 1.45))

        for i in range(freeze_steps):
            t = i / max(1.0, float(freeze_steps - 1))
            # Sharp shake on the beat drop that decays smoothly
            amp = int(round(max(0.0, (1.0 - t * 2.2)) * (w * 0.018)))
            dx = random.randint(-amp, amp) if amp > 0 else 0
            dy = random.randint(-amp, amp) if amp > 0 else 0
            zoom = 1.18 - 0.05 * t
            out.append(_apply_zoom(styled_peak, zoom, dx=dx, dy=dy))

        return out

    @staticmethod
    def _play_optional_sound() -> None:
        """If the user placed any .wav clips in sounds/, play a random one asynchronously."""
        if winsound is None:
            return
        candidates: list[Path] = []
        for folder in (get_user_data_dir() / "sounds", Path(__file__).resolve().parent.parent / "sounds"):
            if folder.is_dir():
                candidates.extend(sorted(folder.glob("*.wav")))
        if not candidates:
            return
        chosen = random.choice(candidates)
        try:
            winsound.PlaySound(str(chosen), winsound.SND_FILENAME | winsound.SND_ASYNC)
        except Exception:
            pass


class GlobalHotkeyListener:
    """Listens for a system-wide Windows hotkey (default: F8) even when minimized to tray."""

    VK_F8 = 0x77
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012
    HOTKEY_ID = 1

    def __init__(self, on_trigger: Callable[[], None], vk_code: int = VK_F8) -> None:
        self._on_trigger = on_trigger
        self._vk_code = vk_code
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self._stop_event = threading.Event()

    def start(self) -> bool:
        if platform.system() != "Windows":
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="abridge-hotkey", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        if platform.system() == "Windows" and self._thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, self.WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
            self._thread_id = 0

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()

        if not user32.RegisterHotKey(None, self.HOTKEY_ID, 0, self._vk_code):
            return

        msg = ctypes.wintypes.MSG()
        try:
            while not self._stop_event.is_set():
                res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res <= 0:
                    break
                if msg.message == self.WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                    self._on_trigger()
        finally:
            user32.UnregisterHotKey(None, self.HOTKEY_ID)
