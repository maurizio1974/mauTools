"""Turn a corrective shape into RBF-driven helper joints (Maya 2026).

    import dem_helpers
    dem_helpers.show()

or, scripted:

    result = dem_helpers.build("body_geo", drivers=["L_shoulder_jnt"], helpers=5,
                               start=0, end=120)
"""
from .core import bake, build, remove, toggle
from .ui import show

__all__ = ["bake", "build", "remove", "show", "toggle"]
