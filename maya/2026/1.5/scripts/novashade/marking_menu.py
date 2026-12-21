"""Maya Hypershade-style radial Marking Menu widget for StormShade."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Callable

from .qt_compat import QtCore, QtGui, QtWidgets

# Radial slot offsets (dx, dy) relative to the RMB anchor point, matching Maya Hypershade feel
_RADIAL_OFFSETS: dict[str, tuple[float, float]] = {
    "N": (0.0, -76.0),
    "NE": (118.0, -44.0),
    "E": (146.0, 0.0),
    "SE": (124.0, 44.0),
    "S": (0.0, 82.0),
    "SW": (-124.0, 44.0),
    "W": (-146.0, 0.0),
    "NW": (-118.0, -44.0),
}

_DIR_ANGLES: dict[str, float] = {
    "E": 0.0,
    "SE": 45.0,
    "S": 90.0,
    "SW": 135.0,
    "W": 180.0,
    "NW": -135.0,
    "N": -90.0,
    "NE": -45.0,
}

_BG_BTN = QtGui.QColor("#484848")
_BG_BTN_DISABLED = QtGui.QColor("#383838")
_BG_BTN_HOVER = QtGui.QColor("#4B89B8")
_BORDER_BTN = QtGui.QColor("#1E1E1E")
_BORDER_BTN_INNER = QtGui.QColor("#6E6E6E")
_BORDER_HOVER = QtGui.QColor("#7FC0EE")
_BG_LIST = QtGui.QColor("#3D3D3D")
_TEXT_NORMAL = QtGui.QColor("#F0F0F0")
_TEXT_DISABLED = QtGui.QColor("#888888")
_TEXT_HOVER = QtGui.QColor("#FFFFFF")
_SEP_COLOR = QtGui.QColor("#292929")


@dataclass
class MarkingMenuItem:
    """Single action or submenu entry in a radial slot or overflow list."""

    label: str
    callback: Callable[[], None] | None = None
    enabled: bool = True
    is_separator: bool = False
    submenu: list["MarkingMenuItem"] = field(default_factory=list)


class MayaMarkingMenu(QtWidgets.QWidget):
    """Translucent overlay rendering Maya-style radial buttons, drag stroke, vertical list, and inline submenus."""

    closed = QtCore.Signal()

    def __init__(
        self,
        radial: dict[str, MarkingMenuItem],
        list_items: list[MarkingMenuItem],
        anchor_global: QtCore.QPoint,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._radial = dict(radial)
        self._list_items = list(list_items)
        self._anchor_global = QtCore.QPoint(anchor_global)
        self._cursor_global = QtCore.QPoint(anchor_global)
        self._press_time = time.monotonic()
        self._sticky_open = False
        self._active_radial_key: str | None = None
        self._active_list_index: int = -1
        self._open_submenu_index: int = -1
        self._active_submenu_row: int = -1
        self._closing = False

        self._font = QtGui.QFont("Segoe UI", 9)
        self._font.setPixelSize(12)
        self._font.setWeight(QtGui.QFont.Medium)
        self._fm = QtGui.QFontMetrics(self._font)

        self._radial_rects: dict[str, QtCore.QRectF] = {}
        self._list_rect = QtCore.QRectF()
        self._list_row_rects: list[QtCore.QRectF] = []
        self._sub_rects_by_idx: dict[int, tuple[QtCore.QRectF, list[QtCore.QRectF]]] = {}

        flags = (
            QtCore.Qt.Tool
            | QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
        )
        self.setWindowFlags(flags)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.NoFocus)

        self._layout_geometry()

    def _measure_list_width(self, items: list[MarkingMenuItem], min_w: float = 175.0) -> float:
        w = min_w
        for it in items:
            if not it.is_separator:
                extra = 22.0 if it.submenu else 0.0
                w = max(w, float(self._fm.horizontalAdvance(it.label)) + 34.0 + extra)
        return min(310.0, w)

    def _layout_geometry(self) -> None:
        btn_h = 26.0
        pad_x = 18.0
        raw_radial: dict[str, QtCore.QRectF] = {}
        for key, item in self._radial.items():
            if key not in _RADIAL_OFFSETS or item.is_separator:
                continue
            dx, dy = _RADIAL_OFFSETS[key]
            tw = float(self._fm.horizontalAdvance(item.label))
            w = max(92.0, tw + pad_x * 2.0)
            if key == "W":
                cx = dx - w * 0.5 + 48.0
            elif key == "E":
                cx = dx + w * 0.5 - 48.0
            else:
                cx = dx
            raw_radial[key] = QtCore.QRectF(cx - w * 0.5, dy - btn_h * 0.5, w, btn_h)

        # Overflow vertical list placed below the radial ring
        row_h = 23.0
        sep_h = 7.0
        list_w = self._measure_list_width(self._list_items, min_w=190.0)

        has_south = "S" in raw_radial
        list_top = 114.0 if has_south else 76.0
        total_list_h = 6.0
        raw_row_rects: list[QtCore.QRectF] = []
        y = list_top + 3.0
        for it in self._list_items:
            h = sep_h if it.is_separator else row_h
            raw_row_rects.append(QtCore.QRectF(-list_w * 0.5, y, list_w, h))
            y += h
            total_list_h += h
        raw_list = QtCore.QRectF(-list_w * 0.5, list_top, list_w, total_list_h) if self._list_items else QtCore.QRectF()

        # Precompute inline submenu rectangles (zero native QMenu popups -> zero lag!)
        raw_sub_rects: dict[int, tuple[QtCore.QRectF, list[QtCore.QRectF]]] = {}
        for idx, it in enumerate(self._list_items):
            if not it.submenu:
                continue
            sw = self._measure_list_width(it.submenu, min_w=165.0)
            s_top = raw_row_rects[idx].top() - 3.0
            s_left = raw_list.right() - 1.0
            sy = s_top + 3.0
            s_rows: list[QtCore.QRectF] = []
            s_total_h = 6.0
            for sit in it.submenu:
                sh = sep_h if sit.is_separator else row_h
                s_rows.append(QtCore.QRectF(s_left, sy, sw, sh))
                sy += sh
                s_total_h += sh
            raw_sub_rects[idx] = (QtCore.QRectF(s_left, s_top, sw, s_total_h), s_rows)

        # Compute bounding box around anchor (0, 0) plus all radial buttons, list & precomputed submenus
        bounds = QtCore.QRectF(-60.0, -60.0, 120.0, 120.0)
        for r in raw_radial.values():
            bounds = bounds.united(r)
        if not raw_list.isNull():
            bounds = bounds.united(raw_list)
        for s_rect, _ in raw_sub_rects.values():
            bounds = bounds.united(s_rect)
        bounds.adjust(-28.0, -24.0, 28.0, 24.0)

        win_x = int(self._anchor_global.x() + bounds.left())
        win_y = int(self._anchor_global.y() + bounds.top())
        win_w = int(math.ceil(bounds.width()))
        win_h = int(math.ceil(bounds.height()))

        # Keep inside available screen geometry while preserving anchor offset
        screen = QtGui.QGuiApplication.screenAt(self._anchor_global) or QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            sg = screen.availableGeometry()
            win_x = max(sg.left() + 4, min(sg.right() - win_w - 4, win_x))
            win_y = max(sg.top() + 4, min(sg.bottom() - win_h - 4, win_y))

        self._anchor_local = QtCore.QPointF(
            self._anchor_global.x() - win_x,
            self._anchor_global.y() - win_y,
        )
        ax, ay = self._anchor_local.x(), self._anchor_local.y()
        self._radial_rects = {k: r.translated(ax, ay) for k, r in raw_radial.items()}
        self._list_rect = raw_list.translated(ax, ay) if not raw_list.isNull() else QtCore.QRectF()
        self._list_row_rects = [r.translated(ax, ay) for r in raw_row_rects]
        self._sub_rects_by_idx = {
            idx: (s_rect.translated(ax, ay), [sr.translated(ax, ay) for sr in s_rows])
            for idx, (s_rect, s_rows) in raw_sub_rects.items()
        }
        self.setGeometry(win_x, win_y, win_w, win_h)

    def show_menu(self) -> None:
        self.show()
        self.raise_()

    def close_menu(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._open_submenu_index = -1
        self._active_submenu_row = -1
        if self.isVisible():
            self.hide()
        self.closed.emit()
        self.deleteLater()

    def update_cursor(self, global_pos: QtCore.QPoint) -> None:
        self._cursor_global = QtCore.QPoint(global_pos)
        local_p = QtCore.QPointF(self.mapFromGlobal(global_pos))

        new_rad: str | None = None
        new_list_idx = -1
        new_sub_idx = -1
        new_sub_row = -1

        # 1. Hit test currently open inline submenu first
        if self._open_submenu_index in self._sub_rects_by_idx:
            sub_rect, sub_rows = self._sub_rects_by_idx[self._open_submenu_index]
            if sub_rect.contains(local_p):
                new_sub_idx = self._open_submenu_index
                new_list_idx = self._open_submenu_index
                sub_items = self._list_items[new_sub_idx].submenu
                for s_i, sr in enumerate(sub_rows):
                    if sr.contains(local_p):
                        sit = sub_items[s_i]
                        if not sit.is_separator and sit.enabled:
                            new_sub_row = s_i
                        break

        # 2. Hit test vertical list box
        if new_sub_idx < 0 and not self._list_rect.isNull() and self._list_rect.contains(local_p):
            for idx, r in enumerate(self._list_row_rects):
                if r.contains(local_p):
                    it = self._list_items[idx]
                    if not it.is_separator and it.enabled:
                        new_list_idx = idx
                        if it.submenu:
                            new_sub_idx = idx
                    break
        elif new_sub_idx < 0:
            # 3. Exact hit test on radial buttons
            for key, r in self._radial_rects.items():
                if r.contains(local_p):
                    if self._radial[key].enabled:
                        new_rad = key
                    break

            # 4. Directional flick snap when dragging away from center (classic Maya marking stroke)
            if new_rad is None and self._radial_rects:
                dx = local_p.x() - self._anchor_local.x()
                dy = local_p.y() - self._anchor_local.y()
                dist = math.hypot(dx, dy)
                if dist >= 30.0:
                    ang = math.degrees(math.atan2(dy, dx))
                    best_k = None
                    best_diff = 38.0
                    for key in self._radial_rects:
                        if not self._radial[key].enabled:
                            continue
                        target_ang = _DIR_ANGLES[key]
                        diff = abs(((ang - target_ang) + 180.0) % 360.0 - 180.0)
                        if diff < best_diff:
                            best_diff = diff
                            best_k = key
                    new_rad = best_k

        self._active_radial_key = new_rad
        self._active_list_index = new_list_idx
        self._open_submenu_index = new_sub_idx
        self._active_submenu_row = new_sub_row
        self.update()

    def _trigger_active(self) -> bool:
        # Active inline submenu item
        if self._open_submenu_index >= 0 and self._active_submenu_row >= 0:
            sub_items = self._list_items[self._open_submenu_index].submenu
            if self._active_submenu_row < len(sub_items):
                sit = sub_items[self._active_submenu_row]
                if sit.enabled and sit.callback is not None:
                    cb = sit.callback
                    self.close_menu()
                    cb()
                    return True

        # Active radial button
        if self._active_radial_key is not None:
            item = self._radial.get(self._active_radial_key)
            if item is not None and item.enabled and item.callback is not None:
                cb = item.callback
                self.close_menu()
                cb()
                return True

        # Active vertical list row
        if 0 <= self._active_list_index < len(self._list_items):
            item = self._list_items[self._active_list_index]
            if item.enabled and item.submenu:
                # Stay open if user released directly on submenu header
                self._sticky_open = True
                self.update()
                return True
            if item.enabled and item.callback is not None:
                cb = item.callback
                self.close_menu()
                cb()
                return True

        return False

    def handle_rmb_release(self, global_pos: QtCore.QPoint) -> None:
        self.update_cursor(global_pos)
        elapsed = time.monotonic() - self._press_time
        moved = (global_pos - self._anchor_global).manhattanLength()

        # Quick right-click with minimal movement: stay open for normal LMB clicking
        if elapsed < 0.20 and moved < 10 and not self._sticky_open:
            self._sticky_open = True
            self.update()
            return

        if not self._trigger_active():
            self.close_menu()

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
        self.update_cursor(gp)
        event.accept()

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
        if event.button() == QtCore.Qt.RightButton:
            self.handle_rmb_release(gp)
            event.accept()
            return
        if event.button() == QtCore.Qt.LeftButton and self._sticky_open:
            self.update_cursor(gp)
            if not self._trigger_active():
                self.close_menu()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event.key() == QtCore.Qt.Key_Escape:
            self.close_menu()
            event.accept()
            return
        super().keyPressEvent(event)

    def _paint_list_panel(
        self,
        p: QtGui.QPainter,
        panel_rect: QtCore.QRectF,
        row_rects: list[QtCore.QRectF],
        items: list[MarkingMenuItem],
        active_idx: int,
    ) -> None:
        p.setBrush(_BG_LIST)
        p.setPen(QtGui.QPen(_BORDER_BTN, 1.0))
        p.drawRect(panel_rect)

        for idx, item in enumerate(items):
            r = row_rects[idx]
            if item.is_separator:
                cy = r.center().y()
                p.setPen(QtGui.QPen(_SEP_COLOR, 1.0))
                p.drawLine(QtCore.QPointF(r.left() + 6, cy), QtCore.QPointF(r.right() - 6, cy))
                continue

            is_active = idx == active_idx
            if is_active:
                p.setBrush(_BG_BTN_HOVER)
                p.setPen(QtCore.Qt.NoPen)
                p.drawRect(r.adjusted(1.0, 0.0, -1.0, 0.0))

            p.setPen(_TEXT_HOVER if is_active else (_TEXT_NORMAL if item.enabled else _TEXT_DISABLED))
            tr = r.adjusted(12.0, 0.0, -18.0, 0.0)
            p.drawText(tr, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, item.label)
            if item.submenu:
                ar = r.adjusted(0.0, 0.0, -8.0, 0.0)
                p.drawText(ar, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignRight, "▸")

    def paintEvent(self, _event: QtGui.QPaintEvent) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setFont(self._font)

        # 1. Vertical overflow list box
        if not self._list_rect.isNull():
            self._paint_list_panel(p, self._list_rect, self._list_row_rects, self._list_items, self._active_list_index)

        # 2. Inline submenu panel (pure QPainter — zero native popup lag!)
        if self._open_submenu_index in self._sub_rects_by_idx:
            sub_rect, sub_rows = self._sub_rects_by_idx[self._open_submenu_index]
            sub_items = self._list_items[self._open_submenu_index].submenu
            self._paint_list_panel(p, sub_rect, sub_rows, sub_items, self._active_submenu_row)

        # 3. Radial buttons
        for key, r in self._radial_rects.items():
            item = self._radial[key]
            is_active = key == self._active_radial_key
            bg = _BG_BTN_HOVER if is_active else (_BG_BTN if item.enabled else _BG_BTN_DISABLED)
            border = _BORDER_HOVER if is_active else _BORDER_BTN
            p.setBrush(bg)
            p.setPen(QtGui.QPen(border, 1.0))
            p.drawRect(r)

            if not is_active and item.enabled:
                p.setPen(QtGui.QPen(_BORDER_BTN_INNER, 0.6))
                p.drawLine(QtCore.QPointF(r.left() + 1, r.top() + 1), QtCore.QPointF(r.right() - 1, r.top() + 1))

            p.setPen(_TEXT_HOVER if is_active else (_TEXT_NORMAL if item.enabled else _TEXT_DISABLED))
            p.drawText(r, QtCore.Qt.AlignCenter, item.label)

        # 4. Maya-style anchor dot + drag line drawn on top
        if not self._sticky_open:
            cur_local = QtCore.QPointF(self.mapFromGlobal(self._cursor_global))
            dx = cur_local.x() - self._anchor_local.x()
            dy = cur_local.y() - self._anchor_local.y()
            if math.hypot(dx, dy) >= 4.0:
                p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 150), 3.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
                p.drawLine(self._anchor_local, cur_local)
                p.setPen(QtGui.QPen(QtGui.QColor(175, 175, 175, 240), 1.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
                p.drawLine(self._anchor_local, cur_local)

            p.setPen(QtGui.QPen(QtGui.QColor("#1A1A1A"), 1.2))
            p.setBrush(QtGui.QBrush(QtGui.QColor("#8C8C8C")))
            p.drawEllipse(self._anchor_local, 4.5, 4.5)

        p.end()
