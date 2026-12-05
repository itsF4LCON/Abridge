"""Live Hype Edit engine: face-tracked 4:3 TikTok/meme overlay card with reaction GIFs/images."""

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
from PIL import Image, ImageSequence

from abridge.paths import get_bundled_yunet_model, get_reactions_dirs, get_user_data_dir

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

REACTION_EXTS = {".gif", ".webp", ".jpg", ".jpeg", ".png"}


def _crop_face_centered(
    frame: np.ndarray,
    card_w: int,
    card_h: int,
    face_center: tuple[float, float] | None = None,
    face_zoom: float = 1.15,
) -> np.ndarray:
    """Crop a BGR frame to (card_w:card_h) aspect ratio centered on face_center without stretching."""
    h, w = frame.shape[:2]
    target_ratio = float(card_w) / max(1.0, float(card_h))
    src_ratio = float(w) / max(1.0, float(h))

    if src_ratio > target_ratio:
        base_h = float(h)
        base_w = base_h * target_ratio
    else:
        base_w = float(w)
        base_h = base_w / target_ratio

    zoom = max(1.0, face_zoom) if face_center is not None else 1.0
    crop_w = max(2, min(w, int(round(base_w / zoom))))
    crop_h = max(2, min(h, int(round(base_h / zoom))))

    if face_center is not None:
        cx, cy = face_center
    else:
        cx, cy = w * 0.5, h * 0.5

    x0 = int(round(cx - crop_w * 0.5))
    y0 = int(round(cy - crop_h * 0.5))
    x0 = max(0, min(w - crop_w, x0))
    y0 = max(0, min(h - crop_h, y0))

    cropped = frame[y0 : y0 + crop_h, x0 : x0 + crop_w]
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


def _draw_card_caption(card: np.ndarray, caption: str) -> np.ndarray:
    """Draw bold wrapped impact caption inside the 4:3 card."""
    text = caption.strip().upper()
    if not text:
        return card

    out = card.copy()
    h, w = out.shape[:2]
    font = cv2.FONT_HERSHEY_DUPLEX
    scale = max(0.58, min(1.3, w / 360.0))
    thickness = max(2, int(round(scale * 2.2)))
    max_w = int(w * 0.88)

    lines = _wrap_text(text, font, scale, thickness, max_w)
    while len(lines) > 3 and scale > 0.44:
        scale *= 0.85
        thickness = max(1, int(round(scale * 2.2)))
        lines = _wrap_text(text, font, scale, thickness, max_w)

    line_h = int(round(cv2.getTextSize("Ag", font, scale, thickness)[0][1] * 1.45))
    total_h = line_h * len(lines)
    start_y = int(h * 0.78) - total_h // 2

    for idx, line in enumerate(lines):
        (tw, _), _ = cv2.getTextSize(line, font, scale, thickness)
        x = (w - tw) // 2
        y = start_y + (idx + 1) * line_h
        cv2.putText(out, line, (x, y), font, scale, (10, 10, 10), thickness + 4, cv2.LINE_AA)
        cv2.putText(out, line, (x, y), font, scale, (255, 255, 255), thickness, cv2.LINE_AA)

    return out


def _fit_reaction_to_card(bgr: np.ndarray, card_w: int, card_h: int) -> np.ndarray:
    """Fit the entire reaction image/GIF cleanly inside the 4:3 card with a blurred backdrop (zero cropping)."""
    src_h, src_w = bgr.shape[:2]
    if src_h <= 0 or src_w <= 0:
        return np.zeros((card_h, card_w, 3), dtype=np.uint8)

    # Blurred darkened fill behind the full image so nothing looks empty if aspect ratios differ.
    bg = cv2.resize(bgr, (card_w, card_h), interpolation=cv2.INTER_LINEAR)
    bg = cv2.GaussianBlur(bg, (31, 31), 0)
    bg = (bg.astype(np.float32) * 0.35).astype(np.uint8)

    scale = min(card_w / float(src_w), card_h / float(src_h))
    new_w = max(1, int(round(src_w * scale)))
    new_h = max(1, int(round(src_h * scale)))
    resized = cv2.resize(bgr, (new_w, new_h), interpolation=cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR)

    x0 = (card_w - new_w) // 2
    y0 = (card_h - new_h) // 2
    bg[y0 : y0 + new_h, x0 : x0 + new_w] = resized
    return bg


def list_reaction_files() -> list[Path]:
    """Return sorted list of all reaction image/GIF files in reactions/."""
    files: list[Path] = []
    for folder in get_reactions_dirs():
        if folder.is_dir():
            for p in sorted(folder.rglob("*")):
                if p.is_file() and p.suffix.lower() in REACTION_EXTS:
                    files.append(p)
            if files:
                break
    return files


def _load_reaction_frames(
    card_w: int,
    card_h: int,
    reaction_file: Path | None = None,
    max_frames: int = 36,
) -> list[np.ndarray]:
    """Load a specific or random reaction GIF, WebP, or image as BGR frames sized to (card_w, card_h)."""
    if reaction_file is not None and reaction_file.is_file():
        chosen = reaction_file
    else:
        files = list_reaction_files()
        if not files:
            return []
        chosen = random.choice(files)

    frames: list[np.ndarray] = []
    try:
        with Image.open(chosen) as img:
            if getattr(img, "is_animated", False):
                for frame in ImageSequence.Iterator(img):
                    rgb = np.array(frame.convert("RGB"))
                    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                    frames.append(_fit_reaction_to_card(bgr, card_w, card_h))
                    if len(frames) >= max_frames:
                        break
            else:
                rgb = np.array(img.convert("RGB"))
                bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                frames.append(_fit_reaction_to_card(bgr, card_w, card_h))
    except Exception:
        return []

    return frames


def _composite_card(
    live_frame: np.ndarray,
    card: np.ndarray,
    progress: float,
    slide_t: float = 1.0,
) -> np.ndarray:
    """Overlay the 4:3 edit card onto the right side of the live webcam frame."""
    out = live_frame.copy()
    fh, fw = out.shape[:2]
    ch, cw = card.shape[:2]

    margin_x = max(16, int(fw * 0.03))
    target_x = max(margin_x, fw - cw - margin_x)
    slide_offset = int(round((1.0 - max(0.0, min(1.0, slide_t))) * (cw + margin_x * 2)))
    x1 = target_x + slide_offset
    y1 = max(12, int(fh * 0.08))

    if x1 >= fw or y1 >= fh:
        return out

    vis_w = min(cw, fw - x1)
    vis_h = min(ch, fh - y1)
    if vis_w <= 4 or vis_h <= 4:
        return out

    # Subtle drop shadow
    shadow_pad = max(6, int(cw * 0.025))
    sx1 = max(0, x1 + shadow_pad)
    sy1 = max(0, y1 + shadow_pad)
    sx2 = min(fw, x1 + vis_w + shadow_pad)
    sy2 = min(fh, y1 + vis_h + shadow_pad)
    if sx2 > sx1 and sy2 > sy1:
        s_roi = out[sy1:sy2, sx1:sx2]
        cv2.addWeighted(np.zeros_like(s_roi), 0.45, s_roi, 0.55, 0.0, dst=s_roi)

    card_slice = card[:vis_h, :vis_w].copy()

    # Thin bottom progress bar
    bar_h = max(3, ch // 110)
    bar_y1 = max(0, vis_h - bar_h - 4)
    bar_y2 = min(vis_h, bar_y1 + bar_h)
    cv2.rectangle(card_slice, (6, bar_y1), (max(6, vis_w - 6), bar_y2), (60, 60, 60), -1)
    fill_x = 6 + int(round(max(0.0, min(1.0, progress)) * max(0, vis_w - 12)))
    cv2.rectangle(card_slice, (6, bar_y1), (fill_x, bar_y2), (255, 255, 255), -1)

    out[y1 : y1 + vis_h, x1 : x1 + vis_w] = card_slice
    cv2.rectangle(out, (x1, y1), (x1 + vis_w - 1, y1 + vis_h - 1), (240, 240, 235), 2)
    return out


class HypeEditEngine:
    """Maintains a rolling webcam buffer and overlays a face-tracked 4:3 edit card + reaction clip."""

    def __init__(self, fps: int = 30, buffer_seconds: float = 3.0) -> None:
        self.fps = max(10, fps)
        self._max_frames = max(30, int(round(self.fps * buffer_seconds)))
        self._lock = threading.Lock()
        self._ring: collections.deque[np.ndarray] = collections.deque(maxlen=self._max_frames)
        self._playback: collections.deque[tuple[np.ndarray, float, float]] = collections.deque()

        self._detector = None
        self._det_size = (320, 240)
        self._model_path = get_bundled_yunet_model()

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return len(self._playback) > 0

    def clear(self) -> None:
        with self._lock:
            self._ring.clear()
            self._playback.clear()

    def process(self, live_frame: np.ndarray) -> np.ndarray:
        """Keep live_frame running while compositing the 4:3 hype edit card on top when triggered."""
        with self._lock:
            self._ring.append(live_frame.copy())
            if not self._playback:
                return live_frame
            card, progress, slide_t = self._playback.popleft()

        return _composite_card(live_frame, card, progress=progress, slide_t=slide_t)

    def get_buffer_snapshot(self) -> list[np.ndarray]:
        """Return a shallow snapshot list of recent buffered frames for the AI Director."""
        with self._lock:
            return list(self._ring)

    def trigger(
        self,
        caption: str | None = None,
        clip_seconds: float = 1.5,
        reaction_file: Path | None = None,
    ) -> bool:
        """Build and queue a face-tracked 4:3 hype edit + reaction clip from the rolling buffer."""
        with self._lock:
            if self._playback:
                return False
            frames = list(self._ring)

        if len(frames) < 12:
            return False

        chosen_caption = (caption or "").strip() or random.choice(DEFAULT_HYPE_CAPTIONS)
        clamped_seconds = max(0.7, min(2.6, float(clip_seconds)))
        sequence = self._build_edit_sequence(
            frames,
            chosen_caption,
            clip_seconds=clamped_seconds,
            reaction_file=reaction_file,
        )

        with self._lock:
            self._playback = collections.deque(sequence)
        self._play_optional_sound()
        return True

    def _detect_face_center(self, frame: np.ndarray) -> tuple[float, float] | None:
        """Detect primary face center (cx, cy) in pixel coordinates using YuNet."""
        if self._detector is None:
            if not self._model_path.is_file():
                return None
            self._detector = cv2.FaceDetectorYN.create(
                model=str(self._model_path),
                config="",
                input_size=self._det_size,
                score_threshold=0.70,
                nms_threshold=0.3,
                top_k=5,
            )

        fh, fw = frame.shape[:2]
        scale = 1.0
        if fw > 480:
            scale = 480.0 / float(fw)
            dw = 480
            dh = max(1, int(round(fh * scale)))
            small = cv2.resize(frame, (dw, dh), interpolation=cv2.INTER_LINEAR)
        else:
            dw, dh = fw, fh
            small = frame

        if (dw, dh) != self._det_size:
            self._detector.setInputSize((dw, dh))
            self._det_size = (dw, dh)

        _, faces = self._detector.detect(small)
        if faces is None or len(faces) == 0:
            return None

        best = max(faces, key=lambda r: float(r[2]) * float(r[3]))
        inv = 1.0 / scale
        cx = (float(best[0]) + float(best[2]) * 0.5) * inv
        cy = (float(best[1]) + float(best[3]) * 0.45) * inv
        return cx, cy

    def _track_clip_faces(self, clip: list[np.ndarray]) -> list[tuple[float, float] | None]:
        """Compute smoothly-tracked face centers across the clip so you stay framed in every shot."""
        centers: list[tuple[float, float] | None] = []
        smoothed: tuple[float, float] | None = None
        alpha = 0.35

        # Sample every 3rd frame for fast build time, interpolating smoothly in between.
        for idx, frame in enumerate(clip):
            if idx % 3 == 0 or idx == len(clip) - 1:
                detected = self._detect_face_center(frame)
                if detected is not None:
                    if smoothed is None:
                        smoothed = detected
                    else:
                        smoothed = (
                            smoothed[0] + alpha * (detected[0] - smoothed[0]),
                            smoothed[1] + alpha * (detected[1] - smoothed[1]),
                        )
            centers.append(smoothed)

        # Backfill leading None entries with the first detected face position if one was found later.
        first_valid = next((c for c in centers if c is not None), None)
        if first_valid is not None:
            centers = [first_valid if c is None else c for c in centers]
        return centers

    def _build_edit_sequence(
        self,
        frames: list[np.ndarray],
        caption: str,
        clip_seconds: float = 1.5,
        reaction_file: Path | None = None,
    ) -> list[tuple[np.ndarray, float, float]]:
        """Build 4:3 card: face-tracked slow-mo -> flash -> phonk freeze -> reaction GIF/meme cut."""
        fh, fw = frames[-1].shape[:2]

        # 4:3 overlay card (~42% of frame width, exact 4:3 aspect ratio)
        card_w = max(160, int(round(fw * 0.42)))
        card_h = max(120, int(round(card_w * (3.0 / 4.0))))
        if card_h > int(fh * 0.65):
            card_h = max(120, int(fh * 0.65))
            card_w = int(round(card_h * (4.0 / 3.0)))
        card_w -= card_w % 2
        card_h -= card_h % 2

        peak_offset = min(len(frames) - 1, max(3, int(self.fps * 0.30)))
        peak_idx = len(frames) - 1 - peak_offset
        start_idx = max(0, peak_idx - int(self.fps * clip_seconds))
        clip = frames[start_idx : peak_idx + 1] or frames[-1:]

        # Face-track across the clip so you're always centered inside the 4:3 crop!
        face_centers = self._track_clip_faces(clip)
        cards = [
            _crop_face_centered(f, card_w, card_h, face_center=c, face_zoom=1.22)
            for f, c in zip(clip, face_centers)
        ]

        raw_cards: list[np.ndarray] = []

        # Phase 1: Face-tracked speed-ramped replay into slow-mo scaled to clip_seconds
        ramp_steps = max(14, int(self.fps * min(1.3, clip_seconds * 0.62)))
        n = len(cards)
        for i in range(ramp_steps):
            t = i / max(1.0, float(ramp_steps - 1))
            eased = 1.0 - (1.0 - t) ** 2.4
            src_i = min(n - 1, int(round(eased * (n - 1))))
            zoom = 1.0 + 0.14 * t
            raw_cards.append(_apply_zoom(cards[src_i], zoom))

        peak_card = cards[-1]

        # Phase 2: White impact flash (2 frames)
        white = np.full((card_h, card_w, 3), 255, dtype=np.uint8)
        raw_cards.append(white)
        raw_cards.append(cv2.addWeighted(white, 0.55, peak_card, 0.45, 0.0))

        # Phase 3: Phonk freeze-frame of you (~0.95s)
        styled = _apply_phonk_grade(peak_card, chroma_shift=max(3, card_w // 95))
        styled = _draw_card_caption(styled, caption)
        freeze_steps = max(18, int(self.fps * 0.95))

        for i in range(freeze_steps):
            t = i / max(1.0, float(freeze_steps - 1))
            amp = int(round(max(0.0, (1.0 - t * 2.2)) * (card_w * 0.022)))
            dx = random.randint(-amp, amp) if amp > 0 else 0
            dy = random.randint(-amp, amp) if amp > 0 else 0
            zoom = 1.15 - 0.04 * t
            raw_cards.append(_apply_zoom(styled, zoom, dx=dx, dy=dy))

        # Phase 4: Cut to the chosen (or random) reaction GIF / meme from reactions/ (~1.0s)
        reaction_frames = _load_reaction_frames(card_w, card_h, reaction_file=reaction_file)
        if reaction_frames:
            raw_cards.append(white)  # punchy 1-frame cut flash
            react_steps = max(20, int(self.fps * 1.0))
            rn = len(reaction_frames)
            for i in range(react_steps):
                t = i / max(1.0, float(react_steps - 1))
                rf = reaction_frames[i % rn]
                amp = int(round(max(0.0, (1.0 - t * 3.5)) * (card_w * 0.012)))
                dx = random.randint(-amp, amp) if amp > 0 else 0
                dy = random.randint(-amp, amp) if amp > 0 else 0
                raw_cards.append(_apply_zoom(rf, 1.0, dx=dx, dy=dy))

        # Smooth slide-in / slide-out + progress bar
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
