"""System tray icon and app icon generator for Abridge."""

from __future__ import annotations

import threading
from typing import Callable

from PIL import Image, ImageDraw

from abridge.paths import get_bundled_logo

try:
    import pystray
except ImportError:  # pragma: no cover
    pystray = None  # type: ignore[assignment]


def create_app_icon_image(size: int = 64) -> Image.Image:
    """Load the custom Abridge logo image (square-cropped and resized), with vector fallback."""
    logo_path = get_bundled_logo()
    if logo_path.is_file():
        try:
            img = Image.open(logo_path).convert("RGBA")
            w, h = img.size
            side = min(w, h)
            img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
            return img.resize((size, size), Image.Resampling.LANCZOS)
        except Exception:
            pass

    img = Image.new("RGBA", (size, size), (20, 20, 19, 255))  # #141413
    draw = ImageDraw.Draw(img)

    # Outer subtle border (#fbfaf7)
    pad = max(2, size // 16)
    draw.rectangle(
        [pad, pad, size - pad - 1, size - pad - 1],
        outline=(251, 250, 247, 255),
        width=max(2, size // 24),
    )

    # Crisp geometric 'A' / camera lens accent in center
    cx = size // 2
    cy = size // 2
    r_outer = int(size * 0.27)
    r_inner = int(size * 0.12)
    draw.ellipse(
        [cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer],
        outline=(251, 250, 247, 255),
        width=max(2, size // 18),
    )
    draw.ellipse(
        [cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner],
        fill=(59, 130, 246, 255),  # #3b82f6 active lens dot
    )
    return img


class SystemTrayController:
    """Manages a Windows/Linux system tray icon for minimize-to-tray behavior."""

    def __init__(
        self,
        on_show: Callable[[], None],
        on_settings: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        self._on_show = on_show
        self._on_settings = on_settings
        self._on_quit = on_quit
        self._icon = None
        self._thread: threading.Thread | None = None

    @property
    def is_available(self) -> bool:
        return pystray is not None

    def start(self) -> bool:
        if pystray is None:
            return False
        if self._icon is not None:
            return True

        menu = pystray.Menu(
            pystray.MenuItem("Show Abridge", lambda _icon, _item: self._on_show(), default=True),
            pystray.MenuItem("Settings", lambda _icon, _item: self._on_settings()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Abridge", lambda _icon, _item: self._on_quit()),
        )
        self._icon = pystray.Icon(
            "Abridge",
            create_app_icon_image(64),
            "Abridge Webcam",
            menu,
        )
        self._thread = threading.Thread(target=self._icon.run, name="abridge-tray", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
