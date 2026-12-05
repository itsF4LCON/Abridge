"""AI Hype Director: watches webcam clips via Gemini Flash or local Ollama and triggers hype edits."""

from __future__ import annotations

import base64
import collections
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from abridge.hype_edit import list_reaction_files
from abridge.paths import get_reactions_dirs

GEMINI_MODELS = (
    "gemini-3.1-flash-lite",
    "gemini-3-flash-preview",
    "gemini-flash-latest",
)
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_OLLAMA_MODEL = "qwen2.5vl:3b"


@dataclass(frozen=True)
class DirectorDecision:
    trigger: bool
    caption: str = ""
    clip_seconds: float = 1.5
    reaction_file: Path | None = None


def _humanize_reaction_label(path: Path) -> str:
    """Turn a reaction filename into a short descriptive label for the AI prompt."""
    stem = path.stem
    # Strip leading index + numeric Pinterest ID + 'Pinpagina' prefix
    cleaned = re.sub(r"^\d+_\d+_Pinpagina_?", "", stem, flags=re.IGNORECASE)
    cleaned = cleaned.replace("_", " ").strip()
    if not cleaned or cleaned.lower() == "zonder titel":
        return f"reaction meme #{stem.split('_')[0]}"
    return cleaned[:60]


def _load_catalog_labels() -> dict[str, str]:
    """Load optional AI-generated descriptions from reactions/catalog.json."""
    for folder in get_reactions_dirs():
        cat_path = folder / "catalog.json"
        if cat_path.is_file():
            try:
                raw = json.loads(cat_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return {str(k): str(v) for k, v in raw.items()}
            except (OSError, json.JSONDecodeError):
                pass
    return {}


def build_reaction_catalog(files: list[Path], catalog_labels: dict[str, str] | None = None) -> str:
    """Build a compact numbered catalog of available reaction memes for the AI prompt."""
    if not files:
        return "(no reaction memes available)"
    labels = _load_catalog_labels() if catalog_labels is None else catalog_labels
    lines = []
    for idx, p in enumerate(files, start=1):
        desc = labels.get(p.name) or _humanize_reaction_label(p)
        lines.append(f"{idx}: {desc}")
    return "\n".join(lines)


def _encode_frame_b64(frame: np.ndarray, max_width: int = 384) -> str:
    """Downscale BGR frame and JPEG-encode to base64 for fast, cheap VLM inference."""
    h, w = frame.shape[:2]
    if w > max_width:
        scale = max_width / float(w)
        frame = cv2.resize(frame, (max_width, max(1, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
    if not ok:
        return ""
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _compute_motion_score(frames: list[np.ndarray]) -> float:
    """Mean grayscale difference between sampled frames (0 = frozen, >6 = noticeable action)."""
    if len(frames) < 2:
        return 0.0
    small = [cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (120, 68)) for f in frames]
    diffs = [float(np.mean(cv2.absdiff(small[i], small[i + 1]))) for i in range(len(small) - 1)]
    return max(diffs) if diffs else 0.0


def parse_director_decision(raw_text: str, reaction_files: list[Path]) -> DirectorDecision:
    """Parse strict or fenced JSON from Gemini/Ollama into a validated DirectorDecision."""
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)

    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not match:
        return DirectorDecision(trigger=False)

    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return DirectorDecision(trigger=False)

    trigger = bool(data.get("trigger", False))
    caption = str(data.get("caption", "")).strip()[:64]
    try:
        clip_seconds = max(0.8, min(2.5, float(data.get("clip_seconds", 1.5))))
    except (TypeError, ValueError):
        clip_seconds = 1.5

    reaction_file: Path | None = None
    try:
        rid = int(data.get("reaction_id", 0))
        if 1 <= rid <= len(reaction_files):
            reaction_file = reaction_files[rid - 1]
    except (TypeError, ValueError):
        reaction_file = None

    return DirectorDecision(
        trigger=trigger,
        caption=caption,
        clip_seconds=clip_seconds,
        reaction_file=reaction_file,
    )


def _build_prompt(catalog_text: str, recent_ids: list[int] | None = None) -> str:
    avoid_line = ""
    if recent_ids:
        avoid_line = f"Avoid repeating these recently used reaction_ids so edits stay fresh: {recent_ids}.\n"
    return (
        "You are a picky, hilarious TikTok hype-man AI director watching a streamer's webcam.\n"
        "You are given 3 chronological frames from the last 2.5 seconds.\n"
        "Be VERY selective: set trigger=false for normal sitting, talking, typing, slight head turns, "
        "fidgeting, scratching, or ordinary small movements (about 85% of checks should be trigger=false).\n"
        "ONLY set trigger=true when something genuinely bold, dramatic, funny, or clip-worthy happens "
        "(e.g. flipping/catching an object like a pen, dramatic jawline flex/side-profile pose, "
        "big shocked/hype reaction, throwing hands up, flexing, dramatic lean-in/stare, putting on sunglasses, "
        "or an unexpectedly funny gesture).\n"
        "When trigger=true, write a short punchy unhinged hype caption "
        "(2-6 words, e.g. 'HE FLIPPED A PEN!!!???!!', 'JAWLINE CHECK?!', 'NO WAY HE JUST DID THAT'), "
        "pick clip_seconds (1.0 to 2.4), and pick the best matching reaction_id from this meme list:\n"
        f"{avoid_line}"
        f"{catalog_text}\n\n"
        'Respond ONLY with JSON: {"trigger": true/false, "caption": "...", "clip_seconds": 1.5, "reaction_id": 1}'
    )


def _query_gemini(frames_b64: list[str], prompt: str, api_key: str) -> str:
    parts: list[dict] = [{"text": prompt}]
    for b64 in frames_b64:
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})

    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.9,
            "responseMimeType": "application/json",
        },
    }
    encoded_body = json.dumps(body).encode("utf-8")

    last_err: Exception | None = None
    for model in GEMINI_MODELS:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        req = urllib.request.Request(
            url,
            data=encoded_body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=12.0) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            candidates = payload.get("candidates") or []
            if not candidates:
                return ""
            content_parts = candidates[0].get("content", {}).get("parts") or []
            return "".join(str(p.get("text", "")) for p in content_parts)
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code == 404:
                continue
            raise
    if last_err is not None:
        raise last_err
    return ""


def _query_ollama(frames_b64: list[str], prompt: str, model: str) -> str:
    body = {
        "model": model or DEFAULT_OLLAMA_MODEL,
        "stream": False,
        "format": "json",
        "messages": [
            {
                "role": "user",
                "content": prompt,
                "images": frames_b64,
            }
        ],
    }
    req = urllib.request.Request(
        DEFAULT_OLLAMA_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20.0) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return str(payload.get("message", {}).get("content", ""))


class AIHypeDirector:
    """Background worker that periodically reviews webcam motion and triggers AI-directed Hype Edits."""

    def __init__(
        self,
        get_buffer: Callable[[], list[np.ndarray]],
        is_edit_playing: Callable[[], bool],
        on_trigger: Callable[[str, float, Path | None], bool],
        poll_interval: float = 6.0,
        cooldown_seconds: float = 30.0,
        motion_threshold: float = 10.0,
    ) -> None:
        self._get_buffer = get_buffer
        self._is_edit_playing = is_edit_playing
        self._on_trigger = on_trigger
        self.poll_interval = max(2.0, poll_interval)
        self.cooldown_seconds = max(5.0, cooldown_seconds)
        self.motion_threshold = motion_threshold

        self._lock = threading.Lock()
        self.enabled: bool = False
        self.backend: str = "gemini"  # "gemini" or "ollama"
        self.api_key: str = os.environ.get("GEMINI_API_KEY", "").strip()
        self.ollama_model: str = DEFAULT_OLLAMA_MODEL
        self.last_status: str = "AI off"

        self._last_trigger_time: float = 0.0
        self._recent_reaction_ids: collections.deque[int] = collections.deque(maxlen=12)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def configure(
        self,
        enabled: bool,
        backend: str,
        api_key: str,
        ollama_model: str,
    ) -> None:
        with self._lock:
            self.enabled = bool(enabled)
            self.backend = backend if backend in ("gemini", "ollama") else "gemini"
            self.api_key = api_key.strip() or os.environ.get("GEMINI_API_KEY", "").strip()
            self.ollama_model = ollama_model.strip() or DEFAULT_OLLAMA_MODEL
            if not self.enabled:
                self.last_status = "AI off"
            elif self.backend == "gemini" and not self.api_key:
                self.last_status = "Paste Gemini API key"
            else:
                self.last_status = f"Watching ({self.backend})..."

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="abridge-ai-director", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def _run(self) -> None:
        while not self._stop_event.is_set():
            self._stop_event.wait(self.poll_interval)
            if self._stop_event.is_set():
                break

            with self._lock:
                enabled = self.enabled
                backend = self.backend
                api_key = self.api_key
                ollama_model = self.ollama_model

            if not enabled or self._is_edit_playing():
                continue

            now = time.monotonic()
            if now - self._last_trigger_time < self.cooldown_seconds:
                continue

            if backend == "gemini" and not api_key:
                with self._lock:
                    self.last_status = "Paste Gemini API key"
                continue

            buf = self._get_buffer()
            if len(buf) < 20:
                continue

            # Sample 3 chronological frames from the recent ~2.5s window
            n = len(buf)
            sampled = [buf[max(0, n - 60)], buf[max(0, n - 30)], buf[n - 1]]

            # Motion gate: skip AI call if the streamer is sitting still
            if _compute_motion_score(sampled) < self.motion_threshold:
                continue

            frames_b64 = [_encode_frame_b64(f) for f in sampled]
            if not all(frames_b64):
                continue

            reaction_files = list_reaction_files()
            prompt = _build_prompt(
                build_reaction_catalog(reaction_files),
                recent_ids=list(self._recent_reaction_ids),
            )

            try:
                if backend == "gemini":
                    raw = _query_gemini(frames_b64, prompt, api_key)
                else:
                    raw = _query_ollama(frames_b64, prompt, ollama_model)
                decision = parse_director_decision(raw, reaction_files)
            except urllib.error.URLError as exc:
                with self._lock:
                    self.last_status = f"{backend} unreachable: {exc.reason}"
                continue
            except Exception as exc:
                with self._lock:
                    self.last_status = f"AI error: {str(exc)[:45]}"
                continue

            if decision.trigger and decision.caption:
                chosen_file = decision.reaction_file
                if reaction_files:
                    chosen_idx = (
                        reaction_files.index(chosen_file) + 1
                        if chosen_file in reaction_files
                        else None
                    )
                    if chosen_idx is None or (
                        chosen_idx in self._recent_reaction_ids
                        and len(reaction_files) > len(self._recent_reaction_ids)
                    ):
                        fresh = [
                            i for i in range(1, len(reaction_files) + 1)
                            if i not in self._recent_reaction_ids
                        ]
                        chosen_idx = random.choice(fresh)
                        chosen_file = reaction_files[chosen_idx - 1]
                    self._recent_reaction_ids.append(chosen_idx)

                triggered = self._on_trigger(
                    decision.caption,
                    decision.clip_seconds,
                    chosen_file,
                )
                if triggered:
                    self._last_trigger_time = time.monotonic()
                    with self._lock:
                        self.last_status = f'Clipped: "{decision.caption}"'
            else:
                with self._lock:
                    self.last_status = f"Watching ({backend})..."
