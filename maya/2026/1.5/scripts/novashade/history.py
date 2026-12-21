"""Persistent node creation history and favorites for NovaShade Tab Search."""

from __future__ import annotations

import json
import os
import time
from typing import Any

DEFAULT_FAVORITES = [
    "RedshiftStandardMaterial",
    "RedshiftBumpMap",
    "RedshiftColorCorrection",
    "aiStandardSurface",
    "aiBump2d",
    "aiColorCorrect",
    "VRayMtl",
    "openPBRSurface",
    "file",
    "place2dTexture",
    "samplerInfo",
    "ramp",
    "remapValue",
]

MAX_RECENT_ITEMS = 20

DEFAULT_UI_PREFS: dict[str, Any] = {
    "lanes": True,
    "show_place2d": True,
    "show_materials": True,
    "show_inspector": True,
    "display_mode": 2,
    "property_lod_threshold": 0.45,
    "splitter_sizes": None,
    "auto_check_updates": True,
    "last_update_check": 0.0,
}


def _default_history_path() -> str:
    try:
        import maya.cmds as cmds

        prefs = cmds.internalVar(userPrefDir=True)
        if prefs and os.path.isdir(prefs):
            return os.path.join(prefs, "novashade_history.json")
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), ".novashade_history.json")


class NodeHistoryManager:
    """Tracks recently created node types and pinned favorite node types in JSON."""

    def __init__(self, path: str | None = None) -> None:
        self.path = path or _default_history_path()
        self._recent: list[dict[str, Any]] = []
        self._favorites: list[str] = []
        self._ui_prefs: dict[str, Any] = dict(DEFAULT_UI_PREFS)
        self.load()

    def load(self) -> None:
        if not os.path.isfile(self.path):
            self._recent = []
            self._favorites = list(DEFAULT_FAVORITES)
            self._ui_prefs = dict(DEFAULT_UI_PREFS)
            self.save()
            return
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            recent = data.get("recent", [])
            favorites = data.get("favorites")
            ui_prefs = data.get("ui_prefs")
            self._recent = [
                {
                    "node_type": str(item["node_type"]),
                    "count": int(item.get("count", 1)),
                    "last_used": float(item.get("last_used", 0.0)),
                }
                for item in recent
                if isinstance(item, dict) and item.get("node_type")
            ][:MAX_RECENT_ITEMS]
            if isinstance(favorites, list):
                self._favorites = [str(f) for f in favorites if f]
            else:
                self._favorites = list(DEFAULT_FAVORITES)
            merged_prefs = dict(DEFAULT_UI_PREFS)
            if isinstance(ui_prefs, dict):
                merged_prefs.update(ui_prefs)
            self._ui_prefs = merged_prefs
        except Exception:
            self._recent = []
            self._favorites = list(DEFAULT_FAVORITES)
            self._ui_prefs = dict(DEFAULT_UI_PREFS)

    def save(self) -> None:
        try:
            parent = os.path.dirname(self.path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            payload = {
                "recent": self._recent[:MAX_RECENT_ITEMS],
                "favorites": self._favorites,
                "ui_prefs": dict(self._ui_prefs),
            }
            with open(self.path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
        except Exception:
            pass

    def record_use(self, node_type: str) -> None:
        if not node_type:
            return
        now = time.time()
        existing_count = 0
        new_recent: list[dict[str, Any]] = []
        for item in self._recent:
            if item["node_type"] == node_type:
                existing_count = int(item.get("count", 0))
            else:
                new_recent.append(item)
        new_recent.insert(
            0,
            {
                "node_type": node_type,
                "count": existing_count + 1,
                "last_used": now,
            },
        )
        self._recent = new_recent[:MAX_RECENT_ITEMS]
        self.save()

    def get_recent(self, limit: int = 10) -> list[str]:
        return [item["node_type"] for item in self._recent[:limit]]

    def get_recent_entries(self, limit: int = 10) -> list[dict[str, Any]]:
        return list(self._recent[:limit])

    def get_favorites(self) -> list[str]:
        return list(self._favorites)

    def is_favorite(self, node_type: str) -> bool:
        return node_type in self._favorites

    def toggle_favorite(self, node_type: str) -> bool:
        if node_type in self._favorites:
            self._favorites.remove(node_type)
            self.save()
            return False
        self._favorites.append(node_type)
        self.save()
        return True

    def clear_history(self) -> None:
        self._recent = []
        self.save()

    def get_ui_pref(self, key: str, default: Any = None) -> Any:
        return self._ui_prefs.get(key, DEFAULT_UI_PREFS.get(key, default))

    def set_ui_pref(self, key: str, value: Any) -> None:
        if self._ui_prefs.get(key) == value:
            return
        self._ui_prefs[key] = value
        self.save()
