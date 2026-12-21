"""Small window around dem_helpers.core."""
import traceback

import maya.cmds as cmds

from . import core

WINDOW = "demHelpersWindow"


def show():
    if cmds.window(WINDOW, exists=True):
        cmds.deleteUI(WINDOW)
    _Window()


class _Window(object):
    def __init__(self):
        cmds.window(WINDOW, title="Corrective to Helper Joints", widthHeight=(400, 560))
        cmds.scrollLayout(childResizable=True)
        cmds.columnLayout(adjustableColumn=True, rowSpacing=6, columnOffset=("both", 8))

        self.mesh = cmds.textFieldButtonGrp(
            label="Mesh", buttonLabel="Use selected", columnWidth3=(90, 190, 90),
            adjustableColumn=2, buttonCommand=lambda *_: self._pick_mesh(self.mesh),
            annotation="The skinned mesh")
        self.target = cmds.textFieldButtonGrp(
            label="Target (optional)", buttonLabel="Use selected", columnWidth3=(90, 190, 90),
            adjustableColumn=2, buttonCommand=lambda *_: self._pick_mesh(self.target),
            annotation="A separate mesh to match, e.g. a cached muscle simulation with the same "
                       "topology. Empty: match the mesh with its own correctives")
        cmds.text(label="Driver joints (leave empty to find them automatically)", align="left")
        self.drivers = cmds.textScrollList(height=70, allowMultiSelection=True)
        cmds.rowLayout(numberOfColumns=2, columnWidth2=(190, 190), adjustableColumn=2)
        cmds.button(label="Add selected joints", width=185, command=self._add_drivers)
        cmds.button(label="Remove highlighted", command=self._remove_drivers)
        cmds.setParent("..")

        start = cmds.playbackOptions(q=True, min=True)
        end = cmds.playbackOptions(q=True, max=True)
        self.range = cmds.floatFieldGrp(
            numberOfFields=3, label="Start / end / step", value1=start, value2=end, value3=1,
            precision=2, columnWidth4=(130, 75, 75, 75))
        self.rest = cmds.floatFieldGrp(
            label="Neutral pose frame", value1=start, precision=2, columnWidth2=(130, 75))
        self.helpers = cmds.intSliderGrp(
            label="Helper joints", field=True, min=0, max=60, fieldMaxValue=400, value=0,
            annotation="Total for the whole mesh. 0 = four per driven area",
            columnWidth3=(130, 50, 180))
        self.influences = cmds.intSliderGrp(
            label="Max influences", field=True, min=2, max=12, fieldMaxValue=64, value=8,
            columnWidth3=(130, 50, 180))

        cmds.frameLayout(label="Advanced", collapsable=True, collapse=True, marginHeight=4)
        cmds.columnLayout(adjustableColumn=True, rowSpacing=4)
        self.iterations = cmds.intFieldGrp(
            label="Iterations", value1=200, columnWidth2=(130, 75))
        self.smooth = cmds.floatFieldGrp(
            label="Weight smoothing", value1=1e-4, precision=6, columnWidth2=(130, 75))
        self.mode = cmds.optionMenuGrp(
            label="Driver rotation", columnWidth2=(130, 120),
            annotation="Swing ignores twist around the bone; auto decides from the animation")
        for m in ("auto",) + core.ROTATION_MODES:
            cmds.menuItem(label=m)
        self.kernel = cmds.optionMenuGrp(label="RBF kernel", columnWidth2=(130, 120))
        for k in core.KERNELS:
            cmds.menuItem(label=k)
        self.lock = cmds.checkBoxGrp(
            label="", label1="Keep original weights elsewhere", value1=True,
            columnWidth2=(130, 220))
        self.keep = cmds.checkBoxGrp(
            label="", label1="Layer over original weights", value1=True,
            columnWidth2=(130, 220),
            annotation="Off: Dem Bones re-solves every weight in the corrected area")
        self.combine = cmds.checkBoxGrp(
            label="", label1="Combine drivers into one pose", value1=False,
            columnWidth2=(130, 220))
        self.hide = cmds.checkBoxGrp(
            label="", label1="Hide original mesh", value1=True, columnWidth2=(130, 220))
        cmds.setParent("..")
        cmds.setParent("..")

        cmds.button(label="Build helper joints", height=36, backgroundColor=(0.35, 0.55, 0.4),
                    command=self._build)
        cmds.rowLayout(numberOfColumns=3, columnWidth3=(126, 126, 126), adjustableColumn=3)
        cmds.button(label="Compare on/off", width=122, command=lambda *_: self._run(core.toggle),
                    annotation="Switch between the original and the helper-joint mesh")
        cmds.button(label="Bake to keys", width=122, command=lambda *_: self._run(core.bake))
        cmds.button(label="Remove setup", command=lambda *_: self._run(core.remove))
        cmds.setParent("..")
        self.report = cmds.scrollField(editable=False, wordWrap=True, height=120)
        cmds.showWindow(WINDOW)

        if cmds.ls(sl=True):
            self._add_drivers()

    def _pick_mesh(self, field):
        for node in cmds.ls(sl=True, objectsOnly=True) or []:
            if cmds.nodeType(node) == "mesh" or cmds.listRelatives(node, shapes=True, type="mesh"):
                cmds.textFieldButtonGrp(field, e=True, text=node)
                return
        cmds.warning("Select a mesh first.")

    def _driver_list(self):
        return cmds.textScrollList(self.drivers, q=True, allItems=True) or []

    def _add_drivers(self, *_):
        have = self._driver_list()
        for joint in cmds.ls(sl=True, type="joint"):
            if joint not in have:
                cmds.textScrollList(self.drivers, e=True, append=joint)

    def _remove_drivers(self, *_):
        for joint in cmds.textScrollList(self.drivers, q=True, selectItem=True) or []:
            cmds.textScrollList(self.drivers, e=True, removeItem=joint)

    def _say(self, text):
        cmds.scrollField(self.report, e=True, text=text)

    def _run(self, func, *args, **kwargs):
        cmds.waitCursor(state=True)
        try:
            return func(*args, **kwargs)
        except Exception as e:  # shown to the user; full trace in the Script Editor
            traceback.print_exc()
            self._say("Failed: {}".format(str(e).strip() or "see the Script Editor."))
            cmds.warning("demHelpers: {}".format(str(e).strip()))
        finally:
            cmds.waitCursor(state=False)

    def _build(self, *_):
        rng = cmds.floatFieldGrp(self.range, q=True, value=True)
        flag = lambda c: cmds.checkBoxGrp(c, q=True, value1=True)
        result = self._run(
            core.build,
            mesh=cmds.textFieldButtonGrp(self.mesh, q=True, text=True) or None,
            target=cmds.textFieldButtonGrp(self.target, q=True, text=True) or None,
            drivers=self._driver_list() or None,
            start=rng[0], end=rng[1], step=rng[2],
            rest_frame=cmds.floatFieldGrp(self.rest, q=True, value1=True),
            helpers=cmds.intSliderGrp(self.helpers, q=True, value=True),
            max_influences=cmds.intSliderGrp(self.influences, q=True, value=True),
            iterations=cmds.intFieldGrp(self.iterations, q=True, value1=True),
            smooth=cmds.floatFieldGrp(self.smooth, q=True, value1=True),
            rotation_mode=cmds.optionMenuGrp(self.mode, q=True, value=True),
            kernel=cmds.optionMenuGrp(self.kernel, q=True, value=True),
            lock_unaffected=flag(self.lock),
            keep_proportions=flag(self.keep),
            combine_drivers=flag(self.combine),
            hide_original=flag(self.hide),
        )
        if result:
            text = core.format_report(result)
            if result["warnings"]:
                text += "\n\nWarnings:\n- " + "\n- ".join(result["warnings"])
            self._say(text)
