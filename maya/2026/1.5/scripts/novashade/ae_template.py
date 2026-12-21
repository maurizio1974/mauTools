"""Dynamic parser for Maya Attribute Editor (AE<NodeType>Template.mel) layouts."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


@dataclass
class AEControl:
    """Single attribute row, embedded ramp/curve, or separator inside an AE section."""

    attr: str
    label: str = ""
    map_mode: str = ""  # "" | "none" | "tex" | "bump" | "file" | "colorspace"
    kind: str = "attr"  # "attr" | "ramp" | "separator"
    custom_proc: str = ""


@dataclass
class AESection:
    """Collapsible Attribute Editor section (supports arbitrary nesting depth)."""

    title: str
    collapsed: bool = True
    items: list[AEControl | "AESection"] = field(default_factory=list)


@dataclass(frozen=True)
class AETemplate:
    """Parsed Maya Attribute Editor layout for a node type."""

    node_type: str
    root_items: tuple[AEControl | AESection, ...]
    suppressed: frozenset[str]
    ordered_attrs: tuple[str, ...]
    attr_labels: dict[str, str]
    source_path: str = ""


_TEMPLATE_CACHE: dict[str, AETemplate | None] = {}
_MEL_FILE_TEXT_CACHE: dict[str, str] = {}
_PROC_LOCATION_CACHE: dict[str, str] = {}
_UIRES_CACHE: dict[str, str] = {}

_SKIP_HELPERS = frozenset({
    "AEdependNodeTemplate",
    "AEswatchDisplay",
    "AEhardwareTextureTemplate",
    "AEhardwareShadingTemplate",
})

_SKIP_CUSTOM_PROCS = frozenset({
    "AEshaderTypeNew",
    "AEnewPlace2dTxContext",
    "AEfileTextureReload",
    "AERedshiftVolume_dummyChannel_callCustom_new",
    "AEinvertViewNameUsedNew",
    "AEinvertViewNameStrNew",
})

_KNOWN_CUSTOM_PROCS: dict[str, tuple[str, str, str, str]] = {
    # proc_name -> (fallback_attr, default_label, map_mode, kind)
    "AEmakeRampInteractiveNew": ("colorEntryList", "Color Ramp", "", "ramp"),
    "AEshaderBumpNew": ("", "Bump Mapping", "bump", "attr"),
    "AEshaderTangentNew": ("", "Anisotropic Tangent", "tex", "attr"),
    "AEshaderIORNew": ("", "IOR", "none", "attr"),
    "AEshaderAbbeNew": ("", "Dispersion Abbe Number", "none", "attr"),
    "AEshaderSSSNew": ("", "Color", "tex", "attr"),
    "AEfileTextureNameNew": ("fileTextureName", "Image Name", "file", "attr"),
    "AEcolorSpaceNew": ("colorSpace", "Color Space", "colorspace", "attr"),
    "AEignoreColorSpaceNew": ("ignoreColorSpaceFileRules", "Ignore Color Space File Rules", "none", "attr"),
    "AEfileTextureUvTilesNew": ("uvTilingMode", "UV Tiling Mode", "none", "attr"),
}

_RS_NOMAP_HELPERS = frozenset({
    "rsEditorTemplate_FloatNoMap",
    "rsEditorTemplate_FloatNoMap_CC",
    "rsEditorTemplate_FloatNoMap_W",
    "rsEditorTemplate_FloatNoMapWithPrecision",
    "rsEditorTemplate_Float2NoMap",
    "rsEditorTemplate_Float3NoMap",
    "rsEditorTemplate_ColorNoMap",
    "rsEditorTemplate_VdbGrid",
    "rsEditorTemplate_traceSet",
    "rsEditorTemplate_PickerMesh",
    "rsEditorTemplate_HideableAttrControlGrp",
    "rsEditorTemplate_CompoundMulti",
})

_RS_FILE_HELPERS = frozenset({
    "rsEditorTemplate_FileBrowser",
    "rsEditorTemplate_FileSequenceBrowser",
    "rsEditorTemplate_ProxyFileSequenceBrowser",
})

_RS_CONNECTION_HELPERS = frozenset({
    "rsEditorTemplate_ShaderConnection",
    "rsEditorTemplate_ShaderConnection_CC",
})

# Conditional visibility rules driven by enum / bool controller attributes.
# node_type -> controlled_attr -> (controller_attr, tuple_of_visible_int_values)
CONDITIONAL_VISIBILITY: dict[str, dict[str, tuple[str, tuple[int, ...]]]] = {
    "RedshiftMaterial": {
        "refl_ior3": ("refl_fresnel_mode", (0,)),
        "refl_k3": ("refl_fresnel_mode", (0,)),
        "refl_reflectivity": ("refl_fresnel_mode", (1, 2)),
        "refl_edge_tint": ("refl_fresnel_mode", (1,)),
        "refl_metalness": ("refl_fresnel_mode", (2,)),
        "refl_ior": ("refl_fresnel_mode", (3,)),
        "coat_ior3": ("coat_fresnel_mode", (0,)),
        "coat_reflectivity": ("coat_fresnel_mode", (1,)),
        "coat_ior": ("coat_fresnel_mode", (3,)),
        "refr_transmittance": ("ss_unitsMode", (0,)),
        "refr_absorption_scale": ("ss_unitsMode", (0,)),
        "ss_extinction_coeff": ("ss_unitsMode", (1,)),
        "ss_extinction_scale": ("ss_unitsMode", (1,)),
    },
    "RedshiftColorLayer": {
        "base_color_premult": ("advanced_mode", (1,)),
        "layer1_overlay_mode": ("advanced_mode", (1,)),
        "layer1_color_premult": ("advanced_mode", (1,)),
        "layer2_overlay_mode": ("advanced_mode", (1,)),
        "layer2_color_premult": ("advanced_mode", (1,)),
        "layer3_overlay_mode": ("advanced_mode", (1,)),
        "layer3_color_premult": ("advanced_mode", (1,)),
        "layer4_overlay_mode": ("advanced_mode", (1,)),
        "layer4_color_premult": ("advanced_mode", (1,)),
        "layer5_overlay_mode": ("advanced_mode", (1,)),
        "layer5_color_premult": ("advanced_mode", (1,)),
        "layer6_overlay_mode": ("advanced_mode", (1,)),
        "layer6_color_premult": ("advanced_mode", (1,)),
        "layer7_overlay_mode": ("advanced_mode", (1,)),
        "layer7_color_premult": ("advanced_mode", (1,)),
    },
}


def clear_cache() -> None:
    """Clear parsed AE template and MEL caches (used on reload)."""
    _TEMPLATE_CACHE.clear()
    _MEL_FILE_TEXT_CACHE.clear()
    _PROC_LOCATION_CACHE.clear()
    _UIRES_CACHE.clear()


def get_conditional_visibility(node_type: str, attr_name: str) -> tuple[str, tuple[int, ...]] | None:
    """Return (controller_attr, visible_values) if attr_name visibility depends on a controller."""
    return CONDITIONAL_VISIBILITY.get(node_type, {}).get(attr_name)


def _read_mel_file(path: str) -> str:
    if path in _MEL_FILE_TEXT_CACHE:
        return _MEL_FILE_TEXT_CACHE[path]
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            txt = f.read()
    except OSError:
        txt = ""
    _MEL_FILE_TEXT_CACHE[path] = txt
    return txt


def _find_mel_file(proc_name: str) -> str:
    if not proc_name:
        return ""
    if proc_name in _PROC_LOCATION_CACHE:
        return _PROC_LOCATION_CACHE[proc_name]

    found = ""
    try:
        import maya.mel as mel

        res = mel.eval(f'whatIs "{proc_name}"') or ""
        for prefix in ("Mel procedure found in: ", "Script found in: "):
            if res.startswith(prefix):
                candidate = res[len(prefix) :].strip()
                if os.path.isfile(candidate):
                    found = candidate
                    break
    except Exception:
        found = ""

    if not found:
        search_paths = os.environ.get("MAYA_SCRIPT_PATH", "")
        if not search_paths:
            try:
                import maya.mel as mel

                search_paths = mel.eval('getenv "MAYA_SCRIPT_PATH"') or ""
            except Exception:
                search_paths = ""
        for folder in search_paths.split(os.pathsep):
            folder = folder.strip()
            if not folder:
                continue
            candidate = os.path.join(folder, f"{proc_name}.mel")
            if os.path.isfile(candidate):
                found = candidate
                break

    _PROC_LOCATION_CACHE[proc_name] = found
    return found


def _strip_mel_comments(text: str) -> str:
    """Remove // and /* */ comments while preserving quoted string contents."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                j = text.find("\n", i + 2)
                if j < 0:
                    break
                out.append("\n")
                i = j + 1
                continue
            if nxt == "*":
                j = text.find("*/", i + 2)
                if j < 0:
                    break
                out.append(" ")
                i = j + 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _find_matching(text: str, start_idx: int, open_ch: str, close_ch: str) -> int:
    """Return index of matching close_ch starting right after open_ch, respecting strings."""
    depth = 1
    i = start_idx
    n = len(text)
    in_str = False
    while i < n and depth > 0:
        ch = text[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n - 1


def _extract_proc_info(mel_text: str, proc_name: str) -> tuple[list[str], str] | None:
    """Locate `[global] proc ... <proc_name>(params) { body }` and return (param_names, body)."""
    clean = _strip_mel_comments(mel_text)
    pattern = re.compile(
        rf"(?:^|[\s;}}])(?:global\s+)?proc\s+(?:[\w\[\]]+\s+)?{re.escape(proc_name)}\s*\(([^)]*)\)\s*\{{",
        re.MULTILINE,
    )
    m = pattern.search(clean)
    if not m:
        return None
    raw_params = m.group(1)
    params = re.findall(r"\$[A-Za-z_]\w*", raw_params)
    body_start = m.end()
    body_end = _find_matching(clean, body_start, "{", "}")
    return params, clean[body_start:body_end]


def _resolve_uires(key: str) -> str:
    if key in _UIRES_CACHE:
        return _UIRES_CACHE[key]
    val = ""
    try:
        import maya.mel as mel

        escaped = key.replace("\\", "\\\\").replace('"', '\\"')
        val = str(mel.eval(f'uiRes("{escaped}")') or "").strip()
    except Exception:
        val = ""
    if not val:
        # Fallback: m_AEfoo.kBarBaz -> Bar Baz
        short = key.split(".")[-1]
        if short.startswith("k") and len(short) > 1:
            short = short[1:]
        val = re.sub(r"(?<!^)(?=[A-Z])", " ", short).strip()
    _UIRES_CACHE[key] = val
    return val


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    return s


def _resolve_mel_str(expr: str) -> str:
    """Resolve a MEL string literal or uiRes("...") expression to plain display text."""
    s = expr.strip()
    while len(s) >= 2 and s[0] == "(" and s[-1] == ")":
        inner = s[1:-1].strip()
        # Ensure outer parens actually match each other
        if _find_matching(s, 1, "(", ")") == len(s) - 1:
            s = inner
        else:
            break

    if s.startswith('"') and s.endswith('"'):
        return _unquote(s)

    m_ui = re.fullmatch(r'uiRes\s*\(\s*"([^"]+)"\s*\)', s)
    if m_ui:
        return _resolve_uires(m_ui.group(1))

    # Concatenate parts if multiple quoted fragments or uiRes appear
    parts: list[str] = []
    pos = 0
    for m in re.finditer(r'uiRes\s*\(\s*"([^"]+)"\s*\)|"((?:[^"\\]|\\.)*)"', s):
        if m.start() < pos:
            continue
        if m.group(1) is not None:
            parts.append(_resolve_uires(m.group(1)))
        elif m.group(2) is not None:
            parts.append(m.group(2).replace('\\"', '"').replace("\\\\", "\\"))
        pos = m.end()
    if parts:
        return "".join(parts)
    return s


def _extract_attr_from_expr(expr: str) -> str:
    """Extract an attribute name from a MEL string/concat expression like `($nodeName + ".hue")`."""
    resolved = _resolve_mel_str(expr).strip()
    if not resolved:
        return ""
    if resolved.startswith("."):
        return resolved[1:].strip()
    # Handle `($nodeName + ".attr")` where resolved became `.attr` or `fileTextureName `
    if "." in resolved:
        tail = resolved.split(".")[-1].strip()
        if re.fullmatch(r"[A-Za-z_]\w*(?:\[\d+\])?", tail):
            return tail
    # Handle `( "fileTextureName " + $fileType )` -> first identifier token
    first_tok = resolved.split()[0] if resolved.split() else ""
    if re.fullmatch(r"[A-Za-z_]\w*", first_tok):
        return first_tok
    return ""


def _parse_bool_expr(expr: str) -> bool:
    s = _resolve_mel_str(expr).strip().lower()
    if s in ("false", "0", "no", "off"):
        return False
    if s in ("true", "1", "yes", "on"):
        return True
    return True


def _split_mel_blocks(body: str) -> list[tuple[str, str]]:
    """
    Split a MEL procedure body into top-level items:
      ("stmt", "<statement text>") or ("if", "<cond>|||<then_body>|||<else_body>").
    Handles braces cleanly so `if (isLegacyViewportEnabled()) { ... }` and `if/else` can be pruned.
    """
    items: list[tuple[str, str]] = []
    n = len(body)
    i = 0

    def skip_ws(idx: int) -> int:
        while idx < n and body[idx].isspace():
            idx += 1
        return idx

    while i < n:
        i = skip_ws(i)
        if i >= n:
            break

        # Detect `if (...) { ... } [else { ... }]`
        if body.startswith("if", i) and (i + 2 < n and (body[i + 2].isspace() or body[i + 2] == "(")):
            j = skip_ws(i + 2)
            if j < n and body[j] == "(":
                cond_end = _find_matching(body, j + 1, "(", ")")
                cond_text = body[j + 1 : cond_end].strip()
                k = skip_ws(cond_end + 1)
                if k < n and body[k] == "{":
                    then_end = _find_matching(body, k + 1, "{", "}")
                    then_body = body[k + 1 : then_end]
                    m = skip_ws(then_end + 1)
                    else_body = ""
                    if body.startswith("else", m) and (m + 4 < n and (body[m + 4].isspace() or body[m + 4] == "{")):
                        e = skip_ws(m + 4)
                        if e < n and body[e] == "{":
                            else_end = _find_matching(body, e + 1, "{", "}")
                            else_body = body[e + 1 : else_end]
                            m = else_end + 1
                    items.append(("if", f"{cond_text}\x00{then_body}\x00{else_body}"))
                    i = m
                    continue

        # Standalone `{ ... }` block
        if body[i] == "{":
            bend = _find_matching(body, i + 1, "{", "}")
            items.extend(_split_mel_blocks(body[i + 1 : bend]))
            i = bend + 1
            continue

        # Regular statement ending at `;` (outside quotes, parens, backticks)
        start = i
        paren = 0
        in_str = False
        in_bt = False
        while i < n:
            ch = body[i]
            if in_str:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == '"':
                    in_str = False
                i += 1
                continue
            if in_bt:
                if ch == "`":
                    in_bt = False
                i += 1
                continue
            if ch == '"':
                in_str = True
            elif ch == "`":
                in_bt = True
            elif ch == "(":
                paren += 1
            elif ch == ")":
                paren = max(0, paren - 1)
            elif ch == ";" and paren == 0:
                stmt = body[start:i].strip()
                if stmt:
                    items.append(("stmt", stmt))
                i += 1
                break
            elif ch == "{" and paren == 0:
                # Unexpected block start (e.g. `for (...) { ... }`); skip/parse interior
                bend = _find_matching(body, i + 1, "{", "}")
                items.extend(_split_mel_blocks(body[i + 1 : bend]))
                i = bend + 1
                start = i
                continue
            i += 1
        else:
            tail = body[start:].strip()
            if tail:
                items.append(("stmt", tail))

    return items


def _tokenize_mel_args(text: str) -> list[str]:
    """Tokenize MEL command arguments preserving quoted strings, (...) groups, and flags."""
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if text[j] == '"':
                    j += 1
                    break
                j += 1
            tokens.append(text[i:j])
            i = j
        elif ch == "(":
            end = _find_matching(text, i + 1, "(", ")")
            tokens.append(text[i : end + 1])
            i = end + 1
        elif ch == "`":
            j = i + 1
            while j < n and text[j] != "`":
                j += 1
            tokens.append(text[i : j + 1])
            i = j + 1
        else:
            j = i
            while j < n and not text[j].isspace():
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


def _split_call_args(arg_str: str) -> list[str]:
    """Split comma-separated arguments inside `proc(a, b, c)` outside strings and parens."""
    args: list[str] = []
    i = 0
    n = len(arg_str)
    start = 0
    paren = 0
    in_str = False
    while i < n:
        ch = arg_str[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "(":
            paren += 1
        elif ch == ")":
            paren = max(0, paren - 1)
        elif ch == "," and paren == 0:
            part = arg_str[start:i].strip()
            if part:
                args.append(part)
            start = i + 1
        i += 1
    tail = arg_str[start:].strip()
    if tail:
        args.append(tail)
    return args


def _parse_rs_helper_call(stmt: str) -> tuple[str, list[str]] | None:
    """Parse both `rsEditorTemplate_Foo("a", "b")` and `rsEditorTemplate_Foo "a" "b"`."""
    m_paren = re.fullmatch(r"(rsEditorTemplate_\w+)\s*\((.*)\)", stmt, re.DOTALL)
    if m_paren:
        fn_name = m_paren.group(1)
        raw_args = _split_call_args(m_paren.group(2))
        return fn_name, [_resolve_mel_str(a) for a in raw_args]

    tokens = _tokenize_mel_args(stmt)
    if tokens and tokens[0].startswith("rsEditorTemplate_"):
        return tokens[0], [_resolve_mel_str(a) for a in tokens[1:]]
    return None


def _introspect_custom_proc(
    mel_text: str,
    new_proc: str,
    passed_attrs: list[str],
) -> list[AEControl]:
    """Inspect a same-file `callCustom` proc to extract exact sub-attributes & UI labels."""
    if new_proc in _SKIP_CUSTOM_PROCS:
        return []
    info = _extract_proc_info(mel_text, new_proc)
    if info is None:
        return []
    formal_params, body = info
    param_map = {
        pname: passed_attrs[idx]
        for idx, pname in enumerate(formal_params)
        if idx < len(passed_attrs)
    }

    controls: list[AEControl] = []
    seen_attrs: set[str] = set()
    grp_cmds = {
        "attrControlGrp",
        "attrColorSliderGrp",
        "attrFieldSliderGrp",
        "attrFieldGrp",
        "attrNavigationControlGrp",
        "attrEnumOptionMenuGrp",
    }

    for kind, content in _split_mel_blocks(body):
        if kind != "stmt":
            continue
        toks = _tokenize_mel_args(content)
        if not toks:
            continue
        cmd = toks[0]
        if cmd not in grp_cmds:
            continue
        if "-e" in toks or "-edit" in toks:
            continue

        attr_resolved = ""
        label_resolved = ""
        i = 1
        while i < len(toks):
            t = toks[i]
            if t in ("-attribute", "-at", "-a") and i + 1 < len(toks):
                raw_a = toks[i + 1].strip()
                attr_resolved = param_map.get(raw_a, "") or _extract_attr_from_expr(raw_a)
                i += 2
                continue
            if t in ("-label", "-l") and i + 1 < len(toks):
                label_resolved = _resolve_mel_str(toks[i + 1])
                i += 2
                continue
            if t in ("-cc", "-changeCommand", "-ann", "-annotation") and i + 1 < len(toks):
                i += 2
                continue
            i += 1

        if not attr_resolved or attr_resolved in seen_attrs:
            continue
        seen_attrs.add(attr_resolved)
        if cmd in ("attrControlGrp", "attrEnumOptionMenuGrp"):
            mm = "none"
        elif cmd == "attrNavigationControlGrp":
            mm = "bump" if "bump" in attr_resolved.lower() else "tex"
        else:
            mm = ""
        controls.append(AEControl(attr=attr_resolved, label=label_resolved, map_mode=mm, custom_proc=new_proc))

    if controls:
        return controls

    # Special case: RedshiftMaterial_preset_callCustom_new builds optionMenu for `preset` without attrControlGrp
    if new_proc.endswith("_preset_callCustom_new") and "preset" in passed_attrs:
        return [AEControl(attr="preset", label="Preset", map_mode="none", custom_proc=new_proc)]

    # Generic fallback for custom controls we know represent real attributes
    fallback: list[AEControl] = []
    for a in passed_attrs:
        if a and a != "message" and re.fullmatch(r"[A-Za-z_]\w*", a):
            fallback.append(AEControl(attr=a, label="", map_mode="", custom_proc=new_proc))
    return fallback


class _AEBuilderState:
    def __init__(self, primary_text: str) -> None:
        self.primary_text = primary_text
        self.root_items: list[AEControl | AESection] = []
        self.section_stack: list[AESection] = []
        self.suppressed: set[str] = set()
        self.added_attrs: set[str] = set()
        self.visited_procs: set[str] = set()

    def current_list(self) -> list[AEControl | AESection]:
        return self.section_stack[-1].items if self.section_stack else self.root_items

    def add_control(self, ctrl: AEControl) -> None:
        if ctrl.kind != "separator" and ctrl.attr:
            self.added_attrs.add(ctrl.attr)
        self.current_list().append(ctrl)

    def push_section(self, title: str, collapsed: bool) -> None:
        sec = AESection(title=title, collapsed=collapsed)
        self.current_list().append(sec)
        self.section_stack.append(sec)

    def pop_section(self) -> None:
        if self.section_stack:
            self.section_stack.pop()


def _parse_editor_template(stmt: str, state: _AEBuilderState, local_text: str) -> None:
    toks = _tokenize_mel_args(stmt)
    if len(toks) < 2:
        return

    flags: set[str] = set()
    label_val = ""
    collapse_val: bool | None = None
    layout_title = ""
    control_args: list[str] = []
    custom_args: list[str] = []
    suppress_arg = ""

    i = 1
    while i < len(toks):
        t = toks[i]
        if t in ("-beginLayout", "-bl"):
            flags.add("-beginLayout")
            if i + 1 < len(toks) and not toks[i + 1].startswith("-"):
                layout_title = _resolve_mel_str(toks[i + 1])
                i += 2
                continue
        elif t in ("-endLayout", "-el"):
            flags.add("-endLayout")
            if i + 1 < len(toks) and not toks[i + 1].startswith("-"):
                i += 2
                continue
        elif t in ("-collapse", "-cl"):
            flags.add("-collapse")
            if i + 1 < len(toks) and not toks[i + 1].startswith("-"):
                collapse_val = _parse_bool_expr(toks[i + 1])
                i += 2
                continue
        elif t in ("-label", "-l"):
            flags.add("-label")
            if i + 1 < len(toks):
                label_val = _resolve_mel_str(toks[i + 1])
                i += 2
                continue
        elif t in ("-ann", "-annotation"):
            if i + 1 < len(toks):
                i += 2
                continue
        elif t in ("-addControl", "-ac"):
            flags.add("-addControl")
            i += 1
            continue
        elif t in ("-callCustom", "-ccu"):
            flags.add("-callCustom")
            i += 1
            continue
        elif t == "-suppress":
            flags.add("-suppress")
            if i + 1 < len(toks) and not toks[i + 1].startswith("-"):
                suppress_arg = _resolve_mel_str(toks[i + 1])
                i += 2
                continue
        elif t in ("-addSeparator", "-as"):
            flags.add("-addSeparator")
        elif t.startswith("-"):
            # Other editorTemplate flags like -beginScrollLayout, -beginNoOptimize, -addExtraControls
            flags.add(t)
        else:
            if "-callCustom" in flags:
                custom_args.append(t)
            elif "-addControl" in flags or "-label" in flags:
                control_args.append(t)
            elif "-beginLayout" in flags and not layout_title:
                layout_title = _resolve_mel_str(t)
        i += 1

    if "-beginLayout" in flags:
        title = layout_title or "Attributes"
        collapsed = True if collapse_val is None else collapse_val
        state.push_section(title, collapsed=collapsed)
        return

    if "-endLayout" in flags:
        state.pop_section()
        return

    if "-addSeparator" in flags:
        state.add_control(AEControl(attr="", kind="separator"))
        return

    if "-suppress" in flags and suppress_arg:
        state.suppressed.add(suppress_arg)
        return

    if "-addControl" in flags and control_args:
        attr_name = _extract_attr_from_expr(control_args[0])
        if attr_name:
            state.add_control(AEControl(attr=attr_name, label=label_val, map_mode=""))
        return

    if "-callCustom" in flags and custom_args:
        new_proc = _resolve_mel_str(custom_args[0])
        raw_passed = custom_args[2:] if len(custom_args) >= 2 else custom_args[1:]
        passed = [_extract_attr_from_expr(x) or _resolve_mel_str(x) for x in raw_passed]

        if new_proc in _SKIP_CUSTOM_PROCS:
            return
        if new_proc in _KNOWN_CUSTOM_PROCS:
            fb_attr, def_lbl, mm, kind = _KNOWN_CUSTOM_PROCS[new_proc]
            target_attr = fb_attr or (passed[0] if passed else "")
            if target_attr:
                state.add_control(AEControl(attr=target_attr, label=def_lbl, map_mode=mm, kind=kind, custom_proc=new_proc))
            return

        # Introspect custom proc in the template file (then primary file if different)
        ctrls = _introspect_custom_proc(local_text, new_proc, passed)
        if not ctrls and local_text is not state.primary_text:
            ctrls = _introspect_custom_proc(state.primary_text, new_proc, passed)
        for c in ctrls:
            state.add_control(c)


def _walk_proc_body(body: str, mel_text: str, state: _AEBuilderState, depth: int = 0) -> None:
    if depth > 6:
        return

    for kind, content in _split_mel_blocks(body):
        if kind == "if":
            cond, then_body, else_body = content.split("\x00", 2)
            if "isLegacyViewportEnabled" in cond:
                continue
            _walk_proc_body(then_body, mel_text, state, depth=depth)
            # In fileOrMovieTemplate: `if ($fileType == "image") { ... } else { suppress... }`
            if "$fileType" not in cond and else_body:
                _walk_proc_body(else_body, mel_text, state, depth=depth)
            continue

        stmt = content.strip()
        if not stmt:
            continue

        # 1. editorTemplate ...
        if stmt.startswith("editorTemplate") and (len(stmt) == 14 or stmt[14].isspace()):
            _parse_editor_template(stmt, state, mel_text)
            continue

        # 2. AEaddRampControl ($nodeName + ".hue")
        if stmt.startswith("AEaddRampControl"):
            attr_name = _extract_attr_from_expr(stmt[len("AEaddRampControl") :].strip())
            if attr_name:
                state.add_control(AEControl(attr=attr_name, label="", kind="ramp"))
            continue

        # 3. rsEditorTemplate_* helpers
        if stmt.startswith("rsEditorTemplate_"):
            parsed_rs = _parse_rs_helper_call(stmt)
            if parsed_rs:
                fn_name, args = parsed_rs
                if fn_name == "rsEditorTemplate_Ramp" and args:
                    state.add_control(AEControl(attr=args[0], label="", kind="ramp"))
                elif len(args) >= 2 and args[0]:
                    attr_name, lbl = args[0], args[1]
                    if fn_name in _RS_NOMAP_HELPERS:
                        mm = "none"
                    elif fn_name in _RS_FILE_HELPERS:
                        mm = "file"
                    elif fn_name == "rsEditorTemplate_ColorSpace":
                        mm = "colorspace"
                    elif fn_name in _RS_CONNECTION_HELPERS:
                        mm = "bump" if ("bump" in attr_name.lower() or "normal" in attr_name.lower()) else "tex"
                    elif fn_name == "rsEditorTemplate_FloatMap":
                        mm = "tex"
                    else:
                        mm = ""
                    state.add_control(AEControl(attr=attr_name, label=lbl, map_mode=mm))
            continue

        # 4. Nested helper calls (`AElambertCommon $nodeName`, `fileOrMovieTemplate($nodeName, "image")`, ...)
        toks = _tokenize_mel_args(stmt)
        if not toks:
            continue
        m_fn = re.match(r"^([A-Za-z_]\w*)(?:\s*\(|$)", stmt)
        callee = m_fn.group(1) if m_fn else toks[0]
        if callee in _SKIP_HELPERS or callee in state.visited_procs:
            continue
        if not re.fullmatch(r"[A-Za-z_]\w*", callee):
            continue
        # Only inline template-style helpers (`AE*` or procs defined in this same .mel file)
        sub_info = _extract_proc_info(mel_text, callee)
        sub_text = mel_text
        if sub_info is None and callee.startswith("AE"):
            ext_path = _find_mel_file(callee)
            if ext_path:
                sub_text = _read_mel_file(ext_path)
                sub_info = _extract_proc_info(sub_text, callee)
        if sub_info is not None:
            state.visited_procs.add(callee)
            _walk_proc_body(sub_info[1], sub_text, state, depth=depth + 1)


def _collect_order_and_labels(
    items: list[AEControl | AESection],
    ordered: list[str],
    seen: set[str],
    labels: dict[str, str],
) -> None:
    for item in items:
        if isinstance(item, AESection):
            _collect_order_and_labels(item.items, ordered, seen, labels)
        elif item.attr:
            if item.attr not in seen:
                seen.add(item.attr)
                ordered.append(item.attr)
            if item.label and item.attr not in labels:
                labels[item.attr] = item.label


def get_ae_template(node_type: str) -> AETemplate | None:
    """Parse (and cache) Maya's official AE<node_type>Template.mel layout."""
    if not node_type:
        return None
    if node_type in _TEMPLATE_CACHE:
        return _TEMPLATE_CACHE[node_type]

    proc_name = f"AE{node_type}Template"
    mel_path = _find_mel_file(proc_name)
    if not mel_path:
        _TEMPLATE_CACHE[node_type] = None
        return None

    mel_text = _read_mel_file(mel_path)
    info = _extract_proc_info(mel_text, proc_name)
    if info is None:
        _TEMPLATE_CACHE[node_type] = None
        return None

    state = _AEBuilderState(mel_text)
    state.visited_procs.add(proc_name)
    _walk_proc_body(info[1], mel_text, state, depth=0)

    if not state.root_items:
        _TEMPLATE_CACHE[node_type] = None
        return None

    ordered: list[str] = []
    seen: set[str] = set()
    labels: dict[str, str] = {}
    _collect_order_and_labels(state.root_items, ordered, seen, labels)

    # Never mark an attribute as suppressed if a control for it was explicitly added
    suppressed = frozenset(a for a in state.suppressed if a not in state.added_attrs)
    tmpl = AETemplate(
        node_type=node_type,
        root_items=tuple(state.root_items),
        suppressed=suppressed,
        ordered_attrs=tuple(ordered),
        attr_labels=labels,
        source_path=mel_path,
    )
    _TEMPLATE_CACHE[node_type] = tmpl
    return tmpl


def get_ae_attr_order(node_type: str) -> dict[str, int]:
    """Return {attr_name: ae_rank} in exact Maya Attribute Editor top-to-bottom order."""
    tmpl = get_ae_template(node_type)
    if tmpl is None:
        return {}
    return {attr: idx for idx, attr in enumerate(tmpl.ordered_attrs)}


def get_ae_attr_labels(node_type: str) -> dict[str, str]:
    """Return {attr_name: ae_display_label} parsed from Maya's AE template."""
    tmpl = get_ae_template(node_type)
    return dict(tmpl.attr_labels) if tmpl is not None else {}
