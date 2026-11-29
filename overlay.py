"""Panneau de contrôle (réglages intégrés) + calibration assistée."""

from __future__ import annotations

import ctypes
import sys
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageTk

from dofus_hdv import DEFAULT_ZONES, Rect

BG = "#14141f"
HEADER = "#1c1c2b"
BORDER = "#343450"
TEXT = "#f2f2f7"
MUTED = "#8f8fa8"
GOLD = "#e7c46a"
GREEN = "#79d18a"
ORANGE = "#f0a35e"
RED = "#e06c75"
BLUE = "#6ea8fe"
HOVER = "#2b2b42"
BANNER_BG = "#0d0d16"

TONES = {
    "ok": GREEN,
    "wait": GOLD,
    "error": RED,
    "muted": MUTED,
    "info": BLUE,
}

if getattr(sys, "frozen", False):
    ASSETS_DIR = Path(
        getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)
    ) / "assets"
else:
    ASSETS_DIR = Path(__file__).resolve().parent / "assets"
ICON_PATH = ASSETS_DIR / "icon.png"


def _font(px: float, bold: bool = False):
    size = max(8, int(round(px)))
    return ("Segoe UI", -size, "bold") if bold else ("Segoe UI", -size)


def _rounded_rect(canvas: tk.Canvas, x1, y1, x2, y2, r, **kwargs):
    r = max(1, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    points = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


def _round_window(window: tk.Toplevel, width: int, height: int, radius: int = 14):
    """Arrondit les coins. DWM (Windows 11) donne un rendu anti-crénelé."""
    try:
        width = int(width)
        height = int(height)
        if width <= 0 or height <= 0:
            return
        window.update_idletasks()
        hwnd = window.winfo_id()
        root = ctypes.windll.user32.GetAncestor(hwnd, 2)
        if root:
            hwnd = root
        # Windows 11 : coins arrondis natifs, lissés par le système.
        try:
            preference = ctypes.c_int(2)  # DWMWCP_ROUND
            result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 33, ctypes.byref(preference), ctypes.sizeof(preference)
            )
            if result == 0:
                # Enlève une ancienne région dure si elle existe.
                ctypes.windll.user32.SetWindowRgn(hwnd, None, True)
                return
        except Exception:
            pass
        # Windows 10 : clip GDI classique.
        region = ctypes.windll.gdi32.CreateRoundRectRgn(
            0, 0, width + 1, height + 1, radius * 2, radius * 2
        )
        if region:
            ctypes.windll.user32.SetWindowRgn(hwnd, region, True)
    except Exception:
        pass


def hide_from_taskbar(window: tk.Widget) -> None:
    """Empêche une fenêtre Tk d'apparaître dans la barre des tâches."""
    try:
        window.update_idletasks()
        hwnd = window.winfo_id()
        root = ctypes.windll.user32.GetAncestor(hwnd, 2)
        if root:
            hwnd = root
        user32 = ctypes.windll.user32
        gwl_exstyle = -20
        ws_ex_toolwindow = 0x00000080
        ws_ex_appwindow = 0x00040000
        style = user32.GetWindowLongW(hwnd, gwl_exstyle)
        style = (style | ws_ex_toolwindow) & ~ws_ex_appwindow
        user32.SetWindowLongW(hwnd, gwl_exstyle, style)
    except Exception:
        pass


def _photo(path: Path, size: int) -> Optional[ImageTk.PhotoImage]:
    try:
        image = Image.open(path).convert("RGBA")
        image = image.resize((size, size), Image.LANCZOS)
        return ImageTk.PhotoImage(image)
    except Exception:
        return None


class Tooltip:
    def __init__(
        self,
        widget: tk.Widget,
        text: str,
        scale: float = 1.0,
        scale_ref: Optional[list[float]] = None,
    ):
        self.widget = widget
        self.text = text
        self.scale = max(1.0, min(float(scale), 2.5))
        self._scale_ref = scale_ref
        self._after: Optional[str] = None
        self._tip: Optional[tk.Toplevel] = None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._leave, add="+")

    def _enter(self, _event) -> None:
        self._after = self.widget.after(450, self._show)

    def _leave(self, _event) -> None:
        if self._after is not None:
            try:
                self.widget.after_cancel(self._after)
            except Exception:
                pass
            self._after = None
        self._hide()

    def _show(self) -> None:
        if self._tip is not None:
            return
        x = self.widget.winfo_rootx() + self.widget.winfo_width() // 2
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self._tip = tk.Toplevel(self.widget)
        self._tip.overrideredirect(True)
        self._tip.attributes("-topmost", True)
        self._tip.configure(bg="#0b0b12")
        scale = self.scale
        if self._scale_ref:
            scale = max(1.0, min(float(self._scale_ref[0]), 2.5))
        tk.Label(
            self._tip, text=self.text, bg="#0b0b12", fg=TEXT,
            font=_font(11 * scale), padx=8, pady=4,
        ).pack()
        self._tip.geometry(f"+{x}+{y}")

    def _hide(self) -> None:
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None


class _IconButton(tk.Canvas):
    """Petit bouton dessiné, avec survol réactif."""

    def __init__(
        self,
        parent: tk.Widget,
        size: int,
        draw_icon: Callable[["_IconButton", int, str], None],
        command: Callable[[], None],
        tooltip: str,
        fg: str = MUTED,
        hover_fg: str = TEXT,
        hover_bg: str = HOVER,
        bg: str = HEADER,
        font_scale: float = 1.0,
        scale_ref: Optional[list[float]] = None,
    ):
        super().__init__(
            parent, width=size, height=size, bg=bg,
            highlightthickness=0, bd=0, cursor="hand2",
        )
        self.size = size
        self.draw_icon = draw_icon
        self.command = command
        self.fg = fg
        self.hover_fg = hover_fg
        self.hover_bg = hover_bg
        self._hover = False
        self.bind("<Enter>", self._enter, add="+")
        self.bind("<Leave>", self._leave, add="+")
        self.bind("<Button-1>", self._click, add="+")
        Tooltip(self, tooltip, scale=font_scale, scale_ref=scale_ref)
        self._redraw()

    def _enter(self, _event) -> None:
        self._hover = True
        self._redraw()

    def _leave(self, _event) -> None:
        self._hover = False
        self._redraw()

    def _click(self, _event) -> None:
        self.command()

    def _redraw(self) -> None:
        self.delete("all")
        s = self.size
        if self._hover:
            _rounded_rect(
                self, 2, 2, s - 2, s - 2, max(5, s // 5),
                fill=self.hover_bg, outline="",
            )
        color = self.hover_fg if self._hover else self.fg
        self.draw_icon(self, s, color)


def _draw_close(button: _IconButton, s: int, color: str) -> None:
    pad = s * 0.30
    width = max(2, s // 15)
    button.create_line(pad, pad, s - pad, s - pad, fill=color, width=width)
    button.create_line(s - pad, pad, pad, s - pad, fill=color, width=width)


def _draw_sliders(button: _IconButton, s: int, color: str) -> None:
    left, right = s * 0.24, s * 0.76
    width = max(2, s // 16)
    for y, knob in ((s * 0.32, 0.38), (s * 0.5, 0.62), (s * 0.68, 0.46)):
        button.create_line(left, y, right, y, fill=color, width=width)
        r = s * 0.06
        button.create_oval(
            s * knob - r, y - r, s * knob + r, y + r,
            fill=color, outline="",
        )


def _draw_compact(button: _IconButton, s: int, color: str) -> None:
    width = max(2, s // 16)
    _rounded_rect(
        button, s * 0.26, s * 0.26, s * 0.74, s * 0.74, s * 0.10,
        outline=color, width=width, fill="",
    )
    button.create_rectangle(
        s * 0.42, s * 0.42, s * 0.58, s * 0.58,
        outline=color, fill=color, width=1,
    )


def _draw_tray(button: _IconButton, s: int, color: str) -> None:
    width = max(2, s // 16)
    button.create_line(
        s * 0.50, s * 0.24, s * 0.50, s * 0.58, fill=color, width=width
    )
    button.create_line(
        s * 0.36, s * 0.46, s * 0.50, s * 0.60,
        fill=color, width=width,
    )
    button.create_line(
        s * 0.64, s * 0.46, s * 0.50, s * 0.60,
        fill=color, width=width,
    )
    button.create_line(
        s * 0.28, s * 0.74, s * 0.72, s * 0.74,
        fill=color, width=width,
    )


class _MainActionButton(tk.Canvas):
    """Bouton Démarrer/Arrêter doré avec un spinner quand ça tourne."""

    def __init__(
        self,
        parent: tk.Widget,
        command: Callable[[], None],
        font_scale: float = 1.0,
        scale_ref: Optional[list[float]] = None,
    ):
        self.command = command
        self.fs = max(1.0, min(float(font_scale), 2.5))
        self._scale_ref = scale_ref
        self._height = max(42, int(round(26 * self.fs)))
        super().__init__(
            parent, width=40, height=self._height, bg=BG,
            highlightthickness=0, bd=0, cursor="hand2",
        )
        self._enabled = True
        self._running = False
        self._hover = False
        self._angle = 0.0
        self._after: Optional[str] = None
        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Enter>", self._enter, add="+")
        self.bind("<Leave>", self._leave, add="+")
        self.bind("<Button-1>", self._click, add="+")
        self.bind("<Destroy>", self._destroy, add="+")
        self._tip = Tooltip(
            self, "Démarrer", scale=self.fs, scale_ref=scale_ref
        )
        self._redraw()

    def _enter(self, _event) -> None:
        self._hover = True
        self._redraw()

    def _leave(self, _event) -> None:
        self._hover = False
        self._redraw()

    def _click(self, _event) -> None:
        if self._enabled:
            self.command()

    def _destroy(self, _event) -> None:
        if self._after is not None:
            try:
                self.after_cancel(self._after)
            except Exception:
                pass
            self._after = None

    def _redraw(self) -> None:
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 1:
            w = max(160, self.winfo_reqwidth())
        if h <= 1:
            h = self._height
        self.delete("all")
        if not self._enabled:
            bg = "#2a2a40"
        elif self._running:
            bg = "#f2d888" if self._hover else GOLD
        else:
            bg = "#93e3a2" if self._hover else GREEN
        icon = "#101018" if self._enabled else MUTED
        _rounded_rect(
            self, 1, 1, w - 1, h - 1, min(12, h // 3),
            fill=bg, outline="",
        )
        cx, cy = w / 2, h / 2
        if self._running:
            r = min(h * 0.30, 18 * self.fs)
            self.create_oval(
                cx - r, cy - r, cx + r, cy + r,
                outline="#9a7a2f",
                width=max(2, int(round(1.6 * self.fs))),
            )
            self.create_arc(
                cx - r, cy - r, cx + r, cy + r,
                start=self._angle, extent=105, style="arc",
                outline="#fff5d2",
                width=max(3, int(round(2.2 * self.fs))),
            )
            s = max(5, int(round(4.5 * self.fs)))
            self.create_rectangle(
                cx - s, cy - s, cx + s, cy + s,
                fill=icon, outline="",
            )
        else:
            s = max(9, int(round(8 * self.fs)))
            self.create_polygon(
                cx - s * 0.65, cy - s,
                cx + s, cy,
                cx - s * 0.65, cy + s,
                fill=icon, outline="",
            )
        if self._hover and self._enabled:
            _rounded_rect(
                self, 1, 1, w - 1, h - 1, min(12, h // 3),
                fill="", outline="#ffffff", width=1,
            )

    def _spin(self) -> None:
        if not self._running:
            self._after = None
            return
        self._angle = (self._angle + 14.0) % 360.0
        self._redraw()
        self._after = self.after(45, self._spin)

    def set_running(self, running: bool) -> None:
        self._running = bool(running)
        self._tip.text = "Arrêter" if running else "Démarrer"
        if running:
            if self._after is None:
                self._spin()
        else:
            if self._after is not None:
                try:
                    self.after_cancel(self._after)
                except Exception:
                    pass
                self._after = None
            self._redraw()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self._redraw()



class ControlOverlay:
    """Panneau compact, déplaçable, redimensionnable par tous les bords."""

    DEFAULT_W = 410
    DEFAULT_H = 246
    MAX_SCALE = 2.5
    COMPACT_SIZE = 72

    def __init__(
        self,
        root: tk.Tk,
        on_toggle: Callable[[], None],
        on_calibrate: Callable[[], None],
        on_close: Callable[[], None],
        on_hide_tray: Callable[[], None],
        on_move: Callable[[int, int], None],
        on_resize: Callable[[int, int], None],
        on_settings_change: Callable[[float, int, int, float], None],
        on_compact_move: Callable[[int, int], None],
        size: tuple[int, int] = (DEFAULT_W, DEFAULT_H),
        font_scale: float = 1.0,
        alpha: float = 0.95,
    ):
        self.root = root
        self.on_toggle = on_toggle
        self.on_calibrate = on_calibrate
        self.on_close = on_close
        self.on_hide_tray = on_hide_tray
        self.on_move = on_move
        self.on_resize = on_resize
        self.on_settings_change = on_settings_change
        self.on_compact_move = on_compact_move

        self.font_scale = max(1.0, min(float(font_scale), self.MAX_SCALE))
        self._tooltip_scale = [self.font_scale]
        self.alpha = max(0.5, min(float(alpha), 1.0))
        self.w = max(self._min_width(), min(int(size[0]), 2000))
        self.h = max(self._min_height(), min(int(size[1]), 1200))
        self._drag = None
        self._resize = None
        self._settings_open = False
        self._size_trace = False
        self._settings_snapshot = None
        self._running = False
        self._calibrated = False
        self._tray_available = True
        self._compact = False
        self._tray_hidden = False
        self._animating = False
        self._full_geom: Optional[tuple[int, int, int, int]] = None
        self._compact_pos: Optional[tuple[int, int]] = None
        self._compact_drag = None

        self._font_specs: dict[str, tuple[float, bool]] = {
            "title": (14, True),
            "small": (9, False),
            "item": (13, True),
            "lot": (10, False),
            "price": (23, True),
            "status": (9, False),
            "label": (11, False),
            "value": (12, True),
            "button": (15, True),
            "button2": (13, False),
            "action": (10, True),
            "check": (10, False),
        }
        self._fonts = self._make_fonts()

        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.title("simpliK")
        try:
            self.win.iconbitmap(str(ASSETS_DIR / "icon.ico"))
        except Exception:
            pass
        self.win.overrideredirect(True)
        hide_from_taskbar(self.win)
        self.win.attributes("-topmost", True)
        hide_from_taskbar(self.win)
        self.win.attributes("-alpha", self.alpha)
        self.win.configure(
            bg=BG, highlightthickness=1, highlightbackground=BORDER
        )

        self._header_icon_px = max(
            20, min(44, int(round(22 * self.font_scale)))
        )
        self._header_photo = _photo(ICON_PATH, self._header_icon_px)
        self._compact_photo = _photo(
            ICON_PATH, self.COMPACT_SIZE - 8
        )

        self._build()
        self._build_compact()
        self.win.update_idletasks()
        _round_window(self.win, self.w, self.h, 14)
        self.set_data("Objet", None, None)
        self.set_status("Arrêté", "muted")
        self.set_calibrated(False)

    # ------------------------------------------------------------------
    def _make_fonts(self) -> dict[str, tkfont.Font]:
        return {
            key: tkfont.Font(
                family="Segoe UI",
                size=-max(8, int(round(base * self.font_scale))),
                weight=("bold" if bold else "normal"),
            )
            for key, (base, bold) in self._font_specs.items()
        }

    def _apply_fonts(self) -> None:
        self._tooltip_scale[0] = self.font_scale
        for key, (base, _bold) in self._font_specs.items():
            self._fonts[key].configure(
                size=-max(8, int(round(base * self.font_scale)))
            )
        self.header.config(height=self._header_height())
        self._refresh_header_icon()

    def _min_width(self) -> int:
        return max(260, int(round(170 * self.font_scale)))

    def _min_height(self) -> int:
        return max(220, int(round(200 * self.font_scale)))

    def _header_height(self) -> int:
        return max(38, int(round(34 * self.font_scale)))

    def _button_size(self) -> int:
        return max(28, min(40, int(round(16 * self.font_scale))))

    def _refresh_header_icon(self) -> None:
        size = max(20, min(44, int(round(22 * self.font_scale))))
        if size == self._header_icon_px:
            return
        self._header_icon_px = size
        self._header_photo = _photo(ICON_PATH, size)
        if self._header_photo is not None:
            self.header_icon.config(image=self._header_photo)

    # ------------------------------------------------------------------
    def _build(self) -> None:
        self.accent = tk.Frame(self.win, bg=GOLD, height=2)
        self.accent.pack(fill="x")

        self.header = tk.Frame(
            self.win, bg=HEADER, height=self._header_height()
        )
        self.header.pack(fill="x")
        self.header.pack_propagate(False)

        self.header_icon = tk.Label(
            self.header, image=self._header_photo, bg=HEADER, bd=0,
        )
        if self._header_photo is not None:
            self.header_icon.pack(side="left", padx=(10, 6))

        self.title = tk.Label(
            self.header, text="Prix HDV", bg=HEADER, fg=TEXT,
            font=self._fonts["title"], anchor="w",
        )
        self.title.pack(side="left")

        self.close_btn = _IconButton(
            self.header, self._button_size(), _draw_close, self.on_close,
            "Fermer", fg=MUTED, hover_fg=RED, hover_bg="#3a1f28",
            font_scale=self.font_scale,
            scale_ref=self._tooltip_scale,
        )
        self.close_btn.pack(side="right", padx=(2, 8))

        self.tray_btn = _IconButton(
            self.header, self._button_size(), _draw_tray,
            self.hide_to_tray, "Réduire dans la barre des notifications",
            font_scale=self.font_scale,
            scale_ref=self._tooltip_scale,
        )
        self.tray_btn.pack(side="right", padx=2)

        self.compact_btn = _IconButton(
            self.header, self._button_size(), _draw_compact,
            self.compact, "Réduire en icône",
            font_scale=self.font_scale,
            scale_ref=self._tooltip_scale,
        )
        self.compact_btn.pack(side="right", padx=2)

        self.mode_btn = _IconButton(
            self.header, self._button_size(), _draw_sliders,
            self._toggle_view, "Réglages",
            font_scale=self.font_scale,
            scale_ref=self._tooltip_scale,
        )
        self.mode_btn.pack(side="right", padx=2)

        for widget in (self.header, self.title, self.header_icon):
            widget.bind("<ButtonPress-1>", self._drag_start)
            widget.bind("<B1-Motion>", self._drag_move)
            widget.bind("<ButtonRelease-1>", self._drag_end)

        self.content = tk.Frame(self.win, bg=BG)
        self.content.pack(fill="both", expand=True)

        self._build_main_view()
        self._build_settings_view()
        self._build_handles()
        self._show_main()
        self._update_layout()

    def _build_main_view(self) -> None:
        self.main_view = tk.Frame(self.content, bg=BG)
        body = tk.Frame(self.main_view, bg=BG)
        body.pack(fill="both", expand=True, padx=12, pady=(8, 4))

        self.item_label = tk.Label(
            body, text="Objet", bg=BG, fg=TEXT,
            font=self._fonts["item"], anchor="w", justify="left",
        )
        self.item_label.pack(fill="x")
        self.lot_label = tk.Label(
            body, text="", bg=BG, fg=MUTED,
            font=self._fonts["lot"], anchor="w",
        )
        self.lot_label.pack(fill="x", pady=(0, 8))

        price_box = tk.Frame(body, bg=BG)
        price_box.pack(fill="x")
        self.price_caption = tk.Label(
            price_box, text="Prix proposé", bg=BG, fg=MUTED,
            font=self._fonts["small"], anchor="w",
        )
        self.price_caption.pack(fill="x")
        self.price_label = tk.Label(
            price_box, text="", bg=BG, fg=GOLD,
            font=self._fonts["price"], anchor="w",
        )
        self.price_label.pack(fill="x")

        self.status_label = tk.Label(
            body, text="Arrêté", bg=BG, fg=MUTED,
            font=self._fonts["status"], anchor="w", justify="left",
        )
        self.status_label.pack(fill="x", pady=(8, 4))

        buttons = tk.Frame(self.main_view, bg=BG)
        buttons.pack(fill="x", padx=12, pady=(0, 12))

        self.start_btn = _MainActionButton(
            buttons, self.on_toggle, font_scale=self.font_scale,
            scale_ref=self._tooltip_scale,
        )
        self.start_btn.pack(
            side="left", fill="both", expand=True, padx=(0, 6)
        )

        self.calib_btn = tk.Button(
            buttons, text="◎", command=self.on_calibrate,
            bg="#2a2a40", fg=TEXT, activebackground=BLUE,
            activeforeground="#101018", relief="flat", bd=0,
            font=self._fonts["button"], cursor="hand2", height=1,
        )
        self.calib_btn.pack(side="left", fill="both", expand=True)
        Tooltip(
            self.calib_btn, "Calibrer", scale=self.font_scale,
            scale_ref=self._tooltip_scale,
        )

    def _build_settings_view(self) -> None:
        self.settings_view = tk.Frame(self.content, bg=BG)
        body = tk.Frame(self.settings_view, bg=BG)
        body.pack(fill="both", expand=True, padx=14, pady=(6, 2))

        scale_row = tk.Frame(body, bg=BG)
        scale_row.pack(fill="x")
        tk.Label(
            scale_row, text="Police", bg=BG, fg=MUTED,
            font=self._fonts["label"], anchor="w",
        ).pack(side="left")
        self.scale_value = tk.Label(
            scale_row, text="100 %", bg=BG, fg=GOLD,
            font=self._fonts["value"], anchor="e",
        )
        self.scale_value.pack(side="right")
        self.scale_var = tk.IntVar(value=100)
        self.font_slider = tk.Scale(
            body, from_=100, to=250, resolution=5, orient="horizontal",
            variable=self.scale_var, command=self._on_scale,
            bg=BG, fg=TEXT, highlightthickness=0, troughcolor="#2a2a40",
            activebackground=GOLD, sliderrelief="flat", showvalue=False,
            length=max(120, self.w - 80),
        )
        self.font_slider.pack(fill="x", pady=(0, 2))

        opacity_row = tk.Frame(body, bg=BG)
        opacity_row.pack(fill="x")
        tk.Label(
            opacity_row, text="Opacité", bg=BG, fg=MUTED,
            font=self._fonts["label"], anchor="w",
        ).pack(side="left")
        self.opacity_value = tk.Label(
            opacity_row, text="95 %", bg=BG, fg=GOLD,
            font=self._fonts["value"], anchor="e",
        )
        self.opacity_value.pack(side="right")
        self.opacity_var = tk.IntVar(value=int(round(self.alpha * 100)))
        self.opacity_slider = tk.Scale(
            body, from_=50, to=100, resolution=1, orient="horizontal",
            variable=self.opacity_var, command=self._on_opacity,
            bg=BG, fg=TEXT, highlightthickness=0, troughcolor="#2a2a40",
            activebackground=GOLD, sliderrelief="flat", showvalue=False,
            length=max(120, self.w - 80),
        )
        self.opacity_slider.pack(fill="x", pady=(0, 2))

        self.width_var = tk.IntVar(value=self.w)
        self.height_var = tk.IntVar(value=self.h)
        size_row = tk.Frame(body, bg=BG)
        size_row.pack(fill="x", pady=(2, 0))
        tk.Label(
            size_row, text="Largeur", bg=BG, fg=MUTED,
            font=self._fonts["label"], anchor="w",
        ).grid(row=0, column=0, sticky="w")
        tk.Spinbox(
            size_row, from_=self._min_width(), to=2000,
            textvariable=self.width_var, width=6, bg="#20202f", fg=TEXT,
            insertbackground=TEXT, buttonbackground="#2a2a40", relief="flat",
            font=self._fonts["label"], command=self._on_size_fields,
        ).grid(row=0, column=1, sticky="w", padx=(6, 0))
        tk.Label(
            size_row, text="Hauteur", bg=BG, fg=MUTED,
            font=self._fonts["label"], anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(3, 0))
        tk.Spinbox(
            size_row, from_=self._min_height(), to=1200,
            textvariable=self.height_var, width=6, bg="#20202f", fg=TEXT,
            insertbackground=TEXT, buttonbackground="#2a2a40", relief="flat",
            font=self._fonts["label"], command=self._on_size_fields,
        ).grid(row=1, column=1, sticky="w", padx=(6, 0), pady=(3, 0))
        size_row.columnconfigure(2, weight=1)
        self.width_var.trace_add("write", self._on_size_fields)
        self.height_var.trace_add("write", self._on_size_fields)

        buttons = tk.Frame(self.settings_view, bg=BG)
        buttons.pack(fill="x", padx=14, pady=(2, 10))
        apply_btn = tk.Button(
            buttons, text="Appliquer", command=self._apply_settings,
            bg=GOLD, fg="#101018", activebackground="#f2d888",
            activeforeground="#101018", relief="flat", bd=0,
            font=self._fonts["action"], cursor="hand2", height=1,
        )
        apply_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))
        cancel_btn = tk.Button(
            buttons, text="Annuler", command=self._cancel_settings,
            bg="#2a2a40", fg=TEXT, activebackground=HOVER,
            activeforeground=TEXT, relief="flat", bd=0,
            font=self._fonts["action"], cursor="hand2", height=1,
        )
        cancel_btn.pack(side="left", fill="x", expand=True)

    def _build_handles(self) -> None:
        self._handles = []
        self._handle_specs = (
            ("n", "size_ns", {"x": 8, "y": 0, "relwidth": 1, "height": 4}),
            ("s", "size_ns", {"x": 8, "rely": 1, "anchor": "sw", "relwidth": 1, "height": 4}),
            ("w", "size_we", {"x": 0, "y": 8, "relheight": 1, "width": 4}),
            ("e", "size_we", {"relx": 1, "y": 8, "anchor": "ne", "relheight": 1, "width": 4}),
            ("nw", "size_nw_se", {"x": 4, "y": 4, "width": 10, "height": 10}),
            ("ne", "size_ne_sw", {"relx": 1, "x": -4, "y": 4, "anchor": "ne", "width": 10, "height": 10}),
            ("sw", "size_ne_sw", {"x": 4, "rely": 1, "y": -4, "anchor": "sw", "width": 10, "height": 10}),
            ("se", "size_nw_se", {"relx": 1, "rely": 1, "x": -4, "y": -4, "anchor": "se", "width": 10, "height": 10}),
        )
        for direction, cursor, place in self._handle_specs:
            handle = tk.Frame(self.win, bg=BORDER, cursor=cursor)
            handle.place(**place)
            handle.bind(
                "<ButtonPress-1>",
                lambda e, d=direction: self._resize_start(d, e),
            )
            handle.bind("<B1-Motion>", self._resize_move)
            handle.bind("<ButtonRelease-1>", self._resize_end)
            handle.lift()
            self._handles.append(handle)

    def _place_handles(self) -> None:
        for handle, (_direction, _cursor, place) in zip(
            self._handles, self._handle_specs
        ):
            handle.place(**place)
            handle.lift()

    # ------------------------------------------------------------------
    def _build_compact(self) -> None:
        size = self.COMPACT_SIZE
        self.compact_win = tk.Toplevel(self.root)
        self.compact_win.withdraw()
        self.compact_win.title("simpliK")
        try:
            self.compact_win.iconbitmap(str(ASSETS_DIR / "icon.ico"))
        except Exception:
            pass
        self.compact_win.overrideredirect(True)
        hide_from_taskbar(self.compact_win)
        self.compact_win.attributes("-topmost", True)
        hide_from_taskbar(self.compact_win)
        self.compact_win.configure(bg=BG)
        self.compact_canvas = tk.Canvas(
            self.compact_win, width=size, height=size, bg=BG,
            highlightthickness=0, bd=0, cursor="hand2",
        )
        self.compact_canvas.pack()
        self._compact_hover = False
        self._dot_color = MUTED
        self.compact_canvas.bind("<Enter>", self._compact_enter)
        self.compact_canvas.bind("<Leave>", self._compact_leave)
        self.compact_canvas.bind("<ButtonPress-1>", self._compact_press)
        self.compact_canvas.bind("<B1-Motion>", self._compact_motion)
        self.compact_canvas.bind("<ButtonRelease-1>", self._compact_release)
        self.compact_canvas.bind("<Button-3>", self._compact_menu)
        self._compact_menu = tk.Menu(
            self.compact_win, tearoff=0, bg=HEADER, fg=TEXT,
            activebackground=BLUE, activeforeground="#101018", bd=0,
        )
        self._compact_menu.add_command(label="Ouvrir", command=self.expand)
        self._compact_menu.add_separator()
        self._compact_menu.add_command(label="Quitter", command=self.on_close)
        self._draw_compact()
        self.compact_win.update_idletasks()
        _round_window(self.compact_win, size, size, 18)

    def _draw_compact(self) -> None:
        c = self.compact_canvas
        c.delete("all")
        if self._compact_hover:
            _rounded_rect(
                c, 2, 2, self.COMPACT_SIZE - 2, self.COMPACT_SIZE - 2, 16,
                fill="", outline=BLUE, width=2,
            )
        if self._compact_photo is not None:
            c.create_image(4, 4, anchor="nw", image=self._compact_photo)
        c.create_oval(
            self.COMPACT_SIZE - 15, self.COMPACT_SIZE - 15,
            self.COMPACT_SIZE - 6, self.COMPACT_SIZE - 6,
            fill=self._dot_color, outline=BG, width=2,
        )

    def _compact_enter(self, _event) -> None:
        self._compact_hover = True
        self._draw_compact()

    def _compact_leave(self, _event) -> None:
        self._compact_hover = False
        self._draw_compact()

    def _compact_press(self, event) -> None:
        self._compact_drag = (
            event.x_root, event.y_root,
            self.compact_win.winfo_x(), self.compact_win.winfo_y(), False,
        )

    def _compact_motion(self, event) -> None:
        if self._compact_drag is None:
            return
        sx, sy, wx, wy, moved = self._compact_drag
        dx = event.x_root - sx
        dy = event.y_root - sy
        if abs(dx) > 3 or abs(dy) > 3:
            moved = True
        if not moved:
            return
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(0, min(wx + dx, sw - self.COMPACT_SIZE))
        y = max(0, min(wy + dy, sh - self.COMPACT_SIZE))
        self.compact_win.geometry(f"+{x}+{y}")
        self._compact_drag = (sx, sy, wx, wy, True)

    def _compact_release(self, _event) -> None:
        if self._compact_drag is None:
            return
        _sx, _sy, _wx, _wy, moved = self._compact_drag
        self._compact_drag = None
        if moved:
            self._compact_pos = (
                self.compact_win.winfo_x(), self.compact_win.winfo_y()
            )
            self.on_compact_move(*self._compact_pos)
        else:
            self.expand()

    def _compact_menu(self, event) -> None:
        try:
            self._compact_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._compact_menu.grab_release()

    # ------------------------------------------------------------------
    def _toggle_view(self) -> None:
        if self._settings_open:
            self._cancel_settings()
        else:
            self._show_settings()

    def _show_main(self) -> None:
        self.settings_view.pack_forget()
        self.main_view.pack(fill="both", expand=True)
        self.title.config(text="Prix HDV")
        self.mode_btn.fg = MUTED
        self.mode_btn.hover_fg = TEXT
        self.mode_btn._redraw()
        self._settings_open = False

    def _show_settings(self) -> None:
        snap_x, snap_y = self.win.winfo_x(), self.win.winfo_y()
        self._settings_snapshot = (
            snap_x, snap_y, self.w, self.h,
            self.font_scale, self.alpha,
        )
        self.main_view.pack_forget()
        self.settings_view.pack(fill="both", expand=True)
        self.title.config(text="Réglages")
        self.mode_btn.fg = GOLD
        self.mode_btn.hover_fg = GOLD
        self.mode_btn._redraw()
        self._settings_open = True

        self.scale_var.set(int(round(self.font_scale * 100)))
        self.scale_value.config(text=f"{int(round(self.font_scale * 100))} %")
        self.opacity_var.set(int(round(self.alpha * 100)))
        self.opacity_value.config(text=f"{int(round(self.alpha * 100))} %")
        self.width_var.set(self.w)
        self.height_var.set(self.h)
        self._update_layout()
        self.root.after(20, self._fit_settings_height)

    def _fit_settings_height(self) -> None:
        if not self._settings_open:
            return
        self.win.update_idletasks()
        needed = (
            self._header_height()
            + self.settings_view.winfo_reqheight()
            + 8
        )
        if needed > self.h:
            self.set_size(self.w, needed)

    def _on_scale(self, value) -> None:
        try:
            scale = max(1.0, min(2.5, float(value) / 100.0))
        except Exception:
            return
        if abs(scale - self.font_scale) < 0.001:
            self.scale_value.config(text=f"{int(round(scale * 100))} %")
            return
        self.font_scale = scale
        self._apply_fonts()
        self.scale_value.config(text=f"{int(round(scale * 100))} %")
        self.set_size(self.w, self.h)
        self.root.after(20, self._fit_settings_height)

    def _on_opacity(self, value) -> None:
        self._set_alpha(float(value) / 100.0)
        self.opacity_value.config(text=f"{int(float(value))} %")

    def _on_size_fields(self, *_args) -> None:
        if self._size_trace:
            return
        try:
            width = int(self.width_var.get())
            height = int(self.height_var.get())
        except Exception:
            return
        self._size_trace = True
        try:
            self.set_size(width, height)
        finally:
            self._size_trace = False

    def _apply_settings(self) -> None:
        self._settings_snapshot = (
            self.win.winfo_x(), self.win.winfo_y(), self.w, self.h,
            self.font_scale, self.alpha,
        )
        self.on_settings_change(
            self.font_scale, self.w, self.h, self.alpha
        )
        self._show_main()

    def _cancel_settings(self) -> None:
        snap = self._settings_snapshot
        if snap is not None:
            x, y, w, h, scale, alpha = snap
            self.font_scale = scale
            self._apply_fonts()
            self.set_size(w, h)
            self.set_position(x, y)
            self._set_alpha(alpha)
            self.scale_var.set(int(round(scale * 100)))
            self.scale_value.config(text=f"{int(round(scale * 100))} %")
            self.opacity_var.set(int(round(alpha * 100)))
            self.opacity_value.config(text=f"{int(round(alpha * 100))} %")
            self.width_var.set(w)
            self.height_var.set(h)
        self._show_main()

    def _set_alpha(self, value: float) -> None:
        self.alpha = max(0.5, min(float(value), 1.0))
        if not self._animating and not self._compact:
            self.win.attributes("-alpha", self.alpha)

    def _update_layout(self) -> None:
        wrap = max(60, self.w - 24)
        self.item_label.config(wraplength=wrap)
        self.status_label.config(wraplength=wrap)
        slider_len = max(120, self.w - 80)
        self.font_slider.config(length=slider_len)
        self.opacity_slider.config(length=slider_len)

    # ------------------------------------------------------------------
    def set_position(self, x: int, y: int) -> None:
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(0, min(int(x), sw - self.w))
        y = max(0, min(int(y), sh - self.h))
        self.win.geometry(f"{self.w}x{self.h}+{x}+{y}")
        _round_window(self.win, self.w, self.h, 14)

    def set_size(self, width: int, height: int) -> None:
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.w = max(self._min_width(), min(int(width), sw))
        self.h = max(self._min_height(), min(int(height), sh))
        x = max(0, min(self.win.winfo_x(), sw - self.w))
        y = max(0, min(self.win.winfo_y(), sh - self.h))
        self.win.geometry(f"{self.w}x{self.h}+{x}+{y}")
        self._update_layout()
        _round_window(self.win, self.w, self.h, 14)
        if self._settings_open and not self._size_trace:
            self._size_trace = True
            try:
                self.width_var.set(self.w)
                self.height_var.set(self.h)
            finally:
                self._size_trace = False

    def _drag_start(self, event) -> None:
        self._drag = (
            event.x_root, event.y_root,
            self.win.winfo_x(), self.win.winfo_y(),
        )

    def _drag_move(self, event) -> None:
        if not self._drag:
            return
        sx, sy, wx, wy = self._drag
        x = wx + event.x_root - sx
        y = wy + event.y_root - sy
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(0, min(x, sw - self.w))
        y = max(0, min(y, sh - self.h))
        self.win.geometry(f"+{x}+{y}")

    def _drag_end(self, _event) -> None:
        if self._drag:
            self._drag = None
            self.on_move(self.win.winfo_x(), self.win.winfo_y())

    def _resize_start(self, direction: str, event) -> None:
        self._resize = (
            direction, event.x_root, event.y_root,
            self.win.winfo_x(), self.win.winfo_y(), self.w, self.h,
        )

    def _resize_move(self, event) -> None:
        if not self._resize:
            return
        direction, sx, sy, wx, wy, ww, wh = self._resize
        dx = event.x_root - sx
        dy = event.y_root - sy
        x, y, w, h = wx, wy, ww, wh
        min_w = self._min_width()
        min_h = self._min_height()

        if "e" in direction:
            w = max(min_w, ww + dx)
        if "w" in direction:
            w = max(min_w, ww - dx)
            x = wx + (ww - w)
        if "s" in direction:
            h = max(min_h, wh + dy)
        if "n" in direction:
            h = max(min_h, wh - dy)
            y = wy + (wh - h)

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = min(w, sw)
        h = min(h, sh)
        x = max(0, min(x, sw - w))
        y = max(0, min(y, sh - h))
        self.w, self.h = w, h
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self._update_layout()

    def _resize_end(self, _event) -> None:
        if self._resize:
            self._resize = None
            _round_window(self.win, self.w, self.h, 14)
            self.on_resize(self.w, self.h)

    # ------------------------------------------------------------------
    def show(self) -> None:
        if self._animating:
            return
        if self._compact:
            self.expand()
            return
        self._tray_hidden = False
        self.win.attributes("-topmost", True)
        hide_from_taskbar(self.win)
        if self.win.winfo_ismapped():
            self.win.attributes("-alpha", self.alpha)
            self.win.lift()
            return
        self.win.attributes("-alpha", 0.0)
        self.win.deiconify()
        self.win.lift()
        _round_window(self.win, self.w, self.h, 14)
        self._fade(self.alpha, 0.0, 0.14)

    def hide(self) -> None:
        self.win.withdraw()
        self.compact_win.withdraw()
        self._tray_hidden = True

    def hide_to_tray(self) -> None:
        if self._animating:
            return
        self._tray_hidden = True

        def done() -> None:
            self.win.withdraw()
            self.compact_win.withdraw()

        self._fade(0.0, 0.0, 0.12, done)
        self.on_hide_tray()

    def start_compact(self) -> None:
        if self._animating:
            return
        self._full_geom = (
            self.win.winfo_x(), self.win.winfo_y(), self.w, self.h
        )
        self.win.withdraw()
        self._place_compact_at()
        self.compact_win.attributes("-alpha", 0.0)
        self.compact_win.deiconify()
        self.compact_win.lift()
        self.compact_win.attributes("-topmost", True)
        hide_from_taskbar(self.compact_win)
        _round_window(
            self.compact_win, self.COMPACT_SIZE, self.COMPACT_SIZE, 18
        )
        self._compact = True
        self._tray_hidden = False
        self._fade(0.0, 1.0, 0.16)

    def _place_compact_at(self) -> None:
        size = self.COMPACT_SIZE
        if self._compact_pos is not None:
            x, y = self._compact_pos
        else:
            x, y = self.win.winfo_x(), self.win.winfo_y()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(0, min(int(x), sw - size))
        y = max(0, min(int(y), sh - size))
        self.compact_win.geometry(f"{size}x{size}+{x}+{y}")

    def compact(self) -> None:
        if self._compact or self._animating:
            return
        self._full_geom = (
            self.win.winfo_x(), self.win.winfo_y(), self.w, self.h
        )
        target_x, target_y = (
            self._compact_pos
            if self._compact_pos is not None
            else (self._full_geom[0], self._full_geom[1])
        )
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        target_x = max(0, min(int(target_x), sw - self.COMPACT_SIZE))
        target_y = max(0, min(int(target_y), sh - self.COMPACT_SIZE))
        self._compact_pos = (target_x, target_y)
        self._place_compact_at()
        self.compact_win.attributes("-alpha", 0.0)
        self.compact_win.deiconify()
        self.compact_win.lift()
        self.compact_win.attributes("-topmost", True)
        hide_from_taskbar(self.compact_win)
        _round_window(
            self.compact_win, self.COMPACT_SIZE, self.COMPACT_SIZE, 18
        )
        self._compact = True
        self._tray_hidden = False

        def done() -> None:
            self.win.withdraw()
            self.win.attributes("-alpha", self.alpha)

        self._fade(0.0, 1.0, 0.16, done)

    def expand(self) -> None:
        if self._animating:
            return
        if not self._compact:
            self.show()
            return
        if self._full_geom is not None:
            tx, ty, tw, th = self._full_geom
        else:
            tx, ty = self.win.winfo_x(), self.win.winfo_y()
            tw, th = self.w, self.h
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        tw = max(self._min_width(), min(int(tw), sw))
        th = max(self._min_height(), min(int(th), sh))
        tx = max(0, min(int(tx), sw - tw))
        ty = max(0, min(int(ty), sh - th))
        self.w = tw
        self.h = th
        self.win.geometry(f"{tw}x{th}+{tx}+{ty}")
        self.win.attributes("-alpha", 0.0)
        self.win.deiconify()
        self.win.lift()
        self.win.attributes("-topmost", True)
        hide_from_taskbar(self.win)
        _round_window(self.win, tw, th, 14)
        self._update_layout()
        self.compact_win.lift()
        self._compact = False
        self._tray_hidden = False

        def done() -> None:
            self.compact_win.withdraw()
            self.compact_win.attributes("-alpha", 1.0)

        self._fade(self.alpha, 0.0, 0.16, done)

    def show_from_tray(self) -> None:
        self.show()

    def auto_compact_if_stopped(self) -> None:
        if (
            not self._running
            and not self._compact
            and not self._tray_hidden
            and not self._animating
            and not self._settings_open
            and self._drag is None
            and self._resize is None
        ):
            self.compact()

    @property
    def settings_open(self) -> bool:
        return self._settings_open

    @property
    def is_compact(self) -> bool:
        return self._compact

    @property
    def is_tray_hidden(self) -> bool:
        return self._tray_hidden

    def contains_screen_point(self, x: int, y: int) -> bool:
        for window, size in (
            (self.win, (self.w, self.h)),
            (self.compact_win, (self.COMPACT_SIZE, self.COMPACT_SIZE)),
        ):
            try:
                if not window.winfo_ismapped():
                    continue
                wx, wy = window.winfo_rootx(), window.winfo_rooty()
                if wx <= x < wx + size[0] and wy <= y < wy + size[1]:
                    return True
            except Exception:
                continue
        return False

    def set_compact_position(self, x: int, y: int) -> None:
        self._compact_pos = (int(x), int(y))
        if self._compact:
            self._place_compact_at()

    def set_tray_available(self, available: bool) -> None:
        self._tray_available = bool(available)
        if available:
            if not self.tray_btn.winfo_ismapped():
                self.tray_btn.pack(
                    side="right", padx=2, before=self.compact_btn
                )
        else:
            self.tray_btn.pack_forget()

    # ------------------------------------------------------------------
    def _fade(
        self,
        main_target: float,
        compact_target: float,
        duration: float = 0.16,
        done: Optional[Callable[[], None]] = None,
    ) -> None:
        """Fondu croisé des deux fenêtres. Pas de resize par image."""
        try:
            start_main = float(self.win.attributes("-alpha"))
        except Exception:
            start_main = self.alpha
        try:
            start_compact = float(self.compact_win.attributes("-alpha"))
        except Exception:
            start_compact = 1.0
        t0 = time.perf_counter()
        self._animating = True

        def step() -> None:
            t = min(1.0, (time.perf_counter() - t0) / duration)
            eased = t * t * (3.0 - 2.0 * t)
            try:
                self.win.attributes(
                    "-alpha",
                    start_main + (main_target - start_main) * eased,
                )
                self.compact_win.attributes(
                    "-alpha",
                    start_compact + (compact_target - start_compact) * eased,
                )
            except Exception:
                pass
            if t < 1.0:
                self.root.after(16, step)
            else:
                try:
                    self.win.attributes("-alpha", main_target)
                    self.compact_win.attributes("-alpha", compact_target)
                except Exception:
                    pass
                self._animating = False
                if done is not None:
                    done()

        step()

    # ------------------------------------------------------------------
    def set_running(self, running: bool) -> None:
        self._running = bool(running)
        self.start_btn.set_running(self._running)
        self._dot_color = GREEN if self._running else MUTED
        self._draw_compact()

    def set_calibrated(self, calibrated: bool) -> None:
        self._calibrated = bool(calibrated)
        self.start_btn.set_enabled(self._calibrated)
        self.calib_btn.config(
            bg=("#2a2a40" if calibrated else GOLD),
            fg=(TEXT if calibrated else "#101018"),
        )

    def set_calibration_required(self) -> None:
        self.set_calibrated(False)
        self.set_status("Calibration requise, clique sur Calibrer", "error")

    def set_status(self, text: str, tone: str = "muted") -> None:
        color = TONES.get(tone, MUTED)
        self.status_label.config(text=text, fg=color)

    def set_data(
        self,
        item: Optional[str],
        quantity: Optional[int],
        observed: Optional[int],
    ) -> None:
        self.item_label.config(text=item or "Objet")
        self.lot_label.config(
            text=(f"lot x{quantity}" if quantity is not None else "")
        )
        self.price_label.config(
            text=(str(observed) if observed is not None else "")
        )


class CalibrationOverlay:
    """Éditeur de calibration : toutes les zones sur un screenshot.

    L'utilisateur peut déplacer et redimensionner chaque rectangle, puis
    valider. Les coordonnées renvoyées sont normalisées sur l'image.
    """

    ZONES = (
        ("name", "NOM", BLUE),
        ("quantity", "QUANTITÉ", GREEN),
        ("price_1", "PRIX x1", GOLD),
        ("price_10", "PRIX x10", GOLD),
        ("price_100", "PRIX x100", GOLD),
        ("price_1000", "PRIX x1000", GOLD),
    )
    MIN_SIZES = {
        "name": (24, 12),
        "quantity": (24, 12),
        "price_1": (18, 10),
        "price_10": (18, 10),
        "price_100": (18, 10),
        "price_1000": (18, 10),
    }

    def __init__(
        self,
        root: tk.Tk,
        game: Rect,
        image: Image.Image,
        initial: dict[str, Optional[tuple[float, float, float, float]]],
        on_done: Callable[[dict[str, tuple[float, float, float, float]]], None],
        on_cancel: Callable[[], None],
        on_redetect: Optional[Callable[[], None]] = None,
        font_scale: float = 1.0,
    ):
        self.root = root
        self.game = game
        self.on_done = on_done
        self.on_cancel = on_cancel
        self.on_redetect = on_redetect
        self.fs = max(1.0, min(float(font_scale), 2.5))
        self.img_w, self.img_h = image.size
        self.zones = {}
        for key, _label, _color in self.ZONES:
            rect = initial.get(key)
            if rect is None:
                rect = DEFAULT_ZONES.get(key)
            if rect is None:
                rect = (0.3, 0.3, 0.5, 0.4)
            x1, y1, x2, y2 = rect
            self.zones[key] = [
                max(0.0, min(x1 * self.img_w, self.img_w - 1)),
                max(0.0, min(y1 * self.img_h, self.img_h - 1)),
                max(0.0, min(x2 * self.img_w, self.img_w)),
                max(0.0, min(y2 * self.img_h, self.img_h)),
            ]
        price_keys = ("price_1", "price_10", "price_100", "price_1000")
        price_rects = [self.zones[key] for key in price_keys]
        common_x1 = min(rect[0] for rect in price_rects)
        common_x2 = max(rect[2] for rect in price_rects)
        for key in price_keys:
            rect = self.zones[key]
            self.zones[key] = [common_x1, rect[1], common_x2, rect[3]]
        self.include_name = bool(initial.get("name"))
        self.sel: Optional[str] = None
        self._drag_mode: Optional[str] = None
        self._drag_start = None
        self._drag_rect = None

        self.win = tk.Toplevel(root)
        self.win.title("Calibration simpliK")
        try:
            self.win.iconbitmap(str(ASSETS_DIR / "icon.ico"))
        except Exception:
            pass
        self.win.overrideredirect(True)
        hide_from_taskbar(self.win)
        self.win.attributes("-topmost", True)
        hide_from_taskbar(self.win)
        self.win.geometry(
            f"{self.img_w}x{self.img_h}+{game.x}+{game.y}"
        )
        self.win.configure(bg="#000000")

        self.canvas = tk.Canvas(
            self.win, width=self.img_w, height=self.img_h,
            bg="#000000", highlightthickness=0, cursor="crosshair",
        )
        self.canvas.pack(fill="both", expand=True)
        self._photo = ImageTk.PhotoImage(image)
        self.canvas.create_image(0, 0, anchor="nw", image=self._photo)

        banner_h = max(64, int(round(66 * self.fs)))
        self.banner = tk.Frame(self.win, bg=BANNER_BG)
        self.banner.place(x=0, y=0, relwidth=1, height=banner_h)
        self.banner.pack_propagate(False)

        text_box = tk.Frame(self.banner, bg=BANNER_BG)
        text_box.pack(side="left", fill="both", expand=True, padx=16, pady=8)
        tk.Label(
            text_box, text="Calibration HDV", bg=BANNER_BG, fg="#ffffff",
            font=_font(14 * self.fs, True), anchor="w",
        ).pack(fill="x")
        tk.Label(
            text_box,
            text="Vérifie, déplace ou redimensionne les zones, puis valide.",
            bg=BANNER_BG, fg="#c8c8d8", font=_font(9.5 * self.fs),
            anchor="w", justify="left",
            wraplength=max(300, self.img_w - 620),
        ).pack(fill="x")

        actions = tk.Frame(self.banner, bg=BANNER_BG)
        actions.pack(side="right", padx=16, pady=8)

        self.name_var = tk.BooleanVar(value=self.include_name)
        tk.Checkbutton(
            actions, text="Zone nom", variable=self.name_var,
            command=self._toggle_name, bg=BANNER_BG, fg="#d8d8e8",
            activebackground=BANNER_BG, activeforeground="#ffffff",
            selectcolor="#20202f", bd=0, highlightthickness=0,
            font=_font(9 * self.fs), cursor="hand2",
        ).pack(side="left", padx=(0, 12))

        if self.on_redetect is not None:
            tk.Button(
                actions, text="Nouvelle calibration", command=self._redetect,
                bg="#1c1c2b", fg="#ffffff", activebackground="#2b2b42",
                activeforeground="#ffffff", relief="flat", bd=0,
                font=_font(9.5 * self.fs, True), cursor="hand2", padx=14,
            ).pack(side="left", padx=(0, 8))

        tk.Button(
            actions, text="Annuler", command=self._cancel,
            bg="#2a2a40", fg="#ffffff", activebackground="#3a3a52",
            activeforeground="#ffffff", relief="flat", bd=0,
            font=_font(9.5 * self.fs, True), cursor="hand2", padx=14,
        ).pack(side="left", padx=(0, 8))
        tk.Button(
            actions, text="Valider", command=self._validate,
            bg=GOLD, fg="#101018", activebackground="#f2d888",
            activeforeground="#101018", relief="flat", bd=0,
            font=_font(9.5 * self.fs, True), cursor="hand2", padx=14,
        ).pack(side="left")

        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Motion>", self._update_cursor)
        self.canvas.bind("<Leave>", lambda _e: self.canvas.config(cursor="crosshair"))
        self.win.bind("<Escape>", lambda _e: self._cancel())
        self.win.bind("<Return>", lambda _e: self._validate())
        self.win.focus_force()
        self._redraw()

    # ------------------------------------------------------------------
    def _toggle_name(self) -> None:
        self.include_name = bool(self.name_var.get())
        if not self.include_name and self.sel == "name":
            self.sel = None
        self._redraw()

    def _visible_keys(self) -> list[str]:
        keys = [key for key, _label, _color in self.ZONES]
        if not self.include_name:
            keys.remove("name")
        return keys

    def _redraw(self) -> None:
        self.canvas.delete("zone")
        order = self._visible_keys()
        if self.sel in order:
            order.remove(self.sel)
            order.append(self.sel)
        for key in order:
            label = next(lbl for k, lbl, _c in self.ZONES if k == key)
            color = next(c for k, _lbl, c in self.ZONES if k == key)
            x1, y1, x2, y2 = self.zones[key]
            selected = key == self.sel
            self.canvas.create_rectangle(
                x1, y1, x2, y2, outline=color,
                width=(3 if selected else 2),
                fill=color, stipple=("gray25" if selected else "gray12"),
                tags="zone",
            )
            self.canvas.create_text(
                x1 + 3, max(2, y1 - 4), anchor="sw", text=label,
                fill=color, font=_font(9 * self.fs, True), tags="zone",
            )
            if selected:
                for hx, hy in self._handle_points(x1, y1, x2, y2):
                    self.canvas.create_rectangle(
                        hx - 4, hy - 4, hx + 4, hy + 4,
                        fill=color, outline="#ffffff", width=1,
                        tags="zone",
                    )
        self.canvas.tag_raise("zone")

    @staticmethod
    def _handle_points(x1, y1, x2, y2):
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        return (
            (x1, y1), (mx, y1), (x2, y1),
            (x1, my), (x2, my),
            (x1, y2), (mx, y2), (x2, y2),
        )

    def _hit_handle(self, x, y):
        if self.sel is None:
            return None
        x1, y1, x2, y2 = self.zones[self.sel]
        directions = (
            "nw", "n", "ne", "w", "e", "sw", "s", "se",
        )
        for direction, (hx, hy) in zip(
            directions, self._handle_points(x1, y1, x2, y2)
        ):
            if abs(x - hx) <= 8 and abs(y - hy) <= 8:
                return direction
        return None

    @staticmethod
    def _resize_cursor(direction: str) -> str:
        if direction in ("w", "e"):
            return "sb_h_double_arrow"
        if direction in ("n", "s"):
            return "sb_v_double_arrow"
        if direction in ("nw", "se"):
            return "size_nw_se"
        return "size_ne_sw"

    def _update_cursor(self, event) -> None:
        if self._drag_mode is not None:
            if self._drag_mode == "move":
                self.canvas.config(cursor="hand2")
            else:
                self.canvas.config(
                    cursor=self._resize_cursor(self._drag_mode)
                )
            return
        handle = self._hit_handle(event.x, event.y)
        if handle is not None:
            self.canvas.config(cursor=self._resize_cursor(handle))
            return
        if self._hit_zone(event.x, event.y) is not None:
            self.canvas.config(cursor="hand2")
            return
        self.canvas.config(cursor="crosshair")

    def _hit_zone(self, x, y):
        for key in reversed(self._visible_keys()):
            x1, y1, x2, y2 = self.zones[key]
            if x1 <= x <= x2 and y1 <= y <= y2:
                return key
        return None

    def _press(self, event) -> None:
        handle = self._hit_handle(event.x, event.y)
        if handle is not None:
            self._drag_mode = handle
            self._drag_start = (event.x, event.y)
            self._drag_rect = list(self.zones[self.sel])
            self._update_cursor(event)
            return
        key = self._hit_zone(event.x, event.y)
        self.sel = key
        if key is not None:
            self._drag_mode = "move"
            self._drag_start = (event.x, event.y)
            self._drag_rect = list(self.zones[key])
        else:
            self._drag_mode = None
            self._drag_start = None
            self._drag_rect = None
        self._redraw()
        self._update_cursor(event)

    def _motion(self, event) -> None:
        if (
            self._drag_mode is None
            or self._drag_start is None
            or self._drag_rect is None
            or self.sel is None
        ):
            return
        sx, sy = self._drag_start
        dx = event.x - sx
        dy = event.y - sy
        x1, y1, x2, y2 = self._drag_rect
        min_w, min_h = self.MIN_SIZES.get(self.sel, (16, 10))

        if self._drag_mode == "move":
            x1 += dx
            y1 += dy
            x2 += dx
            y2 += dy
            w, h = x2 - x1, y2 - y1
            x1 = max(0, min(x1, self.img_w - w))
            y1 = max(0, min(y1, self.img_h - h))
            x2 = x1 + w
            y2 = y1 + h
        else:
            if "w" in self._drag_mode:
                x1 = min(x2 - min_w, max(0, x1 + dx))
            if "e" in self._drag_mode:
                x2 = max(x1 + min_w, min(self.img_w, x2 + dx))
            if "n" in self._drag_mode:
                y1 = min(y2 - min_h, max(0, y1 + dy))
            if "s" in self._drag_mode:
                y2 = max(y1 + min_h, min(self.img_h, y2 + dy))
        self.zones[self.sel] = [x1, y1, x2, y2]
        self._redraw()

    def _release(self, event) -> None:
        self._drag_mode = None
        self._drag_start = None
        self._drag_rect = None
        self._update_cursor(event)

    def _normalized(self) -> dict[str, tuple[float, float, float, float]]:
        out = {}
        for key, _label, _color in self.ZONES:
            if key == "name" and not self.include_name:
                continue
            x1, y1, x2, y2 = self.zones[key]
            out[key] = (
                max(0.0, min(1.0, x1 / self.img_w)),
                max(0.0, min(1.0, y1 / self.img_h)),
                max(0.0, min(1.0, x2 / self.img_w)),
                max(0.0, min(1.0, y2 / self.img_h)),
            )
        return out

    def _validate(self) -> None:
        self.on_done(self._normalized())
        self._close()

    def _redetect(self) -> None:
        if self.on_redetect is not None:
            self.on_redetect()
        self._close()

    def _cancel(self) -> None:
        self.on_cancel()
        self._close()

    def _close(self) -> None:
        try:
            self.win.destroy()
        except Exception:
            pass


class LoadingOverlay:
    """Petite carte centrée avec un spinner pendant l'analyse."""

    def __init__(
        self,
        root: tk.Tk,
        font_scale: float = 1.0,
        title: str = "Analyse de l'HDV...",
        detail: str = "Détection des zones de prix",
    ):
        self.root = root
        self.fs = max(1.0, min(float(font_scale), 2.5))
        w, h = 520, 300
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        x = (sw - w) // 2
        y = (sh - h) // 2
        self.win = tk.Toplevel(root)
        self.win.title("simpliK")
        try:
            self.win.iconbitmap(str(ASSETS_DIR / "icon.ico"))
        except Exception:
            pass
        self.win.overrideredirect(True)
        hide_from_taskbar(self.win)
        self.win.attributes("-topmost", True)
        hide_from_taskbar(self.win)
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self.win.configure(
            bg=BG, highlightthickness=1, highlightbackground=BORDER
        )
        self._round_fs = 18
        _round_window(self.win, w, h, self._round_fs)

        icon_px = 72
        self._photo = _photo(ICON_PATH, icon_px)
        if self._photo is not None:
            tk.Label(
                self.win, image=self._photo, bg=BG, bd=0
            ).pack(pady=(26, 10))
        tk.Label(
            self.win, text=title, bg=BG, fg=TEXT,
            font=_font(15 * min(self.fs, 1.7), True),
        ).pack()
        tk.Label(
            self.win, text=detail, bg=BG, fg=MUTED,
            font=_font(10 * min(self.fs, 1.7)),
        ).pack(pady=(4, 14))

        self.spinner = tk.Canvas(
            self.win, width=64, height=64, bg=BG, highlightthickness=0
        )
        self.spinner.pack()
        self._angle = 0.0
        self._after: Optional[str] = None
        self._draw_spinner()
        self._spin()

    def _draw_spinner(self) -> None:
        c = self.spinner
        c.delete("all")
        c.create_oval(
            9, 9, 55, 55, outline="#2a2a40", width=6
        )
        c.create_arc(
            9, 9, 55, 55, start=self._angle, extent=105,
            style="arc", outline=GOLD, width=6,
        )

    def _spin(self) -> None:
        self._angle = (self._angle + 13.0) % 360.0
        self._draw_spinner()
        try:
            self._after = self.win.after(40, self._spin)
        except Exception:
            self._after = None

    def close(self) -> None:
        if self._after is not None:
            try:
                self.win.after_cancel(self._after)
            except Exception:
                pass
            self._after = None
        try:
            self.win.destroy()
        except Exception:
            pass

