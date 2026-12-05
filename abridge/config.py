"""Configuration management for Abridge."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from abridge.paths import get_config_path

DEFAULT_CONFIG_PATH = get_config_path()

ASPECT_RATIOS: dict[str, tuple[int, int]] = {
    "16:9": (16, 9),
    "4:3": (4, 3),
    "1:1": (1, 1),
    "9:16": (9, 16),
}


@dataclass
class AbridgeConfig:
    """User-configurable settings for Abridge."""

    mode: str = "native"  # "native" (Android H.264 APK), "browser", or "url"
    host: str = "127.0.0.1"
    port: int = 9000
    width: int = 1280
    height: int = 720
    aspect_ratio: str = "16:9"
    fps: int = 30
    rotation: int = 0  # 0, 90, 180, or 270 degrees clockwise
    mirror: bool = False
    virtual_cam: bool = True
    show_preview: bool = True
    stream_url: str = ""
    mtag_enabled: bool = False
    mtag_name: str = "Steve"
    mtag_offset_y: int = 25
    hype_enabled: bool = True
    hype_caption: str = ""
    ai_director_enabled: bool = False
    ai_backend: str = "gemini"  # "gemini" or "ollama"
    ai_api_key: str = ""
    ai_ollama_model: str = "qwen2.5vl:3b"

    @property
    def aspect_tuple(self) -> tuple[int, int]:
        return ASPECT_RATIOS.get(self.aspect_ratio, (16, 9))

    @property
    def output_dimensions(self) -> tuple[int, int]:
        """Exact virtual webcam (width, height) matching aspect_ratio with zero black bars."""
        base = 1080 if (self.width >= 1920 or self.height >= 1080) else 720
        aw, ah = self.aspect_tuple
        if aw >= ah:
            out_h = base
            out_w = int(round(base * (aw / float(ah))))
        else:
            out_w = base
            out_h = int(round(base * (ah / float(aw))))
        # Ensure even pixel dimensions for all video/virtual-cam pipelines.
        out_w = max(2, out_w - (out_w % 2))
        out_h = max(2, out_h - (out_h % 2))
        return out_w, out_h

    @classmethod
    def load(cls, path: Path | str = DEFAULT_CONFIG_PATH) -> AbridgeConfig:
        config_path = Path(path)
        if not config_path.exists():
            cfg = cls()
            cfg.save(config_path)
            return cfg

        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()

        defaults = asdict(cls())
        merged = {k: raw.get(k, v) for k, v in defaults.items()}

        mode = str(merged["mode"]).strip().lower()
        merged["mode"] = mode if mode in ("native", "browser", "url") else "native"
        merged["host"] = str(merged["host"]).strip() or "127.0.0.1"
        merged["port"] = max(1024, min(65535, int(merged["port"])))
        merged["width"] = max(320, int(merged["width"]))
        merged["height"] = max(240, int(merged["height"]))
        ar = str(merged["aspect_ratio"]).strip()
        merged["aspect_ratio"] = ar if ar in ASPECT_RATIOS else "16:9"
        merged["fps"] = max(5, min(60, int(merged["fps"])))
        rot = int(merged["rotation"]) % 360
        merged["rotation"] = rot if rot in (0, 90, 180, 270) else 0
        merged["mirror"] = bool(merged["mirror"])
        merged["virtual_cam"] = bool(merged["virtual_cam"])
        merged["show_preview"] = bool(merged["show_preview"])
        merged["stream_url"] = str(merged["stream_url"]).strip()
        merged["mtag_enabled"] = bool(merged["mtag_enabled"])
        merged["mtag_name"] = str(merged["mtag_name"]).strip() or "Steve"
        merged["mtag_offset_y"] = int(merged["mtag_offset_y"])
        merged["hype_enabled"] = bool(merged["hype_enabled"])
        merged["hype_caption"] = str(merged["hype_caption"]).strip()
        merged["ai_director_enabled"] = bool(merged["ai_director_enabled"])
        backend = str(merged["ai_backend"]).strip().lower()
        merged["ai_backend"] = backend if backend in ("gemini", "ollama") else "gemini"
        merged["ai_api_key"] = str(merged["ai_api_key"]).strip()
        merged["ai_ollama_model"] = str(merged["ai_ollama_model"]).strip() or "qwen2.5vl:3b"
        return cls(**merged)

    def save(self, path: Path | str = DEFAULT_CONFIG_PATH) -> None:
        config_path = Path(path)
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(
            json.dumps(asdict(self), indent=2) + "\n",
            encoding="utf-8",
        )
