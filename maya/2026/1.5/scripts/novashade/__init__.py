"""StormShade — Modern, lightweight Hypershade replacement for Maya + Redshift."""

from __future__ import annotations

import importlib
import sys

__version__ = "1.06"

_SUBMODULES = (
    "novashade.qt_compat",
    "novashade.theme",
    "novashade.icons",
    "novashade.history",
    "novashade.updater",
    "novashade.ae_template",
    "novashade.node_catalog",
    "novashade.maya_bridge",
    "novashade.graph_items",
    "novashade.port_picker",
    "novashade.tab_search",
    "novashade.marking_menu",
    "novashade.graph_view",
    "novashade.material_panel",
    "novashade.inspector_panel",
    "novashade.main_window",
)


def restore_workspace_control():
    """Entry point invoked by Maya's workspaceControl uiScript."""
    from .main_window import restore_workspace_control as _restore

    return _restore()


def on_workspace_closed() -> None:
    """Clean up the active window when Maya's workspaceControl closes."""
    mw = sys.modules.get("novashade.main_window")
    if mw is not None and hasattr(mw, "on_workspace_closed"):
        mw.on_workspace_closed()


def launch(reload_modules: bool = True, dock: str | None = None):
    """Launch (or hot-reload and launch) the StormShade dockable window inside Maya."""
    if reload_modules:
        mw = sys.modules.get("novashade.main_window")
        if mw is not None:
            if hasattr(mw, "on_workspace_closed"):
                try:
                    mw.on_workspace_closed()
                except Exception:
                    pass
            elif getattr(mw, "_WINDOW_INSTANCE", None) is not None:
                try:
                    mw._WINDOW_INSTANCE.close()
                    mw._WINDOW_INSTANCE.deleteLater()
                except Exception:
                    pass
                mw._WINDOW_INSTANCE = None

        pkg = importlib.reload(sys.modules[__name__])
        for mod_name in pkg._SUBMODULES:
            if mod_name in sys.modules:
                importlib.reload(sys.modules[mod_name])
            else:
                importlib.import_module(mod_name)

    from .main_window import show_window

    return show_window(dock=dock)
