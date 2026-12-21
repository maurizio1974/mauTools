"""Maya scene bridge using maya.cmds and Maya Python API 2.0 (OpenMaya)."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
from typing import Any, Callable

IMAGE_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".exr", ".tx", ".hdr", ".tga", ".bmp", ".psd", ".dds",
}

RAW_FILENAME_KEYWORDS = (
    "normal", "nrm", "bump", "rough", "rgh", "metal", "met", "disp",
    "height", "ao", "orm", "mask", "spec", "opacity", "alpha", "gloss", "cavity",
)

TEXTURE_2D_WITH_PLACE2D = {
    "file", "ramp", "checker", "fractal", "grid", "noise", "cloth", "mountain", "bulge", "water",
}

IGNORED_NODE_TYPES = {
    "defaultColorMgtGlobals",
    "colorManagementGlobals",
    "materialInfo",
    "lightLinker",
    "defaultShaderList",
    "defaultTextureList",
    "defaultRenderUtilityList",
    "defaultLightList",
    "renderLayer",
    "renderLayerManager",
    "partition",
    "nodeGraphEditorInfo",
    "hyperLayout",
    "hyperGraphInfo",
    "displayLayer",
    "displayLayerManager",
    "objectSet",
    "time",
    "renderGlobals",
    "renderGlobalsList",
    "hardwareRenderingGlobals",
    "redshiftOptions",
}

DEFAULT_BUILT_IN_MATERIALS = {"lambert1", "standardSurface1", "particleCloud1", "shaderGlow1"}
DEFAULT_BUILT_IN_SHADING_GROUPS = {"initialShadingGroup", "initialParticleSE"}

PLACE2D_REDUNDANT_ATTRS = {
    "coverage",
    "translateFrame",
    "rotateFrame",
    "mirrorU",
    "mirrorV",
    "stagger",
    "wrapU",
    "wrapV",
    "repeatUV",
    "offset",
    "rotateUV",
    "noiseUV",
    "vertexUvOne",
    "vertexUvTwo",
    "vertexUvThree",
    "vertexCameraOne",
    "outUvFilterSize",
    "uvFilterSize",
}

LAYOUT_FILEINFO_KEY = "novashade_layout"
SESSION_FILEINFO_KEY = "novashade_session"
MAT_GROUPS_FILEINFO_KEY = "novashade_mat_groups"


@contextlib.contextmanager
def undo_chunk(name: str = "StormShade"):
    """Group Maya operations into a single undo chunk."""
    import maya.cmds as cmds

    cmds.undoInfo(openChunk=True, chunkName=name)
    try:
        yield
    finally:
        cmds.undoInfo(closeChunk=True)


def _node_exists(name: str) -> bool:
    import maya.cmds as cmds

    return bool(name and cmds.objExists(name))


def _is_dag_node(name: str) -> bool:
    import maya.cmds as cmds

    try:
        return "dagNode" in (cmds.nodeType(name, inherited=True) or [])
    except Exception:
        return False


def _is_light_node(name: str) -> bool:
    import maya.cmds as cmds

    try:
        ntype = cmds.nodeType(name)
        light_types = set(cmds.listNodeTypes("light") or [])
        if ntype in light_types:
            return True
        inherited = cmds.nodeType(name, inherited=True) or []
        return "light" in inherited
    except Exception:
        return False


def _should_ignore_node(name: str) -> bool:
    import maya.cmds as cmds

    if not _node_exists(name):
        return True
    ntype = cmds.nodeType(name)
    if ntype in IGNORED_NODE_TYPES:
        return True
    if _is_dag_node(name):
        if _is_light_node(name):
            return False
        return True
    return False


def _extract_primary_color(mat_name: str) -> tuple[float, float, float]:
    import maya.cmds as cmds

    for attr in ("base_color", "diffuse_color", "color"):
        plug = f"{mat_name}.{attr}"
        if cmds.objExists(plug):
            try:
                # Never evaluate connected texture networks just to draw a material list dot
                if cmds.listConnections(plug, source=True, destination=False):
                    return (0.45, 0.50, 0.58)
                val = cmds.getAttr(plug)
                if isinstance(val, list) and val and isinstance(val[0], (tuple, list)):
                    val = val[0]
                if isinstance(val, (tuple, list)) and len(val) >= 3:
                    return (
                        max(0.0, min(1.0, float(val[0]))),
                        max(0.0, min(1.0, float(val[1]))),
                        max(0.0, min(1.0, float(val[2]))),
                    )
            except Exception:
                pass
    return (0.45, 0.48, 0.55)


def get_assigned_objects_count(mat_name: str) -> int:
    import maya.cmds as cmds

    if not _node_exists(mat_name):
        return 0
    sgs = cmds.listConnections(mat_name, type="shadingEngine", source=False, destination=True) or []
    total = 0
    for sg in set(sgs):
        members = cmds.sets(sg, q=True) or []
        total += len(members)
    return total


def list_scene_materials(include_defaults: bool = True) -> list[dict[str, Any]]:
    """Return all scene materials with type, swatch color, and assignment count."""
    import maya.cmds as cmds

    mats = cmds.ls(materials=True) or []
    results: list[dict[str, Any]] = []
    for mat in sorted(set(mats), key=lambda m: (m in DEFAULT_BUILT_IN_MATERIALS, m.lower())):
        is_default = mat in DEFAULT_BUILT_IN_MATERIALS
        if not include_defaults and is_default:
            continue
        ntype = cmds.nodeType(mat)
        results.append(
            {
                "name": mat,
                "node_type": ntype,
                "color": _extract_primary_color(mat),
                "assigned_count": get_assigned_objects_count(mat),
                "is_default": is_default,
            }
        )
    return results


def _count_downstream_connections(node_name: str) -> int:
    import maya.cmds as cmds

    try:
        conns = cmds.listConnections(node_name, source=False, destination=True) or []
        return len({c for c in conns if not _should_ignore_node(c)})
    except Exception:
        return 0


def _extract_light_color(light_name: str) -> tuple[float, float, float]:
    import maya.cmds as cmds

    for attr in ("color", "tint_color"):
        plug = f"{light_name}.{attr}"
        if cmds.objExists(plug):
            try:
                if cmds.listConnections(plug, source=True, destination=False):
                    return (0.95, 0.79, 0.30)
                val = cmds.getAttr(plug)
                if isinstance(val, list) and val and isinstance(val[0], (tuple, list)):
                    val = val[0]
                if isinstance(val, (tuple, list)) and len(val) >= 3:
                    return (
                        max(0.0, min(1.0, float(val[0]))),
                        max(0.0, min(1.0, float(val[1]))),
                        max(0.0, min(1.0, float(val[2]))),
                    )
            except Exception:
                pass
    return (0.95, 0.79, 0.30)


def list_scene_nodes_by_category(category: str, include_defaults: bool = True) -> list[dict[str, Any]]:
    """Return scene nodes for a browser category ('materials', 'textures', 'utilities', 'shading_groups', 'lights')."""
    import maya.cmds as cmds

    cat = (category or "materials").strip().lower()
    if cat == "materials":
        return list_scene_materials(include_defaults=include_defaults)

    results: list[dict[str, Any]] = []

    if cat == "textures":
        tex_nodes = cmds.ls(textures=True) or []
        for n in sorted(set(tex_nodes), key=lambda x: x.lower()):
            if _should_ignore_node(n):
                continue
            cnt = _count_downstream_connections(n)
            results.append(
                {
                    "name": n,
                    "node_type": cmds.nodeType(n),
                    "color": (0.22, 0.74, 0.51),
                    "assigned_count": cnt,
                    "badge_tooltip": f"Connected to {cnt} downstream node(s)",
                    "is_default": False,
                }
            )
        return results

    if cat == "utilities":
        util_types = list(
            set(cmds.listNodeTypes("utility") or [])
            | set(cmds.listNodeTypes("rendernode/redshift/shader/utility") or [])
        )
        util_nodes = cmds.ls(type=util_types) or [] if util_types else []
        for n in sorted(set(util_nodes), key=lambda x: x.lower()):
            if _should_ignore_node(n):
                continue
            cnt = _count_downstream_connections(n)
            results.append(
                {
                    "name": n,
                    "node_type": cmds.nodeType(n),
                    "color": (0.90, 0.68, 0.26),
                    "assigned_count": cnt,
                    "badge_tooltip": f"Connected to {cnt} downstream node(s)",
                    "is_default": False,
                }
            )
        return results

    if cat == "shading_groups":
        sgs = cmds.ls(type="shadingEngine") or []
        for sg in sorted(set(sgs), key=lambda s: (s in DEFAULT_BUILT_IN_SHADING_GROUPS, s.lower())):
            is_default = sg in DEFAULT_BUILT_IN_SHADING_GROUPS
            if not include_defaults and is_default:
                continue
            members = cmds.sets(sg, q=True) or []
            shader_name = ""
            for attr in ("rsSurfaceShader", "aiSurfaceShader", "surfaceShader"):
                plug = f"{sg}.{attr}"
                if cmds.objExists(plug):
                    conns = cmds.listConnections(plug, source=True, destination=False) or []
                    if conns:
                        shader_name = conns[0]
                        break
            results.append(
                {
                    "name": sg,
                    "node_type": "shadingEngine",
                    "color": (0.65, 0.49, 0.96),
                    "assigned_count": len(members),
                    "badge_tooltip": f"Assigned to {len(members)} object/face set(s)",
                    "subtitle_extra": f"→ {shader_name}" if shader_name else "",
                    "is_default": is_default,
                }
            )
        return results

    if cat == "lights":
        light_types = cmds.listNodeTypes("light") or []
        light_nodes = cmds.ls(type=light_types) or [] if light_types else []
        for lgt in sorted(set(light_nodes), key=lambda x: x.lower()):
            if not _node_exists(lgt):
                continue
            parents = cmds.listRelatives(lgt, parent=True) or []
            transform_name = parents[0] if parents else ""
            results.append(
                {
                    "name": lgt,
                    "node_type": cmds.nodeType(lgt),
                    "color": _extract_light_color(lgt),
                    "assigned_count": 0,
                    "transform_name": transform_name,
                    "subtitle_extra": transform_name if transform_name and transform_name != lgt else "",
                    "is_default": False,
                }
            )
        return results

    return results


def get_browser_category_for_node(node_name: str) -> str | None:
    """Classify a Maya node into its MaterialPanel tab ('materials', 'textures', 'utilities', 'shading_groups', 'lights')."""
    import maya.cmds as cmds

    if not _node_exists(node_name):
        return None
    try:
        ntype = cmds.nodeType(node_name)
    except Exception:
        return None
    if ntype == "shadingEngine":
        return "shading_groups"
    if _is_light_node(node_name):
        return "lights"
    try:
        if node_name in (cmds.ls(node_name, materials=True) or []):
            return "materials"
    except Exception:
        pass
    try:
        if node_name in (cmds.ls(node_name, textures=True) or []):
            return "textures"
    except Exception:
        pass
    try:
        util_types = set(cmds.listNodeTypes("utility") or []) | set(
            cmds.listNodeTypes("rendernode/redshift/shader/utility") or []
        )
        if ntype in util_types:
            return "utilities"
    except Exception:
        pass
    return None


def resolve_material_for_node(node_name: str) -> str | None:
    """Return node_name if it is a material, or its connected surface shader if it is a shadingEngine."""
    import maya.cmds as cmds

    if not _node_exists(node_name):
        return None
    try:
        ntype = cmds.nodeType(node_name)
    except Exception:
        return None
    if ntype == "shadingEngine":
        for attr in ("rsSurfaceShader", "aiSurfaceShader", "surfaceShader"):
            plug = f"{node_name}.{attr}"
            if cmds.objExists(plug):
                conns = cmds.listConnections(plug, source=True, destination=False) or []
                if conns:
                    return conns[0]
        return None
    try:
        if node_name in (cmds.ls(node_name, materials=True) or []):
            return node_name
    except Exception:
        pass
    return None


def get_materials_from_selection() -> list[str]:
    """Return shading nodes / materials attached to currently selected Maya objects or nodes."""
    import maya.cmds as cmds

    sel = cmds.ls(selection=True, long=False) or []
    if not sel:
        return []

    materials: list[str] = []
    seen: set[str] = set()

    shader_types = set(cmds.listNodeTypes("shader") or [])
    tex_types = set(cmds.listNodeTypes("texture") or [])
    util_types = set(cmds.listNodeTypes("utility") or []) | set(
        cmds.listNodeTypes("rendernode/redshift/shader/utility") or []
    )
    light_types = set(cmds.listNodeTypes("light") or [])
    shading_types = shader_types | tex_types | util_types | light_types | {"shadingEngine"}

    for item in sel:
        ntype = cmds.nodeType(item)
        if ntype in shading_types:
            if item not in seen:
                materials.append(item)
                seen.add(item)
            continue

        shapes = cmds.listRelatives(item, shapes=True, fullPath=True) or []
        if not shapes and _is_dag_node(item):
            shapes = [item]

        for shp in shapes:
            if _is_light_node(shp):
                short_list = cmds.ls(shp, long=False) or [shp.rsplit("|", 1)[-1]]
                short_name = short_list[0]
                if short_name not in seen:
                    materials.append(short_name)
                    seen.add(short_name)
                continue
            sgs = cmds.listConnections(shp, type="shadingEngine") or []
            for sg in sgs:
                for attr in ("rsSurfaceShader", "aiSurfaceShader", "surfaceShader"):
                    plug = f"{sg}.{attr}"
                    if cmds.objExists(plug):
                        conns = cmds.listConnections(plug, source=True, destination=False) or []
                        for c in conns:
                            if c not in seen:
                                materials.append(c)
                                seen.add(c)
    return materials


def _normalize_plug(node: str, plug_str: str) -> str:
    """Return the parent top-level attribute name when a child plug like outColorR is connected."""
    attr = plug_str.split(".", 1)[1] if "." in plug_str else plug_str
    return attr


def _top_attr_name(node: str, attr: str) -> str:
    import maya.cmds as cmds

    if "[" in attr:
        attr = attr.split("[", 1)[0]
    try:
        parent = cmds.attributeQuery(attr, node=node, listParent=True)
        if parent:
            return parent[0]
    except Exception:
        pass
    return attr


def get_edges_between_nodes(node_names: set[str]) -> list[tuple[str, str, str, str]]:
    """Return Maya shading connections among node_names, collapsing redundant place2dTexture links."""
    import maya.cmds as cmds

    node_set = {n for n in node_names if _node_exists(n)}
    edges: list[tuple[str, str, str, str]] = []
    edge_seen: set[tuple[str, str, str, str]] = set()
    p2d_pairs_with_uv: set[tuple[str, str]] = set()
    p2d_pairs_any: set[tuple[str, str]] = set()

    for dst in sorted(node_set):
        pairs = cmds.listConnections(dst, source=True, destination=False, plugs=True, connections=True) or []
        for i in range(0, len(pairs), 2):
            dst_plug = pairs[i]
            src_plug = pairs[i + 1]
            src_node = src_plug.split(".", 1)[0]
            if src_node not in node_set:
                continue
            src_attr_raw = src_plug.split(".", 1)[1]
            dst_attr_raw = dst_plug.split(".", 1)[1]

            if cmds.nodeType(src_node) == "place2dTexture":
                p2d_pairs_any.add((src_node, dst))
                src_top = _top_attr_name(src_node, src_attr_raw)
                dst_top = _top_attr_name(dst, dst_attr_raw)
                if src_top in PLACE2D_REDUNDANT_ATTRS or dst_top in PLACE2D_REDUNDANT_ATTRS:
                    continue
                if src_top == "outUV":
                    p2d_pairs_with_uv.add((src_node, dst))

            key = (src_node, src_attr_raw, dst, dst_attr_raw)
            if key not in edge_seen:
                edge_seen.add(key)
                edges.append(key)

    # Ensure every visible place2dTexture -> dst pair has at least 1 clean representative wire
    for src_node, dst in p2d_pairs_any - p2d_pairs_with_uv:
        rep_key = (src_node, "outUV", dst, "uvCoord")
        if rep_key not in edge_seen and cmds.objExists(f"{src_node}.outUV") and cmds.objExists(f"{dst}.uvCoord"):
            edge_seen.add(rep_key)
            edges.append(rep_key)

    return edges


def get_network_for_nodes(
    seed_nodes: list[str],
    max_depth: int = 12,
    hide_place2d: bool = False,
    include_upstream: bool = True,
    include_downstream: bool = True,
    full_downstream: bool = False,
) -> dict[str, Any]:
    """Traverse upstream and/or downstream shading graph cleanly.

    When hide_place2d is True, place2dTexture nodes are omitted unless explicitly seeded.
    When full_downstream is True and include_downstream is True, run separate directional
    BFS passes from seed_nodes so intermediate downstream nodes (e.g. RedshiftSprite,
    RedshiftMaterialBlender, shadingEngine) are included without leaking through shared
    upstream place2dTexture nodes.
    """
    import maya.cmds as cmds

    seed_set = {s for s in seed_nodes if _node_exists(s)}
    valid_seeds: list[str] = []
    seen_seeds: set[str] = set()
    for seed in seed_nodes:
        if _node_exists(seed) and not _should_ignore_node(seed) and seed not in seen_seeds:
            seen_seeds.add(seed)
            valid_seeds.append(seed)

    if full_downstream and include_downstream:
        nodes: list[str] = []
        visited_all: set[str] = set()

        def _directional_bfs(go_upstream: bool) -> None:
            visited: set[str] = set(valid_seeds)
            queue: list[tuple[str, int]] = [(s, 0) for s in valid_seeds]
            while queue:
                curr, depth = queue.pop(0)
                if curr not in visited_all:
                    visited_all.add(curr)
                    nodes.append(curr)
                if depth >= max_depth:
                    continue
                if go_upstream:
                    neighbors = cmds.listConnections(curr, source=True, destination=False, plugs=False) or []
                else:
                    neighbors = cmds.listConnections(curr, source=False, destination=True, plugs=False) or []
                for nb in neighbors:
                    if nb in visited or _should_ignore_node(nb):
                        continue
                    if hide_place2d and cmds.nodeType(nb) == "place2dTexture" and nb not in seed_set:
                        continue
                    visited.add(nb)
                    queue.append((nb, depth + 1))

        if include_upstream:
            _directional_bfs(go_upstream=True)
        _directional_bfs(go_upstream=False)
    else:
        nodes = []
        visited = set(valid_seeds)
        queue = [(s, 0) for s in valid_seeds]

        while queue:
            curr, depth = queue.pop(0)
            nodes.append(curr)
            if depth >= max_depth:
                continue

            if include_upstream:
                upstream = cmds.listConnections(curr, source=True, destination=False, plugs=False) or []
                for up in upstream:
                    if up in visited or _should_ignore_node(up):
                        continue
                    if hide_place2d and cmds.nodeType(up) == "place2dTexture" and up not in seed_set:
                        continue
                    visited.add(up)
                    queue.append((up, depth + 1))

            if include_downstream:
                if include_upstream:
                    if depth == 0:
                        downstream = cmds.listConnections(curr, source=False, destination=True, type="shadingEngine") or []
                    else:
                        downstream = []
                else:
                    downstream = cmds.listConnections(curr, source=False, destination=True, plugs=False) or []

                for dn in downstream:
                    if dn in visited or _should_ignore_node(dn):
                        continue
                    if hide_place2d and cmds.nodeType(dn) == "place2dTexture" and dn not in seed_set:
                        continue
                    visited.add(dn)
                    queue.append((dn, depth + 1))

    edges = get_edges_between_nodes(set(nodes))

    node_infos = []
    for n in nodes:
        node_infos.append(
            {
                "name": n,
                "node_type": cmds.nodeType(n),
            }
        )

    return {"nodes": node_infos, "edges": edges}


def get_linked_place2d(node_name: str) -> str | None:
    """Return the first upstream place2dTexture node connected to node_name, if any."""
    import maya.cmds as cmds

    if not _node_exists(node_name):
        return None
    conns = cmds.listConnections(node_name, source=True, destination=False, type="place2dTexture") or []
    return conns[0] if conns else None


def get_file_summary(node_name: str) -> dict[str, Any]:
    """Return compact metadata (filename, colorSpace, missing flag, linked UV repeat) for file/aiImage nodes."""
    import os
    import maya.cmds as cmds

    info: dict[str, Any] = {
        "path": "",
        "filename": "",
        "color_space": "",
        "uv_repeat": None,
        "place2d_node": None,
        "missing": False,
    }
    if not _node_exists(node_name):
        return info

    raw_path = ""
    for attr in ("fileTextureName", "filename"):
        plug = f"{node_name}.{attr}"
        if cmds.objExists(plug):
            try:
                val = cmds.getAttr(plug) or ""
                if val:
                    raw_path = str(val)
                    break
            except Exception:
                pass

    if raw_path:
        info["path"] = raw_path
        info["filename"] = os.path.basename(raw_path)
        info["missing"] = not os.path.isfile(raw_path)

    for cs_attr in ("colorSpace", "color_space"):
        plug = f"{node_name}.{cs_attr}"
        if cmds.objExists(plug):
            try:
                cs = cmds.getAttr(plug) or ""
                if cs:
                    info["color_space"] = str(cs)
                    break
            except Exception:
                pass

    p2d = get_linked_place2d(node_name)
    if p2d:
        info["place2d_node"] = p2d
        try:
            rep = cmds.getAttr(f"{p2d}.repeatUV")
            if isinstance(rep, list) and rep and isinstance(rep[0], (tuple, list)):
                rep = rep[0]
            if isinstance(rep, (tuple, list)) and len(rep) >= 2:
                info["uv_repeat"] = (float(rep[0]), float(rep[1]))
        except Exception:
            pass
    return info


def set_texture_path(node_name: str, new_path: str) -> bool:
    """Update texture path on a file or aiImage node inside an undo chunk."""
    import maya.cmds as cmds

    if not _node_exists(node_name) or not new_path:
        return False
    norm_path = new_path.replace("\\", "/")
    for attr in ("fileTextureName", "filename"):
        plug = f"{node_name}.{attr}"
        if cmds.objExists(plug):
            try:
                with undo_chunk(f"Relink {node_name}"):
                    cmds.setAttr(plug, norm_path, type="string")
                return True
            except Exception:
                return False
    return False


def get_color_spaces() -> list[str]:
    """Return available Maya color management input color space names."""
    import maya.cmds as cmds

    try:
        spaces = cmds.colorManagementPrefs(q=True, inputSpaceNames=True) or []
        if spaces:
            return list(spaces)
    except Exception:
        pass
    return ["sRGB", "Raw", "ACEScg"]


def reload_file_texture(node_name: str) -> bool:
    """Force Maya to re-read the texture file from disk on a file/RedshiftNormalMap node."""
    import maya.cmds as cmds

    if not _node_exists(node_name):
        return False
    for attr in ("fileTextureName", "tex0"):
        plug = f"{node_name}.{attr}"
        if cmds.objExists(plug):
            try:
                cur = cmds.getAttr(plug) or ""
                if cur:
                    cmds.setAttr(plug, cur, type="string")
                cmds.dgdirty(node_name)
                return True
            except Exception:
                pass
    return False


def _connect_place2d_to_file(p2d: str, fnode: str) -> None:
    import maya.cmds as cmds

    uv_pairs = [
        ("coverage", "coverage"),
        ("translateFrame", "translateFrame"),
        ("rotateFrame", "rotateFrame"),
        ("mirrorU", "mirrorU"),
        ("mirrorV", "mirrorV"),
        ("stagger", "stagger"),
        ("wrapU", "wrapU"),
        ("wrapV", "wrapV"),
        ("repeatUV", "repeatUV"),
        ("offset", "offset"),
        ("rotateUV", "rotateUV"),
        ("noiseUV", "noiseUV"),
        ("vertexUvOne", "vertexUvOne"),
        ("vertexUvTwo", "vertexUvTwo"),
        ("vertexUvThree", "vertexUvThree"),
        ("vertexCameraOne", "vertexCameraOne"),
        ("outUV", "uvCoord"),
        ("outUvFilterSize", "uvFilterSize"),
    ]
    for sa, da in uv_pairs:
        if cmds.objExists(f"{p2d}.{sa}") and cmds.objExists(f"{fnode}.{da}"):
            try:
                cmds.connectAttr(f"{p2d}.{sa}", f"{fnode}.{da}", force=True)
            except Exception:
                pass


def attach_place2d_to_texture(tex_node: str) -> str:
    """Create a place2dTexture node and wire standard UV attributes into tex_node."""
    with undo_chunk("Attach Place2dTexture"):
        p2d, _ = create_shading_node("place2dTexture", name=f"{tex_node}_p2d")
        _connect_place2d_to_file(p2d, tex_node)
        return p2d


def create_file_texture_node(path: str = "", auto_colorspace: bool = True) -> tuple[str, str]:
    """Create place2dTexture + file named after path stem, auto-detecting Raw vs sRGB colorSpace."""
    import maya.cmds as cmds

    stem = ""
    if path:
        raw_stem = os.path.splitext(os.path.basename(path))[0]
        stem = re.sub(r"[^0-9A-Za-z_]+", "_", raw_stem).strip("_")
        if stem and stem[0].isdigit():
            stem = "tex_" + stem

    with undo_chunk("Create File Texture"):
        p2d, _ = create_shading_node("place2dTexture", name=f"{stem}_p2d" if stem else None)
        fnode, _ = create_shading_node("file", name=f"{stem}_file" if stem else None)
        _connect_place2d_to_file(p2d, fnode)

        if path:
            try:
                cmds.setAttr(f"{fnode}.fileTextureName", str(path), type="string")
            except Exception:
                pass
            if auto_colorspace and cmds.objExists(f"{fnode}.colorSpace"):
                low_name = os.path.basename(path).lower()
                if any(kw in low_name for kw in RAW_FILENAME_KEYWORDS):
                    spaces = get_color_spaces()
                    if "Raw" in spaces:
                        try:
                            cmds.setAttr(f"{fnode}.colorSpace", "Raw", type="string")
                        except Exception:
                            pass
        return fnode, p2d


def quick_map_texture_to_plug(
    dst_node: str,
    dst_attr: str,
    texture_path: str = "",
    as_bump: bool = False,
) -> list[str]:
    """Create place2dTexture + file (and optional bump node) and wire into dst_node.dst_attr."""
    import maya.cmds as cmds

    if not _node_exists(dst_node):
        return []

    created: list[str] = []
    with undo_chunk(f"Map Texture to {dst_node}.{dst_attr}"):
        fnode, p2d = create_file_texture_node(texture_path, auto_colorspace=True)
        created.extend([p2d, fnode])

        if as_bump:
            dst_type = cmds.nodeType(dst_node)
            if "Redshift" in dst_type:
                bump, _ = create_shading_node("RedshiftBumpMap")
                created.append(bump)
                connect_plugs(fnode, "outColor", bump, "input")
                connect_plugs(bump, "out", dst_node, dst_attr)
            elif dst_type.startswith("ai") and cmds.objExists(f"{dst_node}.{dst_attr}"):
                try:
                    bump, _ = create_shading_node("aiBump2d")
                    created.append(bump)
                    connect_plugs(fnode, "outColor", bump, "bumpMap")
                    connect_plugs(bump, "outValue", dst_node, dst_attr)
                except Exception:
                    connect_plugs(fnode, "outColor", dst_node, dst_attr)
            elif "vray" in dst_type.lower():
                try:
                    bump, _ = create_shading_node("VRayBumpMtl")
                    created.append(bump)
                    connect_plugs(fnode, "outColor", bump, "bump_map")
                    connect_plugs(bump, "outColor", dst_node, dst_attr)
                except Exception:
                    bump, _ = create_shading_node("bump2d")
                    created.append(bump)
                    connect_plugs(fnode, "outColor", bump, "bumpValue")
                    connect_plugs(bump, "outNormal", dst_node, dst_attr)
            else:
                bump, _ = create_shading_node("bump2d")
                created.append(bump)
                connect_plugs(fnode, "outColor", bump, "bumpValue")
                connect_plugs(bump, "outNormal", dst_node, dst_attr)
        else:
            connect_plugs(fnode, "outColor", dst_node, dst_attr)

    return created


def create_shading_node(
    node_type: str,
    name: str | None = None,
    create_sg: bool = False,
) -> tuple[str, str | None]:
    """Create a Maya shading/texture/utility node cleanly inside an undo chunk."""
    import maya.cmds as cmds

    with undo_chunk(f"Create {node_type}"):
        shader_types = set(cmds.listNodeTypes("shader") or [])
        tex_types = set(cmds.listNodeTypes("texture") or [])
        util_types = set(cmds.listNodeTypes("utility") or [])

        kwargs: dict[str, Any] = {}
        if name:
            kwargs["name"] = name

        if node_type == "shadingEngine":
            node = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=name or "shadingEngine1")
            return node, None
        elif node_type in shader_types:
            node = cmds.shadingNode(node_type, asShader=True, **kwargs)
        elif node_type in tex_types:
            node = cmds.shadingNode(node_type, asTexture=True, **kwargs)
        elif node_type in util_types:
            node = cmds.shadingNode(node_type, asUtility=True, **kwargs)
        else:
            node = cmds.createNode(node_type, **kwargs)

        if node_type == "ramp":
            indices = cmds.getAttr(f"{node}.colorEntryList", multiIndices=True) or []
            if not indices:
                cmds.setAttr(f"{node}.colorEntryList[0].position", 0.0)
                cmds.setAttr(f"{node}.colorEntryList[0].color", 0.0, 0.0, 0.0, type="double3")
                cmds.setAttr(f"{node}.colorEntryList[1].position", 1.0)
                cmds.setAttr(f"{node}.colorEntryList[1].color", 1.0, 1.0, 1.0, type="double3")

        sg = None
        if create_sg and node_type in shader_types:
            sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=f"{node}SG")
            if cmds.objExists(f"{node}.outColor"):
                cmds.connectAttr(f"{node}.outColor", f"{sg}.surfaceShader", force=True)
        return node, sg


def get_active_renderer() -> str:
    """Return Maya's current renderer identifier (e.g. 'redshift', 'arnold', 'vray', 'mayaHardware2')."""
    import maya.cmds as cmds

    try:
        r = cmds.getAttr("defaultRenderGlobals.currentRenderer") or ""
        return str(r)
    except Exception:
        return ""


def get_available_material_presets() -> list[tuple[str, str]]:
    """Return installed primary shaders as (node_type, display_label), active renderer first."""
    import maya.cmds as cmds

    installed = set(cmds.listNodeTypes("shader") or [])
    candidates = [
        ("RedshiftStandardMaterial", "Redshift Standard"),
        ("RedshiftOpenPBRMaterial", "Redshift OpenPBR"),
        ("aiStandardSurface", "Arnold Standard Surface"),
        ("VRayMtl", "V-Ray Mtl"),
        ("openPBRSurface", "Maya OpenPBR Surface"),
        ("standardSurface", "Maya Standard Surface"),
        ("lambert", "Lambert"),
        ("blinn", "Blinn"),
    ]
    available = [(nt, lbl) for nt, lbl in candidates if nt in installed]
    active = get_active_renderer().lower()

    def priority(item: tuple[str, str]) -> tuple[int, int]:
        nt = item[0].lower()
        is_active = (
            ("redshift" in active and "redshift" in nt)
            or ("arnold" in active and nt.startswith("ai"))
            or ("vray" in active and "vray" in nt)
        )
        return (0 if is_active else 1, candidates.index(item))

    available.sort(key=priority)
    return available


def get_default_material_type() -> tuple[str, str]:
    """Return (node_type, label) for the active renderer's primary shader."""
    presets = get_available_material_presets()
    if presets:
        return presets[0]
    return ("lambert", "Lambert")


def blend_materials(mat_names: list[str]) -> tuple[str | None, str | None]:
    """Create a renderer-appropriate material blender and wire mat_names into its layer slots."""
    import maya.cmds as cmds

    valid = [m for m in dict.fromkeys(mat_names) if _node_exists(m)]
    if len(valid) < 2:
        return None, None

    first_type = cmds.nodeType(valid[0]).lower()
    active = get_active_renderer().lower()
    installed_shaders = set(cmds.listNodeTypes("shader") or [])

    use_rs = ("redshift" in first_type or "redshift" in active) and "RedshiftMaterialBlender" in installed_shaders
    use_ai = ("ai" in first_type[:2] or "arnold" in active) and "aiMixShader" in installed_shaders
    use_vray = ("vray" in first_type or "vray" in active) and "VRayBlendMtl" in installed_shaders

    with undo_chunk("Blend Selected Materials"):
        if use_rs:
            blender, sg = create_shading_node("RedshiftMaterialBlender", create_sg=True)
            slots = ["baseColor"] + [f"layerColor{i}" for i in range(1, 7)]
            for mat, slot in zip(valid, slots):
                if cmds.objExists(f"{mat}.outColor") and cmds.objExists(f"{blender}.{slot}"):
                    connect_plugs(mat, "outColor", blender, slot)
            return blender, sg
        if use_ai:
            blender, sg = create_shading_node("aiMixShader", create_sg=True)
            slots = ["shader1", "shader2"]
            for mat, slot in zip(valid, slots):
                if cmds.objExists(f"{mat}.outColor") and cmds.objExists(f"{blender}.{slot}"):
                    connect_plugs(mat, "outColor", blender, slot)
            return blender, sg
        if use_vray:
            blender, sg = create_shading_node("VRayBlendMtl", create_sg=True)
            slots = ["base_material"] + [f"coat_material_{i}" for i in range(9)]
            for mat, slot in zip(valid, slots):
                if cmds.objExists(f"{mat}.outColor") and cmds.objExists(f"{blender}.{slot}"):
                    connect_plugs(mat, "outColor", blender, slot)
            return blender, sg

        blender, _ = create_shading_node("blendColors", create_sg=False)
        for mat, slot in zip(valid[:2], ("color1", "color2")):
            if cmds.objExists(f"{mat}.outColor") and cmds.objExists(f"{blender}.{slot}"):
                connect_plugs(mat, "outColor", blender, slot)
        return blender, None


def create_material_and_assign(
    node_type: str | None = None,
    name: str | None = None,
    assign_to_selection: bool = True,
) -> tuple[str, str]:
    """Create a material + shadingEngine (defaulting to the active renderer) and assign to selection."""
    import maya.cmds as cmds

    if not node_type:
        presets = get_available_material_presets()
        node_type = presets[0][0] if presets else "lambert"

    with undo_chunk(f"Create {node_type}"):
        sel = cmds.ls(selection=True, objectsOnly=True) or []
        dag_sel = [s for s in sel if _is_dag_node(s)]
        mat, sg = create_shading_node(node_type, name=name, create_sg=True)
        if assign_to_selection and dag_sel and sg:
            try:
                cmds.sets(dag_sel, edit=True, forceElement=sg)
            except Exception:
                pass
        return mat, sg or ""


def create_redshift_material(name: str | None = None, assign_to_selection: bool = True) -> tuple[str, str]:
    """Create a RedshiftStandardMaterial + shadingEngine and assign to selection if requested."""
    return create_material_and_assign("RedshiftStandardMaterial", name=name, assign_to_selection=assign_to_selection)


def _resolve_child_plugs(node: str, attr: str) -> list[str]:
    import maya.cmds as cmds

    try:
        children = cmds.attributeQuery(attr, node=node, listChildren=True)
        return children or []
    except Exception:
        return []


_SCALAR_NUMERIC_ATTR_TYPES = frozenset({
    "float",
    "double",
    "doubleLinear",
    "doubleAngle",
    "time",
    "long",
    "short",
    "byte",
    "char",
    "bool",
    "enum",
})

_DIRECT_SHADER_DST_ATTRS = frozenset({
    "surfaceShader",
    "rsSurfaceShader",
    "aiSurfaceShader",
    "volumeShader",
    "rsVolumeShader",
    "aiVolumeShader",
    "displacementShader",
    "rsDisplacementShader",
})

_PREFERRED_OUTPUT_BY_TYPE: dict[str, str] = {
    "RedshiftBumpMap": "out",
    "RedshiftRoundCorners": "out",
    "RedshiftCurvature": "out",
    "RedshiftNormalMap": "outDisplacementVector",
    "bump2d": "outNormal",
    "remapValue": "outValue",
    "aiBump2d": "outValue",
    "aiNormalMap": "outValue",
    "multiplyDivide": "output",
    "place2dTexture": "outUV",
    "samplerInfo": "facingRatio",
}


def get_best_output_attr(node_name: str) -> str:
    """Return the primary connectable output attribute for MMB drag-and-drop."""
    import maya.cmds as cmds

    if not _node_exists(node_name):
        return ""
    try:
        ntype = cmds.nodeType(node_name)
    except Exception:
        ntype = ""
    preferred = _PREFERRED_OUTPUT_BY_TYPE.get(ntype)
    if preferred and cmds.objExists(f"{node_name}.{preferred}"):
        return preferred

    for attr in ("outColor", "outValue", "outNormal", "outDisplacementVector", "out", "output", "outUV", "outAlpha"):
        if cmds.objExists(f"{node_name}.{attr}"):
            return attr

    try:
        import maya.api.OpenMaya as om

        nc = om.MNodeClass(ntype)
        attr_count = nc.attributeCount() if callable(nc.attributeCount) else nc.attributeCount
        for i in range(attr_count):
            m = nc.attribute(i)
            fn = om.MFnAttribute(m)
            if fn.parent.isNull() and fn.connectable and fn.readable and not fn.writable:
                if fn.name not in {"message", "outApiType", "outApiClassification", "shaderNodeTemplate"}:
                    return fn.name
    except Exception:
        pass
    return ""


def connect_plugs(src_node: str, src_attr: str, dst_node: str, dst_attr: str) -> tuple[bool, str]:
    """Connect two plugs, automatically adapting color<->scalar channels when needed."""
    import maya.cmds as cmds

    src_plug = f"{src_node}.{src_attr}"
    dst_plug = f"{dst_node}.{dst_attr}"

    if not cmds.objExists(src_plug) or not cmds.objExists(dst_plug):
        return False, f"Plug not found: {src_plug} -> {dst_plug}"

    with undo_chunk("Connect Nodes"):
        try:
            cmds.connectAttr(src_plug, dst_plug, force=True)
            return True, f"Connected {src_plug} -> {dst_plug}"
        except Exception as direct_err:
            src_children = _resolve_child_plugs(src_node, src_attr)
            dst_children = _resolve_child_plugs(dst_node, dst_attr)
            try:
                dst_type = cmds.getAttr(dst_plug, type=True) or ""
            except Exception:
                dst_type = ""

            # Case 1: 3-channel color/vector -> scalar numeric input (auto-pick R / first channel)
            if (
                len(src_children) >= 3
                and not dst_children
                and dst_attr not in _DIRECT_SHADER_DST_ATTRS
                and dst_type in _SCALAR_NUMERIC_ATTR_TYPES
            ):
                ch = src_children[0]
                try:
                    cmds.connectAttr(f"{src_node}.{ch}", dst_plug, force=True)
                    return True, f"Auto-connected {src_node}.{ch} -> {dst_plug}"
                except Exception:
                    pass

            # Case 2: scalar output -> 3-channel color input (fan out to R, G, B)
            if not src_children and len(dst_children) == 3:
                try:
                    for ch in dst_children:
                        cmds.connectAttr(src_plug, f"{dst_node}.{ch}", force=True)
                    return True, f"Auto-connected {src_plug} -> {dst_plug} (RGB)"
                except Exception:
                    pass

            return False, str(direct_err)


def disconnect_plug(src_node: str, src_attr: str, dst_node: str, dst_attr: str) -> bool:
    import maya.cmds as cmds

    src_plug = f"{src_node}.{src_attr}"
    dst_plug = f"{dst_node}.{dst_attr}"
    with undo_chunk("Disconnect Plug"):
        if cmds.isConnected(src_plug, dst_plug):
            cmds.disconnectAttr(src_plug, dst_plug)
            return True
        # Handle channel-level connections
        existing = cmds.listConnections(dst_plug, source=True, destination=False, plugs=True, connections=True) or []
        removed = False
        for i in range(0, len(existing), 2):
            d_p = existing[i]
            s_p = existing[i + 1]
            if s_p.startswith(f"{src_node}."):
                cmds.disconnectAttr(s_p, d_p)
                removed = True
        return removed


def disconnect_input(dst_node: str, dst_attr: str) -> bool:
    import maya.cmds as cmds

    dst_plug = f"{dst_node}.{dst_attr}"
    if not cmds.objExists(dst_plug):
        return False
    conns = cmds.listConnections(dst_plug, source=True, destination=False, plugs=True, connections=True) or []
    if not conns:
        return False
    with undo_chunk("Disconnect Input"):
        for i in range(0, len(conns), 2):
            try:
                cmds.disconnectAttr(conns[i + 1], conns[i])
            except Exception:
                pass
    return True


def delete_nodes(node_names: list[str]) -> int:
    import maya.cmds as cmds

    valid = [n for n in node_names if _node_exists(n) and n not in DEFAULT_BUILT_IN_MATERIALS]
    if not valid:
        return 0
    with undo_chunk("Delete Shading Nodes"):
        cmds.delete(valid)
    return len(valid)


def rename_node(old_name: str, new_name: str) -> str:
    import maya.cmds as cmds

    if not _node_exists(old_name) or not new_name.strip():
        return old_name
    with undo_chunk("Rename Node"):
        return cmds.rename(old_name, new_name.strip())


def duplicate_material(mat_name: str) -> str | None:
    import maya.cmds as cmds

    if not _node_exists(mat_name):
        return None
    with undo_chunk("Duplicate Material"):
        dup = cmds.duplicate(mat_name, upstreamNodes=True) or []
        if not dup:
            return None
        new_mat = dup[0]
        sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=f"{new_mat}SG")
        if cmds.objExists(f"{new_mat}.outColor"):
            cmds.connectAttr(f"{new_mat}.outColor", f"{sg}.surfaceShader", force=True)
        return new_mat


def assign_material_to_selection(mat_name: str) -> bool:
    import maya.cmds as cmds

    if not _node_exists(mat_name):
        return False
    sel = cmds.ls(selection=True) or []
    if not sel:
        return False
    with undo_chunk("Assign Material"):
        sgs = cmds.listConnections(mat_name, type="shadingEngine", source=False, destination=True) or []
        if sgs:
            sg = sgs[0]
        else:
            sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=f"{mat_name}SG")
            if cmds.objExists(f"{mat_name}.outColor"):
                cmds.connectAttr(f"{mat_name}.outColor", f"{sg}.surfaceShader", force=True)
        cmds.sets(sel, edit=True, forceElement=sg)
    return True


def select_objects_with_material(mat_name: str) -> int:
    import maya.cmds as cmds

    if not _node_exists(mat_name):
        return 0
    sgs = cmds.listConnections(mat_name, type="shadingEngine", source=False, destination=True) or []
    objs: list[str] = []
    for sg in set(sgs):
        members = cmds.sets(sg, q=True) or []
        objs.extend(members)
    if objs:
        cmds.select(objs, replace=True)
    else:
        cmds.select(clear=True)
    return len(objs)


def assign_shading_group_to_selection(sg_name: str) -> bool:
    import maya.cmds as cmds

    if not _node_exists(sg_name):
        return False
    sel = cmds.ls(selection=True) or []
    if not sel:
        return False
    with undo_chunk("Assign Shading Group"):
        cmds.sets(sel, edit=True, forceElement=sg_name)
    return True


def select_objects_in_shading_group(sg_name: str) -> int:
    import maya.cmds as cmds

    if not _node_exists(sg_name):
        return 0
    members = cmds.sets(sg_name, q=True) or []
    if members:
        cmds.select(members, replace=True)
    else:
        cmds.select(clear=True)
    return len(members)


def select_node_in_maya(node_name: str) -> bool:
    import maya.cmds as cmds

    if not _node_exists(node_name):
        return False
    target = node_name
    if _is_light_node(node_name):
        parents = cmds.listRelatives(node_name, parent=True) or []
        if parents:
            target = parents[0]
    try:
        cmds.select(target, replace=True)
        return True
    except Exception:
        return False


def delete_light_node(shape_name: str) -> int:
    import maya.cmds as cmds

    if not _node_exists(shape_name):
        return 0
    target = shape_name
    parents = cmds.listRelatives(shape_name, parent=True) or []
    if parents:
        parent = parents[0]
        children = cmds.listRelatives(parent, children=True) or []
        if len(children) <= 1:
            target = parent
    with undo_chunk("Delete Light"):
        try:
            cmds.delete(target)
            return 1
        except Exception:
            return 0


def delete_unused_materials() -> int:
    import maya.cmds as cmds
    import maya.mel as mel

    before = len(cmds.ls(materials=True) or [])
    with undo_chunk("Delete Unused Nodes"):
        try:
            mel.eval("MLdeleteUnused;")
        except Exception:
            pass
    after = len(cmds.ls(materials=True) or [])
    return max(0, before - after)


def delete_duplicate_shading_networks(selected_only: bool = False) -> int:
    import maya.mel as mel

    flag = 1 if selected_only else 0
    with undo_chunk("Delete Duplicate Shading Networks"):
        try:
            removed = mel.eval(f"removeDuplicateShadingNetworks({flag});")
            return int(removed or 0)
        except Exception:
            return 0


def open_in_maya_attribute_editor(node_name: str) -> None:
    import maya.cmds as cmds
    import maya.mel as mel

    if _node_exists(node_name):
        cmds.select(node_name, replace=True)
        try:
            mel.eval("ShowAttributeEditorOrChannelBox;")
        except Exception:
            pass


def import_shader_file(path: str) -> list[str]:
    """Import a Maya scene/shader file (.ma/.mb/.fbx/.obj) and return newly created nodes."""
    import maya.cmds as cmds

    if not path or not os.path.isfile(path):
        return []
    with undo_chunk("Import Shading Network"):
        try:
            return list(cmds.file(path, i=True, returnNewNodes=True) or [])
        except Exception:
            return []


def export_selected_network(node_names: list[str], path: str) -> bool:
    """Export the given shading nodes (and upstream dependencies) to .ma or .mb."""
    import maya.cmds as cmds

    valid = [n for n in node_names if _node_exists(n)]
    if not valid or not path:
        return False

    net = get_network_for_nodes(valid, include_upstream=True, include_downstream=False)
    all_nodes = [info["name"] for info in net.get("nodes", []) if _node_exists(info["name"])]
    targets = all_nodes or valid

    prev_sel = cmds.ls(selection=True) or []
    try:
        cmds.select(targets, replace=True, noExpand=True)
        ftype = "mayaBinary" if path.lower().endswith(".mb") else "mayaAscii"
        cmds.file(path, force=True, type=ftype, exportSelected=True)
        return True
    except Exception:
        return False
    finally:
        try:
            if prev_sel:
                cmds.select(prev_sel, replace=True, noExpand=True)
            else:
                cmds.select(clear=True)
        except Exception:
            pass


_IGNORED_INSPECTOR_ATTRS = frozenset(
    {
        "message",
        "caching",
        "frozen",
        "isHistoricallyInteresting",
        "nodeState",
        "binMembership",
        "hardwareShader",
        "materialAlphaGain",
        "version",
        "rs_uv_context",
        "rayDirection",
        "pointCamera",
        "pointObj",
        "pointWorld",
        "refPointCamera",
        "refPointObj",
        "refPointWorld",
        "triangleNormalCamera",
        "cameraNearClipPlane",
        "cameraFarClipPlane",
        "flippedNormal",
        "tangentUCamera",
        "tangentVCamera",
        "pixelCenter",
        "matrixEyeToWorld",
        "matrixWorldToEye",
        "objectId",
        "lightData",
        "lightDataArray",
        "uvCoord",
        "uvFilterSize",
        "uCoord",
        "vCoord",
        "outColor",
        "outTransparency",
        "outGlowColor",
        "outMatteOpacity",
        "outAlpha",
        "outValue",
        "outNormal",
        "outUV",
        "outUvFilterSize",
        "outColorR",
        "outColorG",
        "outColorB",
        "miDeriveFromMaya",
        "miHide",
        "miVisible",
        "miTrace",
        "miShadow",
        "miCaustic",
        "miGlobillum",
    }
)


def get_all_editable_attrs(node_name: str) -> list[tuple[str, str]]:
    """Return top-level writable, visible attributes on node_name as (attr_name, nice_name)."""
    import maya.cmds as cmds
    import maya.api.OpenMaya as om

    if not _node_exists(node_name):
        return []

    sel = om.MSelectionList()
    sel.add(node_name)
    mobj = sel.getDependNode(0)
    fn = om.MFnDependencyNode(mobj)
    out: list[tuple[str, str]] = []

    attr_count = fn.attributeCount() if callable(fn.attributeCount) else fn.attributeCount
    for i in range(attr_count):
        aobj = fn.attribute(i)
        afn = om.MFnAttribute(aobj)
        if afn.hidden or not afn.writable or afn.internal:
            continue
        parent_obj = afn.parent
        if parent_obj is not None and not parent_obj.isNull():
            continue
        name = afn.name
        if name in _IGNORED_INSPECTOR_ATTRS:
            continue
        plug = fn.findPlug(aobj, False)
        if plug.isArray:
            continue
        try:
            nice = cmds.attributeName(f"{node_name}.{name}", nice=True) or name
        except Exception:
            nice = name
        out.append((name, nice))

    return out


def get_plug_info(node: str, attr: str) -> dict[str, Any]:
    """Return data type, current value, connection source, nice name, and bounds for a Maya plug."""
    import maya.cmds as cmds

    plug = f"{node}.{attr}"
    if not cmds.objExists(plug):
        return {"exists": False}

    incoming = cmds.listConnections(plug, source=True, destination=False, plugs=True) or []
    incoming_nodes = cmds.listConnections(plug, source=True, destination=False, plugs=False) or []
    is_anim_curve = bool(incoming_nodes) and all(
        cmds.nodeType(n).startswith("animCurve") for n in incoming_nodes
    )
    is_connected = bool(incoming) and not is_anim_curve
    conn_source = incoming[0] if is_connected else ""

    is_keyed = is_anim_curve
    if not is_keyed:
        try:
            is_keyed = bool(cmds.keyframe(plug, q=True, keyframeCount=True) or 0)
        except Exception:
            is_keyed = False

    is_locked = False
    try:
        is_locked = bool(cmds.getAttr(plug, lock=True))
    except Exception:
        is_locked = False

    has_expression = False
    try:
        has_expression = any(cmds.nodeType(n) == "expression" for n in incoming_nodes)
    except Exception:
        has_expression = False

    nice_name = attr
    try:
        nice_name = cmds.attributeName(plug, nice=True) or attr
    except Exception:
        pass

    attr_type = ""
    try:
        attr_type = cmds.getAttr(plug, type=True) or ""
    except Exception:
        pass

    node_type = ""
    try:
        node_type = cmds.nodeType(node) or ""
    except Exception:
        pass

    is_color = False
    try:
        is_color = bool(cmds.attributeQuery(attr, node=node, usedAsColor=True))
    except Exception:
        pass

    is_writable = True
    if attr == "out" or attr.startswith("out"):
        try:
            is_writable = bool(cmds.attributeQuery(attr, node=node, writable=True))
        except Exception:
            is_writable = False

    # Never call cmds.getAttr() on outputs, connected inputs, shadingEngine plugs, or message plugs
    # (avoids forcing Maya DG software compute during live Redshift RenderView / IPR).
    skip_eval = (
        is_connected
        or node_type == "shadingEngine"
        or attr in _DIRECT_SHADER_DST_ATTRS
        or attr_type in ("message", "generic", "")
        or not is_writable
    )

    val: Any = None
    if not skip_eval:
        try:
            val = cmds.getAttr(plug)
            if isinstance(val, list) and len(val) == 1 and isinstance(val[0], tuple):
                val = list(val[0])
        except Exception:
            val = None

    enum_items: list[str] = []
    enum_pairs: list[tuple[str, int]] = []
    if attr_type == "enum":
        try:
            raw_enum = cmds.attributeQuery(attr, node=node, listEnum=True) or []
            if raw_enum:
                next_idx = 0
                for token in raw_enum[0].split(":"):
                    if "=" in token:
                        lbl, val_str = token.rsplit("=", 1)
                        try:
                            ival = int(val_str)
                        except ValueError:
                            ival = next_idx
                    else:
                        lbl, ival = token, next_idx
                    enum_items.append(lbl)
                    enum_pairs.append((lbl, ival))
                    next_idx = ival + 1
        except Exception:
            pass

    min_val, max_val = None, None
    soft_min, soft_max = None, None
    try:
        if cmds.attributeQuery(attr, node=node, minExists=True):
            min_val = cmds.attributeQuery(attr, node=node, minimum=True)[0]
    except Exception:
        pass
    try:
        if cmds.attributeQuery(attr, node=node, maxExists=True):
            max_val = cmds.attributeQuery(attr, node=node, maximum=True)[0]
    except Exception:
        pass
    try:
        if cmds.attributeQuery(attr, node=node, softMinExists=True):
            soft_min = cmds.attributeQuery(attr, node=node, softMin=True)[0]
    except Exception:
        pass
    try:
        if cmds.attributeQuery(attr, node=node, softMaxExists=True):
            soft_max = cmds.attributeQuery(attr, node=node, softMax=True)[0]
    except Exception:
        pass

    return {
        "exists": True,
        "node": node,
        "attr": attr,
        "nice_name": nice_name,
        "attr_type": attr_type,
        "is_color": is_color,
        "is_connected": is_connected,
        "connected_from": conn_source,
        "is_keyed": is_keyed,
        "is_locked": is_locked,
        "is_writable": is_writable,
        "has_expression": has_expression,
        "value": val,
        "enum_items": enum_items,
        "enum_pairs": enum_pairs,
        "min": min_val,
        "max": max_val,
        "soft_min": soft_min,
        "soft_max": soft_max,
    }


def set_plug_value(node: str, attr: str, value: Any) -> bool:
    import maya.cmds as cmds

    plug = f"{node}.{attr}"
    if not cmds.objExists(plug):
        return False
    try:
        attr_type = cmds.getAttr(plug, type=True)
    except Exception:
        attr_type = ""

    with undo_chunk(f"Set {plug}"):
        try:
            if attr_type == "string":
                cmds.setAttr(plug, str(value), type="string")
            elif isinstance(value, (tuple, list)) and len(value) == 3:
                vec_type = attr_type if attr_type in ("float3", "double3") else "double3"
                cmds.setAttr(plug, float(value[0]), float(value[1]), float(value[2]), type=vec_type)
            elif isinstance(value, (tuple, list)) and len(value) == 2:
                vec_type2 = attr_type if attr_type in ("float2", "double2") else "double2"
                cmds.setAttr(plug, float(value[0]), float(value[1]), type=vec_type2)
            else:
                cmds.setAttr(plug, value)
            return True
        except Exception:
            return False


def set_plug_keyframe(node: str, attr: str) -> bool:
    import maya.cmds as cmds

    plug = f"{node}.{attr}"
    if not cmds.objExists(plug):
        return False
    with undo_chunk(f"Key {plug}"):
        try:
            cmds.setKeyframe(plug)
            return True
        except Exception:
            return False


def delete_plug_keyframe(node: str, attr: str, all_keys: bool = False) -> bool:
    import maya.cmds as cmds

    plug = f"{node}.{attr}"
    if not cmds.objExists(plug):
        return False
    with undo_chunk(f"Delete Key {plug}"):
        try:
            if all_keys:
                cmds.cutKey(node, attribute=attr, clear=True)
            else:
                cur_t = cmds.currentTime(q=True)
                cmds.cutKey(node, attribute=attr, time=(cur_t, cur_t), clear=True)
            return True
        except Exception:
            return False


def set_plug_locked(node: str, attr: str, locked: bool) -> bool:
    import maya.cmds as cmds

    plug = f"{node}.{attr}"
    if not cmds.objExists(plug):
        return False
    with undo_chunk(f"{'Lock' if locked else 'Unlock'} {plug}"):
        try:
            cmds.setAttr(plug, lock=bool(locked))
            children = cmds.attributeQuery(attr, node=node, listChildren=True) or []
            for ch in children:
                cplug = f"{node}.{ch}"
                if cmds.objExists(cplug):
                    cmds.setAttr(cplug, lock=bool(locked))
            return True
        except Exception:
            return False


def reset_plug_to_default(node: str, attr: str) -> bool:
    import maya.cmds as cmds

    plug = f"{node}.{attr}"
    if not cmds.objExists(plug):
        return False
    try:
        attr_type = cmds.getAttr(plug, type=True) or ""
    except Exception:
        attr_type = ""

    if attr_type == "string":
        return set_plug_value(node, attr, "")

    try:
        defaults = cmds.attributeQuery(attr, node=node, listDefault=True)
    except Exception:
        defaults = None
    if not defaults:
        children = cmds.attributeQuery(attr, node=node, listChildren=True) or []
        if children:
            child_vals: list[Any] = []
            for ch in children:
                try:
                    cd = cmds.attributeQuery(ch, node=node, listDefault=True)
                    child_vals.append(cd[0] if cd else 0.0)
                except Exception:
                    child_vals.append(0.0)
            if len(child_vals) in (2, 3):
                return set_plug_value(node, attr, child_vals)
        return False

    if len(defaults) == 1:
        val: Any = defaults[0]
        if attr_type == "bool":
            val = bool(val)
        elif attr_type in ("enum", "long", "short", "byte"):
            val = int(val)
        return set_plug_value(node, attr, val)
    return set_plug_value(node, attr, list(defaults))


def open_expression_editor(node: str, attr: str) -> bool:
    import maya.cmds as cmds
    import maya.mel as mel

    if not cmds.objExists(f"{node}.{attr}"):
        return False
    try:
        safe_node = node.replace("\\", "\\\\").replace('"', '\\"')
        safe_attr = attr.replace("\\", "\\\\").replace('"', '\\"')
        mel.eval('if (!`exists "expressionEditor"`) source "expressionEditor.mel";')
        mel.eval(f'expressionEditor creation "{safe_node}" "{safe_attr}";')
        return True
    except Exception:
        return False


def get_user_preset_dir(node_type: str) -> str:
    import maya.cmds as cmds

    base = cmds.internalVar(userPresetsDir=True)
    return os.path.normpath(os.path.join(base, "attrPresets", node_type))


def list_node_presets(node_type: str) -> dict[str, list[dict[str, str]]]:
    """Return {'user': [...], 'factory': [...]} preset entries for node_type."""
    if not node_type:
        return {"user": [], "factory": []}

    user_dir = get_user_preset_dir(node_type)
    factory_dirs: list[str] = []
    maya_loc = os.environ.get("MAYA_LOCATION", "")
    if maya_loc:
        factory_dirs.append(os.path.join(maya_loc, "presets", "attrPresets", node_type))
    for p in os.environ.get("MAYA_PRESET_PATH", "").split(os.pathsep):
        p = p.strip()
        if p:
            factory_dirs.append(os.path.join(p, "attrPresets", node_type))

    seen: set[str] = set()

    def _collect(dirs: list[str]) -> list[dict[str, str]]:
        items: list[dict[str, str]] = []
        for d in dirs:
            if not d or not os.path.isdir(d):
                continue
            try:
                names = os.listdir(d)
            except OSError:
                continue
            for fn in names:
                if not fn.lower().endswith(".mel"):
                    continue
                full = os.path.join(d, fn)
                if not os.path.isfile(full):
                    continue
                norm_key = os.path.normcase(os.path.abspath(full))
                if norm_key in seen:
                    continue
                seen.add(norm_key)
                items.append(
                    {
                        "name": os.path.splitext(fn)[0],
                        "path": full.replace("\\", "/"),
                    }
                )
        items.sort(key=lambda e: e["name"].lower())
        return items

    return {
        "user": _collect([user_dir]),
        "factory": _collect(factory_dirs),
    }


def apply_node_preset(node: str, preset_path: str, blend: float = 1.0) -> bool:
    import maya.cmds as cmds
    import maya.mel as mel

    if not _node_exists(node) or not preset_path or not os.path.isfile(preset_path):
        return False
    safe_node = node.replace("\\", "\\\\").replace('"', '\\"')
    safe_path = preset_path.replace("\\", "/").replace('"', '\\"')
    with undo_chunk(f"Apply Preset {os.path.basename(preset_path)}"):
        try:
            mel.eval('if (!`exists "applyAttrPreset"`) source "applyAttrPreset.mel";')
            mel.eval(f'applyAttrPreset "{safe_node}" "{safe_path}" {float(blend)};')
            return True
        except Exception:
            return False


def save_node_preset(node: str, preset_name: str, overwrite: bool = True) -> str:
    import maya.cmds as cmds
    import maya.mel as mel

    if not _node_exists(node):
        return ""
    clean = os.path.splitext((preset_name or "").strip())[0]
    clean = re.sub(r'[<>:"/\\|?*]+', "_", clean).strip()
    if not clean:
        return ""

    ntype = cmds.nodeType(node)
    user_dir = get_user_preset_dir(ntype)
    os.makedirs(user_dir, exist_ok=True)
    target = os.path.join(user_dir, f"{clean}.mel")
    if overwrite and os.path.isfile(target):
        try:
            os.remove(target)
        except OSError:
            return ""

    safe_node = node.replace("\\", "\\\\").replace('"', '\\"')
    safe_name = clean.replace("\\", "\\\\").replace('"', '\\"')
    try:
        mel.eval('if (!`exists "saveAttrPreset"`) source "saveAttrPreset.mel";')
        out_path = mel.eval(f'saveAttrPreset "{safe_node}" "{safe_name}" 0;')
        return str(out_path or target)
    except Exception:
        return ""


def delete_user_preset(preset_path: str) -> bool:
    import maya.cmds as cmds

    if not preset_path or not preset_path.lower().endswith(".mel") or not os.path.isfile(preset_path):
        return False
    try:
        user_root = os.path.normcase(
            os.path.abspath(os.path.join(cmds.internalVar(userPresetsDir=True), "attrPresets"))
        )
        target_abs = os.path.normcase(os.path.abspath(preset_path))
        if os.path.commonpath([user_root, target_abs]) != user_root:
            return False
        os.remove(target_abs)
        return True
    except Exception:
        return False


def _save_fileinfo_json(key: str, data: dict[str, Any]) -> None:
    """Persist a JSON dict into Maya scene fileInfo without polluting the Undo queue."""
    import maya.cmds as cmds

    prev_undo = False
    try:
        prev_undo = bool(cmds.undoInfo(q=True, stateWithoutFlush=True))
        if prev_undo:
            cmds.undoInfo(stateWithoutFlush=False)
        payload = json.dumps(data, separators=(",", ":"))
        encoded = base64.b64encode(payload.encode("utf-8")).decode("ascii")
        cmds.fileInfo(key, encoded)
    except Exception:
        pass
    finally:
        if prev_undo:
            try:
                cmds.undoInfo(stateWithoutFlush=True)
            except Exception:
                pass


def _load_fileinfo_json(key: str) -> dict[str, Any] | None:
    """Read and decode a JSON dict stored in Maya scene fileInfo."""
    import maya.cmds as cmds

    try:
        raw = cmds.fileInfo(key, q=True)
        if isinstance(raw, list) and raw:
            raw = raw[0]
        if not raw or not isinstance(raw, str):
            return None
        try:
            decoded = base64.b64decode(raw.encode("ascii")).decode("utf-8")
            data = json.loads(decoded)
        except Exception:
            data = json.loads(raw.replace('\\"', '"'))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def save_layout(positions: dict[str, list[float]], backdrops: list[dict[str, Any]]) -> None:
    """Persist node positions and backdrops into Maya scene fileInfo."""
    _save_fileinfo_json(LAYOUT_FILEINFO_KEY, {"positions": positions, "backdrops": backdrops})


def load_layout() -> tuple[dict[str, tuple[float, float]], list[dict[str, Any]]]:
    """Load persisted node positions and backdrops from Maya scene fileInfo."""
    data = _load_fileinfo_json(LAYOUT_FILEINFO_KEY)
    if not data:
        return {}, []
    positions = {
        k: (float(v[0]), float(v[1]))
        for k, v in data.get("positions", {}).items()
        if isinstance(v, (list, tuple)) and len(v) >= 2
    }
    backdrops = data.get("backdrops", [])
    if not isinstance(backdrops, list):
        backdrops = []
    return positions, backdrops


def save_session(session: dict[str, Any]) -> None:
    """Persist StormShade tabs, graphed nodes, display modes, and inspector state in scene fileInfo."""
    _save_fileinfo_json(SESSION_FILEINFO_KEY, session)


def load_session() -> dict[str, Any]:
    """Load persisted StormShade session state from Maya scene fileInfo."""
    return _load_fileinfo_json(SESSION_FILEINFO_KEY) or {}


def save_material_groups(data: dict[str, Any]) -> None:
    """Persist collapsible Material Browser group folders in Maya scene fileInfo."""
    _save_fileinfo_json(MAT_GROUPS_FILEINFO_KEY, data)


def load_material_groups() -> dict[str, Any]:
    """Load collapsible Material Browser group folders from Maya scene fileInfo."""
    return _load_fileinfo_json(MAT_GROUPS_FILEINFO_KEY) or {}


_MONITOR_SUPPRESS_DEPTH = 0


@contextlib.contextmanager
def suppress_scene_monitor():
    """Temporarily suppress SceneMonitor callbacks across StormShade-initiated Maya edits."""
    global _MONITOR_SUPPRESS_DEPTH
    _MONITOR_SUPPRESS_DEPTH += 1
    try:
        yield
    finally:
        _MONITOR_SUPPRESS_DEPTH = max(0, _MONITOR_SUPPRESS_DEPTH - 1)


class SceneMonitor:
    """Lightweight OpenMaya 2.0 callback bridge for scene/undo/connection updates."""

    def __init__(self, on_change: Callable[[str], None]) -> None:
        self._on_change = on_change
        self._callback_ids: list[int] = []
        self._suppressed = False
        self._installed = False

    @staticmethod
    def _is_relevant_mobj(mobj) -> bool:
        try:
            import maya.api.OpenMaya as om

            if mobj.isNull() or mobj.hasFn(om.MFn.kDagNode):
                return False
            tname = om.MFnDependencyNode(mobj).typeName
            return tname not in IGNORED_NODE_TYPES
        except Exception:
            return True

    def _on_node_removed(self, node_mobj, *_) -> None:
        if not self._is_relevant_mobj(node_mobj):
            return
        self._emit("node_removed")

    def _on_connection(self, src_plug, dst_plug, made, *_) -> None:
        try:
            src_ok = self._is_relevant_mobj(src_plug.node())
            dst_ok = self._is_relevant_mobj(dst_plug.node())
            if not (src_ok or dst_ok):
                return
        except Exception:
            pass
        self._emit("connection")

    def install(self) -> None:
        if self._installed:
            return
        try:
            import maya.api.OpenMaya as om

            self._callback_ids.append(
                om.MSceneMessage.addCallback(om.MSceneMessage.kAfterNew, lambda *_: self._emit("scene_new"))
            )
            self._callback_ids.append(
                om.MSceneMessage.addCallback(om.MSceneMessage.kAfterOpen, lambda *_: self._emit("scene_open"))
            )
            self._callback_ids.append(
                om.MDGMessage.addNodeRemovedCallback(self._on_node_removed)
            )
            self._callback_ids.append(
                om.MDGMessage.addConnectionCallback(self._on_connection)
            )
            self._callback_ids.append(
                om.MEventMessage.addEventCallback("Undo", lambda *_: self._emit("undo"))
            )
            self._callback_ids.append(
                om.MEventMessage.addEventCallback("Redo", lambda *_: self._emit("redo"))
            )
            self._installed = True
        except Exception:
            self._callback_ids.clear()

    def _emit(self, reason: str) -> None:
        if self._suppressed or _MONITOR_SUPPRESS_DEPTH > 0:
            return
        try:
            import maya.utils as mutils

            mutils.executeDeferred(self._dispatch_safe, reason)
        except Exception:
            self._dispatch_safe(reason)

    def _dispatch_safe(self, reason: str) -> None:
        if self._suppressed or _MONITOR_SUPPRESS_DEPTH > 0:
            return
        try:
            self._on_change(reason)
        except Exception:
            pass

    @contextlib.contextmanager
    def suppress(self):
        prev = self._suppressed
        self._suppressed = True
        try:
            yield
        finally:
            self._suppressed = prev

    def remove(self) -> None:
        if not self._callback_ids:
            return
        try:
            import maya.api.OpenMaya as om

            for cid in self._callback_ids:
                try:
                    om.MMessage.removeCallback(cid)
                except Exception:
                    pass
        except Exception:
            pass
        self._callback_ids.clear()
        self._installed = False


def duplicate_graph_nodes(node_names: list[str]) -> tuple[list[str], dict[str, str]]:
    """Duplicate selected shading nodes and preserve internal connections among them."""
    import maya.cmds as cmds

    valid = [n for n in node_names if _node_exists(n) and n not in DEFAULT_BUILT_IN_MATERIALS]
    if not valid:
        return [], {}

    valid_set = set(valid)
    internal_edges: list[tuple[str, str, str, str]] = []
    for dst in valid:
        pairs = cmds.listConnections(dst, source=True, destination=False, plugs=True, connections=True) or []
        for i in range(0, len(pairs), 2):
            dst_plug = pairs[i]
            src_plug = pairs[i + 1]
            src_node = src_plug.split(".", 1)[0]
            if src_node in valid_set:
                internal_edges.append(
                    (src_node, src_plug.split(".", 1)[1], dst, dst_plug.split(".", 1)[1])
                )

    old_to_new: dict[str, str] = {}
    new_nodes: list[str] = []
    with undo_chunk("Duplicate Shading Nodes"):
        for old in valid:
            dup = cmds.duplicate(old) or []
            if dup:
                new_n = dup[0]
                old_to_new[old] = new_n
                new_nodes.append(new_n)

        for src, s_attr, dst, d_attr in internal_edges:
            new_src = old_to_new.get(src)
            new_dst = old_to_new.get(dst)
            if new_src and new_dst:
                sp = f"{new_src}.{s_attr}"
                dp = f"{new_dst}.{d_attr}"
                if cmds.objExists(sp) and cmds.objExists(dp):
                    try:
                        cmds.connectAttr(sp, dp, force=True)
                    except Exception:
                        pass

    return new_nodes, old_to_new


def get_channel_picker_options(
    src_node: str,
    src_attr: str,
    dst_node: str,
    dst_attr: str,
) -> list[tuple[str, str]]:
    """Return channel options [(actual_src_attr, label)] only when wiring RGB color -> scalar numeric plug."""
    import maya.cmds as cmds

    if dst_attr in _DIRECT_SHADER_DST_ATTRS:
        return []

    try:
        if cmds.nodeType(dst_node) == "shadingEngine":
            return []
    except Exception:
        pass

    try:
        dst_type = cmds.getAttr(f"{dst_node}.{dst_attr}", type=True) or ""
    except Exception:
        dst_type = ""

    if dst_type not in _SCALAR_NUMERIC_ATTR_TYPES:
        return []

    src_children = _resolve_child_plugs(src_node, src_attr)
    dst_children = _resolve_child_plugs(dst_node, dst_attr)
    if len(src_children) >= 3 and not dst_children:
        labels = [("R (Red)", 0), ("G (Green)", 1), ("B (Blue)", 2)]
        options: list[tuple[str, str]] = []
        for lbl, idx in labels:
            ch = src_children[idx]
            options.append((ch, f"{lbl}  —  {ch}"))
        if cmds.objExists(f"{src_node}.outAlpha"):
            options.append(("outAlpha", "A (Alpha)  —  outAlpha"))
        return options
    return []


# ---------------------------------------------------------------------------
# Ramp & Curve Interactive Helpers (remapHsv, remapColor, remapValue, ramp, AI/RS ramps)
# ---------------------------------------------------------------------------


def get_node_ramp_attrs(node_name: str) -> list[dict[str, Any]]:
    """Discover compound ramp/curve array attributes on node_name using OpenMaya 2.0."""
    import maya.cmds as cmds
    import maya.api.OpenMaya as om

    if not _node_exists(node_name):
        return []

    ramps: list[dict[str, Any]] = []
    try:
        sel = om.MSelectionList()
        sel.add(node_name)
        fn = om.MFnDependencyNode(sel.getDependNode(0))
        cnt = fn.attributeCount() if callable(fn.attributeCount) else fn.attributeCount
        for i in range(cnt):
            aobj = fn.attribute(i)
            afn = om.MFnAttribute(aobj)
            if (
                not afn.array
                or afn.hidden
                or afn.internal
                or not afn.parent.isNull()
                or not aobj.hasFn(om.MFn.kCompoundAttribute)
            ):
                continue
            attr_name = afn.name
            if attr_name.startswith("_obsolete") or attr_name in _IGNORED_INSPECTOR_ATTRS:
                continue

            cfn = om.MFnCompoundAttribute(aobj)
            ch_count = cfn.numChildren() if callable(cfn.numChildren) else cfn.numChildren
            children = [om.MFnAttribute(cfn.child(j)).name for j in range(ch_count)]

            pos_attr = ""
            float_attr = ""
            col_attr = ""
            interp_attr = ""
            for ch in children:
                clow = ch.lower()
                if not pos_attr and (clow == "position" or clow.endswith("_position")):
                    pos_attr = ch
                elif not float_attr and clow.endswith("_floatvalue"):
                    float_attr = ch
                elif not col_attr and (clow == "color" or clow.endswith("_color")):
                    col_attr = ch
                elif not interp_attr and clow.endswith("_interp"):
                    interp_attr = ch

            if not pos_attr:
                continue
            if float_attr:
                kind = "float_curve"
                val_attr = float_attr
            elif col_attr:
                kind = "color_ramp"
                val_attr = col_attr
            else:
                continue

            try:
                nice = cmds.attributeName(f"{node_name}.{attr_name}", nice=True) or attr_name
            except Exception:
                nice = attr_name

            ramps.append(
                {
                    "attr": attr_name,
                    "label": nice,
                    "kind": kind,
                    "pos_attr": pos_attr,
                    "val_attr": val_attr,
                    "interp_attr": interp_attr,
                }
            )
    except Exception:
        pass
    return ramps


def _vec3_attr_type(node: str, plug: str) -> str:
    import maya.cmds as cmds

    try:
        t = cmds.getAttr(plug, type=True)
        if t in ("float3", "double3"):
            return t
    except Exception:
        pass
    return "float3"


def get_color_ramp_entries(
    node: str,
    attr: str = "colorEntryList",
    pos_attr: str = "position",
    col_attr: str = "color",
    interp_attr: str = "",
) -> list[dict[str, Any]]:
    """Return sorted color stops for any Maya/Redshift/Arnold color ramp array attribute."""
    import maya.cmds as cmds

    if not _node_exists(node) or not cmds.objExists(f"{node}.{attr}"):
        return []
    indices = cmds.getAttr(f"{node}.{attr}", multiIndices=True) or []
    if not indices:
        try:
            with suppress_scene_monitor(), undo_chunk("Init Color Ramp"):
                cmds.setAttr(f"{node}.{attr}[0].{pos_attr}", 0.0)
                col_p0 = f"{node}.{attr}[0].{col_attr}"
                cmds.setAttr(col_p0, 0.0, 0.0, 0.0, type=_vec3_attr_type(node, col_p0))
                cmds.setAttr(f"{node}.{attr}[1].{pos_attr}", 1.0)
                col_p1 = f"{node}.{attr}[1].{col_attr}"
                cmds.setAttr(col_p1, 1.0, 1.0, 1.0, type=_vec3_attr_type(node, col_p1))
                if interp_attr:
                    cmds.setAttr(f"{node}.{attr}[0].{interp_attr}", 1)
                    cmds.setAttr(f"{node}.{attr}[1].{interp_attr}", 1)
            indices = [0, 1]
        except Exception:
            return []

    entries: list[dict[str, Any]] = []
    for idx in indices:
        try:
            pos = float(cmds.getAttr(f"{node}.{attr}[{idx}].{pos_attr}"))
            col = cmds.getAttr(f"{node}.{attr}[{idx}].{col_attr}")
            if isinstance(col, list) and col and isinstance(col[0], (tuple, list)):
                col = col[0]
            rgb = [float(col[0]), float(col[1]), float(col[2])] if col and len(col) >= 3 else [0.5, 0.5, 0.5]
            interp = 1
            if interp_attr:
                try:
                    interp = int(cmds.getAttr(f"{node}.{attr}[{idx}].{interp_attr}"))
                except Exception:
                    interp = 1
            entries.append({"idx": int(idx), "pos": pos, "color": rgb, "interp": interp})
        except Exception:
            pass
    entries.sort(key=lambda e: e["pos"])
    return entries


def set_color_ramp_entry(
    node: str,
    idx: int,
    pos: float | None = None,
    color: list[float] | None = None,
    interp: int | None = None,
    attr: str = "colorEntryList",
    pos_attr: str = "position",
    col_attr: str = "color",
    interp_attr: str = "",
) -> bool:
    import maya.cmds as cmds

    if not _node_exists(node):
        return False
    with suppress_scene_monitor(), undo_chunk("Edit Ramp Stop"):
        try:
            if pos is not None:
                cmds.setAttr(f"{node}.{attr}[{idx}].{pos_attr}", max(0.0, min(1.0, float(pos))))
            if color is not None and len(color) >= 3:
                col_p = f"{node}.{attr}[{idx}].{col_attr}"
                cmds.setAttr(
                    col_p,
                    float(color[0]),
                    float(color[1]),
                    float(color[2]),
                    type=_vec3_attr_type(node, col_p),
                )
            if interp is not None and interp_attr:
                cmds.setAttr(f"{node}.{attr}[{idx}].{interp_attr}", int(interp))
            return True
        except Exception:
            return False


def add_color_ramp_entry(
    node: str,
    pos: float,
    color: list[float],
    interp: int = 1,
    attr: str = "colorEntryList",
    pos_attr: str = "position",
    col_attr: str = "color",
    interp_attr: str = "",
) -> int:
    import maya.cmds as cmds

    if not _node_exists(node):
        return -1
    indices = cmds.getAttr(f"{node}.{attr}", multiIndices=True) or []
    new_idx = (max(indices) + 1) if indices else 0
    with suppress_scene_monitor(), undo_chunk("Add Ramp Stop"):
        try:
            cmds.setAttr(f"{node}.{attr}[{new_idx}].{pos_attr}", max(0.0, min(1.0, float(pos))))
            col_p = f"{node}.{attr}[{new_idx}].{col_attr}"
            cmds.setAttr(
                col_p,
                float(color[0]),
                float(color[1]),
                float(color[2]),
                type=_vec3_attr_type(node, col_p),
            )
            if interp_attr:
                cmds.setAttr(f"{node}.{attr}[{new_idx}].{interp_attr}", int(interp))
            return new_idx
        except Exception:
            return -1


def remove_color_ramp_entry(node: str, idx: int, attr: str = "colorEntryList") -> bool:
    import maya.cmds as cmds

    if not _node_exists(node):
        return False
    indices = cmds.getAttr(f"{node}.{attr}", multiIndices=True) or []
    if len(indices) <= 2:
        return False
    with suppress_scene_monitor(), undo_chunk("Remove Ramp Stop"):
        try:
            cmds.removeMultiInstance(f"{node}.{attr}[{idx}]", b=True)
            return True
        except Exception:
            return False


def get_ramp_entries(node: str) -> list[dict[str, Any]]:
    """Return sorted color stops for a Maya ramp node."""
    return get_color_ramp_entries(node, attr="colorEntryList", pos_attr="position", col_attr="color", interp_attr="")


def set_ramp_entry(
    node: str,
    idx: int,
    pos: float | None = None,
    color: list[float] | None = None,
) -> bool:
    return set_color_ramp_entry(node, idx, pos=pos, color=color, attr="colorEntryList", pos_attr="position", col_attr="color")


def add_ramp_entry(node: str, pos: float, color: list[float]) -> int:
    return add_color_ramp_entry(node, pos, color, attr="colorEntryList", pos_attr="position", col_attr="color")


def remove_ramp_entry(node: str, idx: int) -> bool:
    return remove_color_ramp_entry(node, idx, attr="colorEntryList")


def get_curve_ramp_entries(
    node: str,
    attr: str = "value",
    pos_attr: str = "value_Position",
    val_attr: str = "value_FloatValue",
    interp_attr: str = "value_Interp",
) -> list[dict[str, Any]]:
    """Return sorted curve points for any Maya float-curve ramp array attribute."""
    import maya.cmds as cmds

    if not _node_exists(node) or not cmds.objExists(f"{node}.{attr}"):
        return []
    indices = cmds.getAttr(f"{node}.{attr}", multiIndices=True) or []
    if not indices:
        try:
            with suppress_scene_monitor(), undo_chunk("Init Curve Ramp"):
                cmds.setAttr(f"{node}.{attr}[0].{pos_attr}", 0.0)
                cmds.setAttr(f"{node}.{attr}[0].{val_attr}", 0.0)
                if interp_attr:
                    cmds.setAttr(f"{node}.{attr}[0].{interp_attr}", 1)
                cmds.setAttr(f"{node}.{attr}[1].{pos_attr}", 1.0)
                cmds.setAttr(f"{node}.{attr}[1].{val_attr}", 1.0)
                if interp_attr:
                    cmds.setAttr(f"{node}.{attr}[1].{interp_attr}", 1)
            indices = [0, 1]
        except Exception:
            return []

    entries: list[dict[str, Any]] = []
    for idx in indices:
        try:
            pos = float(cmds.getAttr(f"{node}.{attr}[{idx}].{pos_attr}"))
            val = float(cmds.getAttr(f"{node}.{attr}[{idx}].{val_attr}"))
            interp = int(cmds.getAttr(f"{node}.{attr}[{idx}].{interp_attr}")) if interp_attr else 1
            entries.append({"idx": int(idx), "pos": pos, "val": val, "interp": interp})
        except Exception:
            pass
    entries.sort(key=lambda e: e["pos"])
    return entries


def set_curve_ramp_entry(
    node: str,
    idx: int,
    pos: float | None = None,
    val: float | None = None,
    interp: int | None = None,
    attr: str = "value",
    pos_attr: str = "value_Position",
    val_attr: str = "value_FloatValue",
    interp_attr: str = "value_Interp",
) -> bool:
    import maya.cmds as cmds

    if not _node_exists(node):
        return False
    with suppress_scene_monitor(), undo_chunk("Edit Remap Curve"):
        try:
            if pos is not None:
                cmds.setAttr(f"{node}.{attr}[{idx}].{pos_attr}", max(0.0, min(1.0, float(pos))))
            if val is not None:
                cmds.setAttr(f"{node}.{attr}[{idx}].{val_attr}", float(val))
            if interp is not None and interp_attr:
                cmds.setAttr(f"{node}.{attr}[{idx}].{interp_attr}", int(interp))
            return True
        except Exception:
            return False


def add_curve_ramp_entry(
    node: str,
    pos: float,
    val: float,
    interp: int = 1,
    attr: str = "value",
    pos_attr: str = "value_Position",
    val_attr: str = "value_FloatValue",
    interp_attr: str = "value_Interp",
) -> int:
    import maya.cmds as cmds

    if not _node_exists(node):
        return -1
    indices = cmds.getAttr(f"{node}.{attr}", multiIndices=True) or []
    new_idx = (max(indices) + 1) if indices else 0
    with suppress_scene_monitor(), undo_chunk("Add Remap Point"):
        try:
            cmds.setAttr(f"{node}.{attr}[{new_idx}].{pos_attr}", max(0.0, min(1.0, float(pos))))
            cmds.setAttr(f"{node}.{attr}[{new_idx}].{val_attr}", float(val))
            if interp_attr:
                cmds.setAttr(f"{node}.{attr}[{new_idx}].{interp_attr}", int(interp))
            return new_idx
        except Exception:
            return -1


def remove_curve_ramp_entry(node: str, idx: int, attr: str = "value") -> bool:
    import maya.cmds as cmds

    if not _node_exists(node):
        return False
    indices = cmds.getAttr(f"{node}.{attr}", multiIndices=True) or []
    if len(indices) <= 2:
        return False
    with suppress_scene_monitor(), undo_chunk("Remove Remap Point"):
        try:
            cmds.removeMultiInstance(f"{node}.{attr}[{idx}]", b=True)
            return True
        except Exception:
            return False


def get_remap_entries(node: str) -> list[dict[str, Any]]:
    """Return sorted curve points for a Maya remapValue node."""
    return get_curve_ramp_entries(node, attr="value", pos_attr="value_Position", val_attr="value_FloatValue", interp_attr="value_Interp")


def set_remap_entry(
    node: str,
    idx: int,
    pos: float | None = None,
    val: float | None = None,
    interp: int | None = None,
) -> bool:
    return set_curve_ramp_entry(node, idx, pos=pos, val=val, interp=interp, attr="value", pos_attr="value_Position", val_attr="value_FloatValue", interp_attr="value_Interp")


def add_remap_entry(node: str, pos: float, val: float, interp: int = 1) -> int:
    return add_curve_ramp_entry(node, pos, val, interp=interp, attr="value", pos_attr="value_Position", val_attr="value_FloatValue", interp_attr="value_Interp")


def remove_remap_entry(node: str, idx: int) -> bool:
    return remove_curve_ramp_entry(node, idx, attr="value")


class SoloManager:
    """Temporarily routes a shading/texture/utility node into a surfaceShader to solo on geometry."""

    def __init__(self) -> None:
        self.solo_node: str = ""
        self._temp_shader: str = ""
        self._saved_links: list[tuple[str, str]] = []

    def _best_output_plug(self, node: str) -> str:
        import maya.cmds as cmds

        for attr in ("outColor", "outValue", "outAlpha", "outNormal", "outDisplacementVector", "out", "output"):
            if cmds.objExists(f"{node}.{attr}"):
                return attr
        # Fallback: first readable connectable attribute
        try:
            import maya.api.OpenMaya as om

            nc = om.MNodeClass(cmds.nodeType(node))
            attr_count = nc.attributeCount() if callable(nc.attributeCount) else nc.attributeCount
            for i in range(attr_count):
                m = nc.attribute(i)
                fn = om.MFnAttribute(m)
                if fn.parent.isNull() and fn.connectable and fn.readable and not fn.writable:
                    if fn.name not in {"message", "outApiType", "outApiClassification"}:
                        return fn.name
        except Exception:
            pass
        return ""

    def toggle_solo(self, node_name: str, graph_node_names: list[str]) -> str:
        import maya.cmds as cmds

        if not node_name or node_name == self.solo_node or not _node_exists(node_name):
            self.clear_solo()
            return ""

        self.clear_solo()

        # Find shadingEngines in graph or downstream of node_name
        sgs = [n for n in graph_node_names if _node_exists(n) and cmds.nodeType(n) == "shadingEngine"]
        if not sgs:
            # Traverse downstream up to depth 8
            visited = {node_name}
            q = [node_name]
            while q:
                curr = q.pop(0)
                if cmds.nodeType(curr) == "shadingEngine":
                    sgs.append(curr)
                    continue
                downs = cmds.listConnections(curr, source=False, destination=True) or []
                for d in downs:
                    if d not in visited and not _should_ignore_node(d):
                        visited.add(d)
                        q.append(d)
        if not sgs:
            return ""

        out_attr = self._best_output_plug(node_name)
        if not out_attr:
            return ""

        with undo_chunk("Solo Node"):
            shd = cmds.shadingNode("surfaceShader", asShader=True, name="_novashade_solo_shd")
            self._temp_shader = shd
            connect_plugs(node_name, out_attr, shd, "outColor")

            self._saved_links = []
            for sg in sgs:
                for sg_attr in ("surfaceShader", "rsSurfaceShader", "aiSurfaceShader"):
                    sg_plug = f"{sg}.{sg_attr}"
                    if not cmds.objExists(sg_plug):
                        continue
                    conns = cmds.listConnections(sg_plug, source=True, destination=False, plugs=True) or []
                    if conns:
                        self._saved_links.append((conns[0], sg_plug))
                        cmds.connectAttr(f"{shd}.outColor", sg_plug, force=True)
                    elif sg_attr == "surfaceShader":
                        cmds.connectAttr(f"{shd}.outColor", sg_plug, force=True)

            self.solo_node = node_name
        return self.solo_node

    def clear_solo(self) -> None:
        import maya.cmds as cmds

        if not self.solo_node and not self._temp_shader and not self._saved_links:
            return
        with undo_chunk("Unsolo Node"):
            for orig_src, sg_plug in self._saved_links:
                if cmds.objExists(orig_src) and cmds.objExists(sg_plug):
                    try:
                        cmds.connectAttr(orig_src, sg_plug, force=True)
                    except Exception:
                        pass
            if self._temp_shader and cmds.objExists(self._temp_shader):
                try:
                    cmds.delete(self._temp_shader)
                except Exception:
                    pass
        self._saved_links = []
        self._temp_shader = ""
        self.solo_node = ""
