"""Capture, calibration par cellules et lecture OCR rapide.

La calibration stocke des rectangles normalisés (0..1) relatifs à la zone
client du jeu : le nom, la quantité, et les prix des lots 1/10/100/1000.
Le prix est lu par reconnaissance OCR pure (sans détection), donc très vite.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import cv2
import mss
import numpy as np
import win32gui

PRICE_LOTS = (1, 10, 100, 1000)
PRICE_FIELDS = {
    1: "price_1",
    10: "price_10",
    100: "price_100",
    1000: "price_1000",
}


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h


@dataclass
class GameWindow:
    hwnd: int
    rect: Rect
    title: str


# ---------------------------------------------------------------------------
# Calibration
# ---------------------------------------------------------------------------
RectF = tuple[float, float, float, float]


@dataclass
class Calibration:
    name: Optional[RectF]
    quantity: RectF
    price_1: RectF
    price_10: RectF
    price_100: RectF
    price_1000: RectF
    ref_width: int = 0
    ref_height: int = 0

    @staticmethod
    def _valid(value) -> Optional[RectF]:
        if not isinstance(value, (list, tuple)) or len(value) != 4:
            return None
        try:
            rect = tuple(float(v) for v in value)
        except (TypeError, ValueError):
            return None
        if not all(0.0 <= v <= 1.0 for v in rect):
            return None
        x1, y1, x2, y2 = rect
        if x2 - x1 < 0.002 or y2 - y1 < 0.002:
            return None
        return rect

    @classmethod
    def from_dict(cls, raw) -> Optional["Calibration"]:
        if not isinstance(raw, dict):
            return None
        quantity = cls._valid(raw.get("quantity"))
        prices = {lot: cls._valid(raw.get(field)) for lot, field in PRICE_FIELDS.items()}
        if quantity is None or any(v is None for v in prices.values()):
            return None
        name = cls._valid(raw.get("name")) if raw.get("name") is not None else None
        try:
            ref_w = int(raw.get("ref_width", 0) or 0)
            ref_h = int(raw.get("ref_height", 0) or 0)
        except (TypeError, ValueError):
            ref_w = ref_h = 0
        return cls(
            name=name,
            quantity=quantity,
            price_1=prices[1],
            price_10=prices[10],
            price_100=prices[100],
            price_1000=prices[1000],
            ref_width=ref_w,
            ref_height=ref_h,
        )

    def to_dict(self) -> dict:
        return {
            "name": list(self.name) if self.name else None,
            "quantity": list(self.quantity),
            "price_1": list(self.price_1),
            "price_10": list(self.price_10),
            "price_100": list(self.price_100),
            "price_1000": list(self.price_1000),
            "ref_width": self.ref_width,
            "ref_height": self.ref_height,
        }

    def _pixel(self, value: RectF, width: int, height: int) -> Rect:
        x1, y1, x2, y2 = value
        px1 = max(0, min(int(round(x1 * width)), width - 1))
        py1 = max(0, min(int(round(y1 * height)), height - 1))
        px2 = max(px1 + 1, min(int(round(x2 * width)), width))
        py2 = max(py1 + 1, min(int(round(y2 * height)), height))
        return Rect(px1, py1, px2 - px1, py2 - py1)

    def pixel_rects(
        self, width: int, height: int
    ) -> tuple[Optional[Rect], Rect, dict[int, Rect]]:
        name = self._pixel(self.name, width, height) if self.name else None
        quantity = self._pixel(self.quantity, width, height)
        prices = {
            1: self._pixel(self.price_1, width, height),
            10: self._pixel(self.price_10, width, height),
            100: self._pixel(self.price_100, width, height),
            1000: self._pixel(self.price_1000, width, height),
        }
        return name, quantity, prices

    def view(
        self, width: int, height: int, margin: int = 8
    ) -> tuple["Calibration", Rect]:
        """Calibration recadrée sur la zone utile (une seule petite capture)."""
        name, quantity, prices = self.pixel_rects(width, height)
        rects = [r for r in [name, quantity, *prices.values()] if r is not None]
        x1 = max(0, min(r.x for r in rects) - margin)
        y1 = max(0, min(r.y for r in rects) - margin)
        x2 = min(width, max(r.right for r in rects) + margin)
        y2 = min(height, max(r.bottom for r in rects) + margin)
        union = Rect(x1, y1, max(1, x2 - x1), max(1, y2 - y1))

        def norm(rect: Optional[Rect]):
            if rect is None:
                return None
            return (
                (rect.x - union.x) / union.w,
                (rect.y - union.y) / union.h,
                (rect.right - union.x) / union.w,
                (rect.bottom - union.y) / union.h,
            )

        view = Calibration(
            name=norm(name),
            quantity=norm(quantity),
            price_1=norm(prices[1]),
            price_10=norm(prices[10]),
            price_100=norm(prices[100]),
            price_1000=norm(prices[1000]),
            ref_width=union.w,
            ref_height=union.h,
        )
        return view, union


def find_game_window() -> Optional[GameWindow]:
    """Trouve la vraie fenêtre Dofus, sans jamais la redimensionner."""
    best: Optional[tuple[int, GameWindow]] = None

    def callback(hwnd, _):
        nonlocal best
        if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return
        try:
            title = win32gui.GetWindowText(hwnd).strip()
        except Exception:
            return
        if not title or not title.endswith("- Release"):
            return
        try:
            left, top = win32gui.ClientToScreen(hwnd, (0, 0))
            _, _, w, h = win32gui.GetClientRect(hwnd)
        except Exception:
            return
        if w < 800 or h < 600:
            return
        area = w * h
        if best is None or area > best[0]:
            best = (area, GameWindow(hwnd, Rect(left, top, w, h), title))

    win32gui.EnumWindows(callback, None)
    return None if best is None else best[1]


class ScreenCapture:
    """Capture écran ponctuelle (aucune capture continue)."""

    def __init__(self):
        factory = getattr(mss, "MSS", None) or mss.mss
        self._sct = factory()

    def grab(self, rect: Rect) -> np.ndarray:
        shot = self._sct.grab(
            {"left": rect.x, "top": rect.y, "width": rect.w, "height": rect.h}
        )
        return np.asarray(shot, dtype=np.uint8)[:, :, :3].copy()


# ---------------------------------------------------------------------------
# Résultats
# ---------------------------------------------------------------------------
@dataclass
class LotRow:
    lot: int
    price: int
    score: float


@dataclass
class SellPanelData:
    item: str = "Objet"
    quantity: Optional[int] = None
    rows: list[LotRow] = field(default_factory=list)
    error: Optional[str] = None


@dataclass
class PriceChoice:
    quantity: int
    observed: int
    copied: int
    score: float


def _crop(img: np.ndarray, rect: Rect) -> np.ndarray:
    h, w = img.shape[:2]
    x1 = max(0, min(rect.x, w))
    y1 = max(0, min(rect.y, h))
    x2 = max(x1, min(rect.right, w))
    y2 = max(y1, min(rect.bottom, h))
    return img[y1:y2, x1:x2]


# ---------------------------------------------------------------------------
# Lecteur rapide : reconnaissance seule pour quantité/prix
# ---------------------------------------------------------------------------
class CalibratedReader:
    def __init__(self, engine, debug_dir: Optional[Path] = None):
        self.engine = engine
        self.debug_dir = debug_dir
        self._name_sig: Optional[int] = None
        self._name_cache = "Objet"

    def _save(self, name: str, img: np.ndarray) -> None:
        if self.debug_dir is None or img is None or img.size == 0:
            return
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(self.debug_dir / name), img)

    def _rec(self, img: np.ndarray, up: int) -> tuple[str, float]:
        """Reconnaissance OCR seule : ~10-30 ms sur une petite cellule."""
        if img is None or img.size == 0:
            return "", 0.0
        big = cv2.resize(img, None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
        try:
            res, _ = self.engine(
                big, use_det=False, use_cls=False, use_rec=True
            )
        except Exception:
            return "", 0.0
        if not res:
            return "", 0.0
        first = res[0]
        try:
            # Format RapidOCR reconnaissance seule : [[texte, score]].
            if len(first) >= 2 and isinstance(first[0], str):
                return str(first[0]).strip(), float(first[1])
            # Ancien format [box, texte, score].
            if len(first) >= 3:
                return str(first[1]).strip(), float(first[2])
            return str(first[0]).strip(), 0.0
        except Exception:
            return "", 0.0

    def _rec_price(self, img: np.ndarray, up: int) -> tuple[str, float]:
        """Prix avec détection : ignore les icônes et garde le nombre.

        Une cellule de prix peut contenir l'icône kama ou un fragment de la
        ligne voisine. On garde le groupe de texte qui contient le plus de
        chiffres, puis le plus à droite en cas d'égalité.
        """
        if img is None or img.size == 0:
            return "", 0.0
        big = cv2.resize(img, None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
        try:
            res, _ = self.engine(big)
        except Exception:
            res = None
        candidates = []
        for item in res or []:
            try:
                box, text, score = item
                digits = re.sub(r"\D", "", str(text))
                if not digits:
                    continue
                xs = [float(point[0]) for point in box]
                candidates.append(
                    (len(digits), min(xs), digits, float(score))
                )
            except Exception:
                continue
        if not candidates:
            return self._rec(img, up)
        _size, _x, digits, score = max(
            candidates, key=lambda candidate: (candidate[0], candidate[1])
        )
        return digits, score

    @staticmethod
    def _digits(text: str) -> Optional[int]:
        digits = re.sub(r"\D", "", text or "")
        if not digits:
            return None
        value = int(digits)
        return value if 0 < value <= 1_000_000_000 else None

    @staticmethod
    def _clean_name(text: str) -> str:
        text = re.sub(r"(?i)\bNIV\.?\s*\d*\b", " ", text or "")
        text = re.sub(r"[^\wÀ-ÿ'’\- ]+", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:40] if text else "Objet"

    def read_price(self, client: np.ndarray, calib: Calibration) -> SellPanelData:
        """Quantité + prix uniquement : c'est le chemin critique."""
        data = SellPanelData(item=self._name_cache or "Objet")
        h, w = client.shape[:2]
        _name_rect, quantity_rect, price_rects = calib.pixel_rects(w, h)
        up = 5 if w < 2200 else 4

        crop = _crop(client, quantity_rect)
        self._save("crop_quantity.png", crop)
        qty_text, _ = self._rec(crop, up)
        data.quantity = self._digits(qty_text)

        if data.quantity is None:
            data.error = "Quantité illisible - recalibre la zone Quantité"
            return data
        if data.quantity not in price_rects:
            data.error = "Quantité non gérée (lots 1/10/100/1000)"
            return data

        price_rect = price_rects[data.quantity]
        crop = _crop(client, price_rect)
        self._save(f"crop_price_{data.quantity}.png", crop)
        price_text, score = self._rec_price(crop, up)
        price = self._digits(price_text)
        if price is None:
            data.error = f"Prix x{data.quantity} illisible - recalibre la zone"
            return data

        data.rows = [LotRow(data.quantity, price, score)]
        return data

    def read_name(self, client: np.ndarray, calib: Calibration) -> str:
        """Nom seul, mis à jour après le prix (secondaire)."""
        h, w = client.shape[:2]
        name_rect = calib.pixel_rects(w, h)[0]
        if name_rect is None:
            self._name_sig = None
            self._name_cache = "Objet"
            return self._name_cache

        crop = _crop(client, name_rect)
        self._save("crop_name.png", crop)
        if crop.size:
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            sig = hash(gray.tobytes())
            if sig != self._name_sig:
                name_up = 4 if w < 2200 else 3
                name_text, _ = self._rec(crop, name_up)
                self._name_cache = self._clean_name(name_text)
                self._name_sig = sig
        return self._name_cache

    def read(self, client: np.ndarray, calib: Calibration) -> SellPanelData:
        data = self.read_price(client, calib)
        if not data.error:
            data.item = self.read_name(client, calib)
        return data


def calibration_signature(
    client: np.ndarray, calib: Calibration
) -> tuple[Optional[int], ...]:
    """Empreinte des 6 zones : nom, quantité, prix 1/10/100/1000."""
    h, w = client.shape[:2]
    name_rect, quantity_rect, price_rects = calib.pixel_rects(w, h)
    rects = [name_rect, quantity_rect] + [price_rects[lot] for lot in PRICE_LOTS]
    signature: list[Optional[int]] = []
    for rect in rects:
        if rect is None:
            signature.append(None)
            continue
        crop = _crop(client, rect)
        if crop.size == 0:
            signature.append(None)
            continue
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        signature.append(hash(gray.tobytes()))
    return tuple(signature)


# ---------------------------------------------------------------------------
# Détection automatique de la disposition HDV (calibration)
# ---------------------------------------------------------------------------
# Disposition de secours, normalisée sur la zone client du jeu. Elle sert
# uniquement de point de départ si l'OCR ne trouve aucun repère.
DEFAULT_ZONES: dict[str, RectF] = {
    "name": (0.3160, 0.2026, 0.4020, 0.2283),
    "quantity": (0.2816, 0.3638, 0.3305, 0.3923),
    "price_1": (0.3508, 0.6260, 0.3957, 0.6572),
    "price_10": (0.3246, 0.6626, 0.3957, 0.7019),
    "price_100": (0.3234, 0.7073, 0.3965, 0.7412),
    "price_1000": (0.3293, 0.7466, 0.3961, 0.7812),
}


def _ocr_boxes(result) -> list[tuple[float, float, float, float, str, float]]:
    boxes = []
    for item in result or []:
        try:
            box, text, score = item
            xs = [float(point[0]) for point in box]
            ys = [float(point[1]) for point in box]
            boxes.append(
                (min(xs), min(ys), max(xs), max(ys), str(text), float(score))
            )
        except Exception:
            continue
    return boxes


def _norm_ocr(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", "", text.lower())


def _find_ocr(
    boxes, *needles: str
) -> Optional[tuple[float, float, float, float, str, float]]:
    for box in boxes:
        norm = _norm_ocr(box[4])
        if all(needle in norm for needle in needles):
            return box
    return None


def _norm_pixels(
    x1: float, y1: float, x2: float, y2: float, width: int, height: int
) -> RectF:
    x1 = max(0.0, min(float(x1), width - 1))
    y1 = max(0.0, min(float(y1), height - 1))
    x2 = max(x1 + 1.0, min(float(x2), width))
    y2 = max(y1 + 1.0, min(float(y2), height))
    return (x1 / width, y1 / height, x2 / width, y2 / height)


def _saved_zones(
    calib: Optional[Calibration],
) -> dict[str, Optional[RectF]]:
    zones: dict[str, Optional[RectF]] = dict(DEFAULT_ZONES)
    if calib is not None:
        zones.update(
            {
                "name": calib.name,
                "quantity": calib.quantity,
                "price_1": calib.price_1,
                "price_10": calib.price_10,
                "price_100": calib.price_100,
                "price_1000": calib.price_1000,
            }
        )
    return zones


def unify_price_zones(
    zones: dict[str, Optional[RectF]], extra_left: float = 0.0
) -> None:
    """Donne aux quatre prix la même colonne et la même largeur."""
    keys = ("price_1", "price_10", "price_100", "price_1000")
    rects = [zones[key] for key in keys if zones.get(key) is not None]
    if not rects:
        return
    x1 = max(0.0, min(rect[0] for rect in rects) - extra_left)
    x2 = max(rect[2] for rect in rects)
    for key in keys:
        rect = zones.get(key)
        if rect is not None:
            zones[key] = (x1, rect[1], x2, rect[3])


def auto_detect_calibration(
    image: np.ndarray,
    engine,
    saved: Optional[Calibration] = None,
) -> dict[str, Optional[RectF]]:
    """Screenshot -> zones probables, normalisées sur la zone client.

    On utilise l'OCR plein écran pour repérer les libellés de l'HDV, puis on
    encadre le nom, la quantité et la colonne des quatre prix. Si un repère
    manque, on garde la calibration précédente ou la disposition de secours.
    """
    height, width = image.shape[:2]
    zones = _saved_zones(saved)
    try:
        result, _ = engine(image)
        boxes = _ocr_boxes(result)
    except Exception:
        boxes = []
    if not boxes:
        return zones

    title = _find_ocr(boxes, "hoteldevente")
    prix_lot = _find_ocr(boxes, "prix", "lot")
    quantite = _find_ocr(boxes, "quantit")
    actuel = _find_ocr(boxes, "actuellement")
    name_allowed = saved is None or saved.name is not None

    # Nom : ligne de texte au-dessus de "Prix du lot", dans le panneau gauche.
    if name_allowed and prix_lot is not None:
        px1, _py1, _px2, py2, _t, _s = prix_lot
        min_y = title[3] if title is not None else 0.0
        candidates = []
        for box in boxes:
            bx1, by1, bx2, by2, text, _score = box
            norm = _norm_ocr(text)
            if (
                by2 < py2
                and by1 > min_y
                and bx1 >= px1 - 0.02 * width
                and bx2 <= px1 + 0.16 * width
                and "niv" not in norm
                and norm not in ("prix", "prixdulot")
                and len(text.strip()) >= 3
            ):
                candidates.append(box)
        if candidates:
            box = max(candidates, key=lambda b: (b[1], b[2] - b[0]))
            bx1, by1, bx2, by2, _text, _score = box
            zones["name"] = _norm_pixels(
                bx1 - 8, by1 - 6, bx2 + 8, by2 + 6, width, height
            )

    # Quantité : champ situé juste sous le libellé.
    if quantite is not None:
        qx1, _qy1, qx2, qy2, _t, _s = quantite
        field_w = max(70, int((qx2 - qx1) * 1.35))
        field_h = max(26, int(0.030 * height))
        x1 = qx1 - 4
        y1 = qy2 + 0.006 * height
        zones["quantity"] = _norm_pixels(
            x1, y1, x1 + field_w, y1 + field_h, width, height
        )

    # Prix : sous "ACTUELLEMENT EN VENTE", colonne de nombres à droite
    # de la colonne des lots. On regroupe les nombres par abscisse.
    if actuel is not None:
        ax1, _ay1, _ax2, ay2, _t, _s = actuel
        search_x1 = ax1
        search_x2 = min(width, ax1 + 0.26 * width)
        search_y1 = ay2
        search_y2 = min(height, ay2 + 0.30 * height)
        numbers = []
        for box in boxes:
            bx1, by1, bx2, by2, text, score = box
            digits = re.sub(r"\D", "", text)
            if (
                score >= 0.35
                and digits
                and 1 <= len(digits) <= 9
                and search_x1 <= bx1 <= search_x2
                and search_y1 <= by1 <= search_y2
            ):
                numbers.append(box)
        clusters: list[dict] = []
        tolerance = max(20.0, 0.025 * width)
        for box in sorted(numbers, key=lambda b: (b[0] + b[2]) / 2):
            cx = (box[0] + box[2]) / 2
            for cluster in clusters:
                if abs(cx - cluster["cx"]) <= tolerance:
                    cluster["items"].append(box)
                    cluster["cx"] = sum(
                        (b[0] + b[2]) / 2 for b in cluster["items"]
                    ) / len(cluster["items"])
                    break
            else:
                clusters.append({"cx": cx, "items": [box]})
        usable = [c for c in clusters if len(c["items"]) >= 3]
        if usable:
            # Le libellé "Prix" de la table indique la bonne colonne. Sans
            # lui, on prend la colonne de nombres la plus à droite.
            prix_header = None
            if actuel is not None:
                for box in boxes:
                    if (
                        _norm_ocr(box[4]) == "prix"
                        and box[1] > actuel[3]
                    ):
                        if (
                            prix_header is None
                            or box[1] < prix_header[1]
                        ):
                            prix_header = box
            if prix_header is not None:
                header_cx = (prix_header[0] + prix_header[2]) / 2
                cluster = min(
                    usable, key=lambda c: abs(c["cx"] - header_cx)
                )
            else:
                cluster = max(usable, key=lambda c: c["cx"])
            items = sorted(cluster["items"], key=lambda b: b[1])[:4]
            shrink = max(8, int(0.012 * width))
            detected = []
            for box in items:
                bx1, by1, bx2, by2 = box[:4]
                detected.append(
                    (bx1 - 8, by1 - 4, bx2 - shrink, by2 + 4)
                )
            # Même colonne et même largeur pour les quatre lots : on part
            # du prix le plus à gauche et on ajoute de la marge à gauche.
            common_x1 = max(
                0.0, min(rect[0] for rect in detected) - 0.020 * width
            )
            common_x2 = max(rect[2] for rect in detected)
            keys = ("price_1", "price_10", "price_100", "price_1000")
            for index, key in enumerate(keys):
                if index < len(detected):
                    _x1, y1, _x2, y2 = detected[index]
                else:
                    old = zones.get(key)
                    if old is not None:
                        y1 = old[1] * height
                        y2 = old[3] * height
                    else:
                        y1 = detected[-1][3] + 8
                        y2 = y1 + (detected[-1][3] - detected[-1][1])
                zones[key] = _norm_pixels(
                    common_x1, y1, common_x2, y2, width, height
                )
        else:
            unify_price_zones(zones)
    else:
        unify_price_zones(zones)
    return zones


def choose_price(data: SellPanelData, undercut: int = 0) -> Optional[PriceChoice]:
    if data.quantity is None or not data.rows:
        return None
    best = min(data.rows, key=lambda r: (r.price, -r.score))
    copied = max(1, best.price - undercut) if undercut > 0 else best.price
    return PriceChoice(data.quantity, best.price, copied, best.score)
