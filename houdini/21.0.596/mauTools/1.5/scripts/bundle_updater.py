"""
bundle_importer_layer_update_ui.py

Finds the network you are currently viewing in Houdini, searches it
(recursively) for every node of type:

    fbf.pipeline.pipe::bundle_importer::1.9

and pops up a small multiselect UI listing them. Selected nodes get
their "layer_update1" button parm pressed (if it exists).

Run from Houdini's Python Shell, a Shelf Tool, or the Source Editor.
"""

import hou

try:
    from PySide2 import QtWidgets, QtCore
except ImportError:
    from PySide6 import QtWidgets, QtCore

TARGET_TYPE_NAME = "fbf.pipeline.pipe::bundle_importer::1.9"
UPDATE_PARM_NAME = "layer_update1"


# ---------------------------------------------------------------------------
# 1. Figure out "the network we are into" - i.e. the node whose contents are
#    currently shown in the active Network Editor pane.
# ---------------------------------------------------------------------------
def get_current_network_node():
    """
    Returns the hou.Node whose children are currently displayed in the
    active Network Editor pane. Falls back to /obj if none is found
    (e.g. running headless).
    """
    desktop = hou.ui.curDesktop()
    if desktop is not None:
        # Prefer the pane currently under the mouse / most recently focused
        for pane_tab in desktop.paneTabs():
            if pane_tab.type() == hou.paneTabType.NetworkEditor:
                if pane_tab.isCurrentTab():
                    return pane_tab.pwd()
        # No pane flagged "current" - just grab the first NetworkEditor found
        for pane_tab in desktop.paneTabs():
            if pane_tab.type() == hou.paneTabType.NetworkEditor:
                return pane_tab.pwd()

    hou.ui.setStatusMessage(
        "No active Network Editor pane found, defaulting to /obj",
        severity=hou.severityType.Warning,
    )
    return hou.node("/obj")


# ---------------------------------------------------------------------------
# 2. Recursively collect every node of the target type under a root node.
# ---------------------------------------------------------------------------
def find_bundle_importer_nodes(root_node, type_name=TARGET_TYPE_NAME):
    matches = []
    if root_node is None:
        return matches

    def _walk(node):
        for child in node.children():
            if child.type().name() == type_name:
                matches.append(child)
            # keep descending even into matched nodes, in case of nesting
            _walk(child)

    _walk(root_node)
    return matches


# ---------------------------------------------------------------------------
# 3. Push layer_update1 on a node, if the parm/button exists.
# ---------------------------------------------------------------------------
def press_layer_update(node, parm_name=UPDATE_PARM_NAME):
    """
    Returns a (success: bool, message: str) tuple.
    """
    parm = node.parm(parm_name)
    if parm is None:
        return False, "'{}' has no '{}' parm.".format(node.path(), parm_name)

    try:
        parm.pressButton()
        return True, "Pressed '{}' on '{}'.".format(parm_name, node.path())
    except hou.OperationFailed as exc:
        return False, "Failed to press '{}' on '{}': {}".format(
            parm_name, node.path(), exc
        )


# ---------------------------------------------------------------------------
# 4. Small multiselect UI
# ---------------------------------------------------------------------------
class BundleImporterUpdateDialog(QtWidgets.QDialog):
    def __init__(self, root_node, nodes, parent=None):
        super(BundleImporterUpdateDialog, self).__init__(parent)
        self.root_node = root_node
        self.nodes = nodes

        self.setWindowTitle("Bundle Importer - layer_update1")
        self.resize(520, 420)

        layout = QtWidgets.QVBoxLayout(self)

        header = QtWidgets.QLabel(
            "Network: {}\nType: {}\nFound: {} node(s)".format(
                root_node.path() if root_node else "<none>",
                TARGET_TYPE_NAME,
                len(nodes),
            )
        )
        header.setWordWrap(True)
        layout.addWidget(header)

        self.list_widget = QtWidgets.QListWidget()
        self.list_widget.setSelectionMode(
            QtWidgets.QAbstractItemView.ExtendedSelection
        )
        for node in nodes:
            has_button = node.parm(UPDATE_PARM_NAME) is not None
            label = node.path()
            if not has_button:
                label += "   [no {} parm]".format(UPDATE_PARM_NAME)
            item = QtWidgets.QListWidgetItem(label)
            item.setData(QtCore.Qt.UserRole, node.path())
            if not has_button:
                item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEnabled)
            self.list_widget.addItem(item)
        layout.addWidget(self.list_widget)

        btn_row = QtWidgets.QHBoxLayout()

        self.select_all_btn = QtWidgets.QPushButton("Select All")
        self.select_all_btn.clicked.connect(self.list_widget.selectAll)
        btn_row.addWidget(self.select_all_btn)

        self.clear_sel_btn = QtWidgets.QPushButton("Clear Selection")
        self.clear_sel_btn.clicked.connect(self.list_widget.clearSelection)
        btn_row.addWidget(self.clear_sel_btn)

        btn_row.addStretch()

        self.update_btn = QtWidgets.QPushButton("Update Selected")
        self.update_btn.clicked.connect(self.update_selected)
        btn_row.addWidget(self.update_btn)

        self.close_btn = QtWidgets.QPushButton("Close")
        self.close_btn.clicked.connect(self.close)
        btn_row.addWidget(self.close_btn)

        layout.addLayout(btn_row)

        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(120)
        layout.addWidget(self.log)

    def update_selected(self):
        selected_items = self.list_widget.selectedItems()
        if not selected_items:
            self.log.appendPlainText("Nothing selected.")
            return

        for item in selected_items:
            path = item.data(QtCore.Qt.UserRole)
            node = hou.node(path)
            if node is None:
                self.log.appendPlainText("Node no longer exists: {}".format(path))
                continue
            success, message = press_layer_update(node)
            self.log.appendPlainText(message)


# ---------------------------------------------------------------------------
# 5. Entry point
# ---------------------------------------------------------------------------
def main():
    network_root = get_current_network_node()
    nodes = find_bundle_importer_nodes(network_root)

    dialog = BundleImporterUpdateDialog(network_root, nodes, parent=hou.qt.mainWindow())
    dialog.show()
    return dialog


main()