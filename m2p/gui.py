"""Tkinter GUI for M2P Converter (clean, flat, hi-DPI-friendly)."""
from __future__ import annotations

import os
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageTk

from .exporters import (
    extract_audio_mp3,
    write_c_header,
    write_png_sequence,
    write_preview_gif,
)
from .image_pipeline import ProcessParams, process_frame, pack_horizontal_msb
from .video_io import VideoSource


# ---------------------------------------------------------------------------
# Visual tokens
# ---------------------------------------------------------------------------

BG = "#f4f5f7"
SURFACE = "#ffffff"
SURFACE_ALT = "#fbfbfd"
TEXT = "#1f2328"
TEXT_2 = "#57606a"
MUTED = "#8b939e"
BORDER = "#e6e8eb"
ACCENT = "#2f6feb"
ACCENT_HOVER = "#1f5ed6"
ACCENT_DOWN = "#1a4fb8"
PREVIEW_BG = "#0d1117"


def _pick_font() -> str:
    candidates = [
        "Microsoft JhengHei UI",
        "Segoe UI Variable",
        "Segoe UI",
        "PingFang TC",
        "Noto Sans CJK TC",
        "Helvetica Neue",
        "Arial",
    ]
    try:
        from tkinter import font as tkfont
        installed = set(tkfont.families())
        for c in candidates:
            if c in installed:
                return c
    except Exception:
        pass
    return "TkDefaultFont"


PRESET_RES = [
    ("128 × 64  (SSD1306 / SH1106)", 128, 64),
    ("128 × 32  (skinny OLED)", 128, 32),
    ("64 × 48", 64, 48),
    ("96 × 16", 96, 16),
    ("72 × 40", 72, 40),
    ("自訂 (Custom)", 0, 0),
]

BIN_METHODS = [
    ("Threshold (門檻值)", "threshold"),
    ("Floyd–Steinberg 抖色", "floyd"),
    ("Bayer 4×4 ordered", "bayer"),
]


class CropBox:
    HANDLE = 10

    def __init__(self):
        self.x = self.y = self.w = self.h = 0
        self.target_ratio: Optional[float] = None

    def set_initial(self, video_w, video_h, ratio):
        self.target_ratio = ratio
        if ratio:
            if video_w / video_h > ratio:
                h = video_h; w = int(round(h * ratio))
            else:
                w = video_w; h = int(round(w / ratio))
        else:
            w, h = video_w, video_h
        self.w, self.h = max(2, w), max(2, h)
        self.x = (video_w - self.w) // 2
        self.y = (video_h - self.h) // 2

    def relock_ratio(self, ratio, video_w, video_h):
        self.target_ratio = ratio
        if ratio is None:
            return
        cx = self.x + self.w / 2
        cy = self.y + self.h / 2
        new_w = self.w
        new_h = int(round(new_w / ratio))
        if new_h > video_h:
            new_h = video_h
            new_w = int(round(new_h * ratio))
        self.w = max(2, new_w); self.h = max(2, new_h)
        self.x = int(round(cx - self.w / 2))
        self.y = int(round(cy - self.h / 2))
        self._clamp(video_w, video_h)

    def _clamp(self, video_w, video_h):
        self.w = max(2, min(self.w, video_w))
        self.h = max(2, min(self.h, video_h))
        self.x = max(0, min(self.x, video_w - self.w))
        self.y = max(0, min(self.y, video_h - self.h))

    def as_xywh(self):
        return self.x, self.y, self.w, self.h


def _master_bg(master) -> str:
    """Return the background color of *master*, whether it's a tk or ttk widget."""
    # tk widgets expose -bg / -background directly
    try:
        bg = master.cget("background")
        if bg:
            return bg
    except Exception:
        pass
    # ttk widgets: ask the style system
    try:
        style_name = master.cget("style") or master.winfo_class()
        bg = ttk.Style(master).lookup(style_name, "background")
        if bg:
            return bg
    except Exception:
        pass
    return BG


class FlatButton(tk.Canvas):
    def __init__(self, master, text, command, primary=False,
                 width=130, height=34, font=None, font_size=11):
        super().__init__(
            master, width=width, height=height,
            highlightthickness=0, bd=0,
            bg=_master_bg(master),
        )
        self._command = command
        self._primary = primary
        self._enabled = True
        self._text = text
        # NOTE: do NOT name these self._w / self._h — Tkinter uses self._w
        # internally as the widget's Tcl pathname. Overwriting it makes every
        # subsequent self.delete(...) / self.create_*(...) call fail with
        # "invalid command name <our int>".
        self._base_w = width
        self._base_h = height
        self._btn_w = width
        self._btn_h = height
        self._scale = 1.0
        self._base_font_size = font_size
        if font is not None:
            self._font = font
        else:
            self._font = (_pick_font(), font_size, "bold" if primary else "normal")

        self._fill_normal = ACCENT if primary else SURFACE
        self._fill_hover = ACCENT_HOVER if primary else "#eef2f8"
        self._fill_down = ACCENT_DOWN if primary else "#dfe6f1"
        self._text_color = "white" if primary else TEXT
        self._border = ACCENT if primary else BORDER

        self._state = "normal"
        self._draw()

        self.bind("<Enter>", lambda e: self._set_state("hover"))
        self.bind("<Leave>", lambda e: self._set_state("normal"))
        self.bind("<ButtonPress-1>", lambda e: self._set_state("down"))
        self.bind("<ButtonRelease-1>", self._on_release)

    def _set_state(self, s):
        if not self._enabled:
            return
        self._state = s
        self._draw()

    def _draw(self):
        self.delete("all")
        if not self._enabled:
            fill = "#e9ebef" if not self._primary else "#a8bce8"
            border = BORDER if not self._primary else "#a8bce8"
            text_col = MUTED if not self._primary else "#f1f4ff"
        else:
            fill = {"normal": self._fill_normal, "hover": self._fill_hover, "down": self._fill_down}[self._state]
            border = self._border
            text_col = self._text_color
        r = 8
        w, h = self._btn_w, self._btn_h
        self._round_rect(1, 1, w - 1, h - 1, r, fill=fill, outline=border)
        self.create_text(w // 2, h // 2, text=self._text, fill=text_col, font=self._font)

    def _round_rect(self, x1, y1, x2, y2, r, **kw):
        pts = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]
        return self.create_polygon(pts, smooth=True, **kw)

    def _on_release(self, _e):
        if not self._enabled:
            return
        self._set_state("hover")
        try:
            if self._command:
                self._command()
        except Exception as exc:
            messagebox.showerror("錯誤", str(exc))

    def configure_state(self, enabled):
        self._enabled = enabled
        self._state = "normal"
        self._draw()

    def set_scale(self, scale: float) -> None:
        """Resize the button & text to follow the global UI scale."""
        self._scale = max(0.6, min(2.5, float(scale)))
        self._btn_w = max(40, int(round(self._base_w * self._scale)))
        self._btn_h = max(20, int(round(self._base_h * self._scale)))
        new_size = max(7, int(round(self._base_font_size * self._scale)))
        family = self._font[0] if isinstance(self._font, tuple) else _pick_font()
        weight = "bold" if self._primary else "normal"
        if isinstance(self._font, tuple) and len(self._font) >= 3:
            weight = self._font[2]
        self._font = (family, new_size, weight)
        self.configure(width=self._btn_w, height=self._btn_h)
        self._draw()


class PlaybackEngine:
    """Background video reader. Sequential cap.read() for smooth playback,
    one explicit seek when the user releases the scrubber.

    The engine owns its own VideoCapture (separate from the preview/export
    one) so seeks here don't fight with random-access reads elsewhere.

    `frame_callback(t_sec, bgr_frame)` is invoked from the worker thread —
    the GUI must marshal back to the main thread (we use root.after).
    """

    def __init__(self, path: str, fps: float, frame_callback):
        self._path = path
        self._native_fps = max(1.0, float(fps))
        self._cb = frame_callback
        self._cap = cv2.VideoCapture(path)
        if not self._cap.isOpened():
            raise IOError(f"Cannot open video: {path}")
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._playing = threading.Event()
        self._seek_to: Optional[float] = None
        self._t_now = 0.0
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    @property
    def is_playing(self) -> bool:
        return self._playing.is_set()

    @property
    def current_time(self) -> float:
        return self._t_now

    def play(self) -> None:
        self._playing.set()

    def pause(self) -> None:
        self._playing.clear()

    def toggle(self) -> None:
        if self._playing.is_set():
            self.pause()
        else:
            self.play()

    def seek(self, t_sec: float) -> None:
        with self._lock:
            self._seek_to = max(0.0, float(t_sec))

    def stop_and_close(self) -> None:
        self._stop.set()
        self._playing.set()  # release the wait
        try:
            self._thread.join(timeout=1.0)
        except Exception:
            pass
        try:
            self._cap.release()
        except Exception:
            pass

    # -- worker --
    def _run(self) -> None:
        period = 1.0 / self._native_fps
        next_due = time.monotonic()
        while not self._stop.is_set():
            # honor pending seek
            with self._lock:
                seek = self._seek_to
                self._seek_to = None
            if seek is not None:
                self._cap.set(cv2.CAP_PROP_POS_MSEC, seek * 1000.0)
                ok, frame = self._cap.read()
                if ok:
                    self._t_now = self._cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
                    self._cb(self._t_now, frame)
                next_due = time.monotonic()
                continue

            if not self._playing.is_set():
                # idle — wait briefly, don't hog CPU
                time.sleep(0.03)
                next_due = time.monotonic()
                continue

            ok, frame = self._cap.read()
            if not ok:
                # end of file — pause & rewind to start
                self._playing.clear()
                self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                self._t_now = 0.0
                continue
            self._t_now = self._cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
            self._cb(self._t_now, frame)

            # paced sleep so we don't render faster than the source fps
            next_due += period
            slack = next_due - time.monotonic()
            if slack > 0:
                time.sleep(min(slack, 0.1))
            else:
                # we fell behind; reset baseline so we don't sleep negative
                next_due = time.monotonic()


class M2PApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("M2P Converter — Movie to Pixel for OLED")
        self.geometry("1240x780")
        self.minsize(1080, 680)
        self.configure(bg=BG)

        if sys.platform.startswith("win"):
            try:
                from ctypes import windll
                windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                pass

        self._font_family = _pick_font()
        # UI scale (Ctrl+= / Ctrl+- / Ctrl+0). 1.0 = comfortable default.
        self._ui_scale = 1.0
        self._scale_min = 0.8
        self._scale_max = 2.0
        self._scale_step = 0.1
        # Base font sizes (multiplied by self._ui_scale to get current size)
        self._font_sizes = {
            "default": 12,
            "muted": 11,
            "section": 11,
            "title": 16,
            "path": 11,
            "btn_primary": 12,
            "btn_normal": 11,
        }
        self._flat_buttons: list[FlatButton] = []
        self._init_style()

        self.video: Optional[VideoSource] = None
        self.video_path_var = tk.StringVar(value="尚未載入影片")
        self.crop = CropBox()
        self.preview_scale = 1.0
        self.preview_offset = (0, 0)
        self._drag_mode = None
        self._drag_anchor = (0, 0)
        self._drag_start_box = (0, 0, 0, 0)
        self._photo = None
        self._preview_frame_bgr = None
        self._exporting = False
        # Playback
        self._player: Optional[PlaybackEngine] = None
        self._pending_frame = None       # newest frame waiting to be drawn
        self._frame_pending_lock = threading.Lock()
        self._render_scheduled = False
        # Cleanup on close
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.preset_var = tk.StringVar(value=PRESET_RES[0][0])
        self.custom_w_var = tk.IntVar(value=128)
        self.custom_h_var = tk.IntVar(value=64)
        self.target_w = 128
        self.target_h = 64

        self.start_var = tk.DoubleVar(value=0.0)
        self.end_var = tk.DoubleVar(value=5.0)
        self.fps_var = tk.IntVar(value=15)

        self.method_var = tk.StringVar(value="threshold")
        self.threshold_var = tk.IntVar(value=128)
        self.brightness_var = tk.IntVar(value=0)
        self.contrast_var = tk.DoubleVar(value=1.0)
        self.gamma_var = tk.DoubleVar(value=1.0)
        self.invert_var = tk.BooleanVar(value=False)

        self.opt_header_var = tk.BooleanVar(value=True)
        self.opt_gif_var = tk.BooleanVar(value=True)
        self.opt_png_var = tk.BooleanVar(value=False)
        self.opt_mp3_var = tk.BooleanVar(value=True)

        self.out_dir_var = tk.StringVar(value=os.path.join(os.path.expanduser("~"), "M2P_Output"))
        self.array_name_var = tk.StringVar(value="movie")

        self.status_var = tk.StringVar(
            value="準備就緒。  載入一個影片開始。   "
                  "提示：空白鍵 = 播放／暫停，Ctrl + 加號 / 減號 = 調整字體。")
        self.progress_var = tk.DoubleVar(value=0.0)

        self.threshold_disp = tk.StringVar(value="128")
        self.brightness_disp = tk.StringVar(value="0")
        self.contrast_disp = tk.StringVar(value="1.00")
        self.gamma_disp = tk.StringVar(value="1.00")

        self._build_layout()
        self._refresh_target_resolution()

        self.bind_all("<Return>", lambda e: self._on_export())
        self.bind_all("<Control-Return>", lambda e: self._on_export())
        self.bind_all("<F5>", lambda e: self._reload_preview_frame())
        self.bind_all("<Control-o>", lambda e: self._on_load_video())
        # UI scaling — both = and + (with shift on US layout) are bound,
        # plus KP_Add / KP_Subtract for the numpad.
        self.bind_all("<Control-equal>",     lambda e: self._scale_up())
        self.bind_all("<Control-plus>",      lambda e: self._scale_up())
        self.bind_all("<Control-KP_Add>",    lambda e: self._scale_up())
        self.bind_all("<Control-minus>",     lambda e: self._scale_down())
        self.bind_all("<Control-KP_Subtract>", lambda e: self._scale_down())
        self.bind_all("<Control-0>",         lambda e: self._scale_reset())
        self.bind_all("<Control-KP_0>",      lambda e: self._scale_reset())
        # Ctrl + mouse wheel anywhere
        self.bind_all("<Control-MouseWheel>", self._on_ctrl_wheel)
        self.bind_all("<Control-Button-4>",   lambda e: self._scale_up())
        self.bind_all("<Control-Button-5>",   lambda e: self._scale_down())
        # Spacebar — play/pause (but not when typing in an Entry/Spinbox)
        self.bind_all("<space>", self._on_space_key)

        self.after(100, self._on_preview_resize)

    def _fz(self, name: str) -> int:
        """Scaled font size for the given semantic role."""
        base = self._font_sizes.get(name, 12)
        return max(7, int(round(base * self._ui_scale)))

    def _init_style(self):
        s = ttk.Style(self)
        try:
            s.theme_use("clam")
        except tk.TclError:
            pass

        f = self._font_family
        from tkinter import font as tkfont
        # Tk's named fonts — pick these up everywhere (Combobox dropdown,
        # Spinbox, Entry, dialogs etc.)
        for fname, role, weight in [
            ("TkDefaultFont", "default", "normal"),
            ("TkTextFont", "default", "normal"),
            ("TkHeadingFont", "section", "bold"),
            ("TkMenuFont", "default", "normal"),
            ("TkTooltipFont", "muted", "normal"),
            ("TkCaptionFont", "section", "bold"),
            ("TkFixedFont", "default", "normal"),
        ]:
            try:
                tkfont.nametofont(fname).configure(
                    family=f, size=self._fz(role), weight=weight)
            except Exception:
                pass

        d = self._fz("default")
        m = self._fz("muted")
        sec = self._fz("section")
        ttl = self._fz("title")
        pth = self._fz("path")

        s.configure("TFrame", background=BG)
        s.configure("Surface.TFrame", background=SURFACE)
        s.configure("Toolbar.TFrame", background=BG)
        s.configure("TLabel", background=SURFACE, foreground=TEXT, font=(f, d))
        s.configure("OnBg.TLabel", background=BG, foreground=TEXT, font=(f, d))
        s.configure("Muted.TLabel", background=SURFACE, foreground=MUTED, font=(f, m))
        s.configure("MutedOnBg.TLabel", background=BG, foreground=MUTED, font=(f, m))
        s.configure("Section.TLabel", background=SURFACE, foreground=TEXT_2,
                    font=(f, sec, "bold"))
        s.configure("Path.TLabel", background=BG, foreground=MUTED, font=(f, pth))
        s.configure("Title.TLabel", background=BG, foreground=TEXT,
                    font=(f, ttl, "bold"))
        s.configure("Horizontal.TScale", background=SURFACE, troughcolor="#dfe3eb",
                    bordercolor=SURFACE, lightcolor=ACCENT, darkcolor=ACCENT)
        s.configure("TCombobox", fieldbackground=SURFACE_ALT, background=SURFACE_ALT,
                    foreground=TEXT, bordercolor=BORDER, lightcolor=BORDER,
                    darkcolor=BORDER, arrowcolor=TEXT_2, padding=5)
        s.map("TCombobox", fieldbackground=[("readonly", SURFACE_ALT)],
              foreground=[("readonly", TEXT)])
        s.configure("TSpinbox", fieldbackground=SURFACE_ALT, background=SURFACE_ALT,
                    foreground=TEXT, bordercolor=BORDER, arrowcolor=TEXT_2, padding=4)
        s.configure("TEntry", fieldbackground=SURFACE_ALT, foreground=TEXT,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER, padding=5)
        s.configure("TCheckbutton", background=SURFACE, foreground=TEXT,
                    font=(f, d), focuscolor=SURFACE)
        s.configure("TRadiobutton", background=SURFACE, foreground=TEXT,
                    font=(f, d), focuscolor=SURFACE)
        s.map("TCheckbutton", background=[("active", SURFACE)])
        s.map("TRadiobutton", background=[("active", SURFACE)])
        # Make the Combobox popdown listbox follow the same font + size
        try:
            self.option_add("*TCombobox*Listbox.font", (f, d))
        except Exception:
            pass
        s.configure("Slim.Horizontal.TProgressbar", troughcolor="#e6e8eb",
                    background=ACCENT, bordercolor=BG, lightcolor=ACCENT,
                    darkcolor=ACCENT, thickness=6)

    # ------------------------------------------------------------------
    # UI scale (Ctrl + / - / 0 / mouse wheel)
    # ------------------------------------------------------------------
    def _apply_scale(self, new_scale: float) -> None:
        new_scale = max(self._scale_min, min(self._scale_max, round(new_scale, 2)))
        if abs(new_scale - self._ui_scale) < 1e-3:
            return
        self._ui_scale = new_scale
        self._init_style()
        for btn in self._flat_buttons:
            try:
                btn.set_scale(self._ui_scale)
            except Exception:
                pass
        # Right panel width follows scale so larger fonts don't overflow
        try:
            self._right_panel.configure(width=int(round(420 * self._ui_scale)))
        except Exception:
            pass
        if hasattr(self, "status_var"):
            self.status_var.set(f"介面縮放：{int(self._ui_scale * 100)}%   "
                                f"(Ctrl + 加號放大、Ctrl + 減號縮小、Ctrl + 0 還原)")
        try:
            self._draw_preview()
        except Exception:
            pass

    def _scale_up(self):   self._apply_scale(self._ui_scale + self._scale_step)
    def _scale_down(self): self._apply_scale(self._ui_scale - self._scale_step)
    def _scale_reset(self): self._apply_scale(1.0)

    def _on_ctrl_wheel(self, event):
        # Windows / macOS: event.delta is positive for "scroll up" -> larger
        if event.delta > 0:
            self._scale_up()
        else:
            self._scale_down()

    def _on_space_key(self, event):
        """Toggle playback unless focus is in a text input."""
        w = self.focus_get()
        cls = w.winfo_class() if w is not None else ""
        if cls in ("TEntry", "Entry", "TSpinbox", "Spinbox", "TCombobox"):
            return  # let the widget handle it
        if self._player is not None:
            self._on_toggle_play()
        return "break"

    def _make_button(self, parent, text, command, primary=False,
                     width=130, height=36):
        font_size = self._font_sizes["btn_primary" if primary else "btn_normal"]
        btn = FlatButton(parent, text=text, command=command, primary=primary,
                         width=int(round(width * self._ui_scale)),
                         height=int(round(height * self._ui_scale)),
                         font_size=font_size)
        btn._base_w = width
        btn._base_h = height
        btn._base_font_size = font_size
        btn.set_scale(self._ui_scale)  # apply current scale
        self._flat_buttons.append(btn)
        return btn

    def _build_layout(self):
        top = ttk.Frame(self, style="Toolbar.TFrame")
        top.pack(fill="x", padx=18, pady=(14, 6))

        ttk.Label(top, text="M2P Converter", style="Title.TLabel").pack(side="left")
        ttk.Label(top, text="  Movie → OLED bitmap",
                  style="MutedOnBg.TLabel").pack(side="left")

        self.export_btn_top = self._make_button(
            top, text="開始轉檔  ⏎", command=self._on_export,
            primary=True, width=160, height=38)
        self.export_btn_top.pack(side="right")
        self._make_button(top, text="重整預覽",
                          command=self._reload_preview_frame,
                          width=110).pack(side="right", padx=(0, 8))
        self._make_button(top, text="載入影片…",
                          command=self._on_load_video,
                          width=120).pack(side="right", padx=(0, 8))

        path_strip = ttk.Frame(self, style="Toolbar.TFrame")
        path_strip.pack(fill="x", padx=18, pady=(0, 10))
        ttk.Label(path_strip, textvariable=self.video_path_var,
                  style="Path.TLabel").pack(side="left")

        body = ttk.Frame(self, style="TFrame")
        body.pack(fill="both", expand=True, padx=18, pady=0)

        left = ttk.Frame(body, style="Surface.TFrame")
        left.pack(side="left", fill="both", expand=True, padx=(0, 12))

        ttk.Label(left, text="預覽", style="Section.TLabel").pack(
            anchor="w", padx=14, pady=(12, 2))
        ttk.Label(left,
                  text="拖曳藍框中央移動 / 拖右下角縮放（已鎖定 OLED 比例）",
                  style="Muted.TLabel").pack(anchor="w", padx=14, pady=(0, 8))

        self.canvas = tk.Canvas(left, bg=PREVIEW_BG, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        self.canvas.bind("<Configure>", lambda e: self._on_preview_resize())
        self.canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", lambda e: setattr(self, "_drag_mode", None))
        self.canvas.bind("<Motion>", self._on_canvas_motion)

        scrub = ttk.Frame(left, style="Surface.TFrame")
        scrub.pack(fill="x", padx=14, pady=(0, 14))

        # play / pause / stop
        self._play_btn = self._make_button(
            scrub, text="▶  播放", command=self._on_toggle_play,
            primary=False, width=92, height=32)
        self._play_btn.pack(side="left")
        self._make_button(scrub, text="⏮", command=self._on_stop_play,
                          width=44, height=32).pack(side="left", padx=(6, 10))

        self.scrub_var = tk.DoubleVar(value=0.0)
        self._scrub_dragging = False
        self.scrub = ttk.Scale(scrub, from_=0.0, to=1.0, variable=self.scrub_var,
                               command=self._on_scrub_move)
        self.scrub.pack(side="left", fill="x", expand=True, padx=10)
        self.scrub.bind("<ButtonPress-1>", self._on_scrub_press)
        self.scrub.bind("<ButtonRelease-1>", self._on_scrub_release)
        self.scrub_lbl = ttk.Label(scrub, text="0.00 s", style="Muted.TLabel", width=10)
        self.scrub_lbl.pack(side="left")

        right_w = int(round(420 * self._ui_scale))
        self._right_panel = ttk.Frame(body, style="TFrame", width=right_w)
        self._right_panel.pack(side="right", fill="y")
        self._right_panel.pack_propagate(False)
        right = self._right_panel

        self._build_panel_resolution(right)
        self._build_panel_time(right)
        self._build_panel_processing(right)
        self._build_panel_output(right)

        bottom = ttk.Frame(self, style="TFrame")
        bottom.pack(fill="x", padx=18, pady=(8, 14))
        self.progress = ttk.Progressbar(bottom, variable=self.progress_var,
                                        maximum=100, style="Slim.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(0, 6))
        ttk.Label(bottom, textvariable=self.status_var,
                  style="MutedOnBg.TLabel").pack(anchor="w")

    def _card(self, parent, title, subtitle=""):
        outer = ttk.Frame(parent, style="Surface.TFrame")
        outer.pack(fill="x", pady=(0, 12))
        ttk.Label(outer, text=title, style="Section.TLabel").pack(
            anchor="w", padx=14, pady=(12, 0))
        if subtitle:
            ttk.Label(outer, text=subtitle, style="Muted.TLabel").pack(
                anchor="w", padx=14, pady=(0, 4))
        inner = ttk.Frame(outer, style="Surface.TFrame")
        inner.pack(fill="x", padx=14, pady=(8, 12))
        return inner

    def _build_panel_resolution(self, parent):
        f = self._card(parent, "OLED 解析度")
        cb = ttk.Combobox(f, values=[p[0] for p in PRESET_RES],
                          textvariable=self.preset_var, state="readonly")
        cb.pack(fill="x")
        cb.bind("<<ComboboxSelected>>", lambda e: self._refresh_target_resolution())
        custom = ttk.Frame(f, style="Surface.TFrame")
        custom.pack(fill="x", pady=(8, 0))
        ttk.Label(custom, text="自訂", style="Muted.TLabel").pack(side="left")
        ttk.Spinbox(custom, from_=8, to=512, width=6, textvariable=self.custom_w_var,
                    command=self._refresh_target_resolution).pack(side="left", padx=(8, 4))
        ttk.Label(custom, text="×", style="Muted.TLabel").pack(side="left")
        ttk.Spinbox(custom, from_=8, to=512, width=6, textvariable=self.custom_h_var,
                    command=self._refresh_target_resolution).pack(side="left", padx=(4, 0))

    def _build_panel_time(self, parent):
        f = self._card(parent, "時間範圍 / 輸出 FPS")
        row1 = ttk.Frame(f, style="Surface.TFrame")
        row1.pack(fill="x")
        ttk.Label(row1, text="開始 (秒)", width=10,
                  style="Muted.TLabel").pack(side="left")
        ttk.Spinbox(row1, from_=0, to=99999, increment=0.1, width=10,
                    textvariable=self.start_var).pack(side="left")
        ttk.Label(row1, text="  結束 (秒)", width=10,
                  style="Muted.TLabel").pack(side="left", padx=(8, 0))
        ttk.Spinbox(row1, from_=0, to=99999, increment=0.1, width=10,
                    textvariable=self.end_var).pack(side="left")
        row2 = ttk.Frame(f, style="Surface.TFrame")
        row2.pack(fill="x", pady=(8, 0))
        ttk.Label(row2, text="輸出 FPS", width=10,
                  style="Muted.TLabel").pack(side="left")
        ttk.Spinbox(row2, from_=1, to=60, width=10,
                    textvariable=self.fps_var).pack(side="left")
        ttk.Label(row2, text="  ESP32 OLED 建議 10–15",
                  style="Muted.TLabel").pack(side="left", padx=(8, 0))

    def _build_panel_processing(self, parent):
        f = self._card(parent, "影像處理")
        for label, value in BIN_METHODS:
            ttk.Radiobutton(f, text=label, variable=self.method_var, value=value,
                            command=self._reload_preview_frame).pack(anchor="w", pady=1)
        self._slider(f, "門檻值", self.threshold_var, self.threshold_disp,
                     0, 255, fmt=lambda v: f"{int(float(v))}")
        self._slider(f, "亮度", self.brightness_var, self.brightness_disp,
                     -100, 100, fmt=lambda v: f"{int(float(v)):+d}")
        self._slider(f, "對比", self.contrast_var, self.contrast_disp,
                     0.5, 2.0, fmt=lambda v: f"{float(v):.2f}")
        self._slider(f, "Gamma", self.gamma_var, self.gamma_disp,
                     0.3, 3.0, fmt=lambda v: f"{float(v):.2f}")
        ttk.Checkbutton(f, text="反相 (Invert)", variable=self.invert_var,
                        command=self._reload_preview_frame).pack(anchor="w", pady=(6, 0))

    def _slider(self, parent, label, var, disp_var, frm, to, fmt):
        wrap = ttk.Frame(parent, style="Surface.TFrame")
        wrap.pack(fill="x", pady=(8, 0))
        head = ttk.Frame(wrap, style="Surface.TFrame")
        head.pack(fill="x")
        ttk.Label(head, text=label, style="Muted.TLabel").pack(side="left")
        ttk.Label(head, textvariable=disp_var, style="Muted.TLabel").pack(side="right")
        def on_change(v):
            disp_var.set(fmt(v))
            self._reload_preview_frame()
        scale = ttk.Scale(wrap, from_=frm, to=to, variable=var, command=on_change)
        scale.pack(fill="x", pady=(2, 0))

    def _build_panel_output(self, parent):
        f = self._card(parent, "輸出選項")
        ttk.Checkbutton(f, text="C header (.h) — Arduino / ESP32",
                        variable=self.opt_header_var).pack(anchor="w", pady=1)
        ttk.Checkbutton(f, text="預覽 GIF",
                        variable=self.opt_gif_var).pack(anchor="w", pady=1)
        ttk.Checkbutton(f, text="PNG 序列",
                        variable=self.opt_png_var).pack(anchor="w", pady=1)
        ttk.Checkbutton(f, text="MP3 音檔",
                        variable=self.opt_mp3_var).pack(anchor="w", pady=1)
        name_row = ttk.Frame(f, style="Surface.TFrame")
        name_row.pack(fill="x", pady=(10, 0))
        ttk.Label(name_row, text="陣列名稱", width=10,
                  style="Muted.TLabel").pack(side="left")
        ttk.Entry(name_row, textvariable=self.array_name_var).pack(
            side="left", fill="x", expand=True)
        ttk.Label(f, text="輸出資料夾", style="Muted.TLabel").pack(
            anchor="w", pady=(10, 2))
        sub = ttk.Frame(f, style="Surface.TFrame")
        sub.pack(fill="x")
        ttk.Entry(sub, textvariable=self.out_dir_var).pack(
            side="left", fill="x", expand=True)
        self._make_button(sub, text="選擇", command=self._pick_out_dir,
                          width=70, height=30).pack(side="left", padx=(6, 0))

    def _refresh_target_resolution(self):
        for label, w, h in PRESET_RES:
            if label == self.preset_var.get():
                if w == 0:
                    self.target_w = max(8, int(self.custom_w_var.get()))
                    self.target_h = max(8, int(self.custom_h_var.get()))
                else:
                    self.target_w, self.target_h = w, h
                break
        ratio = self.target_w / self.target_h if self.target_h else None
        if self.video is not None:
            self.crop.relock_ratio(ratio, self.video.info.width, self.video.info.height)
        self._draw_preview()

    def _on_load_video(self):
        if self._exporting:
            return
        path = filedialog.askopenfilename(
            title="選擇影片",
            filetypes=[("Video files", "*.mp4 *.mov *.avi *.mkv *.webm *.m4v"),
                       ("All files", "*.*")],
        )
        if not path:
            return
        try:
            new_video = VideoSource(path)
        except Exception as exc:
            messagebox.showerror("無法載入影片", str(exc))
            return
        if self.video:
            self.video.close()
        self.video = new_video
        self.video_path_var.set(path)
        info = self.video.info
        self.scrub.configure(from_=0.0, to=max(0.1, info.duration))
        self.scrub_var.set(0.0)
        self.start_var.set(0.0)
        self.end_var.set(min(5.0, info.duration))
        ratio = self.target_w / self.target_h if self.target_h else None
        self.crop.set_initial(info.width, info.height, ratio)
        self.status_var.set(
            f"已載入：{os.path.basename(path)}   "
            f"{info.width}×{info.height}   {info.fps:.2f} fps   {info.duration:.2f} 秒"
        )

        # Start (or replace) the playback engine
        if self._player is not None:
            self._player.stop_and_close()
            self._player = None
        try:
            self._player = PlaybackEngine(
                path=path,
                fps=info.fps if info.fps and info.fps > 0 else 30.0,
                frame_callback=self._on_engine_frame,
            )
            # Show the first frame immediately (paused)
            self._player.seek(0.0)
        except Exception as exc:
            messagebox.showwarning(
                "影片無法播放",
                f"無法啟動播放引擎：{exc}\n會退回到靜態預覽。",
            )
            self._reload_preview_frame()

    def _reload_preview_frame(self):
        """Force a single static seek-and-redraw (used when only post-processing
        knobs change, to refresh the preview without restarting playback)."""
        if self.video is None:
            self._draw_preview()
            return
        t = float(self.scrub_var.get())
        self.scrub_lbl.configure(text=f"{t:.2f} s")
        if self._player is not None:
            self._player.seek(t)
        else:
            frame = self.video.read_at_time(t)
            if frame is None:
                return
            self._preview_frame_bgr = frame
            self._draw_preview()

    # ----- Playback engine glue ---------------------------------------
    def _on_engine_frame(self, t_sec: float, frame_bgr) -> None:
        """Called from PlaybackEngine worker thread. Hand off to UI thread.

        We coalesce: if a render is already pending, just overwrite the
        pending frame. This means the UI never queues a backlog.
        """
        with self._frame_pending_lock:
            self._pending_frame = (t_sec, frame_bgr)
            need_schedule = not self._render_scheduled
            self._render_scheduled = need_schedule
        if need_schedule:
            self.after(0, self._flush_pending_frame)

    def _flush_pending_frame(self) -> None:
        with self._frame_pending_lock:
            data = self._pending_frame
            self._pending_frame = None
            self._render_scheduled = False
        if data is None:
            return
        t_sec, frame = data
        self._preview_frame_bgr = frame
        # Update scrubber position only when the user isn't dragging it
        if not self._scrub_dragging and self._player is not None and self._player.is_playing:
            try:
                self.scrub_var.set(t_sec)
            except Exception:
                pass
        self.scrub_lbl.configure(text=f"{t_sec:.2f} s")
        self._draw_preview()

    def _on_toggle_play(self) -> None:
        if self._player is None:
            return
        self._player.toggle()
        self._play_btn._text = "❚❚  暫停" if self._player.is_playing else "▶  播放"
        self._play_btn._draw()

    def _on_stop_play(self) -> None:
        if self._player is None:
            return
        self._player.pause()
        self._player.seek(0.0)
        self.scrub_var.set(0.0)
        self._play_btn._text = "▶  播放"
        self._play_btn._draw()

    # Scrub: while dragging just update the label; only seek on release
    def _on_scrub_press(self, _e):
        self._scrub_dragging = True

    def _on_scrub_move(self, _v):
        try:
            t = float(self.scrub_var.get())
        except (ValueError, tk.TclError):
            return
        self.scrub_lbl.configure(text=f"{t:.2f} s")

    def _on_scrub_release(self, _e):
        self._scrub_dragging = False
        if self._player is None:
            return
        try:
            t = float(self.scrub_var.get())
        except (ValueError, tk.TclError):
            return
        self._player.seek(t)

    def _on_close(self) -> None:
        try:
            if self._player is not None:
                self._player.stop_and_close()
        finally:
            self.destroy()

    def _on_preview_resize(self):
        self._draw_preview()

    def _compute_preview_layout(self):
        if self.video is None:
            return 1.0, (0, 0), (0, 0)
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        vw, vh = self.video.info.width, self.video.info.height
        scale = min(cw / vw, ch / vh)
        dw, dh = max(1, int(vw * scale)), max(1, int(vh * scale))
        ox = (cw - dw) // 2
        oy = (ch - dh) // 2
        return scale, (ox, oy), (dw, dh)

    def _draw_preview(self):
        self.canvas.delete("all")
        if self.video is None or self._preview_frame_bgr is None:
            self.canvas.create_text(
                max(1, self.canvas.winfo_width() // 2),
                max(1, self.canvas.winfo_height() // 2),
                text="按「載入影片…」或 Ctrl+O 開始",
                fill="#7d8590",
                font=(self._font_family, self._fz("default")))
            return
        scale, (ox, oy), (dw, dh) = self._compute_preview_layout()
        self.preview_scale = scale
        self.preview_offset = (ox, oy)
        if dw < 2 or dh < 2:
            return

        # Fast resize path — OpenCV INTER_AREA on shrink, INTER_LINEAR on grow.
        # PIL LANCZOS was visibly nicer but ~5–10x slower at preview sizes.
        src = self._preview_frame_bgr
        sh, sw = src.shape[:2]
        if dw * dh < sw * sh:
            interp = cv2.INTER_AREA
        else:
            interp = cv2.INTER_LINEAR
        resized = cv2.resize(src, (dw, dh), interpolation=interp)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)

        # Dim outside the crop with a single numpy mask multiplication.
        cx_v, cy_v, cw_v, ch_v = self.crop.x, self.crop.y, self.crop.w, self.crop.h
        crop_l = max(0, int(round(cx_v * scale)))
        crop_t = max(0, int(round(cy_v * scale)))
        crop_r = min(dw, crop_l + max(1, int(round(cw_v * scale))))
        crop_b = min(dh, crop_t + max(1, int(round(ch_v * scale))))

        # alpha = 0.45 outside the crop -> rgb_out = rgb * (1 - 0.55) ish.
        # Simpler: build a single-channel mask and multiply.
        rgb_out = rgb.copy()
        # darken everything by 45%, then restore the crop region from the
        # original bright pixels — cheaper than masking outside.
        cv2.addWeighted(rgb_out, 0.45, np.zeros_like(rgb_out), 0.0, 0, dst=rgb_out)
        rgb_out[crop_t:crop_b, crop_l:crop_r] = rgb[crop_t:crop_b, crop_l:crop_r]

        # Crop outline (2px) — drawn on the numpy buffer.
        accent = (47, 111, 235)  # RGB
        cv2.rectangle(rgb_out, (crop_l, crop_t), (crop_r - 1, crop_b - 1),
                      accent, thickness=2)
        # Bottom-right resize handle
        hsz = 6
        cv2.rectangle(rgb_out,
                      (crop_r - 1 - hsz, crop_b - 1 - hsz),
                      (crop_r - 1 + hsz, crop_b - 1 + hsz),
                      (255, 255, 255), thickness=-1)
        cv2.rectangle(rgb_out,
                      (crop_r - 1 - hsz, crop_b - 1 - hsz),
                      (crop_r - 1 + hsz, crop_b - 1 + hsz),
                      accent, thickness=1)

        # Now hand off to PIL only for the info badge (Tk supports CJK via PIL).
        composed = Image.fromarray(rgb_out)
        draw = ImageDraw.Draw(composed)
        info_text = f"裁切 {cw_v}×{ch_v}   →   輸出 {self.target_w}×{self.target_h}"
        try:
            bbox = draw.textbbox((0, 0), info_text)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        except Exception:
            tw, th = (len(info_text) * 6, 14)
        pad_x, pad_y = 8, 4
        bx, by = 8, dh - th - pad_y * 2 - 8
        try:
            draw.rounded_rectangle(
                [bx, by, bx + tw + pad_x * 2, by + th + pad_y * 2],
                radius=6, fill=(0, 0, 0))
        except AttributeError:
            draw.rectangle(
                [bx, by, bx + tw + pad_x * 2, by + th + pad_y * 2],
                fill=(0, 0, 0))
        draw.text((bx + pad_x, by + pad_y), info_text, fill=(255, 255, 255))

        self._photo = ImageTk.PhotoImage(composed)
        self.canvas.create_image(ox, oy, image=self._photo, anchor="nw")

    def _hit_test(self, x, y):
        if self.video is None:
            return "outside"
        ox, oy = self.preview_offset
        cx = ox + self.crop.x * self.preview_scale
        cy = oy + self.crop.y * self.preview_scale
        cw = self.crop.w * self.preview_scale
        ch = self.crop.h * self.preview_scale
        if abs(x - (cx + cw)) <= CropBox.HANDLE and abs(y - (cy + ch)) <= CropBox.HANDLE:
            return "corner"
        if cx <= x <= cx + cw and cy <= y <= cy + ch:
            return "inside"
        return "outside"

    def _on_canvas_motion(self, event):
        hit = self._hit_test(event.x, event.y)
        if hit == "corner":
            self.canvas.configure(cursor="size_nw_se")
        elif hit == "inside":
            self.canvas.configure(cursor="fleur")
        else:
            self.canvas.configure(cursor="arrow")

    def _on_canvas_press(self, event):
        if self.video is None:
            return
        hit = self._hit_test(event.x, event.y)
        self._drag_anchor = (event.x, event.y)
        self._drag_start_box = (self.crop.x, self.crop.y, self.crop.w, self.crop.h)
        if hit == "corner":
            self._drag_mode = "resize"
        elif hit == "inside":
            self._drag_mode = "move"
        else:
            self._drag_mode = None

    def _on_canvas_drag(self, event):
        if self.video is None or self._drag_mode is None:
            return
        ax, ay = self._drag_anchor
        if self.preview_scale <= 0:
            return
        dx = (event.x - ax) / self.preview_scale
        dy = (event.y - ay) / self.preview_scale
        ox, oy, ow, oh = self._drag_start_box
        vw, vh = self.video.info.width, self.video.info.height
        if self._drag_mode == "move":
            self.crop.x = int(round(ox + dx))
            self.crop.y = int(round(oy + dy))
        else:
            ratio = self.crop.target_ratio
            new_w = max(2, int(round(ow + dx)))
            if ratio:
                new_h = int(round(new_w / ratio))
            else:
                new_h = max(2, int(round(oh + dy)))
            if ox + new_w > vw:
                new_w = vw - ox
                if ratio:
                    new_h = int(round(new_w / ratio))
            if oy + new_h > vh:
                new_h = vh - oy
                if ratio:
                    new_w = int(round(new_h * ratio))
            self.crop.w = max(2, new_w)
            self.crop.h = max(2, new_h)
        self.crop._clamp(vw, vh)
        self._draw_preview()

    def _pick_out_dir(self):
        d = filedialog.askdirectory(
            initialdir=self.out_dir_var.get() or os.path.expanduser("~"))
        if d:
            self.out_dir_var.set(d)

    def _make_params(self):
        return ProcessParams(
            target_w=self.target_w, target_h=self.target_h,
            brightness=int(self.brightness_var.get()),
            contrast=float(self.contrast_var.get()),
            gamma=float(self.gamma_var.get()),
            invert=bool(self.invert_var.get()),
            method=self.method_var.get(),
            threshold=int(self.threshold_var.get()),
        )

    def _on_export(self):
        if self._exporting:
            return
        if self.video is None:
            messagebox.showinfo("尚未載入影片",
                                 "請先按「載入影片…」選擇來源檔。")
            return
        t0 = float(self.start_var.get())
        t1 = float(self.end_var.get())
        if t1 <= t0:
            messagebox.showerror("時間範圍錯誤",
                                  "結束時間必須大於開始時間。")
            return
        if not (self.opt_header_var.get() or self.opt_gif_var.get()
                or self.opt_png_var.get() or self.opt_mp3_var.get()):
            messagebox.showinfo("沒有勾選輸出",
                                 "請至少勾選一項輸出格式。")
            return
        out_dir = self.out_dir_var.get().strip()
        if not out_dir:
            messagebox.showerror("輸出資料夾未設定",
                                  "請先設定輸出資料夾。")
            return
        os.makedirs(out_dir, exist_ok=True)

        params = self._make_params()
        crop = self.crop.as_xywh()
        fps = max(1, int(self.fps_var.get()))
        name = self.array_name_var.get().strip() or "movie"
        opts = dict(
            header=self.opt_header_var.get(), gif=self.opt_gif_var.get(),
            png=self.opt_png_var.get(), mp3=self.opt_mp3_var.get(),
        )

        self._exporting = True
        self.export_btn_top.configure_state(False)
        self.progress_var.set(0.0)
        self.status_var.set("匯出中…")

        threading.Thread(
            target=self._do_export,
            args=(out_dir, name, t0, t1, fps, params, crop, opts),
            daemon=True,
        ).start()

    def _do_export(self, out_dir, name, t0, t1, fps, params, crop, opts):
        try:
            assert self.video is not None
            video_path = self.video.info.path
            duration = t1 - t0
            n_total = max(1, int(round(duration * fps)))
            binary_frames = []
            packed = []
            with VideoSource(video_path) as src:
                for i, frame in src.iter_frames_in_range(t0, t1, fps):
                    bin_img = process_frame(frame, crop, params)
                    binary_frames.append(bin_img)
                    if opts["header"]:
                        packed.append(pack_horizontal_msb(bin_img))
                    progress = (i + 1) / n_total * (60 if (opts["gif"] or opts["png"] or opts["mp3"]) else 90)
                    self._set_progress(progress, f"處理影格 {i + 1} / {n_total}")
                    if i + 1 >= n_total:
                        break
            if opts["header"]:
                self._set_progress(65, "寫入 C header…")
                write_c_header(
                    os.path.join(out_dir, f"{name}_frames.h"),
                    name=name, width=params.target_w, height=params.target_h,
                    fps=float(fps), packed_frames=packed,
                )
            if opts["gif"]:
                self._set_progress(75, "寫入預覽 GIF…")
                write_preview_gif(
                    os.path.join(out_dir, f"{name}_preview.gif"),
                    binary_frames, fps=float(fps), scale=4,
                )
            if opts["png"]:
                self._set_progress(85, "寫入 PNG 序列…")
                write_png_sequence(
                    os.path.join(out_dir, f"{name}_png"),
                    binary_frames, scale=1,
                )
            if opts["mp3"]:
                self._set_progress(92, f"抽取 MP3 音軌（{t0:.2f}s – {t1:.2f}s）…")
                ok = extract_audio_mp3(
                    video_path,
                    os.path.join(out_dir, f"{name}_audio.mp3"),
                    t_start=t0,
                    t_end=t1,
                )
                if not ok:
                    self._set_progress(98, "音軌抽取失敗（影片可能無音軌）")
            self._set_progress(100, f"完成。輸出至：{out_dir}")
            self.after(0, lambda: messagebox.showinfo(
                "匯出完成", f"檔案已輸出至：\n{out_dir}"))
        except Exception as exc:
            err = str(exc)
            self.after(0, lambda: messagebox.showerror("匯出失敗", err))
            self._set_progress(0, f"失敗：{err}")
        finally:
            self._exporting = False
            self.after(0, lambda: self.export_btn_top.configure_state(True))

    def _set_progress(self, value, text):
        def apply():
            self.progress_var.set(value)
            self.status_var.set(text)
        self.after(0, apply)


def main():
    app = M2PApp()
    app.mainloop()


if __name__ == "__main__":
    main()
