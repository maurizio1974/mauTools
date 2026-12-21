"""Live inside Maya's own evaluation: one plug-in node per driven control, so mocap and character are always computed for
the same frame. The nodes exist only while Live is on. Source code of the plug-in: plugin_source/mocapRetargetNode.cpp"""
import math
import os

import maya.api.OpenMaya as om
import maya.cmds as cmds

from . import core

PLUGIN = "mocapRetargetNode"
NODE = "mocapRetargetPart"
FOLLOW = "mocapRetargetFollow"
VERSION = "1.3"         # as in the plug-in source
MODES = {"rot": 0, "root": 1, "foot": 2, "hand": 3, "pole": 4}


def load():
    """From the 'plugin' folder next to this file, or else from Maya's own plug-in folders."""
    if not cmds.pluginInfo(PLUGIN, q=True, loaded=True):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugin", cmds.about(version=True)[:4],
                            PLUGIN + ".so")
        try:
            cmds.loadPlugin(path if os.path.exists(path) else PLUGIN, quiet=True)
        except RuntimeError as e:
            raise RuntimeError("the Live plug-in could not be loaded (%s)" % str(e).strip())
    if cmds.pluginInfo(PLUGIN, q=True, version=True) != VERSION:
        raise RuntimeError("Maya has loaded an older Live plug-in. Replace %s and restart Maya" %
                           cmds.pluginInfo(PLUGIN, q=True, path=True))


def _point(p, m):
    return om.MVector(om.MPoint(p) * m)


def _set(node, attr, value):
    if isinstance(value, om.MMatrix):
        cmds.setAttr("%s.%s" % (node, attr), list(value), type="matrix")
    elif isinstance(value, om.MVector):
        cmds.setAttr("%s.%s" % (node, attr), value.x, value.y, value.z, type="double3")
    else:
        cmds.setAttr("%s.%s" % (node, attr), value)


class Network(object):

    def __init__(self, solver):
        load()
        self.s = solver
        self.nodes, self.driven, self.follows = [], [], {}
        todo = solver.targets()
        self.turns = {n: slot for slot, n, m in todo if m in ("rot", "root")}
        self.parts, self.moving = {}, set()         # {slot: node of an FK part}, those whose translation is driven
        for slot, node, mode in todo:
            self._free(node, self._attrs(mode) + (core.MOVES[:3] if mode == "rot" and solver.shifted(slot) else ()))
        with core._keep_scene():
            with core.quick({}):
                solver.apply(solver.read())
            want = {n: (core.world(n), core.pivot(n)) for _, n, m in todo if m != "pole"}
            try:
                for t in todo:
                    self._build(*t)
                self._check(want, todo)
            except Exception:
                self._remove()
                raise

    @staticmethod
    def _free(node, attrs):
        for a in attrs:
            plug = "%s.%s" % (node, a)
            if cmds.listConnections(plug, s=True, d=False) or cmds.listConnections(plug[:-1], s=True, d=False):
                raise RuntimeError("%s has keys or connections" % core.leaf(node))

    @staticmethod
    def _attrs(mode):
        return (() if mode == "pole" else ("rx", "ry", "rz")) + (() if mode == "rot" else ("tx", "ty", "tz"))

    def _build(self, slot, node, mode):
        s, (part, _, side) = self.s, slot.partition("_")
        arm = part in ("lowerArm", "hand")
        up = ("upperArm_" if arm else "thigh_") + side
        end = ("hand_" if arm else "foot_") + side
        kind = mode if mode != "ik" else part
        if mode == "pole" and any(x not in s.by or not s.by[x]["source"] or s._tp(x) is None for x in (up, slot, end)):
            return                      # the same poles that the solver leaves alone
        n = cmds.createNode(NODE, name="mocapLive_" + slot, skipSelect=True)
        self.nodes.append(n)
        handle = core._Handle(node)
        giver = up if mode == "pole" else slot
        rest, tgt = s.src[s.by[giver]["source"]][0], s.tgt[node]

        _set(n, "mode", MODES[kind])
        hips = ["thigh_L", "thigh_R"] if s.use_mid else ["hips", "hips"]
        feeds = {0: giver, 3: hips[0], 4: hips[1]}
        if kind == "hand":
            feeds[1] = up
        elif kind == "pole":
            feeds.update({1: slot, 2: end})
            self._source(end)
            cmds.connectAttr(self.follows[end] + ".outShift", n + ".endShift")
        for i, x in feeds.items():
            j = s.by[x]["source"]
            cmds.connectAttr(self._source(x) if i == 0 else j + ".worldMatrix[0]", "%s.source[%d]" % (n, i))
            _set(n, "sourcePivot[%d]" % i, om.MVector(om.MFnTransform(core._dag(j)).rotatePivot(om.MSpace.kTransform)))

        # rotation: rest * (A * D), seen from the parent
        _set(n, "turn", (s.A[giver] * core.quat(rest).inverse()).normal().asMatrix())
        _set(n, "rest", self._start(node))
        _set(n, "before", handle.before)
        if handle.after is not None:
            _set(n, "after", handle.after)
        _set(n, "order", handle.order)
        _set(n, "nearBy", om.MVector([p.asDouble() for p, _ in handle.r]))
        parent = node.rpartition("|")[0]
        if mode == "rot":
            # Only the parent's rotation matters, so skip everything that cannot turn. This keeps out of the loops in
            # rigs where a parent moves with its child, like an automatic shoulder that reads the arm.
            up = self._turning(parent)
            if parent:
                _set(n, "parentOffset", core.unit_rows(core.linear(core.world(parent)))
                     * (core.unit_rows(core.linear(core.world(up))).inverse() if up else om.MMatrix()))
            if up and up in self.turns and self._whole(up):
                self._by_mocap(n, up)
                _set(n, "parentByMocap", True)
            elif up:
                cmds.connectAttr(up + ".worldInverseMatrix[0]", n + ".parentInverse")
        elif parent:
            cmds.connectAttr(parent + ".worldInverseMatrix[0]", n + ".parentInverse")

        # position
        if mode != "pole":
            cmds.connectAttr(self.follows[slot] + ".outShift", n + ".shift")
        if mode == "rot":
            _set(n, "lever", s.base(node))
            self.parts[slot] = n
        else:
            here = _point(core.pivot(node), handle.dag.exclusiveMatrixInverse())
            _set(n, "pivotShift", here - om.MVector([p.asDouble() for p, _ in handle.t]))
            _set(n, "upAxis", s.up)
            _set(n, "sizeRatio", s.scale)
            _set(n, "offset", s.offset)
            _set(n, "inPlace", bool(s.p["in_place"]))
            _set(n, "rootRest", s._root_point(s._sp))
            _set(n, "stageRest", s.stage_rest)
            if s.stage:
                cmds.connectAttr(s.stage + ".worldMatrix[0]", n + ".stage")
                _set(n, "stagePivot", om.MVector(om.MFnTransform(core._dag(s.stage)).rotatePivot(om.MSpace.kTransform)))
            anchor = s._root_point(s._tp) if mode == "root" else s._tp(up if mode == "pole" else slot)
            _set(n, "lever", tgt[1] - anchor)
            if kind in ("hand", "pole"):
                # the shoulder or hip, carried by whatever the limb hangs from (reading the limb itself would be a loop)
                r = s.by[up]
                carrier = (r["ctrl"] or r["joint"]).rpartition("|")[0]
                spot = s._live_tp(up)
                collar = self._turning(carrier)
                if collar in self.turns and self._whole(collar):
                    # same here: the collar bone's rotation from the mocap, its place from above whatever turns it
                    self._by_mocap(n, collar)
                    base = core.pivot(collar)
                    now = core.unit_rows(core.linear(core.world(collar)))
                    _set(n, "upLever", (spot - base) * now.inverse())
                    _set(n, "upByMocap", True)
                    slot_up, axes = self.turns[collar], core.linear(core._dag(collar).exclusiveMatrix())
                    if s.mode(slot_up) == "rot":        # its own translate offset moves it as well
                        cmds.connectAttr(self.follows[slot_up] + ".outShift", n + ".upShift")
                        if s.shifted(slot_up):
                            base = base - om.MVector(s.now[slot_up][4:7]) * axes
                    spot, carrier = base, collar.rpartition("|")[0]
                    while carrier and (core.pivot(carrier) - base).length() < 1e-4 * max(s.leg, 1.0):
                        carrier = carrier.rpartition("|")[0]
                if carrier:
                    cmds.connectAttr(carrier + ".worldMatrix[0]", n + ".upMatrix")
                    spot = _point(spot, core.world(carrier).inverse())
                if collar in self.turns and self._whole(collar):
                    _set(n, "upShiftAxes", axes * (core.linear(core.world(carrier)).inverse() if carrier else om.MMatrix()))
                _set(n, "upPoint", spot)
                _set(n, "arm", arm)
                if arm:
                    chain = (up, "lowerArm_" + side, end)
                    ls, lt = s._length(s._sp, chain), s._length(s._tp, chain)
                    if not (ls and lt):
                        raise RuntimeError("IK arms need upper arm, lower arm and hand mapped on both sides.")
                    _set(n, "limbRatio", lt / ls)
                _set(n, "fade", om.MVector(s.p["pole_fade"][0], s.p["pole_fade"][1], 0))

        self.driven.append(node)
        for a in core._settable(node, self._attrs(mode)):
            cmds.connectAttr("%s.%s%s" % (n, {"r": "outRotate", "t": "outTranslate"}[a[0]], a[1].upper()), node + "." + a)
        if mode == "rot" and s.shifted(slot):
            self._move(slot)

    def _move(self, slot):
        """Drive the translation of an FK part too. Only from its first translate offset on."""
        node = self.s.nodes[slot]
        attrs = core._settable(node, core.MOVES[:3])
        self._free(node, attrs)
        for a in attrs:
            cmds.connectAttr("%s.outTranslate%s" % (self.parts[slot], a[1].upper()), node + "." + a)
        self.moving.add(slot)

    def _source(self, slot):
        """Where to read a part's rotation: its mocap joint, or a node that applies the Follow amounts to it."""
        s, up = self.s, self.s.hangs_from(slot)
        j = s.by[slot]["source"]
        if slot not in self.follows:
            n = cmds.createNode(FOLLOW, name="mocapFollow_" + slot, skipSelect=True)
            self.nodes.append(n)
            self.follows[slot] = n
            cmds.connectAttr(j + ".worldMatrix[0]", n + ".source")
            _set(n, "sourcePivot", om.MVector(om.MFnTransform(core._dag(j)).rotatePivot(om.MSpace.kTransform)))
            _set(n, "sourceRest", core.unit_rows(core.linear(s.src[j][0])))
            if s.frame(slot) is not None:
                _set(n, "targetRest", s.frame(slot).asMatrix())
            if s.mode(slot) == "rot":
                _set(n, "shiftLocal", True)
            elif s.mode(slot) in ("root", "ik"):
                _set(n, "shiftAxes", s.shift_start(slot))
            self._feed(slot)
            _set(n, "hold", slot.partition("_")[0] in core.HOLDS)
            if up:
                self._source(up)
                k = s.by[up]["source"]
                cmds.connectAttr(k + ".worldMatrix[0]", n + ".upSource")
                _set(n, "upRest", core.unit_rows(core.linear(s.src[k][0])))
                cmds.connectAttr(self.follows[up] + ".outMotion", n + ".carried")
        return self.follows[slot] + ".outMatrix"

    def _feed(self, slot):
        """Hand a part its values: from the node that holds its keys, or as plain numbers."""
        n, now = self.follows[slot], self.s.now[slot]
        own = next(o for r, o in self.s.links if r["slot"] == slot)
        part, group = slot.split("_")[0], self.s.p
        placed = (part in ("upperArm", "lowerArm") and group["arms"] == "ik") or (
            part in ("thigh", "shin") and group["legs"] == "ik")
        h = "" if placed else core.holder(own)
        if h:
            core.complete(h)
        for i, a in enumerate(core.VALUES):
            plug, have = n + "." + a, cmds.listConnections(n + "." + a, s=True, d=False, p=True)
            if h and not (i == 0 and part == "hips"):
                if not have:
                    cmds.connectAttr(h + "." + a, plug)
            elif not have:
                cmds.setAttr(plug, core._shown(i, now[i]))

    def set_values(self):
        """Use changed values."""
        self.s.sync()
        undo = cmds.undoInfo(q=True, state=True)
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            for slot in self.follows:
                self._feed(slot)
            for slot in self.parts:
                if slot not in self.moving and self.s.shifted(slot):
                    self._move(slot)
        finally:
            cmds.undoInfo(stateWithoutFlush=undo)

    def _turning(self, node):
        """The nearest node from here up whose rotation can change."""
        while node and node not in self.turns and not self._can_turn(node):
            node = node.rpartition("|")[0]
        return node

    def _by_mocap(self, n, control):
        """Let a node work out this control's rotation from the mocap."""
        s, slot = self.s, self.turns[control]
        src = s.by[slot]["source"]
        cmds.connectAttr(self._source(slot), n + ".source[5]")
        _set(n, "parentTurn", (s.A[slot] * core.quat(s.src[src][0]).inverse()).normal().asMatrix())
        _set(n, "parentRest", self._start(control))

    def _start(self, node):
        """Start pose of a target node, with its stored adjustment."""
        c, m = self.s.p["corrections"].get(node), core.linear(self.s.tgt[node][0])
        return om.MQuaternion(c).asMatrix() * m if c else m

    @staticmethod
    def _can_turn(node):
        attrs = ["r", "rx", "ry", "rz", "ra", "offsetParentMatrix"] + (["jo"] if cmds.nodeType(node) == "joint" else [])
        return any(cmds.listConnections(node + "." + a, s=True, d=False) for a in attrs)

    def _whole(self, node):
        """All three rotations are free, so it really gets the rotation that the mocap asks for."""
        return all(not cmds.getAttr("%s.%s" % (node, a), lock=True) for a in ("r", "rx", "ry", "rz"))

    def _check(self, want, todo):
        """The graph must give what the solver gives, here and on a few other frames."""
        for n, (m, p) in want.items():
            self._compare(n, m)
            if (core.pivot(n) - p).length() > 0.005 * max(self.s.leg, 1.0):
                raise RuntimeError("%s does not follow exactly" % core.leaf(n))
        a, b = cmds.playbackOptions(q=True, min=True), cmds.playbackOptions(q=True, max=True)
        for f in (a, a + (b - a) * 0.37, a + (b - a) * 0.71, b):
            cmds.currentTime(round(f))
            state = self.s.read()
            for slot, n, mode in todo:
                if mode != "pole" and self._whole(n):
                    self._compare(n, self.s.desired(slot, n, state))
                    if mode == "ik":
                        self._reach(slot, n, state)

    def _reach(self, slot, n, state):
        s, (part, _, side) = self.s, slot.partition("_")
        want = s.place(state[slot][1], state)
        if part == "hand":
            chain = ("upperArm_" + side, "lowerArm_" + side, slot)
            want = s._live_tp(chain[0]) + (state[slot][1] - state[chain[0]][1]) * (
                s._length(s._tp, chain) / s._length(s._sp, chain))
        want += (s.tgt[n][1] - s._tp(slot)).rotateBy(s.rotation(slot, state)) + s.shift(slot, state)
        if (core.pivot(n) - want).length() > 0.005 * max(s.leg, 1.0):
            raise RuntimeError("%s does not follow exactly" % core.leaf(n))

    @staticmethod
    def _compare(n, m):
        q = core.quat(m) * core.quat(core.world(n)).inverse()
        if math.degrees(2 * math.acos(min(abs(q.w), 1.0))) > 0.5:
            raise RuntimeError("%s does not follow exactly" % core.leaf(n))

    def _remove(self):
        pose = {n: {a: cmds.getAttr(n + "." + a) for a in core.MOVES} for n in self.driven if cmds.objExists(n)}
        alive = [n for n in self.nodes if cmds.objExists(n)]
        if alive:
            # Maya deletes a node together with the last node it feeds: cut the nodes that hold the keys loose first
            for n in self.follows.values():
                for a in core.VALUES if cmds.objExists(n) else ():
                    for src in cmds.listConnections(n + "." + a, s=True, d=False, p=True) or []:
                        cmds.disconnectAttr(src, n + "." + a)
            cmds.delete(alive)
            core._put(pose)             # the character keeps its last pose
        self.nodes, self.driven, self.follows = [], [], {}

    def stop(self):
        if any(cmds.objExists(n) for n in self.nodes):
            with core._keep_scene():
                self._remove()
        self.nodes, self.driven, self.follows = [], [], {}
