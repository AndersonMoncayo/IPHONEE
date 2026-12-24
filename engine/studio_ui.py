from __future__ import annotations

import ctypes
import os
from pathlib import Path
import threading
import time
import tkinter as tk
from tkinter import filedialog
import webbrowser
from typing import TYPE_CHECKING, Any, Callable

import cv2
from PIL import Image, ImageTk

from config_store import DEFAULT_CONFIG, LOOK_PRESETS, RESOLUTION_PRESETS, ROOT_DIR

if TYPE_CHECKING:
    from webcam_core import FrameRelayState

BG_ROOT = "#0E0E10"
BG_SURFACE = "#18181B"
BG_CARD = "#222226"
BG_WELL = "#121214"
BG_CTRL = "#2C2C30"
BG_CTRL_HOVER = "#3A3A40"
BG_SEG_ACTIVE = "#36363B"
BLUE = "#0A84FF"
BLUE_HOVER = "#2A94FF"
GREEN = "#34C759"
AMBER = "#FF9F0A"
RED = "#FF453A"
RED_TINT = "#3A1C1C"
RED_TINT_HOVER = "#4E2323"
TEXT_PRIMARY = "#F5F5F7"
TEXT_MUTED = "#98989F"
BORDER_SUBTLE = "#2B2B30"

FONT_UI = "Segoe UI"

def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

def _draw_rounded_rect(
    cv: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, **kwargs: Any
) -> int:
    r = max(1.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return cv.create_polygon(pts, smooth=True, splinesteps=18, **kwargs)

class ApplePillButton(tk.Canvas):

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        height: int = 34,
        radius: int = 9,
        bg_idle: str = BG_CTRL,
        bg_hover: str = BG_CTRL_HOVER,
        fg: str = TEXT_PRIMARY,
        font_size: int = 9,
        bold: bool = False,
        parent_bg: str = BG_SURFACE,
        width: int | None = None,
    ) -> None:
        w = width if width is not None else max(86, len(text) * 8 + 26)
        super().__init__(
            parent,
            width=w,
            height=height,
            bg=parent_bg,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        self._text = text
        self._cmd = command
        self._h = height
        self._r = radius
        self._bg_idle = bg_idle
        self._bg_hover = bg_hover
        self._fg = fg
        self._font = (FONT_UI, font_size, "bold" if bold else "normal")
        self._hovered = False
        self._active = False
        self._active_bg = BLUE
        self._active_fg = "#FFFFFF"

        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", lambda _e: self._cmd())

    def set_active(self, active: bool, active_bg: str = BLUE, active_fg: str = "#FFFFFF") -> None:
        if (
            self._active != active
            or self._active_bg != active_bg
            or self._active_fg != active_fg
        ):
            self._active = active
            self._active_bg = active_bg
            self._active_fg = active_fg
            self._redraw()

    def set_text(self, text: str) -> None:
        if self._text != text:
            self._text = text
            self._redraw()

    def _on_enter(self, _e: Any) -> None:
        self._hovered = True
        self._redraw()

    def _on_leave(self, _e: Any) -> None:
        self._hovered = False
        self._redraw()

    def _redraw(self) -> None:
        self.delete("all")
        w = max(20, self.winfo_width())
        h = max(20, self.winfo_height())
        if self._active:
            fill = BLUE_HOVER if (self._hovered and self._active_bg == BLUE) else self._active_bg
            fg = self._active_fg
        else:
            fill = self._bg_hover if self._hovered else self._bg_idle
            fg = self._fg
        _draw_rounded_rect(self, 1, 1, w - 1, h - 1, self._r, fill=fill, outline="")
        self.create_text(w / 2, h / 2, text=self._text, fill=fg, font=self._font)

class AppleSegmentedControl(tk.Canvas):

    def __init__(
        self,
        parent: tk.Widget,
        options: list[tuple[Any, str]],
        on_select: Callable[[Any], None],
        height: int = 34,
        parent_bg: str = BG_CARD,
        well_bg: str = BG_WELL,
        active_bg: str = BG_SEG_ACTIVE,
        font_size: int = 9,
    ) -> None:
        super().__init__(
            parent,
            height=height,
            bg=parent_bg,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        self._items = options
        self._on_select = on_select
        self._well_bg = well_bg
        self._active_bg = active_bg
        self._font = (FONT_UI, font_size)
        self._font_bold = (FONT_UI, font_size, "bold")
        self._selected = options[0][0] if options else None
        self._hover_idx = -1

        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    def set_value(self, value: Any) -> None:
        if self._selected != value:
            self._selected = value
            self._redraw()

    def _idx_from_x(self, x: float) -> int:
        w = max(1, self.winfo_width())
        n = max(1, len(self._items))
        return max(0, min(n - 1, int((x / w) * n)))

    def _on_motion(self, e: tk.Event[Any]) -> None:
        idx = self._idx_from_x(e.x)
        if idx != self._hover_idx:
            self._hover_idx = idx
            self._redraw()

    def _on_leave(self, _e: Any) -> None:
        self._hover_idx = -1
        self._redraw()

    def _on_click(self, e: tk.Event[Any]) -> None:
        if not self._items:
            return
        idx = self._idx_from_x(e.x)
        val = self._items[idx][0]
        self._selected = val
        self._redraw()
        self._on_select(val)

    def _redraw(self) -> None:
        self.delete("all")
        w = max(40, self.winfo_width())
        h = max(22, self.winfo_height())
        _draw_rounded_rect(self, 1, 1, w - 1, h - 1, 10, fill=self._well_bg, outline="")

        n = len(self._items)
        if n == 0:
            return
        pad = 3
        seg_w = (w - pad * 2) / n
        for idx, (val, label) in enumerate(self._items):
            sx1 = pad + idx * seg_w + 1
            sx2 = pad + (idx + 1) * seg_w - 1
            sy1 = pad
            sy2 = h - pad
            is_sel = val == self._selected
            if is_sel:
                _draw_rounded_rect(self, sx1, sy1, sx2, sy2, 7, fill=self._active_bg, outline="")
                fg = "#FFFFFF"
                font = self._font_bold
            else:
                if idx == self._hover_idx:
                    _draw_rounded_rect(self, sx1, sy1, sx2, sy2, 7, fill="#1E1E22", outline="")
                fg = TEXT_MUTED
                font = self._font
            self.create_text((sx1 + sx2) / 2, h / 2, text=label, fill=fg, font=font)

class AppleSwitch(tk.Canvas):

    def __init__(
        self,
        parent: tk.Widget,
        on_toggle: Callable[[bool], None],
        on_color: str = GREEN,
        parent_bg: str = BG_CARD,
    ) -> None:
        super().__init__(
            parent,
            width=44,
            height=24,
            bg=parent_bg,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        self._on = False
        self._on_color = on_color
        self._on_toggle = on_toggle
        self.bind("<Button-1>", self._click)
        self._redraw()

    def set_value(self, state_on: bool) -> None:
        b = bool(state_on)
        if self._on != b:
            self._on = b
            self._redraw()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.config(cursor="hand2" if self._enabled else "arrow")
        self._redraw()

    def _click(self, _e: Any) -> None:
        if not getattr(self, "_enabled", True):
            return
        self._on = not self._on
        self._redraw()
        self._on_toggle(self._on)

    def _redraw(self) -> None:
        self.delete("all")
        enabled = getattr(self, "_enabled", True)
        if not enabled:
            fill = "#242426"
            knob_fill = "#505054"
        else:
            fill = self._on_color if self._on else "#39393D"
            knob_fill = "#FFFFFF"
        _draw_rounded_rect(self, 1, 1, 43, 23, 11, fill=fill, outline="")
        kx = 22 if self._on else 3
        self.create_oval(kx, 3, kx + 18, 21, fill=knob_fill, outline="")

class AppleBatteryPill(tk.Canvas):

    def __init__(self, parent: tk.Widget, parent_bg: str = BG_SURFACE) -> None:
        super().__init__(
            parent,
            width=184,
            height=30,
            bg=parent_bg,
            bd=0,
            highlightthickness=0,
        )
        self._level: int | None = None
        self._charging: bool = False
        self._temp_c: float | None = None
        self._thermal_state: str = "unknown"
        self._redraw()

    def update_telemetry(
        self,
        level: int | None,
        charging: bool,
        temp_c: float | None,
        thermal_state: str,
    ) -> None:
        if (
            self._level != level
            or self._charging != charging
            or self._temp_c != temp_c
            or self._thermal_state != thermal_state
        ):
            self._level = level
            self._charging = charging
            self._temp_c = temp_c
            self._thermal_state = thermal_state
            self._redraw()

    def _redraw(self) -> None:
        self.delete("all")
        w = max(184, self.winfo_width())
        h = max(28, self.winfo_height())

        if self._level is None:
            self.create_text(
                10,
                h / 2,
                text="Bateria: --",
                fill=TEXT_MUTED,
                font=(FONT_UI, 9),
                anchor="w",
            )
            return

        bx, by = 4, int(h / 2 - 7)
        bw, bh = 28, 14
        _draw_rounded_rect(self, bx, by, bx + bw, by + bh, 3.5, fill=BG_WELL, outline=BORDER_SUBTLE)
        self.create_rectangle(bx + bw + 1, by + 4, bx + bw + 3, by + bh - 4, fill=BORDER_SUBTLE, outline="")

        pct = max(0, min(100, int(self._level)))
        fill_w = max(2, int((bw - 4) * (pct / 100.0)))

        if self._charging:
            fill_color = GREEN
        elif pct > 50:
            fill_color = GREEN
        elif pct >= 20:
            fill_color = AMBER
        else:
            fill_color = RED

        _draw_rounded_rect(self, bx + 2, by + 2, bx + 2 + fill_w, by + bh - 2, 2.0, fill=fill_color, outline="")

        chg_txt = " +" if self._charging else ""
        txt = f"{pct}%{chg_txt}"
        tx = bx + bw + 8
        self.create_text(
            tx,
            h / 2,
            text=txt,
            fill=GREEN if self._charging else TEXT_PRIMARY,
            font=(FONT_UI, 9, "bold" if self._charging else "normal"),
            anchor="w",
        )

        if self._temp_c is not None:
            th_str = f"{self._temp_c:.1f} C"
            if self._thermal_state == "hot":
                th_bg = RED_TINT
                th_fg = RED
            elif self._thermal_state == "warm":
                th_bg = "#3A2E1C"
                th_fg = AMBER
            else:
                th_bg = "#162E20"
                th_fg = GREEN

            th_w = 56
            th_x2 = w - 6
            th_x1 = th_x2 - th_w
            _draw_rounded_rect(self, th_x1, by - 1, th_x2, by + bh + 1, 5.0, fill=th_bg, outline="")
            self.create_text(
                (th_x1 + th_x2) / 2,
                h / 2,
                text=th_str,
                fill=th_fg,
                font=(FONT_UI, 8, "bold"),
            )

class AppleStereoVUMeter(tk.Canvas):

    def __init__(self, parent: tk.Widget, width: int = 240, height: int = 26, parent_bg: str = BG_SURFACE) -> None:
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=parent_bg,
            bd=0,
            highlightthickness=0,
        )
        self._l_db: float = -60.0
        self._r_db: float = -60.0
        self._l_peak: float = -60.0
        self._r_peak: float = -60.0
        self._clipped: bool = False
        self._active: bool = False
        self._muted: bool = False
        self._redraw()

    def update_levels(self, audio_stats: dict[str, Any]) -> None:
        self._active = bool(audio_stats.get("active", False))
        self._l_db = float(audio_stats.get("left_dbfs", -60.0))
        self._r_db = float(audio_stats.get("right_dbfs", -60.0))
        self._l_peak = float(audio_stats.get("left_peak", -60.0))
        self._r_peak = float(audio_stats.get("right_peak", -60.0))
        self._clipped = bool(audio_stats.get("clipping", False))
        self._muted = bool(audio_stats.get("muted", False))
        self._redraw()

    def _redraw(self) -> None:
        self.delete("all")
        w = max(40, self.winfo_width())
        h = max(20, self.winfo_height())

        self.create_text(6, 6, text="L", fill=TEXT_MUTED, font=(FONT_UI, 7, "bold"), anchor="w")
        self.create_text(6, h - 7, text="R", fill=TEXT_MUTED, font=(FONT_UI, 7, "bold"), anchor="w")

        bar_x1 = 18
        bar_x2 = w - 68
        bar_w = max(10, bar_x2 - bar_x1)

        def db_to_x(db: float) -> float:
            ratio = max(0.0, min(1.0, (db + 60.0) / 60.0))
            return bar_x1 + ratio * bar_w

        _draw_rounded_rect(self, bar_x1, 3, bar_x2, 9, 3, fill=BG_WELL, outline="")
        _draw_rounded_rect(self, bar_x1, h - 11, bar_x2, h - 5, 3, fill=BG_WELL, outline="")

        if self._muted:
            self.create_text((bar_x1 + bar_x2) / 2, h / 2, text="AUDIO MUTE", fill=AMBER, font=(FONT_UI, 8, "bold"))
            return

        lx = db_to_x(self._l_db)
        if lx > bar_x1 + 1:
            col = RED if self._l_db >= -2.0 else (AMBER if self._l_db >= -12.0 else GREEN)
            _draw_rounded_rect(self, bar_x1, 3, lx, 9, 2.5, fill=col, outline="")

        rx = db_to_x(self._r_db)
        if rx > bar_x1 + 1:
            col = RED if self._r_db >= -2.0 else (AMBER if self._r_db >= -12.0 else GREEN)
            _draw_rounded_rect(self, bar_x1, h - 11, rx, h - 5, 2.5, fill=col, outline="")

        l_px = db_to_x(self._l_peak)
        r_px = db_to_x(self._r_peak)
        self.create_line(l_px, 2, l_px, 10, fill="#FFFFFF", width=1)
        self.create_line(r_px, h - 12, r_px, h - 4, fill="#FFFFFF", width=1)

        pk_max = max(self._l_peak, self._r_peak)
        pk_txt = f"{pk_max:+.0f} dB" if pk_max > -59.0 else "-inf"
        self.create_text(w - 60, h / 2, text=pk_txt, fill=TEXT_MUTED, font=(FONT_UI, 8), anchor="w")

        clip_bg = RED if self._clipped else "#331818"
        clip_fg = "#FFFFFF" if self._clipped else "#662222"
        _draw_rounded_rect(self, w - 20, 4, w - 4, h - 4, 3, fill=clip_bg, outline="")
        self.create_text(w - 12, h / 2, text="CLIP", fill=clip_fg, font=(FONT_UI, 6, "bold"))

class AppleSliderRow(tk.Frame):

    def __init__(
        self,
        parent: tk.Widget,
        label: str,
        lo: float,
        hi: float,
        default: float,
        step: float,
        fmt: str,
        bipolar: bool,
        on_change: Callable[[float], None],
    ) -> None:
        super().__init__(parent, bg=BG_CARD, bd=0, highlightthickness=0)
        self._lo = float(lo)
        self._hi = float(hi)
        self._default = float(default)
        self._step = float(step)
        self._fmt = fmt
        self._bipolar = bipolar
        self._on_change = on_change
        self._val = float(default)
        self._dragging = False
        self._last_sent_ts = 0.0

        top = tk.Frame(self, bg=BG_CARD)
        top.pack(fill="x")
        lbl_w = tk.Label(top, text=label, bg=BG_CARD, fg=TEXT_PRIMARY, font=(FONT_UI, 9), anchor="w")
        lbl_w.pack(side="left")
        self._val_lbl = tk.Label(
            top, text=self._fmt.format(self._val), bg=BG_CARD, fg=TEXT_MUTED, font=(FONT_UI, 9), anchor="e"
        )
        self._val_lbl.pack(side="right")

        self._bar = tk.Canvas(self, height=22, bg=BG_CARD, bd=0, highlightthickness=0, cursor="hand2")
        self._bar.pack(fill="x", pady=(1, 4))

        self._bar.bind("<Configure>", lambda _e: self._redraw())
        self._bar.bind("<Button-1>", self._on_press)
        self._bar.bind("<B1-Motion>", self._on_drag)
        self._bar.bind("<ButtonRelease-1>", self._on_release)
        self._bar.bind("<Double-Button-1>", self._on_reset)
        lbl_w.bind("<Double-Button-1>", self._on_reset)
        self._val_lbl.bind("<Double-Button-1>", self._on_reset)

    def set_value(self, value: float) -> None:
        if self._dragging:
            return
        clamped = max(self._lo, min(self._hi, float(value)))
        if abs(clamped - self._val) > 1e-5:
            self._val = clamped
            self._val_lbl.configure(text=self._fmt.format(self._val))
            self._redraw()

    def _x_to_val(self, x: float) -> float:
        w = max(40, self._bar.winfo_width())
        pad = 9.0
        usable = max(1.0, w - pad * 2)
        ratio = max(0.0, min(1.0, (x - pad) / usable))
        raw = self._lo + ratio * (self._hi - self._lo)
        snapped = round(raw / self._step) * self._step
        return max(self._lo, min(self._hi, round(snapped, 4)))

    def _on_press(self, e: tk.Event[Any]) -> None:
        self._dragging = True
        self._apply_pointer(e.x, force=True)

    def _on_drag(self, e: tk.Event[Any]) -> None:
        self._apply_pointer(e.x, force=False)

    def _on_release(self, e: tk.Event[Any]) -> None:
        self._dragging = False
        self._apply_pointer(e.x, force=True)

    def _on_reset(self, _e: Any) -> None:
        self._dragging = False
        self._val = self._default
        self._val_lbl.configure(text=self._fmt.format(self._val))
        self._redraw()
        self._on_change(self._val)

    def _apply_pointer(self, x: float, force: bool) -> None:
        nv = self._x_to_val(x)
        if abs(nv - self._val) > 1e-5 or force:
            self._val = nv
            self._val_lbl.configure(text=self._fmt.format(self._val))
            self._redraw()
            now = time.monotonic()
            if force or (now - self._last_sent_ts) >= 0.045:
                self._last_sent_ts = now
                self._on_change(self._val)

    def _redraw(self) -> None:
        c = self._bar
        c.delete("all")
        w = max(40, c.winfo_width())
        h = max(18, c.winfo_height())
        pad = 9.0
        cy = h / 2.0
        usable = max(1.0, w - pad * 2)

        _draw_rounded_rect(c, pad, cy - 2.0, w - pad, cy + 2.0, 2.0, fill="#34343A", outline="")
        ratio = (self._val - self._lo) / max(1e-6, self._hi - self._lo)
        kx = pad + ratio * usable

        if self._bipolar:
            zero_ratio = (self._default - self._lo) / max(1e-6, self._hi - self._lo)
            zx = pad + zero_ratio * usable
            fx1, fx2 = min(zx, kx), max(zx, kx)
            if fx2 - fx1 >= 2.0:
                _draw_rounded_rect(c, fx1, cy - 2.0, fx2, cy + 2.0, 2.0, fill=BLUE, outline="")
        else:
            if kx - pad >= 2.0:
                _draw_rounded_rect(c, pad, cy - 2.0, kx, cy + 2.0, 2.0, fill=BLUE, outline="")

        c.create_oval(kx - 7, cy - 7, kx + 7, cy + 7, fill="#FFFFFF", outline="#18181B", width=1)

class AppleScrollableFrame(tk.Frame):

    def __init__(self, parent: tk.Widget, bg: str = BG_SURFACE, **kwargs: Any) -> None:
        super().__init__(parent, bg=bg, bd=0, highlightthickness=0, **kwargs)
        self._canvas = tk.Canvas(self, bg=bg, bd=0, highlightthickness=0)
        self._scroll = tk.Frame(self._canvas, bg=bg, bd=0)
        self._canvas_win = self._canvas.create_window((0, 0), window=self._scroll, anchor="nw")

        self._canvas.pack(side="left", fill="both", expand=True)
        self._scroll.bind("<Configure>", lambda _e: self._canvas.configure(scrollregion=self._canvas.bbox("all")))
        self._canvas.bind("<Configure>", lambda e: self._canvas.itemconfig(self._canvas_win, width=e.width))

        def _on_wheel(e: tk.Event[Any]) -> None:
            if self._canvas.winfo_height() < self._scroll.winfo_height():
                self._canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")

        self.bind("<MouseWheel>", _on_wheel)
        self._canvas.bind("<MouseWheel>", _on_wheel)
        self._scroll.bind("<MouseWheel>", _on_wheel)

    @property
    def content(self) -> tk.Frame:
        return self._scroll

def run_studio_gui(
    state: FrameRelayState,
    https_urls: list[str],
    preview_port: int,
    stop_event: threading.Event,
) -> None:
    _enable_dpi_awareness()

    root = tk.Tk()
    root.title("iPhone Studio Camera • by Moncayo")
    root.configure(bg=BG_ROOT)
    root.geometry("1360x800")
    root.minsize(1020, 640)

    focus_marker: dict[str, Any] = {"nx": 0.5, "ny": 0.5, "until": 0.0}
    last_render_seq = -1
    last_canvas_size = (0, 0)
    last_photo: ImageTk.PhotoImage | None = None
    last_draw_rect = (0, 0, 1, 1)
    qr_popup: tk.Toplevel | None = None
    active_tab = "imagen"
    zoom_active = False
    zoom_center = [0.5, 0.5]
    is_fullscreen = False

    def on_close() -> None:
        stop_event.set()
        try:
            root.destroy()
        except Exception:
            pass

    root.protocol("WM_DELETE_WINDOW", on_close)

    header = tk.Frame(root, bg=BG_SURFACE, height=56, bd=0, highlightthickness=0)
    header.pack(side="top", fill="x")
    header.pack_propagate(False)
    tk.Frame(root, bg=BORDER_SUBTLE, height=1).pack(side="top", fill="x")

    left_head = tk.Frame(header, bg=BG_SURFACE)
    left_head.pack(side="left", padx=18, fill="y")

    def do_toggle_on_air() -> None:
        val = state.toggle_on_air()
        tally_btn.set_active(val, active_bg=RED, active_fg="#FFFFFF")
        tally_btn.set_text("EN EL AIRE [SPACE]" if val else "STANDBY [SPACE]")
        canvas_frame.configure(
            highlightbackground=RED if val else BORDER_SUBTLE,
            highlightthickness=2 if val else 1,
        )
        toast_var.set("ESTADO: EN EL AIRE (Transmitiendo a OBS)" if val else "ESTADO: STANDBY (En espera)")

    tally_btn = ApplePillButton(
        left_head,
        "STANDBY [SPACE]",
        do_toggle_on_air,
        width=134,
        height=32,
        bold=True,
    )
    tally_btn.pack(side="left", padx=(0, 10), pady=12)

    status_dot = tk.Canvas(left_head, width=10, height=10, bg=BG_SURFACE, bd=0, highlightthickness=0)
    status_dot.pack(side="left", padx=(0, 6), pady=23)
    dot_item = status_dot.create_oval(1, 1, 9, 9, fill=AMBER, outline="")

    status_var = tk.StringVar(value="Iniciando camara...")
    tk.Label(
        left_head,
        textvariable=status_var,
        bg=BG_SURFACE,
        fg=TEXT_PRIMARY,
        font=(FONT_UI, 10, "bold"),
        anchor="w",
    ).pack(side="left", padx=(0, 10))

    metrics_var = tk.StringVar(value="2560 x 1440  |  30 fps  |  OBS listo")
    tk.Label(
        left_head,
        textvariable=metrics_var,
        bg=BG_SURFACE,
        fg=TEXT_MUTED,
        font=(FONT_UI, 9),
        anchor="w",
    ).pack(side="left", padx=(0, 12))

    battery_pill = AppleBatteryPill(left_head)
    battery_pill.pack(side="left", padx=(0, 8), pady=13)

    right_head = tk.Frame(header, bg=BG_SURFACE)
    right_head.pack(side="right", padx=16, fill="y")

    def do_snapshot() -> None:
        snap = state.capture_snapshot()
        toast_var.set(f"Foto guardada en captures/{snap.name}")

    def do_toggle_record() -> None:
        if state.recorder.is_recording:
            res = state.stop_cinema_recording()
            last = res.get("last", {})
            fname = last.get("filename", "")
            sz = last.get("size_mb", 0.0)
            frames = last.get("frames", 0)
            toast_var.set(f"Grabacion guardada: {fname} ({sz:.1f} MB, {frames} frames)")
            btn_rec.set_text("REC NVENC")
            btn_rec.set_active(False)
        else:
            res = state.start_cinema_recording()
            if res.get("ok"):
                codec = res.get("codec", "hevc_nvenc")
                br = res.get("bitrate_mbps", 50)
                toast_var.set(f"Grabando Cinema ({codec} {br} Mbps) -> captures/recordings/")
                btn_rec.set_active(True, active_bg=RED, active_fg="#FFFFFF")
                btn_rec.set_text("REC 00:00")
            else:
                toast_var.set(f"Error al iniciar grabacion: {res.get('error', 'desconocido')}")

    def do_copy_obs() -> None:
        url = f"http://127.0.0.1:{preview_port}/stream.mjpg"
        root.clipboard_clear()
        root.clipboard_append(url)
        toast_var.set(f"Enlace OBS copiado: {url}")

    def do_open_web() -> None:
        webbrowser.open(f"http://127.0.0.1:{preview_port}/")

    def do_reconnect_usb() -> None:
        state.request_usb_reconnect()
        toast_var.set("Reiniciando enlace USB con el iPhone...")

    def do_show_qr() -> None:
        nonlocal qr_popup
        if not https_urls:
            toast_var.set("Modo Safari inactivo")
            return
        if qr_popup is not None and qr_popup.winfo_exists():
            qr_popup.lift()
            return
        qr_popup = tk.Toplevel(root)
        qr_popup.title("Conectar iPhone sin cable (Safari)")
        qr_popup.configure(bg=BG_SURFACE)
        qr_popup.geometry("380x440")
        qr_popup.resizable(False, False)
        tk.Label(
            qr_popup,
            text="Escanea el QR con la Camara del iPhone",
            bg=BG_SURFACE,
            fg=TEXT_PRIMARY,
            font=(FONT_UI, 11, "bold"),
        ).pack(pady=(18, 10))
        qr_bgr = state.get_qr_bgr()
        if qr_bgr is not None:
            qr_rgb = cv2.cvtColor(qr_bgr, cv2.COLOR_BGR2RGB)
            qr_pil = Image.fromarray(qr_rgb).resize((250, 250), Image.Resampling.NEAREST)
            qr_img = ImageTk.PhotoImage(qr_pil)
            lbl = tk.Label(qr_popup, image=qr_img, bg=BG_SURFACE, bd=0)
            lbl._qr_img = qr_img
            lbl.pack(pady=8)
        url_entry = tk.Entry(
            qr_popup,
            bg=BG_WELL,
            fg="#64D2FF",
            relief="flat",
            bd=8,
            justify="center",
            font=("Consolas", 10),
        )
        url_entry.insert(0, https_urls[0])
        url_entry.configure(state="readonly")
        url_entry.pack(fill="x", padx=24, pady=8)
        tk.Label(
            qr_popup,
            text=f"Certificado CA opcional: {https_urls[0]}ca.cer",
            bg=BG_SURFACE,
            fg=TEXT_MUTED,
            font=(FONT_UI, 8),
        ).pack(pady=(2, 12))

    def toggle_zoom() -> None:
        nonlocal zoom_active
        zoom_active = not zoom_active
        btn_zoom.set_text("Lupa 100% [ACTIVA]" if zoom_active else "Lupa 100% [Z]")
        btn_zoom.set_active(zoom_active, active_bg=AMBER)
        if zoom_active:
            toast_var.set("Lupa 100% (Pixel a Pixel): 1 pixel del sensor = 1 pixel del monitor (Clic para mover)")
        else:
            toast_var.set("Vista completa normal restaurada")

    def toggle_fullscreen(event: Any = None) -> None:
        nonlocal is_fullscreen
        is_fullscreen = not is_fullscreen
        root.attributes("-fullscreen", is_fullscreen)
        if is_fullscreen:
            inspector.pack_forget()
            header.pack_forget()
            toast_bar.pack_forget()
            canvas_frame.pack_configure(padx=0, pady=0)
            toast_var.set("Pantalla Completa activa | Presiona F11 o Esc para salir")
        else:
            canvas_frame.pack_configure(padx=(16, 10), pady=(16, 8))
            toast_bar.pack(side="bottom", fill="x", padx=(16, 10), pady=(0, 14))
            header.pack(side="top", fill="x", before=body)
            inspector.pack(side="right", fill="y", padx=(4, 16), pady=(16, 14))

    def exit_fullscreen(event: Any = None) -> None:
        nonlocal is_fullscreen
        if is_fullscreen:
            toggle_fullscreen()

    ApplePillButton(
        right_head, "Capturar", do_snapshot, bg_idle=BLUE, bg_hover=BLUE_HOVER, bold=True, width=92
    ).pack(side="right", padx=(6, 0), pady=11)
    btn_rec = ApplePillButton(
        right_head, "REC NVENC", do_toggle_record, bg_idle=RED_TINT, bg_hover=RED_TINT_HOVER, fg=RED, bold=True, width=106
    )
    btn_rec.pack(side="right", padx=6, pady=11)
    ApplePillButton(
        right_head, "Reconectar USB", do_reconnect_usb, width=118
    ).pack(side="right", padx=6, pady=11)
    ApplePillButton(
        right_head, "Panel Web", do_open_web, width=92
    ).pack(side="right", padx=6, pady=11)
    ApplePillButton(
        right_head, "Copiar OBS", do_copy_obs, width=96
    ).pack(side="right", padx=6, pady=11)
    btn_zoom = ApplePillButton(
        right_head, "Lupa 100% [Z]", toggle_zoom, width=116
    )
    btn_zoom.pack(side="right", padx=6, pady=11)
    ApplePillButton(
        right_head, "Pantalla Completa [F11]", toggle_fullscreen, width=158
    ).pack(side="right", padx=6, pady=11)
    if https_urls:
        ApplePillButton(
            right_head, "QR Safari", do_show_qr, width=88
        ).pack(side="right", padx=6, pady=11)

    body = tk.Frame(root, bg=BG_ROOT, bd=0, highlightthickness=0)
    body.pack(side="top", fill="both", expand=True)

    stage = tk.Frame(body, bg=BG_ROOT, bd=0, highlightthickness=0)
    stage.pack(side="left", fill="both", expand=True)

    canvas_frame = tk.Frame(stage, bg="#050507", bd=0, highlightthickness=1, highlightbackground=BORDER_SUBTLE)
    canvas_frame.pack(side="top", fill="both", expand=True, padx=(16, 10), pady=(16, 8))

    canvas = tk.Canvas(canvas_frame, bg="#050507", bd=0, highlightthickness=0, cursor="crosshair")
    canvas.pack(fill="both", expand=True)

    toast_bar = tk.Frame(stage, bg=BG_SURFACE, height=34, bd=0, highlightthickness=0)
    toast_bar.pack(side="bottom", fill="x", padx=(16, 10), pady=(0, 14))
    toast_bar.pack_propagate(False)

    vu_meter = AppleStereoVUMeter(toast_bar, width=220, height=26, parent_bg=BG_SURFACE)
    vu_meter.pack(side="right", padx=(6, 12), pady=4)

    toast_var = tk.StringVar(
        value=f"Toca el video para enfocar  |  OBS: 127.0.0.1:{preview_port}/stream.mjpg  |  Audio: /audio.wav"
    )
    tk.Label(
        toast_bar,
        textvariable=toast_var,
        bg=BG_SURFACE,
        fg=TEXT_MUTED,
        font=(FONT_UI, 9),
        anchor="w",
    ).pack(side="left", padx=12, fill="x", expand=True)

    def on_canvas_click(event: tk.Event[Any]) -> None:
        x0, y0, dw, dh = last_draw_rect
        if dw <= 1 or dh <= 1:
            return
        if zoom_active:
            iw = state.src_width or 3840
            ih = state.src_height or 2160
            cx = int(round(zoom_center[0] * iw))
            cy = int(round(zoom_center[1] * ih))
            x1 = max(0, min(iw - dw, cx - dw // 2))
            y1 = max(0, min(ih - dh, cy - dh // 2))
            clicked_x = x1 + max(0, min(dw, event.x - x0))
            clicked_y = y1 + max(0, min(dh, event.y - y0))
            zoom_center[0] = max(0.0, min(1.0, clicked_x / float(iw)))
            zoom_center[1] = max(0.0, min(1.0, clicked_y / float(ih)))
            state.trigger_focus(zoom_center[0], zoom_center[1], auto=True)
            toast_var.set(f"Lupa 100% centrada en ({zoom_center[0]:.2f}, {zoom_center[1]:.2f})")
        else:
            nx = min(1.0, max(0.0, (event.x - x0) / float(dw)))
            ny = min(1.0, max(0.0, (event.y - y0) / float(dh)))
            focus_marker["nx"] = nx
            focus_marker["ny"] = ny
            focus_marker["until"] = time.monotonic() + 1.15
            state.trigger_focus(nx, ny, auto=True)
            toast_var.set(f"Enfoque USB aplicado en ({nx:.2f}, {ny:.2f})")

    canvas.bind("<Button-1>", on_canvas_click)
    canvas.bind("<Double-Button-1>", lambda _e: toggle_zoom())
    root.bind("<Key-z>", lambda _e: toggle_zoom())
    root.bind("<Key-Z>", lambda _e: toggle_zoom())
    root.bind("<F11>", toggle_fullscreen)
    root.bind("<Escape>", exit_fullscreen)

    inspector = tk.Frame(
        body, bg=BG_SURFACE, width=376, bd=0, highlightthickness=1, highlightbackground=BORDER_SUBTLE
    )
    inspector.pack(side="right", fill="y", padx=(4, 16), pady=(16, 14))
    inspector.pack_propagate(False)

    tab_containers: dict[str, AppleScrollableFrame] = {
        "imagen": AppleScrollableFrame(inspector),
        "enfoque": AppleScrollableFrame(inspector),
        "formato": AppleScrollableFrame(inspector),
        "deepface": AppleScrollableFrame(inspector),
    }
    tab_frames: dict[str, tk.Frame] = {
        "imagen": tab_containers["imagen"].content,
        "enfoque": tab_containers["enfoque"].content,
        "formato": tab_containers["formato"].content,
        "deepface": tab_containers["deepface"].content,
    }

    def _select_tab(tab_id: str) -> None:
        nonlocal active_tab
        active_tab = tab_id
        for tid, cont in tab_containers.items():
            if tid == tab_id:
                cont.pack(fill="both", expand=True, padx=4, pady=(4, 14))
            else:
                cont.pack_forget()

    tab_seg = AppleSegmentedControl(
        inspector,
        [("imagen", "Imagen"), ("enfoque", "Enfoque"), ("formato", "Formato"), ("deepface", "DeepFace IA")],
        _select_tab,
        height=36,
        parent_bg=BG_SURFACE,
        well_bg=BG_WELL,
        active_bg=BG_SEG_ACTIVE,
        font_size=8,
    )
    tab_seg.pack(fill="x", padx=14, pady=(14, 10))
    tab_seg.set_value("imagen")

    def _card(parent: tk.Widget, title: str, pad_bottom: int = 10) -> tk.Frame:
        c = tk.Frame(parent, bg=BG_CARD, bd=0, highlightthickness=0)
        c.pack(fill="x", pady=(0, pad_bottom))
        tk.Label(
            c,
            text=title,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            font=(FONT_UI, 10, "bold"),
            anchor="w",
        ).pack(fill="x", padx=14, pady=(12, 8))
        return c

    def _update_cfg(**kwargs: Any) -> None:
        state.update_config(**kwargs)
        _sync_ui_from_config()

    def _apply_look(values: dict[str, Any]) -> None:
        state.update_config(**values)
        _sync_ui_from_config()
        toast_var.set("Estilo de imagen aplicado")

    t_img = tab_frames["imagen"]
    c_looks = _card(t_img, "Estilos Rapidos")
    look_bar = AppleSegmentedControl(
        c_looks,
        [(p["id"], p["label"]) for p in LOOK_PRESETS],
        lambda pid: _apply_look(next(x["values"] for x in LOOK_PRESETS if x["id"] == pid)),
        height=32,
        parent_bg=BG_CARD,
        well_bg=BG_WELL,
        active_bg=BLUE,
        font_size=8,
    )
    look_bar.pack(fill="x", padx=14, pady=(0, 12))

    c_tone = _card(t_img, "Apertura, Luz y Color  (Doble clic para neutros)")
    slider_rows: dict[str, AppleSliderRow] = {}
    slider_specs: list[tuple[str, str, float, float, float, str, bool]] = [
        ("exposure_ev", "Apertura / Luz", -2.0, 2.0, 0.05, "{:+.2f} EV", True),
        ("brightness", "Brillo", -50.0, 50.0, 1.0, "{:+.0f}", True),
        ("contrast", "Contraste", 0.50, 2.00, 0.02, "{:.2f}", False),
        ("gain", "Sombras / Ganancia", 0.50, 2.00, 0.02, "{:.2f}", False),
        ("gamma", "Gamma", 0.50, 2.20, 0.05, "{:.2f}", False),
        ("saturation", "Color (Saturacion)", 0.00, 2.00, 0.02, "{:.2f}", False),
        ("temperature", "Calidez", -50.0, 50.0, 1.0, "{:+.0f}", True),
        ("sharpness", "Nitidez de Bordes", 0.00, 2.00, 0.05, "{:.2f}", False),
        ("clarity", "Textura y Poros (Micro-contraste)", 0.00, 2.00, 0.05, "{:.2f}", False),
    ]
    for key, label, lo, hi, step, fmt, bipolar in slider_specs:
        sr = AppleSliderRow(
            c_tone,
            label=label,
            lo=lo,
            hi=hi,
            default=float(DEFAULT_CONFIG[key]),
            step=step,
            fmt=fmt,
            bipolar=bipolar,
            on_change=lambda v, k=key: state.update_config(**{k: int(round(v)) if k in ("brightness", "temperature") else round(v, 2)}),
        )
        sr.pack(fill="x", padx=14)
        slider_rows[key] = sr
    tk.Frame(c_tone, bg=BG_CARD, height=8).pack()

    c_cinema = _card(t_img, "Cinema Pro (Sony / iPhone Pro / LUT .cube)")

    def _select_cinema_profile(pid: str) -> None:
        state.update_config(cinema_profile=pid)
        _sync_ui_from_config()
        toast_var.set(f"Perfil Cinema: {pid}")

    cine_seg_1 = AppleSegmentedControl(
        c_cinema,
        [("off", "Off"), ("sony_scinetone", "Sony S-Cine"), ("sony_slog3", "S-Log3")],
        _select_cinema_profile,
        height=30,
        parent_bg=BG_CARD,
        well_bg=BG_WELL,
        active_bg=BLUE,
        font_size=8,
    )
    cine_seg_1.pack(fill="x", padx=14, pady=(0, 4))

    cine_seg_2 = AppleSegmentedControl(
        c_cinema,
        [("iphone_pro", "iPhone Pro"), ("kodak_2383", "Kodak 2383"), ("lowlight_clean", "Poca Luz")],
        _select_cinema_profile,
        height=30,
        parent_bg=BG_CARD,
        well_bg=BG_WELL,
        active_bg=BLUE,
        font_size=8,
    )
    cine_seg_2.pack(fill="x", padx=14, pady=(0, 8))

    lut_name_var = tk.StringVar(value="LUT externa: ninguna")
    tk.Label(
        c_cinema,
        textvariable=lut_name_var,
        bg=BG_CARD,
        fg=TEXT_MUTED,
        font=(FONT_UI, 8),
        anchor="w",
    ).pack(fill="x", padx=14, pady=(0, 4))

    def _pick_cube_lut() -> None:
        luts_dir = ROOT_DIR / "luts"
        luts_dir.mkdir(parents=True, exist_ok=True)
        path = filedialog.askopenfilename(
            title="Seleccionar LUT 3D (.cube)",
            initialdir=str(luts_dir),
            filetypes=[("3D LUT (.cube)", "*.cube"), ("Todos", "*.*")],
        )
        if path:
            state.update_config(lut_path=path)
            _sync_ui_from_config()
            toast_var.set(f"LUT 3D cargada: {Path(path).name}")

    def _clear_cube_lut() -> None:
        state.update_config(lut_path="")
        _sync_ui_from_config()
        toast_var.set("LUT 3D externa quitada")

    row_lut_btns = tk.Frame(c_cinema, bg=BG_CARD)
    row_lut_btns.pack(fill="x", padx=14, pady=(0, 8))
    ApplePillButton(
        row_lut_btns, "Cargar LUT .cube", _pick_cube_lut, parent_bg=BG_CARD, height=28, font_size=8
    ).pack(side="left", expand=True, fill="x", padx=(0, 4))
    ApplePillButton(
        row_lut_btns, "Quitar LUT", _clear_cube_lut, parent_bg=BG_CARD, height=28, font_size=8
    ).pack(side="left", expand=True, fill="x", padx=(4, 0))

    cinema_slider_specs: list[tuple[str, str, float, float, float, str, bool]] = [
        ("lut_strength", "Intensidad LUT", 0.0, 1.0, 0.05, "{:.2f}", False),
        ("filmic_rolloff", "ACES Filmic Roll-off", 0.0, 1.0, 0.05, "{:.2f}", False),
        ("shadows", "Recuperar Sombras", -1.0, 1.0, 0.05, "{:+.2f}", True),
        ("highlights", "Altas Luces", -1.0, 1.0, 0.05, "{:+.2f}", True),
        ("vibrance", "Vibrance Piel", 0.0, 2.0, 0.05, "{:.2f}", False),
        ("denoise", "Denoise Poca Luz", 0.0, 1.0, 0.05, "{:.2f}", False),
        ("halation", "Halation Cine", 0.0, 1.0, 0.05, "{:.2f}", False),
        ("film_grain", "Grano Filmico", 0.0, 1.0, 0.05, "{:.2f}", False),
    ]
    for key, label, lo, hi, step, fmt, bipolar in cinema_slider_specs:
        sr = AppleSliderRow(
            c_cinema,
            label=label,
            lo=lo,
            hi=hi,
            default=float(DEFAULT_CONFIG[key]),
            step=step,
            fmt=fmt,
            bipolar=bipolar,
            on_change=lambda v, k=key: state.update_config(**{k: round(v, 2)}),
        )
        sr.pack(fill="x", padx=14)
        slider_rows[key] = sr
    tk.Frame(c_cinema, bg=BG_CARD, height=8).pack()

    c_scopes = _card(t_img, "Monitoreo Cinema (Solo Vista Previa)")
    scope_seg = AppleSegmentedControl(
        c_scopes,
        [
            ("off", "Off"),
            ("zebras", "Zebras"),
            ("peaking", "Peaking"),
            ("false_color", "False"),
            ("histogram", "Histo"),
        ],
        lambda sm: (state.update_config(scope_mode=sm), toast_var.set(f"Scope preview: {sm}")),
        height=30,
        parent_bg=BG_CARD,
        well_bg=BG_WELL,
        active_bg=AMBER,
        font_size=8,
    )
    scope_seg.pack(fill="x", padx=14, pady=(0, 10))
    tk.Label(
        c_scopes,
        text="Los scopes solo se ven en esta ventana; OBS y NVENC salen limpios.",
        bg=BG_CARD,
        fg=TEXT_MUTED,
        font=(FONT_UI, 7),
        anchor="w",
    ).pack(fill="x", padx=14, pady=(0, 10))

    t_foc = tab_frames["enfoque"]

    c_hw = _card(t_foc, "Control de Hardware iPhone (USB Directo)")

    row_hw_btns = tk.Frame(c_hw, bg=BG_CARD)
    row_hw_btns.pack(fill="x", padx=14, pady=(0, 10))

    def do_toggle_torch() -> None:
        state.toggle_torch()
        cur_t = bool(state.get_config().get("torch", False))
        btn_torch.set_active(cur_t, active_bg=AMBER, active_fg="#000000")
        toast_var.set("Linterna LED: ACTIVADA" if cur_t else "Linterna LED: APAGADA")

    def do_flip_cam() -> None:
        state.flip_camera()
        toast_var.set("Camara conmutada (Frontal / Trasera)")

    def do_toggle_mic() -> None:
        is_muted = state.audio_engine.toggle_mute()
        btn_mic.set_active(not is_muted, active_bg=GREEN, active_fg="#000000")
        toast_var.set("Microfono iPhone: SILENCIADO" if is_muted else "Microfono iPhone: ACTIVO")

    btn_torch = ApplePillButton(
        row_hw_btns, "Linterna LED", do_toggle_torch, parent_bg=BG_CARD, height=32, font_size=8
    )
    btn_torch.pack(side="left", expand=True, fill="x", padx=(0, 4))

    btn_flip = ApplePillButton(
        row_hw_btns, "Voltear Camara", do_flip_cam, parent_bg=BG_CARD, height=32, font_size=8
    )
    btn_flip.pack(side="left", expand=True, fill="x", padx=(4, 4))

    btn_mic = ApplePillButton(
        row_hw_btns, "Microfono", do_toggle_mic, parent_bg=BG_CARD, height=32, font_size=8
    )
    btn_mic.pack(side="left", expand=True, fill="x", padx=(4, 0))

    tk.Label(c_hw, text="Lente Optico", bg=BG_CARD, fg=TEXT_MUTED, font=(FONT_UI, 8)).pack(fill="x", padx=14, pady=(0, 4))
    lens_seg = AppleSegmentedControl(
        c_hw,
        [(0, "1x Principal"), (1, "Tele / Front"), (2, "0.5x Ultra Wide")],
        lambda l_idx: (state.set_camera_lens(int(l_idx)), toast_var.set(f"Lente seleccionado: {l_idx}")),
        height=30,
        parent_bg=BG_CARD,
        well_bg=BG_WELL,
        active_bg=BLUE,
        font_size=8,
    )
    lens_seg.pack(fill="x", padx=14, pady=(0, 10))

    hw_zoom_row = AppleSliderRow(
        c_hw,
        label="Zoom de Sensor (Hardware)",
        lo=1.0,
        hi=5.0,
        default=1.0,
        step=0.1,
        fmt="{:.1f}x",
        bipolar=False,
        on_change=lambda v: state.set_hardware_zoom(v),
    )
    hw_zoom_row.pack(fill="x", padx=14, pady=(0, 8))

    c_sensor = _card(t_foc, "Sensor: ISO y Balance de Blancos")

    hw_wb_row = AppleSliderRow(
        c_sensor,
        label="Balance de Blancos (Kelvin)",
        lo=-1.0,
        hi=9000.0,
        default=-1.0,
        step=100.0,
        fmt="{:.0f} K",
        bipolar=False,
        on_change=lambda v: state.set_hardware_wb(int(round(v))),
    )
    hw_wb_row.pack(fill="x", padx=14)

    row_awb = tk.Frame(c_sensor, bg=BG_CARD)
    row_awb.pack(fill="x", padx=14, pady=(2, 8))
    ApplePillButton(
        row_awb,
        "Auto Balance de Blancos (AWB)",
        lambda: (state.set_hardware_wb(-1), hw_wb_row.set_value(-1.0), toast_var.set("AWB activado")),
        parent_bg=BG_CARD,
        height=26,
        font_size=8,
    ).pack(fill="x")

    hw_iso_row = AppleSliderRow(
        c_sensor,
        label="Sensibilidad ISO",
        lo=-1.0,
        hi=3200.0,
        default=-1.0,
        step=50.0,
        fmt="{:.0f}",
        bipolar=False,
        on_change=lambda v: state.set_hardware_iso(int(round(v))),
    )
    hw_iso_row.pack(fill="x", padx=14)

    row_aiso = tk.Frame(c_sensor, bg=BG_CARD)
    row_aiso.pack(fill="x", padx=14, pady=(2, 10))
    ApplePillButton(
        row_aiso,
        "Auto ISO",
        lambda: (state.set_hardware_iso(-1), hw_iso_row.set_value(-1.0), toast_var.set("Auto ISO activado")),
        parent_bg=BG_CARD,
        height=26,
        font_size=8,
    ).pack(fill="x")

    row_sh180 = tk.Frame(c_sensor, bg=BG_CARD)
    row_sh180.pack(fill="x", padx=14, pady=(2, 6))
    tk.Label(
        row_sh180,
        text="Obturador 180 Cine (Auto FPS)",
        bg=BG_CARD,
        fg=TEXT_PRIMARY,
        font=(FONT_UI, 9),
    ).pack(side="left")
    sw_shutter_180 = AppleSwitch(
        row_sh180,
        lambda val: (
            state.set_shutter_180(val),
            toast_var.set("Obturador 180 activado (1 / 2xFPS)" if val else "Obturador en modo automatico"),
        ),
        on_color=AMBER,
    )
    sw_shutter_180.pack(side="right")

    shutter_seg = AppleSegmentedControl(
        c_sensor,
        [(-1.0, "Auto"), (1.0 / 48.0, "1/48"), (1.0 / 60.0, "1/60"), (1.0 / 120.0, "1/120"), (1.0 / 250.0, "1/250")],
        lambda sv: (
            state.update_config(hw_shutter_180=False),
            state.set_hardware_exposure(float(sv)),
            toast_var.set("Obturador automatico" if float(sv) < 0 else f"Obturador manual {sv:.4f}s"),
        ),
        height=28,
        parent_bg=BG_CARD,
        well_bg=BG_WELL,
        active_bg=BLUE,
        font_size=8,
    )
    shutter_seg.pack(fill="x", padx=14, pady=(0, 8))

    hw_ev_row = AppleSliderRow(
        c_sensor,
        label="Compensacion EV Hardware",
        lo=-2.0,
        hi=2.0,
        default=0.0,
        step=0.1,
        fmt="{:+.1f} EV",
        bipolar=True,
        on_change=lambda v: state.set_hardware_exposure_bias(float(v)),
    )
    hw_ev_row.pack(fill="x", padx=14, pady=(0, 6))

    row_aflock = tk.Frame(c_sensor, bg=BG_CARD)
    row_aflock.pack(fill="x", padx=14, pady=(0, 10))
    tk.Label(row_aflock, text="Bloquear AF (AF Lock)", bg=BG_CARD, fg=TEXT_PRIMARY, font=(FONT_UI, 9)).pack(side="left")
    sw_af_lock = AppleSwitch(
        row_aflock,
        lambda val: (state.set_hardware_af_lock(val), toast_var.set("AF Bloqueado" if val else "AF Desbloqueado")),
        on_color=GREEN,
    )
    sw_af_lock.pack(side="right")

    c_usb_foc = _card(t_foc, "Enfoque Nativo del Lente (USB)")

    def _on_focus_seg(mode: str) -> None:
        if mode == "auto":
            state.trigger_focus(0.5, 0.5, auto=True)
            toast_var.set("Enfoque automatico activado")
        else:
            dist = float(state.get_config().get("focus_distance", 0.5))
            state.set_manual_focus_distance(dist)
            toast_var.set("Enfoque manual activado")
        _sync_ui_from_config()

    focus_seg = AppleSegmentedControl(
        c_usb_foc,
        [("auto", "Automatico"), ("manual", "Manual")],
        _on_focus_seg,
        height=34,
        parent_bg=BG_CARD,
        well_bg=BG_WELL,
        active_bg=BLUE,
    )
    focus_seg.pack(fill="x", padx=14, pady=(0, 10))

    focus_dist_row = AppleSliderRow(
        c_usb_foc,
        label="Distancia Focal (Cerca - Infinito)",
        lo=0.0,
        hi=1.0,
        default=0.5,
        step=0.02,
        fmt="{:.2f}",
        bipolar=False,
        on_change=lambda v: state.set_manual_focus_distance(v),
    )
    focus_dist_row.pack(fill="x", padx=14)

    ApplePillButton(
        c_usb_foc,
        "Centrar y Reenfocar",
        lambda: (state.trigger_focus(0.5, 0.5, auto=True), toast_var.set("Enfoque centrado")),
        parent_bg=BG_CARD,
        height=34,
    ).pack(fill="x", padx=14, pady=(6, 12))

    c_frame = _card(t_foc, "Orientacion y Encuadre")
    rot_seg = AppleSegmentedControl(
        c_frame,
        [(0, "0°"), (90, "90°"), (180, "180°"), (270, "270°")],
        lambda deg: _update_cfg(rotation=deg),
        height=32,
        parent_bg=BG_CARD,
    )
    rot_seg.pack(fill="x", padx=14, pady=(0, 10))

    fit_seg = AppleSegmentedControl(
        c_frame,
        [("cover", "Llenar Pantalla"), ("contain", "Completo sin Recorte")],
        lambda m: _update_cfg(fit_mode=m),
        height=32,
        parent_bg=BG_CARD,
    )
    fit_seg.pack(fill="x", padx=14, pady=(0, 12))

    c_switches = _card(t_foc, "Opciones Rapidas")
    row_m = tk.Frame(c_switches, bg=BG_CARD)
    row_m.pack(fill="x", padx=14, pady=(0, 10))
    tk.Label(row_m, text="Modo Espejo (Voltear)", bg=BG_CARD, fg=TEXT_PRIMARY, font=(FONT_UI, 9)).pack(side="left")
    sw_mirror = AppleSwitch(row_m, lambda val: _update_cfg(mirror=val), on_color=GREEN)
    sw_mirror.pack(side="right")

    row_b = tk.Frame(c_switches, bg=BG_CARD)
    row_b.pack(fill="x", padx=14, pady=(0, 12))
    tk.Label(row_b, text="Pausar Video (Pantalla Negra)", bg=BG_CARD, fg=TEXT_PRIMARY, font=(FONT_UI, 9)).pack(side="left")
    sw_blank = AppleSwitch(row_b, lambda val: _update_cfg(blank=val), on_color=RED)
    sw_blank.pack(side="right")

    t_fmt = tab_frames["formato"]
    c_res = _card(t_fmt, "Resolucion de Salida")
    res_btns: dict[tuple[int, int], ApplePillButton] = {}
    for preset in RESOLUTION_PRESETS:
        pw, ph = int(preset["width"]), int(preset["height"])
        row = tk.Frame(c_res, bg=BG_CARD)
        row.pack(fill="x", padx=14, pady=3)
        pb = ApplePillButton(
            row,
            f"{preset['label']}  ({preset['detail']})",
            lambda w=pw, h=ph: _update_cfg(width=w, height=h),
            parent_bg=BG_CARD,
            height=30,
            font_size=9,
        )
        pb.pack(fill="x")
        res_btns[(pw, ph)] = pb
    tk.Frame(c_res, bg=BG_CARD, height=6).pack()

    c_usb = _card(t_fmt, "Fluidez y Codificacion USB")
    fps_seg = AppleSegmentedControl(
        c_usb,
        [(24, "24 fps"), (30, "30 fps"), (60, "60 fps")],
        lambda fv: _update_cfg(fps=fv),
        height=32,
        parent_bg=BG_CARD,
        active_bg=BLUE,
    )
    fps_seg.pack(fill="x", padx=14, pady=(0, 8))

    codec_seg = AppleSegmentedControl(
        c_usb,
        [("hevc", "HEVC (Maxima Calidad / Textura)"), ("h264", "H.264 (Baja Latencia)")],
        lambda ck: _update_cfg(codec=ck),
        height=32,
        parent_bg=BG_CARD,
        active_bg=BLUE,
    )
    codec_seg.pack(fill="x", padx=14, pady=(0, 12))

    c_rec = _card(t_fmt, "Grabacion Cinema NVENC (RTX 5060 Ti)")
    rec_codec_seg = AppleSegmentedControl(
        c_rec,
        [("hevc_nvenc", "HEVC NVENC"), ("h264_nvenc", "H.264 NVENC")],
        lambda ck: _update_cfg(rec_codec=ck),
        height=30,
        parent_bg=BG_CARD,
        active_bg=RED,
        font_size=8,
    )
    rec_codec_seg.pack(fill="x", padx=14, pady=(0, 6))

    rec_br_seg = AppleSegmentedControl(
        c_rec,
        [(35, "35 Mbps"), (50, "50 Mbps"), (80, "80 Mbps")],
        lambda br: _update_cfg(rec_bitrate_mbps=int(br)),
        height=30,
        parent_bg=BG_CARD,
        active_bg=BLUE,
        font_size=8,
    )
    rec_br_seg.pack(fill="x", padx=14, pady=(0, 6))

    rec_cont_seg = AppleSegmentedControl(
        c_rec,
        [("mkv", "MKV (Crash-Safe)"), ("mp4", "MP4 Fragmentado")],
        lambda ct: _update_cfg(rec_container=ct),
        height=30,
        parent_bg=BG_CARD,
        active_bg=BLUE,
        font_size=8,
    )
    rec_cont_seg.pack(fill="x", padx=14, pady=(0, 8))

    def do_open_recordings() -> None:
        rec_dir = ROOT_DIR / "captures" / "recordings"
        rec_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(rec_dir))
        except Exception:
            toast_var.set(str(rec_dir))

    ApplePillButton(
        c_rec,
        "Abrir Carpeta Grabaciones",
        do_open_recordings,
        parent_bg=BG_CARD,
        height=30,
        font_size=8,
    ).pack(fill="x", padx=14, pady=(0, 10))

    c_audio_hw = _card(t_fmt, "Aceleracion GPU y Audio de Estudio")
    tk.Label(
        c_audio_hw,
        text=(
            "Decodificacion: NVIDIA GPU NVDEC (Zero-Copy)\n"
            "Latencia de video: <1 ms (D3D11VA / CUDA NV12)\n"
            f"Audio OBS: http://127.0.0.1:{preview_port}/audio.wav"
        ),
        bg=BG_CARD,
        fg=TEXT_MUTED,
        font=(FONT_UI, 8),
        justify="left",
        anchor="w",
    ).pack(fill="x", padx=14, pady=(0, 8))

    def do_copy_audio_url() -> None:
        url = f"http://127.0.0.1:{preview_port}/audio.wav"
        root.clipboard_clear()
        root.clipboard_append(url)
        toast_var.set(f"Enlace de Audio OBS copiado: {url}")

    ApplePillButton(
        c_audio_hw,
        "Copiar Enlace de Audio para OBS",
        do_copy_audio_url,
        parent_bg=BG_CARD,
        height=30,
        font_size=8,
    ).pack(fill="x", padx=14, pady=(0, 10))

    c_obs = _card(t_fmt, "Integracion OBS Studio")
    tk.Label(
        c_obs,
        text=(
            f"VirtualCam Windows: OBS Virtual Camera\n"
            f"Fuente Multimedia: http://127.0.0.1:{preview_port}/stream.mjpg"
        ),
        bg=BG_CARD,
        fg=TEXT_MUTED,
        font=(FONT_UI, 8),
        justify="left",
        anchor="w",
    ).pack(fill="x", padx=14, pady=(0, 10))

    ApplePillButton(
        t_obs := c_obs,
        "Restablecer Valores de Fabrica",
        lambda: (state.reset_config(), _sync_ui_from_config(), toast_var.set("Valores restaurados a 2K por defecto")),
        bg_idle=RED_TINT,
        bg_hover=RED_TINT_HOVER,
        fg=RED,
        parent_bg=BG_CARD,
        bold=True,
        height=34,
    ).pack(fill="x", padx=14, pady=(0, 12))
    _ = t_obs

    t_df = tab_frames["deepface"]

    c_df_master = _card(t_df, "Control Maestro DeepFace IA")
    row_df_switch = tk.Frame(c_df_master, bg=BG_CARD)
    row_df_switch.pack(fill="x", padx=14, pady=(2, 6))
    tk.Label(row_df_switch, text="Activar DeepFace IA", bg=BG_CARD, fg=TEXT_PRIMARY, font=(FONT_UI, 10, "bold")).pack(side="left")
    sw_df_master = AppleSwitch(
        row_df_switch,
        lambda val: _update_cfg(faceswap_enabled=val),
        on_color=GREEN,
    )
    sw_df_master.pack(side="right")

    df_status_var = tk.StringVar(value="Inactivo")
    lbl_df_status = tk.Label(
        c_df_master,
        textvariable=df_status_var,
        bg=BG_CARD,
        fg=TEXT_MUTED,
        font=(FONT_UI, 8),
        justify="left",
        anchor="w",
    )
    lbl_df_status.pack(fill="x", padx=14, pady=(0, 4))

    row_upscale = tk.Frame(c_df_master, bg=BG_CARD)
    row_upscale.pack(fill="x", padx=14, pady=(0, 10))
    tk.Label(row_upscale, text="Ampliación Rostro:", bg=BG_CARD, fg=TEXT_MUTED, font=(FONT_UI, 8)).pack(side="left")
    lbl_upscale_val = tk.Label(row_upscale, text="-- (ideal <2.5)", bg=BG_CARD, fg=TEXT_PRIMARY, font=(FONT_UI, 8, "bold"))
    lbl_upscale_val.pack(side="right")

    c_df_identity = _card(t_df, "Identidad Facial Objetivo")

    row_thumb = tk.Frame(c_df_identity, bg=BG_CARD)
    row_thumb.pack(fill="x", padx=14, pady=(2, 8))

    canvas_thumb = tk.Canvas(row_thumb, width=80, height=80, bg=BG_WELL, bd=0, highlightthickness=1, highlightbackground=BORDER_SUBTLE)
    canvas_thumb.pack(side="left")
    thumb_photo_ref: list[Any] = [None]

    col_info = tk.Frame(row_thumb, bg=BG_CARD)
    col_info.pack(side="left", fill="both", expand=True, padx=(10, 0))

    df_face_name_var = tk.StringVar(value="Ninguna foto seleccionada")
    lbl_face_name = tk.Label(
        col_info,
        textvariable=df_face_name_var,
        bg=BG_CARD,
        fg=TEXT_PRIMARY,
        font=(FONT_UI, 8, "bold"),
        justify="left",
        anchor="w",
    )
    lbl_face_name.pack(fill="x", anchor="w")

    df_face_detail_var = tk.StringVar(value="Selecciona un rostro claro y bien iluminado")
    lbl_face_detail = tk.Label(
        col_info,
        textvariable=df_face_detail_var,
        bg=BG_CARD,
        fg=TEXT_MUTED,
        font=(FONT_UI, 8),
        justify="left",
        anchor="w",
        wraplength=160,
    )
    lbl_face_detail.pack(fill="x", anchor="w", pady=(2, 0))

    def do_pick_target_face() -> None:
        file_path = filedialog.askopenfilename(
            title="Seleccionar Identidad Facial",
            filetypes=[("Imagenes", "*.jpg;*.jpeg;*.png;*.webp"), ("Todos los archivos", "*.*")],
        )
        if file_path:
            _update_cfg(faceswap_face_path=file_path)
            toast_var.set("Identidad facial cargada")

    ApplePillButton(
        c_df_identity,
        "Cargar Fotografia de Identidad...",
        do_pick_target_face,
        parent_bg=BG_CARD,
        height=32,
        font_size=9,
    ).pack(fill="x", padx=14, pady=(0, 10))

    c_df_opts = _card(t_df, "Parametros de Indetectabilidad")

    sl_grain = AppleSliderRow(
        c_df_opts,
        "Reinyeccion de Poros",
        0.0,
        1.0,
        0.65,
        0.05,
        "{:.2f}",
        False,
        lambda val: _update_cfg(faceswap_grain_reinject=val),
    )
    sl_grain.pack(fill="x", padx=14, pady=(0, 6))

    row_mouth = tk.Frame(c_df_opts, bg=BG_CARD)
    row_mouth.pack(fill="x", padx=14, pady=6)
    tk.Label(row_mouth, text="Preservar Expresion Bucal", bg=BG_CARD, fg=TEXT_PRIMARY, font=(FONT_UI, 9)).pack(side="left")
    sw_mouth = AppleSwitch(
        row_mouth,
        lambda val: _update_cfg(faceswap_preserve_mouth=val),
        on_color=GREEN,
    )
    sw_mouth.pack(side="right")

    row_occl = tk.Frame(c_df_opts, bg=BG_CARD)
    row_occl.pack(fill="x", padx=14, pady=6)
    col_occl = tk.Frame(row_occl, bg=BG_CARD)
    col_occl.pack(side="left", fill="y")
    tk.Label(col_occl, text="Proteccion de Oclusiones", bg=BG_CARD, fg=TEXT_PRIMARY, font=(FONT_UI, 9)).pack(anchor="w")
    lbl_occl_sub = tk.Label(col_occl, text="", bg=BG_CARD, fg=TEXT_MUTED, font=(FONT_UI, 7))
    lbl_occl_sub.pack(anchor="w")
    sw_occl = AppleSwitch(
        row_occl,
        lambda val: _update_cfg(faceswap_occlusion_protection=val),
        on_color=GREEN,
    )
    sw_occl.pack(side="right")

    sl_sim = AppleSliderRow(
        c_df_opts,
        "Similitud de Identidad",
        0.50,
        1.00,
        0.85,
        0.05,
        "{:.2f}",
        False,
        lambda val: _update_cfg(faceswap_similarity=val),
    )
    sl_sim.pack(fill="x", padx=14, pady=(0, 8))

    _select_tab("imagen")

    def _sync_ui_from_config() -> None:
        cfg = state.get_config()
        cur_res = (int(cfg["width"]), int(cfg["height"]))
        for k_res, btn in res_btns.items():
            btn.set_active(k_res == cur_res, active_bg=BLUE, active_fg="#FFFFFF")
        fps_seg.set_value(int(cfg["fps"]))
        codec_seg.set_value(str(cfg["codec"]))
        rot_seg.set_value(int(cfg["rotation"]))
        fit_seg.set_value(str(cfg["fit_mode"]))
        focus_seg.set_value(str(cfg["focus_mode"]))
        sw_mirror.set_value(bool(cfg["mirror"]))
        sw_blank.set_value(bool(cfg["blank"]))
        for key, sr in slider_rows.items():
            sr.set_value(float(cfg[key]))
        focus_dist_row.set_value(float(cfg["focus_distance"]))
        btn_torch.set_active(bool(cfg.get("torch", False)), active_bg=AMBER, active_fg="#000000")
        lens_seg.set_value(int(cfg.get("hw_lens", 0)))
        hw_zoom_row.set_value(float(cfg.get("hw_zoom", 1.0)))
        hw_wb_row.set_value(float(cfg.get("hw_wb", -1)))
        hw_iso_row.set_value(float(cfg.get("hw_iso", -1)))
        hw_ev_row.set_value(float(cfg.get("hw_ev_bias", 0.0)))
        sw_shutter_180.set_value(bool(cfg.get("hw_shutter_180", False)))
        sw_af_lock.set_value(bool(cfg.get("hw_af_lock", False)))
        cprof = str(cfg.get("cinema_profile", "off"))
        cine_seg_1.set_value(cprof if cprof in ("off", "sony_scinetone", "sony_slog3") else None)
        cine_seg_2.set_value(cprof if cprof in ("iphone_pro", "kodak_2383", "lowlight_clean") else None)
        scope_seg.set_value(str(cfg.get("scope_mode", "off")))
        lpath = str(cfg.get("lut_path", "") or "").strip()
        lut_name_var.set(f"LUT externa: {Path(lpath).name}" if lpath else "LUT externa: ninguna")
        rec_codec_seg.set_value(str(cfg.get("rec_codec", "hevc_nvenc")))
        rec_br_seg.set_value(int(cfg.get("rec_bitrate_mbps", 50)))
        rec_cont_seg.set_value(str(cfg.get("rec_container", "mkv")))
        btn_mic.set_active(not bool(getattr(state.audio_engine, "muted", False)), active_bg=GREEN, active_fg="#000000")
        matched_look = None
        for lp in LOOK_PRESETS:
            if all(abs(float(cfg[k]) - float(v)) < 1e-2 for k, v in lp["values"].items()):
                matched_look = lp["id"]
                break
        look_bar.set_value(matched_look)

        sw_df_master.set_value(bool(cfg.get("faceswap_enabled", False)))
        sw_mouth.set_value(bool(cfg.get("faceswap_preserve_mouth", False)))
        occ_path = str(cfg.get("faceswap_occluder_path", "") or "")
        occ_exists = bool(occ_path and Path(occ_path).is_file())
        if not occ_exists:
            lbl_occl_sub.config(text="(sin modelo - Fase 2)")
            sw_occl.set_value(False)
            sw_occl.set_enabled(False)
        else:
            lbl_occl_sub.config(text="")
            sw_occl.set_enabled(True)
            sw_occl.set_value(bool(cfg.get("faceswap_occlusion_protection", True)))
        sl_grain.set_value(float(cfg.get("faceswap_grain_reinject", 0.65)))
        sl_sim.set_value(float(cfg.get("faceswap_similarity", 0.85)))
        face_path = str(cfg.get("faceswap_face_path", "") or "")
        if face_path:
            df_face_name_var.set(Path(face_path).name)
            df_face_detail_var.set("Identidad cargada")
        else:
            df_face_name_var.set("Ninguna foto seleccionada")
            df_face_detail_var.set("Selecciona un rostro claro y bien iluminado")

    _sync_ui_from_config()
    cfg_sync_tick = 0

    def _on_key(ev: tk.Event[Any]) -> None:
        k = (ev.keysym or "").lower()
        if k in ("space",):
            do_toggle_on_air()
        elif k in ("a",):
            val = state.audio_engine.toggle_mute()
            toast_var.set(f"Audio microfono: {'MUTE' if val else 'ACTIVO'}")
        elif k in ("r",):
            do_reconnect_usb()
        elif k in ("0",):
            state.trigger_focus(0.5, 0.5, auto=True)
            toast_var.set("Enfoque automatico centrado")
        elif k == "1":
            _update_cfg(width=1280, height=720)
        elif k == "2":
            _update_cfg(width=1920, height=1080)
        elif k == "3":
            _update_cfg(width=2560, height=1440)
        elif k == "4":
            _update_cfg(width=3840, height=2160)
        elif k == "m":
            _update_cfg(mirror=not bool(state.get_config().get("mirror")))
        elif k == "b":
            _update_cfg(blank=not bool(state.get_config().get("blank")))
        elif k == "s":
            do_snapshot()
        elif k in ("q", "escape"):
            if is_fullscreen:
                exit_fullscreen()
            else:
                on_close()

    root.bind("<Key>", _on_key)

    def _tick() -> None:
        nonlocal last_render_seq, last_canvas_size, last_photo, last_draw_rect, cfg_sync_tick
        if stop_event.is_set():
            try:
                root.destroy()
            except Exception:
                pass
            return

        cw = max(160, canvas.winfo_width())
        ch = max(120, canvas.winfo_height())
        size_changed = (cw, ch) != last_canvas_size
        seen = -1 if size_changed else last_render_seq

        rgb, draw_wh, st, seq = state.latest_preview_rgb(
            cw, ch, seen, zoom_mode=zoom_active, zoom_center=(zoom_center[0], zoom_center[1])
        )
        live = st["frames"] > 0 and st["source"] != "Esperando"
        status_dot.itemconfigure(dot_item, fill=GREEN if live else AMBER)
        status_var.set(st["status"])

        fs_stats = st.get("faceswap", {})
        if fs_stats.get("loading"):
            df_status_var.set("Cargando redes neuronales CUDA...")
        elif fs_stats.get("error"):
            df_status_var.set(f"Error: {fs_stats['error']}")
        elif fs_stats.get("ready"):
            ms = fs_stats.get("inference_ms", 0.0)
            t_snap = fs_stats.get("telemetry", {})
            new_faces = t_snap.get("new_faces_per_s", 0.0)
            real_fps = t_snap.get("fps", st.get("fps", 0.0))
            df_status_var.set(f"{ms:.1f} ms swap | {new_faces:.0f} caras/s | {real_fps:.0f} fps")
        elif not state.cfg.get("faceswap_face_path"):
            df_status_var.set("Sin foto objetivo. Selecciona una imagen abajo.")
        elif not state.cfg.get("faceswap_enabled"):
            df_status_var.set("Inactivo (Desactivado)")

        gauges = fs_stats.get("telemetry", {}).get("gauges", {})
        if "upscale" in gauges:
            up = float(gauges["upscale"])
            if up <= 2.5:
                color = GREEN
                hint = "ideal"
            elif up <= 4.0:
                color = AMBER
                hint = "suave"
            else:
                color = RED
                hint = "alejar cámara"
            lbl_upscale_val.config(text=f"x{up:.1f} ({hint})", fg=color)
        else:
            lbl_upscale_val.config(text="-- (ideal <2.5)", fg=TEXT_MUTED)

        if hasattr(state, "faceswap") and state.faceswap is not None:
            thumb = state.faceswap.target_thumbnail
            if thumb is not None and getattr(canvas_thumb, "_last_thumb", None) is not thumb:
                canvas_thumb._last_thumb = thumb
                rgb_th = cv2.cvtColor(thumb, cv2.COLOR_BGR2RGB)
                rgb_th = cv2.resize(rgb_th, (80, 80), interpolation=cv2.INTER_AREA)
                pi_th = ImageTk.PhotoImage(Image.fromarray(rgb_th))
                thumb_photo_ref[0] = pi_th
                canvas_thumb.delete("all")
                canvas_thumb.create_image(40, 40, image=pi_th)

        metrics_var.set(
            f"{st['virtualcam_width']}x{st['virtualcam_height']}  |  "
            f"{st['fps']} fps  |  {st['codec'].upper()}  |  "
            f"USB {st['usb_uptime_s']}s"
        )
        rec_st = st.get("recording", {})
        if rec_st.get("recording"):
            sec = int(rec_st.get("duration_s", 0.0))
            mm, ss = divmod(sec, 60)
            btn_rec.set_active(True, active_bg=RED, active_fg="#FFFFFF")
            btn_rec.set_text(f"REC {mm:02d}:{ss:02d}")
        else:
            btn_rec.set_active(False)
            btn_rec.set_text("REC NVENC")
        battery_pill.update_telemetry(
            st.get("battery_level"),
            st.get("battery_charging", False),
            st.get("thermal_celsius"),
            st.get("thermal_state", "unknown"),
        )
        vu_meter.update_levels(st.get("audio", {}))
        is_on_air = bool(st.get("on_air", False))
        tally_btn.set_active(is_on_air, active_bg=RED, active_fg="#FFFFFF")
        tally_btn.set_text("EN EL AIRE [SPACE]" if is_on_air else "STANDBY [SPACE]")
        canvas_frame.configure(
            highlightbackground=RED if is_on_air else BORDER_SUBTLE,
            highlightthickness=2 if is_on_air else 1,
        )

        marker_active = time.monotonic() < focus_marker["until"]
        if rgb is not None:
            dw, dh = draw_wh
            ox = (cw - dw) // 2
            oy = (ch - dh) // 2
            last_draw_rect = (ox, oy, dw, dh)
            last_canvas_size = (cw, ch)
            last_render_seq = seq
            last_photo = ImageTk.PhotoImage(Image.fromarray(rgb))
            canvas.delete("all")
            canvas.create_image(ox, oy, anchor="nw", image=last_photo)

        canvas.delete("zoom_hud")
        if zoom_active:
            ox, oy, dw, dh = last_draw_rect
            canvas.create_text(
                ox + 16,
                oy + 22,
                text="LUPA 100% NATIVA (1 SENSOR PX = 1 MONITOR PX)  [Z o Doble Clic para vista completa]",
                fill=AMBER,
                font=(FONT_UI, 9, "bold"),
                anchor="w",
                tags="zoom_hud",
            )

        canvas.delete("focus_ring")
        if marker_active:
            ox, oy, dw, dh = last_draw_rect
            fx = ox + focus_marker["nx"] * dw
            fy = oy + focus_marker["ny"] * dh
            r = 24
            canvas.create_oval(
                fx - r, fy - r, fx + r, fy + r, outline=AMBER, width=2, tags="focus_ring"
            )
            canvas.create_oval(
                fx - 3, fy - 3, fx + 3, fy + 3, fill=AMBER, outline="", tags="focus_ring"
            )

        cfg_sync_tick += 1
        if cfg_sync_tick >= 16:
            cfg_sync_tick = 0
            _sync_ui_from_config()

        root.after(20, _tick)

    root.after(30, _tick)
    try:
        root.mainloop()
    finally:
        stop_event.set()
