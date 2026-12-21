"""Searchable +Port attribute picker popup for exposing extra attributes on a NodeItem."""

from __future__ import annotations

from typing import Callable

from .qt_compat import QtCore, QtGui, QtWidgets
from . import theme
from .node_catalog import AE_PORT_RANK, NodeCatalog, PortSpec, port_compatibility_tier


class PortPickerPopup(QtWidgets.QFrame):
    """Popup allowing the user to toggle any Maya attribute visible on a node card."""

    def __init__(
        self,
        catalog: NodeCatalog,
        node_type: str,
        exposed_in: set[str],
        exposed_out: set[str],
        on_toggle_port: Callable[[str, str, bool], None],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        self.setFixedSize(290, 360)

        self._on_toggle_port = on_toggle_port
        self._exposed_in = set(exposed_in)
        self._exposed_out = set(exposed_out)

        all_in, all_out = catalog.get_all_connectable_attrs(node_type)
        self._all_specs: list[PortSpec] = list(all_out) + list(all_in)

        self.setStyleSheet(
            f"""
            PortPickerPopup {{
                background-color: #464646;
                border: 1px solid #6C6C6C;
                border-radius: 8px;
            }}
            """
        )

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        title = QtWidgets.QLabel(f"Expose Ports — {node_type}")
        title.setStyleSheet(f"color: {theme.TEXT_PRIMARY}; font-weight: 600; font-size: 12px;")
        layout.addWidget(title)

        self._filter_edit = QtWidgets.QLineEdit()
        self._filter_edit.setPlaceholderText("Filter attributes...")
        self._filter_edit.textChanged.connect(self._populate)
        layout.addWidget(self._filter_edit)

        self._list = QtWidgets.QListWidget()
        self._list.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self._list.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self._list, 1)

        self._populate("")
        self._filter_edit.setFocus()

    def _populate(self, query: str) -> None:
        q = query.strip().lower()
        self._list.blockSignals(True)
        self._list.clear()

        for spec in self._all_specs:
            if q and q not in spec.name.lower():
                continue
            prefix = "OUT" if spec.direction == "out" else "IN"
            item = QtWidgets.QListWidgetItem(f"[{prefix}] {spec.name}  ({spec.data_type})")
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            is_checked = (
                spec.name in self._exposed_out if spec.direction == "out" else spec.name in self._exposed_in
            )
            item.setCheckState(QtCore.Qt.Checked if is_checked else QtCore.Qt.Unchecked)
            item.setData(QtCore.Qt.UserRole, (spec.name, spec.direction))
            item.setForeground(QtGui.QColor(theme.get_port_color(spec.data_type)))
            self._list.addItem(item)

        self._list.blockSignals(False)

    def _on_item_changed(self, item: QtWidgets.QListWidgetItem) -> None:
        data = item.data(QtCore.Qt.UserRole)
        if not data:
            return
        attr_name, direction = data
        checked = item.checkState() == QtCore.Qt.Checked
        if direction == "out":
            self._exposed_out.add(attr_name) if checked else self._exposed_out.discard(attr_name)
        else:
            self._exposed_in.add(attr_name) if checked else self._exposed_in.discard(attr_name)
        self._on_toggle_port(attr_name, direction, checked)


class OtherAttrPickerPopup(QtWidgets.QFrame):
    """Maya Hypershade-style 'Other...' popup for choosing any hidden input/output attribute."""

    def __init__(
        self,
        catalog: NodeCatalog,
        node_name: str,
        node_type: str,
        direction: str,
        source_data_type: str | None,
        exposed_attrs: set[str],
        on_choose_attr: Callable[[str], None],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        self.setFixedSize(310, 390)

        self._on_choose_attr = on_choose_attr
        self._exposed = set(exposed_attrs)
        self._source_data_type = source_data_type

        all_in, all_out = catalog.get_all_connectable_attrs(node_type)
        base_specs = list(all_in) if direction == "in" else list(all_out)

        # Build flat searchable entries (top-level + compound children)
        flat_specs: list[tuple[PortSpec, bool]] = []
        for spec in base_specs:
            flat_specs.append((spec, False))
            for ch in spec.children:
                flat_specs.append((ch, True))

        ae_rank = AE_PORT_RANK.get(node_type, {})
        if source_data_type:
            def _sort_key(pair: tuple[PortSpec, bool]) -> tuple[int, int, int, str]:
                spec, is_child = pair
                tier = port_compatibility_tier(source_data_type, spec.data_type)
                rank = tier if tier is not None else 9
                ae_key = spec.parent_name if is_child else spec.name
                return (rank, 1 if is_child else 0, ae_rank.get(ae_key, 100000), spec.name.lower())

            flat_specs.sort(key=_sort_key)
        elif ae_rank:
            def _ae_sort_key(pair: tuple[PortSpec, bool]) -> tuple[int, int, str]:
                spec, is_child = pair
                ae_key = spec.parent_name if is_child else spec.name
                return (ae_rank.get(ae_key, 100000), 1 if is_child else 0, spec.name.lower())

            flat_specs.sort(key=_ae_sort_key)

        self._specs = flat_specs

        self.setStyleSheet(
            """
            OtherAttrPickerPopup {
                background-color: #464646;
                border: 1px solid #727272;
                border-radius: 8px;
            }
            """
        )

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        dir_label = "Inputs" if direction == "in" else "Outputs"
        title = QtWidgets.QLabel(f"Other {dir_label} — {node_name}")
        title.setStyleSheet(f"color: {theme.TEXT_PRIMARY}; font-weight: 600; font-size: 12px;")
        layout.addWidget(title)

        self._filter_edit = QtWidgets.QLineEdit()
        self._filter_edit.setPlaceholderText("Search hidden / other attributes...")
        self._filter_edit.textChanged.connect(self._populate)
        self._filter_edit.returnPressed.connect(self._choose_current)
        layout.addWidget(self._filter_edit)

        self._list = QtWidgets.QListWidget()
        self._list.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self._list.itemClicked.connect(self._on_item_activated)
        self._list.itemActivated.connect(self._on_item_activated)
        layout.addWidget(self._list, 1)

        hint = QtWidgets.QLabel("Click an attribute or press Enter to connect & expose")
        hint.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 10px;")
        layout.addWidget(hint)

        self._populate("")
        self._filter_edit.setFocus()

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event.key() == QtCore.Qt.Key_Escape:
            self.close()
            event.accept()
            return
        if event.key() in (QtCore.Qt.Key_Down, QtCore.Qt.Key_Up) and self._list.count() > 0:
            row = self._list.currentRow()
            step = 1 if event.key() == QtCore.Qt.Key_Down else -1
            self._list.setCurrentRow(max(0, min(self._list.count() - 1, row + step)))
            event.accept()
            return
        super().keyPressEvent(event)

    def _populate(self, query: str) -> None:
        q = query.strip().lower()
        self._list.clear()

        for spec, is_child in self._specs:
            # Show child sub-channels only when searching or if compatible when filtering
            if is_child and not q:
                continue
            if q and q not in spec.name.lower() and q not in spec.parent_name.lower():
                continue

            compat = (
                port_compatibility_tier(self._source_data_type, spec.data_type)
                if self._source_data_type
                else 0
            )
            if self._source_data_type and compat is None and not q:
                continue

            prefix = "  └ " if is_child else ""
            suffix = " [+]" if spec.children else ""
            shown_tag = " · shown" if spec.name in self._exposed else ""
            item = QtWidgets.QListWidgetItem(
                f"{prefix}{spec.name}{suffix}  ({spec.data_type}){shown_tag}"
            )
            item.setData(QtCore.Qt.UserRole, spec.name)
            color = QtGui.QColor(theme.get_port_color(spec.data_type))
            if compat is None:
                color.setAlpha(135)
            item.setForeground(color)
            self._list.addItem(item)

        if self._list.count() > 0:
            self._list.setCurrentRow(0)

    def _choose_current(self) -> None:
        item = self._list.currentItem()
        if item is not None:
            self._on_item_activated(item)

    def _on_item_activated(self, item: QtWidgets.QListWidgetItem) -> None:
        attr_name = item.data(QtCore.Qt.UserRole)
        if not attr_name:
            return
        cb = self._on_choose_attr
        self.close()
        cb(str(attr_name))
