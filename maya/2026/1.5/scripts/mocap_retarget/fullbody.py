"""Full-body posing: pull a hand and the body follows, held by pins.

HumanIK does the solving, but it never touches the user's character. It runs on a hidden helper skeleton that is
built in a clean T-pose from the target's start pose; core.Retargeter then carries the result to the target.
  R = rotation taking a target part from its start pose to the T-pose (helper axes are the world axes there)
  helper world = R^-1 * D          D = rotation of the target since its start pose
"""
import contextlib
import json
import math
import re

import maya.api.OpenMaya as om
import maya.cmds as cmds
import maya.mel as mel

from . import core

TAG = "mocapRetargetBody"
NEEDED = ("hips", "spine1", "head") + tuple(p + "_" + s for s in core.SIDES for p in
                                            ("upperArm", "lowerArm", "hand", "thigh", "shin", "foot"))
# label, effector
PINS = [("Head", "HeadEffector"), ("Chest", "ChestEndEffector"), ("Hips", "HipsEffector")] + [
    ("%s %s" % (side, part), side + eff) for part, eff in
    (("hand", "WristEffector"), ("elbow", "ElbowEffector"), ("foot", "AnkleEffector"), ("knee", "KneeEffector"))
    for side in ("Left", "Right")]
PRESETS = {"feet": ("LeftAnkleEffector", "RightAnkleEffector"),
           "ends": ("LeftAnkleEffector", "RightAnkleEffector", "LeftWristEffector", "RightWristEffector"),
           "none": ()}


def hik_name(slot):
    part, _, side = slot.partition("_")
    side = {"L": "Left", "R": "Right"}.get(side, "")
    one = {"hips": "Hips", "head": "Head", "clavicle": "Shoulder", "upperArm": "Arm", "lowerArm": "ForeArm",
           "hand": "Hand", "thigh": "UpLeg", "shin": "Leg", "foot": "Foot", "toe": "ToeBase"}.get(part)
    if one:
        return side + one
    name, k = re.match(r"([a-z]+)(\d+)$", part).groups()
    if name in ("spine", "neck"):
        return name.capitalize() + ("" if k == "1" else str(int(k) - 1)) if int(k) <= 10 else None
    return "%sHand%s%s" % (side, name.capitalize(), k)


def _load():
    undo = cmds.undoInfo(q=True, state=True)
    cmds.undoInfo(stateWithoutFlush=False)
    try:
        _load_hik()
    finally:
        cmds.undoInfo(stateWithoutFlush=undo)


def _load_hik():
    for p in ("mayaHIK", "mayaCharacterization"):
        if not cmds.pluginInfo(p, q=True, loaded=True):
            cmds.loadPlugin(p, quiet=True)
    # hikControlRigUtils also installs the hooks that make the Move and Rotate tools respect pins
    for s in ("hikGlobalUtils", "hikCharacterControlsUtils", "hikDefinitionUtils", "hikDefinitionOperations",
              "hikControlRigUtils", "hikControlRigOperations", "hikRigCreationUtils", "hikInputSourceUtils"):
        mel.eval('source "%s.mel"' % s)


@contextlib.contextmanager
def _quiet_build():
    """Keep two side effects out of Maya's rig builder: hikSetKeyingMode turns undo back on half-way, and the final
    refresh of the Character Controls panel fails if that panel was never opened."""
    stubs = [("hikKeyingModeOperation.mel", "hikSetKeyingMode")]
    if not cmds.about(batch=True) and not cmds.workspaceControl("hikCharacterControlsDock", exists=True):
        stubs.append(("hikDefinitionUI.mel", "hikUpdateDefinitionUI"))
    for f, proc in stubs:               # separate calls: MEL defines procs before it runs "source"
        mel.eval('source "%s"' % f)
        mel.eval("global proc %s() {}" % proc)
    try:
        yield
    finally:
        for f, _ in stubs:
            mel.eval('source "%s"' % f)


def set_mode(mode):
    """1 = the whole body follows, 2 = only the limb being moved."""
    cmds.optionVar(iv=("keyFullBody", mode))
    cmds.keyingGroup(setActiveFilter={1: "FullBody", 2: "BodyPart"}[mode])


@contextlib.contextmanager
def _steps(name):
    auto = cmds.autoKeyframe(q=True, state=True)
    now, sel = cmds.currentTime(q=True), cmds.ls(sl=True, long=True)
    undo = cmds.undoInfo(q=True, state=True)
    if name:
        cmds.undoInfo(openChunk=True, chunkName=name)
    else:
        cmds.undoInfo(stateWithoutFlush=False)
    cmds.autoKeyframe(state=False)
    cmds.refresh(suspend=True)
    # with HumanIK's keying groups active, keying one attribute keys the whole body
    groups = cmds.keyingGroup(q=True, setActiveFilter=True)
    cmds.keyingGroup(setActiveFilter="NoKeyingGroups")
    try:
        yield
    finally:
        cmds.keyingGroup(setActiveFilter=groups or "NoKeyingGroups")
        cmds.refresh(suspend=False)
        if cmds.currentTime(q=True) != now:
            cmds.currentTime(now)
        cmds.autoKeyframe(state=auto)
        sel = cmds.ls(sel)
        cmds.select(sel) if sel else cmds.select(cl=True)
        if name:
            cmds.undoInfo(closeChunk=True)
        else:
            cmds.undoInfo(stateWithoutFlush=undo)


def _parents(nodes):
    """Anatomical parent of each slot; the real hierarchy wins where it agrees on an ancestor."""
    spine = sorted((s for s in nodes if s.startswith("spine")), key=core._num)
    neck = sorted((s for s in nodes if s.startswith("neck")), key=core._num)
    out = {}
    for s in nodes:
        part, _, side = s.partition("_")
        chain = {"toe": ["foot"], "foot": ["shin"], "shin": ["thigh"], "hand": ["lowerArm"], "lowerArm": ["upperArm"],
                 "upperArm": ["clavicle"]}.get(part)
        if s == "hips":
            out[s] = None
            continue
        if chain:
            up = [c + "_" + side for c in chain] + spine[::-1]
        elif part == "thigh":
            up = []
        elif part == "clavicle":
            up = spine[::-1]
        elif part == "head":
            up = neck[::-1] + spine[::-1]
        elif s in neck:
            up = neck[:neck.index(s)][::-1] + spine[::-1]
        elif s in spine:
            up = spine[:spine.index(s)][::-1]
        else:
            name, k = re.match(r"([a-z]+)(\d+)$", part).groups()
            up = ["%s%d_%s" % (name, i, side) for i in range(int(k) - 1, 0, -1)] + ["hand_" + side]
        up = [u for u in up if u in nodes] + ["hips"]
        real = [u for u in up if nodes[s].startswith(nodes[u] + "|")]
        out[s] = (real or up)[0]
    return out


def _tpose(pos, parents, up):
    """-> {slot: R}, {slot: T-pose position}. Characters may start in any upright pose and face any way."""
    left = om.MVector(1, 0, 0)
    fwd = left ^ up
    flat = lambda v: v - up * (v * up)
    ident = om.MQuaternion()
    side = flat(pos["thigh_L"] - pos["thigh_R"])
    if side.length() < 1e-4:
        raise RuntimeError("The two thighs are at the same place in the target's start pose.")
    side.normalize()
    g = om.MQuaternion(math.atan2((side ^ left) * up, side * left), up)
    R, P = {}, {}

    def rot(slot):
        if slot in R:
            return R[slot]
        part, _, s = slot.partition("_")
        q = rot(parents[slot]) if parents[slot] else g
        limb = {"upperArm": ("lowerArm", "hand", fwd), "thigh": ("shin", "foot", -fwd)}.get(part)
        aim = {"upperArm": left, "lowerArm": left, "thigh": -up, "shin": -up}.get(part)
        if aim is not None and part.endswith("Arm") and s == "R":
            aim = -aim
        nxt = {"upperArm": "lowerArm", "lowerArm": "hand", "thigh": "shin", "shin": "foot"}.get(part)
        if aim is not None:
            q = (g if limb else q)
            v = pos[nxt + "_" + s] - pos[slot]
            if v.length() > 1e-5:
                q = q * om.MQuaternion(v.rotateBy(q), aim)
            if limb:        # a limb that starts bent shows which way its hinge folds
                w = (pos[limb[1] + "_" + s] - pos[limb[0] + "_" + s]).rotateBy(q)
                bend = w - aim * (w * aim)
                if w.length() > 1e-5 and bend.length() / w.length() > 0.14:
                    a, b = bend.normal(), limb[2]
                    q = q * om.MQuaternion(math.atan2((a ^ b) * aim, a * b), aim)
        elif part == "foot":
            q = g
            if "toe_" + s in pos:
                v = flat((pos["toe_" + s] - pos[slot]).rotateBy(g))
                if v.length() > 1e-4 and v.normal() * fwd > 0.3:
                    q = g * om.MQuaternion(v, fwd)
        elif slot[-1:] not in core.SIDES or part == "clavicle":
            q = g
        R[slot] = q.normal()
        return R[slot]

    def place(slot):
        if slot not in P:
            p = parents[slot]
            P[slot] = place(p) + (pos[slot] - pos[p]).rotateBy(rot(p)) if p else om.MVector()
        return P[slot]
    for s in pos:
        rot(s)
        place(s)
    low = min(P[f] * up for f in ("foot_L", "foot_R"))
    floor = min(pos[f] * up for f in ("foot_L", "foot_R"))
    return R, {s: p + up * (floor - low) for s, p in P.items()}


class Body(object):
    """One full-body control rig. Everything needed to find it again is stored on its group node."""

    def __init__(self, group):
        self.group = group
        self.d = json.loads(cmds.getAttr(group + "." + TAG))
        self.char = self.d["char"]
        self.rig = mel.eval('hikGetControlRig("%s")' % self.char) if cmds.objExists(self.char) else ""
        if not self.rig:
            raise RuntimeError("The HumanIK character of %s is gone. Remove it and create it again." % group)
        self._solver = None
        self._last = None

    # ---- creation
    @classmethod
    def create(cls, profile):
        _load()
        rows = core.compact([r for r in profile["rows"] if r["joint"] or r["ctrl"] or r["ik"]])
        rows = [r for r in rows if r["joint"] or r["ctrl"]]
        have = {r["slot"] for r in rows}
        miss = [s for s in NEEDED if s not in have]
        if miss:
            raise RuntimeError("Full body needs these parts mapped on the target: " + ", ".join(miss))
        probe = core.Retargeter(profile, target_only=True)
        rest = probe.tgt
        nodes, owner = {}, {}
        for r in rows:                              # two controls may share one joint
            n = r["joint"] or r["ctrl"]
            if n not in owner and hik_name(r["slot"]):
                nodes[r["slot"]] = n
                owner[n] = r["slot"]
        miss = [s for s in NEEDED if s not in nodes]
        if miss:
            raise RuntimeError("These parts share a joint with another part: " + ", ".join(miss))
        pos = {s: probe._tp(s) for s in nodes}
        parents = _parents(nodes)
        R, P = _tpose(pos, parents, probe.up)
        ns = cmds.namespaceInfo(currentNamespace=True, absoluteName=True)
        # HumanIK switches undo off for parts of this, so a half undo would break the scene: Remove is the way back
        with _steps(None):
            cmds.namespace(set=":")
            group = None
            try:
                # in the scene before anything can fail, so a half-made setup can always be removed
                group = cmds.createNode("transform", n="FullBody", skipSelect=True)
                cmds.addAttr(group, ln=TAG, dt="string")
                data = dict(char="", helper={}, rows=rows, root=profile["tgt_root"], tgt_rest=profile["tgt_rest"],
                            R={s: list(q) for s, q in R.items()}, nodes=nodes, fk0={},
                            rest={s: [list(rest[n][0]), list(pos[s])] for s, n in nodes.items()},
                            arms=profile["arms"], legs=profile["legs"])
                save = lambda: cmds.setAttr(group + "." + TAG, json.dumps(data), type="string")
                save()
                hide = cmds.createNode("transform", n="FullBody_helper", p=group, skipSelect=True)
                cmds.setAttr(hide + ".v", 0)
                for s in sorted(nodes, key=lambda x: cls._depth(x, parents)):
                    up = data["helper"].get(parents[s]) if parents[s] else hide
                    j = cmds.createNode("joint", n="fb_" + s, p=up, skipSelect=True)
                    j = cmds.ls(j, long=True)[0]
                    cmds.xform(j, ws=True, t=[om.MDistance.internalToUI(v) for v in P[s]])
                    data["helper"][s] = j
                data["char"] = mel.eval('hikCreateCharacter("FullBodyHIK")')
                save()
                ids = {mel.eval("GetHIKNodeName(%d)" % i): i for i in range(mel.eval("hikGetNodeCount()"))}
                for s, j in data["helper"].items():
                    mel.eval('hikSetCharacterObject("%s","%s",%d,0)' % (j, data["char"], ids[hik_name(s)]))
                mel.eval('hikCharacterLock("%s",1,1)' % data["char"])
                if not cmds.getAttr(data["char"] + ".InputCharacterizationLock"):
                    raise RuntimeError("HumanIK refused the helper skeleton. Check the mapping and the start pose.")
                with _quiet_build():
                    mel.eval('hikDoCreateControlRig("%s",1.0)' % data["char"])
                fk = cls._fk(data)
                data["fk0"] = {s: list(core.unit_rows(core.world(n))) for s, n in fk.items()}
                save()
                body = cls(group)
                body.pin_preset("feet")
                body.match_target()
            except Exception:
                if group:
                    remove(group)
                raise
            finally:
                cmds.namespace(set=ns)
        set_mode(1)
        return body

    @staticmethod
    def _depth(slot, parents):
        n = 0
        while parents[slot]:
            slot, n = parents[slot], n + 1
        return n

    @staticmethod
    def _fk(data):
        rig = mel.eval('hikGetControlRig("%s")' % data["char"])
        out = {}
        for s in data["helper"]:
            c = cmds.listConnections("%s.%s" % (rig, hik_name(s)), s=True, d=False) or []
            if c:
                out[s] = cmds.ls(c[0], long=True)[0]
        return out

    # ---- rig access
    def fk(self):
        return self._fk(self.d)

    def effector(self, name):
        c = cmds.listConnections("%s.%s" % (self.rig, name), s=True, d=False, type="hikIKEffector") or []
        return c[0] if c else None

    def effectors(self):
        n = mel.eval("GetHIKEffectorCount()")
        found = (self.effector(mel.eval("GetHIKEffectorName(%d)" % i)) for i in range(n))
        return [e for e in found if e]

    def plugs(self):
        """Everything that makes up a pose of the control rig."""
        out = []
        for s, n in self.fk().items():
            out += [n + "." + a for a in (("tx", "ty", "tz") if s == "hips" else ()) + ("rx", "ry", "rz")]
        for e in self.effectors():
            out += [e + "." + a for a in ("tx", "ty", "tz", "rx", "ry", "rz")]
        return out

    def sync(self):
        # in "limb only" mode HumanIK would update just the selected limbs
        mode = cmds.optionVar(q="keyFullBody") if cmds.optionVar(ex="keyFullBody") else 1
        cmds.optionVar(iv=("keyFullBody", 1))
        try:
            mel.eval('hikSyncControlRig("%s")' % self.rig)
        finally:
            cmds.optionVar(iv=("keyFullBody", mode))

    # ---- pins
    def pins(self):
        return {n: int(cmds.getAttr(self.effector(n) + ".pinning")) for _, n in PINS if self.effector(n)}

    def set_pin(self, name, move, turn):
        cmds.setAttr(self.effector(name) + ".pinning", int(bool(move)) + 2 * int(bool(turn)))

    def pin_preset(self, key):
        for n in self.pins():
            on = n in PRESETS[key]
            self.set_pin(n, on, on)

    # ---- target -> control rig
    def read_target(self):
        """-> ({slot: helper world rotation}, hips position)"""
        out = {}
        for s, n in self.d["nodes"].items():
            d = core.quat(om.MMatrix(self.d["rest"][s][0])).inverse() * core.quat(core.world(n))
            out[s] = (om.MQuaternion(self.d["R"][s]).inverse() * d).normal()
        return out, core.pivot(self.d["nodes"]["hips"])

    @contextlib.contextmanager
    def _fk_only(self):
        """FK alone drives the solver, so stale effectors cannot pull the pose."""
        old = []
        for e in self.effectors():
            for a in ("reachTranslation", "reachRotation"):
                old.append((e + "." + a, cmds.getAttr(e + "." + a)))
        try:
            for p, _ in old:
                cmds.setAttr(p, 0)
            yield
        finally:
            for p, v in old:
                cmds.setAttr(p, v)

    def _pose(self, pose, fk):
        rots, hips = pose
        for s in sorted(fk, key=lambda x: fk[x].count("|")):
            core.set_world_rotation(fk[s], om.MMatrix(self.d["fk0"][s]) * rots[s].asMatrix())
            if s == "hips":
                core.set_world_pivot(fk[s], hips)
        self.sync()

    def match_target(self):
        with self._fk_only():
            self._pose(self.read_target(), self.fk())

    def capture(self, start, end, progress=None):
        """Copy the target's animation onto the control rig, a key on every frame."""
        frames = range(int(start), int(end) + 1)
        if not frames:
            raise RuntimeError("The end frame is before the start frame.")
        with _steps("CaptureFullBody"):
            poses = []
            for f in frames:
                cmds.currentTime(f)
                poses.append(self.read_target())
            fk, plugs = self.fk(), self.plugs()
            cmds.cutKey(plugs, time=(frames[0], frames[-1]), clear=True)
            with self._fk_only():
                for i, f in enumerate(frames):
                    cmds.currentTime(f)
                    self._pose(poses[i], fk)
                    cmds.setKeyframe(plugs, time=f)
                    if progress and progress(i + 1, len(frames)) is False:
                        return False
        return True

    # ---- keys
    def key(self, blend=0):
        """Key the pose now. With blend > 0 it is an edit on top of the motion that fades out over that many frames."""
        plugs, now = self.plugs(), cmds.currentTime(q=True)
        if blend and not cmds.keyframe(plugs, q=True, keyframeCount=True):
            raise RuntimeError("There is no motion to blend with. Copy the motion to the body first, or set Fade to 0.")
        want = [cmds.getAttr(p) for p in plugs]
        with _steps("KeyFullBody"):
            if not blend:
                cmds.setKeyframe(plugs)
                return
            layer = self.d.get("layer")
            if not layer or not cmds.objExists(layer):
                layer = self.d["layer"] = cmds.animLayer("FullBody_edits")
                cmds.animLayer(layer, e=True, attribute=plugs)
                cmds.setAttr(self.group + "." + TAG, json.dumps(self.d), type="string")
            # add angles per axis. Adding attributes resets this, and the default differs between window and batch
            cmds.setAttr(layer + ".rotationAccumulationMode", 0)
            # the motion without the edits, at this frame
            cmds.setAttr(layer + ".mute", True)
            cmds.currentTime(now + 1)
            cmds.currentTime(now)
            base = [cmds.getAttr(p) for p in plugs]
            cmds.setAttr(layer + ".mute", False)
            delta = {}
            for i in range(0, len(plugs), 3):
                w, b = want[i:i + 3], base[i:i + 3]
                if plugs[i].endswith(".rx"):    # shortest way round, or the fade would spin
                    order = cmds.getAttr(plugs[i][:-3] + ".rotateOrder")
                    e = [om.MEulerRotation([x * om.MAngle.uiToInternal(1.0) for x in v], order) for v in (w, b)]
                    e = e[0].closestSolution(e[1])
                    w = [om.MAngle.internalToUI(x) for x in (e.x, e.y, e.z)]
                for p, x, y in zip(plugs[i:i + 3], w, b):
                    delta[p] = x - y
            times = (now - blend, now, now + blend)
            values = {}
            for p in plugs:
                curve = (cmds.animLayer(layer, q=True, findCurveForPlug=p) or [None])[0]
                values[p] = [(cmds.keyframe(curve, q=True, eval=True, time=(t, t)) or [0])[0] if curve else 0
                             for t in times]
                values[p][1] = delta[p]
            # all keys first, then the values: rotation curves can be linked, so keying Y would reset X
            for t in times:
                cmds.setKeyframe(plugs, animLayer=layer, time=t, identity=True)
            for p in plugs:
                curve = cmds.animLayer(layer, q=True, findCurveForPlug=p)[0]
                for t, v in zip(times, values[p]):
                    cmds.keyframe(curve, e=True, time=(t, t), valueChange=v)
            cmds.currentTime(now + 1)

    # ---- control rig -> target
    def solver(self):
        if self._solver is None:
            helper, by = self.d["helper"], {n: s for s, n in self.d["nodes"].items()}
            p = core.new_profile()
            rows = []
            for r in self.d["rows"]:
                s = by.get(r["joint"] or r["ctrl"])
                rows.append(dict(r, source=helper[s] if s else ""))
            stored = {}
            for s, j in helper.items():
                q = om.MQuaternion(self.d["R"][s]).inverse()
                stored[j] = [list(q.asMatrix()), self.d["rest"][s][1]]
            p.update(src_root=helper["hips"], tgt_root=self.d["root"], rows=rows, match="off", scale=1.0,
                     arms=self.d["arms"], legs=self.d["legs"], foot_lock=False, tgt_rest=self.d["tgt_rest"],
                     pole_fade=[0.5, 3.0],      # same proportions, so even a slight bend shows the right plane
                     src_rest=dict(kind="stored", frame=1, stored=stored))
            self._solver = core.Retargeter(p)
        return self._solver

    def _sign(self, state):
        out = [cmds.currentTime(q=True)]
        for q, v in state.values():
            out += [q.x, q.y, q.z, q.w, v.x, v.y, v.z]
        for n in self.d["nodes"].values():
            out += list(core.world(n))
        return out

    def follow(self):
        """Bring the target to the body's pose. Does nothing while neither of them changed; the target is watched
        too because its own animation puts it back whenever Maya re-evaluates the frame."""
        s = self.solver()
        state = s.read()
        if self._last and max(abs(a - b) for a, b in zip(self._sign(state), self._last)) < 1e-6:
            return False
        with core._keep_scene():
            s.apply(state)
        self._last = self._sign(state)
        return True

    def bake(self, start, end, progress=None):
        return self.solver().bake(start, end, progress)


def find(root=None):
    """Full-body setups in the scene, for one target or for all."""
    out = []
    for a in cmds.ls("*." + TAG, r=True) or []:
        g = a.rsplit(".", 1)[0]
        try:
            if root is None or json.loads(cmds.getAttr(a))["root"] == root:
                out.append(g)
        except (TypeError, ValueError, KeyError):
            pass
    return out


def remove(group):
    """Delete the control rig, HumanIK character and helper. The target keeps its current pose and keys."""
    _load()
    with _steps("RemoveFullBody"):
        _remove(group)


def _remove(group):
    d = json.loads(cmds.getAttr(group + "." + TAG))
    groups = set(cmds.ls(type="keyingGroup"))
    mine = {g for g in groups if d.get("char") and g.startswith(d["char"] + "_")}
    if d.get("char") and cmds.objExists(d["char"]):
        mel.eval('hikDeleteCharacter("%s")' % d["char"])
    for n in [d.get("layer"), group] + sorted(mine):
        if n and cmds.objExists(n):
            cmds.delete(n)
