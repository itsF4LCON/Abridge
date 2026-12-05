"""Clean, minimal desktop app window for Abridge with locked aspect ratio and a Settings dialog."""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np
from PIL import Image, ImageTk

from abridge.config import ASPECT_RATIOS
from abridge.tray import SystemTrayController, create_app_icon_image

# Editorial paper-on-forest-dark palette
FOREST_DARK = "#111513"
PAPER = "#fbfaf7"
PAPER_SOFT = "#f4f2ec"
PAPER_BORDER = "#e2dfd7"
INK = "#141413"
INK_BODY = "#3f3e3b"
INK_MUTED = "#7a7872"
ACCENT_BLUE = "#3b82f6"
ACCENT_RUST = "#c2410c"

MONO_FONT = ("Consolas", 10)
MONO_BOLD = ("Consolas", 10, "bold")
MONO_BRAND = ("Consolas", 11, "bold")
MONO_SMALL = ("Consolas", 9)


@dataclass
class UiState:
    aspect_ratio: str
    rotation: int
    mirror: bool
    is_front_camera: bool
    is_1080p: bool
    torch_on: bool
    vcam_device: str = ""
    mtag_enabled: bool = False
    mtag_name: str = "Steve"
    mtag_offset_y: int = 25
    hype_enabled: bool = True
    hype_caption: str = ""
    ai_director_enabled: bool = False
    ai_backend: str = "gemini"
    ai_api_key: str = ""
    ai_ollama_model: str = "qwen2.5vl:3b"
    ai_status: str = "AI off"


class AbridgeDesktopWindow:
    """Minimal, aspect-ratio-locked desktop app with a dedicated Settings menu."""

    CHROME_W = 48
    CHROME_H = 104

    def __init__(
        self,
        initial_state: UiState,
        native_mode: bool,
        get_frame: Callable[[], tuple[np.ndarray | None, bool]],
        on_set_aspect: Callable[[str], None],
        on_set_rotation: Callable[[int], None],
        on_set_mirror: Callable[[bool], None],
        on_reconnect: Callable[[], str],
        on_install_driver: Callable[[], tuple[bool, str]] | None = None,
        on_set_mtag: Callable[[bool, str, int], None] | None = None,
        on_set_hype: Callable[[bool, str], None] | None = None,
        on_trigger_hype: Callable[[], bool] | None = None,
        on_set_ai: Callable[[bool, str, str, str], None] | None = None,
        get_ai_status: Callable[[], str] | None = None,
        on_set_camera: Callable[[bool], None] | None = None,
        on_set_1080p: Callable[[bool], None] | None = None,
        on_set_torch: Callable[[bool], None] | None = None,
    ) -> None:
        self._state = initial_state
        self._native_mode = native_mode
        self._get_frame = get_frame
        self._on_set_aspect = on_set_aspect
        self._on_set_rotation = on_set_rotation
        self._on_set_mirror = on_set_mirror
        self._on_reconnect = on_reconnect
        self._on_install_driver = on_install_driver
        self._on_set_mtag = on_set_mtag
        self._on_set_hype = on_set_hype
        self._on_trigger_hype = on_trigger_hype
        self._on_set_ai = on_set_ai
        self._get_ai_status = get_ai_status
        self._on_set_camera = on_set_camera
        self._on_set_1080p = on_set_1080p
        self._on_set_torch = on_set_torch

        aw, ah = ASPECT_RATIOS.get(initial_state.aspect_ratio, (16, 9))
        self._aspect = float(aw) / float(ah)

        self._photo: ImageTk.PhotoImage | None = None
        self._resizing_lock = False
        self._last_win_size = (0, 0)
        self._settings_win: tk.Toplevel | None = None
        self._hidden_to_tray = False

        self.root = tk.Tk()
        self.root.title("Abridge")
        self.root.configure(bg=FOREST_DARK)
        self._app_icon_photo = ImageTk.PhotoImage(create_app_icon_image(64))
        self.root.iconphoto(True, self._app_icon_photo)

        self._tray = SystemTrayController(
            on_show=lambda: self.root.after(0, self._restore_from_tray),
            on_settings=lambda: self.root.after(0, self._restore_and_open_settings),
            on_quit=lambda: self.root.after(0, self._quit_app),
        )
        self._tray_active = self._tray.start()

        self._apply_window_size_for_aspect(center=True)
        self._build_layout()
        self._bind_events()

    def _apply_window_size_for_aspect(self, center: bool = False) -> None:
        scr_w = self.root.winfo_screenwidth()
        scr_h = self.root.winfo_screenheight()

        min_vp_w = 420
        min_vp_h = int(round(min_vp_w / self._aspect))
        if min_vp_h > 480:
            min_vp_h = 480
            min_vp_w = int(round(min_vp_h * self._aspect))
        self.root.minsize(min_vp_w + self.CHROME_W, min_vp_h + self.CHROME_H)

        max_vp_w = min(1160, int(scr_w * 0.76))
        max_vp_h = min(760, int(scr_h * 0.80) - self.CHROME_H)

        vp_w = max_vp_w
        vp_h = int(round(vp_w / self._aspect))
        if vp_h > max_vp_h:
            vp_h = max(360, max_vp_h)
            vp_w = int(round(vp_h * self._aspect))

        win_w = vp_w + self.CHROME_W
        win_h = vp_h + self.CHROME_H

        self._resizing_lock = True
        self._last_win_size = (win_w, win_h)
        if center:
            pos_x = max(20, (scr_w - win_w) // 2)
            pos_y = max(20, (scr_h - win_h) // 2)
            self.root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        else:
            self.root.geometry(f"{win_w}x{win_h}")
        self.root.after(40, self._release_resize_lock)

    def _build_layout(self) -> None:
        outer = tk.Frame(self.root, bg=FOREST_DARK, padx=12, pady=12)
        outer.pack(fill="both", expand=True)

        sheet = tk.Frame(
            outer,
            bg=PAPER,
            highlightbackground=PAPER_BORDER,
            highlightthickness=1,
        )
        sheet.pack(fill="both", expand=True)

        # Clean, minimal top bar
        header = tk.Frame(sheet, bg=PAPER_SOFT, padx=14, pady=10)
        header.pack(fill="x")

        tk.Label(
            header,
            text=" ABRIDGE ",
            bg=INK,
            fg=PAPER,
            font=MONO_BRAND,
            padx=8,
            pady=4,
        ).pack(side="left")

        self._dot_canvas = tk.Canvas(
            header,
            width=12,
            height=12,
            bg=PAPER_SOFT,
            highlightthickness=0,
        )
        self._dot_canvas.pack(side="left", padx=(14, 6))
        self._dot_id = self._dot_canvas.create_oval(2, 2, 10, 10, fill=ACCENT_RUST, outline="")

        self._status_lbl = tk.Label(
            header,
            text="WAITING",
            bg=PAPER_SOFT,
            fg=INK_MUTED,
            font=MONO_BOLD,
        )
        self._status_lbl.pack(side="left")

        self._settings_btn = self._make_mono_btn(
            header,
            "SETTINGS",
            self._open_settings,
            active=False,
        )
        self._settings_btn.pack(side="right")

        tk.Frame(sheet, bg=PAPER_BORDER, height=1).pack(fill="x")

        # Full-bleed locked-aspect camera viewport
        vp_wrap = tk.Frame(sheet, bg=PAPER, padx=12, pady=12)
        vp_wrap.pack(fill="both", expand=True)

        self._canvas = tk.Canvas(
            vp_wrap,
            bg=FOREST_DARK,
            highlightbackground=PAPER_BORDER,
            highlightthickness=1,
        )
        self._canvas.pack(fill="both", expand=True)
        self._img_item = self._canvas.create_image(0, 0, anchor="center")

        self._wait_title = self._canvas.create_text(
            0,
            0,
            text="WAITING FOR CAMERA",
            fill=PAPER,
            font=("Consolas", 15, "bold"),
            anchor="center",
        )
        self._wait_sub = self._canvas.create_text(
            0,
            0,
            text="Connect your Android phone over USB and open Abridge Cam",
            fill="#9e9b93",
            font=("Consolas", 10),
            anchor="center",
        )

    @staticmethod
    def _make_mono_btn(
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        active: bool = False,
        padx: int = 12,
        pady: int = 5,
    ) -> tk.Button:
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            font=MONO_BOLD,
            relief="flat",
            bd=0,
            padx=padx,
            pady=pady,
            cursor="hand2",
            highlightthickness=1,
            highlightbackground=INK,
            highlightcolor=INK,
        )
        AbridgeDesktopWindow._style_btn(btn, active=active)
        return btn

    @staticmethod
    def _style_btn(btn: tk.Button, active: bool) -> None:
        if active:
            btn.configure(bg=INK, fg=PAPER, activebackground=INK_BODY, activeforeground=PAPER)
        else:
            btn.configure(bg=PAPER, fg=INK, activebackground=PAPER_SOFT, activeforeground=INK)

    def _bind_events(self) -> None:
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_requested)
        self.root.bind("<Configure>", self._on_configure)
        self.root.bind("<KeyPress-s>", lambda _e: self._open_settings())
        self.root.bind("<KeyPress-S>", lambda _e: self._open_settings())
        self.root.bind("<KeyPress-q>", lambda _e: self._quit_app())
        self.root.bind("<KeyPress-Q>", lambda _e: self._quit_app())
        self.root.bind("<Escape>", lambda _e: self._on_close_requested())

    def _on_close_requested(self) -> None:
        """Minimize to system tray when closed, keeping the virtual webcam running."""
        if self._tray_active:
            if self._settings_win is not None and self._settings_win.winfo_exists():
                self._settings_win.destroy()
            self._hidden_to_tray = True
            self.root.withdraw()
        else:
            self._quit_app()

    def _restore_from_tray(self) -> None:
        self._hidden_to_tray = False
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _restore_and_open_settings(self) -> None:
        self._restore_from_tray()
        self._open_settings()

    def _quit_app(self) -> None:
        self._tray.stop()
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _on_configure(self, event: tk.Event) -> None:
        """Enforce the selected locked aspect ratio when dragging window edges/corners."""
        if event.widget is not self.root or self._resizing_lock:
            return

        w, h = event.width, event.height
        prev_w, prev_h = self._last_win_size
        if w == prev_w and h == prev_h:
            return

        dw = abs(w - prev_w)
        dh = abs(h - prev_h)

        if dw >= dh:
            vp_w = max(240, w - self.CHROME_W)
            target_h = int(round(vp_w / self._aspect)) + self.CHROME_H
            target_w = w
        else:
            vp_h = max(180, h - self.CHROME_H)
            target_w = int(round(vp_h * self._aspect)) + self.CHROME_W
            target_h = h

        if abs(target_w - w) > 2 or abs(target_h - h) > 2:
            self._resizing_lock = True
            self._last_win_size = (target_w, target_h)
            self.root.geometry(f"{target_w}x{target_h}")
            self.root.after(20, self._release_resize_lock)
        else:
            self._last_win_size = (w, h)

    def _release_resize_lock(self) -> None:
        self._resizing_lock = False

    def _open_settings(self) -> None:
        if self._settings_win is not None and self._settings_win.winfo_exists():
            self._settings_win.lift()
            self._settings_win.focus_force()
            return

        win = tk.Toplevel(self.root)
        win.title("Abridge — Settings")
        win.configure(bg=FOREST_DARK)
        win.resizable(False, False)
        win.transient(self.root)
        self._settings_win = win

        outer = tk.Frame(win, bg=FOREST_DARK, padx=12, pady=12)
        outer.pack(fill="both", expand=True)

        sheet = tk.Frame(
            outer,
            bg=PAPER,
            highlightbackground=PAPER_BORDER,
            highlightthickness=1,
        )
        sheet.pack(fill="both", expand=True)

        header = tk.Frame(sheet, bg=PAPER_SOFT, padx=16, pady=10)
        header.pack(fill="x")
        tk.Label(
            header,
            text="SETTINGS",
            bg=PAPER_SOFT,
            fg=INK,
            font=MONO_BRAND,
        ).pack(side="left")

        tk.Frame(sheet, bg=PAPER_BORDER, height=1).pack(fill="x")

        body = tk.Frame(sheet, bg=PAPER, padx=18, pady=16)
        body.pack(fill="both", expand=True)

        def section_label(text: str) -> None:
            tk.Label(
                body,
                text=text,
                bg=PAPER,
                fg=INK_MUTED,
                font=MONO_SMALL,
                anchor="w",
            ).pack(fill="x", pady=(10, 4))

        # Aspect Ratio
        section_label("ASPECT RATIO")
        ar_row = tk.Frame(body, bg=PAPER)
        ar_row.pack(fill="x")
        ar_buttons: dict[str, tk.Button] = {}

        def select_aspect(ratio: str) -> None:
            self._state.aspect_ratio = ratio
            aw, ah = ASPECT_RATIOS[ratio]
            self._aspect = float(aw) / float(ah)
            self._on_set_aspect(ratio)
            self._apply_window_size_for_aspect(center=False)
            for k, b in ar_buttons.items():
                self._style_btn(b, active=(k == ratio))

        for ratio in ("16:9", "4:3", "1:1", "9:16"):
            b = self._make_mono_btn(
                ar_row,
                ratio,
                lambda r=ratio: select_aspect(r),
                active=(self._state.aspect_ratio == ratio),
                padx=14,
                pady=6,
            )
            b.pack(side="left", padx=(0, 8))
            ar_buttons[ratio] = b

        # Rotation
        section_label("ROTATION")
        rot_row = tk.Frame(body, bg=PAPER)
        rot_row.pack(fill="x")
        rot_buttons: dict[int, tk.Button] = {}

        def select_rot(deg: int) -> None:
            self._state.rotation = deg
            self._on_set_rotation(deg)
            for k, b in rot_buttons.items():
                self._style_btn(b, active=(k == deg))

        for deg in (0, 90, 180, 270):
            b = self._make_mono_btn(
                rot_row,
                f"{deg}°",
                lambda d=deg: select_rot(d),
                active=(self._state.rotation == deg),
                padx=14,
                pady=6,
            )
            b.pack(side="left", padx=(0, 8))
            rot_buttons[deg] = b

        # Native Phone Camera Controls
        if self._native_mode:
            section_label("PHONE CAMERA")
            cam_row = tk.Frame(body, bg=PAPER)
            cam_row.pack(fill="x")
            cam_buttons: dict[bool, tk.Button] = {}

            def select_cam(front: bool) -> None:
                self._state.is_front_camera = front
                if self._on_set_camera:
                    self._on_set_camera(front)
                for k, b in cam_buttons.items():
                    self._style_btn(b, active=(k == front))

            for front, label in ((False, "REAR"), (True, "FRONT")):
                b = self._make_mono_btn(
                    cam_row,
                    label,
                    lambda f=front: select_cam(f),
                    active=(self._state.is_front_camera == front),
                    padx=16,
                    pady=6,
                )
                b.pack(side="left", padx=(0, 8))
                cam_buttons[front] = b

            section_label("RESOLUTION")
            res_row = tk.Frame(body, bg=PAPER)
            res_row.pack(fill="x")
            res_buttons: dict[bool, tk.Button] = {}

            def select_res(full_hd: bool) -> None:
                self._state.is_1080p = full_hd
                if self._on_set_1080p:
                    self._on_set_1080p(full_hd)
                for k, b in res_buttons.items():
                    self._style_btn(b, active=(k == full_hd))

            for full_hd, label in ((False, "720P"), (True, "1080P")):
                b = self._make_mono_btn(
                    res_row,
                    label,
                    lambda hd=full_hd: select_res(hd),
                    active=(self._state.is_1080p == full_hd),
                    padx=16,
                    pady=6,
                )
                b.pack(side="left", padx=(0, 8))
                res_buttons[full_hd] = b

        # Options row (Mirror, Torch)
        section_label("OPTIONS")
        opt_row = tk.Frame(body, bg=PAPER)
        opt_row.pack(fill="x")

        mirror_btn = self._make_mono_btn(
            opt_row,
            "MIRROR: ON" if self._state.mirror else "MIRROR: OFF",
            lambda: None,
            active=self._state.mirror,
            padx=14,
            pady=6,
        )

        def toggle_mirror() -> None:
            self._state.mirror = not self._state.mirror
            self._on_set_mirror(self._state.mirror)
            mirror_btn.configure(text="MIRROR: ON" if self._state.mirror else "MIRROR: OFF")
            self._style_btn(mirror_btn, active=self._state.mirror)

        mirror_btn.configure(command=toggle_mirror)
        mirror_btn.pack(side="left", padx=(0, 8))

        if self._native_mode:
            torch_btn = self._make_mono_btn(
                opt_row,
                "TORCH: ON" if self._state.torch_on else "TORCH: OFF",
                lambda: None,
                active=self._state.torch_on,
                padx=14,
                pady=6,
            )

            def toggle_torch() -> None:
                self._state.torch_on = not self._state.torch_on
                if self._on_set_torch:
                    self._on_set_torch(self._state.torch_on)
                torch_btn.configure(text="TORCH: ON" if self._state.torch_on else "TORCH: OFF")
                self._style_btn(torch_btn, active=self._state.torch_on)

            torch_btn.configure(command=toggle_torch)
            torch_btn.pack(side="left", padx=(0, 8))

        # Built-in Mtag Nametag Overlay
        if self._on_set_mtag is not None:
            section_label("NAMETAG (MTAG)")
            mtag_top = tk.Frame(body, bg=PAPER)
            mtag_top.pack(fill="x", pady=(0, 6))

            mtag_toggle_btn = self._make_mono_btn(
                mtag_top,
                "MTAG: ON" if self._state.mtag_enabled else "MTAG: OFF",
                lambda: None,
                active=self._state.mtag_enabled,
                padx=12,
                pady=5,
            )
            mtag_name_var = tk.StringVar(value=self._state.mtag_name)
            mtag_offset_var = tk.IntVar(value=self._state.mtag_offset_y)

            def push_mtag(*_args) -> None:
                name = mtag_name_var.get().strip() or self._state.mtag_name
                self._state.mtag_name = name
                self._state.mtag_offset_y = int(mtag_offset_var.get())
                if self._on_set_mtag is not None:
                    self._on_set_mtag(
                        self._state.mtag_enabled,
                        self._state.mtag_name,
                        self._state.mtag_offset_y,
                    )

            def toggle_mtag() -> None:
                self._state.mtag_enabled = not self._state.mtag_enabled
                mtag_toggle_btn.configure(
                    text="MTAG: ON" if self._state.mtag_enabled else "MTAG: OFF"
                )
                self._style_btn(mtag_toggle_btn, active=self._state.mtag_enabled)
                push_mtag()

            mtag_toggle_btn.configure(command=toggle_mtag)
            mtag_toggle_btn.pack(side="left", padx=(0, 8))

            mtag_entry = tk.Entry(
                mtag_top,
                textvariable=mtag_name_var,
                font=MONO_BOLD,
                bg=PAPER_SOFT,
                fg=INK,
                insertbackground=INK,
                relief="flat",
                highlightthickness=1,
                highlightbackground=INK,
                width=18,
            )
            mtag_entry.pack(side="left", fill="x", expand=True, ipady=4)

            mtag_height_row = tk.Frame(body, bg=PAPER)
            mtag_height_row.pack(fill="x")
            tk.Label(
                mtag_height_row,
                text="HEIGHT",
                bg=PAPER,
                fg=INK_MUTED,
                font=MONO_SMALL,
            ).pack(side="left", padx=(0, 8))
            tk.Scale(
                mtag_height_row,
                from_=-30,
                to=150,
                orient="horizontal",
                variable=mtag_offset_var,
                bg=PAPER,
                fg=INK,
                troughcolor=PAPER_SOFT,
                highlightthickness=0,
                font=MONO_SMALL,
                length=200,
            ).pack(side="left", fill="x", expand=True)

            mtag_name_var.trace_add("write", push_mtag)
            mtag_offset_var.trace_add("write", push_mtag)

        # Hype Edit (Live Replay + Phonk Freeze Frame via F8)
        if self._on_set_hype is not None:
            section_label("HYPE EDIT (GLOBAL HOTKEY: F8)")
            hype_row = tk.Frame(body, bg=PAPER)
            hype_row.pack(fill="x", pady=(0, 6))

            hype_btn = self._make_mono_btn(
                hype_row,
                "HYPE: ON" if self._state.hype_enabled else "HYPE: OFF",
                lambda: None,
                active=self._state.hype_enabled,
                padx=12,
                pady=5,
            )
            hype_cap_var = tk.StringVar(value=self._state.hype_caption)

            def push_hype(*_args) -> None:
                self._state.hype_caption = hype_cap_var.get().strip()
                if self._on_set_hype is not None:
                    self._on_set_hype(self._state.hype_enabled, self._state.hype_caption)

            def toggle_hype() -> None:
                self._state.hype_enabled = not self._state.hype_enabled
                hype_btn.configure(text="HYPE: ON" if self._state.hype_enabled else "HYPE: OFF")
                self._style_btn(hype_btn, active=self._state.hype_enabled)
                push_hype()

            hype_btn.configure(command=toggle_hype)
            hype_btn.pack(side="left", padx=(0, 8))

            tk.Entry(
                hype_row,
                textvariable=hype_cap_var,
                font=MONO_FONT,
                bg=PAPER_SOFT,
                fg=INK,
                insertbackground=INK,
                relief="flat",
                highlightthickness=1,
                highlightbackground=PAPER_BORDER,
                width=16,
            ).pack(side="left", fill="x", expand=True, ipady=4)

            if self._on_trigger_hype is not None:
                self._make_mono_btn(
                    hype_row,
                    "TEST [F8]",
                    lambda: self._on_trigger_hype() if self._on_trigger_hype else None,
                    padx=10,
                    pady=5,
                ).pack(side="left", padx=(8, 0))

            hype_cap_var.trace_add("write", push_hype)

        # AI Hype Director (Gemini Flash or Local Ollama)
        if self._on_set_ai is not None:
            section_label("AI HYPE DIRECTOR (AUTO-CLIP)")
            ai_row1 = tk.Frame(body, bg=PAPER)
            ai_row1.pack(fill="x", pady=(0, 6))

            ai_toggle_btn = self._make_mono_btn(
                ai_row1,
                "AI: ON" if self._state.ai_director_enabled else "AI: OFF",
                lambda: None,
                active=self._state.ai_director_enabled,
                padx=12,
                pady=5,
            )
            ai_toggle_btn.pack(side="left", padx=(0, 8))

            backend_btns: dict[str, tk.Button] = {}
            ai_cred_var = tk.StringVar(
                value=(
                    self._state.ai_api_key
                    if self._state.ai_backend == "gemini"
                    else self._state.ai_ollama_model
                )
            )
            ai_cred_label = tk.Label(
                body,
                text="GEMINI API KEY" if self._state.ai_backend == "gemini" else "OLLAMA MODEL",
                bg=PAPER,
                fg=INK_MUTED,
                font=MONO_SMALL,
                anchor="w",
            )
            ai_cred_entry = tk.Entry(
                body,
                textvariable=ai_cred_var,
                font=MONO_FONT,
                bg=PAPER_SOFT,
                fg=INK,
                insertbackground=INK,
                relief="flat",
                highlightthickness=1,
                highlightbackground=PAPER_BORDER,
                show="*" if self._state.ai_backend == "gemini" else "",
            )
            ai_status_lbl = tk.Label(
                body,
                text=(self._get_ai_status() if self._get_ai_status else self._state.ai_status),
                bg=PAPER,
                fg=INK_MUTED,
                font=MONO_SMALL,
                anchor="w",
            )

            def push_ai(*_args) -> None:
                val = ai_cred_var.get().strip()
                if self._state.ai_backend == "gemini":
                    self._state.ai_api_key = val
                else:
                    self._state.ai_ollama_model = val or "qwen2.5vl:3b"
                if self._on_set_ai is not None:
                    self._on_set_ai(
                        self._state.ai_director_enabled,
                        self._state.ai_backend,
                        self._state.ai_api_key,
                        self._state.ai_ollama_model,
                    )
                if self._get_ai_status is not None:
                    ai_status_lbl.configure(text=self._get_ai_status())

            def toggle_ai() -> None:
                self._state.ai_director_enabled = not self._state.ai_director_enabled
                ai_toggle_btn.configure(text="AI: ON" if self._state.ai_director_enabled else "AI: OFF")
                self._style_btn(ai_toggle_btn, active=self._state.ai_director_enabled)
                push_ai()

            def select_backend(bname: str) -> None:
                self._state.ai_backend = bname
                for k, b in backend_btns.items():
                    self._style_btn(b, active=(k == bname))
                if bname == "gemini":
                    ai_cred_label.configure(text="GEMINI API KEY")
                    ai_cred_entry.configure(show="*")
                    ai_cred_var.set(self._state.ai_api_key)
                else:
                    ai_cred_label.configure(text="OLLAMA MODEL (E.G. qwen2.5vl:3b)")
                    ai_cred_entry.configure(show="")
                    ai_cred_var.set(self._state.ai_ollama_model)
                push_ai()

            ai_toggle_btn.configure(command=toggle_ai)
            for bname, blabel in (("gemini", "GEMINI"), ("ollama", "OLLAMA")):
                b = self._make_mono_btn(
                    ai_row1,
                    blabel,
                    lambda bn=bname: select_backend(bn),
                    active=(self._state.ai_backend == bname),
                    padx=12,
                    pady=5,
                )
                b.pack(side="left", padx=(0, 8))
                backend_btns[bname] = b

            ai_cred_label.pack(fill="x", pady=(2, 2))
            ai_cred_entry.pack(fill="x", ipady=4)
            ai_status_lbl.pack(fill="x", pady=(4, 0))
            ai_cred_var.trace_add("write", push_ai)

        # Virtual Camera Driver
        section_label("VIRTUAL CAMERA")
        vcam_row = tk.Frame(body, bg=PAPER)
        vcam_row.pack(fill="x")

        vcam_lbl = tk.Label(
            vcam_row,
            text=self._state.vcam_device or "Not installed (preview only)",
            bg=PAPER,
            fg=INK if self._state.vcam_device else ACCENT_RUST,
            font=MONO_FONT,
            anchor="w",
        )
        vcam_lbl.pack(side="left")

        if self._on_install_driver is not None:
            def do_install_driver() -> None:
                assert self._on_install_driver is not None
                ok, msg = self._on_install_driver()
                if ok:
                    self._state.vcam_device = msg
                    vcam_lbl.configure(text=msg, fg=INK)
                else:
                    conn_status.configure(text=msg)

            drv_btn = self._make_mono_btn(vcam_row, "INSTALL DRIVER", do_install_driver, padx=12, pady=5)
            drv_btn.pack(side="right")

        # Connection actions
        section_label("CONNECTION")
        conn_row = tk.Frame(body, bg=PAPER)
        conn_row.pack(fill="x")

        conn_status = tk.Label(
            body,
            text="",
            bg=PAPER,
            fg=INK_MUTED,
            font=MONO_SMALL,
            anchor="w",
        )

        def do_reconnect() -> None:
            msg = self._on_reconnect()
            conn_status.configure(text=msg)

        reconn_btn = self._make_mono_btn(conn_row, "RECONNECT USB", do_reconnect, padx=14, pady=6)
        reconn_btn.pack(side="left")

        close_btn = self._make_mono_btn(conn_row, "DONE", win.destroy, active=True, padx=18, pady=6)
        close_btn.pack(side="right")

        quit_btn = self._make_mono_btn(conn_row, "QUIT APP", self._quit_app, padx=12, pady=6)
        quit_btn.pack(side="right", padx=(0, 8))

        conn_status.pack(fill="x", pady=(8, 0))

        win.bind("<Escape>", lambda _e: win.destroy())

    def _tick(self) -> None:
        if self._hidden_to_tray:
            self.root.after(200, self._tick)
            return

        frame, connected = self._get_frame()
        cw = max(2, self._canvas.winfo_width())
        ch = max(2, self._canvas.winfo_height())

        if connected and frame is not None:
            fh, fw = frame.shape[:2]
            self._dot_canvas.itemconfigure(self._dot_id, fill=ACCENT_BLUE)
            self._status_lbl.configure(text="LIVE", fg=INK)

            scale = min(cw / float(fw), ch / float(fh))
            disp_w = max(1, int(round(fw * scale)))
            disp_h = max(1, int(round(fh * scale)))

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            if disp_w != fw or disp_h != fh:
                rgb = cv2.resize(rgb, (disp_w, disp_h), interpolation=cv2.INTER_AREA)

            self._photo = ImageTk.PhotoImage(Image.fromarray(rgb))
            self._canvas.itemconfigure(self._img_item, image=self._photo, state="normal")
            self._canvas.coords(self._img_item, cw // 2, ch // 2)
            self._canvas.itemconfigure(self._wait_title, state="hidden")
            self._canvas.itemconfigure(self._wait_sub, state="hidden")
        else:
            self._dot_canvas.itemconfigure(self._dot_id, fill=ACCENT_RUST)
            self._status_lbl.configure(text="WAITING", fg=INK_MUTED)
            self._canvas.itemconfigure(self._img_item, state="hidden")
            self._canvas.itemconfigure(self._wait_title, state="normal")
            self._canvas.coords(self._wait_title, cw // 2, ch // 2 - 18)
            self._canvas.itemconfigure(self._wait_sub, state="normal")
            self._canvas.coords(self._wait_sub, cw // 2, ch // 2 + 16)

        self.root.after(30, self._tick)

    def run(self) -> None:
        self.root.after(30, self._tick)
        try:
            self.root.mainloop()
        finally:
            self._tray.stop()
