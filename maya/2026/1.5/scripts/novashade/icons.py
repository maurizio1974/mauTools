"""High-DPI procedural vector icons for StormShade toolbar actions."""

from __future__ import annotations

from .qt_compat import QtCore, QtGui

_ICON_CACHE: dict[tuple[str, int], QtGui.QIcon] = {}


def _draw_icon(p: QtGui.QPainter, name: str, color: QtGui.QColor) -> None:
    pen = QtGui.QPen(color, 1.45, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
    thin_pen = QtGui.QPen(color, 1.25, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
    fill_soft = QtGui.QColor(color)
    fill_soft.setAlpha(60)
    fill_mid = QtGui.QColor(color)
    fill_mid.setAlpha(135)

    p.setPen(pen)
    p.setBrush(QtCore.Qt.NoBrush)

    if name == "material_add":
        # Shaded sphere + crisp specular arc + '+' badge
        p.setBrush(fill_soft)
        p.drawEllipse(QtCore.QRectF(2.2, 2.2, 11.6, 11.6))
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(thin_pen)
        p.drawArc(QtCore.QRectF(4.2, 4.2, 5.4, 5.4), 100 * 16, 75 * 16)
        p.setPen(pen)
        p.drawLine(QtCore.QPointF(14.0, 11.2), QtCore.QPointF(14.0, 16.0))
        p.drawLine(QtCore.QPointF(11.6, 13.6), QtCore.QPointF(16.4, 13.6))

    elif name == "graph_sel":
        p.setBrush(fill_soft)
        p.drawRoundedRect(QtCore.QRectF(2.0, 3.2, 5.2, 5.2), 1.4, 1.4)
        p.drawRoundedRect(QtCore.QRectF(10.8, 9.6, 5.2, 5.2), 1.4, 1.4)
        p.setBrush(QtCore.Qt.NoBrush)
        path = QtGui.QPainterPath(QtCore.QPointF(7.2, 5.8))
        path.cubicTo(QtCore.QPointF(10.2, 5.8), QtCore.QPointF(7.8, 12.2), QtCore.QPointF(10.5, 12.2))
        p.drawPath(path)

    elif name == "graph_inout":
        p.setBrush(fill_soft)
        p.drawRoundedRect(QtCore.QRectF(1.4, 6.8, 3.8, 4.4), 1.1, 1.1)
        p.setBrush(fill_mid)
        p.drawRoundedRect(QtCore.QRectF(7.1, 5.8, 3.8, 6.4), 1.1, 1.1)
        p.setBrush(fill_soft)
        p.drawRoundedRect(QtCore.QRectF(12.8, 2.8, 3.8, 4.2), 1.1, 1.1)
        p.drawRoundedRect(QtCore.QRectF(12.8, 10.8, 3.8, 4.2), 1.1, 1.1)
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(thin_pen)
        p.drawLine(QtCore.QPointF(5.2, 9.0), QtCore.QPointF(7.1, 9.0))
        p.drawLine(QtCore.QPointF(10.9, 9.0), QtCore.QPointF(11.8, 9.0))
        p.drawLine(QtCore.QPointF(11.8, 4.9), QtCore.QPointF(11.8, 12.9))
        p.drawLine(QtCore.QPointF(11.8, 4.9), QtCore.QPointF(12.8, 4.9))
        p.drawLine(QtCore.QPointF(11.8, 12.9), QtCore.QPointF(12.8, 12.9))

    elif name == "add_sel":
        p.setBrush(fill_soft)
        p.drawRoundedRect(QtCore.QRectF(2.4, 5.2, 9.2, 9.2), 1.8, 1.8)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawLine(QtCore.QPointF(13.8, 2.5), QtCore.QPointF(13.8, 7.5))
        p.drawLine(QtCore.QPointF(11.3, 5.0), QtCore.QPointF(16.3, 5.0))

    elif name == "remove_sel":
        p.setBrush(fill_soft)
        p.drawRoundedRect(QtCore.QRectF(2.4, 5.2, 9.2, 9.2), 1.8, 1.8)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawLine(QtCore.QPointF(11.3, 5.0), QtCore.QPointF(16.3, 5.0))

    elif name == "tab_search":
        p.setBrush(fill_soft)
        p.drawEllipse(QtCore.QRectF(2.5, 2.5, 9.2, 9.2))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawLine(QtCore.QPointF(10.5, 10.5), QtCore.QPointF(15.4, 15.4))

    elif name == "layout":
        p.setBrush(fill_soft)
        p.drawRoundedRect(QtCore.QRectF(2.0, 6.6, 4.6, 4.8), 1.2, 1.2)
        p.drawRoundedRect(QtCore.QRectF(11.4, 2.4, 4.6, 4.6), 1.2, 1.2)
        p.drawRoundedRect(QtCore.QRectF(11.4, 11.0, 4.6, 4.6), 1.2, 1.2)
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(thin_pen)
        p.drawLine(QtCore.QPointF(6.6, 9.0), QtCore.QPointF(9.0, 9.0))
        p.drawLine(QtCore.QPointF(9.0, 4.7), QtCore.QPointF(9.0, 13.3))
        p.drawLine(QtCore.QPointF(9.0, 4.7), QtCore.QPointF(11.4, 4.7))
        p.drawLine(QtCore.QPointF(9.0, 13.3), QtCore.QPointF(11.4, 13.3))

    elif name == "frame":
        # 4 viewfinder corner brackets + centered focus square
        p.drawPolyline([QtCore.QPointF(2.6, 6.0), QtCore.QPointF(2.6, 2.6), QtCore.QPointF(6.0, 2.6)])
        p.drawPolyline([QtCore.QPointF(12.0, 2.6), QtCore.QPointF(15.4, 2.6), QtCore.QPointF(15.4, 6.0)])
        p.drawPolyline([QtCore.QPointF(2.6, 12.0), QtCore.QPointF(2.6, 15.4), QtCore.QPointF(6.0, 15.4)])
        p.drawPolyline([QtCore.QPointF(12.0, 15.4), QtCore.QPointF(15.4, 15.4), QtCore.QPointF(15.4, 12.0)])
        p.setBrush(fill_soft)
        p.setPen(thin_pen)
        p.drawRoundedRect(QtCore.QRectF(6.5, 6.5, 5.0, 5.0), 1.0, 1.0)

    elif name == "backdrop":
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRoundedRect(QtCore.QRectF(2.5, 2.8, 13.0, 12.4), 2.0, 2.0)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(fill_mid)
        p.drawRoundedRect(QtCore.QRectF(3.2, 3.5, 11.6, 3.2), 1.2, 1.2)
        p.setPen(thin_pen)
        p.setBrush(fill_soft)
        p.drawRoundedRect(QtCore.QRectF(5.0, 9.0, 3.6, 3.6), 0.9, 0.9)
        p.drawRoundedRect(QtCore.QRectF(9.8, 9.0, 3.6, 3.6), 0.9, 0.9)

    elif name == "clear":
        p.drawLine(QtCore.QPointF(3.2, 4.8), QtCore.QPointF(14.8, 4.8))
        p.drawLine(QtCore.QPointF(6.8, 2.8), QtCore.QPointF(11.2, 2.8))
        p.drawLine(QtCore.QPointF(6.8, 2.8), QtCore.QPointF(6.2, 4.8))
        p.drawLine(QtCore.QPointF(11.2, 2.8), QtCore.QPointF(11.8, 4.8))
        p.drawRoundedRect(QtCore.QRectF(4.4, 4.8, 9.2, 10.6), 1.5, 1.5)
        p.setPen(thin_pen)
        p.drawLine(QtCore.QPointF(7.4, 7.6), QtCore.QPointF(7.4, 12.8))
        p.drawLine(QtCore.QPointF(10.6, 7.6), QtCore.QPointF(10.6, 12.8))

    elif name in ("mode_1", "mode_2", "mode_3"):
        bar_pen = QtGui.QPen(color, 1.85, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap)
        p.setPen(bar_pen)
        ys = (9.0,) if name == "mode_1" else ((6.2, 11.8) if name == "mode_2" else (4.5, 9.0, 13.5))
        for y in ys:
            p.drawLine(QtCore.QPointF(3.2, y), QtCore.QPointF(14.8, y))

    elif name == "solo":
        eye = QtGui.QPainterPath(QtCore.QPointF(2.0, 9.0))
        eye.quadTo(QtCore.QPointF(9.0, 3.0), QtCore.QPointF(16.0, 9.0))
        eye.quadTo(QtCore.QPointF(9.0, 15.0), QtCore.QPointF(2.0, 9.0))
        p.setBrush(fill_soft)
        p.drawPath(eye)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(QtCore.QPointF(9.0, 9.0), 2.3, 2.3)

    elif name == "lanes":
        p.drawPolyline(
            [
                QtCore.QPointF(3.6, 13.2),
                QtCore.QPointF(7.8, 13.2),
                QtCore.QPointF(7.8, 4.8),
                QtCore.QPointF(14.4, 4.8),
            ]
        )
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(QtCore.QPointF(3.4, 13.2), 1.8, 1.8)
        p.drawEllipse(QtCore.QPointF(14.6, 4.8), 1.8, 1.8)

    elif name == "place2d":
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(fill_mid)
        p.drawRect(QtCore.QRectF(3.0, 3.0, 6.0, 6.0))
        p.drawRect(QtCore.QRectF(9.0, 9.0, 6.0, 6.0))
        p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRoundedRect(QtCore.QRectF(2.8, 2.8, 12.4, 12.4), 1.8, 1.8)
        p.setPen(thin_pen)
        p.drawLine(QtCore.QPointF(9.0, 2.8), QtCore.QPointF(9.0, 15.2))
        p.drawLine(QtCore.QPointF(2.8, 9.0), QtCore.QPointF(15.2, 9.0))

    elif name == "panel_left":
        p.drawRoundedRect(QtCore.QRectF(2.4, 3.2, 13.2, 11.6), 1.8, 1.8)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(fill_mid)
        p.drawRect(QtCore.QRectF(3.2, 4.0, 4.4, 10.0))
        p.setPen(thin_pen)
        p.drawLine(QtCore.QPointF(7.6, 3.4), QtCore.QPointF(7.6, 14.6))

    elif name == "panel_right":
        p.drawRoundedRect(QtCore.QRectF(2.4, 3.2, 13.2, 11.6), 1.8, 1.8)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(fill_mid)
        p.drawRect(QtCore.QRectF(10.4, 4.0, 4.4, 10.0))
        p.setPen(thin_pen)
        p.drawLine(QtCore.QPointF(10.4, 3.4), QtCore.QPointF(10.4, 14.6))


def _render_pixmap(name: str, size: int, color: QtGui.QColor) -> QtGui.QPixmap:
    dpr = 2.0
    px_size = int(round(size * dpr))
    pix = QtGui.QPixmap(px_size, px_size)
    pix.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pix)
    p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.TextAntialiasing)
    scale = (size * dpr) / 18.0
    p.scale(scale, scale)
    _draw_icon(p, name, color)
    p.end()
    pix.setDevicePixelRatio(dpr)
    return pix


def get_icon(name: str, size: int = 18) -> QtGui.QIcon:
    """Return a cached 2x high-DPI vector QIcon for the StormShade toolbar."""
    key = (name, int(size))
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    normal_col = QtGui.QColor("#FFFFFF") if name == "material_add" else QtGui.QColor("#D8D8D8")
    active_col = QtGui.QColor("#FFFFFF")

    icon = QtGui.QIcon()
    normal_pix = _render_pixmap(name, size, normal_col)
    active_pix = _render_pixmap(name, size, active_col)
    icon.addPixmap(normal_pix, QtGui.QIcon.Normal, QtGui.QIcon.Off)
    icon.addPixmap(active_pix, QtGui.QIcon.Normal, QtGui.QIcon.On)
    icon.addPixmap(active_pix, QtGui.QIcon.Active, QtGui.QIcon.Off)
    icon.addPixmap(active_pix, QtGui.QIcon.Active, QtGui.QIcon.On)

    _ICON_CACHE[key] = icon
    return icon
