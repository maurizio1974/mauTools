"""Main StormShade window assembling MaterialPanel, Multi-Tab GraphView, and QuickInspector."""

from __future__ import annotations

import os
import time

from .qt_compat import NodeMmbDragSession, QAction, QShortcut, QtCore, QtGui, QtWidgets, get_maya_main_window, shiboken
from . import __version__, graph_items, icons, maya_bridge, theme, updater
from .graph_items import DISPLAY_COMPACT, DISPLAY_CONNECTED, DISPLAY_FULL, NodeItem
from .graph_view import GraphScene, GraphView
from .history import NodeHistoryManager
from .inspector_panel import QuickInspectorPanel, evict_texture_cache
from .material_panel import MaterialPanel
from .node_catalog import NodeCatalog


class NovaShadeWindow(QtWidgets.QMainWindow):
    """Standalone, lightweight, multi-tab Hypershade replacement for Maya."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._cleaned_up = False
        self.setWindowTitle("StormShade")
        self.setMinimumSize(320, 260)
        self.resize(1340, 820)
        self.setStyleSheet(theme.APP_QSS)

        self.catalog = NodeCatalog()
        self.history = NodeHistoryManager()
        self._solo_mgr = maya_bridge.SoloManager()
        self._tab_counter = 0
        self._session_ready = False
        self._update_dialog: updater.UpdateDialog | None = None
        self._bg_update_worker: updater.CheckUpdateWorker | None = None
        self._pending_update_info: updater.UpdateInfo | None = None

        self.material_panel = MaterialPanel(self.catalog, self)
        self.inspector_panel = QuickInspectorPanel(self.catalog, self)

        self.graph_tabs = QtWidgets.QTabWidget(self)
        self.graph_tabs.setTabsClosable(True)
        self.graph_tabs.setMovable(True)
        self.graph_tabs.setDocumentMode(True)
        self.graph_tabs.setElideMode(QtCore.Qt.ElideRight)

        self._add_tab_btn = QtWidgets.QToolButton(self.graph_tabs)
        self._add_tab_btn.setText("+")
        self._add_tab_btn.setFixedSize(26, 24)
        self._add_tab_btn.setToolTip("Add New Graph Tab (Ctrl+T)")
        self._add_tab_btn.setStyleSheet(
            "QToolButton { background-color: #4D4D4D; color: #F7F7F7; border: 1px solid #626262; "
            "border-radius: 4px; font-size: 14px; font-weight: 700; padding: 0px; margin: 2px 4px 2px 2px; }"
            "QToolButton:hover { background-color: #5E5E5E; border-color: #787878; }"
        )
        self.graph_tabs.setCornerWidget(self._add_tab_btn, QtCore.Qt.TopLeftCorner)

        self._build_toolbar()
        self._build_menu_bar()
        self._build_central_layout()
        self._build_status_bar()

        # Debounced material panel refresh so live slider/drop edits avoid re-querying all shaders mid-IPR
        self._mat_refresh_timer = QtCore.QTimer(self)
        self._mat_refresh_timer.setSingleShot(True)
        self._mat_refresh_timer.setInterval(180)
        self._mat_refresh_timer.timeout.connect(self.material_panel.refresh)

        # Create initial Graph tab before connecting tab/scene signals
        self.add_new_tab("Tab 1", switch_to=True)
        self._connect_signals()

        # Debounced OpenMaya SceneMonitor so Maya Undo/Redo/Delete stays synced without lag
        self._sync_timer = QtCore.QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.setInterval(90)
        self._sync_timer.timeout.connect(self._on_maya_scene_synced)
        self._pending_reason = ""

        self._monitor = maya_bridge.SceneMonitor(self._schedule_scene_sync)
        self._monitor.install()

        # Restore previous StormShade tabs/nodes/edits/inspector, else graph active Maya selection
        if not self._restore_session_state():
            sel_mats = maya_bridge.get_materials_from_selection()
            if sel_mats:
                self.graph_scene.load_network(sel_mats)
                self.graph_view.frame_all_or_selected()
                if len(sel_mats) == 1:
                    self._set_tab_auto_title(self.graph_tabs.currentIndex(), sel_mats[0])
        self._session_ready = True
        QtCore.QTimer.singleShot(2500, self._maybe_start_background_update_check)

    @property
    def graph_view(self) -> GraphView:
        w = self.graph_tabs.currentWidget()
        if isinstance(w, GraphView):
            return w
        return self.add_new_tab("Tab 1", switch_to=True)

    @property
    def graph_scene(self) -> GraphScene:
        return self.graph_view.scene()  # type: ignore[return-value]

    def iter_graph_views(self) -> list[GraphView]:
        views: list[GraphView] = []
        for i in range(self.graph_tabs.count()):
            w = self.graph_tabs.widget(i)
            if isinstance(w, GraphView):
                views.append(w)
        return views

    def add_new_tab(self, title: str = "", switch_to: bool = True) -> GraphView:
        self._tab_counter += 1
        has_custom = bool(title and not title.startswith("Tab "))
        tab_title = title or f"Tab {self._tab_counter}"

        scene = GraphScene(self.catalog, self.history, self)
        scene.wire_routing_mode = "lanes" if self._act_toggle_lanes.isChecked() else "curved"
        scene.hide_place2d = not self._act_toggle_p2d.isChecked()
        scene.default_display_mode = self._current_toolbar_display_mode()
        scene.property_lod_threshold = float(self.history.get_ui_pref("property_lod_threshold", 0.45) or 0.45)

        view = GraphView(scene, self.graph_tabs)
        view._custom_tab_title = has_custom  # type: ignore[attr-defined]
        view.set_material_group_callbacks(
            get_groups=self.material_panel.get_groups_summary,
            create_group=self.material_panel.create_group_with_materials,
            move_to_group=self.material_panel.move_materials_to_group,
        )

        scene.status_message.connect(self.set_status)
        scene.node_selected.connect(lambda node_name, v=view: self._on_tab_node_selected(v, node_name))
        scene.plug_edited.connect(self._on_node_plug_edited)
        scene.graph_mutated.connect(self._schedule_material_refresh)
        scene.solo_requested.connect(self.toggle_solo_node)
        scene.undo_requested.connect(self._menu_undo)
        scene.redo_requested.connect(self._menu_redo)
        scene.blend_requested.connect(self.blend_selected_materials)
        scene.display_mode_changed.connect(
            lambda mode, v=view: self._on_scene_display_mode_changed(v, mode)
        )

        idx = self.graph_tabs.addTab(view, tab_title)
        self.graph_tabs.setTabToolTip(idx, tab_title)
        if switch_to:
            self.graph_tabs.setCurrentIndex(idx)
            view.setFocus()
        return view

    def _set_tab_auto_title(self, index: int, title: str) -> None:
        if index < 0:
            return
        view = self.graph_tabs.widget(index)
        if isinstance(view, GraphView) and not getattr(view, "_custom_tab_title", False):
            self.graph_tabs.setTabText(index, title)
            self.graph_tabs.setTabToolTip(index, title)

    def _on_tab_node_selected(self, view: GraphView, node_name: str) -> None:
        if view is self.graph_tabs.currentWidget():
            self.inspector_panel.inspect_node(node_name)
            if self.material_panel.isVisible():
                self.material_panel.focus_node(node_name, switch_tab=False)

    def _on_current_tab_changed(self, index: int) -> None:
        if index < 0:
            self.inspector_panel.inspect_node("")
            return
        view = self.graph_tabs.widget(index)
        if not isinstance(view, GraphView):
            return
        scene = view.scene()
        sel_nodes = [it.node_name for it in scene.selectedItems() if hasattr(it, "node_name")]
        self.inspector_panel.inspect_node(sel_nodes[-1] if sel_nodes else "")
        self._sync_toolbar_display_mode(getattr(scene, "default_display_mode", DISPLAY_CONNECTED))

    def _current_toolbar_display_mode(self) -> int:
        if hasattr(self, "_mode_actions"):
            for m, act in self._mode_actions.items():
                if act.isChecked():
                    return m
        return DISPLAY_CONNECTED

    def _sync_toolbar_display_mode(self, mode: int) -> None:
        if hasattr(self, "_mode_actions") and mode in self._mode_actions:
            self._mode_actions[mode].setChecked(True)

    def _on_scene_display_mode_changed(self, view: GraphView, mode: int) -> None:
        if view is self.graph_tabs.currentWidget():
            self._sync_toolbar_display_mode(mode)
            self.history.set_ui_pref("display_mode", int(mode))

    def _set_display_mode(self, mode: int) -> None:
        self.graph_scene.set_nodes_display_mode(mode)
        self._sync_toolbar_display_mode(self.graph_scene.default_display_mode)

    def _on_tab_close_requested(self, index: int) -> None:
        view = self.graph_tabs.widget(index)
        if isinstance(view, GraphView):
            scene = view.scene()
            if self._solo_mgr.solo_node and self._solo_mgr.solo_node in scene.nodes:
                self._clear_solo_safe()
            scene.persist_layout_to_maya()
            self.graph_tabs.removeTab(index)
            view.deleteLater()
        if self.graph_tabs.count() == 0:
            self._tab_counter = 0
            self.add_new_tab("Tab 1", switch_to=True)

    def _on_tab_double_clicked(self, index: int) -> None:
        if index < 0:
            self.add_new_tab()
            return
        cur = self.graph_tabs.tabText(index)
        new_name, ok = QtWidgets.QInputDialog.getText(
            self, "Rename Tab", "Tab title:", QtWidgets.QLineEdit.Normal, cur
        )
        if ok and new_name.strip():
            view = self.graph_tabs.widget(index)
            if isinstance(view, GraphView):
                view._custom_tab_title = True  # type: ignore[attr-defined]
            self.graph_tabs.setTabText(index, new_name.strip())
            self.graph_tabs.setTabToolTip(index, new_name.strip())

    def _build_toolbar(self) -> None:
        tb = QtWidgets.QToolBar("StormShade Actions", self)
        tb.setMovable(False)
        tb.setIconSize(QtCore.QSize(18, 18))
        tb.setToolButtonStyle(QtCore.Qt.ToolButtonIconOnly)
        self.addToolBar(QtCore.Qt.TopToolBarArea, tb)

        self._new_mat_btn = QtWidgets.QToolButton()
        self._new_mat_btn.setObjectName("PrimaryBtn")
        self._new_mat_btn.setIcon(icons.get_icon("material_add"))
        self._new_mat_btn.setText("Material")
        self._new_mat_btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self._new_mat_btn.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
        self._new_mat_btn.setToolTip("Create default shader for active renderer (dropdown for Redshift / Arnold / V-Ray / Maya)")
        self._new_mat_btn.clicked.connect(lambda: self.create_new_material(None))

        mat_menu = QtWidgets.QMenu(self._new_mat_btn)
        for node_type, label in maya_bridge.get_available_material_presets():
            act = QAction(label, mat_menu)
            act.triggered.connect(lambda _=False, nt=node_type: self.create_new_material(nt))
            mat_menu.addAction(act)
        self._new_mat_btn.setMenu(mat_menu)
        tb.addWidget(self._new_mat_btn)

        tb.addSeparator()

        act_graph_sel = QAction(icons.get_icon("graph_sel"), "Graph Sel", self)
        act_graph_sel.setToolTip("Graph Selected (Inputs + SG): Show upstream network of selected materials/objects")
        act_graph_sel.triggered.connect(self.graph_from_selection)
        tb.addAction(act_graph_sel)

        act_graph_inout = QAction(icons.get_icon("graph_inout"), "Graph In+Out", self)
        act_graph_inout.setToolTip(
            "Graph All Connections (Upstream + Downstream): Include downstream shaders, RedshiftSprite, Blender, ShadingEngine, etc."
        )
        act_graph_inout.triggered.connect(self.graph_all_from_selection)
        tb.addAction(act_graph_inout)

        act_add_sel = QAction(icons.get_icon("add_sel"), "Add Sel", self)
        act_add_sel.setToolTip("Add selected sidebar materials/nodes or Maya selection to current graph")
        act_add_sel.triggered.connect(self.append_from_selection)
        tb.addAction(act_add_sel)

        tb.addSeparator()

        act_tab = QAction(icons.get_icon("tab_search"), "Tab Search", self)
        act_tab.setToolTip("Quick Node Search & History (Tab)")
        act_tab.triggered.connect(self._open_center_tab_search)
        tb.addAction(act_tab)

        act_layout = QAction(icons.get_icon("layout"), "Layout", self)
        act_layout.setToolTip("Auto Layout Graph (L)")
        act_layout.triggered.connect(self._auto_layout_and_frame)
        tb.addAction(act_layout)

        act_frame = QAction(icons.get_icon("frame"), "Frame", self)
        act_frame.setToolTip("Frame All / Selected (F / A)")
        act_frame.triggered.connect(lambda: self.graph_view.frame_all_or_selected())
        tb.addAction(act_frame)

        act_bd = QAction(icons.get_icon("backdrop"), "Backdrop", self)
        act_bd.setToolTip("Create Backdrop Around Selection (Shift+B)")
        act_bd.triggered.connect(lambda: self.graph_scene.create_backdrop_from_selection())
        tb.addAction(act_bd)

        act_remove_sel = QAction(icons.get_icon("remove_sel"), "Remove Sel", self)
        act_remove_sel.setToolTip("Remove Selected Nodes from Graph (keeps nodes in Maya scene)")
        act_remove_sel.triggered.connect(self._remove_selected_from_graph)
        tb.addAction(act_remove_sel)

        act_clear = QAction(icons.get_icon("clear"), "Clear", self)
        act_clear.setToolTip("Clear Current Graph")
        act_clear.triggered.connect(self._clear_canvas_and_solo)
        tb.addAction(act_clear)

        spacer = QtWidgets.QWidget()
        spacer.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        tb.addWidget(spacer)

        saved_mode = self.history.get_ui_pref("display_mode", DISPLAY_CONNECTED)
        if saved_mode not in (DISPLAY_COMPACT, DISPLAY_CONNECTED, DISPLAY_FULL):
            saved_mode = DISPLAY_CONNECTED
        saved_lanes = bool(self.history.get_ui_pref("lanes", True))
        saved_p2d = bool(self.history.get_ui_pref("show_place2d", True))
        saved_mats = bool(self.history.get_ui_pref("show_materials", True))
        saved_insp = bool(self.history.get_ui_pref("show_inspector", True))

        QActionGroup = QtGui.QActionGroup if hasattr(QtGui, "QActionGroup") else QtWidgets.QActionGroup
        self._mode_group = QActionGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_actions: dict[int, QAction] = {}
        for mode_id, icon_name, label, tip in (
            (DISPLAY_COMPACT, "mode_1", "Compact (1)", "Compact Mode (1): Header only"),
            (DISPLAY_CONNECTED, "mode_2", "Connected (2)", "Connected Mode (2): Connected ports only (Default)"),
            (DISPLAY_FULL, "mode_3", "Full (3)", "Full Mode (3): All smart ports"),
        ):
            act = QAction(icons.get_icon(icon_name), label, self)
            act.setCheckable(True)
            act.setChecked(mode_id == saved_mode)
            act.setToolTip(tip)
            act.triggered.connect(lambda _=False, m=mode_id: self._set_display_mode(m))
            self._mode_group.addAction(act)
            self._mode_actions[mode_id] = act
            tb.addAction(act)

        tb.addSeparator()

        self._act_solo = QAction(icons.get_icon("solo"), "Solo (S)", self)
        self._act_solo.setCheckable(True)
        self._act_solo.setChecked(False)
        self._act_solo.setToolTip("Solo / isolate selected texture or utility node on assigned geometry (S)")
        self._act_solo.triggered.connect(self._on_toolbar_solo_clicked)
        tb.addAction(self._act_solo)
        solo_btn = tb.widgetForAction(self._act_solo)
        if solo_btn is not None:
            solo_btn.setObjectName("SoloBtn")

        self._act_toggle_lanes = QAction(icons.get_icon("lanes"), "Lanes", self)
        self._act_toggle_lanes.setCheckable(True)
        self._act_toggle_lanes.setChecked(saved_lanes)
        self._act_toggle_lanes.setToolTip("Toggle organized lane-routed wires vs curved Bezier wires")
        self._act_toggle_lanes.toggled.connect(self._on_lanes_toggled)
        tb.addAction(self._act_toggle_lanes)

        self._act_toggle_p2d = QAction(icons.get_icon("place2d"), "Place2D", self)
        self._act_toggle_p2d.setCheckable(True)
        self._act_toggle_p2d.setChecked(saved_p2d)
        self._act_toggle_p2d.setToolTip("Show / hide place2dTexture nodes")
        self._act_toggle_p2d.toggled.connect(self._on_place2d_toggled)
        tb.addAction(self._act_toggle_p2d)

        tb.addSeparator()

        self._act_toggle_mats = QAction(icons.get_icon("panel_left"), "Materials", self)
        self._act_toggle_mats.setCheckable(True)
        self._act_toggle_mats.setChecked(saved_mats)
        self._act_toggle_mats.setToolTip("Show / hide Scene Materials panel")
        self._act_toggle_mats.toggled.connect(self._on_materials_toggled)
        tb.addAction(self._act_toggle_mats)

        self._act_toggle_insp = QAction(icons.get_icon("panel_right"), "Inspector", self)
        self._act_toggle_insp.setCheckable(True)
        self._act_toggle_insp.setChecked(saved_insp)
        self._act_toggle_insp.setToolTip("Show / hide Attribute Inspector panel")
        self._act_toggle_insp.toggled.connect(self._on_inspector_toggled)
        tb.addAction(self._act_toggle_insp)

    def _build_central_layout(self) -> None:
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal, self)
        splitter.setHandleWidth(2)
        splitter.setChildrenCollapsible(True)

        self.material_panel.setMinimumWidth(140)
        self.material_panel.setMaximumWidth(340)
        self.inspector_panel.setMinimumWidth(240)
        self.inspector_panel.setMaximumWidth(560)

        splitter.addWidget(self.material_panel)
        splitter.addWidget(self.graph_tabs)
        splitter.addWidget(self.inspector_panel)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        saved_sizes = self.history.get_ui_pref("splitter_sizes")
        if (
            isinstance(saved_sizes, (list, tuple))
            and len(saved_sizes) == 3
            and all(isinstance(x, (int, float)) and x >= 0 for x in saved_sizes)
            and sum(saved_sizes) > 100
        ):
            splitter.setSizes([int(x) for x in saved_sizes])
        else:
            splitter.setSizes([220, 760, 360])
        self._splitter = splitter

        self.material_panel.setVisible(self._act_toggle_mats.isChecked())
        self.inspector_panel.setVisible(self._act_toggle_insp.isChecked())

        self.setCentralWidget(splitter)

    def _bind_toggle_pair(self, menu_act: QAction, toolbar_act: QAction) -> None:
        menu_act.setCheckable(True)
        menu_act.setChecked(toolbar_act.isChecked())
        menu_act.toggled.connect(toolbar_act.setChecked)

        def sync_to_menu(checked: bool) -> None:
            menu_act.blockSignals(True)
            menu_act.setChecked(checked)
            menu_act.blockSignals(False)

        toolbar_act.toggled.connect(sync_to_menu)

    def _build_menu_bar(self) -> None:
        mb = self.menuBar()

        # 1. File
        m_file = mb.addMenu("File")
        m_file.addAction("Import...").triggered.connect(self._menu_import)
        m_file.addAction("Export Selected Network...").triggered.connect(self._menu_export_selected)
        m_file.addSeparator()
        m_file.addAction("Save Graph Layout to Scene").triggered.connect(self._menu_save_layout)
        m_file.addAction("Refresh Scene && Materials").triggered.connect(self._menu_refresh_scene)
        m_file.addSeparator()
        m_file.addAction("Close StormShade").triggered.connect(self._close_workspace)

        # 2. Edit
        m_edit = mb.addMenu("Edit")
        m_edit.addAction("Undo\tCtrl+Z").triggered.connect(self._menu_undo)
        m_edit.addAction("Redo\tCtrl+Shift+Z").triggered.connect(self._menu_redo)
        m_edit.addSeparator()
        m_edit.addAction("Copy\tCtrl+C").triggered.connect(lambda: self.graph_scene.copy_selected())
        m_edit.addAction("Paste\tCtrl+V").triggered.connect(lambda: self.graph_scene.paste_clipboard())

        m_dup = m_edit.addMenu("Duplicate")
        m_dup.addAction("Shading Network (Upstream)").triggered.connect(self._menu_duplicate_network)
        m_dup.addAction("Selected Nodes Only\tCtrl+D").triggered.connect(lambda: self.graph_scene.duplicate_selected())

        m_edit.addSeparator()
        m_edit.addAction("Assign Material To Selection").triggered.connect(self._menu_assign_material)
        m_edit.addAction("Select Objects With Material").triggered.connect(self._menu_select_objects_with_material)
        m_edit.addSeparator()
        m_edit.addAction("Rename Selected Node...").triggered.connect(self._menu_rename_selected_node)
        m_edit.addAction("Delete Selected\tDel").triggered.connect(lambda: self.graph_scene.delete_selected())
        m_edit.addAction("Delete Unused Nodes").triggered.connect(self._menu_delete_unused)
        m_edit.addAction("Delete Duplicate Shading Networks").triggered.connect(self._menu_delete_duplicate_networks)

        # 3. View
        m_view = mb.addMenu("View")
        m_view.addAction("Find Node in Graph...\tCtrl+F").triggered.connect(lambda: self.graph_view.open_find_bar())
        m_view.addSeparator()
        m_view.addAction("Frame All\tA").triggered.connect(lambda: self.graph_view.frame_all())
        m_view.addAction("Frame Selected\tF").triggered.connect(lambda: self.graph_view.frame_all_or_selected())
        m_view.addAction("Reset Zoom (100%)").triggered.connect(lambda: self.graph_view.reset_zoom())
        m_view.addSeparator()
        m_view.addAction("Display Mode: 1 - Compact\t1").triggered.connect(
            lambda: self._set_display_mode(DISPLAY_COMPACT)
        )
        m_view.addAction("Display Mode: 2 - Connected Only\t2").triggered.connect(
            lambda: self._set_display_mode(DISPLAY_CONNECTED)
        )
        m_view.addAction("Display Mode: 3 - Full Ports\t3").triggered.connect(
            lambda: self._set_display_mode(DISPLAY_FULL)
        )
        m_view.addSeparator()
        act_v_lanes = QAction("Organized Lane Wires", m_view)
        self._bind_toggle_pair(act_v_lanes, self._act_toggle_lanes)
        m_view.addAction(act_v_lanes)
        act_v_p2d = QAction("Show place2dTexture Nodes", m_view)
        self._bind_toggle_pair(act_v_p2d, self._act_toggle_p2d)
        m_view.addAction(act_v_p2d)

        # 4. Create
        m_create = mb.addMenu("Create")
        m_create.addAction("Quick Tab Search...\tTab").triggered.connect(self._open_center_tab_search)
        m_create.addSeparator()

        m_mats = m_create.addMenu("Materials")
        for node_type, label in maya_bridge.get_available_material_presets():
            act = QAction(label, m_mats)
            act.triggered.connect(lambda _=False, nt=node_type: self.create_new_material(nt))
            m_mats.addAction(act)

        m_tex = m_create.addMenu("Textures")
        for ntype in (
            "file",
            "ramp",
            "checker",
            "noise",
            "fractal",
            "RedshiftNormalMap",
            "RedshiftMaxonNoise",
            "RedshiftTriPlanar",
            "RedshiftCurvature",
            "RedshiftAmbientOcclusion",
            "aiImage",
            "aiNoise",
        ):
            entry = self.catalog.get_entry(ntype)
            if entry is not None:
                act = QAction(f"{entry.label}  ({ntype})", m_tex)
                act.triggered.connect(lambda _=False, nt=ntype: self._create_node_at_center(nt))
                m_tex.addAction(act)

        m_util = m_create.addMenu("Utilities")
        for ntype in (
            "place2dTexture",
            "samplerInfo",
            "remapValue",
            "remapHsv",
            "reverse",
            "multiplyDivide",
            "clamp",
            "blendColors",
            "layeredTexture",
            "bump2d",
            "RedshiftBumpMap",
            "RedshiftBumpBlender",
            "RedshiftColorCorrection",
            "RedshiftColorLayer",
            "RedshiftMaterialBlender",
            "RedshiftRamp",
            "RedshiftUserDataColor",
            "aiBump2d",
            "aiColorCorrect",
            "aiLayerShader",
        ):
            entry = self.catalog.get_entry(ntype)
            if entry is not None:
                act = QAction(f"{entry.label}  ({ntype})", m_util)
                act.triggered.connect(lambda _=False, nt=ntype: self._create_node_at_center(nt))
                m_util.addAction(act)

        m_create.addSeparator()
        m_create.addAction("Backdrop\tShift+B").triggered.connect(lambda: self.graph_scene.create_backdrop_from_selection())

        # 5. Tabs
        m_tabs = mb.addMenu("Tabs")
        m_tabs.addAction("Create New Tab\tCtrl+T").triggered.connect(lambda: self.add_new_tab())
        m_tabs.addAction("Duplicate Current Tab").triggered.connect(self._menu_duplicate_tab)
        m_tabs.addAction("Rename Current Tab...").triggered.connect(
            lambda: self._on_tab_double_clicked(self.graph_tabs.currentIndex())
        )
        m_tabs.addAction("Close Current Tab\tCtrl+W").triggered.connect(
            lambda: self._on_tab_close_requested(self.graph_tabs.currentIndex())
        )
        m_tabs.addAction("Close Other Tabs").triggered.connect(self._menu_close_other_tabs)
        m_tabs.addSeparator()
        m_tabs.addAction("Move Tab Left").triggered.connect(lambda: self._menu_move_tab(-1))
        m_tabs.addAction("Move Tab Right").triggered.connect(lambda: self._menu_move_tab(1))

        # 6. Graph
        m_graph = mb.addMenu("Graph")
        m_graph.addAction("Input and Output Connections").triggered.connect(
            lambda: self._menu_graph_connections(True, True)
        )
        m_graph.addAction("Input Connections").triggered.connect(
            lambda: self._menu_graph_connections(True, False)
        )
        m_graph.addAction("Output Connections").triggered.connect(
            lambda: self._menu_graph_connections(False, True)
        )
        m_graph.addAction("Add Selected to Graph").triggered.connect(self.append_from_selection)
        m_graph.addSeparator()
        m_graph.addAction("Rearrange Graph\tL").triggered.connect(self._auto_layout_and_frame)
        m_graph.addAction("Remove Selected from Graph").triggered.connect(self._remove_selected_from_graph)
        m_graph.addAction("Clear Graph").triggered.connect(self._clear_canvas_and_solo)
        m_graph.addSeparator()
        m_graph.addAction("Solo / Isolate Selected Node\tS").triggered.connect(self._menu_solo_selected)
        m_graph.addAction("Clear Solo").triggered.connect(self._menu_clear_solo)

        # 7. Window
        m_win = mb.addMenu("Window")
        act_w_mats = QAction("Materials Panel", m_win)
        self._bind_toggle_pair(act_w_mats, self._act_toggle_mats)
        m_win.addAction(act_w_mats)
        act_w_insp = QAction("Inspector Panel", m_win)
        self._bind_toggle_pair(act_w_insp, self._act_toggle_insp)
        m_win.addAction(act_w_insp)
        m_win.addSeparator()
        m_win.addAction("Maya Attribute Editor").triggered.connect(self._menu_open_maya_ae)
        m_win.addAction("Maya Node Editor").triggered.connect(lambda: self._eval_maya_mel("NodeEditorWindow;"))
        m_win.addAction("Render View").triggered.connect(self._menu_open_render_view)
        m_win.addAction("Native Maya Hypershade").triggered.connect(lambda: self._eval_maya_mel("HypershadeWindow;"))
        m_win.addSeparator()
        m_dock = m_win.addMenu("Dock Position")
        m_dock.addAction("Dock Left Tabs (Outliner / Hypershade)").triggered.connect(lambda: dock_workspace("left"))
        m_dock.addAction("Dock Right Tabs (Attribute Editor)").triggered.connect(lambda: dock_workspace("right"))
        m_dock.addAction("Dock Bottom").triggered.connect(lambda: dock_workspace("bottom"))
        m_dock.addSeparator()
        m_dock.addAction("Float Window").triggered.connect(lambda: dock_workspace("float"))
        m_win.addAction("Reset Panel Layout").triggered.connect(self._menu_reset_panel_layout)

        # 8. Options
        m_opt = mb.addMenu("Options")
        act_o_lanes = QAction("Organized Lane Wires", m_opt)
        self._bind_toggle_pair(act_o_lanes, self._act_toggle_lanes)
        m_opt.addAction(act_o_lanes)
        act_o_p2d = QAction("Show place2dTexture Nodes", m_opt)
        self._bind_toggle_pair(act_o_p2d, self._act_toggle_p2d)
        m_opt.addAction(act_o_p2d)

        m_lod = m_opt.addMenu("Property Zoom Threshold")
        QActionGroup = QtGui.QActionGroup if hasattr(QtGui, "QActionGroup") else QtWidgets.QActionGroup
        self._lod_group = QActionGroup(self)
        self._lod_group.setExclusive(True)
        self._lod_actions: dict[float, QAction] = {}
        cur_lod = float(self.history.get_ui_pref("property_lod_threshold", 0.45) or 0.45)
        for val, lbl in (
            (0.15, "Always Show (0.15×)"),
            (0.30, "0.30×"),
            (0.45, "0.45× (Default)"),
            (0.65, "0.65×"),
            (0.85, "0.85×"),
        ):
            act = QAction(lbl, m_lod)
            act.setCheckable(True)
            act.setChecked(abs(cur_lod - val) < 0.01)
            act.triggered.connect(lambda _=False, t=val: self._set_property_lod_threshold(t))
            self._lod_group.addAction(act)
            self._lod_actions[val] = act
            m_lod.addAction(act)
        m_lod.addSeparator()
        self._act_lod_custom = QAction("Custom...", m_lod)
        self._act_lod_custom.setCheckable(True)
        self._act_lod_custom.setChecked(all(abs(cur_lod - k) >= 0.01 for k in self._lod_actions))
        self._act_lod_custom.triggered.connect(self._prompt_custom_property_lod_threshold)
        self._lod_group.addAction(self._act_lod_custom)
        m_lod.addAction(self._act_lod_custom)

        m_opt.addSeparator()
        m_opt.addAction("Clear Texture Thumbnail Cache").triggered.connect(self._menu_clear_tex_cache)
        m_opt.addAction("Clear Tab Search History").triggered.connect(self._menu_clear_history)
        m_opt.addSeparator()
        m_opt.addAction("Reload StormShade").triggered.connect(self._menu_reload_novashade)

        # 9. Help
        m_help = mb.addMenu("Help")
        m_help.addAction("Keyboard Shortcuts && Guide...").triggered.connect(self._menu_show_shortcuts)
        m_help.addSeparator()
        self._act_check_updates = m_help.addAction("Check for Updates...")
        self._act_check_updates.triggered.connect(self._menu_check_updates)
        m_help.addSeparator()
        m_help.addAction("About StormShade...").triggered.connect(self._menu_show_about)

    def _active_graph_seeds(self) -> list[str]:
        sel_graph = [it.node_name for it in self.graph_scene.selectedItems() if isinstance(it, NodeItem)]
        if sel_graph:
            return sel_graph
        sel_maya = maya_bridge.get_materials_from_selection()
        if sel_maya:
            return sel_maya
        return self.material_panel.selected_materials()

    def _create_node_at_center(self, node_type: str) -> None:
        view = self.graph_view
        center = view.viewport().rect().center()
        scene_pos = view.mapToScene(center)
        self.graph_scene.add_node_at(node_type, scene_pos)

    def _set_all_nodes_collapsed(self, collapsed: bool) -> None:
        mode = DISPLAY_COMPACT if collapsed else DISPLAY_FULL
        self.graph_scene.set_nodes_display_mode(mode, list(self.graph_scene.nodes.values()))
        self._sync_toolbar_display_mode(mode)

    def _menu_import(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Import Shading Network",
            "",
            "Maya Files (*.ma *.mb);;3D Files (*.fbx *.obj);;All Files (*.*)",
        )
        if not path:
            return
        with self._monitor.suppress():
            created = maya_bridge.import_shader_file(path)
        self.material_panel.refresh()
        self.set_status(f"Imported {len(created)} node(s)" if created else "Import cancelled or empty")

    def _menu_export_selected(self) -> None:
        seeds = self._active_graph_seeds()
        if not seeds:
            self.set_status("Select a node or material to export")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Selected Network",
            f"{seeds[0]}.ma",
            "Maya ASCII (*.ma);;Maya Binary (*.mb)",
        )
        if not path:
            return
        ok = maya_bridge.export_selected_network(seeds, path)
        self.set_status(f"Exported network to {path}" if ok else "Export failed")

    def _menu_save_layout(self) -> None:
        for view in self.iter_graph_views():
            view.scene().persist_layout_to_maya()  # type: ignore[union-attr]
        self.set_status("Saved StormShade graph layout to Maya scene")

    def _menu_refresh_scene(self) -> None:
        self.material_panel.refresh()
        self.graph_scene.refresh_from_scene()
        self.set_status("Refreshed materials and graph")

    def _sync_after_undo_redo(self) -> None:
        cur_node = self.inspector_panel._current_node
        self.material_panel.refresh()
        for view in self.iter_graph_views():
            view.scene().refresh_from_scene()  # type: ignore[union-attr]
        if cur_node and maya_bridge._node_exists(cur_node):
            self.inspector_panel.inspect_node(cur_node, force=True)
        elif cur_node:
            self.inspector_panel.inspect_node("", force=True)

    def _on_shortcut_undo(self) -> None:
        fw = QtWidgets.QApplication.focusWidget()
        if isinstance(fw, QtWidgets.QLineEdit) and fw.isUndoAvailable():
            fw.undo()
            return
        self._menu_undo()

    def _on_shortcut_redo(self) -> None:
        fw = QtWidgets.QApplication.focusWidget()
        if isinstance(fw, QtWidgets.QLineEdit) and fw.isRedoAvailable():
            fw.redo()
            return
        self._menu_redo()

    def _menu_undo(self) -> None:
        import maya.cmds as cmds

        undo_name = ""
        try:
            undo_name = cmds.undoInfo(q=True, undoName=True) or ""
        except Exception:
            undo_name = ""
        if not undo_name:
            self.set_status("Nothing to undo")
            return
        with self._monitor.suppress():
            try:
                cmds.undo()
            except Exception as exc:
                self.set_status(f"Undo failed: {exc}")
                return
        self._sync_after_undo_redo()
        self.set_status(f"Undo: {undo_name}")

    def _menu_redo(self) -> None:
        import maya.cmds as cmds

        redo_name = ""
        try:
            redo_name = cmds.undoInfo(q=True, redoName=True) or ""
        except Exception:
            redo_name = ""
        if not redo_name:
            self.set_status("Nothing to redo")
            return
        with self._monitor.suppress():
            try:
                cmds.redo()
            except Exception as exc:
                self.set_status(f"Redo failed: {exc}")
                return
        self._sync_after_undo_redo()
        self.set_status(f"Redo: {redo_name}")

    def _menu_duplicate_network(self) -> None:
        seeds = self._active_graph_seeds()
        if not seeds:
            self.set_status("Select a material to duplicate its network")
            return
        with self._monitor.suppress():
            new_mat = maya_bridge.duplicate_material(seeds[0])
        self.material_panel.refresh()
        if new_mat:
            self.append_network_to_current_graph(new_mat)
            self.set_status(f"Duplicated shading network -> {new_mat} (added to graph)")

    def _menu_assign_material(self) -> None:
        seeds = self._active_graph_seeds()
        if not seeds:
            self.set_status("Select a material in the graph or Materials panel first")
            return
        if maya_bridge.assign_material_to_selection(seeds[0]):
            self.set_status(f"Assigned {seeds[0]} to Maya selection")
        else:
            self.set_status("Select geometry in Maya viewport first")

    def _menu_select_objects_with_material(self) -> None:
        seeds = self._active_graph_seeds()
        if not seeds:
            self.set_status("Select a material first")
            return
        count = maya_bridge.select_objects_with_material(seeds[0])
        self.set_status(f"Selected {count} object(s) assigned to {seeds[0]}")

    def _menu_rename_selected_node(self) -> None:
        sel = [it for it in self.graph_scene.selectedItems() if isinstance(it, NodeItem)]
        if not sel:
            self.set_status("Select a node in the graph to rename")
            return
        self.graph_scene.request_rename_node(sel[0])

    def _menu_delete_unused(self) -> None:
        with self._monitor.suppress():
            count = maya_bridge.delete_unused_materials()
        self.material_panel.refresh()
        self.graph_scene.refresh_from_scene()
        self.set_status(f"Deleted {count} unused material(s)")

    def _menu_delete_duplicate_networks(self) -> None:
        with self._monitor.suppress():
            count = maya_bridge.delete_duplicate_shading_networks(selected_only=False)
        self.material_panel.refresh()
        for view in self.iter_graph_views():
            view.scene().refresh_from_scene()  # type: ignore[union-attr]
        self.set_status(f"Deleted {count} duplicate shading network(s)")

    def _menu_duplicate_tab(self) -> None:
        cur_idx = self.graph_tabs.currentIndex()
        cur_title = self.graph_tabs.tabText(cur_idx) if cur_idx >= 0 else "Tab"
        seeds = list(self.graph_scene.nodes.keys())
        self.add_new_tab(f"{cur_title} Copy", switch_to=True)
        if seeds:
            self.graph_scene.load_network(seeds, append=False)
            self.graph_view.frame_all()

    def _menu_close_other_tabs(self) -> None:
        cur_w = self.graph_tabs.currentWidget()
        for i in range(self.graph_tabs.count() - 1, -1, -1):
            if self.graph_tabs.widget(i) is not cur_w:
                self._on_tab_close_requested(i)

    def _menu_move_tab(self, delta: int) -> None:
        cur = self.graph_tabs.currentIndex()
        target = cur + delta
        if 0 <= cur < self.graph_tabs.count() and 0 <= target < self.graph_tabs.count():
            self.graph_tabs.tabBar().moveTab(cur, target)

    def _menu_graph_connections(self, include_upstream: bool, include_downstream: bool) -> None:
        seeds = self._active_graph_seeds()
        if not seeds:
            self.set_status("Select a node or material to graph")
            return
        self._clear_solo_safe()
        self.graph_scene.load_network(
            seeds,
            append=False,
            include_upstream=include_upstream,
            include_downstream=include_downstream,
            full_downstream=bool(include_downstream),
        )
        self.graph_view.frame_all()
        for s in seeds:
            if s in self.graph_scene.nodes:
                self.graph_scene.nodes[s].setSelected(True)

    def _menu_solo_selected(self) -> None:
        sel = [it.node_name for it in self.graph_scene.selectedItems() if isinstance(it, NodeItem)]
        if sel:
            self.toggle_solo_node(sel[0])
        else:
            self.set_status("Select a node in the graph to Solo (S)")

    def _menu_clear_solo(self) -> None:
        self._clear_solo_safe()
        self.set_status("Solo cleared")

    def _menu_open_maya_ae(self) -> None:
        target = self.inspector_panel._current_node
        if not target:
            seeds = self._active_graph_seeds()
            target = seeds[0] if seeds else ""
        if target:
            maya_bridge.open_in_maya_attribute_editor(target)
        else:
            self._eval_maya_mel("ShowAttributeEditorOrChannelBox;")

    def _menu_open_render_view(self) -> None:
        renderer = (maya_bridge.get_active_renderer() or "").lower()
        if "redshift" in renderer:
            if self._eval_maya_mel("redshiftRenderView;"):
                return
        self._eval_maya_mel("RenderViewWindow;")

    def _eval_maya_mel(self, cmd: str) -> bool:
        import maya.mel as mel

        try:
            mel.eval(cmd)
            return True
        except Exception:
            return False

    def _menu_reset_panel_layout(self) -> None:
        self._act_toggle_mats.setChecked(True)
        self._act_toggle_insp.setChecked(True)
        if hasattr(self, "_splitter"):
            self._splitter.setSizes([220, 760, 360])
        self.set_status("Reset panel layout")

    def _menu_clear_tex_cache(self) -> None:
        graph_items._PIXMAP_CACHE.clear()
        evict_texture_cache("")
        for view in self.iter_graph_views():
            for item in view.scene().nodes.values():  # type: ignore[union-attr]
                item.refresh_thumbnail(force_reload=True)
        if self.inspector_panel._current_node:
            self.inspector_panel.inspect_node(self.inspector_panel._current_node, force=True)
        self.set_status("Cleared texture thumbnail cache")

    def _menu_clear_history(self) -> None:
        self.history._recent.clear()
        self.history.save()
        self.set_status("Cleared Tab Search recent history")

    def _close_workspace(self) -> None:
        try:
            import maya.cmds as cmds

            if cmds.workspaceControl(WORKSPACE_CONTROL_NAME, q=True, exists=True):
                cmds.deleteUI(WORKSPACE_CONTROL_NAME, control=True)
                return
        except Exception:
            pass
        self.close()

    def _menu_reload_novashade(self) -> None:
        import novashade

        QtCore.QTimer.singleShot(0, lambda: novashade.launch(reload_modules=True))

    def _menu_show_shortcuts(self) -> None:
        QtWidgets.QMessageBox.information(
            self,
            "StormShade Shortcuts & Guide",
            "Canvas Navigation & Editing:\n"
            "• Click any Port — Sticky wire follows cursor, snaps to compatible ports\n"
            "• Click Empty Space / Esc / RMB — Cancel active wire\n"
            "• Header Side Dots (Other) — Browse & wire hidden attributes\n"
            "• [+] / [-] on Color/Vector Ports — Expand R/G/B/UV channels\n"
            "• MMB Drag Node / Material -> Inspector Row — Quick-connect to attribute\n"
            "• Tab — Quick Search & History (also auto-connects while wiring)\n"
            "• Ctrl+F — Find & Jump to Node in Graph\n"
            "• MMB Drag / Alt + LMB — Pan\n"
            "• Wheel / Alt + RMB — Zoom\n"
            "• A / F — Frame All / Frame Selected\n"
            "• L — Auto Layout Graph\n"
            "• S — Solo / Preview Selected Node\n"
            "• Ctrl+RMB Drag — Cut Wires\n"
            "• Ctrl+Z / Ctrl+Shift+Z (or Ctrl+Y) — Undo / Redo\n"
            "• Ctrl+C / Ctrl+V / Ctrl+D — Copy / Paste / Duplicate\n"
            "• Shift+B — Create Backdrop\n"
            "• Ctrl+T / Ctrl+W — New Tab / Close Tab\n"
            "• Drag & Drop Images — Auto-create File + Place2dTexture",
        )

    def _menu_show_about(self) -> None:
        QtWidgets.QMessageBox.about(
            self,
            "About StormShade",
            f"<b>StormShade</b><br>"
            f"Version {__version__}<br><br>"
            f"Created by <b>Stormvn</b> with AI assistance.<br>"
            f"<i>Được tạo bởi <b>Stormvn</b> với sự giúp sức của AI.</i><br><br>"
            f"Lightweight high-FPS shading editor for Autodesk Maya.",
        )

    def _menu_check_updates(self) -> None:
        if self._update_dialog is not None and shiboken.isValid(self._update_dialog):
            if self._pending_update_info is not None and not self._update_dialog.isVisible():
                self._update_dialog._apply_info(self._pending_update_info)
            self._update_dialog.show()
            self._update_dialog.raise_()
            self._update_dialog.activateWindow()
            return

        dlg = updater.UpdateDialog(
            current_version=__version__,
            history=self.history,
            initial_info=self._pending_update_info,
            on_updated=self._menu_reload_novashade,
            parent=self,
        )
        self._update_dialog = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _maybe_start_background_update_check(self) -> None:
        if self._cleaned_up or not shiboken.isValid(self):
            return
        if not updater.is_update_source_configured():
            return
        if not self.history.get_ui_pref("auto_check_updates", True):
            return
        last_check = float(self.history.get_ui_pref("last_update_check", 0.0) or 0.0)
        now = time.time()
        if (now - last_check) < updater.AUTO_CHECK_INTERVAL_SEC:
            return
        if self._bg_update_worker is not None and self._bg_update_worker.isRunning():
            return

        self.history.set_ui_pref("last_update_check", now)
        worker = updater.CheckUpdateWorker(__version__, self)
        worker.checked.connect(self._on_background_update_checked)
        worker.failed.connect(lambda _err: setattr(self, "_bg_update_worker", None))
        worker.finished.connect(worker.deleteLater)
        self._bg_update_worker = worker
        worker.start()

    def _on_background_update_checked(self, info: updater.UpdateInfo) -> None:
        self._bg_update_worker = None
        if self._cleaned_up or not shiboken.isValid(self):
            return
        if info.has_update:
            self._pending_update_info = info
            self._act_check_updates.setText(f"Check for Updates... (v{info.latest_version} available)")
            self._update_btn.setText(f"Update v{info.latest_version}")
            self._update_btn.setToolTip(
                f"StormShade v{info.latest_version} is available — click to view changelog and update"
            )
            self._update_btn.setVisible(True)

    def _build_status_bar(self) -> None:
        sb = self.statusBar()
        renderer = maya_bridge.get_active_renderer() or "maya"
        self._status_lbl = QtWidgets.QLabel(
            f"Renderer: {renderer}  •  Tab: Search  |  Ctrl+F: Find in Graph  |  Ctrl+T: New Tab  |  Drop Images  |  S: Solo  |  Ctrl+RMB: Cut"
        )
        sb.addWidget(self._status_lbl, 1)

        self._update_btn = QtWidgets.QPushButton("")
        self._update_btn.setVisible(False)
        self._update_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self._update_btn.setStyleSheet(
            "QPushButton { background-color: #2A78B8; color: #FFFFFF; border: 1px solid #4EA3E8; "
            "border-radius: 3px; padding: 1px 8px; font-size: 11px; font-weight: 600; margin: 1px 4px; }"
            "QPushButton:hover { background-color: #3688CC; }"
        )
        self._update_btn.clicked.connect(self._menu_check_updates)
        sb.addPermanentWidget(self._update_btn)

    def _connect_signals(self) -> None:
        self._add_tab_btn.clicked.connect(lambda: self.add_new_tab())
        self.graph_tabs.currentChanged.connect(self._on_current_tab_changed)
        self.graph_tabs.tabCloseRequested.connect(self._on_tab_close_requested)
        self.graph_tabs.tabBarDoubleClicked.connect(self._on_tab_double_clicked)

        sc_new_tab = QShortcut(QtGui.QKeySequence("Ctrl+T"), self)
        sc_new_tab.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        sc_new_tab.activated.connect(lambda: self.add_new_tab())
        sc_close_tab = QShortcut(QtGui.QKeySequence("Ctrl+W"), self)
        sc_close_tab.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        sc_close_tab.activated.connect(lambda: self._on_tab_close_requested(self.graph_tabs.currentIndex()))
        sc_find_node = QShortcut(QtGui.QKeySequence("Ctrl+F"), self)
        sc_find_node.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        sc_find_node.activated.connect(lambda: self.graph_view.open_find_bar())
        sc_undo = QShortcut(QtGui.QKeySequence("Ctrl+Z"), self)
        sc_undo.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        sc_undo.activated.connect(self._on_shortcut_undo)
        sc_redo = QShortcut(QtGui.QKeySequence("Ctrl+Shift+Z"), self)
        sc_redo.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        sc_redo.activated.connect(self._on_shortcut_redo)
        sc_redo_y = QShortcut(QtGui.QKeySequence("Ctrl+Y"), self)
        sc_redo_y.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        sc_redo_y.activated.connect(self._on_shortcut_redo)

        self.material_panel.material_graph_requested.connect(self.graph_material)
        self.material_panel.material_graph_new_tab_requested.connect(
            lambda mat: self.graph_material(mat, new_tab=True)
        )
        self.material_panel.material_append_node_requested.connect(self.add_node_to_current_graph)
        self.material_panel.material_append_network_requested.connect(self.append_network_to_current_graph)
        self.material_panel.materials_graph_requested.connect(self.graph_materials)
        self.material_panel.materials_graph_full_requested.connect(
            lambda mats: self.graph_materials(mats, full_downstream=True)
        )
        self.material_panel.materials_graph_new_tab_requested.connect(
            lambda mats: self.graph_materials(mats, new_tab=True)
        )
        self.material_panel.materials_blend_requested.connect(self.blend_selected_materials)
        self.material_panel.materials_append_nodes_requested.connect(self.add_nodes_to_current_graph)
        self.material_panel.materials_append_networks_requested.connect(self.append_networks_to_current_graph)
        self.material_panel.create_material_requested.connect(self.create_new_material)
        self.material_panel.graph_selection_requested.connect(self.graph_from_selection)
        self.material_panel.status_message.connect(self.set_status)

        self.inspector_panel.plug_changed.connect(self._on_inspector_plug_changed)
        self.inspector_panel.connection_changed.connect(lambda: self.graph_scene.refresh_from_scene())
        self.inspector_panel.connection_made.connect(self._on_inspector_connection_made)
        self.inspector_panel.input_disconnected.connect(self._on_inspector_input_disconnected)
        self.inspector_panel.texture_mapped.connect(self._on_inspector_texture_mapped)
        self.inspector_panel.node_renamed.connect(self._on_inspector_renamed)
        self.inspector_panel.select_node_requested.connect(self._select_and_focus_node)
        self.inspector_panel.quick_map_requested.connect(self._on_quick_map_requested)
        self.inspector_panel.status_message.connect(self.set_status)

    def set_status(self, text: str) -> None:
        self._status_lbl.setText(text)

    def _on_lanes_toggled(self, checked: bool) -> None:
        self.history.set_ui_pref("lanes", bool(checked))
        mode = "lanes" if checked else "curved"
        for view in self.iter_graph_views():
            view.scene().set_wire_routing_mode(mode)  # type: ignore[union-attr]

    def _on_place2d_toggled(self, checked: bool) -> None:
        self.history.set_ui_pref("show_place2d", bool(checked))
        for view in self.iter_graph_views():
            view.scene().set_hide_place2d(not checked)  # type: ignore[union-attr]

    def _on_materials_toggled(self, checked: bool) -> None:
        self.material_panel.setVisible(checked)
        self.history.set_ui_pref("show_materials", bool(checked))
        if checked and hasattr(self, "_splitter"):
            sizes = self._splitter.sizes()
            if len(sizes) == 3 and sizes[0] < 100 and sizes[1] > 320:
                self._splitter.setSizes([220, sizes[1] - 220, sizes[2]])

    def _on_inspector_toggled(self, checked: bool) -> None:
        self.inspector_panel.setVisible(checked)
        self.history.set_ui_pref("show_inspector", bool(checked))
        if checked and hasattr(self, "_splitter"):
            sizes = self._splitter.sizes()
            if len(sizes) == 3 and sizes[2] < 120 and sizes[1] > 420:
                self._splitter.setSizes([sizes[0], sizes[1] - 320, 320])

    def _open_center_tab_search(self) -> None:
        view = self.graph_view
        center = view.viewport().rect().center()
        global_pos = view.viewport().mapToGlobal(center)
        scene_pos = view.mapToScene(center)
        view.open_tab_search(global_pos, scene_pos)

    def _auto_layout_and_frame(self) -> None:
        self.graph_scene.auto_layout()
        self.graph_view.frame_all_or_selected()

    def create_new_material(self, node_type: str | None = None) -> None:
        import maya.cmds as cmds

        with self._monitor.suppress():
            mat, _ = maya_bridge.create_material_and_assign(node_type=node_type, assign_to_selection=True)
        actual_type = cmds.nodeType(mat) if cmds.objExists(mat) else (node_type or "")
        if actual_type:
            self.history.record_use(actual_type)
        self.material_panel.refresh()
        self.graph_material(mat)
        self.set_status(f"Created {mat} ({actual_type})")

    def create_new_redshift_material(self) -> None:
        self.create_new_material("RedshiftStandardMaterial")

    def blend_selected_materials(self, mat_names: list[str]) -> None:
        names = list(dict.fromkeys(n for n in mat_names if n))
        if len(names) < 2:
            self.set_status("Select at least 2 materials to blend")
            return
        with self._monitor.suppress():
            blender, _ = maya_bridge.blend_materials(names)
        if not blender:
            self.set_status("Could not create blender node for selected materials")
            return
        self.material_panel.refresh()
        self.graph_scene.load_network(names + [blender], append=False, full_downstream=True)
        self.graph_scene.auto_layout()
        self.graph_view.frame_all()
        if blender in self.graph_scene.nodes:
            self.graph_scene.clearSelection()
            self.graph_scene.nodes[blender].setSelected(True)
        self._set_tab_auto_title(self.graph_tabs.currentIndex(), blender)
        self.set_status(f"Blended {len(names)} materials into {blender}")

    def _clear_solo_safe(self) -> None:
        if self._solo_mgr.solo_node:
            with self._monitor.suppress():
                self._solo_mgr.clear_solo()
        for view in self.iter_graph_views():
            for item in view.scene().nodes.values():  # type: ignore[union-attr]
                item.set_solo(False)
        self._act_solo.blockSignals(True)
        self._act_solo.setChecked(False)
        self._act_solo.setText("Solo (S)")
        self._act_solo.blockSignals(False)

    def _remove_selected_from_graph(self) -> None:
        sel_names = {it.node_name for it in self.graph_scene.selectedItems() if isinstance(it, NodeItem)}
        if self._solo_mgr.solo_node and self._solo_mgr.solo_node in sel_names:
            self._clear_solo_safe()
        self.graph_scene.remove_selected_from_graph()

    def _clear_canvas_and_solo(self) -> None:
        self._clear_solo_safe()
        self.graph_scene.clear_graph()

    def _on_toolbar_solo_clicked(self, checked: bool) -> None:
        if not checked:
            self._clear_solo_safe()
            self.set_status("Solo cleared")
            return
        sel = [it.node_name for it in self.graph_scene.selectedItems() if hasattr(it, "node_name")]
        if sel:
            self.toggle_solo_node(sel[0])
        else:
            self._clear_solo_safe()
            self.set_status("Select a node in the graph to Solo (S)")

    def toggle_solo_node(self, node_name: str) -> None:
        if not node_name:
            self._clear_solo_safe()
            self.set_status("Solo cleared")
            return
        with self._monitor.suppress():
            active = self._solo_mgr.toggle_solo(node_name, list(self.graph_scene.nodes.keys()))
        for view in self.iter_graph_views():
            for name, item in view.scene().nodes.items():  # type: ignore[union-attr]
                item.set_solo(name == active)
        self._act_solo.blockSignals(True)
        self._act_solo.setChecked(bool(active))
        self._act_solo.setText(f"SOLO: {active}" if active else "Solo (S)")
        self._act_solo.blockSignals(False)
        self.set_status(f"Soloing {active}" if active else "Solo cleared (no downstream ShadingGroup or unsoloed)")

    def _find_existing_tab_for_seeds(self, names: list[str]) -> int:
        """Return tab index if an existing tab was opened for the exact same material/seed set."""
        target_key = tuple(sorted(set(names)))
        if not target_key:
            return -1
        for i in range(self.graph_tabs.count()):
            w = self.graph_tabs.widget(i)
            if not isinstance(w, GraphView):
                continue
            tab_key = getattr(w, "_tab_source_key", None)
            if tab_key == target_key:
                return i
            # Fallback for tabs restored from saved session before _tab_source_key was set
            scene = w.scene()
            seeds = getattr(scene, "_current_seeds", None) or []
            if seeds and tuple(sorted(set(seeds))) == target_key:
                return i
        return -1

    def graph_material(self, mat_name: str, new_tab: bool = False, full_downstream: bool = False) -> None:
        if new_tab:
            existing_idx = self._find_existing_tab_for_seeds([mat_name])
            if existing_idx >= 0:
                self.graph_tabs.setCurrentIndex(existing_idx)
                view = self.graph_tabs.widget(existing_idx)
                if isinstance(view, GraphView):
                    scene = view.scene()
                    if mat_name in scene.nodes:
                        scene.clearSelection()
                        scene.nodes[mat_name].setSelected(True)
                    view.setFocus()
                self.set_status(f"Switched to existing tab '{self.graph_tabs.tabText(existing_idx)}'")
                return
        self._clear_solo_safe()
        if new_tab:
            self.add_new_tab(title="", switch_to=True)
        self.graph_view._tab_source_key = (mat_name,)  # type: ignore[attr-defined]
        self._set_tab_auto_title(self.graph_tabs.currentIndex(), mat_name)
        self.graph_scene.load_network([mat_name], append=False, full_downstream=full_downstream)
        self.graph_view.frame_all_or_selected()
        if mat_name in self.graph_scene.nodes:
            self.graph_scene.clearSelection()
            self.graph_scene.nodes[mat_name].setSelected(True)
        if full_downstream:
            self.set_status(
                f"Graphed full In+Out network for {mat_name} ({len(self.graph_scene.nodes)} nodes, {len(self.graph_scene.wires)} connections)"
            )

    def graph_materials(
        self,
        mat_names: list[str],
        new_tab: bool = False,
        full_downstream: bool = False,
    ) -> None:
        names = list(dict.fromkeys(n for n in mat_names if n))
        if not names:
            return
        if len(names) == 1:
            self.graph_material(names[0], new_tab=new_tab, full_downstream=full_downstream)
            return
        if new_tab:
            existing_idx = self._find_existing_tab_for_seeds(names)
            if existing_idx >= 0:
                self.graph_tabs.setCurrentIndex(existing_idx)
                view = self.graph_tabs.widget(existing_idx)
                if isinstance(view, GraphView):
                    scene = view.scene()
                    scene.clearSelection()
                    for name in names:
                        item = scene.nodes.get(name)
                        if item is not None:
                            item.setSelected(True)
                    view.setFocus()
                self.set_status(f"Switched to existing tab '{self.graph_tabs.tabText(existing_idx)}'")
                return
        self._clear_solo_safe()
        if new_tab:
            self.add_new_tab(title="", switch_to=True)
        self.graph_view._tab_source_key = tuple(sorted(set(names)))  # type: ignore[attr-defined]
        self._set_tab_auto_title(self.graph_tabs.currentIndex(), f"{names[0]} (+{len(names) - 1})")
        self.graph_scene.load_network(names, append=False, full_downstream=full_downstream)
        self.graph_scene.clearSelection()
        for name in names:
            item = self.graph_scene.nodes.get(name)
            if item is not None:
                item.setSelected(True)
        self.graph_view.frame_all()
        if full_downstream:
            self.set_status(
                f"Graphed full In+Out network for {len(names)} node(s) ({len(self.graph_scene.nodes)} nodes, {len(self.graph_scene.wires)} connections)"
            )
        else:
            self.set_status(
                f"Graphed {len(names)} selected materials ({len(self.graph_scene.nodes)} nodes, {len(self.graph_scene.wires)} connections)"
            )

    def add_node_to_current_graph(self, node_name: str) -> None:
        if not node_name:
            return
        center = self.graph_view.mapToScene(self.graph_view.viewport().rect().center())
        self.graph_scene.add_existing_node_at(node_name, center, include_network=False)

    def add_nodes_to_current_graph(self, node_names: list[str]) -> None:
        names = list(dict.fromkeys(n for n in node_names if n))
        if not names:
            return
        center = self.graph_view.mapToScene(self.graph_view.viewport().rect().center())
        added_items = []
        for idx, name in enumerate(names):
            pos = QtCore.QPointF(center.x(), center.y() + idx * 140.0)
            item = self.graph_scene.add_existing_node_at(name, pos, include_network=False)
            if item is not None:
                added_items.append(item)
        if added_items:
            self.graph_scene.clearSelection()
            for item in added_items:
                item.setSelected(True)
            if len(added_items) > 1:
                self.graph_view.frame_all_or_selected()

    def append_network_to_current_graph(self, node_name: str) -> None:
        if not node_name:
            return
        if not self.graph_scene.nodes:
            self.graph_material(node_name)
            return
        self.graph_scene.load_network([node_name], append=True)
        if node_name in self.graph_scene.nodes:
            self.graph_scene.clearSelection()
            self.graph_scene.nodes[node_name].setSelected(True)
        self.graph_view.frame_all()

    def append_networks_to_current_graph(self, node_names: list[str]) -> None:
        names = list(dict.fromkeys(n for n in node_names if n))
        if not names:
            return
        if not self.graph_scene.nodes:
            self.graph_materials(names)
            return
        self.graph_scene.load_network(names, append=True)
        self.graph_scene.clearSelection()
        for name in names:
            item = self.graph_scene.nodes.get(name)
            if item is not None:
                item.setSelected(True)
        self.graph_view.frame_all()

    def graph_from_selection(self) -> None:
        panel_sel = self.material_panel.selected_materials()
        if (self.material_panel._list.hasFocus() and panel_sel) or len(panel_sel) >= 2:
            self.graph_materials(panel_sel)
            return
        mats = maya_bridge.get_materials_from_selection()
        if mats:
            self.graph_materials(mats)
            return
        graph_sel = [it.node_name for it in self.graph_scene.selectedItems() if isinstance(it, NodeItem)]
        if graph_sel:
            self.graph_materials(graph_sel)
            return
        if len(panel_sel) == 1:
            self.graph_material(panel_sel[0])
            return
        self.set_status("Select materials in the sidebar, nodes in the graph, or objects in Maya first")

    def graph_all_from_selection(self) -> None:
        panel_sel = self.material_panel.selected_materials()
        graph_sel = [it.node_name for it in self.graph_scene.selectedItems() if isinstance(it, NodeItem)]
        if self.material_panel._list.hasFocus() and panel_sel:
            seeds = panel_sel
        elif graph_sel:
            seeds = graph_sel
        elif len(panel_sel) >= 2:
            seeds = panel_sel
        else:
            maya_sel = maya_bridge.get_materials_from_selection()
            seeds = maya_sel if maya_sel else panel_sel
        if not seeds:
            self.set_status("Select nodes in the graph, materials in the sidebar, or objects in Maya first")
            return
        self.graph_materials(seeds, full_downstream=True)

    def append_from_selection(self) -> None:
        panel_sel = self.material_panel.selected_materials()
        if len(panel_sel) >= 2:
            self.append_networks_to_current_graph(panel_sel)
            return
        mats = maya_bridge.get_materials_from_selection()
        if mats:
            self.append_networks_to_current_graph(mats)
            return
        if len(panel_sel) == 1:
            self.append_networks_to_current_graph(panel_sel)
            return
        self.set_status("Select materials in the sidebar or objects in Maya first")

    def _schedule_material_refresh(self) -> None:
        self._mat_refresh_timer.start()

    def _on_inspector_connection_made(self, src_node: str, src_attr: str, dst_node: str, dst_attr: str) -> None:
        self.graph_scene.sync_connection_wire(src_node, src_attr, dst_node, dst_attr)
        self._schedule_material_refresh()

    def _on_inspector_input_disconnected(self, dst_node: str, dst_attr: str) -> None:
        self.graph_scene.sync_input_disconnected(dst_node, dst_attr)
        self._schedule_material_refresh()

    def _on_inspector_texture_mapped(self, created: list, dst_node: str, dst_attr: str) -> None:
        self.graph_scene.sync_mapped_texture_nodes(created, dst_node, dst_attr)
        self._schedule_material_refresh()

    def _on_node_plug_edited(self, node_name: str) -> None:
        if self.inspector_panel._current_node == node_name:
            QtCore.QTimer.singleShot(
                0,
                lambda n=node_name: (
                    self.inspector_panel.inspect_node(n, force=True)
                    if shiboken.isValid(self.inspector_panel) and self.inspector_panel._current_node == n
                    else None
                ),
            )
        self._schedule_material_refresh()

    def _on_inspector_plug_changed(self, node_name: str) -> None:
        for view in self.iter_graph_views():
            item = view.scene().nodes.get(node_name)  # type: ignore[union-attr]
            if item is not None:
                item.refresh_thumbnail(force_reload=True)
                for p in item.all_ports():
                    p.refresh_inline_state()
        self._schedule_material_refresh()

    def _select_and_focus_node(self, node_name: str) -> None:
        item = self.graph_scene.nodes.get(node_name)
        if item is None:
            return
        self.graph_scene.clearSelection()
        item.setSelected(True)
        self.graph_view.centerOn(item)

    def _on_quick_map_requested(self, node_name: str, attr_name: str, as_bump: bool) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            f"Map Texture to {node_name}.{attr_name}",
            "",
            "Images (*.png *.jpg *.jpeg *.tif *.tiff *.exr *.tx *.hdr *.tga);;All Files (*.*)",
        )
        if not path:
            return
        with self._monitor.suppress():
            created = maya_bridge.quick_map_texture_to_plug(node_name, attr_name, texture_path=path, as_bump=as_bump)
        if created:
            self.graph_scene.refresh_from_scene()
            self.graph_scene.auto_layout()
            self.graph_view.frame_all_or_selected()
            file_nodes = [n for n in created if n in self.graph_scene.nodes and self.graph_scene.nodes[n].node_type == "file"]
            if file_nodes:
                self._select_and_focus_node(file_nodes[0])
            self.material_panel.refresh()
            self.set_status(f"Mapped texture to {node_name}.{attr_name}")

    def _on_inspector_renamed(self, old_name: str, new_name: str) -> None:
        for view in self.iter_graph_views():
            scene = view.scene()
            item = scene.nodes.pop(old_name, None)  # type: ignore[union-attr]
            if item is not None:
                item.set_node_name(new_name)
                scene.nodes[new_name] = item  # type: ignore[union-attr]
        self.material_panel.refresh()
        self.set_status(f"Renamed {old_name} -> {new_name}")

    def _schedule_scene_sync(self, reason: str) -> None:
        if (
            self._sync_timer.isActive()
            and self._pending_reason in ("scene_new", "scene_open")
            and reason not in ("scene_new", "scene_open")
        ):
            self._sync_timer.start()
            return
        self._pending_reason = reason
        self._sync_timer.start()

    def _reset_tabs_to_clean_state(self) -> None:
        self._clear_solo_safe()
        self.graph_tabs.blockSignals(True)
        try:
            while self.graph_tabs.count() > 0:
                w = self.graph_tabs.widget(0)
                if isinstance(w, GraphView):
                    scene = w.scene()
                    if isinstance(scene, GraphScene):
                        scene.clear_graph(persist=False, clear_saved=True)
                self.graph_tabs.removeTab(0)
                if w is not None:
                    w.deleteLater()
            self._tab_counter = 0
            self.add_new_tab("Tab 1", switch_to=True)
        finally:
            self.graph_tabs.blockSignals(False)
        self.inspector_panel.inspect_node("", force=True)
        self._on_current_tab_changed(0)

    def _set_property_lod_threshold(self, threshold: float) -> None:
        val = max(0.10, min(1.50, round(float(threshold), 2)))
        self.history.set_ui_pref("property_lod_threshold", val)
        for view in self.iter_graph_views():
            scene = view.scene()
            if isinstance(scene, GraphScene):
                scene.set_property_lod_threshold(val)
        self._sync_lod_threshold_actions(val)
        self.set_status(f"Property Zoom Threshold set to {val:.2f}×")

    def _sync_lod_threshold_actions(self, threshold: float) -> None:
        if not hasattr(self, "_lod_actions"):
            return
        matched = False
        for k, act in self._lod_actions.items():
            is_match = abs(threshold - k) < 0.01
            act.setChecked(is_match)
            if is_match:
                matched = True
        if hasattr(self, "_act_lod_custom"):
            self._act_lod_custom.setChecked(not matched)

    def _prompt_custom_property_lod_threshold(self) -> None:
        cur = float(self.history.get_ui_pref("property_lod_threshold", 0.45) or 0.45)
        val, ok = QtWidgets.QInputDialog.getDouble(
            self,
            "Property Zoom Threshold",
            "Keep node properties visible down to zoom level (0.10 – 1.50):",
            cur,
            0.10,
            1.50,
            2,
        )
        if ok:
            self._set_property_lod_threshold(val)
        else:
            self._sync_lod_threshold_actions(cur)

    def _on_maya_scene_synced(self) -> None:
        reason = self._pending_reason
        self._pending_reason = ""
        if reason == "scene_new":
            self._reset_tabs_to_clean_state()
            self.material_panel.reload_groups()
            self.material_panel.refresh()
            self.set_status("New scene — reset graph tabs")
        elif reason == "scene_open":
            self._reset_tabs_to_clean_state()
            restored = self._restore_session_state()
            self.material_panel.reload_groups()
            self.material_panel.refresh()
            self.set_status("Restored scene session" if restored else "Scene opened")
        else:
            cur_node = self.inspector_panel._current_node
            self.material_panel.refresh()
            for view in self.iter_graph_views():
                view.scene().refresh_from_scene()  # type: ignore[union-attr]
            if cur_node and maya_bridge._node_exists(cur_node):
                self.inspector_panel.inspect_node(cur_node, force=True)
            elif cur_node:
                self.inspector_panel.inspect_node("", force=True)

    def _save_session_state(self) -> None:
        tabs_payload: list[dict[str, object]] = []
        for idx in range(self.graph_tabs.count()):
            view = self.graph_tabs.widget(idx)
            if not isinstance(view, GraphView):
                continue
            scene = view.scene()
            if not isinstance(scene, GraphScene):
                continue
            scene.persist_layout_to_maya()
            zoom, cx, cy = view.get_view_state()
            node_modes = {n: int(it.display_mode) for n, it in scene.nodes.items()}
            pinned_ports = {
                n: [sorted(it._pinned_in_ports), sorted(it._pinned_out_ports)]
                for n, it in scene.nodes.items()
                if it._pinned_in_ports or it._pinned_out_ports
            }
            extra_ports = {
                n: [sorted(pair[0]), sorted(pair[1])]
                for n, pair in scene._extra_ports.items()
                if pair[0] or pair[1]
            }
            selected = [it.node_name for it in scene.selectedItems() if isinstance(it, NodeItem)]
            tabs_payload.append(
                {
                    "title": self.graph_tabs.tabText(idx),
                    "custom_title": bool(getattr(view, "_custom_tab_title", False)),
                    "nodes": list(scene.nodes.keys()),
                    "seeds": list(scene._current_seeds),
                    "selected": selected,
                    "default_display_mode": int(scene.default_display_mode),
                    "node_modes": node_modes,
                    "pinned_ports": pinned_ports,
                    "extra_ports": extra_ports,
                    "zoom": round(zoom, 4),
                    "center": [round(cx, 2), round(cy, 2)],
                }
            )

        session_payload = {
            "tabs": tabs_payload,
            "active_tab": int(self.graph_tabs.currentIndex()),
            "inspected_node": str(self.inspector_panel._current_node or ""),
        }
        maya_bridge.save_session(session_payload)
        if hasattr(self, "_splitter"):
            sizes = [int(s) for s in self._splitter.sizes()]
            if sum(sizes) > 100:
                self.history.set_ui_pref("splitter_sizes", sizes)

    def _restore_session_state(self) -> bool:
        session = maya_bridge.load_session()
        tabs_data = session.get("tabs")
        if not isinstance(tabs_data, list) or not tabs_data:
            return False

        has_live_nodes = any(
            isinstance(t, dict)
            and any(maya_bridge._node_exists(n) for n in (t.get("nodes") or []))
            for t in tabs_data
        )
        if not has_live_nodes:
            return False

        self.graph_tabs.blockSignals(True)
        restored_views: list[tuple[GraphView, float, list[float]]] = []
        try:
            while self.graph_tabs.count() > 0:
                old_w = self.graph_tabs.widget(0)
                self.graph_tabs.removeTab(0)
                if old_w is not None:
                    old_w.deleteLater()
            self._tab_counter = 0

            for t in tabs_data:
                if not isinstance(t, dict):
                    continue
                node_names = t.get("nodes") or []
                if not any(maya_bridge._node_exists(n) for n in node_names):
                    continue
                title = str(t.get("title") or "")
                view = self.add_new_tab(title, switch_to=False)
                view._custom_tab_title = bool(t.get("custom_title", False))  # type: ignore[attr-defined]
                scene = view.scene()
                if not isinstance(scene, GraphScene):
                    continue
                ok = scene.load_exact_nodes(
                    node_names,
                    seeds=t.get("seeds"),
                    default_display_mode=t.get("default_display_mode"),
                    node_modes=t.get("node_modes"),
                    pinned_ports=t.get("pinned_ports"),
                    extra_ports=t.get("extra_ports"),
                )
                if not ok:
                    continue
                sel_list = [str(s) for s in (t.get("selected") or [])]
                if sel_list:
                    scene.set_selection_deferred(True)
                    for name in sel_list:
                        it = scene.nodes.get(name)
                        if it is not None:
                            it.setSelected(True)
                    scene.set_selection_deferred(False)
                zoom = float(t.get("zoom") or 1.0)
                center = t.get("center") or [0.0, 0.0]
                if isinstance(center, (list, tuple)) and len(center) >= 2:
                    view.restore_view_state(zoom, float(center[0]), float(center[1]))
                    restored_views.append((view, zoom, [float(center[0]), float(center[1])]))
        finally:
            self.graph_tabs.blockSignals(False)

        if self.graph_tabs.count() == 0:
            self.add_new_tab("Tab 1", switch_to=True)
            return False

        active_idx = int(session.get("active_tab", 0) or 0)
        if not (0 <= active_idx < self.graph_tabs.count()):
            active_idx = 0
        self.graph_tabs.setCurrentIndex(active_idx)
        self._on_current_tab_changed(active_idx)

        inspected = str(session.get("inspected_node") or "")
        if inspected and maya_bridge._node_exists(inspected):
            self.inspector_panel.inspect_node(inspected, force=True)

        for view, zoom, center in restored_views:
            QtCore.QTimer.singleShot(
                0,
                lambda v=view, z=zoom, cx=center[0], cy=center[1]: (
                    v.restore_view_state(z, cx, cy) if shiboken.isValid(v) else None
                ),
            )
        return True

    def hideEvent(self, event: QtGui.QHideEvent) -> None:
        if getattr(self, "_session_ready", False) and not self._cleaned_up:
            self._save_session_state()
        super().hideEvent(event)

    def cleanup(self) -> None:
        """Idempotently clean up timers, solo overrides, scene layout, and OpenMaya monitors."""
        if self._cleaned_up:
            return
        self._save_session_state()
        self._cleaned_up = True
        NodeMmbDragSession.cancel()
        self._mat_refresh_timer.stop()
        self._sync_timer.stop()
        if self._bg_update_worker is not None and shiboken.isValid(self._bg_update_worker):
            if self._bg_update_worker.isRunning():
                try:
                    self._bg_update_worker.blockSignals(True)
                    self._bg_update_worker.quit()
                    self._bg_update_worker.wait(1500)
                except Exception:
                    pass
            self._bg_update_worker = None
        if self._update_dialog is not None and shiboken.isValid(self._update_dialog):
            try:
                self._update_dialog.close()
                self._update_dialog.deleteLater()
            except Exception:
                pass
            self._update_dialog = None
        self._clear_solo_safe()
        self._monitor.remove()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self.cleanup()
        super().closeEvent(event)


WORKSPACE_CONTROL_NAME = "StormvnHypershadeWorkspaceControl"
WORKSPACE_CONTROL_LABEL = "StormShade"
_WINDOW_INSTANCE: NovaShadeWindow | None = None


def _get_workspace_control_widget() -> QtWidgets.QWidget | None:
    try:
        from maya import OpenMayaUI as omui

        ptr = omui.MQtUtil.findControl(WORKSPACE_CONTROL_NAME)
        if ptr is not None:
            return shiboken.wrapInstance(int(ptr), QtWidgets.QWidget)
    except Exception:
        pass
    return None


def _clear_workspace_control_layout(wc_widget: QtWidgets.QWidget) -> None:
    if not shiboken.isValid(wc_widget):
        return
    lay = wc_widget.layout()
    if lay is not None:
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None and shiboken.isValid(w):
                if hasattr(w, "cleanup"):
                    try:
                        w.cleanup()
                    except Exception:
                        pass
                w.hide()
                w.setParent(None)
                w.deleteLater()
    else:
        for ch in list(wc_widget.findChildren(NovaShadeWindow)):
            if shiboken.isValid(ch):
                try:
                    ch.cleanup()
                except Exception:
                    pass
                ch.hide()
                ch.setParent(None)
                ch.deleteLater()


def _mount_window_in_workspace_control(win: NovaShadeWindow, wc_widget: QtWidgets.QWidget) -> None:
    _clear_workspace_control_layout(wc_widget)
    win.setParent(wc_widget)
    win.setWindowFlags(QtCore.Qt.Widget)
    win.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
    lay = wc_widget.layout()
    if lay is None:
        lay = QtWidgets.QVBoxLayout(wc_widget)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    lay.addWidget(win)
    win.show()


def dock_workspace(position: str) -> None:
    """Dock or float StormShade's Maya workspaceControl ('left', 'right', 'bottom', 'float')."""
    try:
        import maya.cmds as cmds
    except Exception:
        return
    if not cmds.workspaceControl(WORKSPACE_CONTROL_NAME, q=True, exists=True):
        return

    pos = (position or "").strip().lower()
    if pos == "float":
        cmds.workspaceControl(WORKSPACE_CONTROL_NAME, e=True, floating=True, restore=True)
        return

    if pos == "left":
        for target in ("bifrostGraphEditorControl", "hyperShadePanel1Window", "Outliner"):
            if cmds.workspaceControl(target, q=True, exists=True) and not cmds.workspaceControl(target, q=True, floating=True):
                try:
                    cmds.workspaceControl(WORKSPACE_CONTROL_NAME, e=True, tabToControl=(target, -1), restore=True)
                    return
                except Exception:
                    pass
        cmds.workspaceControl(WORKSPACE_CONTROL_NAME, e=True, dockToMainWindow=("left", 1), restore=True)
        return

    if pos == "right":
        for target in ("AttributeEditor", "ChannelBoxLayerEditor"):
            if cmds.workspaceControl(target, q=True, exists=True) and not cmds.workspaceControl(target, q=True, floating=True):
                try:
                    cmds.workspaceControl(WORKSPACE_CONTROL_NAME, e=True, tabToControl=(target, -1), restore=True)
                    return
                except Exception:
                    pass
        cmds.workspaceControl(WORKSPACE_CONTROL_NAME, e=True, dockToMainWindow=("right", 1), restore=True)
        return

    if pos == "bottom":
        cmds.workspaceControl(WORKSPACE_CONTROL_NAME, e=True, dockToMainWindow=("bottom", 1), restore=True)


def on_workspace_closed() -> None:
    """Clean up the active NovaShadeWindow instance when workspaceControl closes or reloads."""
    global _WINDOW_INSTANCE
    if _WINDOW_INSTANCE is not None:
        if shiboken.isValid(_WINDOW_INSTANCE):
            try:
                _WINDOW_INSTANCE.cleanup()
            except Exception:
                pass
            try:
                _WINDOW_INSTANCE.hide()
                _WINDOW_INSTANCE.setParent(None)
                _WINDOW_INSTANCE.deleteLater()
            except Exception:
                pass
        _WINDOW_INSTANCE = None


def restore_workspace_control() -> NovaShadeWindow | None:
    """Maya workspaceControl uiScript callback recreating StormShade inside an existing dock slot."""
    global _WINDOW_INSTANCE
    on_workspace_closed()
    wc_widget = _get_workspace_control_widget()
    if wc_widget is None:
        return None
    win = NovaShadeWindow(parent=wc_widget)
    _mount_window_in_workspace_control(win, wc_widget)
    _WINDOW_INSTANCE = win
    return win


def show_window(dock: str | None = None) -> NovaShadeWindow:
    """Create, restore, or raise StormShade as a dockable Maya workspaceControl."""
    global _WINDOW_INSTANCE
    maya_win = get_maya_main_window()
    in_maya = maya_win is not None
    if in_maya:
        try:
            import maya.cmds as cmds
        except Exception:
            in_maya = False

    if not in_maya:
        on_workspace_closed()
        win = NovaShadeWindow(parent=maya_win)
        win.show()
        win.raise_()
        win.activateWindow()
        _WINDOW_INSTANCE = win
        return win

    on_workspace_closed()
    _pkg_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__))).replace("\\", "/")
    _safe_root = _pkg_root.replace("'", "\\'")
    _path_setup = (
        f"import os, sys; p = '{_safe_root}'; "
        "os.path.isdir(p) and p not in sys.path and sys.path.insert(0, p)"
    )
    ui_script = f"{_path_setup}; import novashade; novashade.restore_workspace_control()"
    close_cmd = f"{_path_setup}; import novashade; novashade.on_workspace_closed()"

    if cmds.workspaceControl(WORKSPACE_CONTROL_NAME, q=True, exists=True):
        cmds.workspaceControl(
            WORKSPACE_CONTROL_NAME,
            e=True,
            label=WORKSPACE_CONTROL_LABEL,
            uiScript=ui_script,
            closeCommand=close_cmd,
        )
    else:
        cmds.workspaceControl(
            WORKSPACE_CONTROL_NAME,
            label=WORKSPACE_CONTROL_LABEL,
            retain=False,
            floating=True,
            initialWidth=1240,
            initialHeight=780,
            minimumWidth=320,
            uiScript=ui_script,
            closeCommand=close_cmd,
        )

    wc_widget = _get_workspace_control_widget()
    if wc_widget is not None:
        win = NovaShadeWindow(parent=wc_widget)
        _mount_window_in_workspace_control(win, wc_widget)
    else:
        win = NovaShadeWindow(parent=maya_win)
        win.show()

    _WINDOW_INSTANCE = win
    if dock:
        dock_workspace(dock)
    elif cmds.workspaceControl(WORKSPACE_CONTROL_NAME, q=True, exists=True):
        cmds.workspaceControl(WORKSPACE_CONTROL_NAME, e=True, restore=True, visible=True)
    return win
