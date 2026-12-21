"""Scene side of the helper joint tool: calls the solver and builds the rig."""
import contextlib
import math

import maya.api.OpenMaya as om
import maya.cmds as cmds

PLUGIN = "demHelpers"
ROTATION_MODES = ("swing", "full", "twist")  # enum order of demPoseRbf.rotationMode
KERNELS = ("linear", "multiquadric", "gaussian")
MAX_SAMPLES = 200
TAG = "demHelpersSetup"


# --------------------------------------------------------------------------- public API


def build(
    mesh=None,
    drivers=None,
    target=None,
    helpers=4,
    start=None,
    end=None,
    step=1.0,
    rest_frame=None,
    max_influences=8,
    iterations=200,
    smooth=1e-4,
    tolerance=0.01,
    rings=3,
    lock_unaffected=True,
    keep_proportions=True,
    rotation_mode="auto",
    kernel="linear",
    combine_drivers=False,
    hide_original=True,
    name=None,
):
    """Create helper joints that reproduce correctives or a simulation on a skinned mesh.

    The corrected mesh (or ``target``) is sampled over ``start``..``end``. A duplicate mesh is skinned to
    the original joints plus the new helpers, and each helper is driven by the rotation of
    a driver joint. The original mesh and its deformers are left untouched.

    :param mesh: Skinned mesh with its correctives active. Defaults to the selection.
    :param drivers: Joint(s) whose rotation triggers the correctives. Leave empty to find
        them: each area of the mesh gets the nearby joint(s) that best predict its
        deformation.
    :param target: Separate mesh to match, e.g. a cached muscle simulation. Same topology as
        ``mesh`` and animated in sync with its skeleton. Without it, ``mesh`` is matched with
        its own correctives.
    :param helpers: Total number of helper joints. 0 creates four per driven area.
    :param rest_frame: Frame with the rig in its neutral pose. Defaults to ``start``.
    :param max_influences: Maximum joints per vertex, in the re-solved area.
    :param smooth: Weight smoothing; raise (1e-3, 1e-2) for softer weights.
    :param tolerance: Ignore corrections smaller than this fraction of the largest one.
    :param rings: Vertex rings around the corrected area that may be re-weighted too.
    :param lock_unaffected: Keep the original weights outside the corrected area.
    :param keep_proportions: True layers the helpers over the original weights, so joints
        that are not animated in the range keep working. False lets Dem Bones re-solve every
        weight: animate all relevant joints in the range when using it.
    :param rotation_mode: "auto", "swing" (ignore twist), "twist" or "full".
    :param combine_drivers: False gives each helper its single best driver. True makes
        every helper react to the combined pose of all drivers.
    :return: dict with the created nodes and the measured error.
    """
    if rotation_mode not in ("auto",) + ROTATION_MODES:
        raise ValueError("rotation_mode must be auto, swing, full or twist")
    if kernel not in KERNELS:
        raise ValueError("kernel must be one of {}".format(", ".join(KERNELS)))
    _load_plugin()
    transform, shape = _resolve_mesh(mesh)
    target_transform, target_shape = _resolve_mesh(target) if target else (None, shape)
    skin = _find_skin(shape)
    automatic = not drivers
    drivers = None if automatic else _resolve_drivers(drivers)
    start = cmds.playbackOptions(q=True, min=True) if start is None else float(start)
    end = cmds.playbackOptions(q=True, max=True) if end is None else float(end)
    rest_frame = start if rest_frame is None else float(rest_frame)
    prefix = name or _short(transform)

    if cmds.getAttr(skin + ".skinningMethod") != 0:
        cmds.warning(
            "{} is not Classic Linear. The helpers will also approximate that difference, "
            "because the result uses Classic Linear.".format(skin)
        )

    with _undo_chunk(), _select_after() as chosen, _keep_time(), _refresh_suspended():
        drivers = _check_drivers(drivers, skin, start, end)
        parents = {d: (cmds.listRelatives(d, parent=True, fullPath=True) or [None])[0]
                   for d in drivers}
        tracked = list(dict.fromkeys(drivers + [p for p in parents.values() if p]))
        extra = {}
        if automatic:
            extra = {"driver": drivers, "driversPerRegion": 3, "nearDistance": 3}
        elif len(drivers) > 1 and not combine_drivers:
            extra = {"driver": drivers}
        raw = cmds.demHelperSolve(
            mesh=shape, target=target_shape, skinCluster=skin, startFrame=start, endFrame=end,
            step=step, restFrame=rest_frame, helpers=helpers, maxInfluences=max_influences,
            iterations=iterations, smooth=smooth, tolerance=tolerance, rings=rings,
            lockUnaffected=lock_unaffected, layered=keep_proportions, track=tracked, **extra
        )
        sol = _Solution(raw, tracked)
        rest_k = min(range(len(sol.frames)), key=lambda k: abs(sol.frames[k] - rest_frame))

        warnings = []
        # Which drivers each helper listens to.
        if sol.regions:
            keys = [tuple(drivers[d] for d in sol.regions[r]["drivers"]) for r in sol.owners]
        else:
            keys = [tuple(drivers)] * sol.num_helpers
        needed = [d for d in drivers if any(d in key for key in keys)]
        infos = {d: _DriverInfo(d, sol, rest_k, rotation_mode) for d in needed}
        if not automatic:
            for d in drivers:
                if d not in infos or not infos[d].moves:
                    warnings.append("{} is not used: it does not rotate, or another driver "
                                    "explains its area better.".format(_short(d)))

        groups = {}
        for h, key in enumerate(keys):
            key = tuple(d for d in key if infos[d].moves) or key
            candidates = list(dict.fromkeys(list(key) + [parents[d] for d in key]))
            groups.setdefault(key, []).append(_plan_parent(sol, h, candidates, rest_k))

        cmds.currentTime(rest_frame)
        joints, rbfs, conflicts = [None] * sol.num_helpers, [], []
        for key, plans in groups.items():
            for plan in plans:
                joints[plan.index] = _create_joint(plan, prefix, key[0], rest_k)
            rbf, conflict, worst = _create_rbf(
                [infos[d] for d in key], plans, [joints[p.index] for p in plans],
                kernel, prefix, rest_k)
            rbfs.append(rbf)
            conflicts.append((conflict, sol.frames[worst], key))
        result, new_skin = _create_skinned_duplicate(
            transform, shape, skin, sol, joints, prefix, max_influences)

        rms, peak = _measure(shape, target_shape, result, sol)
        created = [result] + joints + rbfs
        setup = _tag(prefix, created, transform, target_transform)
        if hide_original:
            _set_visible(transform, False)
            if target:
                _set_visible(target_transform, False)
        chosen.append(result)

    # The solve fitted the target but the pose-driven rig does not: the shape depends on more
    # than the drivers' pose.
    if rms > 2.0 * sol.rms_after and rms > 0.15 * sol.rms_before:
        conflict, frame, key = max(conflicts, key=lambda c: c[0])
        warnings.append(
            "The same pose of {} has different shapes in the target (worst near frame {:g}), so "
            "the average is used. Either another joint is involved, or the target has jiggle or "
            "other time-based motion, which a pose-driven rig cannot follow.".format(
                " + ".join(_short(d) for d in key), frame))
    if rms > 0.3 * sol.rms_before:
        warnings.append("Less than 70% of the corrective was reproduced. Try more helpers, and "
                        "check that the drivers really trigger it.")
    report = {
        "setup": setup, "mesh": result, "skinCluster": new_skin,
        "joints": [_short(j) for j in joints], "rbf": rbfs,
        "correction_rms": sol.rms_before, "correction_max": sol.max_before,
        "error_rms": rms, "error_max": peak, "warnings": warnings,
        "modes": {_short(d): i.mode for d, i in infos.items()},
        "regions": [
            {"drivers": [_short(drivers[d]) for d in r["drivers"]], "helpers": r["helpers"],
             "vertices": r["vertices"], "reproduced": _kept(r["after"], r["before"])}
            for r in sol.regions],
    }
    for w in warnings:
        cmds.warning(w)
    print(format_report(report))
    return report


def _kept(after, before):
    return 100.0 * (1.0 - after / before) if before else 0.0


def format_report(r):
    kept = _kept(r["error_rms"], r["correction_rms"])
    text = (
        "{mesh}: {n} helper joints.\n"
        "  Deformation size  rms {correction_rms:.4g}  max {correction_max:.4g}\n"
        "  Remaining error   rms {error_rms:.4g}  max {error_max:.4g}\n"
        "  Reproduced: {kept:.1f}%"
    ).format(n=len(r["joints"]), kept=kept, **r)
    if len(r["regions"]) > 1 or any(len(g["drivers"]) > 1 for g in r["regions"]):
        text += "\n  By driver (before the RBF):"
        for g in sorted(r["regions"], key=lambda g: -g["vertices"]):
            text += "\n    {:<36} {:>2} helpers  {:>6} verts  {:.1f}%".format(
                " + ".join(g["drivers"]), g["helpers"], g["vertices"], g["reproduced"])
    return text


def toggle(setup=None):
    """Switch the viewport between the mesh that was matched and the helper-joint mesh."""
    setup = _resolve_setup(setup)
    original = _linked(setup, "target") or _linked(setup, "original")
    result = _linked(setup, "result")
    show_result = not cmds.getAttr(result + ".visibility")
    _set_visible(result, show_result)
    _set_visible(original, not show_result)
    return result if show_result else original


def remove(setup=None):
    """Delete everything a build created and show the original mesh again."""
    setup = _resolve_setup(setup)
    with _undo_chunk():
        originals = [n for n in (_linked(setup, "original"), _linked(setup, "target")) if n]
        nodes = cmds.sets(setup, q=True) or []
        # Delete the mesh first so its skinCluster does not react to vanishing joints.
        for node in sorted(nodes, key=lambda n: cmds.nodeType(n) == "joint"):
            if cmds.objExists(node):
                cmds.delete(node)
        if cmds.objExists(setup):
            cmds.delete(setup)
        for original in originals:
            _set_visible(original, True)


def bake(setup=None, start=None, end=None):
    """Replace the RBF with keys on the helpers, e.g. before an FBX export."""
    setup = _resolve_setup(setup)
    start = cmds.playbackOptions(q=True, min=True) if start is None else start
    end = cmds.playbackOptions(q=True, max=True) if end is None else end
    nodes = cmds.sets(setup, q=True) or []
    joints = [n for n in nodes if cmds.nodeType(n) == "joint"]
    with _undo_chunk(), _refresh_suspended():
        cmds.bakeResults(joints, t=(start, end), at=["t", "r"], simulation=True)
        rbfs = [n for n in nodes if cmds.nodeType(n) == "demPoseRbf" and cmds.objExists(n)]
        if rbfs:
            cmds.delete(rbfs)
    return joints


def setups():
    return [s for s in cmds.ls(type="objectSet") if cmds.attributeQuery(TAG, node=s, exists=True)]


# --------------------------------------------------------------------------- solver result


class _Solution(object):
    """Unpacks the flat array returned by demHelperSolve (see HelperSolveCmd.cpp)."""

    def __init__(self, raw, tracked):
        nv, nb, nh, nf, nt, nw = [int(x) for x in raw[:6]]
        self.rms_before, self.max_before, self.rms_after, self.max_after = raw[6:10]
        self.num_affected = int(raw[10])
        self.num_vertices, self.num_joints, self.num_helpers = nv, nb, nh
        num_regions, has_rest = int(raw[12]), bool(raw[13])
        at = 14

        def matrices(count):
            nonlocal at
            out = [om.MMatrix(raw[at + 16 * i: at + 16 * (i + 1)]) for i in range(count)]
            at += 16 * count
            return out

        self.frames = raw[at: at + nf]
        at += nf
        self.world = {t: matrices(nf) for t in tracked}
        self.local = {t: matrices(nf) for t in tracked}
        self.world[None] = self.local[None] = [om.MMatrix()] * nf
        self.helper = [matrices(nf) for _ in range(nh)]
        self.centers = [om.MPoint(raw[at + 3 * h: at + 3 * h + 3]) for h in range(nh)]
        at += 3 * nh
        self.owners = [int(x) for x in raw[at: at + nh]]
        at += nh
        self.regions = []
        for _ in range(num_regions):
            count = int(raw[at + 4])
            self.regions.append({
                "helpers": int(raw[at]), "vertices": int(raw[at + 1]),
                "before": raw[at + 2], "after": raw[at + 3],
                "drivers": [int(x) for x in raw[at + 5: at + 5 + count]]})
            at += 5 + count
        self.rest = raw[at: at + 3 * nv] if has_rest else None
        at += 3 * nv if has_rest else 0
        self.weights = [
            (int(raw[i]), int(raw[i + 1]), raw[i + 2]) for i in range(at, at + 3 * nw, 3)
        ]
        self.size = max(
            [(c - self.centers[0]).length() for c in self.centers] + [self.max_before, 1e-6])


# --------------------------------------------------------------------------- planning


class _DriverInfo(object):
    """Pose features of one driver joint; mirrors PoseRbfNode::features."""

    def __init__(self, joint, sol, rest_k, mode):
        self.joint = joint
        self.local = sol.local[joint]
        self.rest = self.local[rest_k]
        self.axis = _aim_axis(joint)
        dirs = [self._dir(m) for m in self.local]
        twists = [self._twist(m) for m in self.local]
        swing = max(dirs[rest_k].angle(d) for d in dirs)
        twist = max(abs(t) for t in twists)
        self.moves = max(swing, twist) > math.radians(0.5)
        if mode == "auto":
            limit = math.radians(10)
            if twist < limit:
                mode = "swing"
            else:
                mode = "full" if swing > limit else "twist"
        self.mode = mode
        self.features = [self._feature(m) for m in self.local]

    def _rot(self, m):
        return om.MTransformationMatrix(m).asRotateMatrix()

    def _dir(self, m):
        return self.axis * self._rot(m)

    def _twist(self, m):
        q = om.MTransformationMatrix(m * self.rest.inverse()).rotation(asQuaternion=True)
        angle = 2.0 * math.atan2(om.MVector(q.x, q.y, q.z) * self.axis, q.w)
        return math.atan2(math.sin(angle), math.cos(angle))

    def _feature(self, m):
        if self.mode == "swing":
            return tuple(self._dir(m))
        if self.mode == "twist":
            t = self._twist(m)
            return (math.cos(t), math.sin(t))
        r = self._rot(m)
        return tuple(r[4 * i + j] / math.sqrt(2.0) for i in range(3) for j in range(3))


class _Plan(object):
    def __init__(self, index, parent, bind, local):
        self.index, self.parent, self.bind, self.local = index, parent, bind, local


def _plan_parent(sol, h, candidates, rest_k):
    """Parent the helper where it has the least left to do.

    It then follows the skeleton by itself and the RBF only adds the correction.
    """
    best = None
    for parent in candidates:
        pw = sol.world[parent]
        rot = om.MTransformationMatrix(pw[rest_k]).asRotateMatrix()
        bind = om.MMatrix(rot)
        for i in range(3):
            bind[12 + i] = sol.centers[h][i]
        local = []
        cost = 0.0
        for k, m in enumerate(sol.helper[h]):
            t = om.MTransformationMatrix(bind * m * pw[k].inverse())
            local.append((t.translation(om.MSpace.kTransform), t.rotation(asQuaternion=True)))
        ref = local[rest_k]
        for pos, quat in local:
            cost += (pos - ref[0]).length() ** 2 / sol.size ** 2 + _angle(quat, ref[1]) ** 2
        if best is None or cost < best[0]:
            best = (cost, _Plan(h, parent, bind, local))
    return best[1]


def _pick_samples(feats, rest_k):
    """Frames with distinct poses, neutral pose first."""
    threshold = math.radians(0.5)
    order = [rest_k] + [k for k in range(len(feats)) if k != rest_k]
    while True:
        keep, owner = [], {}
        for k in order:
            near = min(keep, key=lambda i: _dist(feats[i], feats[k])) if keep else None
            if near is None or _dist(feats[near], feats[k]) > threshold:
                keep.append(k)
                owner[k] = k
            else:
                owner[k] = near
            if len(keep) > MAX_SAMPLES:
                break
        if len(keep) <= MAX_SAMPLES:
            return keep, owner
        threshold *= 1.5


# --------------------------------------------------------------------------- node creation


def _create_joint(plan, prefix, driver, rest_k):
    base = "{}_{}_helper{}".format(prefix, _short(driver), plan.index + 1)
    kwargs = {"parent": plan.parent} if plan.parent else {}
    joint = cmds.createNode("joint", name=base, skipSelect=True, **kwargs)
    joint = cmds.ls(joint, long=True)[0]
    pos, quat = plan.local[rest_k]
    euler = quat.asEulerRotation()
    cmds.setAttr(joint + ".segmentScaleCompensate", False)
    cmds.setAttr(joint + ".translate", *_to_ui(pos))
    cmds.setAttr(joint + ".rotate", *[_angle_to_ui(a) for a in (euler.x, euler.y, euler.z)])
    cmds.setAttr(joint + ".radius", 0.6 * cmds.getAttr(driver + ".radius"))
    cmds.setAttr(joint + ".overrideEnabled", True)
    cmds.setAttr(joint + ".overrideColor", 17)
    return joint


def _create_rbf(infos, plans, joints, kernel, prefix, rest_k):
    modes = {i.mode for i in infos}
    if len(modes) > 1:  # one node has one mode; use the one that sees everything
        for i in infos:
            i.mode = "full"
            i.features = [i._feature(m) for m in i.local]
    node = cmds.createNode(
        "demPoseRbf", name="{}_{}_rbf".format(prefix, _short(infos[0].joint)), skipSelect=True)
    cmds.setAttr(node + ".rotationMode", ROTATION_MODES.index(infos[0].mode))
    cmds.setAttr(node + ".kernel", KERNELS.index(kernel))
    for d, info in enumerate(infos):
        cmds.setAttr("{}.driverRestMatrix[{}]".format(node, d), *info.rest, type="matrix")
        cmds.setAttr("{}.driverAxis[{}]".format(node, d), *info.axis)
        cmds.connectAttr(info.joint + ".matrix", "{}.driverMatrix[{}]".format(node, d))

    feats = [sum((i.features[k] for i in infos), ()) for k in range(len(infos[0].features))]
    keep, owner = _pick_samples(feats, rest_k)
    for s, k in enumerate(keep):
        for d, info in enumerate(infos):
            cmds.setAttr("{}.sample[{}].sampleMatrix[{}]".format(node, s, d),
                         *info.local[k], type="matrix")
        pose = []
        same = [i for i, o in owner.items() if o == k]
        for plan in plans:
            pos, q = _average([plan.local[i] for i in same])
            pose += [pos.x, pos.y, pos.z, q.x, q.y, q.z, q.w]
        cmds.setAttr("{}.sample[{}].samplePose".format(node, s), pose, type="doubleArray")
    for o, joint in enumerate(joints):
        cmds.connectAttr("{}.output[{}].outTranslate".format(node, o), joint + ".translate")
        cmds.connectAttr("{}.output[{}].outRotate".format(node, o), joint + ".rotate")

    conflict, worst = 0.0, rest_k
    for plan in plans:
        for k, o in owner.items():
            e = (plan.local[k][0] - plan.local[o][0]).length()
            if e > conflict:
                conflict, worst = e, k
    return node, conflict, worst


def _average(poses):
    """Mean of (position, quaternion) pairs that lie close together."""
    ref = poses[0][1]
    pos, total = om.MVector(), [0.0] * 4
    for p, q in poses:
        pos += om.MVector(p) / len(poses)
        sign = 1.0 if q.x * ref.x + q.y * ref.y + q.z * ref.z + q.w * ref.w >= 0 else -1.0
        for i, v in enumerate((q.x, q.y, q.z, q.w)):
            total[i] += sign * v
    return pos, om.MQuaternion(*total).normal()


def _create_skinned_duplicate(transform, shape, skin, sol, joints, prefix, max_influences):
    dup = cmds.duplicate(transform, name=prefix + "_helpers", returnRootsOnly=True)[0]
    dup = cmds.ls(dup, long=True)[0]
    for child in cmds.listRelatives(dup, children=True, fullPath=True) or []:
        if cmds.nodeType(child) != "mesh" or cmds.getAttr(child + ".intermediateObject"):
            cmds.delete(child)

    # Put the duplicate in the undeformed shape the skinCluster receives.
    geo = _geometry_index(skin, shape)
    source = cmds.listConnections("{}.input[{}].inputGeometry".format(skin, geo),
                                  source=True, destination=False, plugs=True)[0]
    rest_shape = cmds.createNode("mesh", skipSelect=True)
    rest = cmds.listRelatives(rest_shape, parent=True, fullPath=True)[0]
    cmds.connectAttr(source, rest_shape + ".inMesh")
    if sol.rest:  # the target's own neutral shape, stored as offsets so undo/redo keep it
        base = om.MFnMesh(_dag(rest_shape)).getPoints(om.MSpace.kObject)
        for v, p in enumerate(base):
            off = [om.MDistance.internalToUI(sol.rest[3 * v + i] - p[i]) for i in range(3)]
            cmds.setAttr("{}.pnts[{}]".format(rest_shape, v), *off, type="float3")
    cmds.blendShape(rest, dup, weight=(0, 1.0), origin="local")
    cmds.delete(dup, constructionHistory=True)
    cmds.delete(rest)

    influences = cmds.ls(cmds.skinCluster(skin, q=True, influence=True), long=True)
    everything = influences + joints
    bindable = [i for i in everything if cmds.nodeType(i) == "joint"]
    new = cmds.skinCluster(
        bindable, dup, toSelectedBones=True, skinMethod=0, normalizeWeights=1,
        maximumInfluences=max_influences, obeyMaxInfluences=False,
        name=prefix + "_helpers_skinCluster")[0]
    for other in everything:
        if other not in bindable:
            cmds.skinCluster(new, e=True, addInfluence=other, weight=0)

    old_ids, new_ids = _influence_ids(skin), _influence_ids(new)
    cmds.setAttr(new + ".geomMatrix", *cmds.getAttr(skin + ".geomMatrix"), type="matrix")
    for joint in influences:
        src = "{}.bindPreMatrix[{}]".format(skin, old_ids[joint])
        dst = "{}.bindPreMatrix[{}]".format(new, new_ids[joint])
        plug = cmds.listConnections(src, source=True, destination=False, plugs=True)
        if plug:
            cmds.connectAttr(plug[0], dst, force=True)
        else:
            cmds.setAttr(dst, *cmds.getAttr(src), type="matrix")
    _apply_weights(new, dup, sol, [new_ids[j] for j in everything])
    return dup, new


def _apply_weights(new, dup, sol, ids):
    cmds.setAttr(new + ".normalizeWeights", 0)
    cmds.skinPercent(new, dup, pruneWeights=100, normalize=False)
    for v, b, w in sol.weights:
        cmds.setAttr("{}.weightList[{}].weights[{}]".format(new, v, ids[b]), w)
    cmds.setAttr(new + ".normalizeWeights", 1)


# --------------------------------------------------------------------------- measuring


def _measure(shape, target_shape, result, sol):
    """Compare the finished rig, RBF included, with the matched mesh in Maya.

    The rms is per *corrected* vertex, the same basis as the solver's rms_before, while
    still counting errors on every vertex a helper touches.
    """
    touched = sorted({v for v, b, _ in sol.weights if b >= sol.num_joints})
    result_shape = cmds.listRelatives(result, shapes=True, noIntermediate=True, fullPath=True)[0]
    paths = [_dag(target_shape), _dag(result_shape)]
    a, b = [om.MFnMesh(p) for p in paths]
    cmds.currentTime(sol.frames[0])
    in_world = target_shape != shape and _sits_on(paths, a, b)
    count = len(sol.frames)
    picks = sorted({int(round(i * (count - 1) / 19.0)) for i in range(20)})
    total, peak = 0.0, 0.0
    for k in picks:
        cmds.currentTime(sol.frames[k])
        pa, pb = a.getPoints(om.MSpace.kObject), b.getPoints(om.MSpace.kObject)
        if in_world:
            m = paths[0].inclusiveMatrix() * paths[1].inclusiveMatrixInverse()
            pa = [p * m for p in pa]
        for v in touched:
            e = (pa[v] - pb[v]).length()
            total += e * e
            peak = max(peak, e)
    return math.sqrt(total / (len(picks) * sol.num_affected)), peak


def _sits_on(paths, a, b):
    """True if the target lies on the result in world space rather than standing beside it."""
    m = paths[0].inclusiveMatrix() * paths[1].inclusiveMatrixInverse()
    pa, pb = a.getPoints(om.MSpace.kObject), b.getPoints(om.MSpace.kObject)
    return sum((p * m - q).length() for p, q in zip(pa, pb)) < \
        sum((p - q).length() for p, q in zip(pa, pb))


# --------------------------------------------------------------------------- scene helpers


def _load_plugin():
    if not cmds.pluginInfo(PLUGIN, q=True, loaded=True):
        cmds.loadPlugin(PLUGIN)


def _resolve_mesh(mesh):
    if mesh is None:
        picked = [s for s in cmds.ls(sl=True, long=True, objectsOnly=True)
                  if cmds.nodeType(s) == "mesh"
                  or cmds.listRelatives(s, shapes=True, type="mesh")]
        if not picked:
            raise RuntimeError("Select the skinned mesh or pass mesh=.")
        mesh = picked[0]
    found = cmds.ls(mesh, long=True)
    if len(found) != 1:
        raise RuntimeError("Mesh '{}' {}.".format(mesh, "not found" if not found else "is not unique"))
    node = found[0]
    if cmds.nodeType(node) == "mesh":
        return cmds.listRelatives(node, parent=True, fullPath=True)[0], node
    shapes = cmds.listRelatives(
        node, shapes=True, noIntermediate=True, type="mesh", fullPath=True) or []
    if len(shapes) != 1:
        raise RuntimeError("'{}' must have exactly one visible mesh shape.".format(mesh))
    return node, shapes[0]


def _resolve_drivers(drivers):
    if isinstance(drivers, str):
        drivers = [drivers]
    if not drivers:
        raise RuntimeError("Pass at least one driver joint, e.g. the shoulder.")
    out = []
    for d in drivers:
        found = cmds.ls(d, long=True, type="joint")
        if len(found) != 1:
            raise RuntimeError("Driver '{}' is not a unique joint.".format(d))
        out.append(found[0])
    return list(dict.fromkeys(out))


def _check_drivers(drivers, skin, start, end):
    """Return the drivers to use, or all rotating joints when none are given.

    Fails before the solve if no driver rotates, and names the joints that do.
    """
    joints = cmds.ls(cmds.skinCluster(skin, q=True, influence=True), type="joint", long=True)
    joints = [j for j in joints if not cmds.listConnections(j + ".rotate", type="demPoseRbf")]
    joints = list(dict.fromkeys((drivers or []) + joints))
    first, rotating = {}, set()
    count = max(2, min(200, int(end - start) + 1))
    for i in range(count):
        cmds.currentTime(start + (end - start) * i / (count - 1.0))
        for j in joints:
            if j in rotating:
                continue
            m = om.MTransformationMatrix(om.MMatrix(cmds.getAttr(j + ".matrix")))
            q = m.rotation(asQuaternion=True)
            if _angle(q, first.setdefault(j, q)) > math.radians(1.0):
                rotating.add(j)
        if drivers and rotating.intersection(drivers):
            return drivers
    found = [j for j in joints if j in rotating]
    if not drivers:
        if found:
            return found
        raise RuntimeError("No joint of {} rotates between frames {:g} and {:g}. Animate the "
                           "skeleton in sync with the target first.".format(skin, start, end))
    raise RuntimeError(
        "{} does not rotate between frames {:g} and {:g}. The driver must be the joint whose "
        "rotation triggers the corrective. {}".format(
            ", ".join(_short(d) for d in drivers), start, end,
            "Joints that rotate in this range: {}.".format(
                ", ".join(_short(j) for j in found[:10])) if found
            else "No joint of this skinCluster rotates in this range; animate the driver first."))


def _find_skin(shape):
    skins = cmds.ls(cmds.listHistory(shape, pruneDagObjects=True) or [], type="skinCluster")
    if len(skins) != 1:
        raise RuntimeError("{} needs exactly one skinCluster, found {}.".format(
            _short(shape), len(skins)))
    return skins[0]


def _geometry_index(skin, shape):
    try:
        import maya.api.OpenMayaAnim as oma
        fn = oma.MFnSkinCluster(om.MSelectionList().add(skin).getDependNode(0))
        return fn.indexForOutputShape(_dag(shape).node())
    except (RuntimeError, AttributeError):
        return (cmds.getAttr(skin + ".input", multiIndices=True) or [0])[0]


def _influence_ids(skin):
    ids = {}
    for i in cmds.getAttr(skin + ".matrix", multiIndices=True) or []:
        src = cmds.listConnections("{}.matrix[{}]".format(skin, i), source=True, destination=False)
        if src:
            ids[cmds.ls(src[0], long=True)[0]] = i
    return ids


def _aim_axis(joint):
    """Unit direction to the furthest child joint, in the joint's own space."""
    best = om.MVector(1, 0, 0)
    length = 1e-4
    for child in cmds.listRelatives(joint, children=True, type="joint", fullPath=True) or []:
        if cmds.listConnections(child + ".translate", type="demPoseRbf"):
            continue  # a helper from an earlier build
        v = om.MVector(cmds.getAttr(child + ".translate")[0])
        if v.length() > length:
            best, length = v.normal(), v.length()
    return best


def _tag(prefix, nodes, original, target):
    node = cmds.sets(nodes, name=prefix + "_helpers_SET")
    cmds.addAttr(node, longName=TAG, attributeType="bool", defaultValue=True)
    for attr, linked in (("original", original), ("result", nodes[0]), ("target", target)):
        cmds.addAttr(node, longName=attr, attributeType="message")
        if linked:
            cmds.connectAttr(linked + ".message", "{}.{}".format(node, attr))
    return node


def _linked(setup, attr):
    found = cmds.listConnections("{}.{}".format(setup, attr), source=True, destination=False)
    return found[0] if found else None


def _resolve_setup(setup):
    if setup:
        return setup
    every = setups()
    chosen = set(cmds.ls(sl=True, long=True))
    for s in every:
        linked = cmds.ls([n for n in (_linked(s, a) for a in ("original", "result", "target")) if n]
                         + (cmds.sets(s, q=True) or []), long=True)
        if chosen & set(linked):
            return s
    if len(every) == 1:
        return every[0]
    raise RuntimeError("Select the mesh of the helper setup to use." if every
                       else "There is no helper setup in this scene.")


def _set_visible(node, state):
    try:
        cmds.setAttr(node + ".visibility", state)
    except RuntimeError:
        cmds.warning("{}.visibility is locked or connected; left as is.".format(_short(node)))


def _dag(name):
    return om.MSelectionList().add(name).getDagPath(0)


def _short(node):
    return node.split("|")[-1].split(":")[-1]


def _dist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def _angle(a, b):
    dot = abs(a.x * b.x + a.y * b.y + a.z * b.z + a.w * b.w)
    return 2.0 * math.acos(min(1.0, dot))


def _to_ui(vec):
    return [om.MDistance.internalToUI(v) for v in vec]


def _angle_to_ui(value):
    return om.MAngle.internalToUI(value)


@contextlib.contextmanager
def _undo_chunk():
    cmds.undoInfo(openChunk=True, chunkName="demHelpers")
    try:
        yield
    finally:
        cmds.undoInfo(closeChunk=True)


@contextlib.contextmanager
def _keep_time():
    now = cmds.currentTime(q=True)
    try:
        yield
    finally:
        cmds.currentTime(now)


@contextlib.contextmanager
def _select_after():
    """Select the nodes added to the yielded list, or restore the selection if none were."""
    before, chosen = cmds.ls(sl=True, long=True), []
    try:
        yield chosen
    finally:
        sel = [n for n in (chosen or before) if cmds.objExists(n)]
        cmds.select(sel) if sel else cmds.select(clear=True)


@contextlib.contextmanager
def _refresh_suspended():
    if cmds.about(batch=True):
        yield
        return
    cmds.refresh(suspend=True)
    try:
        yield
    finally:
        cmds.refresh(suspend=False)
