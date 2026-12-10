import os
import json

from PySide6 import QtWidgets, QtGui, QtCore

from . import button_table


class ClickableLabel(QtWidgets.QLabel):
    clicked = QtCore.Signal(str)

    def __init__(self, width, height):
        super().__init__()
        self.setObjectName('ClickableLabel')

    def mousePressEvent(self, event):
        self.clicked.emit(self.objectName())
        super().mousePressEvent(event)


class SnippetViewer(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.icons = os.path.abspath(
            os.path.join(__file__, '..', '..', '..', '..', 'icons')
        )
        self.filter_text = ''
        self._init_ui()

    def _init_ui(self):
        self.layout = QtWidgets.QVBoxLayout(self)

        root = os.path.abspath(os.path.join(__file__, '..', '..', '..', '..'))
        icons = os.path.join(root, 'resources', 'icons')

        self.add_btn = QtWidgets.QPushButton()
        self.add_btn.setToolTip('Add New Snippet')
        self.add_btn.setIcon(QtGui.QIcon(os.path.join(icons, 'add.svg')))

        self.del_btn = QtWidgets.QPushButton()
        self.del_btn.setToolTip('Delete Selected Snippet')
        self.del_btn.setIcon(QtGui.QIcon(os.path.join(icons, 'delete.svg')))

        self.search_edit = QtWidgets.QLineEdit()
        self.search_edit.setPlaceholderText('Filter')
        self.search_edit.textChanged.connect(self.filter_snippets)

        self.clear_btn = ClickableLabel(35, 35)
        pixmap = QtGui.QIcon(
            os.path.join(icons, 'clear_filter.svg')
        ).pixmap(QtCore.QSize(64, 64))
        self.clear_btn.setPixmap(pixmap)
        self.clear_btn.clicked.connect(self.clear_btn_callback)

        btn_layout = QtWidgets.QHBoxLayout()
        btn_layout.addWidget(self.add_btn)
        btn_layout.addWidget(self.del_btn)

        search_layout = QtWidgets.QHBoxLayout()
        search_layout.addWidget(self.search_edit)
        search_layout.addWidget(self.clear_btn)

        self.table = button_table.ButtonTable()
        self.table.setStyleSheet(
            """
            QTableView
            {
                font-size: 15px;
            }
            QTableView::item
            {
                border-right: 0;
                border-left: 0;
                border-bottom: 0;
            }
            """
        )

        self.layout.addLayout(btn_layout)
        self.layout.addLayout(search_layout)
        self.layout.addSpacing(5)
        self.layout.addWidget(self.table)

    def filter_snippets(self):
        self.table.model.beginResetModel()

        regex = QtCore.QRegularExpression(
            self.search_edit.text(),
            QtCore.QRegularExpression.CaseInsensitiveOption
        )

        self.table.filter.setFilterRegularExpression(regex)

        self.table.model.endResetModel()

    def setEnabled(self, mode=True):
        self.add_btn.setEnabled(mode)
        self.del_btn.setEnabled(mode)
        self.search_edit.setEnabled(mode)
        self.table.setEnabled(mode)

    def clear_btn_callback(self):
        self.search_edit.setText('')
