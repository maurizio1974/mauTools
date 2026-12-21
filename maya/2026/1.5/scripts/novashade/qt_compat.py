"""Qt compatibility layer supporting PySide6 (Maya 2025+) and PySide2 (Maya 2022-2024)."""

from __future__ import annotations

from typing import Any

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtGui import QAction, QShortcut
    import shiboken6 as shiboken

    PYSIDE_VERSION = 6
except ImportError:
    from PySide2 import QtCore, QtGui, QtWidgets  # type: ignore
    from PySide2.QtWidgets import QAction, QShortcut  # type: ignore
    import shiboken2 as shiboken  # type: ignore

    PYSIDE_VERSION = 2


def event_pos(event) -> QtCore.QPoint:
    """Return integer QPoint from a QMouseEvent or QWheelEvent across PySide versions."""
    if hasattr(event, "position"):
        return event.position().toPoint()
    return event.pos()


def event_posf(event) -> QtCore.QPointF:
    """Return QPointF from a QMouseEvent or QWheelEvent across PySide versions."""
    if hasattr(event, "position"):
        return event.position()
    return QtCore.QPointF(event.pos())


STORMVN_NODE_MIME = "application/x-stormvn-node"


def exec_dialog(dialog) -> int:
    """Execute a QDialog or QMenu across PySide6 (.exec) and PySide2 (.exec_)."""
    if hasattr(dialog, "exec"):
        return dialog.exec()
    return dialog.exec_()


def exec_drag(drag: QtGui.QDrag, action) -> Any:
    """Execute a QDrag across PySide6 (.exec) and PySide2 (.exec_)."""
    if hasattr(drag, "exec"):
        return drag.exec(action)
    return drag.exec_(action)


def make_node_drag_pixmap(node_name: str, subtitle: str = "", accent_hex: str = "#66C2FF") -> QtGui.QPixmap:
    """Build a crisp compact node badge pixmap shown while MMB-dragging a node."""
    w, h = 200, 28
    pix = QtGui.QPixmap(w, h)
    pix.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pix)
    p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.TextAntialiasing)
    rect = QtCore.QRectF(1.0, 1.0, w - 2.0, h - 2.0)
    p.setPen(QtGui.QPen(QtGui.QColor("#66C2FF"), 1.2))
    p.setBrush(QtGui.QColor(56, 56, 56, 235))
    p.drawRoundedRect(rect, 5.0, 5.0)
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(QtGui.QColor(accent_hex))
    p.drawRoundedRect(QtCore.QRectF(1.5, 1.5, 5.0, h - 3.0), 2.5, 2.5)
    p.setPen(QtGui.QColor("#F7F7F7"))
    f = QtGui.QFont("Segoe UI", 8)
    f.setBold(True)
    p.setFont(f)
    label = f"{node_name}  ({subtitle})" if subtitle else node_name
    elided = QtGui.QFontMetrics(f).elidedText(label, QtCore.Qt.ElideRight, w - 18)
    p.drawText(QtCore.QRectF(11.0, 0.0, w - 16.0, h), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, elided)
    p.end()
    return pix


class _MmbDragGuardFilter(QtCore.QObject):
    """Application-level failsafe filter cancelling or finishing stuck node drags."""

    def eventFilter(self, obj: QtCore.QObject, event: QtCore.QEvent) -> bool:  # type: ignore[override]
        if not NodeMmbDragSession.is_active():
            return False
        etype = event.type()
        trig = NodeMmbDragSession._trigger_button
        if etype == QtCore.QEvent.ApplicationDeactivate:
            NodeMmbDragSession.cancel()
        elif etype == QtCore.QEvent.KeyPress:
            if getattr(event, "key", lambda: None)() == QtCore.Qt.Key_Escape:
                NodeMmbDragSession.cancel()
                return True
        elif etype == QtCore.QEvent.MouseButtonRelease:
            if getattr(event, "button", lambda: None)() == trig:
                NodeMmbDragSession.finish(QtGui.QCursor.pos())
        elif etype == QtCore.QEvent.MouseMove:
            btns = getattr(event, "buttons", None)
            if callable(btns) and not (btns() & trig):
                NodeMmbDragSession.finish(QtGui.QCursor.pos())
        return False


class NodeMmbDragSession:
    """Pure-Qt in-app node drag controller (bypasses Windows OLE QDrag limits in Maya)."""

    _active: bool = False
    _src_node: str = ""
    _trigger_button: Any = QtCore.Qt.MiddleButton
    _allow_canvas_drop: bool = False
    _badge: QtWidgets.QLabel | None = None
    _host_win: QtWidgets.QWidget | None = None
    _hovered_target: Any = None
    _cursor_overridden: bool = False
    _expand_timer: QtCore.QTimer | None = None
    _pending_expand_header: Any = None
    _event_filter: _MmbDragGuardFilter | None = None

    @classmethod
    def is_active(cls) -> bool:
        return cls._active

    @classmethod
    def _position_badge(cls, global_pos: QtCore.QPoint) -> None:
        badge = cls._badge
        host_win = cls._host_win
        if badge is None or host_win is None:
            return
        if not shiboken.isValid(badge) or not shiboken.isValid(host_win) or not host_win.isVisible():
            badge.hide() if shiboken.isValid(badge) else None
            return
        local_pt = host_win.mapFromGlobal(global_pos) + QtCore.QPoint(14, 10)
        max_x = max(0, host_win.width() - badge.width() - 4)
        max_y = max(0, host_win.height() - badge.height() - 4)
        clamped = QtCore.QPoint(
            max(0, min(max_x, local_pt.x())),
            max(0, min(max_y, local_pt.y())),
        )
        badge.move(clamped)
        badge.raise_()

    @classmethod
    def _stop_expand_timer(cls) -> None:
        if cls._expand_timer is not None:
            try:
                cls._expand_timer.stop()
                cls._expand_timer.deleteLater()
            except Exception:
                pass
            cls._expand_timer = None
        cls._pending_expand_header = None

    @classmethod
    def _schedule_section_expand(cls, section_header: Any) -> None:
        if section_header is None or (hasattr(section_header, "isChecked") and section_header.isChecked()):
            cls._stop_expand_timer()
            return
        if section_header is cls._pending_expand_header:
            return
        cls._stop_expand_timer()
        cls._pending_expand_header = section_header
        timer = QtCore.QTimer()
        timer.setSingleShot(True)
        timer.setInterval(450)

        def _on_dwell(hdr=section_header) -> None:
            cls._expand_timer = None
            if not cls._active or cls._pending_expand_header is not hdr:
                return
            cls._pending_expand_header = None
            if shiboken.isValid(hdr):
                try:
                    hdr.handle_mmb_section_hover()
                except Exception:
                    pass

        timer.timeout.connect(_on_dwell)
        cls._expand_timer = timer
        timer.start()

    @classmethod
    def begin(
        cls,
        src_node: str,
        subtitle: str,
        accent_hex: str,
        global_pos: QtCore.QPoint,
        host_widget: QtWidgets.QWidget | None = None,
        trigger_button: Any = None,
        allow_canvas_drop: bool = False,
    ) -> None:
        cls.cancel()
        if not src_node:
            return
        cls._active = True
        cls._src_node = src_node
        cls._trigger_button = trigger_button if trigger_button is not None else QtCore.Qt.MiddleButton
        cls._allow_canvas_drop = bool(allow_canvas_drop)

        host_win = host_widget.window() if host_widget is not None else QtWidgets.QApplication.activeWindow()
        cls._host_win = host_win
        if host_win is not None and shiboken.isValid(host_win):
            badge = QtWidgets.QLabel(host_win)
            badge.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
            badge.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
            pix = make_node_drag_pixmap(src_node, subtitle, accent_hex)
            badge.setPixmap(pix)
            badge.resize(pix.size())
            cls._badge = badge
            cls._position_badge(global_pos)
            badge.raise_()
            badge.show()

        app = QtWidgets.QApplication.instance()
        if app is not None:
            flt = _MmbDragGuardFilter()
            app.installEventFilter(flt)
            cls._event_filter = flt

        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.ClosedHandCursor)
        cls._cursor_overridden = True
        cls.update(global_pos)

    @classmethod
    def _find_drop_target(cls, global_pos: QtCore.QPoint) -> tuple[Any, Any, Any, Any, Any]:
        w = QtWidgets.QApplication.widgetAt(global_pos)
        attr_row = None
        section_header = None
        inspect_header = None
        canvas_target = None
        list_group_target = None
        scroll_area = None

        cur = w
        while cur is not None:
            if attr_row is None and hasattr(cur, "handle_mmb_node_drop"):
                attr_row = cur
            if section_header is None and hasattr(cur, "handle_mmb_section_hover"):
                section_header = cur
            if inspect_header is None and hasattr(cur, "handle_mmb_inspect_drop"):
                inspect_header = cur
            if list_group_target is None and hasattr(cur, "handle_mmb_list_drop"):
                list_group_target = cur
            if canvas_target is None and hasattr(cur, "handle_mmb_canvas_drop"):
                canvas_target = cur
            if scroll_area is None and isinstance(cur, QtWidgets.QAbstractScrollArea):
                scroll_area = cur
            cur = cur.parentWidget()

        if scroll_area is not None:
            vp = scroll_area.viewport()
            local_pt = vp.mapFromGlobal(global_pos)
            vbar = scroll_area.verticalScrollBar()
            if local_pt.y() < 24:
                vbar.setValue(vbar.value() - 18)
            elif local_pt.y() > vp.height() - 24:
                vbar.setValue(vbar.value() + 18)

        return attr_row, section_header, inspect_header, canvas_target, list_group_target

    @classmethod
    def update(cls, global_pos: QtCore.QPoint) -> None:
        if not cls._active:
            return

        cls._position_badge(global_pos)

        attr_row, section_header, inspect_header, canvas_target, list_group_target = cls._find_drop_target(global_pos)
        cls._schedule_section_expand(section_header)

        target = None
        is_canvas = False
        is_list_group = False
        if attr_row is not None and attr_row.can_accept_mmb_node(cls._src_node):
            target = attr_row
        elif inspect_header is not None:
            target = inspect_header
        elif list_group_target is not None and list_group_target.can_accept_mmb_group_drop(cls._src_node, global_pos):
            target = list_group_target
            is_list_group = True
        elif cls._allow_canvas_drop and canvas_target is not None:
            target = canvas_target
            is_canvas = True

        if target is not cls._hovered_target:
            if cls._hovered_target is not None and shiboken.isValid(cls._hovered_target):
                try:
                    cls._hovered_target.set_drop_hover(False)
                except Exception:
                    pass
            cls._hovered_target = target
            if target is not None and shiboken.isValid(target):
                try:
                    target.set_drop_hover(True)
                except Exception:
                    pass

        if is_list_group and list_group_target is not None:
            try:
                list_group_target.update_mmb_group_hover(global_pos)
            except Exception:
                pass

        if cls._cursor_overridden:
            if target is None:
                want = QtCore.Qt.ClosedHandCursor
            elif is_canvas or is_list_group:
                want = QtCore.Qt.DragCopyCursor
            else:
                want = QtCore.Qt.DragLinkCursor
            cur_override = QtWidgets.QApplication.overrideCursor()
            if cur_override is None or cur_override.shape() != want:
                QtWidgets.QApplication.changeOverrideCursor(want)

    @classmethod
    def finish(cls, global_pos: QtCore.QPoint) -> bool:
        if not cls._active:
            return False
        src_node = cls._src_node
        allow_canvas = cls._allow_canvas_drop
        mods = QtWidgets.QApplication.keyboardModifiers()
        attr_row, _, inspect_header, canvas_target, list_group_target = cls._find_drop_target(global_pos)
        valid_row = attr_row if (attr_row is not None and attr_row.can_accept_mmb_node(src_node)) else None
        valid_list = (
            list_group_target
            if (list_group_target is not None and list_group_target.can_accept_mmb_group_drop(src_node, global_pos))
            else None
        )
        cls.cancel()

        if valid_row is not None:
            gpos = QtCore.QPoint(global_pos)
            QtCore.QTimer.singleShot(
                0,
                lambda r=valid_row, s=src_node, gp=gpos: r.handle_mmb_node_drop(s, gp) if shiboken.isValid(r) else None,
            )
            return True
        if inspect_header is not None:
            QtCore.QTimer.singleShot(
                0,
                lambda h=inspect_header, s=src_node: h.handle_mmb_inspect_drop(s) if shiboken.isValid(h) else None,
            )
            return True
        if valid_list is not None:
            gpos = QtCore.QPoint(global_pos)
            QtCore.QTimer.singleShot(
                0,
                lambda lst=valid_list, s=src_node, gp=gpos: (
                    lst.handle_mmb_list_drop(s, gp) if shiboken.isValid(lst) else None
                ),
            )
            return True
        if allow_canvas and canvas_target is not None:
            gpos = QtCore.QPoint(global_pos)
            QtCore.QTimer.singleShot(
                0,
                lambda c=canvas_target, s=src_node, gp=gpos, m=mods: (
                    c.handle_mmb_canvas_drop(s, gp, m) if shiboken.isValid(c) else None
                ),
            )
            return True
        return False

    @classmethod
    def cancel(cls) -> None:
        cls._stop_expand_timer()
        if cls._event_filter is not None:
            app = QtWidgets.QApplication.instance()
            if app is not None:
                try:
                    app.removeEventFilter(cls._event_filter)
                except Exception:
                    pass
            try:
                cls._event_filter.deleteLater()
            except Exception:
                pass
            cls._event_filter = None
        if cls._hovered_target is not None:
            if shiboken.isValid(cls._hovered_target):
                try:
                    cls._hovered_target.set_drop_hover(False)
                except Exception:
                    pass
            cls._hovered_target = None
        if cls._badge is not None:
            if shiboken.isValid(cls._badge):
                try:
                    cls._badge.hide()
                    cls._badge.deleteLater()
                except Exception:
                    pass
            cls._badge = None
        if cls._cursor_overridden:
            try:
                QtWidgets.QApplication.restoreOverrideCursor()
            except Exception:
                pass
            cls._cursor_overridden = False
        cls._host_win = None
        cls._src_node = ""
        cls._trigger_button = QtCore.Qt.MiddleButton
        cls._allow_canvas_drop = False
        cls._active = False


def get_maya_main_window() -> QtWidgets.QWidget | None:
    """Return Maya's main QWidget window when running inside Maya, else None."""
    try:
        from maya import OpenMayaUI as omui

        ptr = omui.MQtUtil.mainWindow()
        if ptr is not None:
            return shiboken.wrapInstance(int(ptr), QtWidgets.QWidget)
    except Exception:
        pass
    return None
