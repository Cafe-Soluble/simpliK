"""Assistant prix HDV Dofus - panneau, calibration par cellules, clic.

Aucun clic n'est envoyé au jeu. La capture ne se fait qu'au clic (ou toutes
les `scan_interval` secondes en secours), et uniquement si Dofus est actif.
Après un clic, on capture souvent pendant `settle_seconds`, on lit dès qu'un
changement apparaît, puis on confirme le dernier état en fin de fenêtre.
"""

from __future__ import annotations

import argparse
import csv
import ctypes
import json
import queue
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
import win32clipboard
import win32event
import win32gui
from ctypes import wintypes
from PIL import Image
from rapidocr_onnxruntime import RapidOCR

from dofus_hdv import (
    Calibration,
    CalibratedReader,
    Rect,
    SellPanelData,
    ScreenCapture,
    auto_detect_calibration,
    calibration_signature,
    choose_price,
    find_game_window,
    unify_price_zones,
)
from overlay import (
    CalibrationOverlay,
    ControlOverlay,
    LoadingOverlay,
    hide_from_taskbar,
)

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
    ASSETS_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR)) / "assets"
else:
    APP_DIR = Path(__file__).resolve().parent
    ASSETS_DIR = APP_DIR / "assets"
CONFIG_PATH = APP_DIR / "config.json"
DEBUG_DIR = APP_DIR / "debug"
LOG_PATH = APP_DIR / "logs" / "prix.csv"
DEBUG_LOG_PATH = APP_DIR / "logs" / "session.log"


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
@dataclass
class Config:
    undercut: int = 1
    auto_copy: bool = True
    scan_interval: float = 2.0
    settle_seconds: float = 0.9
    ocr_threads: int = 4
    debug: bool = False
    overlay_pos: Optional[tuple[int, int]] = None
    compact_pos: Optional[tuple[int, int]] = None
    overlay_size: Optional[tuple[int, int]] = None
    font_scale: Optional[float] = None  # None = auto (DPI système)
    overlay_alpha: float = 0.95
    calibration: Optional[Calibration] = None

    @classmethod
    def load(cls, path: Path) -> "Config":
        cfg = cls()
        if not path.exists():
            cfg.save(path)
            print(f"[config] créé : {path}")
            return cfg
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[config] illisible ({exc}) - valeurs par défaut")
            return cfg
        if not isinstance(raw, dict):
            return cfg

        if isinstance(raw.get("undercut"), int) and raw["undercut"] >= 0:
            cfg.undercut = min(raw["undercut"], 1_000_000)
        if isinstance(raw.get("auto_copy"), bool):
            cfg.auto_copy = raw["auto_copy"]
        if isinstance(raw.get("scan_interval"), (int, float)):
            cfg.scan_interval = float(min(max(raw["scan_interval"], 0.2), 60.0))
        if isinstance(raw.get("settle_seconds"), (int, float)):
            cfg.settle_seconds = float(
                min(max(raw["settle_seconds"], 0.2), 3.0)
            )
        if isinstance(raw.get("ocr_threads"), int) and 1 <= raw["ocr_threads"] <= 32:
            cfg.ocr_threads = raw["ocr_threads"]
        if isinstance(raw.get("debug"), bool):
            cfg.debug = raw["debug"]

        pos = raw.get("overlay_pos")
        if (
            isinstance(pos, list)
            and len(pos) == 2
            and all(isinstance(v, int) for v in pos)
        ):
            cfg.overlay_pos = (pos[0], pos[1])

        cpos = raw.get("compact_pos")
        if (
            isinstance(cpos, list)
            and len(cpos) == 2
            and all(isinstance(v, int) for v in cpos)
        ):
            cfg.compact_pos = (cpos[0], cpos[1])

        size = raw.get("overlay_size")
        if (
            isinstance(size, list)
            and len(size) == 2
            and all(isinstance(v, int) for v in size)
        ):
            cfg.overlay_size = (size[0], size[1])

        fs = raw.get("font_scale")
        if isinstance(fs, (int, float)):
            cfg.font_scale = float(min(max(fs, 1.0), 2.5))
        else:
            cfg.font_scale = None

        alpha_cfg = raw.get("overlay_alpha")
        if isinstance(alpha_cfg, (int, float)):
            cfg.overlay_alpha = float(min(max(alpha_cfg, 0.5), 1.0))

        cfg.calibration = Calibration.from_dict(raw.get("calibration"))
        return cfg

    def save(self, path: Path) -> None:
        data = {
            "undercut": self.undercut,
            "auto_copy": self.auto_copy,
            "scan_interval": self.scan_interval,
            "settle_seconds": self.settle_seconds,
            "ocr_threads": self.ocr_threads,
            "debug": self.debug,
            "overlay_pos": list(self.overlay_pos) if self.overlay_pos else None,
            "compact_pos": list(self.compact_pos) if self.compact_pos else None,
            "overlay_size": list(self.overlay_size) if self.overlay_size else None,
            "font_scale": self.font_scale,
            "overlay_alpha": self.overlay_alpha,
            "calibration": (
                self.calibration.to_dict() if self.calibration else None
            ),
        }
        path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


# ---------------------------------------------------------------------------
# Journal de session
# ---------------------------------------------------------------------------
class SessionLog:
    """Journal horodaté, écrit dans logs/session.log et dans la console."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._fh = path.open("w", encoding="utf-8")
        self._t0 = time.perf_counter()
        self._lock = threading.Lock()
        self.write("SESSION", f"start {datetime.now():%Y-%m-%d %H:%M:%S}")

    def write(
        self, tag: str, message: str, *, console: bool = True
    ) -> None:
        with self._lock:
            elapsed = time.perf_counter() - self._t0
            line = f"{elapsed:9.3f}s [{tag:8}] {message}"
            try:
                self._fh.write(line + "\n")
                self._fh.flush()
            except Exception:
                pass
            if console:
                print(line)

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# DPI / priorité / presse-papier / log
# ---------------------------------------------------------------------------
def set_dpi_awareness() -> None:
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


def system_scale() -> float:
    """Échelle lue depuis Windows (168 DPI -> 1.75)."""
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
        return max(1.0, min(2.5, dpi / 96.0))
    except Exception:
        return 1.0


def set_below_normal_priority() -> None:
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetPriorityClass(
            kernel32.GetCurrentProcess(), 0x00004000
        )
    except Exception:
        pass


def copy_to_clipboard(text: str) -> bool:
    last_error = None
    for _ in range(20):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(
                    text, win32clipboard.CF_UNICODETEXT
                )
            finally:
                win32clipboard.CloseClipboard()
            return True
        except Exception as exc:
            last_error = exc
            time.sleep(0.05)
    print(f"[presse-papier] échec : {last_error}")
    return False


def log_price(
    item: str, quantity: int, observed: int, copied: int, score: float
) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        new_file = not LOG_PATH.exists()
        encoding = "utf-8-sig" if new_file else "utf-8"
        with LOG_PATH.open("a", newline="", encoding=encoding) as handle:
            writer = csv.writer(handle, delimiter=";")
            if new_file:
                writer.writerow(
                    ["date", "objet", "lot", "prix_hdv", "prix_copie", "confiance"]
                )
            writer.writerow(
                [
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    item,
                    quantity,
                    observed,
                    copied,
                    f"{score:.2f}",
                ]
            )
    except Exception as exc:
        print(f"[log] {exc}")


def print_data(data: SellPanelData) -> None:
    print(f"  Objet    : {data.item}")
    print(f"  Quantité : {data.quantity}")
    if data.error:
        print(f"  Erreur   : {data.error}")
        return
    for row in data.rows:
        print(f"    lot {row.lot:>5}  ->  {row.price:>12}   (conf. {row.score:.2f})")


# ---------------------------------------------------------------------------
# Interface + boucle
# ---------------------------------------------------------------------------
def run_control(
    config: Config,
    reader: CalibratedReader,
    capture: ScreenCapture,
    session: SessionLog,
    start_compact: bool = True,
) -> None:
    root = tk.Tk()
    root.title("simpliK")
    try:
        root.iconbitmap(str(ASSETS_DIR / "icon.ico"))
    except Exception:
        pass
    root.overrideredirect(True)
    hide_from_taskbar(root)
    root.withdraw()
    state = {
        "running": False,
        "scan_at": 0.0,
        "last_scan": 0.0,
        "last_sig": None,
        "last_copied": None,
        "calib": None,
        "calibrating": False,
        "auto_pos": False,
        "click_time": None,
        "pause_key": None,
        "settle_active": False,
        "settle_until": 0.0,
        "settle_next": 0.0,
        "settle_baseline": None,
        "settle_ocr_sig": None,
        "settle_display_sig": None,
        "settle_last_ocr_at": 0.0,
        "settle_first_price_at": 0.0,
        "settle_first_price_value": None,
        "settle_client": None,
        "settle_view": None,
        "settle_sig": None,
        "quick_retry": 0,
    }

    # File de clics : chaque clic peut déclencher la détection.
    clicks: queue.Queue = queue.Queue()
    tray_icon = None

    def click_watcher() -> None:
        user32 = ctypes.windll.user32
        previous = False
        while True:
            pressed = bool(user32.GetAsyncKeyState(0x01) & 0x8000)
            if pressed and not previous:
                click_time = time.monotonic()
                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                fg = user32.GetForegroundWindow()
                session.write(
                    "CLICK", f"fg=0x{fg:X} pos={pt.x},{pt.y}"
                )
                clicks.put((click_time, pt.x, pt.y, fg))
            previous = pressed
            time.sleep(0.006)

    threading.Thread(target=click_watcher, daemon=True).start()

    def save_move(x: int, y: int) -> None:
        state["auto_pos"] = False
        config.overlay_pos = (x, y)
        session.write("SETTINGS", f"move {x},{y}")
        try:
            config.save(CONFIG_PATH)
        except Exception:
            pass

    def save_size(width: int, height: int) -> None:
        config.overlay_size = (width, height)
        session.write("SETTINGS", f"size {width}x{height}")
        try:
            config.save(CONFIG_PATH)
        except Exception:
            pass

    def save_settings(
        scale: float, width: int, height: int, alpha: float
    ) -> None:
        config.font_scale = scale
        config.overlay_size = (width, height)
        config.overlay_alpha = alpha
        session.write(
            "SETTINGS",
            f"font={scale:.2f} size={width}x{height} alpha={alpha:.2f}",
        )
        try:
            config.save(CONFIG_PATH)
        except Exception:
            pass

    def save_compact_pos(x: int, y: int) -> None:
        config.compact_pos = (x, y)
        session.write("SETTINGS", f"compact_pos {x},{y}")
        try:
            config.save(CONFIG_PATH)
        except Exception:
            pass

    def hide_to_tray_log() -> None:
        session.write("TRAY", "hidden to notification area")

    def maybe_compact() -> None:
        if not state["calibrating"]:
            overlay.auto_compact_if_stopped()

    def toggle() -> None:
        if state["running"]:
            state["running"] = False
            state["last_sig"] = None
            state["last_copied"] = None
            state["scan_at"] = 0.0
            state["click_time"] = None
            state["settle_active"] = False
            state["quick_retry"] = 0
            overlay.set_running(False)
            overlay.set_status("Arrêté", "muted")
            session.write("RUN", "stop")
            root.after(900, maybe_compact)
            return
        if config.calibration is None:
            overlay.set_calibration_required()
            session.write("RUN", "start refused: calibration missing")
            return
        state["running"] = True
        state["last_sig"] = None
        state["last_copied"] = None
        state["scan_at"] = time.monotonic() + 0.1
        state["click_time"] = None
        state["settle_active"] = False
        state["quick_retry"] = 0
        overlay.set_running(True)
        overlay.set_status("En attente - clique dans Dofus", "wait")
        session.write("RUN", "start")

    def close() -> None:
        nonlocal tray_icon
        if tray_icon is not None:
            try:
                tray_icon.stop()
            except Exception:
                pass
            tray_icon = None
        try:
            config.save(CONFIG_PATH)
        except Exception:
            pass
        root.quit()

    def begin_calibration(force_full: bool) -> None:
        session.write("CAL", f"request full={int(force_full)}")
        state["calibrating"] = True
        state["running"] = False
        state["settle_active"] = False
        overlay.set_running(False)
        win = find_game_window()
        if win is None:
            state["calibrating"] = False
            session.write("CAL", "abort: game not found")
            overlay.set_status(
                "Ouvre Dofus d'abord (fenêtre non minimisée)", "error"
            )
            return
        session.write(
            "CAL", f"bring front hwnd=0x{win.hwnd:X} rect={win.rect}"
        )
        overlay.win.withdraw()
        overlay.compact_win.withdraw()
        try:
            # Ne PAS utiliser SW_RESTORE : cela dé-maximise la fenêtre Dofus.
            if win32gui.IsIconic(win.hwnd):
                win32gui.ShowWindow(win.hwnd, 9)
            win32gui.BringWindowToTop(win.hwnd)
            win32gui.SetForegroundWindow(win.hwnd)
        except Exception:
            pass
        root.after(350, lambda: start_calibration(win, force_full))

    def calibrate() -> None:
        if state["calib"] is not None or state["calibrating"]:
            return
        # Avec une calibration existante, on ouvre d'abord les anciennes
        # zones. Sans calibration, on lance la détection complète.
        begin_calibration(force_full=config.calibration is None)

    def saved_zones() -> dict:
        cal = config.calibration
        if cal is None:
            return {}
        zones = {
            "name": cal.name,
            "quantity": cal.quantity,
            "price_1": cal.price_1,
            "price_10": cal.price_10,
            "price_100": cal.price_100,
            "price_1000": cal.price_1000,
        }
        unify_price_zones(zones)
        return zones

    def start_calibration(win, force_full: bool) -> None:
        if win32gui.GetForegroundWindow() != win.hwnd:
            state["calibrating"] = False
            session.write(
                "CAL",
                f"abort: foreground=0x{win32gui.GetForegroundWindow():X} "
                f"game=0x{win.hwnd:X}",
            )
            overlay.show()
            overlay.set_status(
                "Clique dans Dofus, puis relance Calibrer", "error"
            )
            return

        try:
            shot = capture.grab(win.rect)
        except Exception as exc:
            state["calibrating"] = False
            session.write("CAL", f"capture error={exc}")
            overlay.show()
            overlay.set_status(f"Capture impossible : {exc}", "error")
            return
        if shot is None or shot.size == 0:
            state["calibrating"] = False
            session.write("CAL", "capture empty")
            overlay.show()
            overlay.set_status("Capture vide - relance Calibrer", "error")
            return
        session.write(
            "CAL",
            f"capture {shot.shape[1]}x{shot.shape[0]} full={int(force_full)}",
        )
        editor_scale = config.font_scale or system_scale()

        def done(rects: dict) -> None:
            try:
                config.calibration = Calibration(
                    name=rects.get("name"),
                    quantity=rects["quantity"],
                    price_1=rects["price_1"],
                    price_10=rects["price_10"],
                    price_100=rects["price_100"],
                    price_1000=rects["price_1000"],
                    ref_width=shot.shape[1],
                    ref_height=shot.shape[0],
                )
                config.save(CONFIG_PATH)
            except Exception as exc:
                print(f"[calibration] {exc}")
            state["calib"] = None
            state["calibrating"] = False
            state["running"] = False
            state["last_sig"] = None
            state["last_copied"] = None
            state["scan_at"] = 0.0
            overlay.set_data("Objet", None, None)
            overlay.show()
            overlay.set_calibrated(True)
            overlay.set_running(False)
            overlay.set_status(
                "Calibration enregistrée - clique sur Démarrer", "ok"
            )
            session.write(
                "CAL",
                f"saved ref={shot.shape[1]}x{shot.shape[0]} "
                f"keys={sorted(rects)}",
            )

        def cancel() -> None:
            state["calib"] = None
            state["calibrating"] = False
            overlay.show()
            overlay.set_status("Calibration annulée", "muted")
            session.write("CAL", "cancelled")

        def redetect() -> None:
            state["calib"] = None
            state["calibrating"] = True
            session.write("CAL", "redetect requested")
            root.after(180, lambda: begin_calibration(True))

        def open_editor(zones, loader=None, source="") -> None:
            if loader is not None:
                loader.close()
            if zones is None or not zones:
                zones = saved_zones()
            if not zones:
                zones = {}
            unify_price_zones(zones)
            session.write(
                "CAL", f"editor source={source} zones={sorted(zones)}"
            )
            pil_image = Image.fromarray(
                cv2.cvtColor(shot, cv2.COLOR_BGR2RGB)
            )
            try:
                state["calib"] = CalibrationOverlay(
                    root, win.rect, pil_image, zones, done, cancel,
                    on_redetect=redetect,
                    font_scale=editor_scale,
                )
            except Exception as exc:
                state["calibrating"] = False
                session.write("CAL", f"editor error={exc}")
                overlay.show()
                overlay.set_status(
                    f"Calibration impossible : {exc}", "error"
                )
                return
            session.write(
                "CAL",
                f"editor shown rect={win.rect} font={editor_scale:.2f}",
            )

        if not force_full and config.calibration is not None:
            open_editor(saved_zones(), None, "saved")
            return

        loader = LoadingOverlay(
            root,
            font_scale=editor_scale,
            title="Analyse de l'HDV...",
            detail="Détection des zones de prix",
        )
        results: queue.Queue = queue.Queue()

        def analyze() -> None:
            try:
                zones = auto_detect_calibration(
                    shot, reader.engine, config.calibration
                )
                error = None
            except Exception as exc:
                zones = None
                error = str(exc)
            results.put((zones, error))

        threading.Thread(target=analyze, daemon=True).start()

        def poll() -> None:
            try:
                zones, error = results.get_nowait()
            except queue.Empty:
                try:
                    if loader.win.winfo_exists():
                        root.after(80, poll)
                except Exception:
                    pass
                return
            if error:
                session.write("CAL", f"autodetect error={error}")
            if zones is None:
                zones = saved_zones()
            open_editor(zones, loader, "auto")

        root.after(80, poll)

    scale = config.font_scale if config.font_scale else system_scale()
    default_size = config.overlay_size or (
        int(round(ControlOverlay.DEFAULT_W * scale)),
        int(round(ControlOverlay.DEFAULT_H * scale)),
    )
    overlay = ControlOverlay(
        root,
        toggle,
        calibrate,
        close,
        hide_to_tray_log,
        save_move,
        save_size,
        save_settings,
        save_compact_pos,
        size=default_size,
        font_scale=scale,
        alpha=config.overlay_alpha,
    )
    win0 = find_game_window()
    if config.overlay_pos is not None:
        pos = config.overlay_pos
    elif win0 is not None:
        # Zone vide de l'HDV, à droite des champs et à gauche de l'inventaire.
        pos = (
            win0.rect.x + int((win0.rect.w - overlay.w) * 0.58),
            win0.rect.y + int((win0.rect.h - overlay.h) * 0.35),
        )
    else:
        pos = (
            max(20, (root.winfo_screenwidth() - overlay.w) // 2),
            30,
        )
    overlay.set_position(*pos)
    if config.calibration is not None and win0 is not None:
        try:
            _view, union = config.calibration.view(win0.rect.w, win0.rect.h)
            ux1 = win0.rect.x + union.x
            uy1 = win0.rect.y + union.y
            ux2 = ux1 + union.w
            uy2 = uy1 + union.h
            px1, py1 = pos
            px2, py2 = px1 + overlay.w, py1 + overlay.h
            overlaps = not (
                px2 <= ux1 or px1 >= ux2 or py2 <= uy1 or py1 >= uy2
            )
            if overlaps:
                new_x = ux2 + 16
                if new_x + overlay.w > root.winfo_screenwidth():
                    new_x = max(0, ux1 - overlay.w - 16)
                new_y = max(
                    0,
                    min(py1, root.winfo_screenheight() - overlay.h),
                )
                pos = (new_x, new_y)
                overlay.set_position(*pos)
                session.write(
                    "UI", f"panel moved away from calibrated cells {pos}"
                )
        except Exception:
            pass
    compact_start = config.compact_pos or pos
    overlay.set_compact_position(*compact_start)
    state["auto_pos"] = config.overlay_pos is None and win0 is None
    if config.calibration is None:
        overlay.set_calibration_required()
    else:
        overlay.set_calibrated(True)
        overlay.set_status("Arrêté - clique sur Démarrer", "muted")

    # Icône dans la zone de notification Windows.
    tray_commands: queue.Queue = queue.Queue()
    try:
        import pystray

        tray_image = Image.open(ASSETS_DIR / "icon.png").convert("RGBA")
        menu = pystray.Menu(
            pystray.MenuItem(
                "Ouvrir",
                lambda *_: tray_commands.put("open"),
                default=True,
            ),
            pystray.MenuItem(
                "Réduire en icône",
                lambda *_: tray_commands.put("compact"),
            ),
            pystray.MenuItem(
                "Quitter",
                lambda *_: tray_commands.put("quit"),
            ),
        )
        tray_icon = pystray.Icon(
            "simpliK", tray_image, "simpliK - prix HDV", menu
        )
        tray_icon.run_detached()
        overlay.set_tray_available(True)
        session.write("TRAY", "icon started")
    except Exception as exc:
        tray_icon = None
        overlay.set_tray_available(False)
        session.write("TRAY", f"unavailable: {exc}")

    def poll_tray() -> None:
        try:
            while True:
                cmd = tray_commands.get_nowait()
                if cmd == "open":
                    if not state["calibrating"]:
                        overlay.show_from_tray()
                elif cmd == "compact":
                    if not state["calibrating"]:
                        overlay.compact()
                elif cmd == "quit":
                    close()
                    return
        except queue.Empty:
            pass
        root.after(150, poll_tray)

    if tray_icon is not None:
        root.after(150, poll_tray)

    if start_compact and config.calibration is not None:
        overlay.start_compact()
    else:
        overlay.show()
    session.write(
        "UI",
        f"panel={overlay.w}x{overlay.h}@{pos} font={scale:.2f} "
        f"calibrated={config.calibration is not None} "
        f"compact={int(overlay.is_compact)}",
    )

    def schedule(delay: float) -> None:
        root.after(max(10, int(delay * 1000)), scan)

    sig_cells = ("name", "qty", "p1", "p10", "p100", "p1000")

    def grab_union(calib, win):
        view_calib, union = calib.view(win.rect.w, win.rect.h)
        region = Rect(
            win.rect.x + union.x,
            win.rect.y + union.y,
            union.w,
            union.h,
        )
        t_cap = time.perf_counter()
        client = capture.grab(region)
        return client, view_calib, union, (time.perf_counter() - t_cap) * 1000

    def do_read(client, view_calib, *, final: bool) -> bool:
        """Lit, affiche et copie. Appelé à chaque changement, puis en final."""
        t_read = time.perf_counter()
        data = reader.read_price(client, view_calib)
        read_end = time.perf_counter()
        read_ms = (read_end - t_read) * 1000
        session.write(
            "PRICE",
            f"ms={read_ms:.1f} final={int(final)} item={data.item!r} "
            f"qty={data.quantity} "
            f"rows={[(r.lot, r.price) for r in data.rows]} "
            f"err={data.error}",
            console=final,
        )
        if config.debug:
            DEBUG_DIR.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(DEBUG_DIR / "client.png"), client)

        if data.error:
            if final:
                # Une erreur vient souvent d'un état transitoire du client.
                # On tente une fois une lecture rapide, puis on laisse le
                # scan de secours reprendre.
                state["last_sig"] = None
                if state["quick_retry"] == 0:
                    state["quick_retry"] = 1
                    state["scan_at"] = time.monotonic() + 0.2
                    session.write("READ", "retry_in=200ms")
                    overlay.set_status("Nouvelle tentative...", "wait")
                else:
                    state["quick_retry"] = 0
                    state["click_time"] = None
                    state["settle_first_price_at"] = 0.0
                    state["settle_first_price_value"] = None
                    overlay.set_status(data.error, "error")
            else:
                session.write(
                    "UPDATE", f"read_error={data.error}", console=False
                )
            return False

        choice = choose_price(data, config.undercut)
        if choice is None:
            state["quick_retry"] = 0
            if final:
                state["click_time"] = None
                state["settle_first_price_at"] = 0.0
                state["settle_first_price_value"] = None
                overlay.set_status(
                    f"Aucun lot x{data.quantity} en vente", "error"
                )
            else:
                session.write(
                    "UPDATE", f"no_lot qty={data.quantity}", console=False
                )
            return False
        state["quick_retry"] = 0

        # Signature du presse-papier sans le nom : le nom arrive après.
        price_sig = (choice.quantity, choice.observed, choice.copied)
        copy_needed = config.auto_copy and price_sig != state["last_copied"]
        if not config.auto_copy:
            status = "Copie auto désactivée"
            tone = "wait"
        elif copy_needed:
            status = "Prix lu - copie..."
            tone = "wait"
        else:
            status = "Prix copié"
            tone = "ok"

        # 1) Le prix d'abord : l'overlay, pas le presse-papier.
        overlay.set_data(data.item, choice.quantity, choice.copied)
        overlay.set_status(status, tone)
        root.update_idletasks()
        price_done = time.perf_counter()
        display_ms = (price_done - read_end) * 1000
        session.write(
            "DISPLAY",
            f"final={int(final)} ms={display_ms:.1f}",
            console=final,
        )
        if state["settle_first_price_at"] == 0.0:
            state["settle_first_price_at"] = price_done
            state["settle_first_price_value"] = price_sig

        # 2) Copie ensuite : un presse-papier verrouillé ne retarde plus
        #    l'affichage du prix.
        copied_now = False
        copy_ms = 0.0
        if copy_needed:
            t_copy = time.perf_counter()
            if copy_to_clipboard(str(choice.copied)):
                state["last_copied"] = price_sig
                copied_now = True
                overlay.set_status("Prix copié", "ok")
            else:
                overlay.set_status("Presse-papier indisponible", "error")
            copy_ms = (time.perf_counter() - t_copy) * 1000
            root.update_idletasks()
            session.write(
                "COPY",
                f"final={int(final)} ok={copied_now} ms={copy_ms:.1f} "
                f"value={choice.copied}",
                console=final,
            )
        else:
            session.write(
                "COPY",
                f"final={int(final)} skipped needed={copy_needed}",
                console=final,
            )

        # 3) Le nom en dernier, après le prix et la copie.
        t_name = time.perf_counter()
        name = reader.read_name(client, view_calib)
        name_ms = (time.perf_counter() - t_name) * 1000
        if final:
            session.write("NAME", f"ms={name_ms:.1f} value={name!r}")
        if name and name != data.item:
            data.item = name
            overlay.set_data(name, choice.quantity, choice.copied)
            root.update_idletasks()

        click_to_price = None
        first_price = None
        if state["click_time"] is not None:
            click_to_price = (price_done - state["click_time"]) * 1000
            if state["settle_first_price_at"] > 0.0:
                first_price = (
                    state["settle_first_price_at"] - state["click_time"]
                ) * 1000
        tag = "DONE" if final else "UPDATE"
        session.write(
            tag,
            f"first_price_ms="
            f"{first_price if first_price is not None else '-'} "
            f"click_to_price_ms="
            f"{click_to_price if click_to_price is not None else '-'} "
            f"read_ms={read_ms:.1f} display_ms={display_ms:.1f} "
            f"copy_ms={copy_ms:.1f} name_ms={name_ms:.1f}",
            console=final,
        )

        if final:
            log_price(
                data.item, choice.quantity, choice.observed,
                choice.copied, choice.score,
            )
            latency = int(first_price) if first_price is not None else None
            final_latency = (
                int(click_to_price) if click_to_price is not None else None
            )
            corrected = (
                state["settle_first_price_value"] is not None
                and state["settle_first_price_value"] != price_sig
            )
            extra = ""
            if latency is not None:
                extra = f" | clic-prix {latency} ms"
                if corrected and final_latency is not None:
                    extra += f" (corrigé à {final_latency} ms)"
            clip_ok = config.auto_copy and state["last_copied"] == price_sig
            label = "copié" if clip_ok else "prix"
            print(
                f"[{datetime.now():%H:%M:%S}] {data.item} | "
                f"lot x{choice.quantity} | HDV {choice.observed} | "
                f"{label} {choice.copied} | {read_ms:.0f} ms{extra}"
            )
            state["click_time"] = None
            state["settle_first_price_at"] = 0.0
            state["settle_first_price_value"] = None
        return True

    def scan() -> None:
        try:
            now = time.monotonic()

            # On draine les clics détectés par le thread dédié. Même si un
            # clic arrive pendant une lecture, il est conservé et traité au
            # prochain scan (pas d'attente du scan de secours à 2 s).
            latest_click = None
            try:
                while True:
                    latest_click = clicks.get_nowait()
            except queue.Empty:
                pass
            if latest_click is not None:
                c_t, c_x, c_y, c_fg = latest_click
                if overlay.contains_screen_point(c_x, c_y):
                    session.write(
                        "QUEUE",
                        f"ignored ui pos={c_x},{c_y}",
                        console=False,
                    )
                    latest_click = None
                else:
                    session.write(
                        "QUEUE",
                        f"age_ms={(now - c_t) * 1000:.0f} "
                        f"pos={c_x},{c_y} fg=0x{c_fg:X} "
                        f"running={state['running']}",
                    )
            if latest_click is not None and state["running"]:
                click_t = latest_click[0]
                state["scan_at"] = click_t + 0.02
                state["click_time"] = click_t
                state["settle_active"] = True
                state["settle_until"] = click_t + config.settle_seconds
                state["settle_next"] = click_t + 0.08
                state["settle_baseline"] = state["last_sig"]
                state["settle_ocr_sig"] = None
                state["settle_display_sig"] = None
                state["settle_last_ocr_at"] = 0.0
                state["settle_first_price_at"] = 0.0
                state["settle_first_price_value"] = None
                state["settle_client"] = None
                state["settle_view"] = None
                state["settle_sig"] = None
                state["quick_retry"] = 0
                session.write(
                    "SETTLE",
                    f"start window={config.settle_seconds * 1000:.0f}ms",
                )

            if not state["running"]:
                schedule(0.15)
                return

            calib = config.calibration
            if calib is None:
                state["running"] = False
                overlay.set_running(False)
                overlay.set_calibration_required()
                schedule(0.2)
                return

            clicked = state["scan_at"] > 0.0
            if not state["settle_active"] and now < state["scan_at"]:
                schedule(0.01)
                return

            if not state["settle_active"]:
                if not clicked and now - state["last_scan"] < config.scan_interval:
                    schedule(0.02)
                    return
                click_age = None
                if state["click_time"] is not None:
                    click_age = (now - state["click_time"]) * 1000
                session.write(
                    "SCAN",
                    f"trigger={'click' if clicked else 'fallback'} "
                    f"click_age_ms={click_age if click_age is not None else '-'} "
                    f"since_scan_ms={(now-state['last_scan'])*1000:.0f}",
                )
            elif clicked:
                session.write("SCAN", "trigger=click settle")
            state["scan_at"] = 0.0

            win = find_game_window()
            if win is None:
                state["last_scan"] = now
                state["last_sig"] = None
                state["last_copied"] = None
                state["click_time"] = None
                state["settle_active"] = False
                state["quick_retry"] = 0
                overlay.set_status("Fenêtre Dofus introuvable", "error")
                schedule(0.25)
                return

            if state.get("auto_pos"):
                overlay.set_position(
                    win.rect.x + int((win.rect.w - overlay.w) * 0.58),
                    win.rect.y + int((win.rect.h - overlay.h) * 0.35),
                )
                state["auto_pos"] = False

            fg = win32gui.GetForegroundWindow()
            if fg != win.hwnd:
                if state.get("pause_key") != (fg, win.hwnd):
                    session.write(
                        "PAUSE", f"fg=0x{fg:X} game=0x{win.hwnd:X}"
                    )
                    state["pause_key"] = (fg, win.hwnd)
                state["last_scan"] = now
                state["last_sig"] = None
                state["last_copied"] = None
                state["click_time"] = None
                state["settle_active"] = False
                state["quick_retry"] = 0
                overlay.set_status("En pause, clique dans Dofus", "muted")
                schedule(0.20)
                return
            state["pause_key"] = None

            if state["settle_active"]:
                # Après un clic, on capture souvent et on lit dès qu'un
                # changement apparaît. On continue jusqu'à la fin de la
                # fenêtre pour corriger si le client finit de basculer.
                if (
                    now >= state["settle_next"]
                    or now >= state["settle_until"]
                ):
                    try:
                        client, view_calib, union, cap_ms = grab_union(
                            calib, win
                        )
                    except Exception as exc:
                        state["settle_active"] = False
                        state["click_time"] = None
                        state["settle_first_price_at"] = 0.0
                        state["settle_first_price_value"] = None
                        state["settle_client"] = None
                        state["settle_view"] = None
                        state["settle_ocr_sig"] = None
                        state["settle_display_sig"] = None
                        state["settle_last_ocr_at"] = 0.0
                        session.write("SETTLE", f"capture error={exc}")
                        overlay.set_status(
                            f"Capture impossible : {exc}", "error"
                        )
                        schedule(0.1)
                        return
                    state["settle_client"] = client
                    state["settle_view"] = view_calib
                    sig = calibration_signature(client, view_calib)
                    state["settle_sig"] = sig
                    age = -1.0
                    if state["click_time"] is not None:
                        age = (now - state["click_time"]) * 1000
                    base = state["settle_baseline"]
                    if base is None:
                        diff = "all"
                    else:
                        diff = ",".join(
                            sig_cells[i]
                            for i, (a, b) in enumerate(zip(sig, base))
                            if a != b
                        ) or "-"
                    session.write(
                        "SETTLE",
                        f"capture t={age:.0f}ms cap={cap_ms:.1f}ms "
                        f"union={union.w}x{union.h} diff={diff}",
                        console=False,
                    )
                    state["settle_next"] = now + 0.07
                    changed = base is None or sig != base
                    throttle_ok = (
                        state["settle_last_ocr_at"] == 0.0
                        or time.monotonic() - state["settle_last_ocr_at"]
                        >= 0.12
                    )
                    if (
                        now < state["settle_until"]
                        and changed
                        and sig != state["settle_ocr_sig"]
                        and throttle_ok
                    ):
                        state["settle_ocr_sig"] = sig
                        state["settle_last_ocr_at"] = time.monotonic()
                        session.write(
                            "SETTLE", f"read t={age:.0f}ms", console=False
                        )
                        if do_read(client, view_calib, final=False):
                            state["settle_display_sig"] = sig
                            state["last_sig"] = sig

                if now < state["settle_until"]:
                    schedule(0.02)
                    return

                # Fin de la fenêtre : dernière capture et lecture finale.
                state["settle_active"] = False
                state["last_scan"] = now
                sig = state["settle_sig"]
                if sig is None:
                    session.write("SETTLE", "end no capture")
                    state["click_time"] = None
                    state["settle_first_price_at"] = 0.0
                    state["settle_first_price_value"] = None
                    state["settle_client"] = None
                    state["settle_view"] = None
                    state["settle_ocr_sig"] = None
                    state["settle_display_sig"] = None
                    state["settle_last_ocr_at"] = 0.0
                    schedule(0.03)
                    return
                if (
                    sig == state["settle_baseline"]
                    and state["settle_display_sig"] is None
                ):
                    session.write("SETTLE", "end no change")
                    state["click_time"] = None
                    state["settle_first_price_at"] = 0.0
                    state["settle_first_price_value"] = None
                    state["settle_client"] = None
                    state["settle_view"] = None
                    state["settle_ocr_sig"] = None
                    state["settle_display_sig"] = None
                    state["settle_last_ocr_at"] = 0.0
                    schedule(0.03)
                    return
                client = state["settle_client"]
                view_calib = state["settle_view"]
                total_ms = -1.0
                if state["click_time"] is not None:
                    total_ms = (now - state["click_time"]) * 1000
                session.write(
                    "SETTLE",
                    f"end final total_ms={total_ms:.0f} "
                    f"displayed={state['settle_display_sig'] is not None}",
                )
                state["last_sig"] = sig
                ok = do_read(client, view_calib, final=True)
                state["settle_client"] = None
                state["settle_view"] = None
                state["settle_ocr_sig"] = None
                state["settle_display_sig"] = None
                state["settle_last_ocr_at"] = 0.0
                if not ok:
                    schedule(0.05)
                    return
                schedule(0.03)
                return
            else:
                # Capture uniquement de la zone utile (nom + quantité + 4 prix),
                # pas toute la fenêtre : quelques ms au lieu de ~80 ms.
                try:
                    client, view_calib, union, cap_ms = grab_union(
                        calib, win
                    )
                except Exception as exc:
                    state["last_scan"] = now
                    session.write("CAPTURE", f"error={exc}")
                    overlay.set_status(
                        f"Capture impossible : {exc}", "error"
                    )
                    schedule(0.1)
                    return
                state["last_scan"] = now
                session.write(
                    "CAPTURE",
                    f"union={union.w}x{union.h}@{union.x},{union.y} "
                    f"ms={cap_ms:.1f}",
                )

                t_sig = time.perf_counter()
                sig = calibration_signature(client, view_calib)
                sig_ms = (time.perf_counter() - t_sig) * 1000
                if sig == state["last_sig"]:
                    session.write("SIG", f"unchanged ms={sig_ms:.1f}")
                    schedule(0.03)
                    return
                state["last_sig"] = sig
                session.write("SIG", f"changed ms={sig_ms:.1f}")

                ok = do_read(client, view_calib, final=True)
                if not ok:
                    schedule(0.05)
                    return
                schedule(0.03)
        except Exception as exc:
            import traceback

            traceback.print_exc()
            overlay.set_status(f"Erreur : {exc}", "error")
            schedule(1.0)

    print(
        f"Panneau prêt (police {int(round(scale * 100))} %"
        f"{' auto' if config.font_scale is None else ''}).\n"
        "- Calibrer : screenshot du jeu, zones détectées, ajuste puis valide.\n"
        "- Démarrer : détection aux clics (et toutes les "
        f"{config.scan_interval:g} s en secours).\n"
        "- Arrêter : compacte le panneau en icône.\n"
        "- Icône de notification : Ouvrir, Réduire ou Quitter."
    )
    root.after(120, scan)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            root.destroy()
        except Exception:
            pass


# ---------------------------------------------------------------------------
_CONSOLE_FILE = None


def _ensure_streams() -> None:
    """pythonw n'a pas de console : redirige les print vers un fichier."""
    global _CONSOLE_FILE
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        log_dir = APP_DIR / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        _CONSOLE_FILE = open(
            log_dir / "console.log", "w", encoding="utf-8", buffering=1
        )
        if sys.stdout is None:
            sys.stdout = _CONSOLE_FILE
        if sys.stderr is None:
            sys.stderr = _CONSOLE_FILE
    except Exception:
        pass


def main() -> int:
    mutex = None
    try:
        mutex = win32event.CreateMutex(
            None, False, "simpliK_hdv_price_single"
        )
        if ctypes.windll.kernel32.GetLastError() == 183:
            ctypes.windll.user32.MessageBoxW(
                0,
                "simpliK est déjà lancé. Utilise l'icône flottante ou "
                "l'icône de la zone de notification.",
                "simpliK",
                0x40,
            )
            return 0
    except Exception:
        mutex = None
    _ensure_streams()
    parser = argparse.ArgumentParser(
        description="Assistant passif de prix HDV Dofus"
    )
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--image", type=str)
    args = parser.parse_args()

    set_dpi_awareness()
    set_below_normal_priority()
    session = SessionLog(DEBUG_LOG_PATH)
    try:
        screen_w = ctypes.windll.user32.GetSystemMetrics(0)
        screen_h = ctypes.windll.user32.GetSystemMetrics(1)
        session.write(
            "SESSION",
            f"python={sys.version.split()[0]} screen={screen_w}x{screen_h} "
            f"dpi={system_scale():.2f}",
        )

        config = Config.load(CONFIG_PATH)
        if args.debug:
            config.debug = True
        session.write(
            "CONFIG",
            f"undercut={config.undercut} auto_copy={config.auto_copy} "
            f"scan={config.scan_interval} settle={config.settle_seconds} "
            f"threads={config.ocr_threads} "
            f"font={config.font_scale} overlay={config.overlay_size}@"
            f"{config.overlay_pos} calib="
            f"{'yes' if config.calibration else 'no'}",
        )
        if config.calibration is not None:
            calib = config.calibration
            session.write(
                "CALIB",
                f"ref={calib.ref_width}x{calib.ref_height} "
                f"name={'yes' if calib.name else 'no'}",
            )

        win0 = find_game_window()
        session.write(
            "GAME",
            (
                f"hwnd=0x{win0.hwnd:X} rect={win0.rect} title={win0.title!r}"
                if win0 is not None else "not found"
            ),
        )

        if config.calibration is None and (args.once or args.image):
            session.write("ERROR", "calibration required")
            print("Calibration requise : lance l'outil et clique sur Calibrer.")
            return 1

        print("Chargement de l'OCR...")
        t_load = time.perf_counter()
        engine = RapidOCR(intra_op_num_threads=config.ocr_threads)
        engine(np.zeros((64, 128, 3), dtype=np.uint8))
        session.write(
            "OCR",
            f"load+warmup ms={(time.perf_counter()-t_load)*1000:.0f} "
            f"threads={config.ocr_threads}",
        )
        reader = CalibratedReader(engine, DEBUG_DIR if config.debug else None)
        capture = ScreenCapture()

        if args.image:
            img = cv2.imread(args.image)
            if img is None:
                session.write("ERROR", f"image illisible: {args.image}")
                print(f"Image illisible : {args.image}")
                return 1
            data = reader.read(img, config.calibration)
            print_data(data)
            session.write(
                "IMAGE",
                f"item={data.item!r} qty={data.quantity} err={data.error}",
            )
            if data.error:
                return 1
            choice = choose_price(data, config.undercut)
            if choice is not None:
                print(
                    f"  -> lot x{choice.quantity} : HDV {choice.observed}, "
                    f"copié {choice.copied}"
                )
            return 0

        if args.once:
            win = find_game_window()
            if win is None:
                session.write("ERROR", "game not found")
                print("Fenêtre Dofus introuvable.")
                return 1
            img = capture.grab(win.rect)
            data = reader.read(img, config.calibration)
            print_data(data)
            session.write(
                "ONCE",
                f"item={data.item!r} qty={data.quantity} err={data.error}",
            )
            if data.error:
                return 1
            choice = choose_price(data, config.undercut)
            if choice is None:
                print(f"Aucun lot x{data.quantity} en vente.")
                return 1
            print(f"Prix copié : {choice.copied}")
            if not copy_to_clipboard(str(choice.copied)):
                print("Presse-papier indisponible.")
                return 1
            log_price(
                data.item, choice.quantity, choice.observed,
                choice.copied, choice.score,
            )
            return 0

        run_control(
            config, reader, capture, session,
            start_compact=not args.debug,
        )
        return 0
    finally:
        session.write("SESSION", "stop")
        session.close()


if __name__ == "__main__":
    sys.exit(main())
