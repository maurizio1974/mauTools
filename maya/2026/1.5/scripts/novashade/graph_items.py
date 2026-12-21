"""Custom QGraphicsItem components for NovaShade: minimal nodes, ports, wires, and backdrops."""

from __future__ import annotations

import math
import os
import uuid
from typing import TYPE_CHECKING, Any, Callable

from .qt_compat import QtCore, QtGui, QtWidgets, exec_dialog
from . import maya_bridge, theme
from .node_catalog import PortSpec

if TYPE_CHECKING:
    from .graph_view import GraphScene

NODE_WIDTH = 264
HEADER_HEIGHT = 46
PORT_ROW_HEIGHT = 24
PORT_RADIUS = 6.0
THUMB_HEIGHT = 74
META_ROW_HEIGHT = 20
CARD_RADIUS = 7

DISPLAY_COMPACT = 1    # Header only (Houdini/Nuke compact)
DISPLAY_CONNECTED = 2  # Default: connected + pinned ports only
DISPLAY_FULL = 3       # All smart ports + inline value badges

_TEXTURE_PREVIEW_TYPES = ("file", "aiImage")

_PIXMAP_CACHE: dict[str, QtGui.QPixmap] = {}
_PAINT_RES: dict[str, Any] | None = None
_CRISP_FONT_CACHE: dict[tuple[int, int], tuple[QtGui.QFont, QtGui.QFontMetrics]] = {}


def _get_screen_dpr(widget=None) -> float:
    """Return widget or primary screen device pixel ratio (>= 1.0) for 1:1 crisp raster baking."""
    if widget is not None and hasattr(widget, "devicePixelRatioF"):
        try:
            return max(1.0, float(widget.devicePixelRatioF()))
        except Exception:
            pass
    try:
        screen = QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            return max(1.0, float(screen.devicePixelRatio()))
    except Exception:
        pass
    return 1.0


def _lod_tier(lod: float) -> tuple[int, float]:
    """Quantize continuous zoom LOD into tight tiers so blit scale stays near 1:1."""
    if lod >= 0.65:
        return 0, 1.0
    if lod >= 0.50:
        return 1, 0.57
    if lod >= 0.36:
        return 2, 0.43
    if lod >= 0.25:
        return 3, 0.30
    return 4, 0.20


def _get_crisp_font(pixel_size: int, weight: Any = QtGui.QFont.Normal) -> tuple[QtGui.QFont, QtGui.QFontMetrics]:
    """Return cached (QFont, QFontMetrics) with PreferFullHinting in exact screen pixels."""
    px = max(8, min(64, int(pixel_size)))
    w_val = int(weight.value) if hasattr(weight, "value") else int(weight)
    key = (px, w_val)
    cached = _CRISP_FONT_CACHE.get(key)
    if cached is not None:
        return cached
    f = QtGui.QFont("Segoe UI")
    f.setPixelSize(px)
    f.setWeight(weight)
    f.setHintingPreference(QtGui.QFont.PreferFullHinting)
    pair = (f, QtGui.QFontMetrics(f))
    if len(_CRISP_FONT_CACHE) >= 160:
        _CRISP_FONT_CACHE.clear()
    _CRISP_FONT_CACHE[key] = pair
    return pair


def _get_lod_font(pixel_size: int, bold: bool = True) -> tuple[QtGui.QFont, QtGui.QFontMetrics]:
    """Return cached (QFont, QFontMetrics) sized in scene pixels for crisp zoomed-out LOD titles."""
    return _get_crisp_font(pixel_size, QtGui.QFont.Bold if bold else QtGui.QFont.Normal)

_COLLAPSE_BTN_RECT = QtCore.QRectF(NODE_WIDTH - 46.0, 14.0, 16.0, 18.0)
_ADD_PORT_BTN_RECT = QtCore.QRectF(NODE_WIDTH - 27.0, 14.0, 16.0, 18.0)
_SOLO_RECT = QtCore.QRectF(NODE_WIDTH - 86.0, 15.0, 36.0, 16.0)


def _get_paint_res() -> dict[str, Any]:
    """Lazily initialize reusable QFont, QFontMetrics, QPen, and QBrush singletons."""
    global _PAINT_RES
    if _PAINT_RES is not None:
        return _PAINT_RES

    title_font = QtGui.QFont("Segoe UI", 12, QtGui.QFont.Bold)
    title_font.setPointSizeF(12.5)
    sub_font = QtGui.QFont("Segoe UI", 9, QtGui.QFont.DemiBold)
    sub_font.setPointSizeF(9.5)
    port_font = QtGui.QFont("Segoe UI", 10, QtGui.QFont.DemiBold)
    port_font.setPointSizeF(10.5)
    small_font = QtGui.QFont("Segoe UI", 9, QtGui.QFont.DemiBold)
    small_font.setPointSizeF(9.5)
    meta_font = QtGui.QFont("Segoe UI", 9)
    meta_font.setPointSizeF(9.5)
    solo_font = QtGui.QFont("Segoe UI", 7, QtGui.QFont.Bold)
    btn_font = QtGui.QFont("Segoe UI", 9, QtGui.QFont.Bold)
    backdrop_font = QtGui.QFont("Segoe UI", 10, QtGui.QFont.Bold)
    backdrop_font.setPointSizeF(10.5)
    backdrop_font.setHintingPreference(QtGui.QFont.PreferFullHinting)

    _PAINT_RES = {
        "title_font": title_font,
        "title_fm": QtGui.QFontMetrics(title_font),
        "sub_font": sub_font,
        "sub_fm": QtGui.QFontMetrics(sub_font),
        "port_font": port_font,
        "port_fm": QtGui.QFontMetrics(port_font),
        "small_font": small_font,
        "meta_font": meta_font,
        "meta_fm": QtGui.QFontMetrics(meta_font),
        "solo_font": solo_font,
        "btn_font": btn_font,
        "backdrop_font": backdrop_font,
        "shadow_brush": QtGui.QBrush(QtGui.QColor(0, 0, 0, 110)),
        "card_bg_brush": QtGui.QBrush(QtGui.QColor(theme.CARD_BG)),
        "divider_pen": QtGui.QPen(QtGui.QColor("#666666"), 1.0),
        "thumb_border_pen": QtGui.QPen(QtGui.QColor("#646464"), 1.0),
        "thumb_missing_border_pen": QtGui.QPen(QtGui.QColor("#E86872"), 1.6),
        "thumb_missing_text_pen": QtGui.QPen(QtGui.QColor("#FF808A")),
        "thumb_bg_brush": QtGui.QBrush(QtGui.QColor("#303030")),
        "header_text_pen": QtGui.QPen(QtGui.QColor(theme.CARD_HEADER_TEXT)),
        "sub_text_pen": QtGui.QPen(QtGui.QColor("#E2E2E2")),
        "port_text_pen": QtGui.QPen(QtGui.QColor("#F2F2F2")),
        "text_primary_pen": QtGui.QPen(QtGui.QColor(theme.TEXT_PRIMARY)),
        "text_secondary_pen": QtGui.QPen(QtGui.QColor(theme.TEXT_SECONDARY)),
        "text_muted_pen": QtGui.QPen(QtGui.QColor(theme.TEXT_MUTED)),
        "solo_bg_brush": QtGui.QBrush(QtGui.QColor(theme.ACCENT_AMBER)),
        "solo_text_pen": QtGui.QPen(QtGui.QColor("#1A1A1A")),
        "hover_pill_brush": QtGui.QBrush(QtGui.QColor(255, 255, 255, 22)),
        "port_hover_brush": QtGui.QBrush(QtGui.QColor(255, 255, 255, 10)),
        "port_snap_brush": QtGui.QBrush(QtGui.QColor(102, 194, 255, 34)),
        "port_snap_ring_pen": QtGui.QPen(QtGui.QColor(theme.ACCENT_BLUE), 2.0),
        "child_row_brush": QtGui.QBrush(QtGui.QColor(0, 0, 0, 26)),
        "expand_bg_brush": QtGui.QBrush(QtGui.QColor("#363636")),
        "expand_border_pen": QtGui.QPen(QtGui.QColor("#8E8E8E"), 1.0),
        "expand_border_hover_pen": QtGui.QPen(QtGui.QColor(theme.ACCENT_BLUE), 1.2),
        "expand_glyph_pen": QtGui.QPen(QtGui.QColor("#EDEDED"), 1.3),
        "other_in_active_brush": QtGui.QBrush(QtGui.QColor("#F5A623")),
        "other_out_active_brush": QtGui.QBrush(QtGui.QColor("#E85A5A")),
        "other_idle_brush": QtGui.QBrush(QtGui.QColor("#ECECEC")),
        "other_outline_pen": QtGui.QPen(QtGui.QColor("#222222"), 1.5),
        "port_outline_pen": QtGui.QPen(QtGui.QColor("#1F1F1F"), 1.5),
        "swatch_border_pen": QtGui.QPen(QtGui.QColor("#3A404D"), 1.0),
        "value_badge_brush": QtGui.QBrush(QtGui.QColor(0, 0, 0, 48)),
        "border_pen_default": QtGui.QPen(QtGui.QColor(theme.CARD_BORDER), 1.1),
        "border_pen_selected": QtGui.QPen(QtGui.QColor(theme.CARD_BORDER_SELECTED), 2.0),
        "border_pen_selected_lod": QtGui.QPen(QtGui.QColor(theme.CARD_BORDER_SELECTED), 3.6),
        "border_pen_solo": QtGui.QPen(QtGui.QColor(theme.ACCENT_AMBER), 2.2),
        "border_pen_solo_lod": QtGui.QPen(QtGui.QColor(theme.ACCENT_AMBER), 3.8),
        "wire_pen_selected": QtGui.QPen(QtGui.QColor(theme.WIRE_COLOR_SELECTED), 2.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap),
        "wire_pen_hover": QtGui.QPen(QtGui.QColor(theme.WIRE_COLOR_ACTIVE), 2.3, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap),
        "backdrop_handle_pen": QtGui.QPen(QtGui.QColor(255, 255, 255, 85), 1.3),
    }
    return _PAINT_RES


def _build_top_rounded_path(w: float, h: float, r: float, round_bottom: bool) -> QtGui.QPainterPath:
    path = QtGui.QPainterPath()
    if round_bottom:
        path.addRoundedRect(QtCore.QRectF(0.0, 0.0, w, h), r, r)
        return path
    d = r * 2.0
    path.moveTo(0.0, h)
    path.lineTo(0.0, r)
    path.arcTo(0.0, 0.0, d, d, 180.0, -90.0)
    path.lineTo(w - r, 0.0)
    path.arcTo(w - d, 0.0, d, d, 90.0, -90.0)
    path.lineTo(w, h)
    path.closeSubpath()
    return path


def _short_color_space(cs: str) -> str:
    if not cs:
        return ""
    low = cs.lower()
    if "srgb" in low and "linear" not in low:
        return "sRGB"
    if "acescg" in low:
        return "ACEScg"
    if "raw" in low:
        return "Raw"
    if "linear" in low:
        return "Linear"
    return cs[:8]


def _blend_colors(c1_hex: str, c2_hex: str, ratio_c2: float) -> QtGui.QColor:
    c1 = QtGui.QColor(c1_hex)
    c2 = QtGui.QColor(c2_hex)
    r = c1.redF() * (1.0 - ratio_c2) + c2.redF() * ratio_c2
    g = c1.greenF() * (1.0 - ratio_c2) + c2.greenF() * ratio_c2
    b = c1.blueF() * (1.0 - ratio_c2) + c2.blueF() * ratio_c2
    return QtGui.QColor.fromRgbF(r, g, b)


def _load_texture_thumbnail(path: str, width: int, height: int, force_reload: bool = False) -> QtGui.QPixmap | None:
    if not path or not os.path.isfile(path):
        return None
    cache_key = f"{path}|{width}x{height}|fit"
    if force_reload:
        for k in [key for key in list(_PIXMAP_CACHE.keys()) if key.startswith(f"{path}|")]:
            _PIXMAP_CACHE.pop(k, None)
    if cache_key in _PIXMAP_CACHE:
        return _PIXMAP_CACHE[cache_key]
    img = QtGui.QImage(path)
    if img.isNull():
        return None
    scaled = img.scaled(
        width,
        height,
        QtCore.Qt.KeepAspectRatio,
        QtCore.Qt.SmoothTransformation,
    )
    pix = QtGui.QPixmap.fromImage(scaled)
    if len(_PIXMAP_CACHE) > 128:
        _PIXMAP_CACHE.clear()
    _PIXMAP_CACHE[cache_key] = pix
    return pix


class PortItem:
    """Lightweight input/output port painted directly inside NodeItem for 200fps zoom/pan."""

    def __init__(
        self,
        node_item: "NodeItem",
        spec: PortSpec,
        y_offset: float,
        is_child: bool = False,
        is_other_port: bool = False,
        is_expanded: bool = False,
        has_indent_gutter: bool = False,
    ) -> None:
        self.node_item = node_item
        self.spec = spec
        self.name = spec.name
        self.direction = spec.direction
        self.data_type = spec.data_type
        self.y_offset = float(y_offset)
        self.has_children = bool(spec.children) and not is_other_port
        self.is_child = is_child
        self.is_other_port = is_other_port
        self.is_expanded = is_expanded
        self.has_indent_gutter = has_indent_gutter
        self.wires: list[WireItem] = []
        self._hovered = False
        self._expand_hovered = False
        self._snap_highlight = False
        self._inline_value: Any = None
        self._is_connected = False

        self._socket_pos = QtCore.QPointF(0.0, self.y_offset)
        self._row_rect = QtCore.QRectF()
        self._child_bg_rect = QtCore.QRectF()
        self._hover_rect = QtCore.QRectF()
        self._socket_hit_rect = QtCore.QRectF()
        self._expand_btn_rect = QtCore.QRectF()
        self._swatch_rect = QtCore.QRectF()
        self._badge_rect = QtCore.QRectF()
        self._socket_brush = QtGui.QBrush()
        self._socket_muted_brush = QtGui.QBrush()
        self._text_rect = QtCore.QRectF()
        self._elided_label = spec.name
        self._swatch_brush: QtGui.QBrush | None = None
        self._value_str = ""

        self._rebuild_paint_cache()

    def _rebuild_paint_cache(self) -> None:
        res = _get_paint_res()
        y = self.y_offset
        sx = 0.0 if self.direction == "in" else float(NODE_WIDTH)
        self._socket_pos = QtCore.QPointF(sx, y)

        if self.is_other_port:
            self._socket_hit_rect = QtCore.QRectF(sx - 15.0, y - 15.0, 30.0, 30.0)
            self._row_rect = self._socket_hit_rect
            self._hover_rect = QtCore.QRectF()
            self._expand_btn_rect = QtCore.QRectF()
            self._swatch_brush = None
            self._value_str = ""
            return

        color = QtGui.QColor(theme.get_port_color(self.data_type))
        muted = QtGui.QColor(color)
        muted.setAlpha(210)
        self._socket_brush = QtGui.QBrush(color)
        self._socket_muted_brush = QtGui.QBrush(muted)

        self._row_rect = QtCore.QRectF(-15.0, y - PORT_ROW_HEIGHT / 2.0, NODE_WIDTH + 30.0, PORT_ROW_HEIGHT)
        self._child_bg_rect = QtCore.QRectF(2.0, y - PORT_ROW_HEIGHT / 2.0, NODE_WIDTH - 4.0, PORT_ROW_HEIGHT)
        self._hover_rect = QtCore.QRectF(4.0, y - 11.0, NODE_WIDTH - 8.0, 22.0)
        self._socket_hit_rect = QtCore.QRectF(sx - 15.0, y - 12.0, 30.0, 24.0)
        self._swatch_rect = QtCore.QRectF(NODE_WIDTH - 30.0, y - 6.0, 20.0, 12.0)
        self._badge_rect = QtCore.QRectF(NODE_WIDTH - 50.0, y - 9.0, 40.0, 18.0)

        if self.has_children:
            if self.direction == "in":
                self._expand_btn_rect = QtCore.QRectF(10.5, y - 5.5, 11.0, 11.0)
            else:
                self._expand_btn_rect = QtCore.QRectF(NODE_WIDTH - 21.5, y - 5.5, 11.0, 11.0)
        else:
            self._expand_btn_rect = QtCore.QRectF()

        fm: QtGui.QFontMetrics = res["port_fm"]
        if self.direction == "in":
            right_reserve = 38.0 if (self.data_type == "color" and not self._is_connected) else 46.0
            if self.is_child:
                text_left = 30.0
            elif self.has_children or self.has_indent_gutter:
                text_left = 26.0
            else:
                text_left = 13.0
            self._text_rect = QtCore.QRectF(text_left, y - 11.5, NODE_WIDTH - text_left - right_reserve, 23.0)
            self._elided_label = fm.elidedText(self.name, QtCore.Qt.ElideRight, int(self._text_rect.width()))
        else:
            if self.is_child:
                text_right = NODE_WIDTH - 28.0
            elif self.has_children or self.has_indent_gutter:
                text_right = NODE_WIDTH - 26.0
            else:
                text_right = NODE_WIDTH - 13.0
            text_left = 14.0
            self._text_rect = QtCore.QRectF(text_left, y - 11.5, max(20.0, text_right - text_left), 23.0)
            self._elided_label = fm.elidedText(self.name, QtCore.Qt.ElideLeft, int(self._text_rect.width()))

        self._swatch_brush = None
        self._value_str = ""
        if self.direction == "in" and not self._is_connected:
            val = self._inline_value
            if self.data_type == "color" and isinstance(val, (list, tuple)) and len(val) >= 3:
                rgb = [max(0, min(255, int(round(float(c) * 255)))) for c in val[:3]]
                self._swatch_brush = QtGui.QBrush(QtGui.QColor(rgb[0], rgb[1], rgb[2]))
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                self._value_str = f"{float(val):.2f}"

    def socket_local_pos(self) -> QtCore.QPointF:
        return self._socket_pos

    def socket_scene_pos(self) -> QtCore.QPointF:
        return self.node_item.mapToScene(self._socket_pos)

    def socket_hit_rect(self) -> QtCore.QRectF:
        return self._socket_hit_rect

    def expand_btn_rect(self) -> QtCore.QRectF | None:
        return self._expand_btn_rect if self.has_children else None

    def swatch_rect(self) -> QtCore.QRectF | None:
        if self.is_other_port or self.direction != "in" or self._is_connected:
            return None
        if self.data_type == "color":
            return self._swatch_rect
        return None

    def tooltip_text(self) -> str:
        if self.is_other_port:
            kind = "Inputs" if self.direction == "in" else "Outputs"
            return f"{self.node_item.node_name} — Other {kind} (click to browse hidden attributes)"
        return f"{self.node_item.node_name}.{self.name} ({self.data_type})"

    def update(self) -> None:
        self.node_item._invalidate_bake()

    def refresh_inline_state(self) -> None:
        if self.is_other_port:
            return
        if (
            self.direction == "out"
            or self.node_item.node_type == "shadingEngine"
            or self.data_type == "shader"
            or bool(self.wires)
        ):
            self._is_connected = bool(self.wires)
            self._inline_value = None
            self._rebuild_paint_cache()
            self.node_item._invalidate_bake()
            return
        info = maya_bridge.get_plug_info(self.node_item.node_name, self.name)
        if info.get("exists"):
            self._is_connected = bool(info.get("is_connected"))
            self._inline_value = info.get("value")
            if info.get("is_color"):
                self.data_type = "color"
        else:
            self._is_connected = bool(self.wires)
        self._rebuild_paint_cache()
        self.node_item._invalidate_bake()

    def paint_shapes(self, painter: QtGui.QPainter, res: dict[str, Any]) -> None:
        if self.is_other_port:
            if self._snap_highlight:
                painter.setPen(res["port_snap_ring_pen"])
                painter.setBrush(QtCore.Qt.NoBrush)
                painter.drawEllipse(self._socket_pos, 11.5, 11.5)

            r = 8.8 if self._snap_highlight else (8.0 if self._hovered else 7.0)
            has_any = self.node_item.has_any_wires(self.direction)
            if self._hovered or self._snap_highlight or has_any:
                brush = res["other_in_active_brush"] if self.direction == "in" else res["other_out_active_brush"]
            else:
                brush = res["other_idle_brush"]
            painter.setPen(res["other_outline_pen"])
            painter.setBrush(brush)
            painter.drawEllipse(self._socket_pos, r, r)
            return

        if self.is_child:
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(res["child_row_brush"])
            painter.drawRect(self._child_bg_rect)

        if self._snap_highlight:
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(res["port_snap_brush"])
            painter.drawRoundedRect(self._hover_rect, 3.5, 3.5)
        elif self._hovered:
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(res["port_hover_brush"])
            painter.drawRoundedRect(self._hover_rect, 3.5, 3.5)

        if self._snap_highlight:
            painter.setPen(res["port_snap_ring_pen"])
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.drawEllipse(self._socket_pos, PORT_RADIUS + 4.0, PORT_RADIUS + 4.0)

        base_r = (PORT_RADIUS - 0.8) if self.is_child else PORT_RADIUS
        r = base_r + 1.8 if self._snap_highlight else (base_r + 1.1 if self._hovered else base_r)
        painter.setPen(res["port_outline_pen"])
        painter.setBrush(
            self._socket_brush
            if (self.wires or self._is_connected or self._hovered or self._snap_highlight)
            else self._socket_muted_brush
        )
        painter.drawEllipse(self._socket_pos, r, r)

        if self.has_children:
            er = self._expand_btn_rect
            painter.setPen(res["expand_border_hover_pen"] if self._expand_hovered else res["expand_border_pen"])
            painter.setBrush(res["expand_bg_brush"])
            painter.drawRoundedRect(er, 2.0, 2.0)
            cx = er.center().x()
            cy = er.center().y()
            painter.setPen(res["expand_glyph_pen"])
            painter.drawLine(QtCore.QPointF(cx - 2.6, cy), QtCore.QPointF(cx + 2.6, cy))
            if not self.is_expanded:
                painter.drawLine(QtCore.QPointF(cx, cy - 2.6), QtCore.QPointF(cx, cy + 2.6))

        if self.direction == "in" and not self._is_connected:
            if self._swatch_brush is not None:
                painter.setPen(res["swatch_border_pen"])
                painter.setBrush(self._swatch_brush)
                painter.drawRoundedRect(self._swatch_rect, 2.5, 2.5)
            elif self._value_str:
                painter.setPen(QtCore.Qt.NoPen)
                painter.setBrush(res["value_badge_brush"])
                painter.drawRoundedRect(self._badge_rect, 3.0, 3.0)

    def paint_crisp_text(
        self,
        painter: QtGui.QPainter,
        res: dict[str, Any],
        br_left: float,
        br_top: float,
        eff_lod: float,
        port_font: QtGui.QFont,
        port_fm: QtGui.QFontMetrics,
        badge_font: QtGui.QFont,
    ) -> None:
        if self.is_other_port:
            return
        tx = round((self._text_rect.x() - br_left) * eff_lod)
        ty = round((self._text_rect.y() - br_top) * eff_lod)
        tw = max(12.0, self._text_rect.width() * eff_lod)
        th = self._text_rect.height() * eff_lod
        tr = QtCore.QRectF(tx, ty, tw, th)

        painter.setFont(port_font)
        painter.setPen(
            res["text_primary_pen"]
            if (self.wires or self._hovered or self._snap_highlight)
            else res["port_text_pen"]
        )
        if self.direction == "in":
            lbl = port_fm.elidedText(self.name, QtCore.Qt.ElideRight, int(tw))
            painter.drawText(tr, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, lbl)
            if self._swatch_brush is None and self._value_str and not self._is_connected:
                bx = round((self._badge_rect.x() - br_left) * eff_lod)
                by = round((self._badge_rect.y() - br_top) * eff_lod)
                bw = max(10.0, self._badge_rect.width() * eff_lod)
                bh = self._badge_rect.height() * eff_lod
                painter.setPen(res["port_text_pen"])
                painter.setFont(badge_font)
                painter.drawText(
                    QtCore.QRectF(bx, by, bw, bh),
                    QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                    self._value_str,
                )
        else:
            lbl = port_fm.elidedText(self.name, QtCore.Qt.ElideLeft, int(tw))
            painter.drawText(tr, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, lbl)

    def paint(self, painter: QtGui.QPainter, res: dict[str, Any]) -> None:
        self.paint_shapes(painter, res)
        if self.is_other_port:
            return
        painter.setFont(res["port_font"])
        painter.setPen(
            res["text_primary_pen"]
            if (self.wires or self._hovered or self._snap_highlight)
            else res["port_text_pen"]
        )
        if self.direction == "in":
            painter.drawText(self._text_rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, self._elided_label)
            if self._swatch_brush is None and self._value_str:
                painter.setPen(res["port_text_pen"])
                painter.setFont(res["small_font"])
                painter.drawText(self._badge_rect, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, self._value_str)
        else:
            painter.drawText(self._text_rect, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, self._elided_label)

    def _open_color_picker(self) -> None:
        init_color = QtGui.QColor(180, 180, 180)
        if isinstance(self._inline_value, (list, tuple)) and len(self._inline_value) >= 3:
            init_color = QtGui.QColor.fromRgbF(
                max(0.0, min(1.0, float(self._inline_value[0]))),
                max(0.0, min(1.0, float(self._inline_value[1]))),
                max(0.0, min(1.0, float(self._inline_value[2]))),
            )
        dlg = QtWidgets.QColorDialog(init_color)
        dlg.setWindowTitle(f"{self.node_item.node_name}.{self.name}")
        if exec_dialog(dlg):
            chosen = dlg.currentColor()
            rgb = [chosen.redF(), chosen.greenF(), chosen.blueF()]
            maya_bridge.set_plug_value(self.node_item.node_name, self.name, rgb)
            self._inline_value = rgb
            self._rebuild_paint_cache()
            self.node_item._invalidate_bake()
            scene = self.node_item.scene()
            if scene is not None and hasattr(scene, "notify_plug_edited"):
                scene.notify_plug_edited(self.node_item.node_name)


class WireItem(QtWidgets.QGraphicsPathItem):
    """Clean lane-routed or Bezier wire with active-node focus highlighting."""

    def __init__(
        self,
        src_port: PortItem,
        dst_port: PortItem,
        src_raw_attr: str = "",
        dst_raw_attr: str = "",
        routing_mode: str = "lanes",
    ) -> None:
        super().__init__()
        self.src_port = src_port
        self.dst_port = dst_port
        self.src_raw_attr = src_raw_attr or src_port.name
        self.dst_raw_attr = dst_raw_attr or dst_port.name
        self.routing_mode = routing_mode
        self.lane_offset: float = 0.0
        self._hovered = False
        self._cached_shape: QtGui.QPainterPath | None = None

        self.setFlag(QtWidgets.QGraphicsItem.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(1.0)

        self.src_port.wires.append(self)
        self.dst_port.wires.append(self)
        self.src_port.node_item._invalidate_bake()
        self.dst_port.node_item._invalidate_bake()
        self._rebuild_pens()
        self.refresh_tooltip()
        self.update_path()

    def _rebuild_pens(self) -> None:
        port_hex = theme.get_port_color(self.src_port.data_type)
        base_color = _blend_colors(theme.WIRE_COLOR_DEFAULT, port_hex, 0.38)
        active_tint = _blend_colors(theme.WIRE_COLOR_ACTIVE, port_hex, 0.45)
        dim_color = QtGui.QColor(base_color)
        dim_color.setAlpha(95)
        self._pen_default = QtGui.QPen(base_color, 1.7, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap)
        self._pen_active = QtGui.QPen(active_tint, 2.3, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap)
        self._pen_dim = QtGui.QPen(dim_color, 1.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap)

    def refresh_tooltip(self) -> None:
        self.setToolTip(
            f"{self.src_port.node_item.node_name}.{self.src_raw_attr}  →  "
            f"{self.dst_port.node_item.node_name}.{self.dst_raw_attr}"
        )

    def detach(self) -> None:
        if self in self.src_port.wires:
            self.src_port.wires.remove(self)
            self.src_port.node_item._invalidate_bake()
        if self in self.dst_port.wires:
            self.dst_port.wires.remove(self)
            self.dst_port.node_item._invalidate_bake()

    @staticmethod
    def _build_lane_path(p1: QtCore.QPointF, p2: QtCore.QPointF, lane_offset: float) -> QtGui.QPainterPath:
        path = QtGui.QPainterPath(p1)
        x1, y1 = p1.x(), p1.y()
        x2, y2 = p2.x(), p2.y()
        dy = y2 - y1
        stub = 22.0

        if x2 >= x1 + 2.0 * stub:
            if abs(dy) < 2.0:
                path.lineTo(p2)
                return path
            raw_mid = (x1 + x2) * 0.5 + lane_offset
            mid_x = max(x1 + 14.0, min(x2 - 14.0, raw_mid))
            r = min(10.0, abs(mid_x - x1) * 0.85, abs(x2 - mid_x) * 0.85, abs(dy) * 0.48)
            sign_y = 1.0 if dy > 0.0 else -1.0

            path.lineTo(mid_x - r, y1)
            path.quadTo(mid_x, y1, mid_x, y1 + sign_y * r)
            path.lineTo(mid_x, y2 - sign_y * r)
            path.quadTo(mid_x, y2, mid_x + r, y2)
            path.lineTo(x2, y2)
            return path

        # Backward / loop-back wire: neat horizontal bypass corridor
        sx1 = x1 + stub
        sx2 = x2 - stub
        bypass_dir = 1.0 if dy >= 0.0 else -1.0
        mid_y = (y1 + y2) * 0.5 + bypass_dir * (80.0 + abs(lane_offset))
        if abs(mid_y - y1) < 28.0:
            mid_y = y1 + bypass_dir * 85.0
        r = 8.0
        sy1 = 1.0 if (mid_y - y1) >= 0.0 else -1.0
        sy2 = 1.0 if (y2 - mid_y) >= 0.0 else -1.0

        path.lineTo(sx1 - r, y1)
        path.quadTo(sx1, y1, sx1, y1 + sy1 * r)
        path.lineTo(sx1, mid_y - sy1 * r)
        path.quadTo(sx1, mid_y, sx1 - r, mid_y)
        path.lineTo(sx2 + r, mid_y)
        path.quadTo(sx2, mid_y, sx2, mid_y + sy2 * r)
        path.lineTo(sx2, y2 - sy2 * r)
        path.quadTo(sx2, y2, sx2 + r, y2)
        path.lineTo(x2, y2)
        return path

    def update_path(self) -> None:
        self._cached_shape = None
        p1 = self.src_port.socket_scene_pos()
        p2 = self.dst_port.socket_scene_pos()
        if self.routing_mode == "lanes":
            self.setPath(self._build_lane_path(p1, p2, self.lane_offset))
        else:
            dx = abs(p2.x() - p1.x())
            offset = max(40.0, min(145.0, dx * 0.48))
            c1 = QtCore.QPointF(p1.x() + offset, p1.y())
            c2 = QtCore.QPointF(p2.x() - offset, p2.y())
            path = QtGui.QPainterPath(p1)
            path.cubicTo(c1, c2, p2)
            self.setPath(path)

    def shape(self) -> QtGui.QPainterPath:
        if self._cached_shape is None:
            stroker = QtGui.QPainterPathStroker()
            stroker.setWidth(12.0)
            self._cached_shape = stroker.createStroke(self.path())
        return self._cached_shape

    def paint(self, painter: QtGui.QPainter, option, widget=None) -> None:
        res = _get_paint_res()
        scene = self.scene()
        sel_nodes = getattr(scene, "_selected_node_set", ()) if scene is not None else ()
        any_node_selected = bool(sel_nodes)

        if self.isSelected():
            pen = res["wire_pen_selected"]
        elif self._hovered:
            pen = res["wire_pen_hover"]
        elif any_node_selected:
            touches_selected = (
                self.src_port.node_item in sel_nodes or self.dst_port.node_item in sel_nodes
            )
            pen = self._pen_active if touches_selected else self._pen_dim
        else:
            pen = self._pen_default

        painter.setPen(pen)
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawPath(self.path())

    def hoverEnterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().hoverLeaveEvent(event)


class TempWireItem(QtWidgets.QGraphicsPathItem):
    """Live preview wire drawn while connecting from a port (snaps solid when locked to target)."""

    def __init__(self, start_pos: QtCore.QPointF, color_hex: str, direction: str) -> None:
        super().__init__()
        self._start = start_pos
        self._end = start_pos
        self._direction = direction
        self._snapped = False
        self._color = _blend_colors(theme.WIRE_COLOR_ACTIVE, color_hex, 0.35)
        self._snap_color = QtGui.QColor(theme.ACCENT_BLUE)
        self.setZValue(5.0)
        self.set_end_pos(start_pos)

    def set_end_pos(self, pos: QtCore.QPointF, snapped: bool = False) -> None:
        self._end = pos
        self._snapped = snapped
        p1, p2 = (self._start, self._end) if self._direction == "out" else (self._end, self._start)
        dx = abs(p2.x() - p1.x())
        offset = max(36.0, min(140.0, dx * 0.48))
        path = QtGui.QPainterPath(p1)
        path.cubicTo(QtCore.QPointF(p1.x() + offset, p1.y()), QtCore.QPointF(p2.x() - offset, p2.y()), p2)
        self.setPath(path)

    def paint(self, painter: QtGui.QPainter, option, widget=None) -> None:
        if self._snapped:
            pen = QtGui.QPen(self._snap_color, 2.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap)
            painter.setPen(pen)
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.drawPath(self.path())
            painter.setBrush(self._snap_color)
            painter.drawEllipse(self._end, 4.5, 4.5)
        else:
            pen = QtGui.QPen(self._color, 1.9, QtCore.Qt.DashLine, QtCore.Qt.RoundCap)
            painter.setPen(pen)
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.drawPath(self.path())


class CutLineItem(QtWidgets.QGraphicsPathItem):
    """Muted red dashed knife line shown during Ctrl + Right-Drag wire cutting."""

    def __init__(self, start_pos: QtCore.QPointF) -> None:
        super().__init__()
        self._start = start_pos
        self._end = start_pos
        self.setZValue(20.0)

    def set_end_pos(self, pos: QtCore.QPointF) -> None:
        self._end = pos
        path = QtGui.QPainterPath(self._start)
        path.lineTo(self._end)
        self.setPath(path)

    def paint(self, painter: QtGui.QPainter, option, widget=None) -> None:
        pen = QtGui.QPen(QtGui.QColor(theme.ACCENT_RED), 1.8, QtCore.Qt.DashLine, QtCore.Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawPath(self.path())


class NodeItem(QtWidgets.QGraphicsItem):
    """Minimal neutral shading node card with 3px category accent, smart ports, and clean file preview."""

    def __init__(
        self,
        node_name: str,
        node_type: str,
        category: str,
        in_ports: list[PortSpec],
        out_ports: list[PortSpec],
        display_mode: int = DISPLAY_CONNECTED,
        connected_in: set[str] | None = None,
        connected_out: set[str] | None = None,
    ) -> None:
        super().__init__()
        self.node_name = node_name
        self.node_type = node_type
        self.category = category
        self.display_mode: int = display_mode if display_mode in (1, 2, 3) else DISPLAY_CONNECTED
        self._connected_in_attrs: set[str] = set(connected_in or ())
        self._connected_out_attrs: set[str] = set(connected_out or ())
        self._pinned_in_ports: set[str] = set()
        self._pinned_out_ports: set[str] = set()
        self.in_port_specs = list(in_ports)
        self.out_port_specs = list(out_ports)
        self.input_ports: dict[str, PortItem] = {}
        self.output_ports: dict[str, PortItem] = {}
        self._expanded_ports: set[tuple[str, str]] = set()
        self.other_in_port = PortItem(
            self,
            PortSpec("_other_in", "in", "other"),
            HEADER_HEIGHT / 2.0,
            is_other_port=True,
        )
        self.other_out_port = PortItem(
            self,
            PortSpec("_other_out", "out", "other"),
            HEADER_HEIGHT / 2.0,
            is_other_port=True,
        )
        self._pixmap: QtGui.QPixmap | None = None
        self._file_meta: dict[str, Any] = {}
        self._texture_missing: bool = False
        self._ramp_entries: list[dict[str, Any]] = []
        self.is_solo: bool = False
        self._body_height = 36.0
        self._hovered_btn: str | None = None
        self._hovered_port: PortItem | None = None
        self._hovered_expand_port: PortItem | None = None
        self._all_ports_list: list[PortItem] = []

        self._card_rect = QtCore.QRectF()
        self._shadow_rect = QtCore.QRectF()
        self._bounding_rect = QtCore.QRectF()
        self._header_path = QtGui.QPainterPath()
        self._accent_path = QtGui.QPainterPath()
        self._header_brush = QtGui.QBrush()
        self._accent_brush = QtGui.QBrush()
        self._title_rect = QtCore.QRectF()
        self._sub_rect = QtCore.QRectF()
        self._elided_name = node_name
        self._elided_type = node_type
        self._thumb_box_rect = QtCore.QRectF()
        self._thumb_target_rect: QtCore.QRect | None = None
        self._elided_fname = ""
        self._meta_left_rect = QtCore.QRectF()
        self._meta_right_str = ""
        self._meta_right_rect = QtCore.QRectF()
        self._ramp_bar_rect = QtCore.QRectF()
        self._ramp_brush = QtGui.QBrush()
        self._baked_pixmap: QtGui.QPixmap | None = None
        self._baked_lod: float = 0.0
        self._baked_dpr: float = 1.0
        self._baked_src_rect = QtCore.QRectF()
        self._lod_pixmap: QtGui.QPixmap | None = None
        self._lod_baked_lod: float = 0.0
        self._lod_baked_dpr: float = 1.0
        self._lod_dst_rect = QtCore.QRectF()
        self._lod_src_rect = QtCore.QRectF()

        self.setFlags(
            QtWidgets.QGraphicsItem.ItemIsMovable
            | QtWidgets.QGraphicsItem.ItemIsSelectable
            | QtWidgets.QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self.setToolTip(f"{node_name} ({node_type})")
        self.setZValue(2.0)

        self.rebuild_ports()

    @property
    def collapsed(self) -> bool:
        return self.display_mode == DISPLAY_COMPACT

    @collapsed.setter
    def collapsed(self, value: bool) -> None:
        self.display_mode = DISPLAY_COMPACT if value else DISPLAY_CONNECTED

    def set_display_mode(self, mode: int, rebuild: bool = True) -> bool:
        """Switch node display mode (1=Compact, 2=Connected Only, 3=Full)."""
        if mode not in (DISPLAY_COMPACT, DISPLAY_CONNECTED, DISPLAY_FULL):
            return False
        if self.display_mode == mode:
            return False
        self.display_mode = mode
        if rebuild:
            self.rebuild_ports()
        return True

    def cycle_display_mode(self) -> int:
        """Cycle display mode: Connected (2) -> Full (3) -> Compact (1) -> Connected (2)."""
        nxt = {
            DISPLAY_CONNECTED: DISPLAY_FULL,
            DISPLAY_FULL: DISPLAY_COMPACT,
            DISPLAY_COMPACT: DISPLAY_CONNECTED,
        }.get(self.display_mode, DISPLAY_CONNECTED)
        self.set_display_mode(nxt, rebuild=True)
        return nxt

    def pin_port(self, attr_name: str, direction: str) -> None:
        if direction == "in":
            self._pinned_in_ports.add(attr_name)
        else:
            self._pinned_out_ports.add(attr_name)

    def unpin_port(self, attr_name: str, direction: str) -> None:
        if direction == "in":
            self._pinned_in_ports.discard(attr_name)
        else:
            self._pinned_out_ports.discard(attr_name)

    @staticmethod
    def _spec_matches_attr_set(spec: PortSpec, attr_set: set[str]) -> bool:
        if spec.name in attr_set:
            return True
        return any(ch.name in attr_set for ch in spec.children)

    def _visible_port_specs(self) -> tuple[list[PortSpec], list[PortSpec]]:
        if self.display_mode == DISPLAY_FULL:
            return list(self.in_port_specs), list(self.out_port_specs)
        if self.display_mode == DISPLAY_COMPACT:
            return [], []

        active_in = self._connected_in_attrs | self._pinned_in_ports
        active_out = self._connected_out_attrs | self._pinned_out_ports
        vis_in = [s for s in self.in_port_specs if self._spec_matches_attr_set(s, active_in)]
        vis_out = [s for s in self.out_port_specs if self._spec_matches_attr_set(s, active_out)]

        if not vis_in and not vis_out:
            vis_out = list(self.out_port_specs[:1])
            vis_in = list(self.in_port_specs[:2])
        elif vis_in and not vis_out and self.out_port_specs:
            vis_out = list(self.out_port_specs[:1])
        return vis_in, vis_out

    def sync_connected_attrs(self, conn_in: set[str], conn_out: set[str]) -> bool:
        """Update tracked connected attributes and rebuild visible ports if Mode 2 set changed."""
        self._connected_in_attrs = set(conn_in)
        self._connected_out_attrs = set(conn_out)
        if self.display_mode != DISPLAY_CONNECTED:
            return False
        vis_in, vis_out = self._visible_port_specs()
        want_in = {s.name for s in vis_in}
        want_out = {s.name for s in vis_out}
        have_in = {p.name for p in self.input_ports.values() if not p.is_child}
        have_out = {p.name for p in self.output_ports.values() if not p.is_child}
        if want_in != have_in or want_out != have_out:
            self.rebuild_ports()
            return True
        return False

    def _collapse_btn_rect(self) -> QtCore.QRectF:
        return _COLLAPSE_BTN_RECT

    def _add_port_btn_rect(self) -> QtCore.QRectF:
        return _ADD_PORT_BTN_RECT

    def _invalidate_bake(self) -> None:
        self._baked_pixmap = None
        self._baked_lod = 0.0
        self._lod_pixmap = None
        self._lod_baked_lod = 0.0
        self.update()

    def _rebuild_paint_cache(self) -> None:
        res = _get_paint_res()
        total_h = HEADER_HEIGHT + self._body_height
        self._card_rect = QtCore.QRectF(0.0, 0.0, NODE_WIDTH, total_h)
        self._shadow_rect = self._card_rect.translated(0.0, 2.0)
        self._bounding_rect = QtCore.QRectF(-16.0, -4.0, NODE_WIDTH + 32.0, total_h + 10.0)
        self._baked_pixmap = None
        self._baked_lod = 0.0
        self._lod_pixmap = None
        self._lod_baked_lod = 0.0

        self._header_path = _build_top_rounded_path(NODE_WIDTH, HEADER_HEIGHT, CARD_RADIUS, round_bottom=self.collapsed)
        strip_path = QtGui.QPainterPath()
        strip_path.addRect(QtCore.QRectF(0.0, 0.0, 4.0, HEADER_HEIGHT))
        self._accent_path = self._header_path.intersected(strip_path)

        accent_hex = theme.get_category_color(self.category)
        self._accent_brush = QtGui.QBrush(QtGui.QColor(accent_hex))
        self._header_brush = QtGui.QBrush(_blend_colors("#424242", accent_hex, 0.25))
        self._lod_header_brush = QtGui.QBrush(_blend_colors("#3A3A3A", accent_hex, 0.30))
        self._lod_sub_pen = QtGui.QPen(QtGui.QColor("#D4D4D4"))

        right_pad = 100.0 if self.is_solo else 62.0
        self._title_rect = QtCore.QRectF(13.0, 3.0, NODE_WIDTH - right_pad, 23.0)
        self._sub_rect = QtCore.QRectF(13.0, 25.0, NODE_WIDTH - right_pad, 17.0)
        self._elided_name = res["title_fm"].elidedText(self.node_name, QtCore.Qt.ElideRight, int(self._title_rect.width()))
        self._elided_type = res["sub_fm"].elidedText(self.node_type, QtCore.Qt.ElideRight, int(self._sub_rect.width()))

        self._thumb_target_rect = None
        if not self.collapsed and self.node_type in _TEXTURE_PREVIEW_TYPES:
            box_rect = QtCore.QRectF(9.0, HEADER_HEIGHT + 6.0, NODE_WIDTH - 18.0, THUMB_HEIGHT - 6.0)
            self._thumb_box_rect = box_rect
            if self._pixmap is not None:
                px_w = self._pixmap.width()
                px_h = self._pixmap.height()
                self._thumb_target_rect = QtCore.QRectF(
                    box_rect.center().x() - px_w / 2.0,
                    box_rect.center().y() - px_h / 2.0,
                    px_w,
                    px_h,
                ).toRect()

            meta_y = box_rect.bottom() + 2.0
            fname = self._file_meta.get("filename") or "—"
            cs = _short_color_space(self._file_meta.get("color_space") or "")
            uv_rep = self._file_meta.get("uv_repeat")
            right_parts = []
            if cs:
                right_parts.append(cs)
            if uv_rep and (abs(uv_rep[0] - 1.0) > 1e-3 or abs(uv_rep[1] - 1.0) > 1e-3):
                right_parts.append(f"{uv_rep[0]:g}x{uv_rep[1]:g}")
            self._meta_right_str = " · ".join(right_parts)

            fm: QtGui.QFontMetrics = res["meta_fm"]
            right_w = fm.horizontalAdvance(self._meta_right_str) + 8 if self._meta_right_str else 0
            left_w = max(50, int(NODE_WIDTH - 22 - right_w))
            self._meta_left_rect = QtCore.QRectF(9.0, meta_y, left_w, META_ROW_HEIGHT)
            self._meta_right_rect = QtCore.QRectF(NODE_WIDTH - 9.0 - right_w, meta_y, right_w, META_ROW_HEIGHT)
            self._elided_fname = fm.elidedText(fname, QtCore.Qt.ElideMiddle, left_w)

        if not self.collapsed and self.node_type == "ramp":
            bar_rect = QtCore.QRectF(9.0, HEADER_HEIGHT + 6.0, NODE_WIDTH - 18.0, 18.0)
            self._ramp_bar_rect = bar_rect
            grad = QtGui.QLinearGradient(bar_rect.left(), 0.0, bar_rect.right(), 0.0)
            if self._ramp_entries:
                for entry in self._ramp_entries:
                    rgb = entry["color"]
                    grad.setColorAt(
                        max(0.0, min(1.0, float(entry["pos"]))),
                        QtGui.QColor.fromRgbF(
                            max(0.0, min(1.0, float(rgb[0]))),
                            max(0.0, min(1.0, float(rgb[1]))),
                            max(0.0, min(1.0, float(rgb[2]))),
                        ),
                    )
            else:
                grad.setColorAt(0.0, QtGui.QColor(0, 0, 0))
                grad.setColorAt(1.0, QtGui.QColor(255, 255, 255))
            self._ramp_brush = QtGui.QBrush(grad)

    def set_node_name(self, new_name: str) -> None:
        self.node_name = new_name
        self.setToolTip(f"{new_name} ({self.node_type})")
        for p in self._all_ports_list:
            for w in p.wires:
                w.refresh_tooltip()
        self._rebuild_paint_cache()
        self.update()

    def set_solo(self, state: bool) -> None:
        if self.is_solo != state:
            self.is_solo = state
            self._rebuild_paint_cache()
            self.update()

    def refresh_thumbnail(self, force_reload: bool = False) -> None:
        self._pixmap = None
        self._file_meta = {}
        self._texture_missing = False
        self._ramp_entries = []
        if self.node_type in _TEXTURE_PREVIEW_TYPES:
            self._file_meta = maya_bridge.get_file_summary(self.node_name)
            self._texture_missing = bool(self._file_meta.get("missing"))
            path = self._file_meta.get("path", "")
            if isinstance(path, str) and path and not self._texture_missing:
                self._pixmap = _load_texture_thumbnail(path, NODE_WIDTH - 18, THUMB_HEIGHT - 6, force_reload=force_reload)
        elif self.node_type == "ramp":
            self._ramp_entries = maya_bridge.get_ramp_entries(self.node_name)
        self._rebuild_paint_cache()
        self.update()

    def has_any_wires(self, direction: str) -> bool:
        ports = self.input_ports.values() if direction == "in" else self.output_ports.values()
        return any(bool(p.wires or p._is_connected) for p in ports)

    def rebuild_ports(self) -> None:
        self.input_ports.clear()
        self.output_ports.clear()
        self._all_ports_list.clear()
        self._hovered_port = None
        self._hovered_expand_port = None

        self.refresh_thumbnail()

        self.prepareGeometryChange()
        y = float(HEADER_HEIGHT) + 5.0

        if self.display_mode != DISPLAY_COMPACT:
            if self.node_type in _TEXTURE_PREVIEW_TYPES:
                y += THUMB_HEIGHT + META_ROW_HEIGHT + 6.0
            elif self.node_type == "ramp":
                y += 26.0

            vis_in_specs, vis_out_specs = self._visible_port_specs()
            has_out_compound = any(s.children for s in vis_out_specs)
            has_in_compound = any(s.children for s in vis_in_specs)

            for spec in vis_out_specs:
                is_exp = ("out", spec.name) in self._expanded_ports and bool(spec.children)
                p = PortItem(
                    self,
                    spec,
                    y + PORT_ROW_HEIGHT / 2.0,
                    is_expanded=is_exp,
                    has_indent_gutter=has_out_compound,
                )
                p.refresh_inline_state()
                self.output_ports[spec.name] = p
                y += PORT_ROW_HEIGHT
                if is_exp:
                    for ch in spec.children:
                        cp = PortItem(self, ch, y + PORT_ROW_HEIGHT / 2.0, is_child=True)
                        cp.refresh_inline_state()
                        self.output_ports[ch.name] = cp
                        y += PORT_ROW_HEIGHT

            if vis_out_specs and vis_in_specs:
                y += 3.0

            for spec in vis_in_specs:
                is_exp = ("in", spec.name) in self._expanded_ports and bool(spec.children)
                p = PortItem(
                    self,
                    spec,
                    y + PORT_ROW_HEIGHT / 2.0,
                    is_expanded=is_exp,
                    has_indent_gutter=has_in_compound,
                )
                p.refresh_inline_state()
                self.input_ports[spec.name] = p
                y += PORT_ROW_HEIGHT
                if is_exp:
                    for ch in spec.children:
                        cp = PortItem(self, ch, y + PORT_ROW_HEIGHT / 2.0, is_child=True)
                        cp.refresh_inline_state()
                        self.input_ports[ch.name] = cp
                        y += PORT_ROW_HEIGHT

            self._body_height = max(20.0, y - HEADER_HEIGHT + 5.0)
        else:
            mid_y = HEADER_HEIGHT / 2.0
            for spec in self.out_port_specs:
                p = PortItem(self, spec, mid_y)
                self.output_ports[spec.name] = p
            for spec in self.in_port_specs:
                p = PortItem(self, spec, mid_y)
                self.input_ports[spec.name] = p
            self._body_height = 0.0

        self._all_ports_list = list(self.output_ports.values()) + list(self.input_ports.values())
        self._rebuild_paint_cache()
        self.update()
        scene = self.scene()
        if scene is not None and hasattr(scene, "rebind_wires_for_node"):
            scene.rebind_wires_for_node(self)
        else:
            self._update_all_wires()

    def get_port(self, attr_name: str, direction: str) -> PortItem | None:
        ports = self.output_ports if direction == "out" else self.input_ports
        if attr_name in ports:
            return ports[attr_name]
        clean = attr_name.split("[", 1)[0]
        if clean in ports:
            return ports[clean]
        specs = self.out_port_specs if direction == "out" else self.in_port_specs
        for spec in specs:
            if any(ch.name == clean for ch in spec.children):
                if spec.name in ports:
                    return ports[spec.name]
        top = maya_bridge._top_attr_name(self.node_name, clean)
        if top in ports:
            return ports[top]
        return None

    def all_ports(self) -> list[PortItem]:
        return list(self._all_ports_list)

    def _other_port_at_local_pos(self, pos: QtCore.QPointF) -> PortItem | None:
        if self.other_in_port._socket_hit_rect.contains(pos):
            return self.other_in_port
        if self.other_out_port._socket_hit_rect.contains(pos):
            return self.other_out_port
        return None

    def _port_at_local_pos(self, pos: QtCore.QPointF) -> PortItem | None:
        other = self._other_port_at_local_pos(pos)
        if other is not None:
            return other
        if self.collapsed:
            return None
        for p in self._all_ports_list:
            if p._socket_hit_rect.contains(pos):
                return p
        for p in self._all_ports_list:
            if p._row_rect.contains(pos):
                return p
        return None

    def _expand_port_at_local_pos(self, pos: QtCore.QPointF) -> PortItem | None:
        if self.collapsed:
            return None
        for p in self._all_ports_list:
            if p.has_children and p._expand_btn_rect.adjusted(-2.0, -2.0, 2.0, 2.0).contains(pos):
                return p
        return None

    def port_for_wire_drag(self, local_pos: QtCore.QPointF) -> PortItem | None:
        """Return the PortItem whose socket starts a wire drag at local_pos, or None."""
        if self._other_port_at_local_pos(local_pos) is not None:
            return None
        if self._collapse_btn_rect().contains(local_pos) or self._add_port_btn_rect().contains(local_pos):
            return None
        if self._expand_port_at_local_pos(local_pos) is not None:
            return None
        port = self._port_at_local_pos(local_pos)
        if port is None:
            return None
        sw = port.swatch_rect()
        if sw is not None and sw.adjusted(-2, -2, 2, 2).contains(local_pos):
            return None
        if port.socket_hit_rect().contains(local_pos):
            return port
        return None

    def _update_all_wires(self) -> None:
        for p in self.all_ports():
            for w in p.wires:
                w.update_path()

    def boundingRect(self) -> QtCore.QRectF:
        return self._bounding_rect

    def total_height(self) -> float:
        return HEADER_HEIGHT + self._body_height

    def _bake_card_at_lod(self, target_lod: float, dpr: float) -> None:
        br = self._bounding_rect
        dpr = max(1.0, float(dpr))
        bake_scale = min(4.0, max(0.15, float(target_lod)) * dpr)
        eff_lod = bake_scale / dpr
        pix_w = max(1, int(math.ceil(br.width() * bake_scale)))
        pix_h = max(1, int(math.ceil(br.height() * bake_scale)))
        pix = QtGui.QPixmap(pix_w, pix_h)
        pix.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pix)
        p.setRenderHints(
            QtGui.QPainter.Antialiasing
            | QtGui.QPainter.TextAntialiasing
            | QtGui.QPainter.SmoothPixmapTransform
        )
        p.scale(bake_scale, bake_scale)
        p.translate(-br.left(), -br.top())
        self._paint_card_shapes(p)

        p.resetTransform()
        p.scale(dpr, dpr)
        self._paint_card_crisp_text(p, br.left(), br.top(), eff_lod)
        p.end()

        pix.setDevicePixelRatio(dpr)
        self._baked_pixmap = pix
        self._baked_lod = float(target_lod)
        self._baked_dpr = dpr
        self._baked_src_rect = QtCore.QRectF(0.0, 0.0, float(pix_w), float(pix_h))
        self._lod_pixmap = None
        self._lod_baked_lod = 0.0

    def _bake_lod_card(self, target_lod: float, dpr: float) -> None:
        res = _get_paint_res()
        card_h = self.total_height()
        ref_lod = max(0.15, float(target_lod))
        dpr = max(1.0, float(dpr))
        banner_h = min(card_h, max(float(HEADER_HEIGHT), 36.0 / ref_lod))
        round_bottom = banner_h >= (card_h - 1.0)
        dst_rect = self._bounding_rect

        bake_scale = ref_lod * dpr
        pix_w = max(1, int(math.ceil(dst_rect.width() * bake_scale)))
        pix_h = max(1, int(math.ceil(dst_rect.height() * bake_scale)))
        pix = QtGui.QPixmap(pix_w, pix_h)
        pix.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pix)
        p.setRenderHints(
            QtGui.QPainter.Antialiasing
            | QtGui.QPainter.TextAntialiasing
            | QtGui.QPainter.SmoothPixmapTransform
        )

        # Step A: Clean card silhouette, thumbnail/ramp, header banner, and socket dots
        p.scale(bake_scale, bake_scale)
        p.translate(-dst_rect.left(), -dst_rect.top())

        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(res["shadow_brush"])
        p.drawRoundedRect(self._shadow_rect, CARD_RADIUS, CARD_RADIUS)

        p.setBrush(res["card_bg_brush"])
        p.drawRoundedRect(self._card_rect, CARD_RADIUS, CARD_RADIUS)

        if not self.collapsed and self.node_type in _TEXTURE_PREVIEW_TYPES:
            p.setPen(res["thumb_missing_border_pen"] if self._texture_missing else res["thumb_border_pen"])
            p.setBrush(res["thumb_bg_brush"])
            p.drawRoundedRect(self._thumb_box_rect, 4.0, 4.0)
            if self._pixmap is not None and self._thumb_target_rect is not None:
                p.drawPixmap(self._thumb_target_rect, self._pixmap)

        if not self.collapsed and self.node_type == "ramp":
            p.setPen(res["thumb_border_pen"])
            p.setBrush(self._ramp_brush)
            p.drawRoundedRect(self._ramp_bar_rect, 3.0, 3.0)

        banner_path = _build_top_rounded_path(float(NODE_WIDTH), banner_h, CARD_RADIUS, round_bottom=round_bottom)
        p.fillPath(banner_path, self._lod_header_brush)

        accent_w = min(10.0, max(4.0, 4.5 / ref_lod))
        p.save()
        p.setClipPath(banner_path)
        p.fillRect(QtCore.QRectF(0.0, 0.0, accent_w, banner_h), self._accent_brush)
        p.restore()

        if not round_bottom:
            p.setPen(res["divider_pen"])
            p.drawLine(QtCore.QPointF(0.0, banner_h), QtCore.QPointF(float(NODE_WIDTH), banner_h))

        p.setPen(res["border_pen_solo_lod"] if self.is_solo else res["border_pen_default"])
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRoundedRect(self._card_rect, CARD_RADIUS, CARD_RADIUS)

        if not self.collapsed and ref_lod >= 0.22:
            p.setPen(res["port_outline_pen"])
            for port in self._all_ports_list:
                base_r = (PORT_RADIUS - 0.8) if port.is_child else PORT_RADIUS
                p.setBrush(
                    port._socket_brush
                    if (port.wires or port._is_connected)
                    else port._socket_muted_brush
                )
                p.drawEllipse(port._socket_pos, base_r, base_r)

        if ref_lod >= 0.22:
            self.other_in_port.paint(p, res)
            self.other_out_port.paint(p, res)

        # Step B: Native 1:1 hinted screen-pixel text (zero blurry micro-text)
        p.resetTransform()
        p.scale(dpr, dpr)

        left_px = round((-dst_rect.left() + accent_w) * ref_lod + 5.0)
        top_px = round(-dst_rect.top() * ref_lod)
        banner_h_px = banner_h * ref_lod
        avail_w_px = max(24.0, (-dst_rect.left() + float(NODE_WIDTH)) * ref_lod - left_px - 4.0)

        chosen_font = None
        chosen_fm = None
        chosen_px = 12
        for cand_px in (12, 11, 10):
            f, fm = _get_lod_font(cand_px, bold=True)
            chosen_font, chosen_fm, chosen_px = f, fm, cand_px
            if fm.horizontalAdvance(self.node_name) <= avail_w_px:
                break

        elided_title = chosen_fm.elidedText(self.node_name, QtCore.Qt.ElideRight, int(avail_w_px))
        if ref_lod >= 0.22 and banner_h_px >= chosen_px + 13.0:
            sub_font, sub_fm = _get_lod_font(9, bold=False)
            line_h1 = float(chosen_px + 3)
            line_h2 = 12.0
            pad_top = max(2.0, (banner_h_px - (line_h1 + line_h2)) * 0.5)
            title_rect = QtCore.QRectF(left_px, round(top_px + pad_top), avail_w_px, line_h1)
            sub_rect = QtCore.QRectF(left_px, round(top_px + pad_top + line_h1), avail_w_px, line_h2)
            p.setFont(chosen_font)
            p.setPen(res["header_text_pen"])
            p.drawText(title_rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, elided_title)
            elided_sub = sub_fm.elidedText(self.node_type, QtCore.Qt.ElideRight, int(avail_w_px))
            p.setFont(sub_font)
            p.setPen(self._lod_sub_pen)
            p.drawText(sub_rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, elided_sub)
        else:
            title_rect = QtCore.QRectF(left_px, top_px, avail_w_px, banner_h_px)
            p.setFont(chosen_font)
            p.setPen(res["header_text_pen"])
            p.drawText(title_rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, elided_title)

        p.end()

        pix.setDevicePixelRatio(dpr)
        self._lod_pixmap = pix
        self._lod_baked_lod = float(target_lod)
        self._lod_baked_dpr = dpr
        self._lod_dst_rect = dst_rect
        self._lod_src_rect = QtCore.QRectF(0.0, 0.0, float(pix_w), float(pix_h))
        self._baked_pixmap = None
        self._baked_lod = 0.0

    @staticmethod
    def _blit_pixmap_crisp(
        painter: QtGui.QPainter,
        pix: QtGui.QPixmap,
        src_rect: QtCore.QRectF,
        dst_rect: QtCore.QRectF,
        baked_lod: float,
        baked_dpr: float,
        cur_lod: float,
        cur_dpr: float,
        interactive_zoom: bool,
    ) -> None:
        wt = painter.worldTransform()
        is_exact = (
            not interactive_zoom
            and abs(cur_lod - baked_lod) <= 0.002
            and abs(cur_dpr - baked_dpr) < 0.01
            and (baked_lod * baked_dpr) <= 4.0 + 1e-4
            and abs(wt.m12()) < 1e-6
            and abs(wt.m21()) < 1e-6
        )
        if is_exact:
            tl = wt.map(dst_rect.topLeft())
            snap_x = round(tl.x() * cur_dpr) / cur_dpr
            snap_y = round(tl.y() * cur_dpr) / cur_dpr
            painter.save()
            painter.resetTransform()
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, False)
            painter.drawPixmap(QtCore.QPointF(snap_x, snap_y), pix)
            painter.restore()
        else:
            painter.save()
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            painter.drawPixmap(dst_rect, pix, src_rect)
            painter.restore()

    def paint(self, painter: QtGui.QPainter, option, widget=None) -> None:
        lod = float(
            option.levelOfDetailFromTransform(painter.worldTransform())
            if hasattr(option, "levelOfDetailFromTransform")
            else painter.worldTransform().m11()
        )
        dpr = _get_screen_dpr(widget)
        scene = self.scene()
        interactive_zoom = bool(getattr(scene, "_interactive_zooming", False)) if scene is not None else False
        lod_threshold = float(getattr(scene, "property_lod_threshold", 0.45)) if scene is not None else 0.45
        res = _get_paint_res()

        # 3-tier smart LOD with selected-node priority:
        # Selected node stays full-detail down to 0.22x so ports remain readable & wireable while zoomed out.
        selected_priority = self.isSelected() and lod >= 0.22
        if lod < lod_threshold and not selected_priority:
            if self._lod_pixmap is None or (
                not interactive_zoom
                and (abs(lod - self._lod_baked_lod) > 0.002 or abs(dpr - self._lod_baked_dpr) >= 0.01)
            ):
                self._bake_lod_card(lod, dpr)
            if self._lod_pixmap is not None:
                self._blit_pixmap_crisp(
                    painter,
                    self._lod_pixmap,
                    self._lod_src_rect,
                    self._lod_dst_rect,
                    self._lod_baked_lod,
                    self._lod_baked_dpr,
                    lod,
                    dpr,
                    interactive_zoom,
                )
            if self.isSelected() and not self.is_solo:
                painter.setPen(res["border_pen_selected_lod"])
                painter.setBrush(QtCore.Qt.NoBrush)
                painter.drawRoundedRect(
                    self._card_rect.adjusted(0.8, 0.8, -0.8, -0.8), CARD_RADIUS, CARD_RADIUS
                )
            return

        if self._baked_pixmap is None or (
            not interactive_zoom
            and (abs(lod - self._baked_lod) > 0.002 or abs(dpr - self._baked_dpr) >= 0.01)
        ):
            self._bake_card_at_lod(lod, dpr)
        if self._baked_pixmap is not None:
            self._blit_pixmap_crisp(
                painter,
                self._baked_pixmap,
                self._baked_src_rect,
                self._bounding_rect,
                self._baked_lod,
                self._baked_dpr,
                lod,
                dpr,
                interactive_zoom,
            )
        if self.isSelected() and not self.is_solo:
            painter.setPen(res["border_pen_selected"])
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.drawRoundedRect(self._card_rect.adjusted(0.8, 0.8, -0.8, -0.8), CARD_RADIUS, CARD_RADIUS)

    def _paint_card_shapes(self, painter: QtGui.QPainter) -> None:
        res = _get_paint_res()

        # Subtle soft shadow
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(res["shadow_brush"])
        painter.drawRoundedRect(self._shadow_rect, CARD_RADIUS, CARD_RADIUS)

        # Card body
        painter.setBrush(res["card_bg_brush"])
        painter.drawRoundedRect(self._card_rect, CARD_RADIUS, CARD_RADIUS)

        # Maya-gray header with fresh 20% category wash + crisp 4px left accent bar (no setClipPath)
        painter.fillPath(self._header_path, self._header_brush)
        painter.fillPath(self._accent_path, self._accent_brush)

        if not self.collapsed:
            painter.setPen(res["divider_pen"])
            painter.drawLine(QtCore.QPointF(0.0, HEADER_HEIGHT), QtCore.QPointF(NODE_WIDTH, HEADER_HEIGHT))

        # Clean file/aiImage preview box (thumbnail pixmap only; text drawn at native 1:1 DPI)
        if not self.collapsed and self.node_type in _TEXTURE_PREVIEW_TYPES:
            box_rect = self._thumb_box_rect
            painter.setPen(res["thumb_missing_border_pen"] if self._texture_missing else res["thumb_border_pen"])
            painter.setBrush(res["thumb_bg_brush"])
            painter.drawRoundedRect(box_rect, 4.0, 4.0)
            if self._pixmap is not None and self._thumb_target_rect is not None:
                painter.drawPixmap(self._thumb_target_rect, self._pixmap)

        # Live gradient preview bar on ramp nodes
        if not self.collapsed and self.node_type == "ramp":
            painter.setPen(res["thumb_border_pen"])
            painter.setBrush(self._ramp_brush)
            painter.drawRoundedRect(self._ramp_bar_rect, 3.0, 3.0)

        if self.is_solo:
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(res["solo_bg_brush"])
            painter.drawRoundedRect(_SOLO_RECT, 3.0, 3.0)

        # Minimal header buttons: Display Mode (1/2/3 bars) and Pin/Add Port (+) hover pill
        for btn_id, btn_rect in (
            ("collapse", _COLLAPSE_BTN_RECT),
            ("add_port", _ADD_PORT_BTN_RECT),
        ):
            is_hov = self._hovered_btn == btn_id
            if is_hov:
                painter.setPen(QtCore.Qt.NoPen)
                painter.setBrush(res["hover_pill_brush"])
                painter.drawRoundedRect(btn_rect, 3.5, 3.5)
            if btn_id == "collapse":
                pen = res["text_primary_pen"] if is_hov else res["text_secondary_pen"]
                mode_pen = QtGui.QPen(pen.color(), 1.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap)
                painter.setPen(mode_pen)
                x1 = btn_rect.left() + 3.0
                x2 = btn_rect.right() - 3.0
                cy = btn_rect.center().y()
                n_bars = self.display_mode
                offsets = (0.0,) if n_bars == 1 else ((-2.2, 2.2) if n_bars == 2 else (-4.0, 0.0, 4.0))
                for dy in offsets:
                    painter.drawLine(QtCore.QPointF(x1, cy + dy), QtCore.QPointF(x2, cy + dy))

        # Card outline (selection ring drawn dynamically in paint() to avoid re-baking pixmap on selection)
        if self.is_solo:
            painter.setPen(res["border_pen_solo"])
        else:
            painter.setPen(res["border_pen_default"])
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawRoundedRect(self._card_rect, CARD_RADIUS, CARD_RADIUS)

        if not self.collapsed:
            for p in self._all_ports_list:
                p.paint_shapes(painter, res)

        # Header "Other..." ports always visible on left/right edges (matching Maya Hypershade)
        self.other_in_port.paint(painter, res)
        self.other_out_port.paint(painter, res)

    def _paint_card_crisp_text(
        self,
        painter: QtGui.QPainter,
        br_left: float,
        br_top: float,
        eff_lod: float,
    ) -> None:
        res = _get_paint_res()

        def _map_rect(r: QtCore.QRectF) -> QtCore.QRectF:
            return QtCore.QRectF(
                round((r.x() - br_left) * eff_lod),
                round((r.y() - br_top) * eff_lod),
                max(8.0, r.width() * eff_lod),
                max(8.0, r.height() * eff_lod),
            )

        title_font, title_fm = _get_crisp_font(int(round(16.5 * eff_lod)), QtGui.QFont.Bold)
        tr = _map_rect(self._title_rect)
        painter.setFont(title_font)
        painter.setPen(res["header_text_pen"])
        painter.drawText(
            tr,
            QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
            title_fm.elidedText(self.node_name, QtCore.Qt.ElideRight, int(tr.width())),
        )

        sub_font, sub_fm = _get_crisp_font(int(round(12.5 * eff_lod)), QtGui.QFont.DemiBold)
        sr = _map_rect(self._sub_rect)
        painter.setFont(sub_font)
        painter.setPen(res["sub_text_pen"])
        painter.drawText(
            sr,
            QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
            sub_fm.elidedText(self.node_type, QtCore.Qt.ElideRight, int(sr.width())),
        )

        if self.is_solo:
            solo_font, _ = _get_crisp_font(int(round(9.5 * eff_lod)), QtGui.QFont.Bold)
            painter.setFont(solo_font)
            painter.setPen(res["solo_text_pen"])
            painter.drawText(_map_rect(_SOLO_RECT), QtCore.Qt.AlignCenter, "SOLO")

        plus_font, _ = _get_crisp_font(int(round(13.0 * eff_lod)), QtGui.QFont.Bold)
        painter.setFont(plus_font)
        painter.setPen(res["text_primary_pen"] if self._hovered_btn == "add_port" else res["text_secondary_pen"])
        painter.drawText(_map_rect(_ADD_PORT_BTN_RECT), QtCore.Qt.AlignCenter, "+")

        if not self.collapsed and self.node_type in _TEXTURE_PREVIEW_TYPES:
            if self._pixmap is None:
                no_tex_font, _ = _get_crisp_font(int(round(12.5 * eff_lod)), QtGui.QFont.Bold if self._texture_missing else QtGui.QFont.DemiBold)
                painter.setFont(no_tex_font)
                painter.setPen(res["thumb_missing_text_pen"] if self._texture_missing else res["text_muted_pen"])
                lbl_empty = "MISSING TEXTURE" if self._texture_missing else "No Texture"
                painter.drawText(_map_rect(self._thumb_box_rect), QtCore.Qt.AlignCenter, lbl_empty)

            fname = self._file_meta.get("filename") or "—"
            meta_font, meta_fm = _get_crisp_font(int(round(12.5 * eff_lod)), QtGui.QFont.Normal)
            mr_left = _map_rect(self._meta_left_rect)
            painter.setFont(meta_font)
            painter.setPen(res["thumb_missing_text_pen"] if self._texture_missing else res["text_secondary_pen"])
            painter.drawText(
                mr_left,
                QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                meta_fm.elidedText(fname, QtCore.Qt.ElideMiddle, int(mr_left.width())),
            )
            if self._meta_right_str:
                meta_r_font, _ = _get_crisp_font(int(round(12.0 * eff_lod)), QtGui.QFont.Normal)
                painter.setFont(meta_r_font)
                painter.setPen(res["text_muted_pen"])
                painter.drawText(
                    _map_rect(self._meta_right_rect),
                    QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                    self._meta_right_str,
                )

        if not self.collapsed:
            port_font, port_fm = _get_crisp_font(int(round(13.5 * eff_lod)), QtGui.QFont.DemiBold)
            badge_font, _ = _get_crisp_font(int(round(12.0 * eff_lod)), QtGui.QFont.DemiBold)
            for p in self._all_ports_list:
                p.paint_crisp_text(painter, res, br_left, br_top, eff_lod, port_font, port_fm, badge_font)

    def hoverMoveEvent(self, event) -> None:
        pos = event.pos()
        new_hover = None
        if self._collapse_btn_rect().contains(pos):
            new_hover = "collapse"
        elif self._add_port_btn_rect().contains(pos):
            new_hover = "add_port"

        dirty = False
        if new_hover != self._hovered_btn:
            self._hovered_btn = new_hover
            dirty = True

        new_exp = self._expand_port_at_local_pos(pos) if new_hover is None else None
        if new_exp is not self._hovered_expand_port:
            if self._hovered_expand_port is not None:
                self._hovered_expand_port._expand_hovered = False
            if new_exp is not None:
                new_exp._expand_hovered = True
            self._hovered_expand_port = new_exp
            dirty = True

        new_port = self._port_at_local_pos(pos) if (new_hover is None and new_exp is None) else None
        if new_port is not self._hovered_port:
            if self._hovered_port is not None:
                self._hovered_port._hovered = False
            if new_port is not None:
                new_port._hovered = True
            self._hovered_port = new_port
            dirty = True

        if new_hover == "collapse":
            self.setToolTip("Display Mode: 1=Compact, 2=Connected, 3=Full (click to cycle)")
        elif new_hover == "add_port":
            self.setToolTip("Pin / Show Ports (+)")
        elif new_port is not None:
            self.setToolTip(new_port.tooltip_text())
        else:
            self.setToolTip(f"{self.node_name} ({self.node_type})")

        over_interactive = (
            new_hover is not None
            or new_exp is not None
            or (new_port is not None and new_port._socket_hit_rect.contains(pos))
        )
        self.setCursor(QtCore.Qt.PointingHandCursor if over_interactive else QtCore.Qt.ArrowCursor)

        if dirty:
            self._invalidate_bake()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        dirty = False
        if self._hovered_btn is not None:
            self._hovered_btn = None
            dirty = True
        if self._hovered_expand_port is not None:
            self._hovered_expand_port._expand_hovered = False
            self._hovered_expand_port = None
            dirty = True
        if self._hovered_port is not None:
            self._hovered_port._hovered = False
            self._hovered_port = None
            self.setToolTip(f"{self.node_name} ({self.node_type})")
            dirty = True
        self.setCursor(QtCore.Qt.ArrowCursor)
        if dirty:
            self._invalidate_bake()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == QtCore.Qt.LeftButton:
            pos = event.pos()
            other_port = self._other_port_at_local_pos(pos)
            if other_port is not None:
                scene = self.scene()
                if scene is not None and hasattr(scene, "handle_other_port_click"):
                    scene.handle_other_port_click(self, other_port.direction, event.screenPos())
                event.accept()
                return
            if self._collapse_btn_rect().contains(pos):
                self.cycle_display_mode()
                event.accept()
                return
            if self._add_port_btn_rect().contains(pos):
                scene = self.scene()
                if scene is not None and hasattr(scene, "open_port_picker"):
                    scene.open_port_picker(self, event.screenPos())
                event.accept()
                return
            exp_port = self._expand_port_at_local_pos(pos)
            if exp_port is not None:
                key = (exp_port.direction, exp_port.name)
                if key in self._expanded_ports:
                    self._expanded_ports.discard(key)
                else:
                    self._expanded_ports.add(key)
                self.rebuild_ports()
                event.accept()
                return
            port = self._port_at_local_pos(pos)
            if port is not None:
                sw = port.swatch_rect()
                if sw is not None and sw.adjusted(-2, -2, 2, 2).contains(pos):
                    port._open_color_picker()
                    event.accept()
                    return
                if port.socket_hit_rect().contains(pos):
                    scene = self.scene()
                    if scene is not None and hasattr(scene, "start_wire_drag"):
                        scene.start_wire_drag(port, event.scenePos())
                        event.accept()
                        return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == QtCore.Qt.LeftButton and event.pos().y() <= HEADER_HEIGHT:
            scene = self.scene()
            if scene is not None and hasattr(scene, "request_rename_node"):
                scene.request_rename_node(self)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def itemChange(self, change, value):
        if change == QtWidgets.QGraphicsItem.ItemPositionHasChanged:
            self._update_all_wires()
        elif change == QtWidgets.QGraphicsItem.ItemSelectedHasChanged:
            self.setZValue(4.0 if value else 2.0)
            self.update()
        return super().itemChange(change, value)


class BackdropColorPopup(QtWidgets.QFrame):
    """Compact palette popup for picking a Backdrop's preset or custom color."""

    def __init__(
        self,
        current_hex: str,
        on_color_chosen: Callable[[str], None],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        self._on_color_chosen = on_color_chosen
        self._current_hex = current_hex.upper()

        self.setStyleSheet(
            """
            BackdropColorPopup {
                background-color: #464646;
                border: 1px solid #727272;
                border-radius: 8px;
            }
            """
        )

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(7)

        lbl = QtWidgets.QLabel("Backdrop Color")
        lbl.setStyleSheet(f"color: {theme.TEXT_PRIMARY}; font-weight: 600; font-size: 11px;")
        layout.addWidget(lbl)

        grid = QtWidgets.QGridLayout()
        grid.setSpacing(6)
        for idx, (name, hex_val) in enumerate(theme.BACKDROP_PRESETS):
            btn = QtWidgets.QPushButton()
            btn.setFixedSize(28, 22)
            btn.setToolTip(name)
            is_active = hex_val.upper() == self._current_hex
            border_css = "2px solid #FFFFFF" if is_active else "1px solid #2A2A2A"
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {hex_val}; border: {border_css}; border-radius: 4px; }}"
                f"QPushButton:hover {{ border: 2px solid #EAEAEA; }}"
            )
            btn.clicked.connect(lambda _=False, hx=hex_val: self._pick(hx))
            grid.addWidget(btn, idx // 4, idx % 4)
        layout.addLayout(grid)

        custom_btn = QtWidgets.QPushButton("Custom Color...")
        custom_btn.clicked.connect(self._pick_custom)
        layout.addWidget(custom_btn)

    def _pick(self, hex_val: str) -> None:
        cb = self._on_color_chosen
        self.close()
        cb(hex_val)

    def _pick_custom(self) -> None:
        init = QtGui.QColor(self._current_hex)
        cb = self._on_color_chosen
        self.close()
        dlg = QtWidgets.QColorDialog(init)
        dlg.setWindowTitle("Backdrop Color")
        if exec_dialog(dlg):
            chosen = dlg.currentColor()
            if chosen.isValid():
                cb(chosen.name())


class BackdropItem(QtWidgets.QGraphicsItem):
    """Translucent resizable frame for grouping related shader nodes."""

    HANDLE_SIZE = 14.0
    HEADER_H = 28.0

    def __init__(
        self,
        title: str = "Group",
        color_hex: str = "#3B6EA5",
        width: float = 420.0,
        height: float = 280.0,
        uid: str = "",
        members: list[str] | None = None,
        owner_seed: str = "",
    ) -> None:
        super().__init__()
        self.uid = uid or uuid.uuid4().hex[:10]
        self.title = title
        self.color_hex = color_hex
        self.members: list[str] = list(members) if members else []
        self.owner_seed: str = owner_seed
        self._width = max(180.0, width)
        self._height = max(120.0, height)
        self._resizing = False
        self._color_btn_hovered = False
        self._drag_children: list[tuple[NodeItem, QtCore.QPointF]] = []
        self._drag_start_pos = QtCore.QPointF()
        self._lod_cache_tier: int = 0
        self._lod_hdr_path = QtGui.QPainterPath()
        self._lod_bd_font = QtGui.QFont()
        self._lod_elided_bd = ""
        self._lod_bd_rect = QtCore.QRectF()

        self.setFlags(
            QtWidgets.QGraphicsItem.ItemIsMovable
            | QtWidgets.QGraphicsItem.ItemIsSelectable
            | QtWidgets.QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self.setZValue(-10.0)
        self.setToolTip("Double-click title to rename · Click swatch to change color")
        self._rebuild_paint_cache()

    def _color_btn_rect(self) -> QtCore.QRectF:
        return QtCore.QRectF(self._width - 28.0, 6.0, 18.0, 16.0)

    def refresh_members(self) -> list[str]:
        if self.scene() is not None:
            contained = [n.node_name for n in self.contained_nodes()]
            if contained:
                self.members = contained
        return self.members

    def _notify_scene_changed(self) -> None:
        scene = self.scene()
        if scene is not None and hasattr(scene, "sync_backdrop_state"):
            scene.sync_backdrop_state(self)

    def set_color(self, color_hex: str) -> None:
        if not color_hex:
            return
        self.color_hex = color_hex
        self._rebuild_paint_cache()
        self.update()
        self._notify_scene_changed()

    def rename_dialog(self) -> None:
        text, ok = QtWidgets.QInputDialog.getText(
            None,
            "Rename Backdrop",
            "Backdrop title:",
            QtWidgets.QLineEdit.Normal,
            self.title,
        )
        if ok and text.strip():
            self.title = text.strip()
            self._rebuild_paint_cache()
            self.update()
            self._notify_scene_changed()

    def fit_to_nodes(
        self,
        nodes: list[NodeItem],
        padding: tuple[float, float, float, float] = (28.0, 46.0, 28.0, 26.0),
        notify: bool = True,
    ) -> None:
        if not nodes:
            return
        first = nodes[0]
        rect = QtCore.QRectF(first.pos().x(), first.pos().y(), NODE_WIDTH, first.total_height())
        for n in nodes[1:]:
            n_rect = QtCore.QRectF(n.pos().x(), n.pos().y(), NODE_WIDTH, n.total_height())
            rect = rect.united(n_rect)
        pad_l, pad_t, pad_r, pad_b = padding
        rect.adjust(-pad_l, -pad_t, pad_r, pad_b)
        self.prepareGeometryChange()
        self._width = max(180.0, rect.width())
        self._height = max(120.0, rect.height())
        self.setPos(rect.topLeft())
        self.members = [n.node_name for n in nodes]
        self._rebuild_paint_cache()
        self.update()
        if notify:
            self._notify_scene_changed()

    def contained_nodes(self) -> list[NodeItem]:
        scene = self.scene()
        if scene is None:
            return []
        box = self.sceneBoundingRect()
        found: list[NodeItem] = []
        for item in scene.items(box):
            if isinstance(item, NodeItem):
                center = QtCore.QPointF(
                    item.pos().x() + NODE_WIDTH * 0.5,
                    item.pos().y() + item.total_height() * 0.5,
                )
                if box.contains(center):
                    found.append(item)
        return found

    def _rebuild_paint_cache(self) -> None:
        res = _get_paint_res()
        base = QtGui.QColor(self.color_hex)
        fill = QtGui.QColor(base)
        fill.setAlpha(68)
        header_fill = QtGui.QColor(base)
        header_fill.setAlpha(190)
        self._rect = QtCore.QRectF(0.0, 0.0, self._width, self._height)
        self._bounding_rect = QtCore.QRectF(-2.0, -2.0, self._width + 4.0, self._height + 4.0)
        self._header_rect = QtCore.QRectF(0.0, 0.0, self._width, self.HEADER_H)
        self._header_path = _build_top_rounded_path(self._width, self.HEADER_H, 8.0, round_bottom=False)
        self._title_rect = QtCore.QRectF(10.0, 0.0, max(40.0, self._width - 44.0), self.HEADER_H)
        self._elided_title = res["title_fm"].elidedText(
            self.title, QtCore.Qt.ElideRight, int(self._title_rect.width())
        )
        self._fill_brush = QtGui.QBrush(fill)
        self._header_brush = QtGui.QBrush(header_fill)
        self._swatch_brush = QtGui.QBrush(base.lighter(125))
        self._swatch_pen_default = QtGui.QPen(QtGui.QColor("#EAEAEA"), 1.2)
        self._swatch_pen_hover = QtGui.QPen(QtGui.QColor("#FFFFFF"), 1.8)
        self._border_pen_default = QtGui.QPen(base.lighter(145), 1.4)
        self._border_pen_selected = QtGui.QPen(QtGui.QColor(theme.CARD_BORDER_SELECTED), 2.0)
        br = self._rect.bottomRight()
        self._handle_l1 = (br - QtCore.QPointF(11, 4), br - QtCore.QPointF(4, 11))
        self._handle_l2 = (br - QtCore.QPointF(6, 4), br - QtCore.QPointF(4, 6))
        self._lod_cache_tier = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "title": self.title,
            "color": self.color_hex,
            "x": round(self.pos().x(), 1),
            "y": round(self.pos().y(), 1),
            "w": round(self._width, 1),
            "h": round(self._height, 1),
            "members": list(self.members),
            "owner_seed": self.owner_seed,
        }

    def boundingRect(self) -> QtCore.QRectF:
        return self._bounding_rect

    def _resize_handle_rect(self) -> QtCore.QRectF:
        return QtCore.QRectF(
            self._width - self.HANDLE_SIZE - 4.0,
            self._height - self.HANDLE_SIZE - 4.0,
            self.HANDLE_SIZE + 4.0,
            self.HANDLE_SIZE + 4.0,
        )

    def paint(self, painter: QtGui.QPainter, option, widget=None) -> None:
        res = _get_paint_res()

        painter.setBrush(self._fill_brush)
        painter.setPen(self._border_pen_selected if self.isSelected() else self._border_pen_default)
        painter.drawRoundedRect(self._rect, 8.0, 8.0)

        lod = (
            option.levelOfDetailFromTransform(painter.worldTransform())
            if hasattr(option, "levelOfDetailFromTransform")
            else painter.worldTransform().m11()
        )
        tier, ref_lod = _lod_tier(float(lod))
        if tier > 0:
            if self._lod_cache_tier != tier:
                hdr_h = min(self._height, max(self.HEADER_H, 30.0 / ref_lod))
                self._lod_hdr_path = _build_top_rounded_path(
                    self._width, hdr_h, 8.0, round_bottom=(hdr_h >= self._height - 1.0)
                )
                bd_px = min(40, max(12, int(round(13.5 / ref_lod))))
                bd_font, bd_fm = _get_lod_font(bd_px, bold=True)
                bd_avail = max(40.0, self._width - 20.0 / ref_lod)
                self._lod_bd_font = bd_font
                self._lod_bd_rect = QtCore.QRectF(10.0, 0.0, bd_avail, hdr_h)
                self._lod_elided_bd = bd_fm.elidedText(self.title, QtCore.Qt.ElideRight, int(bd_avail))
                self._lod_cache_tier = tier
            painter.fillPath(self._lod_hdr_path, self._header_brush)
            painter.setPen(res["text_primary_pen"])
            painter.setFont(self._lod_bd_font)
            painter.drawText(self._lod_bd_rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, self._lod_elided_bd)
        else:
            painter.fillPath(self._header_path, self._header_brush)

            painter.setPen(res["text_primary_pen"])
            painter.setFont(res["backdrop_font"])
            painter.drawText(
                self._title_rect,
                QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                self._elided_title,
            )

            # Header color swatch button
            painter.setPen(self._swatch_pen_hover if self._color_btn_hovered else self._swatch_pen_default)
            painter.setBrush(self._swatch_brush)
            painter.drawRoundedRect(self._color_btn_rect(), 3.5, 3.5)

        painter.setPen(res["backdrop_handle_pen"])
        painter.drawLine(self._handle_l1[0], self._handle_l1[1])
        painter.drawLine(self._handle_l2[0], self._handle_l2[1])

    def hoverMoveEvent(self, event) -> None:
        pos = event.pos()
        over_swatch = self._color_btn_rect().adjusted(-2.0, -2.0, 2.0, 2.0).contains(pos)
        if over_swatch != self._color_btn_hovered:
            self._color_btn_hovered = over_swatch
            self.update()

        if over_swatch:
            self.setCursor(QtCore.Qt.PointingHandCursor)
            self.setToolTip("Click to change backdrop color")
        elif self._resize_handle_rect().contains(pos):
            self.setCursor(QtCore.Qt.SizeFDiagCursor)
            self.setToolTip("Drag to resize backdrop")
        else:
            self.setCursor(QtCore.Qt.ArrowCursor)
            self.setToolTip("Double-click title to rename · Click swatch to change color")
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        if self._color_btn_hovered:
            self._color_btn_hovered = False
            self.update()
        self.setCursor(QtCore.Qt.ArrowCursor)
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == QtCore.Qt.LeftButton and self._color_btn_rect().adjusted(-2.0, -2.0, 2.0, 2.0).contains(event.pos()):
            scene = self.scene()
            parent_w = scene.views()[0] if (scene is not None and scene.views()) else None
            popup = BackdropColorPopup(self.color_hex, self.set_color, parent=parent_w)
            popup.move(event.screenPos())
            popup.show()
            event.accept()
            return
        if event.button() == QtCore.Qt.LeftButton and self._resize_handle_rect().contains(event.pos()):
            self._resizing = True
            event.accept()
            return
        if event.button() == QtCore.Qt.LeftButton:
            self._drag_start_pos = self.pos()
            self._drag_children = []
            box = self.sceneBoundingRect()
            if self.scene() is not None:
                for item in self.scene().items(box):
                    if isinstance(item, NodeItem) and box.contains(item.sceneBoundingRect().center()):
                        self._drag_children.append((item, item.pos()))
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._resizing:
            self.prepareGeometryChange()
            self._width = max(180.0, event.pos().x())
            self._height = max(120.0, event.pos().y())
            self._rebuild_paint_cache()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)
        delta = self.pos() - self._drag_start_pos
        for node_item, orig_pos in self._drag_children:
            if not node_item.isSelected():
                node_item.setPos(orig_pos + delta)

    def mouseReleaseEvent(self, event) -> None:
        was_resizing = self._resizing
        moved = self.pos() != self._drag_start_pos
        self._resizing = False
        self._drag_children.clear()
        super().mouseReleaseEvent(event)
        if was_resizing or moved:
            self.members = [n.node_name for n in self.contained_nodes()]
            self._notify_scene_changed()

    def mouseDoubleClickEvent(self, event) -> None:
        if (
            event.button() == QtCore.Qt.LeftButton
            and event.pos().y() <= self.HEADER_H
            and not self._color_btn_rect().adjusted(-2.0, -2.0, 2.0, 2.0).contains(event.pos())
        ):
            self.rename_dialog()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
