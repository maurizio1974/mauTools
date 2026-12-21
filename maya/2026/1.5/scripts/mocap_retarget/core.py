"""Retargeting maths and scene access (no UI).

Every body part has a world rotation in the source start pose and in the target start pose.
  A = rotation that takes the target start pose onto the source start pose (start poses may differ)
  D = rotation of the source from its start pose to the current frame
  target world = correction * target start * A * D        (Maya row-vector order)
A part's Follow amount scales how far it turns compared with the part it hangs from, and its rotation offset adds to
that; D is then replaced by motion(). Its translate offset moves the control, see Retargeter.shift().
"""
import contextlib
import base64
import json
import zlib
import math
import os
import re

import maya.api.OpenMaya as om
import maya.cmds as cmds

SIDES = ("L", "R")
FINGERS = ("thumb", "index", "middle", "ring", "pinky")
REST_KINDS = ("bind", "zero", "frame", "stored")
COLUMNS = ("source", "joint", "ctrl", "ik")      # "ik" = IK control on hand/foot, pole vector on lowerArm/shin


# ------------------------------------------------------------------ names and auto-mapping

def leaf(node):
    return node.split("|")[-1].split(":")[-1]


_NOISE = {"fk", "ctl", "ctrl", "control", "con", "cnt", "jnt", "joint", "jt", "bind", "def", "skin", "anim",
          "m", "c", "x", "mid", "center", "bip", "rig", "ik", "pole", "pv", "upv", "vector", "polevector", "geo"}
_SKIP = {"twist", "roll", "end", "tip", "nub", "extra", "helper", "offset", "grp", "group", "metacarpal", "part",
         "sub", "bend", "reference", "cup", "switch", "fkik", "ikfk", "hybrid", "aim", "spline", "target", "heel"}
_PARTS = (
    ("hips", r"hips?|pelvis|cog|root|body|waist"), ("spine", r"spine|chest|upperchest|torso|abdomen"),
    ("neck", r"neck"), ("head", r"head"), ("shoulder", r"shoulder"),
    ("clavicle", r"clavicle|clav|collar|collarbone|scapula"), ("upperArm", r"arm|upperarm|uparm"),
    ("lowerArm", r"forearm|lowerarm|loarm|elbow"), ("hand", r"hand|wrist"),
    ("thigh", r"upleg|upperleg|thigh"), ("shin", r"leg|lowerleg|loleg|shin|calf|knee"),
    ("foot", r"foot|ankle"), ("toe", r"toes?|toebase|ball"),
)
_PHALANX = {"proximal": 1, "medial": 2, "intermediate": 2, "distal": 3}


# FBF studio rigs. Controls end in _cont; of the many joint chains only _SKIN has a bind pose and follows every mode.
_FBF = [(re.compile("^" + rx + "$"), kind, part) for rx, kind, part in (
    (r"C_spine_body_cont|C_pelvis_.*jDef_SKIN", "fk", "hips"),
    (r"C_spine_FK_A_(\d)_cont|Spine_C_spine_(\d)_jDef_SKIN", "fk", "spine"),
    (r"C_neck_FK_([0-2])_cont|C_neck_([0-2])_jDef_SKIN", "fk", "neck"),
    (r"C_neck_FK_3_cont|C_neck_3_jDef_SKIN", "fk", "head"),
    (r"[LR]_FBF_arm_(?:shoulder_cont|collar_jDef_SKIN)", "fk", "clavicle"),
    (r"[LR]_FBF_arm_(?:FK_upArm_cont|up_0_jDef_SKIN)", "fk", "upperArm"),
    (r"[LR]_FBF_arm_(?:Mocap_lowArm_cont|low_0_jDef_SKIN)", "fk", "lowerArm"),     # parent of FK_lowArm and FK_hand
    (r"[LR]_FBF_arm_(?:FK_hand_cont|hand_jDef_SKIN)", "fk", "hand"),
    (r"[LR]_FBF_leg_(?:FK_upLeg_cont|up_0_jDef_SKIN)", "fk", "thigh"),
    (r"[LR]_FBF_leg_(?:FK_lowLeg_cont|low_0_jDef_SKIN)", "fk", "shin"),
    (r"[LR]_FBF_leg_(?:FK_foot_cont|foot_jDef_SKIN)", "fk", "foot"),
    (r"[LR]_FBF_leg_(?:FK_ball_cont|ball_jDef_SKIN)", "fk", "toe"),
    (r"[LR]_FBF_arm_IK_hand_cont", "ik", "hand"), (r"[LR]_FBF_leg_IK_foot_cont", "ik", "foot"),
    (r"[LR]_FBF_arm_poleVector_cont", "pole", "lowerArm"), (r"[LR]_FBF_leg_poleVector_cont", "pole", "shin"),
    (r"[LR]_FBF_finger1_Thumb_([0-2])_(?:cont|jDef_SKIN)", "fk", "thumb"),
    (r"[LR]_FBF_finger2_Index_([1-3])_(?:cont|jDef_SKIN)", "fk", "index"),         # 0 is the metacarpal
    (r"[LR]_FBF_finger3_Middle_([1-3])_(?:cont|jDef_SKIN)", "fk", "middle"),
    (r"[LR]_FBF_finger4_Ring_([1-3])_(?:cont|jDef_SKIN)", "fk", "ring"),
    (r"[LR]_FBF_finger5_Pinky_([1-3])_(?:cont|jDef_SKIN)", "fk", "pinky"))]


def _classify_fbf(name):
    for rx, kind, part in _FBF:
        m = rx.match(name)
        if m:
            k = next((int(g) for g in m.groups() if g), 0)
            return kind, part, name[0] if name[0] in SIDES else "", k
    return None


def classify(name):
    """-> (kind, part, side, index) or None. kind is 'fk', 'ik' or 'pole'."""
    m = re.match(r"^(arm|leg|spine|neck|shoulder|body|foot)_([LRC])\d+_(.*?)_?ctl$", name)   # mGear
    if m:
        part, side, rest = m.group(1), m.group(2).replace("C", ""), m.group(3)
        fk = re.match(r"fk(\d+)$", rest)
        limb = {"arm": ("upperArm", "lowerArm", "hand"), "leg": ("thigh", "shin", "foot")}.get(part)
        if limb and fk and int(fk.group(1)) < 3:
            return "fk", limb[int(fk.group(1))], side, 0
        if limb and rest in ("ik", "upv"):
            return ("ik", limb[2], side, 0) if rest == "ik" else ("pole", limb[1], side, 0)
        if part in ("spine", "neck") and fk:
            return "fk", part, "", int(fk.group(1))
        if part == "neck" and rest == "head":
            return "fk", "head", "", 0
        if part == "body" and not rest:
            return "fk", "hips", "", 0
        if part == "shoulder" and not rest:
            return "fk", "clavicle", side, 0
        return None
    tokens = [t.lower() for t in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", name)]
    side, idx, words, kind = "", None, [], "fk"
    for t in tokens:
        if t in _SKIP:
            return None
        if t in ("left", "l", "lf", "lft"):
            side = "L"
        elif t in ("right", "r", "rt", "rgt"):
            side = "R"
        elif t.isdigit():
            idx = int(t) if idx is None else idx
        elif t in _PHALANX:
            idx = _PHALANX[t]
        else:
            if t in ("pole", "pv", "upv", "polevector"):
                kind = "pole"
            elif t == "ik" and kind == "fk":
                kind = "ik"
            if t not in _NOISE:
                words.append(t)
    core = "".join(words)
    if side:
        m = re.match(r"^(?:hand)?(thumb|index|middle|ring|pinky|little)(?:finger)?$", core)
        if m and kind == "fk":
            return kind, m.group(1).replace("little", "pinky"), side, idx or 0
        if core == "hip":
            core = "thigh"
    if kind == "ik":
        part = "hand" if re.match(r"^(arm|hand|wrist)$", core) else "foot" if re.match(r"^(leg|foot|ankle)$", core) else None
        return (kind, part, side, 0) if part and side else None
    if kind == "pole":
        part = "lowerArm" if re.match(r"^(arm|elbow|hand)$", core) else "shin" if re.match(r"^(leg|knee|foot)$", core) else None
        return (kind, part, side, 0) if part and side else None
    for part, rx in _PARTS:
        if re.match("^(?:%s)$" % rx, core):
            if (part in ("hips", "spine", "neck", "head")) == bool(side):
                return None
            return kind, part, side, idx or 0
    return None


def _strip_prefix(names):
    """Remove a shared prefix such as 'Character1_' or 'mixamorig_'."""
    if len(names) < 4:
        return {n: n for n in names}
    p = os.path.commonprefix(names)
    p = p[:p.rfind("_") + 1]
    return {n: n[len(p):] for n in names}


def detect(nodes):
    """-> {(kind, part, side): [nodes in chain order]}"""
    short = _strip_prefix([leaf(n) for n in nodes])
    found = {}
    fbf = {n: _classify_fbf(leaf(n)) for n in nodes}
    use_fbf = sum(1 for c in fbf.values() if c) >= 15      # then everything else (facial, push, ribbons) is noise
    for n in nodes:
        c = fbf[n] if use_fbf else classify(short[leaf(n)])
        if c:
            found.setdefault(c[:3], []).append((n.count("|"), c[3], len(leaf(n)), n))
    out = {k: [v[-1] for v in sorted(vals)] for k, vals in found.items()}
    for k, vals in found.items():
        if k[1] in FINGERS:
            out[k] = [v[-1] for v in sorted(vals, key=lambda v: (v[1], v[0]))]
    for s in SIDES:      # "shoulder" is the collar bone in some rigs and the upper arm in others
        sh = out.pop(("fk", "shoulder", s), None)
        if sh:
            has_clav = ("fk", "clavicle", s) in out
            has_arm = ("fk", "upperArm", s) in out
            key = ("fk", "upperArm" if has_clav or not has_arm else "clavicle", s)
            out.setdefault(key, sh)
    h = out.get(("fk", "hips", ""))
    if h:
        rank = ("hips", "pelvis", "hip", "rootx", "body", "cog", "waist", "root")
        def key(n):
            name = re.sub(r"[^a-z]", "", short[leaf(n)].lower())
            # the main body control moves everything, so it wins over an FK-only root
            return next((i for i, r in enumerate(rank) if r in name and not name.startswith("fk")), 99)
        out[("fk", "hips", "")] = sorted(h, key=key)
    return out


def _pick(seq, k, n):
    if not seq:
        return ""
    return seq[-1] if n == 1 else seq[int(round(k * (len(seq) - 1) / float(n - 1)))]


def key_range(root):
    """First and last key on a skeleton, or None."""
    keys = [t for n in scan(root)[0][:6] for t in (cmds.keyframe(n, q=True, timeChange=True) or [])]
    return (int(math.floor(min(keys))), int(math.ceil(max(keys)))) if keys else None


def scan(root):
    """-> (joints, controls) at and below root."""
    root = cmds.ls(root, long=True)[0]
    below = cmds.listRelatives(root, ad=True, f=True, type="transform") or []
    nodes = [root] + sorted(below, key=lambda n: n.count("|"))
    joints = [n for n in nodes if cmds.nodeType(n) == "joint"]
    ctrls = []
    for n in nodes:
        shapes = cmds.listRelatives(n, s=True, f=True, ni=True) or []
        if any(cmds.nodeType(s) in ("nurbsCurve", "nurbsSurface") for s in shapes):
            ctrls.append(n)
    return joints, [c for c in ctrls if c not in joints] or []


def automap(src_root, tgt_root):
    """Guess rows: [{slot, source, joint, ctrl, ik}]"""
    s = detect(scan(src_root)[0]) if src_root else {}
    joints, ctrls = scan(tgt_root)
    j, c = detect(joints), detect(ctrls)
    rows = []

    def first(d, kind, part, side):
        return (d.get((kind, part, side)) or [""])[0]

    def add(slot, source, joint, ctrl, ik=""):
        if joint or ctrl or ik:
            rows.append(dict(slot=slot, source=source, joint=joint, ctrl=ctrl, ik=ik))

    add("hips", first(s, "fk", "hips", ""), first(j, "fk", "hips", ""), first(c, "fk", "hips", ""))
    for part in ("spine", "neck"):
        sl, jl, cl = (d.get(("fk", part, ""), []) for d in (s, j, c))
        n = len(cl) or len(jl)
        for k in range(n):
            add("%s%d" % (part, k + 1), _pick(sl, k, n), _pick(jl, k, n), _pick(cl, k, n))
    add("head", first(s, "fk", "head", ""), first(j, "fk", "head", ""), first(c, "fk", "head", ""))
    for side in SIDES:
        for part in ("clavicle", "upperArm", "lowerArm", "hand", "thigh", "shin", "foot", "toe"):
            ik = first(c, "ik", part, side) or first(c, "pole", part, side)
            add("%s_%s" % (part, side), first(s, "fk", part, side), first(j, "fk", part, side),
                first(c, "fk", part, side), ik)
        for f in FINGERS:
            sl, jl, cl = (d.get(("fk", f, side), []) for d in (s, j, c))
            for k in range(min(3, len(cl) or len(jl))):
                add("%s%d_%s" % (f, k + 1, side), sl[k] if k < len(sl) else "", jl[k] if k < len(jl) else "",
                    cl[k] if k < len(cl) else "")
    return rows


SLOTS = ["hips"] + ["spine%d" % i for i in range(1, 7)] + ["neck1", "neck2", "neck3", "head"] + [
    "%s_%s" % (p, s) for s in SIDES for p in
    ("clavicle", "upperArm", "lowerArm", "hand", "thigh", "shin", "foot", "toe") +
    tuple("%s%d" % (f, k) for f in FINGERS for k in (1, 2, 3))]


def mapped(row):
    return any(row[c] for c in COLUMNS)


def all_rows(rows=(), found=()):
    """Every body part in order. Cells already in 'rows' win; 'found' only fills empty ones."""
    have = {}
    for r in list(rows) + list(found):
        old = have.setdefault(r["slot"], dict(r))
        for c in COLUMNS:
            old[c] = old[c] or r[c]
    order = list(SLOTS)
    for s in have:                  # very long spines or necks
        if s not in order:
            part = re.match(r"[a-z]+", s).group(0)
            order.insert(max(i for i, o in enumerate(order) if o.startswith(part)) + 1, s)
    return [have.get(s) or dict(slot=s, source="", joint="", ctrl="", ik="") for s in order]


def compact(rows):
    """Close numbering gaps left by hand mapping: spine1, spine3 -> spine1, spine2."""
    count, out = {}, []
    for r in rows:
        m = re.match(r"([a-z]+)\d+(_[LR])?$", r["slot"])
        if m:
            k = m.group(1), m.group(2) or ""
            count[k] = count.get(k, 0) + 1
            r = dict(r, slot="%s%d%s" % (k[0], count[k], k[1]))
        out.append(r)
    return out


_SIDE_WORDS = (("Left", "Right"), ("left", "right"), ("LEFT", "RIGHT"), ("Lf", "Rt"), ("lf", "rt"), ("Lft", "Rgt"),
               ("lft", "rgt"), ("L", "R"), ("l", "r"))


def opposite(node):
    """The same control or joint on the other side, found by name, or ''."""
    name = node.split("|")[-1]
    ns, short = name.rpartition(":")[::2]
    best = ""
    for pair in _SIDE_WORDS:
        for a, b in (pair, pair[::-1]):
            # whole words only: L_arm, arm_L, LeftArm, armL, but not the l in "elbow"
            end = r"(?![a-z])" if len(a) > 1 or a.isupper() else r"(?![A-Za-z])"
            start = r"(?<![A-Za-z])" if a[0].islower() else r"(?<![A-Z])"
            new = re.sub(start + a + end, b, short)
            if new == short:
                continue
            for n in cmds.ls((ns + ":" if ns else "") + new, long=True, type="transform") or []:
                same = len(os.path.commonprefix([n.split("|"), node.split("|")]))
                if not best or same > best[0]:
                    best = (same, n)
            if best:
                return best[1]
    return ""


def fill_other_side(rows):
    """Copy what is mapped on one side to the empty cells of the other. Returns the number of cells filled."""
    by, n = {r["slot"]: r for r in rows}, 0
    for r in rows:
        if r["slot"][-2:] not in ("_L", "_R"):
            continue
        twin = by.get(r["slot"][:-1] + ("R" if r["slot"][-1] == "L" else "L"))
        for c in COLUMNS:
            if twin and r[c] and not twin[c]:
                twin[c] = opposite(r[c])
                n += bool(twin[c])
    return n


# ------------------------------------------------------------------ scene access

_paths = None


def _dag(node):
    if isinstance(node, om.MDagPath):
        return node
    if _paths is not None:
        if node not in _paths:
            _paths[node] = om.MSelectionList().add(node).getDagPath(0)
        return _paths[node]
    return om.MSelectionList().add(node).getDagPath(0)


def world(node):
    return _dag(node).inclusiveMatrix()


def pivot(node):
    d = _dag(node)
    return om.MVector(om.MFnTransform(d).rotatePivot(om.MSpace.kTransform) * d.inclusiveMatrix())


def linear(m):
    """Rotation/scale part only."""
    v = list(m)
    v[12:15] = [0, 0, 0]
    return om.MMatrix(v)


def unit_rows(m):
    v = list(m)
    out = []
    for i in range(3):
        r = om.MVector(v[i * 4:i * 4 + 3]).normal()
        out += [r.x, r.y, r.z, 0]
    return om.MMatrix(out + [0, 0, 0, 1])


def quat(m):
    return om.MTransformationMatrix(unit_rows(m)).rotation(asQuaternion=True).normal()


def _settable(node, attrs):
    return [a for a in attrs if cmds.getAttr("%s.%s" % (node, a), settable=True)]


class _Handle(object):
    """What posing a node needs, looked up once. Writes straight to the node: no undo, no auto-key."""

    def __init__(self, node):
        self.dag = _dag(node)
        fn = om.MFnTransform(self.dag)
        self.before = fn.rotateOrientation(om.MSpace.kTransform).asMatrix().inverse()
        self.after = None
        if self.dag.hasFn(om.MFn.kJoint):
            jo = [cmds.getAttr("%s.jointOrient%s" % (node, a)) * om.MAngle.uiToInternal(1.0) for a in "XYZ"]
            self.after = om.MEulerRotation(jo).asMatrix().inverse()
        self.order = cmds.getAttr(node + ".rotateOrder")
        plugs = [fn.findPlug(k + a, False) for k in ("rotate", "translate") for a in "XYZ"]
        free = [bool(_settable(node, [k + a])) for k in "rt" for a in "xyz"]
        self.r, self.t = list(zip(plugs, free))[:3], list(zip(plugs, free))[3:]

    @property
    def direct(self):
        """False while something drives it: then Maya's own commands have to sort it out."""
        return not any(p.isDestination or p.parent().isDestination for p, _ in self.r + self.t)

    def values(self):
        return [p.asDouble() for p, _ in self.r + self.t]

    def rotate(self, desired):
        r = self.before * unit_rows(linear(desired) * linear(self.dag.exclusiveMatrix()).inverse())
        if self.after is not None:
            r = r * self.after
        prev = om.MEulerRotation([p.asDouble() for p, _ in self.r], self.order)
        e = om.MTransformationMatrix(r).rotation().reorder(self.order).closestSolution(prev)
        for (p, free), v in zip(self.r, (e.x, e.y, e.z)):
            if free:
                p.setDouble(v)

    def move(self, pos):
        delta = (pos - pivot(self.dag)) * linear(self.dag.exclusiveMatrix()).inverse()
        for (p, free), v in zip(self.t, (delta.x, delta.y, delta.z)):
            if free:
                p.setDouble(p.asDouble() + v)


_handles = None


@contextlib.contextmanager
def quick(handles):
    """Pose through direct handles while Live runs. 'handles' is a dict that is kept between calls."""
    global _handles, _paths
    _handles, _paths = handles, handles.setdefault("", {})
    try:
        yield
    finally:
        _handles = _paths = None


def _handle(node):
    """The direct handle for a node, or None when it has to be posed the normal way."""
    if _handles is None:
        return None
    if node not in _handles:
        _handles[node] = _Handle(node)
    return _handles[node] if _handles[node].direct else None


def set_world_rotation(node, desired):
    """Rotate node so that its world axes match 'desired'. Copes with joint orients, rotate axes and mirrored parents."""
    h = _handle(node)
    if h:
        return h.rotate(desired)
    d = _dag(node)
    fn = om.MFnTransform(d)
    local = unit_rows(linear(desired) * linear(d.exclusiveMatrix()).inverse())
    ra = fn.rotateOrientation(om.MSpace.kTransform).asMatrix()
    r = ra.inverse() * local
    if d.hasFn(om.MFn.kJoint):
        jo = [cmds.getAttr("%s.jointOrient%s" % (node, a)) * om.MAngle.uiToInternal(1.0) for a in "XYZ"]
        r = r * om.MEulerRotation(jo).asMatrix().inverse()
    prev = [cmds.getAttr("%s.rotate%s" % (node, a)) * om.MAngle.uiToInternal(1.0) for a in "XYZ"]
    order = cmds.getAttr(node + ".rotateOrder")
    e = om.MTransformationMatrix(r).rotation().reorder(order).closestSolution(om.MEulerRotation(prev, order))
    for a, v in zip("XYZ", (e.x, e.y, e.z)):
        if cmds.getAttr("%s.rotate%s" % (node, a), settable=True):
            cmds.setAttr("%s.rotate%s" % (node, a), om.MAngle.internalToUI(v))


def set_world_pivot(node, pos):
    h = _handle(node)
    if h:
        return h.move(pos)
    d = _dag(node)
    delta = (pos - pivot(node)) * linear(d.exclusiveMatrix()).inverse()
    for a, v in zip("XYZ", (delta.x, delta.y, delta.z)):
        p = "%s.translate%s" % (node, a)
        if cmds.getAttr(p, settable=True):
            cmds.setAttr(p, cmds.getAttr(p) + om.MDistance.internalToUI(v))


def set_translate(node, v):
    """The translate channels themselves, in cm."""
    h = _handle(node)
    if h:
        for (p, free), x in zip(h.t, v):
            if free:
                p.setDouble(x)
        return
    for a, x in zip(MOVES[:3], v):
        if _settable(node, [a]):
            cmds.setAttr(node + "." + a, om.MDistance.internalToUI(x))


def bind_matrix(joint):
    """World matrix of a joint at bind time, from its skinCluster or bindPose node."""
    for plug in cmds.listConnections(joint + ".worldMatrix[0]", s=False, d=True, p=True, type="skinCluster") or []:
        m = re.match(r"(.+)\.matrix\[(\d+)\]$", plug)
        if m:
            return om.MMatrix(cmds.getAttr("%s.bindPreMatrix[%s]" % m.groups())).inverse()
    for plug in cmds.listConnections(joint + ".message", s=False, d=True, p=True, type="dagPose") or []:
        m = re.match(r"(.+)\.members\[(\d+)\]$", plug)
        if m and cmds.getAttr(m.group(1) + ".bindPose"):
            return om.MMatrix(cmds.getAttr("%s.worldMatrix[%s]" % m.groups()))
    return None


@contextlib.contextmanager
def _keep_scene():
    """Temporarily pose things: no auto-key, no undo entries."""
    auto = cmds.autoKeyframe(q=True, state=True)
    undo = cmds.undoInfo(q=True, state=True)
    now = cmds.currentTime(q=True)
    cmds.undoInfo(stateWithoutFlush=False)      # first: the commands below would land in the undo queue and clear redo
    cmds.autoKeyframe(state=False)
    try:
        yield
    finally:
        if cmds.currentTime(q=True) != now:
            cmds.currentTime(now)
        cmds.autoKeyframe(state=auto)
        cmds.undoInfo(stateWithoutFlush=undo)


@contextlib.contextmanager
def _zeroed(joints, ctrls, put=None):
    """put: other values to set meanwhile, {node: {attribute: value}}"""
    old = []
    put = {n + "." + a: x for n, v in (put or {}).items() for a, x in v.items() if _settable(n, [a])}
    for n in list(joints) + list(ctrls):
        attrs = ["rx", "ry", "rz"] + (["tx", "ty", "tz"] if n in ctrls else [])
        for a in _settable(n, attrs):
            old.append((n + "." + a, cmds.getAttr(n + "." + a)))
    try:
        for p, _ in old:
            cmds.setAttr(p, 0)
        for p, x in put.items():
            old.append((p, cmds.getAttr(p)))
            cmds.setAttr(p, x)
        yield
    finally:
        for p, v in reversed(old):
            cmds.setAttr(p, v)


# ------------------------------------------------------------------ settings

def new_profile():
    return dict(src_root="", tgt_root="", rows=[],
                src_rest=dict(kind="bind", frame=1, stored={}), tgt_rest=dict(kind="bind", frame=1, stored={}),
                match="limbs",            # how start poses are aligned: limbs | body | off
                arms="fk", legs="ik", scale=0.0, height=0.0, in_place=False, foot_lock=True, corrections={},
                pole_fade=[8.0, 25.0],
                range=None,               # [start, end]
                home={},                  # the target before this tool first moved it: {node: {attribute: value}}
                unlocked={})              # Translate channels the rig had locked: {node: [attributes]}


def save_profile(p, path):
    d = json.loads(json.dumps(p))
    for r, own in zip(d["rows"], p["rows"]):
        v = values(own)                   # the file holds values, not keys
        for k in ("node",) + NOTES:
            r.pop(k, None)
        for i, x in enumerate(v):
            if x != PLAIN[i]:
                _note(r, i, x)
        for c in COLUMNS:
            r[c] = leaf(r[c])
    d["corrections"] = {leaf(k): v for k, v in p["corrections"].items()}
    for k in ("src_rest", "tgt_rest"):
        d[k]["stored"] = {leaf(n): v for n, v in p[k]["stored"].items()}
    d["src_root"] = d["tgt_root"] = ""
    d.pop("unlocked", None)
    d.pop("home", None)                   # these belong to one character in one scene
    d.pop("range", None)
    text = json.dumps(d, indent=1)
    with open(path + ".part", "w") as f:    # so that a full disk cannot ruin an older file
        f.write(text)
    os.replace(path + ".part", path)


def preset_dir():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "presets")


def preset_name(root):
    """The asset's name with its namespace, as a file name: char:rig -> char_rig"""
    return re.sub(r"[^\w.-]", "_", root.split("|")[-1])


def presets():
    """{name: path}"""
    d = preset_dir()
    files = sorted(os.listdir(d), key=str.lower) if os.path.isdir(d) else []
    return {f[:-5]: os.path.join(d, f) for f in files if f.endswith(".json")}


def save_preset(p):
    """-> path"""
    if not os.path.isdir(preset_dir()):
        os.makedirs(preset_dir())
    path = os.path.join(preset_dir(), preset_name(p["tgt_root"]) + ".json")
    save_profile(p, path)
    return path


def load_profile(path, src_root, tgt_root):
    """Saved names are matched by short name, so a mapping can be reused on other characters and namespaces."""
    with open(path) as f:
        d = json.load(f)
    p = new_profile()
    p.update(d)
    p["src_root"], p["tgt_root"] = src_root, tgt_root

    def table(root):
        out = {}
        for n in [n for group in scan(root) for n in group]:
            out.setdefault(leaf(n), n)
        return out
    s, t = table(src_root), table(tgt_root)
    missing = []
    known = any(r["source"] in s for r in p["rows"])       # if not, it was made with another mocap skeleton
    for r in p["rows"]:
        for c in COLUMNS:
            look = s if c == "source" else t
            if r[c] and r[c] not in look and (known or c != "source"):
                missing.append(r[c])
            r[c] = look.get(r[c], "")
    p["corrections"] = {t[k]: v for k, v in p["corrections"].items() if k in t}
    for k, look in (("src_rest", s), ("tgt_rest", t)):
        p[k]["stored"] = {look[n]: v for n, v in p[k]["stored"].items() if n in look}
    return p, missing


# ------------------------------------------------------------------ several characters in one scene

SCENE_KEY = "mocapRetarget"


def label(p):
    short = lambda n: n.split("|")[-1] or "not set"
    return "%s  <-  %s" % (short(p["tgt_root"]), short(p["src_root"]))


def save_scene(setups, at=0):
    """Keep every character's setup in the scene file (as file info, so there is no extra node)."""
    old = (cmds.fileInfo(SCENE_KEY, q=True) or [""])[0]
    new = ""
    if any(p["src_root"] or p["tgt_root"] for p in setups):
        text = json.dumps(dict(at=at, setups=setups), sort_keys=True)
        new = base64.b64encode(zlib.compress(text.encode("utf-8"))).decode("ascii")
    if new == old:
        return
    undo = cmds.undoInfo(q=True, state=True)
    cmds.undoInfo(stateWithoutFlush=False)
    try:
        if new:
            cmds.fileInfo(SCENE_KEY, new)
        else:
            cmds.fileInfo(rm=SCENE_KEY)
        cmds.file(modified=True)
    finally:
        cmds.undoInfo(stateWithoutFlush=undo)


def load_scene():
    """-> (setups, index of the current one)"""
    text = (cmds.fileInfo(SCENE_KEY, q=True) or [""])[0]
    if not text:
        return [], 0
    d = json.loads(zlib.decompress(base64.b64decode(text)).decode("utf-8"))
    out = []
    for saved in d["setups"]:
        p = new_profile()
        p.update(saved)
        out.append(p)
    return out, min(max(d["at"], 0), len(out) - 1)


# ------------------------------------------------------------------ putting the target back

MOVES = ("tx", "ty", "tz", "rx", "ry", "rz")


def driven(p):
    """The target's mapped controls, or its joints when it has no controls."""
    ctrls = [r[c] for r in p["rows"] for c in ("ctrl", "ik") if r[c]]
    nodes = ctrls or [r["joint"] for r in p["rows"] if r["joint"]]
    return [n for n in dict.fromkeys(nodes) if cmds.objExists(n)]


def remember(p):
    """Note where the target is before the tool moves it for the first time."""
    for n in driven(p):
        if n not in p["home"]:
            p["home"][n] = {a: cmds.getAttr(n + "." + a) for a in MOVES}


def animated(p):
    return [(n, a) for n in driven(p) for a in MOVES if cmds.keyframe(n, at=a, q=True, keyframeCount=True)]


def _put(values):
    """Set {node: {attribute: value}}. Returns the nodes where something else holds an attribute."""
    stuck = []
    for n, v in values.items():
        if not cmds.objExists(n):
            continue
        for a, x in v.items():
            if abs(cmds.getAttr(n + "." + a) - x) < 1e-9:
                continue
            if _settable(n, [a]):
                cmds.setAttr(n + "." + a, x)
            elif n not in stuck:
                stuck.append(n)
    return stuck


def go_home(p):
    """Original position: as the target was before this tool first moved it."""
    if not p["home"]:
        raise RuntimeError("This character has not been moved by the tool yet, so there is nothing to put back.")
    return _put(p["home"])


def go_default(p):
    """Controls to zero, or a plain skeleton to its bind pose (zero rotations without one)."""
    nodes = driven(p)
    if not nodes:
        raise RuntimeError("Map the target first.")
    if any(r["ctrl"] or r["ik"] for r in p["rows"]):
        return _put({n: {a: 0.0 for a in _settable(n, MOVES)} for n in nodes})
    s = Retargeter(dict(p, tgt_rest=dict(kind="bind", frame=1, stored={})), target_only=True)
    hips = s.by.get("hips", {}).get("joint")
    for n in sorted(nodes, key=lambda x: x.count("|")):
        set_world_rotation(n, s.tgt[n][0])
        if n == hips and bind_matrix(n) is not None:
            set_world_pivot(n, s.tgt[n][1])
        elif n == hips and n in p["home"]:      # zero rotations say nothing about where it stood
            _put({n: {a: p["home"][n][a] for a in ("tx", "ty", "tz")}})
    return []


# ------------------------------------------------------------------ the solver

HOLDS = ("upperArm", "head", "thigh", "foot")   # keep their mocap direction when what they hang from is changed

# What can be set per part: Follow in percent, then a rotation in degrees about the control's own axes in its start pose,
# then a translation in cm. The values are in the row, or, once one of them is keyed, on a small node in the scene that
# holds the curves.
VALUES = ("follow", "offsetX", "offsetY", "offsetZ", "shiftX", "shiftY", "shiftZ")
PLAIN = (100.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
KINDS = ("double",) + ("doubleAngle",) * 3 + ("doubleLinear",) * 3
NOTES = ("follow", "turn", "shift")         # their names in the row


def holder(row):
    """The node with the part's values, or ''."""
    n = row.get("node", "")
    return n if n and cmds.objExists(n + "." + VALUES[0]) else ""


def _shown(i, v):
    """Degrees or cm -> the units of the scene."""
    if i > 3:
        return om.MDistance.internalToUI(v)
    return om.MAngle(v, om.MAngle.kDegrees).asUnits(om.MAngle.uiUnit()) if i else v


def _has(n, i):
    """Nodes made before there was a translate offset do not have it."""
    return cmds.attributeQuery(VALUES[i], node=n, exists=True)


def complete(n):
    for i, (a, v) in enumerate(zip(VALUES, PLAIN)):
        if not _has(n, i):
            cmds.addAttr(n, longName=a, attributeType=KINDS[i], defaultValue=v, keyable=True)


def _read(n, a):
    """Straight from the curve: getAttr can still give the old value right after a key or the frame has changed."""
    feed = cmds.listConnections(n + "." + a, s=True, d=False)
    if feed and cmds.nodeType(feed[0]).startswith("animCurve"):
        t = cmds.currentTime(q=True)
        return cmds.keyframe(n, at=a, q=True, eval=True, time=(t, t))[0]
    return cmds.getAttr(n + "." + a)


def values(row):
    """[follow, rotate x, y, z, translate x, y, z] at the current time"""
    n = holder(row)
    noted = [round(row.get("follow", 1.0) * 100, 4)] + list(row.get("turn", PLAIN[1:4])) + list(row.get("shift", PLAIN[4:]))
    if not n:
        return noted
    out = [_read(n, a) if _has(n, i) else None for i, a in enumerate(VALUES)]
    real = (lambda v: v,) + (lambda v: om.MAngle(v, om.MAngle.uiUnit()).asDegrees(),) * 3 + (om.MDistance.uiToInternal,) * 3
    return [noted[i] if v is None else real[i](v) for i, v in enumerate(out)]


def shifts(row):
    """Whether the translate offset was ever used here. Until then the control's translation is left alone."""
    n = holder(row)
    return "shift" in row or bool(n and any(key_state(row, i) or abs(values(row)[i]) > 1e-9 for i in (4, 5, 6)))


def driven_node(p, row):
    """The control or joint that the part's offsets act on, or ''."""
    part, _, side = row["slot"].partition("_")
    limb = {"upperArm": "hand", "lowerArm": "hand", "hand": "hand", "thigh": "foot", "shin": "foot", "foot": "foot"}.get(part)
    if limb and p["arms" if limb == "hand" else "legs"] == "ik" and any(
            r["ik"] for r in p["rows"] if r["slot"] == limb + "_" + side):
        return row["ik"] if part == limb else ""        # IK places the rest of the limb
    return row["ctrl"] or row["joint"]


def moves(row):
    """Does it have a translate offset now, or keys on it?"""
    return any(abs(v) > 1e-9 for v in values(row)[4:]) or any(key_state(row, i) for i in (4, 5, 6))


@contextlib.contextmanager
def _no_undo():
    undo = cmds.undoInfo(q=True, state=True)
    cmds.undoInfo(stateWithoutFlush=False)
    try:
        yield
    finally:
        cmds.undoInfo(stateWithoutFlush=undo)


def unlock(p):
    """Open the Translate channels that the rig has locked on parts with a translate offset. -> those parts
    Not undoable: Live could not let go of a channel that an undo had locked again."""
    out = []
    for r in p["rows"]:
        n = driven_node(p, r) if mapped(r) else ""
        if not n or not cmds.objExists(n) or not moves(r):
            continue
        shut = [a for a in ("t",) + MOVES[:3] if cmds.getAttr(n + "." + a, lock=True)]
        if shut:
            with _no_undo():
                try:
                    for a in shut:
                        cmds.setAttr(n + "." + a, lock=False)
                except RuntimeError:        # Maya can be set not to allow this on references
                    continue
            p["unlocked"][n] = sorted(set(shut) | set(p["unlocked"].get(n, [])))
            out.append(r["slot"])
    return out


def lock_again(p):
    """Put back and lock what unlock() opened, where the offset is gone. Not while Live drives it, nor while it has keys:
    the next bake has to replace those."""
    if not p["unlocked"]:
        return
    used = {driven_node(p, r) for r in p["rows"] if mapped(r) and moves(r)}
    for n in [n for n in p["unlocked"] if n not in used]:
        if cmds.objExists(n):
            if any(cmds.listConnections(n + "." + a, s=True, d=False) for a in ("t",) + MOVES[:3]):
                continue
            with _no_undo():
                home = p["home"].get(n, {})
                _put({n: {a: home[a] for a in MOVES[:3] if a in home}})
                for a in p["unlocked"][n]:
                    cmds.setAttr(n + "." + a, lock=True)
        del p["unlocked"][n]


def _note(row, i, v):
    if i > 3:
        if v or "shift" in row:
            shift = list(row.get("shift", PLAIN[4:]))
            shift[i - 4] = v
            row["shift"] = shift
    elif i:
        turn = list(row.get("turn", PLAIN[1:4]))
        turn[i - 1] = v
        row["turn"] = turn
    else:
        row["follow"] = round(v / 100.0, 6)


def key_state(row, i):
    """0 = not animated, 1 = animated, 2 = with a key on this frame"""
    n = holder(row)
    if not n or not _has(n, i) or not cmds.keyframe(n, at=VALUES[i], q=True, keyframeCount=True):
        return 0
    now = cmds.currentTime(q=True)
    return 2 if cmds.keyframe(n, at=VALUES[i], q=True, time=(now, now), keyframeCount=True) else 1


def put_value(row, i, v):
    """Change a value. If it is animated this sets a key."""
    n = holder(row)
    if n:
        complete(n)
        if key_state(row, i):
            cmds.setKeyframe(n, at=VALUES[i], v=_shown(i, v))
        elif _settable(n, [VALUES[i]]):
            cmds.setAttr(n + "." + VALUES[i], _shown(i, v))
        else:
            raise RuntimeError("%s.%s is locked or driven by something else." % (n, VALUES[i]))
    _note(row, i, v)


def key_values(p, row, which):
    """Key these values at the current time, as they are now."""
    now, n = values(row), holder(row)
    if not n:
        name = re.sub(r"\W", "_", "%s_%s_retarget" % (leaf(p["tgt_root"]), row["slot"]))
        n = row["node"] = cmds.createNode("network", name=name, skipSelect=True)
        complete(n)
        for i, v in enumerate(now):
            cmds.setAttr(n + "." + VALUES[i], _shown(i, v))
    complete(n)
    for i in which:
        cmds.setKeyframe(n, at=VALUES[i], v=_shown(i, now[i]))


def unkey_values(row, which, everything=False):
    """Remove the keys on this frame, or all of them. The value stays."""
    now, n, t = values(row), holder(row), cmds.currentTime(q=True)
    count = 0
    for i in which:
        if key_state(row, i) == 2 or (everything and key_state(row, i)):
            count += cmds.cutKey(n, at=VALUES[i], clear=True, **({} if everything else {"time": (t, t)}))
            if not cmds.objExists(n):           # Maya deletes the node along with its last curve
                row.pop("node")
                for k, v in enumerate(now):
                    _note(row, k, v)
                break
            if not key_state(row, i):
                cmds.setAttr(n + "." + VALUES[i], _shown(i, now[i]))
                _note(row, i, now[i])
    return count


def forget_values(rows):
    """Back to 100% and no offsets, without the nodes that held the keys."""
    for r in rows:
        if holder(r):
            cmds.delete(r["node"])
        for k in ("node",) + NOTES:
            r.pop(k, None)


def proper(m):
    """The axes of a matrix as a rotation; mirrored axes are turned round, which keeps what a rotation about them does."""
    m = unit_rows(linear(m))
    if m.det3x3() < 0:
        m = om.MMatrix([-v if i % 4 < 3 and i < 12 else v for i, v in enumerate(m)])
    return quat(m)


def turned(q, k):
    """The rotation q, k times as far."""
    if k == 1.0:
        return q
    if q.w < 0:
        q = om.MQuaternion(-q.x, -q.y, -q.z, -q.w)
    v = om.MVector(q.x, q.y, q.z)
    if v.length() < 1e-12:
        return om.MQuaternion()
    return om.MQuaternion(2 * math.atan2(v.length(), q.w) * k, v.normal())


def _num(slot):
    return int(re.search(r"(\d+)", slot).group(1))


def mirror_value(s, slot, i, v):
    """What the twin on the other side needs for the same look: {index in VALUES: value}. v has all values of 'slot'."""
    twin = slot[:-1] + ("R" if slot[-1] == "L" else "L")
    if i == 0:
        return {0: v[0]}
    node = {x: n for x, n in ((r["slot"], (r["ctrl"] or r["joint"] or r["ik"])) for r in s.rows)}
    node.update({x: n for x, n, m in s.targets() if m != "pole"})       # what is really driven, FK or IK
    if slot not in node or twin not in node:
        return {}
    side = s._facing(s._tp) or om.MVector(1, 0, 0)
    flip = lambda a: a - side * (2 * (a * side))
    if i > 3:
        f, g = s.shift_axes(slot), s.shift_axes(twin)
        rows = [[om.MVector(list(m)[k * 4:k * 4 + 3]) for k in range(3)] for m in (f, g)]
        dots = [flip(a) * b for a, b in zip(*rows)]
        if all(abs(d) > 0.99 for d in dots):
            return {i: v[i] if dots[i - 4] > 0 else -v[i]}
        w = flip(om.MVector(v[4:7]) * f) * g.inverse()
        return {4: w.x, 5: w.y, 6: w.z}
    f, g = proper(s.tgt[node[slot]][0]), proper(s.tgt[node[twin]][0])
    axes = [om.MVector(*[float(k == j) for k in range(3)]) for j in range(3)]
    dots = [flip(a.rotateBy(f)) * a.rotateBy(g) for a in axes]
    if all(abs(d) > 0.99 for d in dots):            # the usual case: same axes, some pointing the other way
        return {i: -v[i] if dots[i - 1] > 0 else v[i]}
    q = om.MEulerRotation([math.radians(x) for x in v[1:4]]).asQuaternion()
    q = f.inverse() * q * f
    a = flip(om.MVector(q.x, q.y, q.z))
    e = (g * om.MQuaternion(-a.x, -a.y, -a.z, q.w) * g.inverse()).asEulerRotation()
    return {1: math.degrees(e.x), 2: math.degrees(e.y), 3: math.degrees(e.z)}


class Retargeter(object):

    def __init__(self, profile, target_only=False, by_hand=False):
        """by_hand: the target was moved by hand since the last preview."""
        self.p, self.by_hand = profile, by_hand
        self.warnings = []
        own = [r for r in profile["rows"] if r["joint"] or r["ctrl"] or r["ik"]]
        self.rows = compact(own)
        self.links = list(zip(self.rows, own))      # compact() copies; the values are read from the setup itself
        self.frames, self.modes, self.nodes, self.bases = None, None, {}, {}
        self.sync()
        self.by = {r["slot"]: r for r in self.rows}
        for r in self.rows:
            for c in COLUMNS:
                if r[c] and not cmds.objExists(r[c]):
                    raise RuntimeError("%s no longer exists (%s)" % (r[c], r["slot"]))
        self.up = om.MVector(0, 1, 0) if cmds.upAxis(q=True, axis=True) == "y" else om.MVector(0, 0, 1)
        if target_only:
            self._read_target()
            return
        if not any(r["source"] for r in self.rows):
            raise RuntimeError("Nothing is mapped yet: set both characters and run Auto map.")
        if not self.by.get("hips", {}).get("source"):
            raise RuntimeError("The hips need a source joint.")
        with _keep_scene():
            self.src = self._rest("src_rest", [r["source"] for r in self.rows if r["source"]], [])
        self._read_target()
        self._align()
        self._placement()
        self._find_stage()

    def _read_target(self):
        with _keep_scene():
            self.tgt = self._rest("tgt_rest", [r["joint"] for r in self.rows if r["joint"]],
                                  [r[c] for r in self.rows for c in ("ctrl", "ik") if r[c]])
            self._hinges()

    def _hinges(self):
        """Skin joints can sit part-way down the limb (ribbons), which falsifies limb lengths. The FK control marks the
        real hinge: remember where that is, seen from the joint. {slot: offset in the joint's axes}"""
        self.hinge = {}
        limbs = [r for r in self.rows if r["joint"] and r["ctrl"] and
                 r["slot"][:-2] in ("upperArm", "lowerArm", "thigh", "shin")]
        if not limbs:
            return
        with _zeroed([], [r[c] for r in self.rows for c in ("ctrl", "ik") if r[c]], self._as_locked()):
            for r in limbs:
                end = self.by.get(self._child(r["slot"])) or r
                size = (pivot(end["joint"] or r["joint"]) - pivot(r["joint"])).length()
                off = pivot(r["ctrl"]) - pivot(r["joint"])
                if 1e-3 * size < off.length() < 0.25 * size:
                    self.hinge[r["slot"]] = off.rotateBy(quat(world(r["joint"])).inverse())

    # ---- start poses
    def snapshot(self, nodes):
        return {n: (world(n), pivot(n)) for n in nodes}

    def _rest(self, key, joints, ctrls):
        cfg = self.p[key]
        nodes = list(dict.fromkeys(joints + ctrls))
        joints = list(dict.fromkeys(joints))
        kind = cfg["kind"]
        who = "source" if key == "src_rest" else "target"
        if kind == "stored":
            miss = [n for n in nodes if n not in cfg["stored"]]
            if miss:
                raise RuntimeError("The stored %s pose does not include %s. Store it again." % (who, leaf(miss[0])))
            return {n: (om.MMatrix(cfg["stored"][n][0]), om.MVector(cfg["stored"][n][1])) for n in nodes}
        if kind == "frame":
            cmds.currentTime(cfg["frame"])
            with _zeroed([], [], self._unmoved(nodes) if who == "target" else None):
                return self.snapshot(nodes)
        # on a control rig the joints follow the controls (or IK), so only the controls may be reset
        with _zeroed([] if ctrls else joints, ctrls, None if who == "source" else
                     self._as_locked() if ctrls else self._unmoved(joints)):
            zero = self.snapshot(nodes)
        bind = {}
        if kind == "bind":
            for j in joints:
                m = bind_matrix(j)
                if m is not None:
                    bind[j] = m
            if not bind:
                self.warnings.append("No bind pose found on the %s; using zero rotations instead." % who)
        if not bind:
            return self._ground(zero, joints) if who == "source" else zero
        return self._bind_rest(zero, bind, joints, ctrls, who)

    def _unmoved(self, nodes):
        """The translations from before the tool moved these nodes: they must not count as part of the start pose. The
        hips only for a start pose that is not taken from a frame."""
        fk = {n for s, n, m in self.targets() if (m == "rot" and (self.by_hand or self.shifted(s))) or (
            m == "root" and self.p["tgt_rest"]["kind"] != "frame")}
        return {n: {a: self.p["home"][n][a] for a in MOVES[:3]} for n in nodes if n in fk and n in self.p["home"]}

    def _as_locked(self):
        """Channels that the rig locks keep the rig's own values in the start pose, also after unlock() opened them."""
        return {n: {a: self.p["home"][n][a] for a in MOVES[:3] if a in shut or "t" in shut}
                for n, shut in self.p["unlocked"].items() if n in self.p["home"] and cmds.objExists(n)}

    def _bind_rest(self, zero, bind, joints, ctrls, who):
        # joints without bind data keep their zero-pose relation to the nearest bound ancestor
        full = dict(bind)
        missing = []
        for j in sorted(joints, key=lambda n: n.count("|")):
            if j in full:
                continue
            missing.append(leaf(j))
            anc = [a for a in full if j.startswith(a + "|")]
            if anc:
                a = max(anc, key=len)
                full[j] = zero[j][0] * zero[a][0].inverse() * full[a]
            else:
                full[j] = zero[j][0]
        if missing:
            self.warnings.append("%s joints without bind pose (estimated): %s" % (who, ", ".join(missing[:5])))
        pos = {j: om.MVector(list(m)[12:15]) for j, m in full.items()}
        # the character may have been scaled after binding
        a = b = 0.0
        for j in joints:
            anc = [x for x in joints if j.startswith(x + "|")]
            if anc:
                x = max(anc, key=len)
                a += (pos[j] - pos[x]).length()
                b += (zero[j][1] - zero[x][1]).length()
        k = b / a if a > 1e-6 and b > 1e-6 else 1.0
        if abs(k - 1) > 0.01:
            pos = {j: v * k for j, v in pos.items()}
        out = {j: (full[j], pos[j]) for j in joints}
        # controls: rest at their zero pose, carried rigidly with their joint onto the bind pose
        guide, tip = {}, {}
        for r in self.rows:
            if r["joint"]:
                guide[r["ctrl"]] = guide[r["ik"]] = r["joint"]
            part = r["slot"].split("_")[0]
            if part in ("lowerArm", "shin") and r["ik"]:
                upper = self.by.get(r["slot"].replace("lowerArm", "upperArm").replace("shin", "thigh"))
                guide[r["ik"]] = upper["joint"] if upper else ""
                end = self.by.get(r["slot"].replace("lowerArm", "hand").replace("shin", "foot"))
                tip[r["ik"]] = end["joint"] if end else ""
        for c in ctrls:
            m, pv = zero[c]
            g = guide.get(c)
            if g:
                q = (quat(zero[g][0]).inverse() * quat(full[g])).normal()
                if tip.get(c):      # pole: follow the limb direction only, IK twist at the zero pose is meaningless
                    q = om.MQuaternion(zero[tip[c]][1] - zero[g][1], pos[tip[c]] - pos[g])
                pv = pos[g] + (pv - zero[g][1]).rotateBy(q)
                m = linear(m) * q.asMatrix()
            out[c] = (m, pv)
        return out

    def _ground(self, zero, joints):
        """A zeroed mocap skeleton hangs from wherever the hips are: stand it on the floor at the origin."""
        feet = [self.by[s]["source"] for s in ("foot_L", "foot_R", "toe_L", "toe_R")
                if s in self.by and self.by[s]["source"]]
        hips = zero[self.by["hips"]["source"]][1]
        low = min([zero[f][1] * self.up for f in feet] or [0])
        drop = min([(hips - zero[f][1]) * self.up for f in feet] or [0]) * 0.03
        shift = -(hips - self.up * (hips * self.up)) + self.up * (drop - low)
        return {n: (m, p + shift) for n, (m, p) in zero.items()}

    # ---- lookups
    def _sp(self, slot):
        r = self.by.get(slot)
        return self.src[r["source"]][1] if r and r["source"] else None

    def _tp(self, slot):
        r = self.by.get(slot)
        n = r and (r["joint"] or r["ctrl"])
        if not n:
            return None
        m, p = self.tgt[n]
        return p + self.hinge[slot].rotateBy(quat(m)) if slot in self.hinge else p

    def _live_tp(self, slot):
        r = self.by[slot]
        n = r["joint"] or r["ctrl"]
        p = pivot(n)
        return p + self.hinge[slot].rotateBy(quat(world(n))) if slot in self.hinge else p

    def _child(self, slot):
        part, _, side = slot.partition("_")
        side = "_" + side if side else ""
        nxt = {"upperArm": "lowerArm", "lowerArm": "hand", "thigh": "shin", "shin": "foot", "foot": "toe",
               "clavicle": "upperArm"}.get(part)
        if nxt:
            return nxt + side
        m = re.match(r"([a-z]+)(\d+)$", part)
        if m:
            n = "%s%d%s" % (m.group(1), int(m.group(2)) + 1, side)
            if n in self.by:
                return n
            return {"spine": "neck1", "neck": "head"}.get(m.group(1))
        return None

    def _parent(self, slot):
        part, _, side = slot.partition("_")
        p = {"upperArm": "clavicle", "lowerArm": "upperArm", "hand": "lowerArm", "thigh": "hips", "shin": "thigh",
             "foot": "hips", "toe": "foot", "clavicle": "hips", "head": "neck1"}.get(part)
        m = re.match(r"([a-z]+)(\d+)$", part)
        if m:
            k = int(m.group(2))
            p = "%s%d" % (m.group(1), k - 1) if k > 1 else \
                {"spine": "hips", "neck": "hips"}.get(m.group(1), "hand")
        if p is None or p == "hips":
            return "hips"
        return p if p[-1].isdigit() and not side else p + "_" + side if side else p

    # ---- start pose alignment
    def _flat(self, v):
        return v - self.up * (v * self.up)

    def _facing(self, get):
        for a, b in (("thigh_L", "thigh_R"), ("upperArm_L", "upperArm_R")):
            if get(a) is not None and get(b) is not None:
                v = self._flat(get(a) - get(b))
                if v.length() > 1e-4:
                    return v.normal()
        return None

    def _align(self):
        ident = om.MQuaternion()
        self.A = {}
        mode = self.p["match"]
        fs, ft = self._facing(self._sp), self._facing(self._tp)
        g = ident
        if mode != "off" and fs and ft:
            ang = math.atan2((ft ^ fs) * self.up, ft * fs)
            g = om.MQuaternion(ang, self.up)
        for who, get in (("source", self._sp), ("target", self._tp)):
            top = get("head") or get("neck1")
            if top is not None and get("hips") is not None and (top - get("hips")).normal() * self.up < 0.5:
                self.warnings.append("The %s start pose is not upright; try another start pose." % who)
        limbs = ("upperArm", "lowerArm", "thigh", "shin") + FINGERS
        body = limbs + ("spine", "neck", "clavicle")

        def get(slot):
            if slot in self.A:
                return self.A[slot]
            if slot == "hips" or slot not in self.by or mode == "off":
                return self.A.setdefault(slot, g)
            part = re.sub(r"\d", "", slot.split("_")[0])
            parent = get(self._parent(slot))
            swing = part in (body if mode == "body" else limbs)
            if part in ("spine", "neck", "clavicle", "head") and mode != "body":
                parent = g
            if part == "upperArm" and mode != "body":
                parent = g
            a = parent
            c = self._child(slot)
            pts = [f(x) for f in (self._sp, self._tp) for x in (slot, c)] if c else [None]
            if all(x is not None for x in pts):
                vs, vt = pts[1] - pts[0], (pts[3] - pts[2]).rotateBy(parent)
                if part == "foot":            # keep soles level, only match toe-in / toe-out
                    vs, vt = self._flat(vs), self._flat(vt)
                if (swing or part == "foot") and vs.length() > 1e-4 and vt.length() > 1e-4:
                    a = parent * om.MQuaternion(vt, vs)
            self.A[slot] = a.normal()
            return self.A[slot]
        for s in self.by:
            get(s)

    # ---- size and position
    def _length(self, get, slots):
        pts = [get(s) for s in slots]
        return sum((b - a).length() for a, b in zip(pts, pts[1:])) if all(p is not None for p in pts) else 0.0

    def _mid(self, get):
        a, b = get("thigh_L"), get("thigh_R")
        return (a + b) * 0.5 if a is not None and b is not None else get("hips")

    def _placement(self):
        ls = sum(self._length(self._sp, ("thigh_" + s, "shin_" + s, "foot_" + s)) for s in SIDES)
        lt = sum(self._length(self._tp, ("thigh_" + s, "shin_" + s, "foot_" + s)) for s in SIDES)
        self.leg = ls / 2 or (self._sp("hips") * self.up) or 1.0
        self.use_mid = all(self._sp("thigh_" + s) is not None and self._tp("thigh_" + s) is not None for s in SIDES)
        if self.p["scale"] > 0:
            self.scale = self.p["scale"]
        elif ls and lt:
            self.scale = lt / ls
        else:
            self.scale = 1.0
            self.warnings.append("Legs are not fully mapped, so the size ratio is 1. Set the scale by hand if needed.")
        feet = [s for s in ("foot_L", "foot_R") if self._sp(s) is not None and self._tp(s) is not None]
        ms, mt = self._root_point(self._sp), self._root_point(self._tp)
        gs = min([self._sp(f) * self.up for f in feet] or [ms * self.up])
        gt = min([self._tp(f) * self.up for f in feet] or [mt * self.up])
        self.offset = self._flat(mt - ms * self.scale) + self.up * (gt - gs * self.scale + self.p["height"])

    def _root_point(self, get):
        return self._mid(get) if self.use_mid else get("hips")

    def _find_stage(self):
        """The group a mocap was placed with: its lowest parent above the hips that is not animated, or None."""
        path = self.by["hips"]["source"].split("|")
        self.stage = None
        for k in range(2, len(path)):
            n = "|".join(path[:k])
            if any(cmds.listConnections(n + "." + a, s=True, d=False) for a in ("t", "r") + MOVES):
                break
            self.stage = n

        here = self._stage_at()
        ms = self._flat(self._root_point(self._sp))
        # a start pose taken where the mocap stands now already contains the move
        self.stage_rest = here if (ms - here).length() < ms.length() else om.MVector()

    def _stage_at(self):
        """Along the floor only: heights always count from the floor."""
        return self._flat(pivot(self.stage)) if self.stage else om.MVector()

    def place(self, p, state):
        """Source world position -> target world position."""
        out = p * self.scale + self.offset
        if self.p["in_place"]:
            out -= self._flat(self._root_point(lambda s: state[s][1] if s in state else None)
                              - self._root_point(self._sp)) * self.scale
        else:       # the size ratio applies to the motion, not to how far the whole mocap was moved
            out += (self._stage_at() - self.stage_rest) * (1 - self.scale)
        return out

    # ---- solving
    def read(self):
        """Current source pose: {slot: (world rotation, position)}"""
        self.sync()
        return {r["slot"]: (quat(world(r["source"])), pivot(r["source"])) for r in self.rows if r["source"]}

    def targets(self):
        """What to drive: [(slot, node, mode)] parents first."""
        out = []
        for r in self.rows:
            part = r["slot"].split("_")[0]
            if not r["source"]:
                continue
            group = self.p["arms"] if part in ("upperArm", "lowerArm", "hand") else \
                self.p["legs"] if part in ("thigh", "shin", "foot") else "fk"
            end = {"upperArm": "hand", "lowerArm": "hand", "thigh": "foot", "shin": "foot"}.get(part, part)
            chain = self.by.get(end + r["slot"][len(part):], {})
            if group == "ik" and chain.get("ik"):
                if r["ik"]:
                    out.append((r["slot"], r["ik"], "pole" if part in ("lowerArm", "shin") else "ik"))
            elif r["ctrl"] or r["joint"]:
                node = r["ctrl"] or r["joint"]
                if not r["ctrl"] and self.has_ctrls:
                    continue        # on a control rig, never drive the joints themselves
                out.append((r["slot"], node, "root" if part == "hips" else "rot"))
        rank = {"root": 0, "rot": 1, "ik": 2, "pole": 3}
        # in body order, not by depth in the scene: rigs often keep the neck in another branch than the spine it rides on
        body = {slot: i for i, slot in enumerate(r["slot"] for r in all_rows(self.rows))}
        depth = lambda t: (rank[t[2]], 0 if not t[0].endswith(("_L", "_R")) else 1, body[t[0]], t[1].count("|"))
        out.sort(key=depth)
        # toes and fingers hang off IK hands/feet, so they come after them
        late = [t for t in out if t[2] == "rot" and (t[0].startswith("toe") or t[0][:-3] in FINGERS)]
        return [t for t in out if t not in late] + late

    @property
    def has_ctrls(self):
        return any(r["ctrl"] or r["ik"] for r in self.rows)

    def rotation(self, slot, state):
        """A * D: target start pose -> target now."""
        return (self.A[slot] * (self.motion(slot, state) if self.changed else self._d(slot, state))).normal()

    def _d(self, slot, state):
        return quat(self.src[self.by[slot]["source"]][0]).inverse() * state[slot][0]

    # ---- Follow amounts and rotation offsets
    def sync(self):
        """Read the values at the current time."""
        self.now = {}
        for r, own in self.links:
            v = values(own)
            part = r["slot"].split("_")[0]
            if (part in ("upperArm", "lowerArm") and self.p["arms"] == "ik") or (
                    part in ("thigh", "shin") and self.p["legs"] == "ik"):      # IK places these
                v = list(PLAIN)
            if part == "hips":
                v[0] = 100.0
            self.now[r["slot"]] = v

    @property
    def changed(self):
        return any(abs(a - b) > 1e-9 for v in self.now.values() for a, b in zip(v[:4], PLAIN))

    def mode(self, slot):
        """How the part is driven, or None."""
        if self.modes is None:
            self.modes = {s: m for s, n, m in self.targets()}
            self.nodes = {s: n for s, n, m in self.targets()}
        return self.modes.get(slot)

    # ---- translate offset
    def shifted(self, slot):
        """Is a translate offset in use on this part, now or on another frame?"""
        return self.mode(slot) not in (None, "pole") and any(shifts(own) for r, own in self.links if r["slot"] == slot)

    def base(self, node):
        """The translate values (cm) that an FK control has without an offset: those from before the tool moved it."""
        if node not in self.bases:
            have = self.p["home"].get(node) or {a: cmds.getAttr(node + "." + a) for a in MOVES[:3]}
            self.bases[node] = om.MVector([om.MDistance.uiToInternal(have[a]) for a in MOVES[:3]])
        return self.bases[node]

    def shift_axes(self, slot):
        """World axes of the translate offset in the start pose. FK: those of the control's translate channels, so the
        parent's. Hips and IK controls: their own."""
        node = self.nodes[slot] if self.mode(slot) else None
        if self.mode(slot) != "rot":
            return unit_rows(linear(self.tgt[node][0])) if node else om.MMatrix()
        now = unit_rows(linear(_dag(node).exclusiveMatrix()))
        above = [n for n in self.tgt if node.startswith(n + "|")]
        if above:
            a = max(above, key=len)
            now = now * unit_rows(linear(world(a))).inverse() * unit_rows(linear(self.tgt[a][0]))
        return now

    def shift_start(self, slot):
        """Hips and IK: translate values -> world, in the start pose turned onto the source's. They count in the units of
        the control, which differ from cm on a scaled rig."""
        self.mode(slot)
        size = abs(linear(_dag(self.nodes[slot]).exclusiveMatrix()).det3x3()) ** (1 / 3.0)
        m = list(self.shift_axes(slot) * self.A[slot].asMatrix())
        return om.MMatrix([x * size if i < 12 else x for i, x in enumerate(m)])

    def shift(self, slot, state):
        """Hips and IK: where the translate offset takes the control (world). It goes along with the part's motion, but
        not with its rotation offset, so that turning a hand does not move it."""
        v = om.MVector(self.now[slot][4:7])
        return v * self.shift_start(slot) * self._free(slot, state).asMatrix() if v.length() else v

    def frame(self, slot):
        """Axes for the rotation offset: the driven node in its start pose, turned onto the source's start pose."""
        if self.frames is None:
            self.frames = {s: (proper(self.tgt[n][0]) * self.A[s]).normal() for s, n, m in self.targets() if m != "pole"}
        return self.frames.get(slot)

    def hangs_from(self, slot):
        """The mapped part that this one moves along with, or None for the hips."""
        has = lambda s: s in self.by and self.by[s]["source"]
        last = lambda part: max([s for s in self.by if re.match(part + r"\d+$", s) and has(s)] or [""],
                                key=lambda s: _num(s) if s else 0)
        while slot != "hips":
            part, _, side = slot.partition("_")
            m = re.match(r"([a-z]+)(\d+)$", part)
            if m and int(m.group(2)) > 1:
                slot = "%s%d%s" % (m.group(1), int(m.group(2)) - 1, "_" + side if side else "")
            elif part in ("neck1", "clavicle"):
                slot = last("spine") or "hips"
            elif part == "head":
                slot = last("neck") or last("spine") or "hips"
            elif part in ("spine1", "thigh"):
                slot = "hips"
            else:
                slot = {"upperArm": "clavicle", "lowerArm": "upperArm", "hand": "lowerArm", "shin": "thigh",
                        "foot": "shin", "toe": "foot"}.get(part, "hand") + "_" + side
            if has(slot):
                return slot
        return None

    def motion(self, slot, state):
        """D with the Follow amounts of this part and of everything it hangs from, and the rotation offsets."""
        return self._offset(slot, self._free(slot, state))

    def _free(self, slot, state):
        """The same without the part's own rotation offset."""
        d, up = self._d(slot, state), self.hangs_from(slot)
        if up is None:
            return d
        carried = self.motion(up, state)
        start = carried if slot.partition("_")[0] in HOLDS else self._d(up, state)
        return (turned((d * start.inverse()).normal(), self.now[slot][0] / 100) * carried).normal()

    def _offset(self, slot, d):
        x, y, z = self.now[slot][1:4]
        f = self.frame(slot)
        if f is None or not (x or y or z):
            return d
        t = f * d
        turn = om.MEulerRotation(math.radians(x), math.radians(y), math.radians(z)).asQuaternion()
        return (d * t.inverse() * turn * t).normal()

    def desired(self, slot, node, state, corrected=True):
        m = linear(self.tgt[node][0]) * self.rotation(slot, state).asMatrix()
        c = self.p["corrections"].get(node)
        return om.MQuaternion(c).asMatrix() * m if c and corrected else m

    def apply(self, state, lock=None):
        """Pose the target. Some rigs move a control again when a later one is posed (an automatic shoulder that reads
        the arm); then go over it once more."""
        self.sync()
        for _ in range(4):
            posed = self._apply(state, lock)
            if all(abs((quat(world(n)) * q.inverse()).w) > math.cos(math.radians(0.05) / 2) for n, q in posed.items()):
                break

    def _apply(self, state, lock):
        posed = {}
        for slot, node, mode in self.targets():
            part, _, side = slot.partition("_")
            rest = self.tgt[node][1]
            if mode == "pole":
                up = ("upperArm_" if part == "lowerArm" else "thigh_") + side
                if up in state and self._tp(up) is not None:
                    v = (rest - self._tp(up)).rotateBy(self.rotation(up, state))
                    set_world_pivot(node, self._live_tp(up) + v)
                    self._aim_pole(node, part, side, up, state)
                continue
            set_world_rotation(node, self.desired(slot, node, state))
            posed[node] = quat(world(node))
            if mode != "rot":
                set_world_pivot(node, self.goal(slot, node, mode, state, lock) + self.shift(slot, state))
            elif self.shifted(slot):
                set_translate(node, self.base(node) + om.MVector(self.now[slot][4:7]))
        return posed

    def goal(self, slot, node, mode, state, lock=None):
        """Where the hips or an IK control go (world), without their translate offset."""
        q, rest, side = self.rotation(slot, state), self.tgt[node][1], slot.partition("_")[2]
        if mode == "root":
            now = self._root_point(lambda s: state[s][1] if s in state else None)
            return self.place(now, state) + (rest - self._root_point(self._tp)).rotateBy(q)
        if slot.startswith("foot"):
            pos = (lock or {}).get(slot) or self.place(state[slot][1], state)
        else:
            up = "upperArm_" + side
            ls = self._length(self._sp, (up, "lowerArm_" + side, slot))
            lt = self._length(self._tp, (up, "lowerArm_" + side, slot))
            if not (ls and lt):
                raise RuntimeError("IK arms need upper arm, lower arm and hand mapped on both sides.")
            pos = self._live_tp(up) + (state[slot][1] - state[up][1]) * (lt / ls)
        return pos + (rest - self._tp(slot)).rotateBy(q)

    def _aim_pole(self, node, part, side, up, state):
        """Turn the pole until the target limb bends in the plane the source limb bends in. A straight limb has no such
        plane, so this fades in over a range of bend angles (profile "pole_fade", degrees). The pole is aimed first;
        then the limb itself is checked, because on some rigs it does not point exactly at its pole."""
        mid, end = part + "_" + side, ("hand_" if part == "lowerArm" else "foot_") + side
        if any(x not in state for x in (mid, end)) or self._tp(end) is None or self._tp(mid) is None:
            return
        a, m, b = (state[x][1] for x in (up, mid, end))
        if min((m - a).length(), (b - m).length(), (b - a).length()) < 1e-4:
            return
        lo, hi = self.p["pole_fade"]
        w = min(max((math.degrees((m - a).angle(b - m)) - lo) / (hi - lo), 0.0), 1.0)
        if w == 0.0:
            return
        w = w * w * (3 - 2 * w)
        src = (b - a).normal()
        bend = (m - a) - src * ((m - a) * src)
        for check in (False, True, True):
            hip = self._live_tp(up)
            axis = self._live_tp(end) - hip
            if axis.length() < 1e-4:
                return
            axis.normalize()
            want = bend.rotateBy(om.MQuaternion(src, axis))
            v = pivot(node) - hip
            have = (self._live_tp(mid) - hip) if check else v
            size = have.length()
            have = have - axis * (have * axis)
            if want.length() < 1e-4 or have.length() < 0.02 * size:
                return
            ang = math.atan2((have ^ want) * axis, have * want)
            if check and not math.radians(0.1) < abs(ang) < math.radians(30):
                return
            set_world_pivot(node, hip + v.rotateBy(om.MQuaternion(ang * w, axis)))

    def preview(self):
        self.apply(self.read())

    def store_corrections(self):
        """Remember how the controls were adjusted by hand since the last preview. Rotations are kept apart, moves become
        translate offsets. -> (number turned, number moved)"""
        state, n, moved = self.read(), 0, []
        for slot, node, mode in self.targets():
            if mode == "pole":
                continue
            c = quat(unit_rows(linear(world(node))) * unit_rows(self.desired(slot, node, state, False)).inverse())
            if abs(c.w) < math.cos(math.radians(0.1) / 2):
                self.p["corrections"][node] = [c.x, c.y, c.z, c.w]
                n += 1
            else:
                self.p["corrections"].pop(node, None)
            if mode == "rot":
                v = om.MVector([om.MDistance.uiToInternal(cmds.getAttr(node + "." + a)) for a in MOVES[:3]]) - self.base(node)
            else:
                v = (pivot(node) - self.goal(slot, node, mode, state)) * (
                    self.shift_start(slot) * self._free(slot, state).asMatrix()).inverse()
            if (v - om.MVector(self.now[slot][4:7])).length() > 0.01:
                moved.append((slot, v))
        for slot, v in moved:
            own = next(o for r, o in self.links if r["slot"] == slot)
            for i, x in enumerate(v):
                put_value(own, 4 + i, round(x, 4))
        return n, len(moved)

    def foot_locks(self, states, fps, blend=4):
        """Find frames where a source foot stands still and pin the target foot there."""
        out = [{} for _ in states]
        for s in ("foot_L", "foot_R"):
            if s not in states[0]:
                continue
            p = [st[s][1] for st in states]
            low = min(x * self.up for x in p)
            hold = []
            for i in range(len(p)):
                a, b = max(i - 1, 0), min(i + 1, len(p) - 1)
                speed = (p[b] - p[a]).length() * fps / max(b - a, 1)
                hold.append(speed < 0.3 * self.leg and p[i] * self.up - low < 0.12 * self.leg)
            path = [self.place(x, st) for x, st in zip(p, states)]
            res, i = list(path), 0
            while i < len(p):
                if not hold[i]:
                    i += 1
                    continue
                j = i
                while j + 1 < len(p) and hold[j + 1]:
                    j += 1
                if j - i >= 3:
                    mean = sum(path[i:j + 1], om.MVector()) / (j - i + 1)
                    for k in range(max(0, i - blend), min(len(p), j + blend + 1)):
                        gap = max(i - k, k - j, 0)
                        w = 1 - gap / float(blend + 1)
                        w = w * w * (3 - 2 * w)
                        pin = self._flat(mean) + self.up * (path[k] * self.up)
                        res[k] = res[k] + (pin - path[k]) * w
                i = j + 1
            for k, v in enumerate(res):
                out[k][s] = v
        return out

    def bake(self, start, end, progress=None):
        """Key the target on every frame. progress(done, total) may return False to cancel."""
        frames = [start + i for i in range(int(math.floor(end - start)) + 1)]
        if not frames:
            raise RuntimeError("The end frame is before the start frame.")
        total = len(frames) * 2
        nodes = [(n, _settable(n, (["tx", "ty", "tz"] if m != "rot" or self.shifted(s) else []) +
                               (["rx", "ry", "rz"] if m != "pole" else []))) for s, n, m in self.targets()]
        for s, n, m in self.targets():
            if m == "rot" and self.shifted(s):
                self.base(n)                # read before its keys are removed
        nodes = [(n, a) for n, a in nodes if a]
        now, auto = cmds.currentTime(q=True), cmds.autoKeyframe(q=True, state=True)
        cmds.undoInfo(openChunk=True, chunkName="MocapRetarget")
        cmds.refresh(suspend=True)
        cmds.autoKeyframe(state=False)
        try:
            states = []
            for i, f in enumerate(frames):
                cmds.currentTime(f)
                states.append(self.read())
                if progress and progress(i + 1, total) is False:
                    return False
            fps = om.MTime(1.0, om.MTime.kSeconds).asUnits(om.MTime.uiUnit())
            use_lock = self.p["foot_lock"] and self.p["legs"] == "ik" and not self.p["in_place"]
            locks = self.foot_locks(states, fps) if use_lock else [{}] * len(states)
            for n, a in nodes:
                cmds.cutKey(n, at=a, time=(frames[0], frames[-1]), clear=True)
            for i, f in enumerate(frames):
                cmds.currentTime(f)
                self.apply(states[i], locks[i])
                for n, a in nodes:
                    cmds.setKeyframe(n, at=a, time=f)
                if progress and progress(len(frames) + i + 1, total) is False:
                    return False
            return True
        finally:
            cmds.currentTime(now)
            cmds.autoKeyframe(state=auto)
            cmds.refresh(suspend=False)
            cmds.undoInfo(closeChunk=True)


def store_pose(profile, key):
    """Use the pose on screen right now as the start pose for one side ('src_rest' or 'tgt_rest')."""
    cols = ("source",) if key == "src_rest" else ("joint", "ctrl", "ik")
    nodes = {r[c] for r in profile["rows"] for c in cols if r[c]}
    if not nodes:
        raise RuntimeError("Map the characters first.")
    profile[key]["stored"] = {n: [list(world(n)), list(pivot(n))] for n in nodes}
    profile[key]["kind"] = "stored"
