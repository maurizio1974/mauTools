import hou, json, os

# ---------- settings ----------
SOP_PATH = "/obj/agent_export/OUT"          # path to your KineFX skeleton SOP, or None to use the selected node
OUT_JSON = "/home/users/m.giglioli/Desktop/kinefx_export.json"
FRANGE   = None          # (start, end), or None for the playbar range
PARENT_FIRST = True      # KineFX vertex order is parent->child; flip if the hierarchy comes out inverted
EXCLUDE  = "locomotion"  # drop any joint whose name contains this (case-insensitive)
# --------------------------------

node = hou.node(SOP_PATH) if SOP_PATH else (hou.selectedNodes() or [None])[0]
if node is None:
    raise hou.Error("No SOP. Set SOP_PATH or select your KineFX skeleton node.")

if FRANGE is None:
    fr = hou.playbar.frameRange()
    FRANGE = (int(fr[0]), int(fr[1]))
fstart, fend = FRANGE
orig_frame = hou.frame()

# names + hierarchy from the first frame (topology is constant across the animation)
hou.setFrame(fstart)
geo = node.geometry()
if geo.findPointAttrib("name") is None or geo.findPointAttrib("transform") is None:
    raise hou.Error("Not a KineFX skeleton (needs point attribs 'name' and 'transform').")

names_by_pt = {pt.number(): pt.attribValue("name") for pt in geo.points()}

# full parent map in point numbers (before exclusion)
parent_pt = {}
for prim in geo.prims():
    pts = [v.point().number() for v in prim.vertices()]
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        child, parent = (b, a) if PARENT_FIRST else (a, b)
        parent_pt[child] = parent

# joints to drop, plus a helper that skips over excluded ancestors
excluded = {p for p, nm in names_by_pt.items() if EXCLUDE.lower() in nm.lower()}
def kept_parent(pt):
    p = parent_pt.get(pt)
    while p is not None and p in excluded:
        p = parent_pt.get(p)
    return p

kept = [p for p in names_by_pt if p not in excluded]
names = [names_by_pt[p] for p in kept]
parent_name = {}
for p in kept:
    par = kept_parent(p)
    parent_name[names_by_pt[p]] = (names_by_pt[par] if par is not None else None)

# per-frame world matrices (excluded joints skipped)
frames = {}
for f in range(fstart, fend + 1):
    hou.setFrame(f)
    g = node.geometry()
    pose = {}
    for pt in g.points():
        if pt.number() in excluded:
            continue
        m = pt.attribValue("transform")          # world 3x3, row-major
        px, py, pz = pt.position()               # world translation
        pose[names_by_pt[pt.number()]] = [       # row-major 4x4 (same convention Maya wants)
            m[0], m[1], m[2], 0.0,
            m[3], m[4], m[5], 0.0,
            m[6], m[7], m[8], 0.0,
            px,   py,   pz,   1.0,
        ]
    frames[f] = pose

hou.setFrame(orig_frame)

data = {
    "fps": hou.fps(),
    "frame_start": fstart,
    "frame_end": fend,
    "joints": names,            # the parents map (not this order) defines the tree
    "parents": parent_name,     # joint name -> parent name (None = root)
    "frames": frames,           # { frame : { joint name : 16-float world matrix } }
}

path = hou.expandString(OUT_JSON)
d = os.path.dirname(path)
if d and not os.path.isdir(d):
    os.makedirs(d)
with open(path, "w") as fp:
    json.dump(data, fp, indent=4)
print("Wrote %d joints (%d excluded) x %d frames -> %s" % (
    len(names), len(excluded), fend - fstart + 1, path))