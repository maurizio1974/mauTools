"""Modern Tab-key quick search popup with persistent history, favorites, and fuzzy matching."""

from __future__ import annotations

from typing import Callable

from .qt_compat import QtCore, QtGui, QtWidgets
from . import theme
from .history import NodeHistoryManager
from .node_catalog import NodeCatalog, NodeCatalogEntry


class _SearchRowWidget(QtWidgets.QWidget):
    """Custom row displaying category color pill, label, type, Recent badge, and favorite star."""

    def __init__(
        self,
        entry: NodeCatalogEntry,
        is_recent: bool,
        is_favorite: bool,
        on_toggle_fav: Callable[[str], None],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.node_type = entry.node_type
        self._on_toggle_fav = on_toggle_fav

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 6, 4)
        layout.setSpacing(8)

        # Category color pill
        pill = QtWidgets.QLabel()
        pill.setFixedSize(4, 24)
        pill.setStyleSheet(
            f"background-color: {theme.get_category_color(entry.category)}; border-radius: 2px;"
        )
        layout.addWidget(pill)

        # Label & node_type subtitle
        text_col = QtWidgets.QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)

        name_lbl = QtWidgets.QLabel(entry.label)
        name_lbl.setStyleSheet(f"color: {theme.TEXT_PRIMARY}; font-size: 12px; font-weight: 600; background: transparent;")
        text_col.addWidget(name_lbl)

        sub_lbl = QtWidgets.QLabel(f"{entry.node_type}  •  {entry.category}")
        sub_lbl.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 10px; background: transparent;")
        text_col.addWidget(sub_lbl)

        layout.addLayout(text_col, 1)

        if is_recent:
            badge = QtWidgets.QLabel("RECENT")
            badge.setFixedHeight(17)
            badge.setStyleSheet(
                "color: #FFFFFF; background-color: #4B89B8; "
                "border: 1px solid #63A3D4; border-radius: 4px; "
                "padding: 0px 5px; font-size: 9px; font-weight: 600;"
            )
            layout.addWidget(badge)

        self._fav_btn = QtWidgets.QPushButton("★" if is_favorite else "☆")
        self._fav_btn.setFixedSize(22, 22)
        self._fav_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self._fav_btn.setToolTip("Pin / Unpin Favorite")
        self._apply_fav_style(is_favorite)
        self._fav_btn.clicked.connect(self._clicked_fav)
        layout.addWidget(self._fav_btn)

    def _apply_fav_style(self, is_fav: bool) -> None:
        color = "#F5C542" if is_fav else "#9097A3"
        self._fav_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {color}; font-size: 13px; padding: 0px; }}"
            "QPushButton:hover { color: #FDE047; }"
        )

    def _clicked_fav(self) -> None:
        self._on_toggle_fav(self.node_type)


class TabSearchPopup(QtWidgets.QFrame):
    """Frameless floating search popup opened via Tab (or wire drop onto empty canvas)."""

    node_chosen = QtCore.Signal(str)

    def __init__(
        self,
        catalog: NodeCatalog,
        history: NodeHistoryManager,
        context_hint: str = "",
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        self.setFixedSize(370, 440)

        self._catalog = catalog
        self._history = history

        self.setStyleSheet(
            f"""
            TabSearchPopup {{
                background-color: #464646;
                border: 1px solid #6C6C6C;
                border-radius: 8px;
            }}
            """
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 8)
        root.setSpacing(6)

        if context_hint:
            hint_lbl = QtWidgets.QLabel(context_hint)
            hint_lbl.setStyleSheet(
                f"color: #FFFFFF; background-color: #4B89B8; "
                "border-radius: 4px; padding: 4px 8px; font-size: 11px; font-weight: 600;"
            )
            root.addWidget(hint_lbl)

        # Search bar
        search_row = QtWidgets.QHBoxLayout()
        search_row.setSpacing(6)
        self.search_edit = QtWidgets.QLineEdit()
        self.search_edit.setPlaceholderText("Search nodes (rsm, ass, vrm, sampler, file)...")
        self.search_edit.setStyleSheet(
            """
            QLineEdit {
                background-color: #353535;
                color: #F7F7F7;
                border: 1px solid #66C2FF;
                border-radius: 5px;
                padding: 6px 9px;
                font-size: 12px;
            }
            """
        )
        self.search_edit.installEventFilter(self)
        self.search_edit.textChanged.connect(self._refresh_results)
        search_row.addWidget(self.search_edit, 1)

        clear_hist_btn = QtWidgets.QPushButton("Clear")
        clear_hist_btn.setToolTip("Clear Recent History")
        clear_hist_btn.setFixedHeight(32)
        clear_hist_btn.clicked.connect(self._clear_history)
        search_row.addWidget(clear_hist_btn)
        root.addLayout(search_row)

        self.list_widget = QtWidgets.QListWidget()
        self.list_widget.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.list_widget.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.list_widget.setStyleSheet(
            """
            QListWidget {
                background-color: #383838;
                border: 1px solid #5E5E5E;
                border-radius: 6px;
                padding: 4px;
            }
            QListWidget::item {
                border-radius: 5px;
                padding: 0px;
                margin: 1px 0px;
            }
            QListWidget::item:selected {
                background-color: #4B89B8;
            }
            QListWidget::item:hover:!selected {
                background-color: #484848;
            }
            """
        )
        self.list_widget.itemActivated.connect(self._accept_item)
        self.list_widget.itemClicked.connect(self._accept_item)
        root.addWidget(self.list_widget, 1)

        footer = QtWidgets.QLabel("↑↓ Navigate   •   Enter Create   •   ★ Pin   •   Esc Close")
        footer.setAlignment(QtCore.Qt.AlignCenter)
        footer.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 10px; background: transparent;")
        root.addWidget(footer)

        self._refresh_results("")
        self.search_edit.setFocus()

        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def _remove_app_filter(self) -> None:
        app = QtWidgets.QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass

    def hideEvent(self, event) -> None:
        self._remove_app_filter()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._remove_app_filter()
        super().closeEvent(event)

    def _clear_history(self) -> None:
        self._history.clear_history()
        self._refresh_results(self.search_edit.text())

    def _toggle_favorite(self, node_type: str) -> None:
        self._history.toggle_favorite(node_type)
        self._refresh_results(self.search_edit.text())

    def _add_section_header(self, title: str) -> None:
        item = QtWidgets.QListWidgetItem(title)
        item.setFlags(QtCore.Qt.NoItemFlags)
        item.setSizeHint(QtCore.QSize(0, 22))
        item.setForeground(QtGui.QColor(theme.TEXT_SECONDARY))
        font = QtGui.QFont("Segoe UI", 9, QtGui.QFont.Bold)
        item.setFont(font)
        self.list_widget.addItem(item)

    def _add_entry_row(self, entry: NodeCatalogEntry, is_recent: bool, is_fav: bool) -> None:
        item = QtWidgets.QListWidgetItem()
        item.setData(QtCore.Qt.UserRole, entry.node_type)
        item.setSizeHint(QtCore.QSize(0, 42))
        row = _SearchRowWidget(entry, is_recent=is_recent, is_favorite=is_fav, on_toggle_fav=self._toggle_favorite)
        self.list_widget.addItem(item)
        self.list_widget.setItemWidget(item, row)

    def _refresh_results(self, query: str) -> None:
        self.list_widget.clear()
        recent_list = self._history.get_recent(limit=10)
        recent_set = set(recent_list)
        fav_list = self._history.get_favorites()
        fav_set = set(fav_list)

        q = query.strip()
        if not q:
            if recent_list:
                self._add_section_header("  RECENTLY USED")
                for nt in recent_list:
                    entry = self._catalog.get_entry(nt)
                    if entry:
                        self._add_entry_row(entry, is_recent=True, is_fav=(nt in fav_set))

            fav_entries = [
                self._catalog.get_entry(nt)
                for nt in fav_list
                if nt not in recent_set and self._catalog.get_entry(nt) is not None
            ]
            if fav_entries:
                self._add_section_header("  FAVORITES")
                for entry in fav_entries:
                    if entry:
                        self._add_entry_row(entry, is_recent=False, is_fav=True)

            if not recent_list and not fav_entries:
                self._add_section_header("  SUGGESTED NODES")
                for entry in self._catalog.search("", limit=15):
                    self._add_entry_row(entry, is_recent=False, is_fav=False)
        else:
            matches = self._catalog.search(q, recent=recent_list, favorites=fav_set, limit=30)
            if not matches:
                self._add_section_header("  No matching Maya / Redshift nodes")
            else:
                self._add_section_header(f"  MATCHES ({len(matches)})")
                for entry in matches:
                    self._add_entry_row(
                        entry,
                        is_recent=(entry.node_type in recent_set),
                        is_fav=(entry.node_type in fav_set),
                    )

        self._select_first_selectable()

    def _select_first_selectable(self) -> None:
        for idx in range(self.list_widget.count()):
            item = self.list_widget.item(idx)
            if item and (item.flags() & QtCore.Qt.ItemIsSelectable):
                self.list_widget.setCurrentRow(idx)
                return

    def _move_selection(self, step: int) -> None:
        count = self.list_widget.count()
        if count == 0:
            return
        row = self.list_widget.currentRow()
        for _ in range(count):
            row = (row + step) % count
            item = self.list_widget.item(row)
            if item and (item.flags() & QtCore.Qt.ItemIsSelectable):
                self.list_widget.setCurrentRow(row)
                self.list_widget.scrollToItem(item)
                return

    def _accept_current(self) -> None:
        item = self.list_widget.currentItem()
        if item is not None:
            self._accept_item(item)

    def _accept_item(self, item: QtWidgets.QListWidgetItem) -> None:
        node_type = item.data(QtCore.Qt.UserRole)
        if node_type:
            self.node_chosen.emit(str(node_type))
            self.close()

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if etype == QtCore.QEvent.MouseButtonPress and self.isVisible():
            gpos = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
            if not self.frameGeometry().contains(gpos):
                self.close()
                return False
        if obj is self.search_edit and etype == QtCore.QEvent.KeyPress:
            key = event.key()
            if key == QtCore.Qt.Key_Down:
                self._move_selection(1)
                return True
            if key == QtCore.Qt.Key_Up:
                self._move_selection(-1)
                return True
            if key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                self._accept_current()
                return True
            if key in (QtCore.Qt.Key_Escape, QtCore.Qt.Key_Tab):
                self.close()
                return True
        return super().eventFilter(obj, event)
