import hou
import os
import re
import sys
import subprocess

from PySide6 import QtWidgets, QtCore, QtGui

# ── keep a persistent reference so Houdini doesn't GC the window ─────────────
_win_ref = None


# ── Path parsing ──────────────────────────────────────────────────────────────

def parse_bnd_for_usd_files(bnd_path):
    bnd_dir = os.path.dirname(os.path.abspath(bnd_path))
    usd_files = []
    with open(bnd_path, 'r') as f:
        content = f.read()
    tokens = re.findall(r'@([^\s"\'<>,;]+\.usd[aczACZ]?)', content, re.IGNORECASE)
    for token in tokens:
        token = token.strip()
        full_path = token if os.path.isabs(token) else os.path.join(bnd_dir, token)
        full_path = os.path.normpath(full_path)
        if full_path not in usd_files:
            usd_files.append(full_path)
    return usd_files


def extract_payload_paths(usda_path):
    base_dir = os.path.dirname(os.path.abspath(usda_path))
    paths = []
    with open(usda_path, 'r') as f:
        content = f.read()
    tokens = re.findall(r'payload\s*=\s*@([^@]+)@', content)
    for token in tokens:
        token = token.strip()
        full_path = token if os.path.isabs(token) else os.path.join(base_dir, token)
        full_path = os.path.normpath(full_path)
        paths.append(full_path)
    return paths


def build_traversal_tree(usd_path, visited=None):
    if visited is None:
        visited = set()
    node = {
        'path': usd_path,
        'exists': os.path.isfile(usd_path),
        'is_usdc': usd_path.lower().endswith('.usdc'),
        'children': []
    }
    if usd_path in visited or not node['exists'] or node['is_usdc']:
        return node
    visited.add(usd_path)
    for p in extract_payload_paths(usd_path):
        node['children'].append(build_traversal_tree(p, visited))
    return node


# ── System helpers ────────────────────────────────────────────────────────────

def open_in_sublime(path):
    candidates = ['subl', '/opt/sublime_text/sublime_text', '/usr/bin/subl', '/usr/local/bin/subl']
    for cmd in candidates:
        try:
            subprocess.Popen([cmd, path])
            return
        except FileNotFoundError:
            continue
    QtWidgets.QMessageBox.warning(
        None, "Sublime Text",
        "Could not find Sublime Text.\n"
        "Make sure it is installed and 'subl' is in your PATH."
    )


def open_directory(path):
    directory = path if os.path.isdir(path) else os.path.dirname(path)
    subprocess.Popen(['xdg-open', directory])


# ── Colors & sizes ────────────────────────────────────────────────────────────

BG          = "#1c1c28"
ROW_BG      = "#21212f"
ROW_HOVER   = "#2c2c46"
ROW_SEL     = "#33335a"
BORDER      = "#3c3c58"

C_USDC      = "#3dffa0"   # bright mint  → final .usdc
C_USDA      = "#aab4ff"   # periwinkle   → .usda chain
C_WARN      = "#ff7070"   # red          → missing
C_BND       = "#ffcc77"   # gold         → bundle root
C_TEXT      = "#f2f2ff"   # near-white   → primary text
C_PATH      = "#b0b0cc"   # medium       → full path column
C_DIM       = "#6868a0"   # muted        → labels / status

FS_HEADER   = 18   # dialog title
FS_SUB      = 15   # subtitle / status
FS_TREE     = 15   # all tree rows
FS_BTN      = 14   # buttons
FONT        = "Courier New"


# ── Open-in-Sublime button ────────────────────────────────────────────────────

class OpenFileButton(QtWidgets.QPushButton):
    def __init__(self, path, parent=None):
        super().__init__("✎", parent)
        self._path = path
        self.setToolTip(f"Open in Sublime Text:\n{path}")
        self.setFixedSize(26, 26)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.setStyleSheet(f"""
            QPushButton {{
                background: #2a2a42;
                color: {C_USDA};
                border: 1px solid #484870;
                border-radius: 4px;
                font-size: {FS_TREE}px;
                font-family: "{FONT}";
                padding: 0;
            }}
            QPushButton:hover {{
                background: {ROW_HOVER};
                border-color: {C_USDA};
                color: #ffffff;
            }}
            QPushButton:pressed {{ background: #1a1a2c; }}
        """)
        self.clicked.connect(self._open)

    def _open(self):
        open_in_sublime(self._path)


# ── Tree widget ───────────────────────────────────────────────────────────────

class BundleTree(QtWidgets.QTreeWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        # col 0 = open-btn | col 1 = filename | col 2 = full path
        self.setColumnCount(3)
        self.setHeaderLabels(["", "File", "Full Path"])
        h = self.header()
        h.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Fixed)
        h.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Stretch)
        h.setMinimumSectionSize(0)
        self.setColumnWidth(0, 34)
        self.setIndentation(26)
        self.setAnimated(True)
        self.setExpandsOnDoubleClick(True)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)

        # ── mouse tracking must be on the VIEWPORT, not the widget itself ──
        self.viewport().setMouseTracking(True)
        self.viewport().installEventFilter(self)

        # right-click menu
        self.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)

        self._hovered = None

    # ── event filter on viewport catches hover ────────────────────────────────
    def eventFilter(self, obj, event):
        if obj is self.viewport():
            if event.type() == QtCore.QEvent.Type.MouseMove:
                item = self.itemAt(event.pos())
                if item is not self._hovered:
                    if self._hovered:
                        self._set_bg(self._hovered, None)
                    self._hovered = item
                    if item:
                        self._set_bg(item, QtGui.QColor(ROW_HOVER))
            elif event.type() == QtCore.QEvent.Type.Leave:
                if self._hovered:
                    self._set_bg(self._hovered, None)
                    self._hovered = None
        return super().eventFilter(obj, event)

    def _set_bg(self, item, color):
        brush = QtGui.QBrush(color) if color else QtGui.QBrush()
        for col in range(self.columnCount()):
            item.setBackground(col, brush)

    # ── right-click context menu ──────────────────────────────────────────────
    def _context_menu(self, pos):
        item = self.itemAt(pos)
        if not item:
            return
        nd = item.data(0, QtCore.Qt.ItemDataRole.UserRole)
        if not nd:
            return
        path = nd['path']

        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet(f"""
            QMenu {{
                background: #22223c;
                color: {C_TEXT};
                border: 1px solid {BORDER};
                border-radius: 6px;
                padding: 4px;
                font-family: "{FONT}";
                font-size: {FS_BTN}px;
            }}
            QMenu::item {{
                padding: 8px 22px 8px 14px;
                border-radius: 4px;
            }}
            QMenu::item:selected {{
                background: {ROW_HOVER};
                color: {C_USDA};
            }}
            QMenu::separator {{
                height: 1px;
                background: {BORDER};
                margin: 4px 8px;
            }}
        """)

        if not nd['is_usdc'] and nd['exists']:
            act_subl = menu.addAction("✎   Open in Sublime Text")
            act_subl.triggered.connect(lambda checked=False, p=path: open_in_sublime(p))
            menu.addSeparator()

        act_dir = menu.addAction("📂   Open Containing Directory")
        act_dir.triggered.connect(lambda checked=False, p=path: open_directory(p))

        menu.addSeparator()

        act_copy = menu.addAction("⎘   Copy Full Path")
        act_copy.triggered.connect(lambda checked=False, p=path: QtWidgets.QApplication.clipboard().setText(p))

        menu.exec(self.viewport().mapToGlobal(pos))

    # ── build tree items ──────────────────────────────────────────────────────
    def add_path_item(self, node_data, parent_item=None):
        path    = node_data['path']
        exists  = node_data['exists']
        is_usdc = node_data['is_usdc']
        label   = os.path.basename(path)

        item = QtWidgets.QTreeWidgetItem(
            parent_item if parent_item else self
        )

        font_n = QtGui.QFont(FONT, FS_TREE)
        font_b = QtGui.QFont(FONT, FS_TREE)
        font_b.setBold(True)

        # col 1 — filename
        if not exists:
            item.setText(1, label + "   ✗ not found")
            item.setForeground(1, QtGui.QColor(C_WARN))
            item.setFont(1, font_n)
        elif is_usdc:
            item.setText(1, label)
            item.setForeground(1, QtGui.QColor(C_USDC))
            item.setFont(1, font_b)
        else:
            item.setText(1, label)
            item.setForeground(1, QtGui.QColor(C_USDA))
            item.setFont(1, font_n)

        item.setToolTip(1, path)

        # col 2 — full path
        item.setText(2, path)
        item.setForeground(2, QtGui.QColor(C_PATH))
        item.setFont(2, QtGui.QFont(FONT, FS_TREE))
        item.setToolTip(2, path)

        # store payload data for context menu
        item.setData(0, QtCore.Qt.ItemDataRole.UserRole, node_data)

        item.setExpanded(True)

        # col 0 — open button for .usda only
        if not is_usdc and exists:
            btn = OpenFileButton(path)
            self.setItemWidget(item, 0, btn)

        for child in node_data.get('children', []):
            self.add_path_item(child, item)

        return item


# ── Main dialog ───────────────────────────────────────────────────────────────

class AnimBundleUI(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Anim Bundle Resolver")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.resize(1200, 720)
        self._build_ui()
        self._apply_style()

    def _build_ui(self):
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 16)
        root.setSpacing(14)

        # title
        title = QtWidgets.QLabel("ANIM BUNDLE RESOLVER")
        tf = QtGui.QFont(FONT, FS_HEADER)
        tf.setBold(True)
        title.setFont(tf)
        title.setStyleSheet(f"color: {C_TEXT}; letter-spacing: 5px;")
        root.addWidget(title)

        # subtitle
        sub = QtWidgets.QLabel(
            "Traces payload chains: .bnd → .usda → … → .usdc   |   "
            "✎ button or right-click to open in Sublime / show directory"
        )
        sf = QtGui.QFont(FONT, FS_SUB)
        sub.setFont(sf)
        sub.setStyleSheet(f"color: {C_PATH};")
        root.addWidget(sub)

        sep = QtWidgets.QFrame()
        sep.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {BORDER};")
        root.addWidget(sep)

        # tree
        self.tree = BundleTree()
        root.addWidget(self.tree)

        # status
        self.status = QtWidgets.QLabel("Select a bundle_importer node and click Refresh.")
        sf2 = QtGui.QFont(FONT, FS_SUB)
        self.status.setFont(sf2)
        self.status.setStyleSheet(f"color: {C_PATH};")
        root.addWidget(self.status)

        sep2 = QtWidgets.QFrame()
        sep2.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        sep2.setStyleSheet(f"color: {BORDER};")
        root.addWidget(sep2)

        # buttons
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setSpacing(10)

        self.btn_refresh  = QtWidgets.QPushButton("⟳   Refresh from Selection")
        self.btn_expand   = QtWidgets.QPushButton("Expand All")
        self.btn_collapse = QtWidgets.QPushButton("Collapse All")
        self.btn_copy     = QtWidgets.QPushButton("Copy Selected Path")

        self.btn_refresh.clicked.connect(self.populate)
        self.btn_expand.clicked.connect(self.tree.expandAll)
        self.btn_collapse.clicked.connect(self.tree.collapseAll)
        self.btn_copy.clicked.connect(self._copy_selected)

        for btn in (self.btn_refresh, self.btn_expand, self.btn_collapse, self.btn_copy):
            btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            btn_row.addWidget(btn)

        btn_row.addStretch()
        root.addLayout(btn_row)

    def _apply_style(self):
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {BG};
            }}
            QWidget {{
                background-color: {BG};
                color: {C_TEXT};
                font-family: "{FONT}";
                font-size: {FS_BTN}px;
            }}
            QTreeWidget {{
                background-color: {ROW_BG};
                alternate-background-color: {ROW_BG};
                border: 1px solid {BORDER};
                border-radius: 6px;
                outline: none;
                show-decoration-selected: 1;
                font-size: {FS_TREE}px;
            }}
            QTreeWidget::item {{
                padding-top: 7px;
                padding-bottom: 7px;
                border-bottom: 1px solid #2c2c40;
                min-height: 32px;
            }}
            QTreeWidget::item:selected {{
                background-color: {ROW_SEL};
                color: {C_TEXT};
            }}
            QTreeWidget::item:hover {{
                background-color: {ROW_HOVER};
            }}
            QTreeWidget::branch {{
                background-color: {ROW_BG};
            }}
            QTreeWidget::branch:has-children:closed {{
                image: none;
            }}
            QTreeWidget::branch:has-children:open {{
                image: none;
            }}
            QHeaderView::section {{
                background-color: #1a1a28;
                color: {C_DIM};
                border: none;
                border-bottom: 1px solid {BORDER};
                padding: 8px 10px;
                font-size: {FS_SUB}px;
                letter-spacing: 1px;
                font-family: "{FONT}";
            }}
            QPushButton {{
                background-color: #28283c;
                color: {C_TEXT};
                border: 1px solid {BORDER};
                border-radius: 5px;
                padding: 8px 20px;
                font-family: "{FONT}";
                font-size: {FS_BTN}px;
            }}
            QPushButton:hover {{
                background-color: {ROW_HOVER};
                border-color: {C_USDA};
                color: {C_USDA};
            }}
            QPushButton:pressed {{
                background-color: #1a1a2c;
            }}
            QScrollBar:vertical {{
                background: {ROW_BG};
                width: 9px;
                border-radius: 4px;
            }}
            QScrollBar::handle:vertical {{
                background: {BORDER};
                border-radius: 4px;
                min-height: 24px;
            }}
            QScrollBar::add-line:vertical,
            QScrollBar::sub-line:vertical {{ height: 0px; }}
        """)

    def populate(self):
        self.tree.clear()
        self.tree._hovered = None

        nodes = hou.selectedNodes()
        if not nodes:
            self.status.setText("⚠   No node selected — select a bundle_importer in Houdini first.")
            return

        count_bnd = count_usdc = 0

        for node in nodes:
            if 'bundle_importer' not in node.type().name():
                continue

            bnd_path = node.parm('bnd_path1').eval()
            count_bnd += 1

            # bundle root row
            root_item = QtWidgets.QTreeWidgetItem(self.tree)
            root_item.setText(1, f"⬡   {node.name()}")
            root_item.setText(2, bnd_path)
            root_item.setForeground(1, QtGui.QColor(C_BND))
            root_item.setForeground(2, QtGui.QColor(C_PATH))
            rf = QtGui.QFont(FONT, FS_TREE)
            rf.setBold(True)
            root_item.setFont(1, rf)
            root_item.setFont(2, QtGui.QFont(FONT, FS_TREE))
            root_item.setExpanded(True)

            usd_files = parse_bnd_for_usd_files(bnd_path)
            if not usd_files:
                empty = QtWidgets.QTreeWidgetItem(root_item)
                empty.setText(1, "no USD files found in bundle")
                empty.setForeground(1, QtGui.QColor(C_WARN))
                empty.setFont(1, QtGui.QFont(FONT, FS_TREE))
                continue

            for usd_path in usd_files:
                tree_data = build_traversal_tree(usd_path)
                self.tree.add_path_item(tree_data, root_item)
                count_usdc += self._count_usdc(tree_data)

        if count_bnd == 0:
            self.status.setText("⚠   Selected node is not a bundle_importer.")
        else:
            self.status.setText(
                f"✔   {count_bnd} bundle(s) parsed   ·   {count_usdc} .usdc file(s) resolved"
            )

    def _count_usdc(self, nd):
        if nd['is_usdc'] and nd['exists']:
            return 1
        return sum(self._count_usdc(c) for c in nd.get('children', []))

    def _copy_selected(self):
        item = self.tree.currentItem()
        if not item:
            self.status.setText("⚠   Select an item first.")
            return
        nd = item.data(0, QtCore.Qt.ItemDataRole.UserRole)
        path = nd['path'] if nd else item.text(2)
        if path:
            QtWidgets.QApplication.clipboard().setText(path)
            self.status.setText(f"Copied: {path}")
        else:
            self.status.setText("⚠   Nothing to copy.")


# ── Launch — store in hou.session to survive GC ──────────────────────────────

def show_anim_bundle_ui():
    global _win_ref
    if _win_ref is not None:
        try:
            _win_ref.raise_()
            _win_ref.activateWindow()
            _win_ref.populate()
            return
        except RuntimeError:
            _win_ref = None

    win = AnimBundleUI(hou.ui.mainQtWindow())
    # store on hou.session so Python never GC's it
    hou.session.anim_bundle_ui = win
    _win_ref = win
    win.populate()
    win.show()
    win.raise_()


show_anim_bundle_ui()