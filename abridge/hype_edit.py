"""Live Hype Edit engine: pops up a vertical 9:16 TikTok-style edit card over your live webcam."""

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


def _crop_vertical_9_16(frame: np.ndarray, card_w: int, card_h: int) -> np.ndarray:
    """Center-crop a landscape/square frame into a vertical 9:16 card without stretching."""
    h, w = frame.shape[:2]
    target_ratio = float(card_w) / max(1.0, float(card_h))
    src_ratio = float(w) / max(1.0, float(h))

    if src_ratio > target_ratio:
        crop_w = max(2, int(round(h * target_ratio)))
        x0 = (w - crop_w) // 2
        cropped = frame[:, x0 : x0 + crop_w]
    else:
        crop_h = max(2, int(round(w / target_ratio)))
        y0 = (h - crop_h) // 2
        cropped = frame[y0 : y0 + crop_h, :]

    return cv2.resize(cropped, (card_w, card_h), interpolation=cv2.INTER_LINEAR)


def _apply_zoom(frame: np.ndarray, zoom: float, dx: int = 0, dy: int = 0) -> np.ndarray:
    """Zoom into the center of a BGR card with optional shake offset (dx, dy)."""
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


def _apply_phonk_grade(frame: np.ndarray, chroma_shift: int = 4) -> np.ndarray:
    """High-contrast crushed B&W + subtle RGB chromatic aberration split + dark vignette."""
    h, w = frame.shape[:2]

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    lut = np.clip((np.arange(256, dtype=np.float32) - 115.0) * 1.65 + 122.0, 0, 255).astype(np.uint8)
    crushed = cv2.LUT(gray, lut)

    b = np.roll(crushed, -chroma_shift, axis=1)
    g = crushed
    r = np.roll(crushed, chroma_shift, axis=1)
    styled = cv2.merge([b, g, r])

    yy, xx = np.ogrid[:h, :w]
    cy, cx = h * 0.5, w * 0.5
    dist_sq = ((xx - cx) / max(1.0, cx)) ** 2 + ((yy - cy) / max(1.0, cy)) ** 2
    vignette = np.clip(1.0 - 0.45 * dist_sq, 0.32, 1.0).astype(np.float32)
    return (styled.astype(np.float32) * vignette[:, :, None]).astype(np.uint8)


def _wrap_text(text: str, font: int, scale: float, thickness: int, max_width: int) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for word in words[1:]:
        candidate = f"{cur} {word}"
        (tw, _), _ = cv2.getTextSize(candidate, font, scale, thickness)
        if tw <= max_width:
            cur = candidate
        else:
            lines.append(cur)
            cur = word
    lines.append(cur)
    return lines


def _draw_tiktok_caption(card: np.ndarray, caption: str) -> np.ndarray:
    """Draw bold wrapped TikTok-style impact text centered inside the vertical 9:16 card."""
    text = caption.strip().upper()
    if not text:
        return card

    out = card.copy()
    h, w = out.shape[:2]
    font = cv2.FONT_HERSHEY_DUPLEX
    scale = max(0.55, min(1.2, w / 260.0))
    thickness = max(2, int(round(scale * 2.2)))
    max_w = int(w * 0.86)

    lines = _wrap_text(text, font, scale, thickness, max_w)
    while len(lines) > 3 and scale > 0.42:
        scale *= 0.85
        thickness = max(1, int(round(scale * 2.2)))
        lines = _wrap_text(text, font, scale, thickness, max_w)

    line_h = int(round(cv2.getTextSize("Ag", font, scale, thickness)[0][1] * 1.45))
    total_h = line_h * len(lines)
    start_y = int(h * 0.72) - total_h // 2

    for idx, line in enumerate(lines):
        (tw, _), _ = cv2.getTextSize(line, font, scale, thickness)
        x = (w - tw) // 2
        y = start_y + (idx + 1) * line_h
        cv2.putText(out, line, (x, y), font, scale, (10, 10, 10), thickness + 4, cv2.LINE_AA)
        cv2.putText(out, line, (x, y), font, scale, (255, 255, 255), thickness, cv2.LINE_AA)

    return out


def _composite_tiktok_card(
    live_frame: np.ndarray,
    card: np.ndarray,
    progress: float,
    slide_t: float = 1.0,
) -> np.ndarray:
    """Overlay the 9:16 TikTok edit card onto the right side of the live webcam frame."""
    out = live_frame.copy()
    fh, fw = out.shape[:2]
    ch, cw = card.shape[:2]

    margin_x = max(16, int(fw * 0.03))
    target_x = max(margin_x, fw - cw - margin_x)
    # Smooth slide-in/out from the right edge
    slide_offset = int(round((1.0 - max(0.0, min(1.0, slide_t))) * (cw + margin_x * 2)))
    x1 = target_x + slide_offset
    y1 = max(8, (fh - ch) // 2)

    if x1 >= fw or y1 >= fh:
        return out

    vis_w = min(cw, fw - x1)
    vis_h = min(ch, fh - y1)
    if vis_w <= 4 or vis_h <= 4:
        return out

    # Subtle drop shadow behind the card
    shadow_pad = max(6, int(cw * 0.03))
    sx1 = max(0, x1 + shadow_pad)
    sy1 = max(0, y1 + shadow_pad)
    sx2 = min(fw, x1 + vis_w + shadow_pad)
    sy2 = min(fh, y1 + vis_h + shadow_pad)
    if sx2 > sx1 and sy2 > sy1:
        s_roi = out[sy1:sy2, sx1:sx2]
        cv2.addWeighted(np.zeros_like(s_roi), 0.45, s_roi, 0.55, 0.0, dst=s_roi)

    # Paste card pixels
    card_slice = card[:vis_h, :vis_w].copy()

    # Thin TikTok-style progress bar along the bottom of the card
    bar_h = max(3, ch // 140)
    bar_y1 = max(0, vis_h - bar_h - 4)
    bar_y2 = min(vis_h, bar_y1 + bar_h)
    cv2.rectangle(card_slice, (6, bar_y1), (max(6, vis_w - 6), bar_y2), (60, 60, 60), -1)
    fill_x = 6 + int(round(max(0.0, min(1.0, progress)) * max(0, vis_w - 12)))
    cv2.rectangle(card_slice, (6, bar_y1), (fill_x, bar_y2), (255, 255, 255), -1)

    out[y1 : y1 + vis_h, x1 : x1 + vis_w] = card_slice

    # Crisp thin border framing the TikTok card
    cv2.rectangle(out, (x1, y1), (x1 + vis_w - 1, y1 + vis_h - 1), (240, 240, 235), 2)
    return out


class HypeEditEngine:
    """Maintains a rolling webcam buffer and overlays a vertical 9:16 TikTok edit card live."""

    def __init__(self, fps: int = 30, buffer_seconds: float = 3.0) -> None:
        self.fps = max(10, fps)
        self._max_frames = max(30, int(round(self.fps * buffer_seconds)))
        self._lock = threading.Lock()
        self._ring: collections.deque[np.ndarray] = collections.deque(maxlen=self._max_frames)
        # Each queued playback step is (card_bgr, progress_0_to_1, slide_t_0_to_1)
        self._playback: collections.deque[tuple[np.ndarray, float, float]] = collections.deque()

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return len(self._playback) > 0

    def clear(self) -> None:
        with self._lock:
            self._ring.clear()
            self._playback.clear()

    def process(self, live_frame: np.ndarray) -> np.ndarray:
        """Keep live_frame running while compositing the TikTok edit card on top when triggered."""
        with self._lock:
            self._ring.append(live_frame.copy())
            if not self._playback:
                return live_frame
            card, progress, slide_t = self._playback.popleft()

        return _composite_tiktok_card(live_frame, card, progress=progress, slide_t=slide_t)

    def trigger(self, caption: str | None = None) -> bool:
        """Build and queue a vertical 9:16 TikTok hype edit card from the rolling buffer."""
        with self._lock:
            if self._playback:
                return False
            frames = list(self._ring)

        if len(frames) < 12:
            return False

        chosen_caption = (caption or "").strip() or random.choice(DEFAULT_HYPE_CAPTIONS)
        sequence = self._build_tiktok_sequence(frames, chosen_caption)

        with self._lock:
            self._playback = collections.deque(sequence)
        self._play_optional_sound()
        return True

    def _build_tiktok_sequence(
        self,
        frames: list[np.ndarray],
        caption: str,
    ) -> list[tuple[np.ndarray, float, float]]:
        """Build vertical 9:16 card frames: slide-in slow-mo -> flash -> phonk freeze -> slide-out."""
        fh, fw = frames[-1].shape[:2]

        # Vertical 9:16 card sized cleanly relative to the live frame (~80% height, 9:16 width)
        card_h = max(160, int(round(fh * 0.80)))
        card_w = max(90, int(round(card_h * (9.0 / 16.0))))
        if card_w > int(fw * 0.42):
            card_w = max(90, int(fw * 0.42))
            card_h = min(int(fh * 0.88), int(round(card_w * (16.0 / 9.0))))
        card_w -= card_w % 2
        card_h -= card_h % 2

        peak_offset = min(len(frames) - 1, max(3, int(self.fps * 0.30)))
        peak_idx = len(frames) - 1 - peak_offset
        start_idx = max(0, peak_idx - int(self.fps * 1.6))
        clip = frames[start_idx : peak_idx + 1] or frames[-1:]

        # Pre-crop clip frames into crisp 9:16 vertical cards
        cards = [_crop_vertical_9_16(f, card_w, card_h) for f in clip]

        raw_cards: list[np.ndarray] = []

        # Phase 1: Speed-ramped replay into slow-mo (~0.95s)
        ramp_steps = max(16, int(self.fps * 0.95))
        n = len(cards)
        for i in range(ramp_steps):
            t = i / max(1.0, float(ramp_steps - 1))
            eased = 1.0 - (1.0 - t) ** 2.4
            src_i = min(n - 1, int(round(eased * (n - 1))))
            zoom = 1.0 + 0.14 * t
            raw_cards.append(_apply_zoom(cards[src_i], zoom))

        peak_card = cards[-1]

        # Phase 2: Impact white flash (2 frames)
        white = np.full((card_h, card_w, 3), 255, dtype=np.uint8)
        raw_cards.append(white)
        raw_cards.append(cv2.addWeighted(white, 0.55, peak_card, 0.45, 0.0))

        # Phase 3: Freeze-frame phonk edit (~1.45s) with decaying shake + bold caption
        styled = _apply_phonk_grade(peak_card, chroma_shift=max(3, card_w // 75))
        styled = _draw_tiktok_caption(styled, caption)
        freeze_steps = max(24, int(self.fps * 1.45))

        for i in range(freeze_steps):
            t = i / max(1.0, float(freeze_steps - 1))
            amp = int(round(max(0.0, (1.0 - t * 2.2)) * (card_w * 0.025)))
            dx = random.randint(-amp, amp) if amp > 0 else 0
            dy = random.randint(-amp, amp) if amp > 0 else 0
            zoom = 1.16 - 0.05 * t
            raw_cards.append(_apply_zoom(styled, zoom, dx=dx, dy=dy))

        # Attach progress (0..1) and smooth slide-in / slide-out easing
        total = len(raw_cards)
        slide_in_frames = min(6, total // 6)
        slide_out_frames = min(6, total // 6)
        result: list[tuple[np.ndarray, float, float]] = []

        for i, card in enumerate(raw_cards):
            progress = i / max(1.0, float(total - 1))
            if i < slide_in_frames:
                u = (i + 1) / float(slide_in_frames)
                slide_t = 1.0 - (1.0 - u) ** 3
            elif i >= total - slide_out_frames:
                u = (total - i) / float(slide_out_frames)
                slide_t = 1.0 - (1.0 - u) ** 2
            else:
                slide_t = 1.0
            result.append((card, progress, slide_t))

        return result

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
