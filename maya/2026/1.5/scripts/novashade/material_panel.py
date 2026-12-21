"""Ultra-lightweight Material Browser sidebar for NovaShade."""

from __future__ import annotations

from typing import Any
import uuid

from .qt_compat import (
    NodeMmbDragSession,
    QAction,
    QtCore,
    QtGui,
    QtWidgets,
    event_pos,
    exec_dialog,
)
from . import maya_bridge, theme
from .node_catalog import NodeCatalog


_GROUP_ROLE = QtCore.Qt.UserRole + 1
_UNGROUPED_ID = "__ungrouped__"


def _blend_group_bg(color_hex: str) -> tuple[str, str, str]:
    """Return (bg_hex, border_hex, accent_hex) tuned for crisp white label readability."""
    base = QtGui.QColor(color_hex)
    if not base.isValid():
        return "#363D47", "#4A5568", "#4A5568"
    dark = QtGui.QColor("#2B2F36")
    mix_bg = QtGui.QColor(
        int(dark.red() * 0.68 + base.red() * 0.32),
        int(dark.green() * 0.68 + base.green() * 0.32),
        int(dark.blue() * 0.68 + base.blue() * 0.32),
    )
    mix_border = QtGui.QColor(
        int(dark.red() * 0.42 + base.red() * 0.58),
        int(dark.green() * 0.42 + base.green() * 0.58),
        int(dark.blue() * 0.42 + base.blue() * 0.58),
    )
    return mix_bg.name(), mix_border.name(), base.name()


class _GroupHeaderWidget(QtWidgets.QWidget):
    """Collapsible Cinema 4D-style folder/group header row with optional custom color."""

    def __init__(
        self,
        name: str,
        count: int,
        collapsed: bool,
        is_ungrouped: bool = False,
        color_hex: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        if is_ungrouped:
            bg, border, accent = "#2E2E2E", "#3E3E3E", "#3E3E3E"
            txt_color = theme.TEXT_MUTED
        elif color_hex:
            bg, border, accent = _blend_group_bg(color_hex)
            txt_color = "#F4F7FA"
        else:
            bg, border, accent = "#363D47", "#4A5568", "#4A5568"
            txt_color = "#E6EDF5"

        left_rule = f"border-left: 4px solid {accent};" if (color_hex and not is_ungrouped) else ""
        self.setStyleSheet(
            f"background-color: {bg}; border-top: 1px solid {border}; border-bottom: 1px solid {border}; {left_rule}"
        )

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(6)

        arrow = QtWidgets.QLabel("▸" if collapsed else "▾")
        arrow.setFixedWidth(12)
        arrow.setStyleSheet(f"color: {txt_color}; font-size: 11px; border: none; background: transparent;")
        layout.addWidget(arrow)

        name_lbl = QtWidgets.QLabel(name)
        font_style = "italic" if is_ungrouped else "normal"
        name_lbl.setStyleSheet(
            f"color: {txt_color}; font-size: 11.5px; font-weight: 700; font-style: {font_style}; "
            "border: none; background: transparent;"
        )
        layout.addWidget(name_lbl, 1)

        cnt_lbl = QtWidgets.QLabel(str(count))
        cnt_lbl.setStyleSheet(
            "color: #D8DEE9; background-color: #4C566A; border-radius: 7px; border: none; "
            "padding: 0px 6px; font-size: 10px; font-weight: 600;"
        )
        layout.addWidget(cnt_lbl)


class _MaterialRowWidget(QtWidgets.QWidget):
    """Compact row displaying swatch color, node name, type/extra subtitle, and count badge."""

    def __init__(self, mat_info: dict[str, Any], label: str, parent=None) -> None:
        super().__init__(parent)
        self.mat_name = mat_info["name"]

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(8)

        r, g, b = mat_info.get("color", (0.45, 0.48, 0.55))
        swatch = QtWidgets.QLabel()
        swatch.setFixedSize(12, 12)
        swatch.setStyleSheet(
            f"background-color: rgb({int(r*255)}, {int(g*255)}, {int(b*255)}); "
            "border: 1px solid #6E6E6E; border-radius: 6px;"
        )
        layout.addWidget(swatch)

        col = QtWidgets.QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        name_lbl = QtWidgets.QLabel(mat_info["name"])
        name_lbl.setStyleSheet(f"color: {theme.TEXT_PRIMARY}; font-size: 13px; font-weight: 600; background: transparent;")
        col.addWidget(name_lbl)

        sub = f"{label}"
        if mat_info.get("is_default"):
            sub += " • Default"
        extra = mat_info.get("subtitle_extra")
        if extra:
            sub += f" • {extra}"
        sub_lbl = QtWidgets.QLabel(sub)
        sub_lbl.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 11px; background: transparent;")
        col.addWidget(sub_lbl)
        layout.addLayout(col, 1)

        count = int(mat_info.get("assigned_count", 0))
        if count > 0:
            cnt_lbl = QtWidgets.QLabel(str(count))
            cnt_lbl.setToolTip(mat_info.get("badge_tooltip") or f"Assigned to {count} object/face set(s)")
            cnt_lbl.setStyleSheet(
                "color: #F7F7F7; background-color: #5E5E5E; border-radius: 8px; "
                "padding: 1px 6px; font-size: 11px; font-weight: 600;"
            )
            layout.addWidget(cnt_lbl)


class _DraggableMaterialList(QtWidgets.QListWidget):
    """QListWidget supporting LMB & MMB drag-and-drop onto Graph Canvas and Inspector slots."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._drag_item: QtWidgets.QListWidgetItem | None = None
        self._drag_pos = QtCore.QPoint()
        self._drag_button: Any = None
        self._suppress_next_click: bool = False
        self._drag_badge_label = "Material"
        self._drag_badge_color = "#E05A66"
        self._group_drop_resolver: Any = None
        self._group_drop_handler: Any = None
        self._hovered_group_widget: QtWidgets.QWidget | None = None
        self._hovered_group_orig_qss: str = ""

    def set_group_drop_callbacks(self, resolver: Any, handler: Any) -> None:
        """Bind callbacks to resolve target group id under cursor and drop material(s) into it."""
        self._group_drop_resolver = resolver
        self._group_drop_handler = handler

    def _clear_group_hover_highlight(self) -> None:
        if self._hovered_group_widget is not None:
            try:
                self._hovered_group_widget.setStyleSheet(self._hovered_group_orig_qss)
            except Exception:
                pass
            self._hovered_group_widget = None
            self._hovered_group_orig_qss = ""

    def _header_widget_for_group(self, gid: str) -> QtWidgets.QWidget | None:
        for i in range(self.count()):
            it = self.item(i)
            if it is None:
                continue
            gdata = it.data(_GROUP_ROLE)
            if isinstance(gdata, tuple) and len(gdata) == 2 and gdata[0] == "group" and str(gdata[1]) == gid:
                return self.itemWidget(it)
        return None

    def can_accept_mmb_group_drop(self, src_node: str, global_pos: QtCore.QPoint) -> bool:
        if not src_node or self._group_drop_resolver is None:
            return False
        vp_pos = self.viewport().mapFromGlobal(global_pos)
        item = self.itemAt(vp_pos)
        if item is None:
            return False
        return bool(self._group_drop_resolver(src_node, item) is not None)

    def update_mmb_group_hover(self, global_pos: QtCore.QPoint) -> None:
        if self._group_drop_resolver is None:
            self._clear_group_hover_highlight()
            return
        vp_pos = self.viewport().mapFromGlobal(global_pos)
        item = self.itemAt(vp_pos)
        gid = self._group_drop_resolver(NodeMmbDragSession._src_node, item) if item is not None else None
        hdr = self._header_widget_for_group(gid) if gid is not None else None
        if hdr is self._hovered_group_widget:
            return
        self._clear_group_hover_highlight()
        if hdr is not None:
            self._hovered_group_widget = hdr
            self._hovered_group_orig_qss = hdr.styleSheet()
            hdr.setStyleSheet(
                "background-color: #2F5C82; border: 2px solid #66C2FF; border-radius: 3px;"
            )

    def set_drop_hover(self, active: bool) -> None:
        if not active:
            self._clear_group_hover_highlight()

    def handle_mmb_list_drop(self, src_node: str, global_pos: QtCore.QPoint) -> None:
        self._clear_group_hover_highlight()
        if not src_node or self._group_drop_resolver is None or self._group_drop_handler is None:
            return
        vp_pos = self.viewport().mapFromGlobal(global_pos)
        item = self.itemAt(vp_pos)
        if item is None:
            return
        gid = self._group_drop_resolver(src_node, item)
        if gid is not None:
            self._group_drop_handler(src_node, gid)

    def set_drag_badge(self, label: str, color: str) -> None:
        self._drag_badge_label = label
        self._drag_badge_color = color

    def consume_suppress_click(self) -> bool:
        if self._suppress_next_click:
            self._suppress_next_click = False
            return True
        return False

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        self._suppress_next_click = False
        btn = event.button()
        if btn in (QtCore.Qt.MiddleButton, QtCore.Qt.LeftButton):
            mods = event.modifiers()
            if btn == QtCore.Qt.LeftButton and (mods & (QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier)):
                self._drag_item = None
                self._drag_button = None
                super().mousePressEvent(event)
                return
            pos = event_pos(event)
            item = self.itemAt(pos)
            if item is not None and item.data(QtCore.Qt.UserRole):
                self._drag_item = item
                self._drag_pos = pos
                self._drag_button = btn
                if btn == QtCore.Qt.MiddleButton:
                    event.accept()
                    return
            else:
                self._drag_item = None
                self._drag_button = None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if NodeMmbDragSession.is_active():
            trig = self._drag_button or QtCore.Qt.MiddleButton
            if not (event.buttons() & trig):
                NodeMmbDragSession.finish(QtGui.QCursor.pos())
                self._drag_item = None
                self._drag_button = None
            else:
                NodeMmbDragSession.update(QtGui.QCursor.pos())
            event.accept()
            return

        if self._drag_item is not None and self._drag_button is not None:
            trig = self._drag_button
            if not (event.buttons() & trig):
                self._drag_item = None
                self._drag_button = None
                event.accept()
                return
            pos = event_pos(event)
            if (pos - self._drag_pos).manhattanLength() >= QtWidgets.QApplication.startDragDistance():
                mat_name = str(self._drag_item.data(QtCore.Qt.UserRole) or "")
                self._drag_item = None
                self._drag_button = None
                if trig == QtCore.Qt.LeftButton:
                    self._suppress_next_click = True
                if mat_name:
                    NodeMmbDragSession.begin(
                        mat_name,
                        self._drag_badge_label,
                        self._drag_badge_color,
                        QtGui.QCursor.pos(),
                        host_widget=self,
                        trigger_button=trig,
                        allow_canvas_drop=True,
                    )
            event.accept()
            return
        super().mouseMoveEvent(event)

    def focusOutEvent(self, event: QtGui.QFocusEvent) -> None:
        if NodeMmbDragSession.is_active():
            NodeMmbDragSession.cancel()
        self._drag_item = None
        self._drag_button = None
        super().focusOutEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        if NodeMmbDragSession.is_active():
            NodeMmbDragSession.finish(QtGui.QCursor.pos())
            self._drag_item = None
            self._drag_button = None
            event.accept()
            return

        was_mmb = self._drag_button == QtCore.Qt.MiddleButton
        self._drag_item = None
        self._drag_button = None
        if was_mmb:
            event.accept()
            return
        if self._suppress_next_click:
            event.accept()
            return
        super().mouseReleaseEvent(event)


_BROWSER_TABS = (
    ("materials", "Mat", "Materials", "SCENE MATERIALS", "Filter materials...", "Material", "#E05A66"),
    ("textures", "Tex", "Textures", "SCENE TEXTURES", "Filter textures...", "Texture", "#32B892"),
    ("utilities", "Util", "Utilities", "SCENE UTILITIES", "Filter utilities...", "Utility", "#E8A63C"),
    ("shading_groups", "SG", "Shading Groups", "SHADING GROUPS", "Filter shading groups...", "Shading Group", "#A57EF5"),
    ("lights", "Light", "Lights", "SCENE LIGHTS", "Filter lights...", "Light", "#F2C94C"),
)

_TAB_BTN_QSS = (
    "QToolButton { background-color: #424242; color: #CCCCCC; border: 1px solid #595959; "
    "border-radius: 3px; padding: 2px 1px; font-size: 10.5px; font-weight: 600; }"
    "QToolButton:hover { background-color: #555555; color: #FFFFFF; }"
    "QToolButton:checked { background-color: #4B89B8; border-color: #66A8DC; color: #FFFFFF; }"
)


class MaterialPanel(QtWidgets.QWidget):
    """Left sidebar browsing scene Materials, Textures, Utilities, Shading Groups, and Lights."""

    material_graph_requested = QtCore.Signal(str)
    material_graph_new_tab_requested = QtCore.Signal(str)
    material_append_node_requested = QtCore.Signal(str)
    material_append_network_requested = QtCore.Signal(str)
    materials_graph_requested = QtCore.Signal(list)
    materials_graph_full_requested = QtCore.Signal(list)
    materials_graph_new_tab_requested = QtCore.Signal(list)
    materials_blend_requested = QtCore.Signal(list)
    materials_append_nodes_requested = QtCore.Signal(list)
    materials_append_networks_requested = QtCore.Signal(list)
    create_material_requested = QtCore.Signal(object)
    graph_selection_requested = QtCore.Signal()
    status_message = QtCore.Signal(str)

    def __init__(self, catalog: NodeCatalog, parent=None) -> None:
        super().__init__(parent)
        self._catalog = catalog
        self._materials: list[dict[str, Any]] = []
        self._active_category: str = "materials"
        self._tab_buttons: dict[str, QtWidgets.QToolButton] = {}
        self._groups_data: list[dict[str, Any]] = []
        self._ungrouped_collapsed: bool = False
        self._last_graph_node: str = ""

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self._header_lbl = QtWidgets.QLabel("SCENE MATERIALS")
        self._header_lbl.setObjectName("SectionHeader")
        layout.addWidget(self._header_lbl)

        # Compact 5-tab browser bar
        tab_row = QtWidgets.QHBoxLayout()
        tab_row.setContentsMargins(0, 0, 0, 0)
        tab_row.setSpacing(2)
        self._tab_group = QtWidgets.QButtonGroup(self)
        self._tab_group.setExclusive(True)
        for cat_key, short_lbl, tip_lbl, _hdr, _ph, _b_lbl, _b_col in _BROWSER_TABS:
            btn = QtWidgets.QToolButton()
            btn.setText(short_lbl)
            btn.setToolTip(f"Browse Scene {tip_lbl}")
            btn.setCheckable(True)
            btn.setMinimumWidth(0)
            btn.setFixedHeight(24)
            btn.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            btn.setStyleSheet(_TAB_BTN_QSS)
            btn.clicked.connect(lambda _=False, k=cat_key: self.set_category(k))
            self._tab_group.addButton(btn)
            self._tab_buttons[cat_key] = btn
            tab_row.addWidget(btn)
        self._tab_buttons["materials"].setChecked(True)
        layout.addLayout(tab_row)

        # Action row
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setSpacing(5)

        self._new_mat_btn = QtWidgets.QToolButton()
        self._new_mat_btn.setObjectName("PrimaryBtn")
        self._new_mat_btn.setText("+ Mat")
        self._new_mat_btn.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
        self._new_mat_btn.setToolTip("Create shader for active renderer (dropdown for Redshift / Arnold / V-Ray / Maya)")
        self._new_mat_btn.clicked.connect(lambda: self.create_material_requested.emit(None))
        mat_menu = QtWidgets.QMenu(self._new_mat_btn)
        for node_type, label in maya_bridge.get_available_material_presets():
            act = QAction(label, mat_menu)
            act.triggered.connect(lambda _=False, nt=node_type: self.create_material_requested.emit(nt))
            mat_menu.addAction(act)
        self._new_mat_btn.setMenu(mat_menu)
        btn_row.addWidget(self._new_mat_btn, 1)

        self._from_sel_btn = QtWidgets.QPushButton("From Sel")
        self._from_sel_btn.setToolTip("Graph selected sidebar items (Ctrl/Shift multi-select) or selected Maya objects")
        self._from_sel_btn.clicked.connect(self.graph_selection_requested.emit)
        btn_row.addWidget(self._from_sel_btn)

        self._refresh_btn = QtWidgets.QPushButton("↻")
        self._refresh_btn.setFixedWidth(28)
        self._refresh_btn.setToolTip("Refresh List")
        self._refresh_btn.clicked.connect(self.refresh)
        btn_row.addWidget(self._refresh_btn)

        layout.addLayout(btn_row)

        self._filter_edit = QtWidgets.QLineEdit()
        self._filter_edit.setPlaceholderText("Filter materials...")
        self._filter_edit.textChanged.connect(self._render_list)
        layout.addWidget(self._filter_edit)

        self._list = _DraggableMaterialList()
        self._list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self._list.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._open_context_menu)
        self._list.itemClicked.connect(self._on_item_clicked)
        self._list.itemDoubleClicked.connect(self._on_item_double_clicked)
        self._list.set_group_drop_callbacks(self._resolve_drop_group_id, self._handle_group_drop)
        layout.addWidget(self._list, 1)

        self.reload_groups()
        self.refresh()

    def active_category(self) -> str:
        return self._active_category

    def set_category(self, category: str) -> None:
        cat = (category or "materials").strip().lower()
        meta = next((t for t in _BROWSER_TABS if t[0] == cat), None)
        if meta is None:
            return
        self._active_category = cat
        btn = self._tab_buttons.get(cat)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)
        _, _, _, hdr_txt, ph_txt, badge_lbl, badge_col = meta
        self._header_lbl.setText(hdr_txt)
        self._filter_edit.setPlaceholderText(ph_txt)
        self._list.set_drag_badge(badge_lbl, badge_col)
        self.refresh()
        if self._last_graph_node:
            self.focus_node(self._last_graph_node, switch_tab=False)

    def get_groups_summary(self) -> list[tuple[str, str, set[str]]]:
        """Return list of (group_id, group_name, set_of_member_names) for external menus."""
        return [
            (str(g["id"]), str(g["name"]), set(g.get("items") or []))
            for g in self._groups_data
        ]

    def create_group_with_materials(self, mat_names: list[str]) -> None:
        """Public entry point to create a new Material Group from graph editor context menu."""
        self._create_group(move_names=list(mat_names))

    def move_materials_to_group(self, mat_names: list[str], gid: str | None) -> None:
        """Public entry point to move/remove materials in Material Groups from graph editor."""
        self._move_materials_to_group(list(mat_names), gid)

    def _find_list_item(self, node_name: str) -> QtWidgets.QListWidgetItem | None:
        for i in range(self._list.count()):
            item = self._list.item(i)
            if item is not None and item.data(QtCore.Qt.UserRole) == node_name:
                return item
        return None

    def focus_node(self, node_name: str, switch_tab: bool = False) -> bool:
        """Select and scroll to node_name ONLY if it belongs to the currently active browser tab."""
        self._last_graph_node = node_name or ""
        if not node_name:
            return False
        cat = maya_bridge.get_browser_category_for_node(node_name)
        if not cat:
            return False
        if cat != self._active_category:
            if not switch_tab:
                return False
            self.set_category(cat)
        elif not any(m.get("name") == node_name for m in self._materials):
            self.refresh()

        item = self._find_list_item(node_name)
        if item is None and cat == "materials" and self._groups_data:
            expanded_any = False
            in_named_group = False
            for g in self._groups_data:
                if node_name in (g.get("items") or []):
                    in_named_group = True
                    if g.get("collapsed"):
                        g["collapsed"] = False
                        expanded_any = True
                    break
            if not in_named_group and self._ungrouped_collapsed:
                self._ungrouped_collapsed = False
                expanded_any = True
            if expanded_any:
                self._save_groups()
                self._render_list()
                item = self._find_list_item(node_name)

        if item is None:
            return False

        self._list.blockSignals(True)
        try:
            self._list.clearSelection()
            item.setSelected(True)
            self._list.setCurrentItem(item)
        finally:
            self._list.blockSignals(False)
        self._list.scrollToItem(item, QtWidgets.QAbstractItemView.PositionAtCenter)
        return True

    def selected_materials(self) -> list[str]:
        seen: set[str] = set()
        selected: list[str] = []
        for i in range(self._list.count()):
            item = self._list.item(i)
            if item is not None and item.isSelected():
                val = item.data(QtCore.Qt.UserRole)
                if val:
                    name = str(val)
                    if name not in seen:
                        seen.add(name)
                        selected.append(name)
        return selected

    def selected_material(self) -> str | None:
        sel = self.selected_materials()
        if sel:
            return sel[0]
        item = self._list.currentItem()
        if item is None:
            return None
        val = item.data(QtCore.Qt.UserRole)
        return str(val) if val else None

    def reload_groups(self) -> None:
        raw = maya_bridge.load_material_groups()
        groups = raw.get("groups") if isinstance(raw, dict) else None
        cleaned: list[dict[str, Any]] = []
        if isinstance(groups, list):
            for g in groups:
                if not isinstance(g, dict):
                    continue
                name = str(g.get("name") or "").strip()
                if not name:
                    continue
                gid = str(g.get("id") or uuid.uuid4().hex[:8])
                items = [str(x) for x in (g.get("items") or []) if x]
                cleaned.append(
                    {
                        "id": gid,
                        "name": name,
                        "collapsed": bool(g.get("collapsed", False)),
                        "color": str(g.get("color") or ""),
                        "items": list(dict.fromkeys(items)),
                    }
                )
        self._groups_data = cleaned
        self._ungrouped_collapsed = bool(raw.get("ungrouped_collapsed", False)) if isinstance(raw, dict) else False
        if self._materials:
            self._render_list()

    def _save_groups(self) -> None:
        maya_bridge.save_material_groups(
            {
                "groups": self._groups_data,
                "ungrouped_collapsed": bool(self._ungrouped_collapsed),
            }
        )

    def _find_group(self, gid: str) -> dict[str, Any] | None:
        for g in self._groups_data:
            if g.get("id") == gid:
                return g
        return None

    def _group_member_names(self, gid: str) -> list[str]:
        g = self._find_group(gid)
        if g is None:
            return []
        existing = {m["name"] for m in self._materials}
        return [n for n in g.get("items", []) if n in existing]

    def _create_group(self, move_names: list[str] | None = None) -> None:
        name, ok = QtWidgets.QInputDialog.getText(
            self, "New Material Group", "Group name:", QtWidgets.QLineEdit.Normal, ""
        )
        gname = name.strip() if ok else ""
        if not gname:
            return
        gid = uuid.uuid4().hex[:8]
        initial = list(dict.fromkeys(n for n in (move_names or []) if n))
        if initial:
            to_move = set(initial)
            for g in self._groups_data:
                g["items"] = [x for x in g.get("items", []) if x not in to_move]
        self._groups_data.append(
            {
                "id": gid,
                "name": gname,
                "collapsed": False,
                "color": "",
                "items": initial,
            }
        )
        self._save_groups()
        self._render_list()
        if initial:
            self.status_message.emit(f"Created group '{gname}' and moved {len(initial)} material(s)")
        else:
            self.status_message.emit(f"Created group '{gname}'")

    def _rename_group(self, gid: str) -> None:
        g = self._find_group(gid)
        if g is None:
            return
        new_name, ok = QtWidgets.QInputDialog.getText(
            self, "Rename Group", "New group name:", QtWidgets.QLineEdit.Normal, g["name"]
        )
        if ok and new_name.strip() and new_name.strip() != g["name"]:
            g["name"] = new_name.strip()
            self._save_groups()
            self._render_list()
            self.status_message.emit(f"Renamed group to '{g['name']}'")

    def _delete_group(self, gid: str) -> None:
        g = self._find_group(gid)
        if g is None:
            return
        gname = g["name"]
        self._groups_data = [x for x in self._groups_data if x.get("id") != gid]
        self._save_groups()
        self._render_list()
        self.status_message.emit(f"Deleted group '{gname}' (materials kept)")

    def _move_materials_to_group(self, mat_names: list[str], gid: str | None) -> None:
        names = list(dict.fromkeys(n for n in mat_names if n))
        if not names:
            return
        name_set = set(names)
        for g in self._groups_data:
            g["items"] = [x for x in g.get("items", []) if x not in name_set]
        if gid is None:
            self._save_groups()
            self._render_list()
            self.status_message.emit(f"Removed {len(names)} material(s) from group")
            return
        target = self._find_group(gid)
        if target is None:
            return
        target["items"].extend(names)
        target["collapsed"] = False
        self._save_groups()
        self._render_list()
        self.status_message.emit(f"Moved {len(names)} material(s) to '{target['name']}'")

    def _set_group_color(self, gid: str, color_hex: str) -> None:
        g = self._find_group(gid)
        if g is None:
            return
        g["color"] = color_hex or ""
        self._save_groups()
        self._render_list()
        if color_hex:
            self.status_message.emit(f"Set color for group '{g['name']}'")
        else:
            self.status_message.emit(f"Reset color for group '{g['name']}'")

    def _set_all_groups_collapsed(self, collapsed: bool) -> None:
        for g in self._groups_data:
            g["collapsed"] = collapsed
        self._ungrouped_collapsed = collapsed
        self._save_groups()
        self._render_list()

    def _add_group_header_row(
        self,
        gid: str,
        name: str,
        count: int,
        collapsed: bool,
        is_ungrouped: bool = False,
        color_hex: str = "",
    ) -> None:
        item = QtWidgets.QListWidgetItem()
        item.setFlags(QtCore.Qt.ItemIsEnabled)
        item.setData(_GROUP_ROLE, ("group", gid))
        item.setSizeHint(QtCore.QSize(0, 26))
        self._list.addItem(item)
        self._list.setItemWidget(
            item,
            _GroupHeaderWidget(name, count, collapsed, is_ungrouped=is_ungrouped, color_hex=color_hex),
        )

    def _group_id_for_material(self, mat_name: str) -> str:
        for g in self._groups_data:
            if mat_name in (g.get("items") or []):
                return str(g["id"])
        return _UNGROUPED_ID

    def _resolve_drop_group_id(self, src_node: str, target_item: QtWidgets.QListWidgetItem) -> str | None:
        if self._active_category != "materials" or not self._groups_data or not src_node:
            return None
        if not any(m.get("name") == src_node for m in self._materials):
            return None
        gdata = target_item.data(_GROUP_ROLE)
        if isinstance(gdata, tuple) and len(gdata) == 2 and gdata[0] == "group":
            return str(gdata[1])
        mat_name = target_item.data(QtCore.Qt.UserRole)
        if mat_name:
            return self._group_id_for_material(str(mat_name))
        return None

    def _handle_group_drop(self, src_node: str, gid: str) -> None:
        sel = self.selected_materials()
        targets = sel if (len(sel) > 1 and src_node in sel) else [src_node]
        target_gid = None if gid == _UNGROUPED_ID else gid
        # Skip no-op drop onto the exact same group
        if all(self._group_id_for_material(n) == gid for n in targets):
            return
        self._move_materials_to_group(targets, target_gid)

    def _add_material_row(self, mat: dict[str, Any], prev_sel: set[str], indent: bool = False) -> None:
        entry = self._catalog.get_entry(mat["node_type"])
        label = entry.label if entry else mat["node_type"]
        item = QtWidgets.QListWidgetItem()
        item.setData(QtCore.Qt.UserRole, mat["name"])
        item.setSizeHint(QtCore.QSize(0, 44))
        self._list.addItem(item)
        row_widget = _MaterialRowWidget(mat, label)
        if indent:
            lay = row_widget.layout()
            if lay is not None:
                lay.setContentsMargins(16, 4, 6, 4)
        self._list.setItemWidget(item, row_widget)
        if mat["name"] in prev_sel:
            item.setSelected(True)

    def refresh(self) -> None:
        self._materials = maya_bridge.list_scene_nodes_by_category(
            self._active_category, include_defaults=True
        )
        self._render_list()

    def _render_list(self) -> None:
        prev_sel = set(self.selected_materials())
        q = self._filter_edit.text().strip().lower()
        self._list.clear()

        matched: list[dict[str, Any]] = []
        for mat in self._materials:
            extra = str(mat.get("subtitle_extra") or "").lower()
            if q and q not in mat["name"].lower() and q not in mat["node_type"].lower() and q not in extra:
                continue
            matched.append(mat)

        if self._active_category != "materials" or not self._groups_data:
            for mat in matched:
                self._add_material_row(mat, prev_sel, indent=False)
            return

        matched_by_name = {m["name"]: m for m in matched}
        grouped_names: set[str] = set()
        for g in self._groups_data:
            members = [matched_by_name[n] for n in g.get("items", []) if n in matched_by_name]
            for n in g.get("items", []):
                grouped_names.add(n)
            if q and not members:
                continue
            collapsed = bool(g.get("collapsed", False)) and not q
            self._add_group_header_row(
                g["id"],
                g["name"],
                len(members),
                collapsed,
                is_ungrouped=False,
                color_hex=str(g.get("color") or ""),
            )
            if not collapsed:
                for mat in members:
                    self._add_material_row(mat, prev_sel, indent=True)

        ungrouped = [m for m in matched if m["name"] not in grouped_names]
        if ungrouped:
            collapsed = bool(self._ungrouped_collapsed) and not q
            self._add_group_header_row(_UNGROUPED_ID, "Ungrouped", len(ungrouped), collapsed, is_ungrouped=True)
            if not collapsed:
                for mat in ungrouped:
                    self._add_material_row(mat, prev_sel, indent=True)

    def _on_item_clicked(self, item: QtWidgets.QListWidgetItem) -> None:
        if self._list.consume_suppress_click():
            return
        gdata = item.data(_GROUP_ROLE)
        if isinstance(gdata, tuple) and len(gdata) == 2 and gdata[0] == "group":
            gid = str(gdata[1])
            if gid == _UNGROUPED_ID:
                self._ungrouped_collapsed = not self._ungrouped_collapsed
            else:
                g = self._find_group(gid)
                if g is not None:
                    g["collapsed"] = not bool(g.get("collapsed", False))
            self._save_groups()
            self._render_list()
            return
        sel = self.selected_materials()
        if len(sel) > 1:
            self.status_message.emit(
                f"Selected {len(sel)} item(s) — click Graph Sel / Graph In+Out or Right-Click"
            )
        elif len(sel) == 1:
            self.status_message.emit(
                f"Selected '{sel[0]}' — double-click to open in new tab, or use Graph Sel / Graph In+Out"
            )

    def _on_item_double_clicked(self, item: QtWidgets.QListWidgetItem) -> None:
        mat_name = item.data(QtCore.Qt.UserRole)
        if mat_name:
            self.material_graph_new_tab_requested.emit(str(mat_name))

    def _open_context_menu(self, pos: QtCore.QPoint) -> None:
        item = self._list.itemAt(pos)
        gdata = item.data(_GROUP_ROLE) if item else None
        node_name = item.data(QtCore.Qt.UserRole) if item else None
        cat = self._active_category
        sel = self.selected_materials()

        menu = QtWidgets.QMenu(self)
        if cat == "materials" and isinstance(gdata, tuple) and len(gdata) == 2 and gdata[0] == "group":
            gid = str(gdata[1])
            if gid == _UNGROUPED_ID:
                act_new = QAction("New Group...", menu)
                act_new.triggered.connect(lambda: self._create_group())
                menu.addAction(act_new)
            else:
                members = self._group_member_names(gid)
                if members:
                    act_graph_g = QAction(f"Graph All in Group ({len(members)})", menu)
                    act_graph_g.triggered.connect(
                        lambda _=False, names=list(members): self.materials_graph_requested.emit(names)
                    )
                    menu.addAction(act_graph_g)
                    act_graph_gf = QAction(f"Graph All in Group ({len(members)}, In+Out)", menu)
                    act_graph_gf.triggered.connect(
                        lambda _=False, names=list(members): self.materials_graph_full_requested.emit(names)
                    )
                    menu.addAction(act_graph_gf)
                    menu.addSeparator()
                act_ren_g = QAction("Rename Group...", menu)
                act_ren_g.triggered.connect(lambda _=False, _gid=gid: self._rename_group(_gid))
                menu.addAction(act_ren_g)

                m_col = menu.addMenu("Set Group Color")
                for cname, chex in theme.BACKDROP_PRESETS:
                    pix = QtGui.QPixmap(14, 14)
                    pix.fill(QtGui.QColor(chex))
                    act_c = QAction(QtGui.QIcon(pix), cname, m_col)
                    act_c.triggered.connect(lambda _=False, _gid=gid, hx=chex: self._set_group_color(_gid, hx))
                    m_col.addAction(act_c)
                m_col.addSeparator()
                act_custom = QAction("Custom Color...", m_col)

                def _pick_group_color(_gid=gid) -> None:
                    grp = self._find_group(_gid)
                    init = QtGui.QColor((grp or {}).get("color") or "#4B89B8")
                    dlg = QtWidgets.QColorDialog(init, self)
                    dlg.setWindowTitle("Material Group Color")
                    if exec_dialog(dlg) and dlg.currentColor().isValid():
                        self._set_group_color(_gid, dlg.currentColor().name())

                act_custom.triggered.connect(_pick_group_color)
                m_col.addAction(act_custom)
                act_rst = QAction("Reset Color", m_col)
                act_rst.triggered.connect(lambda _=False, _gid=gid: self._set_group_color(_gid, ""))
                m_col.addAction(act_rst)

                act_new = QAction("New Group...", menu)
                act_new.triggered.connect(lambda: self._create_group())
                menu.addAction(act_new)
                menu.addSeparator()
                act_del_g = QAction("Delete Group (Keep Materials)", menu)
                act_del_g.triggered.connect(lambda _=False, _gid=gid: self._delete_group(_gid))
                menu.addAction(act_del_g)
            if self._groups_data:
                menu.addSeparator()
                act_exp = QAction("Expand All Groups", menu)
                act_exp.triggered.connect(lambda: self._set_all_groups_collapsed(False))
                menu.addAction(act_exp)
                act_col = QAction("Collapse All Groups", menu)
                act_col.triggered.connect(lambda: self._set_all_groups_collapsed(True))
                menu.addAction(act_col)
            gpos = self._list.mapToGlobal(pos)
            if hasattr(menu, "exec"):
                menu.exec(gpos)
            else:
                menu.exec_(gpos)
            return

        if node_name and len(sel) > 1 and node_name in sel:
            act_graph_sel = QAction(f"Graph Selected ({len(sel)})", menu)
            act_graph_sel.triggered.connect(lambda _=False, names=list(sel): self.materials_graph_requested.emit(names))
            menu.addAction(act_graph_sel)

            act_graph_full = QAction(f"Graph Full Network ({len(sel)} Selected, In+Out)", menu)
            act_graph_full.triggered.connect(
                lambda _=False, names=list(sel): self.materials_graph_full_requested.emit(names)
            )
            menu.addAction(act_graph_full)

            act_graph_tab = QAction(f"Graph Selected ({len(sel)}) in New Tab", menu)
            act_graph_tab.triggered.connect(
                lambda _=False, names=list(sel): self.materials_graph_new_tab_requested.emit(names)
            )
            menu.addAction(act_graph_tab)

            if cat == "materials":
                act_blend = QAction(f"Blend Selected Materials ({len(sel)})", menu)
                act_blend.triggered.connect(
                    lambda _=False, names=list(sel): self.materials_blend_requested.emit(names)
                )
                menu.addAction(act_blend)
                self._add_group_submenu(menu, list(sel))

            act_add_nodes = QAction(f"Add Selected ({len(sel)}) Nodes to Current Graph", menu)
            act_add_nodes.triggered.connect(
                lambda _=False, names=list(sel): self.materials_append_nodes_requested.emit(names)
            )
            menu.addAction(act_add_nodes)

            act_add_nets = QAction(f"Add Selected ({len(sel)}) Networks to Current Graph", menu)
            act_add_nets.triggered.connect(
                lambda _=False, names=list(sel): self.materials_append_networks_requested.emit(names)
            )
            menu.addAction(act_add_nets)

            menu.addSeparator()
            if cat == "lights":
                act_del = QAction(f"Delete Selected Lights ({len(sel)})", menu)
                act_del.triggered.connect(lambda _=False, names=list(sel): self._delete_many(names, is_lights=True))
                menu.addAction(act_del)
            else:
                built_ins = (
                    maya_bridge.DEFAULT_BUILT_IN_MATERIALS
                    if cat == "materials"
                    else (maya_bridge.DEFAULT_BUILT_IN_SHADING_GROUPS if cat == "shading_groups" else set())
                )
                deletable = [n for n in sel if n not in built_ins]
                if deletable:
                    act_del = QAction(f"Delete Selected ({len(deletable)})", menu)
                    act_del.triggered.connect(lambda _=False, names=list(deletable): self._delete_many(names))
                    menu.addAction(act_del)
            menu.addSeparator()
        elif node_name:
            act_graph = QAction(f"Graph '{node_name}'", menu)
            act_graph.triggered.connect(lambda: self.material_graph_requested.emit(node_name))
            menu.addAction(act_graph)

            act_graph_full = QAction(f"Graph Full Network '{node_name}' (In+Out)", menu)
            act_graph_full.triggered.connect(lambda: self.materials_graph_full_requested.emit([node_name]))
            menu.addAction(act_graph_full)

            act_graph_tab = QAction(f"Graph '{node_name}' in New Tab", menu)
            act_graph_tab.triggered.connect(lambda: self.material_graph_new_tab_requested.emit(node_name))
            menu.addAction(act_graph_tab)

            act_add_node = QAction(f"Add '{node_name}' to Current Graph", menu)
            act_add_node.triggered.connect(lambda: self.material_append_node_requested.emit(node_name))
            menu.addAction(act_add_node)

            act_add_net = QAction("Add Network to Current Graph", menu)
            act_add_net.triggered.connect(lambda: self.material_append_network_requested.emit(node_name))
            menu.addAction(act_add_net)

            if cat == "materials":
                act_assign = QAction("Assign to Selection", menu)
                act_assign.triggered.connect(lambda: self._assign(node_name))
                menu.addAction(act_assign)

                act_sel = QAction("Select Assigned Objects", menu)
                act_sel.triggered.connect(lambda: self._select_assigned(node_name))
                menu.addAction(act_sel)

                self._add_group_submenu(menu, [node_name])

                menu.addSeparator()
                act_dup = QAction("Duplicate Network", menu)
                act_dup.triggered.connect(lambda: self._duplicate(node_name))
                menu.addAction(act_dup)

                act_ren = QAction("Rename...", menu)
                act_ren.triggered.connect(lambda: self._rename(node_name))
                menu.addAction(act_ren)

                if node_name not in maya_bridge.DEFAULT_BUILT_IN_MATERIALS:
                    act_del = QAction("Delete Material", menu)
                    act_del.triggered.connect(lambda: self._delete(node_name))
                    menu.addAction(act_del)

            elif cat == "shading_groups":
                act_assign = QAction("Assign to Selection", menu)
                act_assign.triggered.connect(lambda: self._assign_sg(node_name))
                menu.addAction(act_assign)

                act_sel = QAction("Select Assigned Objects", menu)
                act_sel.triggered.connect(lambda: self._select_sg_members(node_name))
                menu.addAction(act_sel)

                menu.addSeparator()
                act_ren = QAction("Rename...", menu)
                act_ren.triggered.connect(lambda: self._rename(node_name))
                menu.addAction(act_ren)

                if node_name not in maya_bridge.DEFAULT_BUILT_IN_SHADING_GROUPS:
                    act_del = QAction("Delete Shading Group", menu)
                    act_del.triggered.connect(lambda: self._delete(node_name))
                    menu.addAction(act_del)

            elif cat in ("textures", "utilities"):
                act_sel = QAction("Select in Maya", menu)
                act_sel.triggered.connect(lambda: self._select_in_maya(node_name))
                menu.addAction(act_sel)

                menu.addSeparator()
                act_ren = QAction("Rename...", menu)
                act_ren.triggered.connect(lambda: self._rename(node_name))
                menu.addAction(act_ren)

                act_del = QAction("Delete Node", menu)
                act_del.triggered.connect(lambda: self._delete(node_name))
                menu.addAction(act_del)

            elif cat == "lights":
                act_sel = QAction("Select in Maya Viewport", menu)
                act_sel.triggered.connect(lambda: self._select_in_maya(node_name))
                menu.addAction(act_sel)

                menu.addSeparator()
                act_ren = QAction("Rename...", menu)
                act_ren.triggered.connect(lambda: self._rename(node_name))
                menu.addAction(act_ren)

                act_del = QAction("Delete Light", menu)
                act_del.triggered.connect(lambda: self._delete_light(node_name))
                menu.addAction(act_del)

            menu.addSeparator()

        if cat == "materials" and not node_name:
            act_new_g = QAction("New Group...", menu)
            act_new_g.triggered.connect(lambda: self._create_group())
            menu.addAction(act_new_g)
            if self._groups_data:
                act_exp = QAction("Expand All Groups", menu)
                act_exp.triggered.connect(lambda: self._set_all_groups_collapsed(False))
                menu.addAction(act_exp)
                act_col = QAction("Collapse All Groups", menu)
                act_col.triggered.connect(lambda: self._set_all_groups_collapsed(True))
                menu.addAction(act_col)
            menu.addSeparator()

        if cat != "lights":
            act_clean = QAction("Delete Unused Materials", menu)
            act_clean.triggered.connect(self._delete_unused)
            menu.addAction(act_clean)

        if menu.actions():
            gpos = self._list.mapToGlobal(pos)
            if hasattr(menu, "exec"):
                menu.exec(gpos)
            else:
                menu.exec_(gpos)

    def _assign(self, mat_name: str) -> None:
        if maya_bridge.assign_material_to_selection(mat_name):
            self.refresh()
            self.status_message.emit(f"Assigned {mat_name} to selection")
        else:
            self.status_message.emit("Select geometry in Maya viewport first")

    def _assign_sg(self, sg_name: str) -> None:
        if maya_bridge.assign_shading_group_to_selection(sg_name):
            self.refresh()
            self.status_message.emit(f"Assigned {sg_name} to selection")
        else:
            self.status_message.emit("Select geometry in Maya viewport first")

    def _select_assigned(self, mat_name: str) -> None:
        count = maya_bridge.select_objects_with_material(mat_name)
        self.status_message.emit(f"Selected {count} object(s) using {mat_name}")

    def _select_sg_members(self, sg_name: str) -> None:
        count = maya_bridge.select_objects_in_shading_group(sg_name)
        self.status_message.emit(f"Selected {count} object(s) in {sg_name}")

    def _select_in_maya(self, node_name: str) -> None:
        if maya_bridge.select_node_in_maya(node_name):
            self.status_message.emit(f"Selected {node_name} in Maya")
        else:
            self.status_message.emit(f"Could not select {node_name}")

    def _duplicate(self, mat_name: str) -> None:
        new_mat = maya_bridge.duplicate_material(mat_name)
        if new_mat:
            self.refresh()
            self.material_append_network_requested.emit(new_mat)
            self.status_message.emit(f"Duplicated {mat_name} -> {new_mat} (added to graph)")

    def _add_group_submenu(self, menu: QtWidgets.QMenu, target_names: list[str]) -> None:
        m_grp = menu.addMenu("Move to Group")
        act_new = QAction("Move to New Group...", m_grp)
        act_new.triggered.connect(lambda _=False, names=list(target_names): self._create_group(names))
        m_grp.addAction(act_new)
        if self._groups_data:
            m_grp.addSeparator()
            for g in self._groups_data:
                gid = g["id"]
                act = QAction(g["name"], m_grp)
                act.triggered.connect(
                    lambda _=False, names=list(target_names), _gid=gid: self._move_materials_to_group(names, _gid)
                )
                m_grp.addAction(act)
            target_set = set(target_names)
            in_any = any(target_set.intersection(g.get("items", [])) for g in self._groups_data)
            if in_any:
                m_grp.addSeparator()
                act_rm = QAction("Remove from Group", m_grp)
                act_rm.triggered.connect(
                    lambda _=False, names=list(target_names): self._move_materials_to_group(names, None)
                )
                m_grp.addAction(act_rm)

    def _rename(self, node_name: str) -> None:
        new_name, ok = QtWidgets.QInputDialog.getText(
            self, "Rename Node", "New name:", QtWidgets.QLineEdit.Normal, node_name
        )
        if ok and new_name.strip() and new_name.strip() != node_name:
            actual = maya_bridge.rename_node(node_name, new_name.strip())
            changed = False
            for g in self._groups_data:
                if node_name in g.get("items", []):
                    g["items"] = [actual if x == node_name else x for x in g["items"]]
                    changed = True
            if changed:
                self._save_groups()
            self.refresh()
            self.material_graph_requested.emit(actual)

    def _delete_many(self, names: list[str], is_lights: bool = False) -> None:
        if not names:
            return
        if is_lights:
            removed = sum(1 for n in names if maya_bridge.delete_light_node(n))
        else:
            removed = maya_bridge.delete_nodes(names)
        self.refresh()
        self.status_message.emit(f"Deleted {removed} item(s)")

    def _delete(self, node_name: str) -> None:
        maya_bridge.delete_nodes([node_name])
        self.refresh()
        self.status_message.emit(f"Deleted {node_name}")

    def _delete_light(self, light_shape: str) -> None:
        if maya_bridge.delete_light_node(light_shape):
            self.refresh()
            self.status_message.emit(f"Deleted light {light_shape}")

    def _delete_unused(self) -> None:
        removed = maya_bridge.delete_unused_materials()
        self.refresh()
        self.status_message.emit(f"Cleaned {removed} unused material(s)")
