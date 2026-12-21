"""Visual, intuitive Quick Inspector with prominent Texture replacement and grouped PBR sections."""

from __future__ import annotations

import os
import subprocess
from typing import Any, Callable

from .qt_compat import QAction, STORMVN_NODE_MIME, QtCore, QtGui, QtWidgets, exec_dialog, shiboken
from . import ae_template, maya_bridge, theme
from .node_catalog import NodeCatalog

# (attr_name, display_label, range_tuple_or_None, map_mode: "" | "tex" | "bump")
AttrSpec = tuple[str, str, tuple[float, float] | None, str]

# Cache: (path, mtime) -> (scaled_pixmap, orig_w, orig_h, avg_rgb)
_TEX_PREVIEW_CACHE: dict[tuple[str, float], tuple[QtGui.QPixmap, int, int, tuple[float, float, float]]] = {}


def evict_texture_cache(path: str = "") -> None:
    if not path:
        _TEX_PREVIEW_CACHE.clear()
        return
    for k in [key for key in list(_TEX_PREVIEW_CACHE.keys()) if key[0] == path]:
        _TEX_PREVIEW_CACHE.pop(k, None)


def _get_cached_texture_preview(
    path: str,
) -> tuple[QtGui.QPixmap, int, int, tuple[float, float, float]] | None:
    if not path or not os.path.isfile(path):
        return None
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0.0
    key = (path, mtime)
    if key in _TEX_PREVIEW_CACHE:
        return _TEX_PREVIEW_CACHE[key]
    img = QtGui.QImage(path)
    if img.isNull():
        return None
    w, h = img.width(), img.height()
    pix = QtGui.QPixmap.fromImage(
        img.scaled(220, 108, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
    )
    avg_c = img.scaled(1, 1, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation).pixelColor(0, 0)
    avg_rgb = (avg_c.redF(), avg_c.greenF(), avg_c.blueF())
    if len(_TEX_PREVIEW_CACHE) >= 64:
        _TEX_PREVIEW_CACHE.clear()
    entry = (pix, w, h, avg_rgb)
    _TEX_PREVIEW_CACHE[key] = entry
    return entry

MATERIAL_SECTIONS: dict[str, list[tuple[str, bool, list[AttrSpec]]]] = {
    "RedshiftStandardMaterial": [
        (
            "Base",
            True,
            [
                ("base_color", "Color", None, "tex"),
                ("base_color_weight", "Weight", (0.0, 1.0), "tex"),
                ("diffuse_model", "Diffuse Model", None, "none"),
                ("diffuse_roughness", "Diffuse Roughness", (0.0, 1.0), "tex"),
                ("metalness", "Metalness", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Reflection",
            True,
            [
                ("refl_color", "Color", None, "tex"),
                ("refl_weight", "Weight", (0.0, 1.0), "tex"),
                ("refl_roughness", "Roughness", (0.0, 1.0), "tex"),
                ("refl_ior", "IOR", (1.0, 3.0), "tex"),
                ("refl_aniso", "Anisotropy", (0.0, 1.0), "tex"),
                ("refl_aniso_rotation", "Rotation", (0.0, 1.0), "tex"),
                ("refl_samples", "Samples", (0.0, 512.0), "none"),
            ],
        ),
        (
            "Transmission",
            False,
            [
                ("refr_color", "Color", None, "tex"),
                ("refr_weight", "Weight", (0.0, 1.0), "tex"),
                ("refr_roughness", "Extra Roughness", (-1.0, 1.0), "tex"),
                ("refr_samples", "Samples", (0.0, 512.0), "none"),
                ("ss_depth", "Depth (cm)", (0.0, 10.0), "none"),
                ("ss_scatter_color", "Scatter Color", None, "tex"),
                ("ss_phase", "Scatter Anisotropy", (-1.0, 1.0), "none"),
                ("ss_samples", "Samples", (1.0, 512.0), "none"),
                ("refr_abbe", "Dispersion (Abbe)", (0.0, 70.0), "none"),
            ],
        ),
        (
            "Subsurface",
            False,
            [
                ("ms_color", "Color", None, "tex"),
                ("ms_amount", "Weight", (0.0, 1.0), "tex"),
                ("ms_radius", "Radius (cm)", None, "tex"),
                ("ms_radius_scale", "Scale", (0.0, 5.0), "tex"),
                ("ms_phase", "Anisotropy", (-1.0, 1.0), "none"),
                ("ms_mode", "Mode", None, "none"),
                ("ms_samples", "Samples", (1.0, 512.0), "none"),
                ("ms_include_mode", "Include Mode", None, "none"),
            ],
        ),
        (
            "Sheen",
            False,
            [
                ("sheen_color", "Color", None, "tex"),
                ("sheen_weight", "Weight", (0.0, 1.0), "tex"),
                ("sheen_roughness", "Roughness", (0.0, 1.0), "tex"),
                ("sheen_samples", "Samples", (0.0, 512.0), "none"),
            ],
        ),
        (
            "Thin Film",
            False,
            [
                ("thinfilm_ior", "IOR", (1.0, 3.0), "none"),
                ("thinfilm_thickness", "Thickness", (0.0, 1000.0), "tex"),
            ],
        ),
        (
            "Coat",
            False,
            [
                ("coat_color", "Color", None, "tex"),
                ("coat_weight", "Weight", (0.0, 1.0), "tex"),
                ("coat_roughness", "Roughness", (0.0, 1.0), "tex"),
                ("coat_ior", "IOR", (1.0, 3.0), "tex"),
                ("coat_aniso", "Anisotropy", (0.0, 1.0), "tex"),
                ("coat_aniso_rotation", "Rotation", (0.0, 1.0), "tex"),
                ("coat_samples", "Samples", (0.0, 512.0), "none"),
                ("coat_bump_input", "Bump Map", None, "bump"),
            ],
        ),
        (
            "Emission",
            False,
            [
                ("emission_color", "Color", None, "tex"),
                ("emission_weight", "Radiance", (0.0, 10.0), "tex"),
            ],
        ),
        (
            "Geometry",
            True,
            [
                ("opacity_color", "Opacity", None, "tex"),
                ("refr_thin_walled", "Thin Walled", None, "none"),
                ("bump_input", "Bump Map", None, "bump"),
                ("overall_color", "Overall Tint", None, "tex"),
                ("overallAffectsEmission", "Affects Emission", None, "none"),
            ],
        ),
        (
            "Optimizations",
            False,
            [
                ("depth_override", "Trace Depth Overrides", None, "none"),
                ("refl_depth", "Refl Trace Depth", (0.0, 16.0), "none"),
                ("refl_enablecutoff", "Refl Override Cut-off", None, "none"),
                ("refl_cutoff", "Refl Cut-off", (0.0, 1.0), "none"),
                ("refr_depth", "Refr Trace Depth", (0.0, 16.0), "none"),
                ("refr_enablecutoff", "Refr Override Cut-off", None, "none"),
                ("refr_cutoff", "Refr Cut-off", (0.0, 1.0), "none"),
                ("combined_depth", "Combined Trace Depth", (0.0, 16.0), "none"),
            ],
        ),
        (
            "Advanced",
            False,
            [
                ("diffuse_direct", "Diffuse Direct Scale", (0.0, 1.0), "none"),
                ("diffuse_indirect", "Diffuse Indirect Scale", (0.0, 1.0), "none"),
                ("refl_direct", "Refl Direct Scale", (0.0, 1.0), "none"),
                ("refl_indirect", "Refl Indirect Scale", (0.0, 1.0), "none"),
                ("refl_isGlossiness", "Refl Glossiness to Roughness", None, "none"),
                ("refl_endmode", "End Color", None, "none"),
                ("refr_direct", "Refr Direct Scale", (0.0, 1.0), "none"),
                ("shadow_affected_by_fresnel_mode", "Fresnel Affects Shadow", None, "none"),
                ("shadow_opacity", "Shadow Opacity", (-1.0, 1.0), "none"),
                ("refr_isGlossiness", "Refr Glossiness to Roughness", None, "none"),
                ("affects_alpha", "Opacity Affects Alpha", None, "none"),
                ("block_volumes", "Block Volumes In SSS", None, "none"),
                ("refr_legacy_light_sampling", "Legacy Light Sampling", None, "none"),
                ("sheen_direct", "Sheen Direct Scale", (0.0, 1.0), "none"),
                ("sheen_indirect", "Sheen Indirect Scale", (0.0, 1.0), "none"),
                ("sheen_isGlossiness", "Sheen Glossiness to Roughness", None, "none"),
                ("coat_direct", "Coat Direct Scale", (0.0, 1.0), "none"),
                ("coat_indirect", "Coat Indirect Scale", (0.0, 1.0), "none"),
                ("coat_isGlossiness", "Coat Glossiness to Roughness", None, "none"),
                ("refl_enableMultiScatterComp", "Microfacet Multi-Scatter Comp", None, "none"),
                ("anisotropy_orientation", "Surface Orientation", None, "none"),
                ("uvSet", "UV Set", None, "none"),
                ("rs_uv_context", "UV Context", None, "tex"),
            ],
        ),
    ],
    "RedshiftOpenPBRMaterial": [
        (
            "Base",
            True,
            [
                ("base_weight", "Weight", (0.0, 1.0), "tex"),
                ("base_color", "Color", None, "tex"),
                ("base_diffuse_roughness", "Diffuse Roughness", (0.0, 1.0), "tex"),
                ("base_metalness", "Metalness", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Specular",
            True,
            [
                ("specular_weight", "Weight", (0.0, 1.0), "tex"),
                ("specular_color", "Color", None, "tex"),
                ("specular_ior", "IOR", (1.0, 3.0), ""),
                ("specular_roughness", "Roughness", (0.0, 1.0), "tex"),
                ("specular_roughness_anisotropy", "Anisotropy", (0.0, 1.0), "tex"),
                ("geometry_tangent", "Anisotropy Tangent", None, "tex"),
            ],
        ),
        (
            "Transmission",
            False,
            [
                ("transmission_weight", "Weight", (0.0, 1.0), "tex"),
                ("transmission_color", "Color", None, "tex"),
                ("transmission_depth", "Depth", (0.0, 10.0), ""),
                ("transmission_scatter", "Scatter", None, ""),
                ("transmission_scatter_anisotropy", "Anisotropy", (-1.0, 1.0), ""),
                ("transmission_dispersion_scale", "Dispersion Weight", (0.0, 1.0), ""),
                ("transmission_dispersion_abbe_number", "Dispersion (Abbe)", (9.0, 91.0), ""),
            ],
        ),
        (
            "Subsurface",
            False,
            [
                ("subsurface_weight", "Weight", (0.0, 1.0), "tex"),
                ("subsurface_color", "Color", None, "tex"),
                ("subsurface_radius", "Radius", (0.0, 5.0), ""),
                ("subsurface_radius_scale", "Radius Scale", None, "tex"),
                ("subsurface_scatter_anisotropy", "Anisotropy", (-1.0, 1.0), ""),
            ],
        ),
        (
            "Fuzz",
            False,
            [
                ("fuzz_weight", "Weight", (0.0, 1.0), "tex"),
                ("fuzz_color", "Color", None, "tex"),
                ("fuzz_roughness", "Roughness", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Coat",
            False,
            [
                ("coat_weight", "Weight", (0.0, 1.0), "tex"),
                ("coat_color", "Color", None, "tex"),
                ("coat_darkening", "Darkening", (0.0, 1.0), ""),
                ("coat_ior", "IOR", (1.0, 3.0), ""),
                ("coat_roughness", "Roughness", (0.0, 1.0), "tex"),
                ("coat_roughness_anisotropy", "Anisotropy", (0.0, 1.0), ""),
                ("geometry_coat_tangent", "Anisotropy Tangent", None, "tex"),
                ("geometry_coat_normal", "Bump Map", None, "bump"),
            ],
        ),
        (
            "Thin Film",
            False,
            [
                ("thin_film_weight", "Weight", (0.0, 1.0), "tex"),
                ("thin_film_thickness", "Thickness", (0.0, 1000.0), "tex"),
                ("thin_film_ior", "IOR", (1.0, 3.0), ""),
            ],
        ),
        (
            "Emission",
            False,
            [
                ("emission_luminance", "Luminance", (0.0, 10.0), "tex"),
                ("emission_color", "Color", None, "tex"),
            ],
        ),
        (
            "Geometry",
            True,
            [
                ("geometry_thin_walled", "Thin Walled", None, "none"),
                ("geometry_opacity", "Opacity", None, "tex"),
                ("geometry_normal", "Bump Map", None, "bump"),
            ],
        ),
        (
            "Redshift Optimizations",
            False,
            [
                ("rs_depth_override", "Trace Depth Overrides", None, "none"),
                ("rs_specular_depth", "Refl Trace Depth", (0.0, 16.0), "none"),
                ("rs_specular_enablecutoff", "Refl Override Cut-off", None, "none"),
                ("rs_specular_cutoff", "Refl Cut-off", (0.0, 1.0), "none"),
                ("rs_transmission_depth", "Refr Trace Depth", (0.0, 16.0), "none"),
                ("rs_transmission_enablecutoff", "Refr Override Cut-off", None, "none"),
                ("rs_transmission_cutoff", "Refr Cut-off", (0.0, 1.0), "none"),
                ("rs_combined_depth", "Combined Trace Depth", (0.0, 16.0), "none"),
            ],
        ),
        (
            "Redshift Advanced",
            False,
            [
                ("rs_base_diffuse_direct", "Diffuse Direct Scale", (0.0, 1.0), "none"),
                ("rs_base_diffuse_indirect", "Diffuse Indirect Scale", (0.0, 1.0), "none"),
                ("rs_specular_direct", "Refl Direct Scale", (0.0, 1.0), "none"),
                ("rs_specular_indirect", "Refl Indirect Scale", (0.0, 1.0), "none"),
                ("rs_specular_endmode", "End Color", None, "none"),
                ("rs_specular_samples", "Refl Samples", (0.0, 512.0), "none"),
                ("rs_transmission_direct", "Refr Direct Scale", (0.0, 1.0), "none"),
                ("rs_shadow_affected_by_fresnel_mode", "Fresnel Affects Shadow", None, "none"),
                ("rs_shadow_opacity", "Shadow Opacity", (-1.0, 1.0), "none"),
                ("rs_transmission_affects_alpha", "Opacity Affects Alpha", None, "none"),
                ("rs_transmission_block_volumes", "Block Volumes In SSS", None, "none"),
                ("rs_transmission_samples", "Refr Samples", (0.0, 512.0), "none"),
                ("rs_transmission_scatter_samples", "Scatter Samples", (1.0, 512.0), "none"),
                ("rs_subsurface_mode", "SSS Mode", None, "none"),
                ("rs_subsurface_samples", "SSS Samples", (1.0, 512.0), "none"),
                ("rs_subsurface_include_mode", "SSS Include Mode", None, "none"),
                ("rs_fuzz_direct", "Fuzz Direct Scale", (0.0, 1.0), "none"),
                ("rs_fuzz_indirect", "Fuzz Indirect Scale", (0.0, 1.0), "none"),
                ("rs_fuzz_samples", "Fuzz Samples", (0.0, 512.0), "none"),
                ("rs_coat_direct", "Coat Direct Scale", (0.0, 1.0), "none"),
                ("rs_coat_indirect", "Coat Indirect Scale", (0.0, 1.0), "none"),
                ("rs_coat_samples", "Coat Samples", (0.0, 512.0), "none"),
                ("rs_uv_context", "UV Context", None, "tex"),
            ],
        ),
    ],
    "RedshiftMaterial": [
        (
            "Diffuse",
            True,
            [
                ("diffuse_color", "Color", None, "tex"),
                ("diffuse_weight", "Weight", (0.0, 1.0), "tex"),
                ("diffuse_roughness", "Roughness", (0.0, 1.0), "tex"),
                ("transl_color", "Translucency Color", None, "tex"),
                ("transl_weight", "Translucency Weight", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Reflection",
            True,
            [
                ("refl_color", "Color", None, "tex"),
                ("refl_weight", "Weight", (0.0, 1.0), "tex"),
                ("refl_roughness", "Roughness", (0.0, 1.0), "tex"),
                ("refl_samples", "Samples", (0.0, 512.0), "none"),
                ("refl_brdf", "BRDF", None, "none"),
                ("refl_metalness", "Metalness", (0.0, 1.0), "tex"),
                ("refl_aniso", "Anisotropy", (0.0, 1.0), "tex"),
                ("refl_aniso_rotation", "Rotation", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Sheen",
            False,
            [
                ("sheen_color", "Color", None, "tex"),
                ("sheen_weight", "Weight", (0.0, 1.0), "tex"),
                ("sheen_roughness", "Roughness", (0.0, 1.0), "tex"),
                ("sheen_samples", "Samples", (0.0, 512.0), "none"),
            ],
        ),
        (
            "Refraction/Transmission",
            False,
            [
                ("refr_color", "Color", None, "tex"),
                ("refr_weight", "Weight", (0.0, 1.0), "tex"),
                ("refr_roughness", "Roughness", (0.0, 1.0), "tex"),
                ("refr_samples", "Samples", (0.0, 512.0), "none"),
                ("refr_ior", "IOR", (1.0, 3.0), ""),
                ("refr_use_base_IOR", "Link to Reflection", None, "none"),
                ("refr_abbe", "Dispersion", (0.0, 70.0), "none"),
                ("refr_thin_walled", "Thin Walled", None, "none"),
                ("ss_scatter_coeff", "Scatter Coeff", None, "tex"),
                ("ss_amount", "Scatter Scale", (0.0, 5.0), ""),
                ("ss_phase", "Phase", (-1.0, 1.0), "none"),
                ("ss_samples", "SSS Samples", (1.0, 512.0), "none"),
            ],
        ),
        (
            "Sub-Surface Multiple Scattering",
            False,
            [
                ("ms_amount", "Amount", (0.0, 1.0), "tex"),
                ("ms_radius_scale", "Radius Scale (cm)", (0.0, 5.0), "none"),
                ("ms_mode", "Mode", None, "none"),
                ("ms_samples", "Samples", (1.0, 512.0), "none"),
                ("ms_include_mode", "Include Mode", None, "none"),
                ("ms_color0", "Layer 1 Color", None, "tex"),
                ("ms_weight0", "Layer 1 Weight", (0.0, 1.0), "tex"),
                ("ms_radius0", "Layer 1 Radius", (0.0, 10.0), "tex"),
                ("ms_color1", "Layer 2 Color", None, "tex"),
                ("ms_weight1", "Layer 2 Weight", (0.0, 1.0), "tex"),
                ("ms_radius1", "Layer 2 Radius", (0.0, 10.0), "tex"),
                ("ms_color2", "Layer 3 Color", None, "tex"),
                ("ms_weight2", "Layer 3 Weight", (0.0, 1.0), "tex"),
                ("ms_radius2", "Layer 3 Radius", (0.0, 10.0), "tex"),
            ],
        ),
        (
            "Coating",
            False,
            [
                ("coat_color", "Color", None, "tex"),
                ("coat_weight", "Weight", (0.0, 1.0), "tex"),
                ("coat_roughness", "Roughness", (0.0, 1.0), "tex"),
                ("coat_samples", "Samples", (0.0, 512.0), "none"),
                ("coat_brdf", "BRDF", None, "none"),
                ("coat_transmittance", "Transmittance", None, "tex"),
                ("coat_thickness", "Thickness", (0.0, 10.0), "tex"),
                ("coat_bump_input", "Bump Map", None, "bump"),
            ],
        ),
        (
            "Overall",
            True,
            [
                ("overall_color", "Overall Tint", None, "tex"),
                ("opacity_color", "Opacity", None, "tex"),
                ("emission_color", "Emission", None, "tex"),
                ("emission_weight", "Radiance", (0.0, 10.0), "tex"),
                ("bump_input", "Bump Map", None, "bump"),
            ],
        ),
        (
            "Optimizations",
            False,
            [
                ("depth_override", "Trace Depth Overrides", None, "none"),
                ("refl_depth", "Refl Depth", (0.0, 16.0), "none"),
                ("refl_enablecutoff", "Refl Cut-off Enable", None, "none"),
                ("refl_cutoff", "Refl Cut-off", (0.0, 1.0), "none"),
                ("skip_inside_refl", "Cull Dim Internal Refl", None, "none"),
                ("refr_depth", "Refr Depth", (0.0, 16.0), "none"),
                ("refr_enablecutoff", "Refr Cut-off Enable", None, "none"),
                ("refr_cutoff", "Refr Cut-off", (0.0, 1.0), "none"),
                ("combined_depth", "Combined Trace Depth", (0.0, 16.0), "none"),
            ],
        ),
        (
            "Advanced",
            False,
            [
                ("diffuse_direct", "Diffuse Direct", (0.0, 1.0), "none"),
                ("diffuse_indirect", "Diffuse Indirect", (0.0, 1.0), "none"),
                ("refl_direct", "Refl Direct", (0.0, 1.0), "none"),
                ("refl_indirect", "Refl Indirect", (0.0, 1.0), "none"),
                ("refl_isGlossiness", "Refl Glossiness to Roughness", None, "none"),
                ("coat_direct", "Coat Direct", (0.0, 1.0), "none"),
                ("coat_indirect", "Coat Indirect", (0.0, 1.0), "none"),
                ("coat_isGlossiness", "Coat Glossiness to Roughness", None, "none"),
                ("sheen_direct", "Sheen Direct", (0.0, 1.0), "none"),
                ("sheen_indirect", "Sheen Indirect", (0.0, 1.0), "none"),
                ("rs_uv_context", "UV Context", None, "tex"),
            ],
        ),
    ],
    "aiStandardSurface": [
        (
            "Base",
            True,
            [
                ("base", "Weight", (0.0, 1.0), "tex"),
                ("baseColor", "Color", None, "tex"),
                ("diffuseRoughness", "Diffuse Roughness", (0.0, 1.0), "tex"),
                ("metalness", "Metalness", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Specular",
            True,
            [
                ("specular", "Weight", (0.0, 1.0), "tex"),
                ("specularColor", "Color", None, "tex"),
                ("specularRoughness", "Roughness", (0.0, 1.0), "tex"),
                ("specularIOR", "IOR", (1.0, 3.0), ""),
                ("specularAnisotropy", "Anisotropy", (0.0, 1.0), "tex"),
                ("specularRotation", "Rotation", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Transmission",
            False,
            [
                ("transmission", "Weight", (0.0, 1.0), "tex"),
                ("transmissionColor", "Color", None, "tex"),
                ("transmissionDepth", "Depth", (0.0, 10.0), ""),
                ("transmissionScatter", "Scatter", None, ""),
                ("transmissionScatterAnisotropy", "Scatter Aniso", (-1.0, 1.0), ""),
                ("transmissionDispersion", "Dispersion", (0.0, 100.0), ""),
                ("transmissionExtraRoughness", "Extra Roughness", (-1.0, 1.0), ""),
            ],
        ),
        (
            "Subsurface",
            False,
            [
                ("subsurface", "Weight", (0.0, 1.0), "tex"),
                ("subsurfaceColor", "Color", None, "tex"),
                ("subsurfaceRadius", "Radius", None, "tex"),
                ("subsurfaceScale", "Scale", (0.0, 5.0), ""),
                ("subsurfaceAnisotropy", "Anisotropy", (-1.0, 1.0), ""),
                ("subsurfaceType", "Type", None, ""),
            ],
        ),
        (
            "Coat",
            False,
            [
                ("coat", "Weight", (0.0, 1.0), "tex"),
                ("coatColor", "Color", None, "tex"),
                ("coatRoughness", "Roughness", (0.0, 1.0), "tex"),
                ("coatIOR", "IOR", (1.0, 3.0), ""),
                ("coatAnisotropy", "Anisotropy", (0.0, 1.0), ""),
                ("coatRotation", "Rotation", (0.0, 1.0), ""),
                ("coatNormal", "Normal", None, "bump"),
            ],
        ),
        (
            "Sheen",
            False,
            [
                ("sheen", "Weight", (0.0, 1.0), "tex"),
                ("sheenColor", "Color", None, "tex"),
                ("sheenRoughness", "Roughness", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Emission",
            False,
            [
                ("emission", "Weight", (0.0, 10.0), "tex"),
                ("emissionColor", "Color", None, "tex"),
            ],
        ),
        (
            "Thin Film",
            False,
            [
                ("thinFilmThickness", "Thickness", (0.0, 2000.0), "tex"),
                ("thinFilmIOR", "IOR", (1.0, 3.0), ""),
            ],
        ),
        (
            "Geometry",
            True,
            [
                ("thinWalled", "Thin Walled", None, ""),
                ("opacity", "Opacity", None, "tex"),
                ("normalCamera", "Bump / Normal", None, "bump"),
            ],
        ),
    ],
    "openPBRSurface": [
        (
            "Base",
            True,
            [
                ("baseWeight", "Weight", (0.0, 1.0), "tex"),
                ("baseColor", "Color", None, "tex"),
                ("baseDiffuseRoughness", "Diffuse Roughness", (0.0, 1.0), "tex"),
                ("baseMetalness", "Metalness", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Specular",
            True,
            [
                ("specularWeight", "Weight", (0.0, 1.0), "tex"),
                ("specularColor", "Color", None, "tex"),
                ("specularIOR", "IOR", (1.0, 3.0), ""),
                ("specularRoughness", "Roughness", (0.0, 1.0), "tex"),
                ("specularRoughnessAnisotropy", "Anisotropy", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Transmission",
            False,
            [
                ("transmissionWeight", "Weight", (0.0, 1.0), "tex"),
                ("transmissionColor", "Color", None, "tex"),
                ("transmissionDepth", "Depth", (0.0, 1.0), ""),
                ("transmissionScatter", "Scatter", None, ""),
                ("transmissionScatterAnisotropy", "Scatter Aniso", (-1.0, 1.0), ""),
                ("transmissionDispersionScale", "Dispersion Scale", (0.0, 1.0), ""),
                ("transmissionDispersionAbbeNumber", "Abbe Number", (9.0, 91.0), ""),
            ],
        ),
        (
            "Subsurface",
            False,
            [
                ("subsurfaceWeight", "Weight", (0.0, 1.0), "tex"),
                ("subsurfaceColor", "Color", None, "tex"),
                ("subsurfaceRadius", "Radius", (0.0, 1.0), ""),
                ("subsurfaceRadiusScale", "Radius Scale", None, "tex"),
                ("subsurfaceScatterAnisotropy", "Anisotropy", (-1.0, 1.0), ""),
            ],
        ),
        (
            "Fuzz",
            False,
            [
                ("fuzzWeight", "Weight", (0.0, 1.0), "tex"),
                ("fuzzColor", "Color", None, "tex"),
                ("fuzzRoughness", "Roughness", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Coat",
            False,
            [
                ("coatWeight", "Weight", (0.0, 1.0), "tex"),
                ("coatColor", "Color", None, "tex"),
                ("coatDarkening", "Darkening", (0.0, 1.0), ""),
                ("coatIOR", "IOR", (1.0, 3.0), ""),
                ("coatRoughness", "Roughness", (0.0, 1.0), "tex"),
                ("coatRoughnessAnisotropy", "Anisotropy", (0.0, 1.0), ""),
                ("geometryCoatNormal", "Coat Normal", None, "bump"),
            ],
        ),
        (
            "Thin Film",
            False,
            [
                ("thinFilmWeight", "Weight", (0.0, 1.0), "tex"),
                ("thinFilmThickness", "Thickness", (0.0, 1.0), "tex"),
                ("thinFilmIOR", "IOR", (1.0, 3.0), ""),
            ],
        ),
        (
            "Emission",
            False,
            [
                ("emissionLuminance", "Luminance", (0.0, 100.0), "tex"),
                ("emissionColor", "Color", None, "tex"),
            ],
        ),
        (
            "Geometry",
            True,
            [
                ("geometryThinWalled", "Thin Walled", None, ""),
                ("geometryOpacity", "Opacity", (0.0, 1.0), "tex"),
                ("normalCamera", "Bump / Normal", None, "bump"),
            ],
        ),
    ],
    "standardSurface": [
        (
            "Base",
            True,
            [
                ("base", "Weight", (0.0, 1.0), "tex"),
                ("baseColor", "Color", None, "tex"),
                ("diffuseRoughness", "Diffuse Roughness", (0.0, 1.0), "tex"),
                ("metalness", "Metalness", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Specular",
            True,
            [
                ("specular", "Weight", (0.0, 1.0), "tex"),
                ("specularColor", "Color", None, "tex"),
                ("specularRoughness", "Roughness", (0.0, 1.0), "tex"),
                ("specularIOR", "IOR", (1.0, 3.0), ""),
                ("specularAnisotropy", "Anisotropy", (0.0, 1.0), "tex"),
                ("specularRotation", "Rotation", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Transmission",
            False,
            [
                ("transmission", "Weight", (0.0, 1.0), "tex"),
                ("transmissionColor", "Color", None, "tex"),
                ("transmissionDepth", "Depth", (0.0, 10.0), ""),
                ("transmissionScatter", "Scatter", None, ""),
                ("transmissionScatterAnisotropy", "Scatter Aniso", (-1.0, 1.0), ""),
                ("transmissionDispersion", "Dispersion", (0.0, 100.0), ""),
                ("transmissionExtraRoughness", "Extra Roughness", (-1.0, 1.0), ""),
            ],
        ),
        (
            "Subsurface",
            False,
            [
                ("subsurface", "Weight", (0.0, 1.0), "tex"),
                ("subsurfaceColor", "Color", None, "tex"),
                ("subsurfaceRadius", "Radius", None, "tex"),
                ("subsurfaceScale", "Scale", (0.0, 5.0), ""),
                ("subsurfaceAnisotropy", "Anisotropy", (-1.0, 1.0), ""),
            ],
        ),
        (
            "Coat",
            False,
            [
                ("coat", "Weight", (0.0, 1.0), "tex"),
                ("coatColor", "Color", None, "tex"),
                ("coatRoughness", "Roughness", (0.0, 1.0), "tex"),
                ("coatIOR", "IOR", (1.0, 3.0), ""),
                ("coatAnisotropy", "Anisotropy", (0.0, 1.0), ""),
                ("coatRotation", "Rotation", (0.0, 1.0), ""),
                ("coatNormal", "Normal", None, "bump"),
            ],
        ),
        (
            "Sheen",
            False,
            [
                ("sheen", "Weight", (0.0, 1.0), "tex"),
                ("sheenColor", "Color", None, "tex"),
                ("sheenRoughness", "Roughness", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Emission",
            False,
            [
                ("emission", "Weight", (0.0, 10.0), "tex"),
                ("emissionColor", "Color", None, "tex"),
            ],
        ),
        (
            "Thin Film",
            False,
            [
                ("thinFilmThickness", "Thickness", (0.0, 2000.0), "tex"),
                ("thinFilmIOR", "IOR", (1.0, 3.0), ""),
            ],
        ),
        (
            "Geometry",
            True,
            [
                ("thinWalled", "Thin Walled", None, ""),
                ("opacity", "Opacity", None, "tex"),
                ("normalCamera", "Bump / Normal", None, "bump"),
            ],
        ),
    ],
    "VRayMtl": [
        (
            "Base",
            True,
            [
                ("color", "Diffuse Color", None, "tex"),
                ("diffuseColorAmount", "Amount", (0.0, 1.0), "tex"),
                ("roughnessAmount", "Roughness", (0.0, 1.0), "tex"),
                ("metalness", "Metalness", (0.0, 1.0), "tex"),
            ],
        ),
        (
            "Reflection",
            True,
            [
                ("reflectionColor", "Color", None, "tex"),
                ("reflectionColorAmount", "Amount", (0.0, 1.0), "tex"),
                ("reflectionGlossiness", "Glossiness", (0.0, 1.0), "tex"),
                ("refractionIOR", "IOR", (1.0, 3.0), ""),
                ("anisotropy", "Anisotropy", (-1.0, 1.0), "tex"),
                ("anisotropyRotation", "Rotation", (0.0, 360.0), ""),
            ],
        ),
        (
            "Refraction",
            False,
            [
                ("refractionColor", "Color", None, "tex"),
                ("refractionColorAmount", "Amount", (0.0, 1.0), "tex"),
                ("refractionGlossiness", "Glossiness", (0.0, 1.0), "tex"),
                ("dispersionOn", "Dispersion", None, ""),
                ("dispersionAbbe", "Abbe Number", (1.0, 100.0), ""),
            ],
        ),
        (
            "Coat",
            False,
            [
                ("coatColor", "Color", None, "tex"),
                ("coatAmount", "Amount", (0.0, 1.0), "tex"),
                ("coatGlossiness", "Glossiness", (0.0, 1.0), "tex"),
                ("coatIOR", "IOR", (1.0, 3.0), ""),
            ],
        ),
        (
            "Sheen & Emission",
            False,
            [
                ("sheenColor", "Sheen Color", None, "tex"),
                ("sheenGlossiness", "Sheen Gloss", (0.0, 1.0), "tex"),
                ("illumColor", "Self-Illumination", None, "tex"),
            ],
        ),
        (
            "Geometry",
            True,
            [
                ("opacityMap", "Opacity", None, "tex"),
                ("bumpMap", "Bump / Normal", None, "bump"),
            ],
        ),
    ],
}

INSPECTOR_EXTRA_ATTRS: dict[str, list[str]] = {
    "file": ["exposure", "colorGain", "colorOffset", "invert", "alphaIsLuminance"],
    "RedshiftNormalMap": ["scale", "flipY", "unbiasedNormalMap"],
    "RedshiftBumpMap": ["input", "scale", "inputType", "flipY"],
    "RedshiftMaxonNoise": ["noise_type", "color1", "color2", "coord_scale_global", "octaves", "brightness", "contrast"],
    "RedshiftColorCorrection": ["input", "gamma", "contrast", "hue", "saturation", "level", "updatedMode"],
    "ramp": ["type", "interpolation", "noise", "noiseFreq", "uWave", "vWave", "colorGain", "colorOffset"],
    "remapValue": ["inputValue", "inputMin", "inputMax", "outputMin", "outputMax"],
    "remapHsv": ["color", "inputMin", "inputMax", "outputMin", "outputMax"],
    "remapColor": ["color", "inputMin", "inputMax", "outputMin", "outputMax"],
    "setRange": ["value", "min", "max", "oldMin", "oldMax"],
    "clamp": ["input", "min", "max"],
    "blendColors": ["blender", "color1", "color2"],
    "reverse": ["input"],
    "condition": ["operation", "firstTerm", "secondTerm", "colorIfTrue", "colorIfFalse"],
}

MAYA_SLIDER_QSS = """
QSlider::groove:horizontal {
    height: 4px;
    background: #262626;
    border: 1px solid #3C3C3C;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: #6D6D6D;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #AEAEAE;
    border: 1px solid #242424;
    width: 8px;
    height: 14px;
    margin: -6px 0;
    border-radius: 2px;
}
QSlider::handle:horizontal:hover {
    background: #DCDCDC;
}
QSlider::handle:horizontal:pressed {
    background: #FFFFFF;
}
"""

_CONTROL_FIELD_QSS = (
    "QDoubleSpinBox, QSpinBox, QLineEdit { "
    "background-color: #2A2A2A; color: #EBEBEB; border: 1px solid #525252; "
    "border-radius: 2px; padding: 1px 4px; font-size: 12px; }"
    "QDoubleSpinBox:focus, QSpinBox:focus, QLineEdit:focus { border-color: #888888; }"
)

_CHECKBOX_QSS = (
    "QCheckBox { background: transparent; border: none; spacing: 4px; }"
    "QCheckBox::indicator { width: 13px; height: 13px; border: 1px solid #6E6E6E; "
    "background-color: #2A2A2A; border-radius: 2px; }"
    "QCheckBox::indicator:hover { border-color: #9A9A9A; }"
    "QCheckBox::indicator:checked { background-color: #5FA2D6; border-color: #84BEF0; }"
)


class _NoWheelFilter(QtCore.QObject):
    """Prevent mouse-wheel scrolling in the Inspector from mutating unfocused controls."""

    def eventFilter(self, obj: QtCore.QObject, ev: QtCore.QEvent) -> bool:
        if ev.type() == QtCore.QEvent.Wheel:
            ev.ignore()
            return True
        return False


class _MayaSlider(QtWidgets.QSlider):
    """Calm Maya-style horizontal slider with groove click-to-jump and wheel-scroll protection."""

    def __init__(self, parent=None) -> None:
        super().__init__(QtCore.Qt.Horizontal, parent)
        self.setStyleSheet(MAYA_SLIDER_QSS)
        self.setFixedHeight(18)

    def wheelEvent(self, event: QtGui.QWheelEvent) -> None:
        event.ignore()

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.LeftButton and self.width() > 8:
            pos_x = event.position().x() if hasattr(event, "position") else float(event.pos().x())
            ratio = max(0.0, min(1.0, (pos_x - 4.0) / float(self.width() - 8)))
            val = self.minimum() + int(round(ratio * (self.maximum() - self.minimum())))
            self.setValue(val)
        super().mousePressEvent(event)


class _RampGradientCanvas(QtWidgets.QWidget):
    """Interactive multi-stop gradient bar with draggable triangular color handles."""

    stop_selected = QtCore.Signal(int)
    stop_moved = QtCore.Signal(int, float)
    stop_added = QtCore.Signal(float)
    stop_double_clicked = QtCore.Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(54)
        self.entries: list[dict[str, Any]] = []
        self.selected_idx: int = -1
        self._dragging_idx: int = -1

    def _bar_rect(self) -> QtCore.QRectF:
        return QtCore.QRectF(8.0, 4.0, max(20.0, self.width() - 16.0), 30.0)

    def _x_to_pos(self, x: float) -> float:
        r = self._bar_rect()
        return max(0.0, min(1.0, (x - r.left()) / max(1.0, r.width())))

    def _pos_to_x(self, pos: float) -> float:
        r = self._bar_rect()
        return r.left() + max(0.0, min(1.0, pos)) * r.width()

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        bar = self._bar_rect()

        grad = QtGui.QLinearGradient(bar.left(), 0.0, bar.right(), 0.0)
        if self.entries:
            for e in self.entries:
                c = e["color"]
                grad.setColorAt(
                    max(0.0, min(1.0, float(e["pos"]))),
                    QtGui.QColor.fromRgbF(
                        max(0.0, min(1.0, float(c[0]))),
                        max(0.0, min(1.0, float(c[1]))),
                        max(0.0, min(1.0, float(c[2]))),
                    ),
                )
        else:
            grad.setColorAt(0.0, QtGui.QColor(0, 0, 0))
            grad.setColorAt(1.0, QtGui.QColor(255, 255, 255))

        painter.setPen(QtGui.QPen(QtGui.QColor("#666666"), 1.0))
        painter.setBrush(grad)
        painter.drawRoundedRect(bar, 4.0, 4.0)

        # Draw stop handles under the bar
        top_y = bar.bottom() + 2.0
        for e in self.entries:
            idx = e["idx"]
            x = self._pos_to_x(float(e["pos"]))
            c = e["color"]
            col = QtGui.QColor.fromRgbF(
                max(0.0, min(1.0, float(c[0]))),
                max(0.0, min(1.0, float(c[1]))),
                max(0.0, min(1.0, float(c[2]))),
            )
            poly = QtGui.QPolygonF(
                [
                    QtCore.QPointF(x, top_y),
                    QtCore.QPointF(x - 6.0, top_y + 11.0),
                    QtCore.QPointF(x + 6.0, top_y + 11.0),
                ]
            )
            is_sel = idx == self.selected_idx
            painter.setPen(QtGui.QPen(QtGui.QColor("#66C2FF" if is_sel else "#2A2A2A"), 1.6 if is_sel else 1.0))
            painter.setBrush(col)
            painter.drawPolygon(poly)

    def _hit_stop(self, pt: QtCore.QPointF) -> int:
        best_idx = -1
        best_dist = 10.0
        for e in self.entries:
            x = self._pos_to_x(float(e["pos"]))
            d = abs(pt.x() - x)
            if d < best_dist and pt.y() >= 26.0:
                best_dist = d
                best_idx = e["idx"]
        return best_idx

    def mousePressEvent(self, event) -> None:
        if event.button() == QtCore.Qt.LeftButton:
            pt = event.position() if hasattr(event, "position") else QtCore.QPointF(event.pos())
            hit = self._hit_stop(pt)
            if hit != -1:
                self.selected_idx = hit
                self._dragging_idx = hit
                self.stop_selected.emit(hit)
                self.update()
            elif self._bar_rect().adjusted(-4, -4, 4, 4).contains(pt):
                self.stop_added.emit(self._x_to_pos(pt.x()))

    def mouseMoveEvent(self, event) -> None:
        if self._dragging_idx != -1:
            pt = event.position() if hasattr(event, "position") else QtCore.QPointF(event.pos())
            new_pos = self._x_to_pos(pt.x())
            for e in self.entries:
                if e["idx"] == self._dragging_idx:
                    e["pos"] = new_pos
                    break
            self.entries.sort(key=lambda item: item["pos"])
            self.update()
            self.stop_moved.emit(self._dragging_idx, new_pos)

    def mouseReleaseEvent(self, event) -> None:
        self._dragging_idx = -1

    def mouseDoubleClickEvent(self, event) -> None:
        pt = event.position() if hasattr(event, "position") else QtCore.QPointF(event.pos())
        hit = self._hit_stop(pt)
        if hit != -1:
            self.stop_double_clicked.emit(hit)


class _RampEditorWidget(QtWidgets.QFrame):
    """Visual color gradient ramp editor card embedded in the Inspector."""

    ramp_changed = QtCore.Signal(str)

    def __init__(
        self,
        node_name: str,
        attr: str = "colorEntryList",
        pos_attr: str = "position",
        col_attr: str = "color",
        interp_attr: str = "",
        title: str = "Ramp Gradient  (Click bar to add, Drag stop, Double-click color)",
        wheel_filter: QtCore.QObject | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.node_name = node_name
        self._attr = attr
        self._pos_attr = pos_attr
        self._col_attr = col_attr
        self._interp_attr = interp_attr
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Minimum)
        self.setStyleSheet("QFrame { background-color: #464646; border: 1px solid #636363; border-radius: 6px; }")

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 7, 8, 7)
        lay.setSpacing(6)

        hdr = QtWidgets.QLabel(title)
        hdr.setStyleSheet("color: #E0E0E0; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        hdr.setWordWrap(True)
        lay.addWidget(hdr)

        self._canvas = _RampGradientCanvas()
        self._canvas.stop_selected.connect(self._on_stop_selected)
        self._canvas.stop_moved.connect(self._on_stop_moved)
        self._canvas.stop_added.connect(self._on_stop_added)
        self._canvas.stop_double_clicked.connect(self._edit_stop_color)
        lay.addWidget(self._canvas)

        ctrl = QtWidgets.QHBoxLayout()
        ctrl.setSpacing(5)

        pos_lbl = QtWidgets.QLabel("Pos")
        pos_lbl.setStyleSheet("color: #C8C8C8; font-size: 11px; border: none; background: transparent;")
        ctrl.addWidget(pos_lbl)

        self._pos_spin = QtWidgets.QDoubleSpinBox()
        self._pos_spin.setFixedHeight(23)
        self._pos_spin.setRange(0.0, 1.0)
        self._pos_spin.setSingleStep(0.02)
        self._pos_spin.setDecimals(3)
        if wheel_filter is not None:
            self._pos_spin.installEventFilter(wheel_filter)
        self._pos_spin.valueChanged.connect(self._on_pos_spin_changed)
        ctrl.addWidget(self._pos_spin, 1)

        self._color_btn = QtWidgets.QPushButton("Color")
        self._color_btn.setFixedHeight(23)
        self._color_btn.clicked.connect(lambda: self._edit_stop_color(self._canvas.selected_idx))
        ctrl.addWidget(self._color_btn, 1)

        self._del_btn = QtWidgets.QPushButton("Del")
        self._del_btn.setFixedSize(36, 23)
        self._del_btn.setStyleSheet("padding: 0px;")
        self._del_btn.clicked.connect(self._delete_selected_stop)
        ctrl.addWidget(self._del_btn)
        lay.addLayout(ctrl)

        self._interp_combo: QtWidgets.QComboBox | None = None
        if self._interp_attr:
            row2 = QtWidgets.QHBoxLayout()
            row2.setSpacing(5)
            ilbl = QtWidgets.QLabel("Interpolation")
            ilbl.setStyleSheet("color: #C8C8C8; font-size: 11px; border: none; background: transparent;")
            row2.addWidget(ilbl)
            cb = QtWidgets.QComboBox()
            cb.setFixedHeight(23)
            cb.addItems(["None", "Linear", "Smooth", "Spline"])
            if wheel_filter is not None:
                cb.installEventFilter(wheel_filter)
            cb.currentIndexChanged.connect(self._on_interp_changed)
            row2.addWidget(cb, 1)
            self._interp_combo = cb
            lay.addLayout(row2)

        self.reload()

    def reload(self) -> None:
        entries = maya_bridge.get_color_ramp_entries(
            self.node_name,
            attr=self._attr,
            pos_attr=self._pos_attr,
            col_attr=self._col_attr,
            interp_attr=self._interp_attr,
        )
        self._canvas.entries = entries
        if entries and not any(e["idx"] == self._canvas.selected_idx for e in entries):
            self._canvas.selected_idx = entries[0]["idx"]
        self._canvas.update()
        self._sync_controls()

    def _current_entry(self) -> dict[str, Any] | None:
        for e in self._canvas.entries:
            if e["idx"] == self._canvas.selected_idx:
                return e
        return None

    def _sync_controls(self) -> None:
        cur = self._current_entry()
        if cur is None:
            return
        self._pos_spin.blockSignals(True)
        self._pos_spin.setValue(float(cur["pos"]))
        self._pos_spin.blockSignals(False)
        if self._interp_combo is not None:
            self._interp_combo.blockSignals(True)
            self._interp_combo.setCurrentIndex(max(0, min(3, int(cur.get("interp", 1)))))
            self._interp_combo.blockSignals(False)
        rgb = cur["color"]
        self._color_btn.setStyleSheet(
            f"background-color: rgb({int(rgb[0]*255)}, {int(rgb[1]*255)}, {int(rgb[2]*255)}); "
            f"color: {'#111' if sum(rgb) > 1.55 else '#FFF'}; font-weight: 600; border: 1px solid #6E6E6E; padding: 1px 6px;"
        )
        self._del_btn.setEnabled(len(self._canvas.entries) > 2)

    def _on_stop_selected(self, idx: int) -> None:
        self._sync_controls()

    def _on_stop_moved(self, idx: int, new_pos: float) -> None:
        maya_bridge.set_color_ramp_entry(
            self.node_name,
            idx,
            pos=new_pos,
            attr=self._attr,
            pos_attr=self._pos_attr,
            col_attr=self._col_attr,
            interp_attr=self._interp_attr,
        )
        self._sync_controls()
        self.ramp_changed.emit(self.node_name)

    def _on_pos_spin_changed(self, new_pos: float) -> None:
        idx = self._canvas.selected_idx
        if idx < 0:
            return
        maya_bridge.set_color_ramp_entry(
            self.node_name,
            idx,
            pos=float(new_pos),
            attr=self._attr,
            pos_attr=self._pos_attr,
            col_attr=self._col_attr,
            interp_attr=self._interp_attr,
        )
        self.reload()
        self.ramp_changed.emit(self.node_name)

    def _on_interp_changed(self, interp_val: int) -> None:
        idx = self._canvas.selected_idx
        if idx < 0 or not self._interp_attr:
            return
        maya_bridge.set_color_ramp_entry(
            self.node_name,
            idx,
            interp=int(interp_val),
            attr=self._attr,
            pos_attr=self._pos_attr,
            col_attr=self._col_attr,
            interp_attr=self._interp_attr,
        )
        self.reload()
        self.ramp_changed.emit(self.node_name)

    def _on_stop_added(self, pos: float) -> None:
        entries = self._canvas.entries
        color = [0.5, 0.5, 0.5]
        if entries:
            left = entries[0]
            right = entries[-1]
            for e in entries:
                if e["pos"] <= pos:
                    left = e
                if e["pos"] >= pos:
                    right = e
                    break
            span = right["pos"] - left["pos"]
            t = ((pos - left["pos"]) / span) if span > 1e-4 else 0.0
            color = [left["color"][i] * (1.0 - t) + right["color"][i] * t for i in range(3)]
        new_idx = maya_bridge.add_color_ramp_entry(
            self.node_name,
            pos,
            color,
            attr=self._attr,
            pos_attr=self._pos_attr,
            col_attr=self._col_attr,
            interp_attr=self._interp_attr,
        )
        if new_idx >= 0:
            self._canvas.selected_idx = new_idx
            self.reload()
            self.ramp_changed.emit(self.node_name)

    def _edit_stop_color(self, idx: int) -> None:
        cur = None
        for e in self._canvas.entries:
            if e["idx"] == idx:
                cur = e
                break
        if cur is None:
            return
        c = cur["color"]
        dlg = QtWidgets.QColorDialog(QtGui.QColor.fromRgbF(c[0], c[1], c[2]), self)
        dlg.setWindowTitle(f"{self.node_name} Stop Color")
        if exec_dialog(dlg):
            chosen = dlg.currentColor()
            rgb = [chosen.redF(), chosen.greenF(), chosen.blueF()]
            maya_bridge.set_color_ramp_entry(
                self.node_name,
                idx,
                color=rgb,
                attr=self._attr,
                pos_attr=self._pos_attr,
                col_attr=self._col_attr,
                interp_attr=self._interp_attr,
            )
            self.reload()
            self.ramp_changed.emit(self.node_name)

    def _delete_selected_stop(self) -> None:
        if maya_bridge.remove_color_ramp_entry(self.node_name, self._canvas.selected_idx, attr=self._attr):
            self._canvas.selected_idx = -1
            self.reload()
            self.ramp_changed.emit(self.node_name)


class _RemapCurveCanvas(QtWidgets.QWidget):
    """Interactive 2D curve canvas for Maya curve-ramp attributes (remapHsv / remapValue / remapColor)."""

    point_selected = QtCore.Signal(int)
    point_moved = QtCore.Signal(int, float, float)
    point_added = QtCore.Signal(float, float)

    def __init__(self, accent_hex: str = "#66C2FF", parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(114)
        self._accent = QtGui.QColor(accent_hex)
        self.entries: list[dict[str, Any]] = []
        self.selected_idx: int = -1
        self._dragging_idx: int = -1

    def _plot_rect(self) -> QtCore.QRectF:
        return QtCore.QRectF(10.0, 8.0, max(20.0, self.width() - 20.0), max(20.0, self.height() - 16.0))

    def _to_screen(self, pos: float, val: float) -> QtCore.QPointF:
        r = self._plot_rect()
        x = r.left() + max(0.0, min(1.0, pos)) * r.width()
        y = r.bottom() - max(0.0, min(1.0, val)) * r.height()
        return QtCore.QPointF(x, y)

    def _to_data(self, pt: QtCore.QPointF) -> tuple[float, float]:
        r = self._plot_rect()
        pos = max(0.0, min(1.0, (pt.x() - r.left()) / max(1.0, r.width())))
        val = max(0.0, min(1.0, (r.bottom() - pt.y()) / max(1.0, r.height())))
        return pos, val

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        r = self._plot_rect()

        painter.setPen(QtGui.QPen(QtGui.QColor("#5C5C5C"), 1.0))
        painter.setBrush(QtGui.QColor("#323232"))
        painter.drawRoundedRect(r, 4.0, 4.0)

        # Subtle quarter grid lines
        painter.setPen(QtGui.QPen(QtGui.QColor("#444444"), 1.0, QtCore.Qt.DotLine))
        for t in (0.25, 0.5, 0.75):
            gx = r.left() + t * r.width()
            gy = r.top() + t * r.height()
            painter.drawLine(QtCore.QPointF(gx, r.top()), QtCore.QPointF(gx, r.bottom()))
            painter.drawLine(QtCore.QPointF(r.left(), gy), QtCore.QPointF(r.right(), gy))

        if self.entries:
            pts = [self._to_screen(e["pos"], e["val"]) for e in self.entries]
            path = QtGui.QPainterPath(pts[0])
            for i in range(1, len(pts)):
                p0 = pts[i - 1]
                p1 = pts[i]
                interp = self.entries[i - 1].get("interp", 1)
                if interp == 0:
                    path.lineTo(p1.x(), p0.y())
                    path.lineTo(p1)
                elif interp in (2, 3):
                    cx = (p0.x() + p1.x()) * 0.5
                    path.cubicTo(QtCore.QPointF(cx, p0.y()), QtCore.QPointF(cx, p1.y()), p1)
                else:
                    path.lineTo(p1)

            # Maya AE-style subtle translucent fill under the curve
            fill_path = QtGui.QPainterPath(path)
            if pts[0].x() > r.left():
                ext_start = QtGui.QPainterPath(QtCore.QPointF(r.left(), pts[0].y()))
                ext_start.lineTo(pts[0])
                ext_start.connectPath(fill_path)
                fill_path = ext_start
            if pts[-1].x() < r.right():
                fill_path.lineTo(r.right(), pts[-1].y())
            fill_path.lineTo(r.right(), r.bottom())
            fill_path.lineTo(r.left(), r.bottom())
            fill_path.closeSubpath()
            fill_col = QtGui.QColor(self._accent)
            fill_col.setAlpha(44)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(fill_col)
            painter.drawPath(fill_path)

            painter.setPen(QtGui.QPen(self._accent, 2.0))
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.drawPath(path)

            for e in self.entries:
                sp = self._to_screen(e["pos"], e["val"])
                is_sel = e["idx"] == self.selected_idx
                painter.setPen(QtGui.QPen(QtGui.QColor("#FFFFFF" if is_sel else "#222222"), 1.5))
                painter.setBrush(self._accent if is_sel else QtGui.QColor("#E0E0E0"))
                painter.drawEllipse(sp, 5.0 if is_sel else 4.0, 5.0 if is_sel else 4.0)

    def _hit_point(self, pt: QtCore.QPointF) -> int:
        best_idx = -1
        best_dist = 11.0
        for e in self.entries:
            sp = self._to_screen(e["pos"], e["val"])
            d = ((sp.x() - pt.x()) ** 2 + (sp.y() - pt.y()) ** 2) ** 0.5
            if d < best_dist:
                best_dist = d
                best_idx = e["idx"]
        return best_idx

    def mousePressEvent(self, event) -> None:
        if event.button() == QtCore.Qt.LeftButton:
            pt = event.position() if hasattr(event, "position") else QtCore.QPointF(event.pos())
            hit = self._hit_point(pt)
            if hit != -1:
                self.selected_idx = hit
                self._dragging_idx = hit
                self.point_selected.emit(hit)
                self.update()
            elif self._plot_rect().contains(pt):
                pos, val = self._to_data(pt)
                self.point_added.emit(pos, val)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging_idx != -1:
            pt = event.position() if hasattr(event, "position") else QtCore.QPointF(event.pos())
            pos, val = self._to_data(pt)
            for e in self.entries:
                if e["idx"] == self._dragging_idx:
                    e["pos"] = pos
                    e["val"] = val
                    break
            self.entries.sort(key=lambda item: item["pos"])
            self.update()
            self.point_moved.emit(self._dragging_idx, pos, val)

    def mouseReleaseEvent(self, event) -> None:
        self._dragging_idx = -1


class _RemapCurveWidget(QtWidgets.QFrame):
    """Visual float-curve editor card embedded in the Inspector."""

    curve_changed = QtCore.Signal(str)

    def __init__(
        self,
        node_name: str,
        attr: str = "value",
        pos_attr: str = "value_Position",
        val_attr: str = "value_FloatValue",
        interp_attr: str = "value_Interp",
        title: str = "Remap Curve  (Click grid to add, Drag points)",
        accent_hex: str = "#66C2FF",
        wheel_filter: QtCore.QObject | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.node_name = node_name
        self._attr = attr
        self._pos_attr = pos_attr
        self._val_attr = val_attr
        self._interp_attr = interp_attr
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Minimum)
        self.setStyleSheet("QFrame { background-color: #464646; border: 1px solid #636363; border-radius: 6px; }")

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 7, 8, 7)
        lay.setSpacing(6)

        hdr = QtWidgets.QLabel(title)
        hdr.setStyleSheet("color: #E0E0E0; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        lay.addWidget(hdr)

        self._canvas = _RemapCurveCanvas(accent_hex=accent_hex)
        self._canvas.point_selected.connect(self._on_point_selected)
        self._canvas.point_moved.connect(self._on_point_moved)
        self._canvas.point_added.connect(self._on_point_added)
        lay.addWidget(self._canvas)

        row1 = QtWidgets.QHBoxLayout()
        row1.setSpacing(4)
        for text, attr_name, rng in (("Pos", "_pos_spin", (0.0, 1.0)), ("Val", "_val_spin", (-1000.0, 1000.0))):
            lbl = QtWidgets.QLabel(text)
            lbl.setStyleSheet("color: #C8C8C8; font-size: 11px; border: none; background: transparent;")
            row1.addWidget(lbl)
            sp = QtWidgets.QDoubleSpinBox()
            sp.setFixedHeight(23)
            sp.setRange(rng[0], rng[1])
            sp.setSingleStep(0.02)
            sp.setDecimals(3)
            if wheel_filter is not None:
                sp.installEventFilter(wheel_filter)
            setattr(self, attr_name, sp)
            row1.addWidget(sp, 1)

        self._pos_spin.valueChanged.connect(self._on_spin_changed)
        self._val_spin.valueChanged.connect(self._on_spin_changed)
        lay.addLayout(row1)

        row2 = QtWidgets.QHBoxLayout()
        row2.setSpacing(5)
        self._interp_combo = QtWidgets.QComboBox()
        self._interp_combo.setFixedHeight(23)
        self._interp_combo.addItems(["None", "Linear", "Smooth", "Spline"])
        if wheel_filter is not None:
            self._interp_combo.installEventFilter(wheel_filter)
        self._interp_combo.currentIndexChanged.connect(self._on_interp_changed)
        row2.addWidget(self._interp_combo, 1)

        self._del_btn = QtWidgets.QPushButton("Del")
        self._del_btn.setFixedSize(40, 23)
        self._del_btn.setStyleSheet("padding: 0px;")
        self._del_btn.clicked.connect(self._delete_selected_point)
        row2.addWidget(self._del_btn)
        lay.addLayout(row2)

        self.reload()

    def reload(self) -> None:
        entries = maya_bridge.get_curve_ramp_entries(
            self.node_name,
            attr=self._attr,
            pos_attr=self._pos_attr,
            val_attr=self._val_attr,
            interp_attr=self._interp_attr,
        )
        self._canvas.entries = entries
        if entries and not any(e["idx"] == self._canvas.selected_idx for e in entries):
            self._canvas.selected_idx = entries[0]["idx"]
        self._canvas.update()
        self._sync_controls()

    def _current_entry(self) -> dict[str, Any] | None:
        for e in self._canvas.entries:
            if e["idx"] == self._canvas.selected_idx:
                return e
        return None

    def _sync_controls(self) -> None:
        cur = self._current_entry()
        if cur is None:
            return
        self._pos_spin.blockSignals(True)
        self._val_spin.blockSignals(True)
        self._interp_combo.blockSignals(True)
        self._pos_spin.setValue(float(cur["pos"]))
        self._val_spin.setValue(float(cur["val"]))
        interp_idx = max(0, min(3, int(cur.get("interp", 1))))
        self._interp_combo.setCurrentIndex(interp_idx)
        self._pos_spin.blockSignals(False)
        self._val_spin.blockSignals(False)
        self._interp_combo.blockSignals(False)
        self._del_btn.setEnabled(len(self._canvas.entries) > 2)

    def _on_point_selected(self, idx: int) -> None:
        self._sync_controls()

    def _on_point_moved(self, idx: int, pos: float, val: float) -> None:
        maya_bridge.set_curve_ramp_entry(
            self.node_name,
            idx,
            pos=pos,
            val=val,
            attr=self._attr,
            pos_attr=self._pos_attr,
            val_attr=self._val_attr,
            interp_attr=self._interp_attr,
        )
        self._sync_controls()
        self.curve_changed.emit(self.node_name)

    def _on_spin_changed(self, _=None) -> None:
        idx = self._canvas.selected_idx
        if idx < 0:
            return
        maya_bridge.set_curve_ramp_entry(
            self.node_name,
            idx,
            pos=float(self._pos_spin.value()),
            val=float(self._val_spin.value()),
            attr=self._attr,
            pos_attr=self._pos_attr,
            val_attr=self._val_attr,
            interp_attr=self._interp_attr,
        )
        self.reload()
        self.curve_changed.emit(self.node_name)

    def _on_interp_changed(self, idx_val: int) -> None:
        idx = self._canvas.selected_idx
        if idx < 0:
            return
        maya_bridge.set_curve_ramp_entry(
            self.node_name,
            idx,
            interp=int(idx_val),
            attr=self._attr,
            pos_attr=self._pos_attr,
            val_attr=self._val_attr,
            interp_attr=self._interp_attr,
        )
        self.reload()
        self.curve_changed.emit(self.node_name)

    def _on_point_added(self, pos: float, val: float) -> None:
        new_idx = maya_bridge.add_curve_ramp_entry(
            self.node_name,
            pos,
            val,
            interp=1,
            attr=self._attr,
            pos_attr=self._pos_attr,
            val_attr=self._val_attr,
            interp_attr=self._interp_attr,
        )
        if new_idx >= 0:
            self._canvas.selected_idx = new_idx
            self.reload()
            self.curve_changed.emit(self.node_name)

    def _delete_selected_point(self) -> None:
        if maya_bridge.remove_curve_ramp_entry(self.node_name, self._canvas.selected_idx, attr=self._attr):
            self._canvas.selected_idx = -1
            self.reload()
            self.curve_changed.emit(self.node_name)


class _MaterialPreviewWidget(QtWidgets.QWidget):
    """Lightweight 2D shaded sphere reflecting base color, metalness, roughness, and emission."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(46, 46)
        self._base = QtGui.QColor(180, 180, 180)
        self._metalness = 0.0
        self._roughness = 0.25
        self._emission = QtGui.QColor(0, 0, 0)

    def set_params(
        self,
        base_rgb: tuple[float, float, float] | None = None,
        metalness: float | None = None,
        roughness: float | None = None,
        emission_rgb: tuple[float, float, float] | None = None,
    ) -> None:
        if base_rgb is not None:
            self._base = QtGui.QColor.fromRgbF(
                max(0.0, min(1.0, base_rgb[0])),
                max(0.0, min(1.0, base_rgb[1])),
                max(0.0, min(1.0, base_rgb[2])),
            )
        if metalness is not None:
            self._metalness = max(0.0, min(1.0, float(metalness)))
        if roughness is not None:
            self._roughness = max(0.02, min(1.0, float(roughness)))
        if emission_rgb is not None:
            self._emission = QtGui.QColor.fromRgbF(
                max(0.0, min(1.0, emission_rgb[0])),
                max(0.0, min(1.0, emission_rgb[1])),
                max(0.0, min(1.0, emission_rgb[2])),
            )
        self.update()

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        rect = QtCore.QRectF(3.0, 3.0, 40.0, 40.0)

        # Base sphere shading gradient
        light_pt = QtCore.QPointF(16.0, 14.0)
        grad = QtGui.QRadialGradient(rect.center(), 22.0, light_pt)

        bright = self._base.lighter(int(128 + self._metalness * 30))
        mid = self._base
        dark = self._base.darker(int(260 - self._metalness * 40))

        grad.setColorAt(0.0, bright)
        grad.setColorAt(0.55, mid)
        grad.setColorAt(1.0, dark)

        painter.setPen(QtGui.QPen(QtGui.QColor("#2A2A2A"), 1.2))
        painter.setBrush(grad)
        painter.drawEllipse(rect)

        # Specular highlight modulated by roughness & metalness
        spec_alpha = int(max(35, min(240, (1.0 - self._roughness * 0.78) * 235)))
        spec_color = self._base.lighter(170) if self._metalness > 0.5 else QtGui.QColor(255, 255, 255)
        spec_color.setAlpha(spec_alpha)
        spec_r = 6.0 + self._roughness * 13.0
        spec_grad = QtGui.QRadialGradient(light_pt, spec_r)
        spec_grad.setColorAt(0.0, spec_color)
        spec_grad.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(spec_grad)
        painter.drawEllipse(rect)


def _extract_image_path(mime: QtCore.QMimeData) -> str:
    if not mime.hasUrls():
        return ""
    for url in mime.urls():
        if url.isLocalFile():
            p = url.toLocalFile()
            if os.path.splitext(p)[1].lower() in maya_bridge.IMAGE_EXTENSIONS and os.path.isfile(p):
                return p
    return ""


class _DropSectionHeader(QtWidgets.QPushButton):
    """Section header button that auto-expands after a dwell delay when dragged over."""

    def __init__(self, on_drag_expand: Callable[[], None], parent=None) -> None:
        super().__init__(parent)
        self._on_drag_expand = on_drag_expand
        self._ole_expand_timer = QtCore.QTimer(self)
        self._ole_expand_timer.setSingleShot(True)
        self._ole_expand_timer.setInterval(450)
        self._ole_expand_timer.timeout.connect(self._on_ole_dwell)
        self.setAcceptDrops(True)

    def _on_ole_dwell(self) -> None:
        if not self.isChecked():
            self._on_drag_expand()

    def handle_mmb_section_hover(self) -> None:
        self._on_drag_expand()

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:
        if event.mimeData().hasFormat(STORMVN_NODE_MIME) or _extract_image_path(event.mimeData()):
            if not self.isChecked() and not self._ole_expand_timer.isActive():
                self._ole_expand_timer.start()
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QtGui.QDragMoveEvent) -> None:
        if event.mimeData().hasFormat(STORMVN_NODE_MIME) or _extract_image_path(event.mimeData()):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event: QtGui.QDragLeaveEvent) -> None:
        self._ole_expand_timer.stop()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QtGui.QDropEvent) -> None:
        self._ole_expand_timer.stop()
        super().dropEvent(event)


class _DropAttrRow(QtWidgets.QWidget):
    """Inspector attribute row accepting MMB node drops, Explorer image drops, and context menu."""

    _IDLE_QSS = "_DropAttrRow { background: transparent; border: none; }"
    _ACTIVE_QSS = (
        "_DropAttrRow { background-color: rgba(102, 194, 255, 48); "
        "border: 1px solid #66C2FF; border-radius: 3px; }"
    )

    def __init__(
        self,
        dst_node: str,
        dst_attr: str,
        on_node_dropped: Callable[[str, str, str, QtCore.QPoint], None],
        map_mode: str = "",
        on_image_dropped: Callable[[str, str, str, bool], None] | None = None,
        on_context_menu: Callable[[QtCore.QPoint], None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._dst_node = dst_node
        self._dst_attr = dst_attr
        self._on_node_dropped = on_node_dropped
        self._map_mode = map_mode
        self._on_image_dropped = on_image_dropped
        self._on_context_menu = on_context_menu
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        self.setAcceptDrops(True)
        self.setStyleSheet(self._IDLE_QSS)
        if on_context_menu is not None:
            self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            self.customContextMenuRequested.connect(
                lambda p: on_context_menu(self.mapToGlobal(p))
            )

    def set_context_menu_handler(self, handler: Callable[[QtCore.QPoint], None]) -> None:
        self._on_context_menu = handler
        self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda p: handler(self.mapToGlobal(p))
        )

    def can_accept_mmb_node(self, src_node: str) -> bool:
        return bool(src_node and src_node != self._dst_node)

    def set_drop_hover(self, active: bool) -> None:
        self.setStyleSheet(self._ACTIVE_QSS if active else self._IDLE_QSS)

    def handle_mmb_node_drop(self, src_node: str, global_pos: QtCore.QPoint) -> None:
        if self.can_accept_mmb_node(src_node):
            self._on_node_dropped(src_node, self._dst_node, self._dst_attr, global_pos)

    def _extract_src_node(self, mime: QtCore.QMimeData) -> str:
        if not mime.hasFormat(STORMVN_NODE_MIME):
            return ""
        src = bytes(mime.data(STORMVN_NODE_MIME)).decode("utf-8", errors="ignore").strip()
        return src if self.can_accept_mmb_node(src) else ""

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:
        if self._extract_src_node(event.mimeData()) or (
            self._on_image_dropped is not None and _extract_image_path(event.mimeData())
        ):
            self.set_drop_hover(True)
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QtGui.QDragMoveEvent) -> None:
        if self._extract_src_node(event.mimeData()) or (
            self._on_image_dropped is not None and _extract_image_path(event.mimeData())
        ):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event: QtGui.QDragLeaveEvent) -> None:
        self.set_drop_hover(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QtGui.QDropEvent) -> None:
        self.set_drop_hover(False)
        src = self._extract_src_node(event.mimeData())
        if src:
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            gpos = self.mapToGlobal(pos)
            event.acceptProposedAction()
            QtCore.QTimer.singleShot(
                0,
                lambda s=src, dn=self._dst_node, da=self._dst_attr, gp=QtCore.QPoint(gpos), cb=self._on_node_dropped: (
                    cb(s, dn, da, gp)
                ),
            )
            return
        img_path = _extract_image_path(event.mimeData())
        if img_path and self._on_image_dropped is not None:
            event.acceptProposedAction()
            QtCore.QTimer.singleShot(
                0,
                lambda dn=self._dst_node, da=self._dst_attr, p=img_path, bump=(self._map_mode == "bump"), cb=self._on_image_dropped: (
                    cb(dn, da, p, bump)
                ),
            )
            return
        super().dropEvent(event)


class _DropInspectHeader(QtWidgets.QFrame):
    """Inspector top node card accepting MMB node drop to inspect that node."""

    _IDLE_QSS = "_DropInspectHeader { background-color: #454545; border: 1px solid #636363; border-radius: 6px; }"
    _ACTIVE_QSS = "_DropInspectHeader { background-color: #454545; border: 2px solid #66C2FF; border-radius: 6px; }"

    def __init__(self, on_inspect_drop: Callable[[str], None], parent=None) -> None:
        super().__init__(parent)
        self._on_inspect_drop = on_inspect_drop
        self.setAcceptDrops(True)
        self.setStyleSheet(self._IDLE_QSS)

    def set_drop_hover(self, active: bool) -> None:
        self.setStyleSheet(self._ACTIVE_QSS if active else self._IDLE_QSS)

    def handle_mmb_inspect_drop(self, src_node: str) -> None:
        if src_node:
            self._on_inspect_drop(src_node)

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:
        if event.mimeData().hasFormat(STORMVN_NODE_MIME):
            self.set_drop_hover(True)
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QtGui.QDragMoveEvent) -> None:
        if event.mimeData().hasFormat(STORMVN_NODE_MIME):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event: QtGui.QDragLeaveEvent) -> None:
        self.set_drop_hover(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QtGui.QDropEvent) -> None:
        self.set_drop_hover(False)
        if event.mimeData().hasFormat(STORMVN_NODE_MIME):
            src = bytes(event.mimeData().data(STORMVN_NODE_MIME)).decode("utf-8", errors="ignore").strip()
            if src:
                event.acceptProposedAction()
                QtCore.QTimer.singleShot(0, lambda s=src, cb=self._on_inspect_drop: cb(s))
                return
        super().dropEvent(event)


class _CollapsibleSection(QtWidgets.QWidget):
    """Maya AE-style neutral gray collapsible section supporting nested sub-sections."""

    _HDR_EXPANDED_QSS = (
        "QPushButton { background-color: #5D5D5D; color: #F2F2F2; border: 1px solid #4A4A4A; "
        "border-top-left-radius: 3px; border-top-right-radius: 3px; "
        "border-bottom-left-radius: 0px; border-bottom-right-radius: 0px; "
        "text-align: left; padding: 3px 9px; font-size: 12.5px; font-weight: 700; }"
        "QPushButton:hover { background-color: #686868; }"
    )
    _HDR_COLLAPSED_QSS = (
        "QPushButton { background-color: #5D5D5D; color: #E8E8E8; border: 1px solid #4A4A4A; "
        "border-radius: 3px; "
        "text-align: left; padding: 3px 9px; font-size: 12.5px; font-weight: 700; }"
        "QPushButton:hover { background-color: #686868; }"
    )
    _SUB_HDR_EXPANDED_QSS = (
        "QPushButton { background-color: #555555; color: #EBEBEB; border: 1px solid #424242; "
        "border-top-left-radius: 3px; border-top-right-radius: 3px; "
        "border-bottom-left-radius: 0px; border-bottom-right-radius: 0px; "
        "text-align: left; padding: 2px 8px; font-size: 12px; font-weight: 600; }"
        "QPushButton:hover { background-color: #616161; }"
    )
    _SUB_HDR_COLLAPSED_QSS = (
        "QPushButton { background-color: #555555; color: #E2E2E2; border: 1px solid #424242; "
        "border-radius: 3px; "
        "text-align: left; padding: 2px 8px; font-size: 12px; font-weight: 600; }"
        "QPushButton:hover { background-color: #616161; }"
    )

    def __init__(
        self,
        title: str,
        expanded: bool = True,
        has_active: bool = False,
        lazy_builder: Callable[["_CollapsibleSection"], None] | None = None,
        depth: int = 0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._expanded = expanded
        self._has_active = has_active
        self._lazy_builder = lazy_builder
        self._built = lazy_builder is None
        self._depth = depth
        self._pre_filter_expanded = expanded
        self._rows: list[tuple[QtWidgets.QWidget, str, str, Callable[[], bool] | None]] = []
        self._child_sections: list[_CollapsibleSection] = []
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 2 if depth == 0 else 1, 0, 4 if depth == 0 else 2)
        root.setSpacing(0)
        root.setSizeConstraint(QtWidgets.QLayout.SetMinimumSize)

        def _expand_from_drag() -> None:
            if not self._expanded:
                self._btn.blockSignals(True)
                self._btn.setChecked(True)
                self._btn.blockSignals(False)
                self._set_expanded(True)

        self._btn = _DropSectionHeader(_expand_from_drag)
        self._btn.setCheckable(True)
        self._btn.setChecked(expanded)
        self._btn.setFixedHeight(29 if depth == 0 else 26)
        self._btn.toggled.connect(self._set_expanded)
        root.addWidget(self._btn)

        self._body = QtWidgets.QFrame()
        self._body.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        body_bg = "#464646" if depth == 0 else "#424242"
        self._body.setStyleSheet(
            f"QFrame {{ background-color: {body_bg}; border: 1px solid #353535; border-top: none; "
            "border-bottom-left-radius: 4px; border-bottom-right-radius: 4px; }"
        )
        self.body_layout = QtWidgets.QVBoxLayout(self._body)
        pad = 6 if depth == 0 else 5
        self.body_layout.setContentsMargins(pad, pad, pad, pad)
        self.body_layout.setSpacing(4 if depth == 0 else 3)
        self.body_layout.setSizeConstraint(QtWidgets.QLayout.SetMinimumSize)
        root.addWidget(self._body)

        if expanded and not self._built:
            self.ensure_built()
        self._set_expanded(expanded)

    def ensure_built(self) -> None:
        if not self._built:
            self._built = True
            if self._lazy_builder is not None:
                builder = self._lazy_builder
                self._lazy_builder = None
                builder(self)

    def register_row(
        self,
        row_widget: QtWidgets.QWidget,
        label_text: str,
        attr_name: str,
        cond_visible_fn: Callable[[], bool] | None = None,
    ) -> None:
        self._rows.append((row_widget, label_text.lower(), attr_name.lower(), cond_visible_fn))

    def register_child_section(self, child: "_CollapsibleSection") -> None:
        self._child_sections.append(child)

    def apply_filter(self, query: str) -> bool:
        q = query.strip().lower()
        if not q:
            self.setVisible(True)
            for rw, _, _, cond_fn in self._rows:
                rw.setVisible(cond_fn() if cond_fn is not None else True)
            for child in self._child_sections:
                child.apply_filter("")
            self._btn.blockSignals(True)
            self._btn.setChecked(self._pre_filter_expanded)
            self._btn.blockSignals(False)
            self._set_expanded(self._pre_filter_expanded, from_filter=True)
            return True

        self.ensure_built()
        any_match = False
        for rw, lbl_l, attr_l, _ in self._rows:
            matched = (q in lbl_l) or (q in attr_l)
            rw.setVisible(matched)
            if matched:
                any_match = True
        for child in self._child_sections:
            if child.apply_filter(q):
                any_match = True

        self.setVisible(any_match)
        if any_match:
            self._btn.blockSignals(True)
            self._btn.setChecked(True)
            self._btn.blockSignals(False)
            self._set_expanded(True, from_filter=True)
        self._body.updateGeometry()
        self.updateGeometry()
        return any_match

    def _set_expanded(self, state: bool, from_filter: bool = False) -> None:
        if state:
            self.ensure_built()
        if not from_filter:
            self._pre_filter_expanded = state
        self._expanded = state
        arrow = "▾" if state else "▸"
        suffix = "  •" if (not state and self._has_active) else ""
        self._btn.setText(f"{arrow}  {self._title}{suffix}")
        if self._depth == 0:
            self._btn.setStyleSheet(self._HDR_EXPANDED_QSS if state else self._HDR_COLLAPSED_QSS)
        else:
            self._btn.setStyleSheet(self._SUB_HDR_EXPANDED_QSS if state else self._SUB_HDR_COLLAPSED_QSS)
        self._body.setVisible(state)
        w: QtWidgets.QWidget | None = self._body
        while w is not None:
            lay = w.layout()
            if lay is not None:
                lay.invalidate()
            w.updateGeometry()
            if isinstance(w, QtWidgets.QScrollArea):
                break
            w = w.parentWidget()


class QuickInspectorPanel(QtWidgets.QWidget):
    """Maya Attribute Editor-inspired Inspector with full node parameters and neutral sliders."""

    plug_changed = QtCore.Signal(str)
    connection_changed = QtCore.Signal()
    connection_made = QtCore.Signal(str, str, str, str)
    input_disconnected = QtCore.Signal(str, str)
    texture_mapped = QtCore.Signal(list, str, str)
    node_renamed = QtCore.Signal(str, str)
    select_node_requested = QtCore.Signal(str)
    quick_map_requested = QtCore.Signal(str, str, bool)
    status_message = QtCore.Signal(str)

    def __init__(self, catalog: NodeCatalog, parent=None) -> None:
        super().__init__(parent)
        self._catalog = catalog
        self._current_node: str = ""
        self._current_type: str = ""
        self._preview_sphere: _MaterialPreviewWidget | None = None
        self._sections: list[_CollapsibleSection] = []
        self._cond_rows: dict[str, list[tuple[QtWidgets.QWidget, tuple[int, ...]]]] = {}
        self._copied_attr_value: tuple[str, Any] | None = None
        self._wheel_filter = _NoWheelFilter(self)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        header = QtWidgets.QLabel("INSPECTOR")
        header.setObjectName("SectionHeader")
        root.addWidget(header)

        # Node identity header (includes sphere preview for shaders + drop to inspect)
        id_box = _DropInspectHeader(self._on_header_node_dropped)
        id_outer = QtWidgets.QHBoxLayout(id_box)
        id_outer.setContentsMargins(8, 7, 8, 7)
        id_outer.setSpacing(8)

        self._preview_sphere = _MaterialPreviewWidget()
        self._preview_sphere.setVisible(False)
        id_outer.addWidget(self._preview_sphere)

        id_col = QtWidgets.QVBoxLayout()
        id_col.setSpacing(4)

        self._name_edit = QtWidgets.QLineEdit()
        self._name_edit.setPlaceholderText("No node selected")
        self._name_edit.returnPressed.connect(self._on_rename_submitted)
        id_col.addWidget(self._name_edit)

        sub_row = QtWidgets.QHBoxLayout()
        self._type_lbl = QtWidgets.QLabel("Select a node in the graph")
        self._type_lbl.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 12px; border: none; background: transparent;")
        sub_row.addWidget(self._type_lbl, 1)

        self._presets_btn = QtWidgets.QPushButton("Presets ▾")
        self._presets_btn.setFixedHeight(24)
        self._presets_btn.setStyleSheet("padding: 1px 7px; font-size: 12px;")
        self._presets_btn.setToolTip("Apply, blend, or save node Attribute Presets")
        self._presets_btn.setEnabled(False)
        self._presets_btn.clicked.connect(self._open_presets_menu)
        sub_row.addWidget(self._presets_btn)

        self._maya_ae_btn = QtWidgets.QPushButton("Maya AE")
        self._maya_ae_btn.setFixedHeight(24)
        self._maya_ae_btn.setStyleSheet("padding: 1px 7px; font-size: 12px;")
        self._maya_ae_btn.setToolTip("Open full node in Maya Attribute Editor")
        self._maya_ae_btn.setEnabled(False)
        self._maya_ae_btn.clicked.connect(lambda: maya_bridge.open_in_maya_attribute_editor(self._current_node))
        sub_row.addWidget(self._maya_ae_btn)
        id_col.addLayout(sub_row)

        id_outer.addLayout(id_col, 1)
        root.addWidget(id_box)

        # Attribute search filter
        self._filter_edit = QtWidgets.QLineEdit()
        self._filter_edit.setFixedHeight(26)
        self._filter_edit.setPlaceholderText("Filter attributes...")
        self._filter_edit.setClearButtonEnabled(True)
        self._filter_edit.setStyleSheet(
            "QLineEdit { background-color: #363636; color: #EAEAEA; border: 1px solid #595959; "
            "border-radius: 3px; padding: 2px 6px; font-size: 12px; }"
            "QLineEdit:focus { border-color: #66A8DC; }"
        )
        self._filter_edit.textChanged.connect(self._apply_attr_filter)
        root.addWidget(self._filter_edit)

        # Scrollable inspector body
        self._scroll = QtWidgets.QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self._container = QtWidgets.QWidget()
        self._form = QtWidgets.QVBoxLayout(self._container)
        self._form.setContentsMargins(0, 2, 4, 4)
        self._form.setSpacing(4)
        self._form.setSizeConstraint(QtWidgets.QLayout.SetMinimumSize)
        self._scroll.setWidget(self._container)
        root.addWidget(self._scroll, 1)

    def _apply_attr_filter(self, text: str) -> None:
        for sec in self._sections:
            sec.apply_filter(text)

    def _add_section(self, sec: _CollapsibleSection) -> None:
        self._sections.append(sec)
        self._form.addWidget(sec)

    def inspect_node(self, node_name: str, force: bool = False) -> None:
        if not force and node_name == self._current_node:
            return
        self._current_node = node_name
        self._clear_form()

        if not node_name or not maya_bridge._node_exists(node_name):
            self._current_node = ""
            self._current_type = ""
            self._name_edit.setText("")
            self._name_edit.setEnabled(False)
            self._type_lbl.setText("Select a node in the graph")
            self._presets_btn.setEnabled(False)
            self._maya_ae_btn.setEnabled(False)
            if self._preview_sphere:
                self._preview_sphere.setVisible(False)
            return

        import maya.cmds as cmds

        self._current_type = cmds.nodeType(node_name)
        self._name_edit.setEnabled(True)
        self._name_edit.setText(node_name)
        entry = self._catalog.get_entry(self._current_type)
        cat_text = entry.category if entry else self._current_type
        self._type_lbl.setText(f"{self._current_type} · {cat_text}")
        self._presets_btn.setEnabled(True)
        self._maya_ae_btn.setEnabled(True)

        # Update sphere preview visibility & parameters for shaders
        if self._preview_sphere is not None:
            is_shader = bool(entry and entry.maya_kind == "shader")
            self._preview_sphere.setVisible(is_shader)
            if is_shader:
                self._refresh_sphere_preview(node_name)

        used_attrs: set[str] = set()
        excluded_extra: set[str] = set()
        tmpl = ae_template.get_ae_template(self._current_type)
        ramp_specs = maya_bridge.get_node_ramp_attrs(node_name)
        ramp_specs_by_attr = {r["attr"]: r for r in ramp_specs}

        # 1. File / Texture Node UI (top texture preview card + linked UV placement + AE sections)
        if self._current_type in ("file", "RedshiftNormalMap"):
            tex_attr = "fileTextureName" if self._current_type == "file" else "tex0"
            used_attrs.add(tex_attr)
            skip = {tex_attr, "colorSpace"} if self._current_type == "file" else {tex_attr}
            self._build_texture_panel(node_name, tex_attr)

            p2d = maya_bridge.get_linked_place2d(node_name)
            if p2d:
                self._add_uv_section(p2d, owner_file_node=node_name)

            if tmpl is not None:
                used_attrs.update(
                    self._build_ae_template_ui(
                        node_name,
                        tmpl,
                        skip_attrs=skip,
                        ramp_specs_by_attr=ramp_specs_by_attr,
                    )
                )
                excluded_extra.update(tmpl.suppressed)
            else:
                extra = INSPECTOR_EXTRA_ATTRS.get(self._current_type, [])
                if extra:
                    used_attrs.update(extra)
                    self._build_lazy_spec_section(
                        "Texture Controls",
                        node_name,
                        [(a, a, None, "tex" if "color" in a.lower() else "") for a in extra],
                        expanded=True,
                    )

        # 2. Maya AE Template-Driven UI (handles Ramp, RemapHsv/Color/Value, all RS/Maya materials & utilities)
        elif tmpl is not None:
            used_attrs.update(
                self._build_ae_template_ui(
                    node_name,
                    tmpl,
                    ramp_specs_by_attr=ramp_specs_by_attr,
                )
            )
            excluded_extra.update(tmpl.suppressed)

            # Append any auto-detected ramps not explicitly listed in AE template
            unplaced = [r for r in ramp_specs if r["attr"] not in used_attrs]
            for r_spec in unplaced:
                used_attrs.add(r_spec["attr"])
                self._add_ramp_section(node_name, r_spec, expanded=True)

            if self._current_type == "ramp":
                p2d = maya_bridge.get_linked_place2d(node_name)
                if p2d:
                    self._add_uv_section(p2d, owner_file_node=node_name)

        # 3. Fallback: Static Grouped PBR Sections (e.g. Arnold/VRay nodes without .mel template)
        elif self._current_type in MATERIAL_SECTIONS:
            used_attrs.update(self._build_grouped_material_ui(node_name, self._current_type))

        # 4. Fallback: Generic Utility / Texture Node UI (+ auto-detected ramps/curves)
        else:
            ramp_attr_names = {r["attr"] for r in ramp_specs}
            used_attrs.update(ramp_attr_names)

            in_specs, _ = self._catalog.get_smart_ports(self._current_type)
            attr_names = [
                a for a in INSPECTOR_EXTRA_ATTRS.get(self._current_type, []) if a not in ramp_attr_names
            ]
            for s in in_specs:
                if s.name not in attr_names and s.name not in ramp_attr_names:
                    attr_names.append(s.name)
            if attr_names:
                used_attrs.update(attr_names)
                self._build_lazy_spec_section(
                    "Attributes",
                    node_name,
                    [(a, a, None, "tex") for a in attr_names],
                    expanded=True,
                )

            for r_idx, r_spec in enumerate(ramp_specs):
                self._add_ramp_section(node_name, r_spec, expanded=(r_idx < 3))

        # Catch-all Additional Attributes (full Maya AE coverage, lazy-loaded when expanded)
        self._append_additional_attrs_section(node_name, used_attrs | excluded_extra)
        self._form.addStretch(1)

        if self._filter_edit.text().strip():
            self._apply_attr_filter(self._filter_edit.text())

    def _add_ramp_section(
        self,
        node_name: str,
        spec: dict[str, Any],
        expanded: bool = True,
        accent_hex: str = "#66C2FF",
        parent_section: _CollapsibleSection | None = None,
        depth: int = 0,
    ) -> _CollapsibleSection:
        def populate(sec: _CollapsibleSection) -> None:
            if spec["kind"] == "float_curve":
                ed = _RemapCurveWidget(
                    node_name,
                    attr=spec["attr"],
                    pos_attr=spec["pos_attr"],
                    val_attr=spec["val_attr"],
                    interp_attr=spec.get("interp_attr", ""),
                    title=f"{spec['label']} Curve  (Click grid to add, Drag points)",
                    accent_hex=accent_hex,
                    wheel_filter=self._wheel_filter,
                )
                ed.curve_changed.connect(self.plug_changed.emit)
                sec.body_layout.addWidget(ed)
            else:
                ed = _RampEditorWidget(
                    node_name,
                    attr=spec["attr"],
                    pos_attr=spec["pos_attr"],
                    col_attr=spec["val_attr"],
                    interp_attr=spec.get("interp_attr", ""),
                    title=f"{spec['label']} Ramp  (Click bar to add, Drag stop, Double-click color)",
                    wheel_filter=self._wheel_filter,
                )
                ed.ramp_changed.connect(self.plug_changed.emit)
                sec.body_layout.addWidget(ed)

        sec = _CollapsibleSection(spec["label"], expanded=expanded, lazy_builder=populate, depth=depth)
        if parent_section is not None:
            parent_section.body_layout.addWidget(sec)
            parent_section.register_child_section(sec)
        else:
            self._add_section(sec)
        return sec

    @staticmethod
    def _is_cond_visible(node_name: str, ctrl_attr: str, allowed_vals: tuple[int, ...]) -> bool:
        info = maya_bridge.get_plug_info(node_name, ctrl_attr)
        if not info.get("exists"):
            return True
        val = info.get("value")
        try:
            return int(val) in allowed_vals
        except (TypeError, ValueError):
            return True

    def _ae_section_has_content(
        self,
        node_name: str,
        sec: ae_template.AESection,
        skip_attrs: set[str],
        ramp_specs_by_attr: dict[str, dict[str, Any]],
    ) -> tuple[bool, bool]:
        """Return (has_any_valid_item, has_active_connection) using IPR-safe checks."""
        import maya.cmds as cmds

        has_any = False
        has_conn = False
        for item in sec.items:
            if isinstance(item, ae_template.AESection):
                sub_any, sub_conn = self._ae_section_has_content(node_name, item, skip_attrs, ramp_specs_by_attr)
                if sub_any:
                    has_any = True
                if sub_conn:
                    has_conn = True
            elif item.kind == "separator":
                continue
            elif item.attr and item.attr not in skip_attrs:
                if item.attr == "colorEntryList" or item.attr in ramp_specs_by_attr:
                    has_any = True
                    continue
                plug = f"{node_name}.{item.attr}"
                if cmds.objExists(plug):
                    has_any = True
                    try:
                        if cmds.listConnections(plug, source=True, destination=False):
                            has_conn = True
                    except Exception:
                        pass
        return has_any, has_conn

    def _populate_ae_items(
        self,
        node_name: str,
        items: list[ae_template.AEControl | ae_template.AESection],
        target_layout: QtWidgets.QLayout,
        parent_section: _CollapsibleSection | None,
        depth: int,
        skip_attrs: set[str],
        ramp_specs_by_attr: dict[str, dict[str, Any]],
        used_attrs: set[str],
    ) -> None:
        node_type = self._current_type
        channel_accents = {"red": "#E86872", "green": "#54DC92", "blue": "#66C2FF"}

        for item in items:
            if isinstance(item, ae_template.AESection):
                has_any, has_conn = self._ae_section_has_content(node_name, item, skip_attrs, ramp_specs_by_attr)
                if not has_any:
                    continue

                def make_builder(sub_items=item.items, d=depth):
                    def _populate(sec: _CollapsibleSection) -> None:
                        self._populate_ae_items(
                            node_name,
                            sub_items,
                            sec.body_layout,
                            sec,
                            d + 1,
                            skip_attrs,
                            ramp_specs_by_attr,
                            used_attrs,
                        )

                    return _populate

                sub_sec = _CollapsibleSection(
                    item.title,
                    expanded=(not item.collapsed),
                    has_active=has_conn,
                    lazy_builder=make_builder(),
                    depth=depth,
                )
                if parent_section is not None:
                    parent_section.body_layout.addWidget(sub_sec)
                    parent_section.register_child_section(sub_sec)
                else:
                    self._add_section(sub_sec)
                continue

            # Leaf control
            if item.kind == "separator":
                line = QtWidgets.QFrame()
                line.setFixedHeight(1)
                line.setStyleSheet("background-color: #545454; border: none; margin: 2px 0px;")
                target_layout.addWidget(line)
                continue

            if not item.attr or item.attr in skip_attrs:
                continue

            if item.kind == "ramp":
                used_attrs.add(item.attr)
                if item.attr == "colorEntryList":
                    ramp_ed = _RampEditorWidget(node_name, wheel_filter=self._wheel_filter)
                    ramp_ed.ramp_changed.connect(self.plug_changed.emit)
                    target_layout.addWidget(ramp_ed)
                    continue
                r_spec = ramp_specs_by_attr.get(item.attr)
                if r_spec is not None:
                    accent = channel_accents.get(item.attr, "#66C2FF")
                    expand_ramp = not (node_type == "remapValue" and item.attr == "color")
                    self._add_ramp_section(
                        node_name,
                        r_spec,
                        expanded=expand_ramp,
                        accent_hex=accent,
                        parent_section=parent_section,
                        depth=depth,
                    )
                    continue

            info = maya_bridge.get_plug_info(node_name, item.attr)
            if not info.get("exists") or info.get("attr_type") == "message":
                continue

            used_attrs.add(item.attr)
            lbl = item.label or info.get("nice_name") or item.attr
            cond = ae_template.get_conditional_visibility(node_type, item.attr)
            cond_fn: Callable[[], bool] | None = None
            row_box = self._add_attr_row(
                info,
                target_layout,
                label_override=lbl,
                map_mode=item.map_mode,
                section=None,
            )
            if cond is not None:
                ctrl_attr, allowed_vals = cond
                self._cond_rows.setdefault(ctrl_attr, []).append((row_box, allowed_vals))
                visible_now = self._is_cond_visible(node_name, ctrl_attr, allowed_vals)
                row_box.setVisible(visible_now)
                cond_fn = lambda ca=ctrl_attr, av=allowed_vals: self._is_cond_visible(node_name, ca, av)
            if parent_section is not None:
                parent_section.register_row(row_box, lbl, item.attr, cond_visible_fn=cond_fn)

    @staticmethod
    def _collect_ae_used_attrs(items: tuple | list, skip_attrs: set[str], out: set[str]) -> None:
        for item in items:
            if isinstance(item, ae_template.AESection):
                QuickInspectorPanel._collect_ae_used_attrs(item.items, skip_attrs, out)
            elif item.attr and item.attr not in skip_attrs:
                out.add(item.attr)

    def _build_ae_template_ui(
        self,
        node_name: str,
        tmpl: ae_template.AETemplate,
        skip_attrs: set[str] | None = None,
        ramp_specs_by_attr: dict[str, dict[str, Any]] | None = None,
    ) -> set[str]:
        skip = skip_attrs or set()
        r_map = ramp_specs_by_attr or {}
        used_attrs: set[str] = set()
        # Reserve all template-declared attrs upfront so lazy collapsed sections aren't duplicated in Additional Attributes
        self._collect_ae_used_attrs(tmpl.root_items, skip, used_attrs)

        # Group consecutive root-level controls (outside any section) into a clean top-level Attributes section
        pending_controls: list[ae_template.AEControl] = []

        def flush_controls() -> None:
            if not pending_controls:
                return
            chunk = list(pending_controls)
            pending_controls.clear()
            has_any = any(
                c.kind != "separator" and c.attr and c.attr not in skip and maya_bridge.get_plug_info(node_name, c.attr).get("exists")
                for c in chunk
            )
            if not has_any:
                return

            def populate(sec: _CollapsibleSection, ctrls=chunk) -> None:
                self._populate_ae_items(
                    node_name,
                    ctrls,
                    sec.body_layout,
                    sec,
                    1,
                    skip,
                    r_map,
                    used_attrs,
                )

            sec = _CollapsibleSection("Attributes", expanded=True, lazy_builder=populate, depth=0)
            self._add_section(sec)

        for item in tmpl.root_items:
            if isinstance(item, ae_template.AESection):
                flush_controls()
                self._populate_ae_items(
                    node_name,
                    [item],
                    self._form,
                    None,
                    0,
                    skip,
                    r_map,
                    used_attrs,
                )
            else:
                pending_controls.append(item)
        flush_controls()
        return used_attrs

    def _build_lazy_spec_section(
        self,
        title: str,
        node_name: str,
        specs: list[AttrSpec],
        expanded: bool = True,
        has_active: bool = False,
    ) -> _CollapsibleSection:
        def populate(sec: _CollapsibleSection) -> None:
            for attr, label, rng, map_mode in specs:
                info = maya_bridge.get_plug_info(node_name, attr)
                if info.get("exists"):
                    nice_or_lbl = label if label != attr else (info.get("nice_name") or attr)
                    self._add_attr_row(
                        info,
                        sec.body_layout,
                        label_override=nice_or_lbl,
                        range_override=rng,
                        map_mode=map_mode,
                        section=sec,
                    )

        sec = _CollapsibleSection(title, expanded=expanded, has_active=has_active, lazy_builder=populate)
        self._add_section(sec)
        return sec

    def _append_additional_attrs_section(self, node_name: str, used_attrs: set[str]) -> None:
        all_attrs = maya_bridge.get_all_editable_attrs(node_name)
        remaining = [(a, nice) for a, nice in all_attrs if a not in used_attrs]
        if not remaining:
            return

        def populate(sec: _CollapsibleSection) -> None:
            for attr, nice in remaining:
                info = maya_bridge.get_plug_info(node_name, attr)
                if not info.get("exists"):
                    continue
                atype = info.get("attr_type", "")
                mappable = bool(
                    info.get("is_color")
                    or isinstance(info.get("value"), (float, list, tuple))
                    or atype in ("float", "double", "float3", "double3")
                )
                self._add_attr_row(
                    info,
                    sec.body_layout,
                    label_override=nice,
                    map_mode=("tex" if mappable else "none"),
                    section=sec,
                )

        sec = _CollapsibleSection(
            f"Additional Attributes ({len(remaining)})",
            expanded=False,
            lazy_builder=populate,
        )
        self._add_section(sec)

    def _refresh_sphere_preview(self, node_name: str) -> None:
        if self._preview_sphere is None or not maya_bridge._node_exists(node_name):
            return
        base_rgb = (0.62, 0.62, 0.62)
        for attr in ("base_color", "baseColor", "color"):
            info = maya_bridge.get_plug_info(node_name, attr)
            if not info.get("exists"):
                continue
            if info.get("is_connected"):
                src = str(info.get("connected_from", "")).split(".", 1)[0]
                if src:
                    fsum = maya_bridge.get_file_summary(src)
                    fpath = fsum.get("path", "")
                    cached = _get_cached_texture_preview(fpath) if fpath else None
                    if cached is not None:
                        avg_rgb = cached[3]
                        if sum(avg_rgb) > 0.05:
                            base_rgb = avg_rgb
                break
            elif isinstance(info.get("value"), (list, tuple)) and len(info["value"]) >= 3:
                base_rgb = tuple(float(c) for c in info["value"][:3])
                break
        metal = 0.0
        for attr in ("metalness", "base_metalness", "baseMetalness"):
            info = maya_bridge.get_plug_info(node_name, attr)
            if info.get("exists") and isinstance(info.get("value"), (int, float)):
                metal = float(info["value"])
                break
        rough = 0.3
        for attr in ("refl_roughness", "specular_roughness", "specularRoughness"):
            info = maya_bridge.get_plug_info(node_name, attr)
            if info.get("exists") and isinstance(info.get("value"), (int, float)):
                rough = float(info["value"])
                break
        self._preview_sphere.set_params(base_rgb=base_rgb, metalness=metal, roughness=rough)

    def _clear_form(self) -> None:
        self._sections.clear()
        self._cond_rows.clear()
        while self._form.count():
            item = self._form.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _on_rename_submitted(self) -> None:
        if not self._current_node:
            return
        new_name = self._name_edit.text().strip()
        if not new_name or new_name == self._current_node:
            return
        old = self._current_node
        actual = maya_bridge.rename_node(old, new_name)
        if actual != old:
            self._current_node = actual
            self._name_edit.setText(actual)
            self.node_renamed.emit(old, actual)

    def _build_texture_panel(self, node_name: str, tex_attr: str) -> None:
        path_info = maya_bridge.get_plug_info(node_name, tex_attr)
        tex_path = str(path_info.get("value") or "") if path_info.get("exists") else ""

        card = QtWidgets.QFrame()
        card.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Minimum)
        card.setStyleSheet("QFrame { background-color: #464646; border: 1px solid #636363; border-radius: 6px; }")
        lay = QtWidgets.QVBoxLayout(card)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        preview_lbl = QtWidgets.QLabel()
        preview_lbl.setFixedHeight(114)
        preview_lbl.setMinimumWidth(40)
        preview_lbl.setAlignment(QtCore.Qt.AlignCenter)
        preview_lbl.setStyleSheet("background-color: #303030; border: 1px solid #5C5C5C; border-radius: 4px; color: #B8B8B8;")

        res_text = "No texture loaded"
        if tex_path and os.path.isfile(tex_path):
            cached = _get_cached_texture_preview(tex_path)
            if cached is not None:
                pix, w, h, _ = cached
                res_text = f"{os.path.basename(tex_path)}  •  {w} × {h} px"
                preview_lbl.setPixmap(pix)
            else:
                res_text = f"{os.path.basename(tex_path)} (unreadable)"
                preview_lbl.setText("Preview unavailable")
        else:
            preview_lbl.setText("No Texture Selected")
        lay.addWidget(preview_lbl)

        meta_lbl = QtWidgets.QLabel(res_text)
        meta_lbl.setStyleSheet("color: #E0E0E0; font-size: 11px; font-weight: 600; border: none; background: transparent;")
        meta_lbl.setWordWrap(True)
        lay.addWidget(meta_lbl)

        path_edit = QtWidgets.QLineEdit(tex_path)
        path_edit.setFixedHeight(25)
        path_edit.setMinimumWidth(40)
        path_edit.setPlaceholderText("Texture file path...")
        path_edit.editingFinished.connect(lambda: self._apply_texture_path(node_name, tex_attr, path_edit.text()))
        lay.addWidget(path_edit)

        load_btn = QtWidgets.QPushButton("Load / Replace Texture...")
        load_btn.setObjectName("PrimaryBtn")
        load_btn.setFixedHeight(27)
        load_btn.clicked.connect(lambda: self._browse_and_replace_texture(node_name, tex_attr, path_edit))
        lay.addWidget(load_btn)

        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setSpacing(5)

        reload_btn = QtWidgets.QPushButton("Reload")
        reload_btn.setFixedHeight(24)
        reload_btn.setToolTip("Reload texture from disk in Maya & refresh preview")
        reload_btn.clicked.connect(lambda: self._reload_texture(node_name))
        btn_row.addWidget(reload_btn, 1)

        folder_btn = QtWidgets.QPushButton("Open Folder")
        folder_btn.setFixedHeight(24)
        folder_btn.setToolTip("Open containing folder in Explorer")
        folder_btn.clicked.connect(lambda: self._open_folder(path_edit.text()))
        btn_row.addWidget(folder_btn, 1)
        lay.addLayout(btn_row)

        cs_info = maya_bridge.get_plug_info(node_name, "colorSpace")
        if cs_info.get("exists"):
            cs_row = QtWidgets.QHBoxLayout()
            cs_lbl = QtWidgets.QLabel("Color Space")
            cs_lbl.setStyleSheet("color: #E0E0E0; font-size: 11px; font-weight: 600; border: none; background: transparent;")
            cs_row.addWidget(cs_lbl)

            cs_combo = QtWidgets.QComboBox()
            cs_combo.setFixedHeight(24)
            cs_combo.installEventFilter(self._wheel_filter)
            spaces = maya_bridge.get_color_spaces()
            cur_cs = str(cs_info.get("value") or "")
            if cur_cs and cur_cs not in spaces:
                spaces.insert(0, cur_cs)
            cs_combo.addItems(spaces)
            if cur_cs:
                cs_combo.setCurrentText(cur_cs)
            cs_combo.currentTextChanged.connect(lambda text: self._apply_value(node_name, "colorSpace", text, node_name))
            cs_row.addWidget(cs_combo, 1)
            lay.addLayout(cs_row)

        self._form.addWidget(card)

    def _apply_texture_path(self, node: str, attr: str, path: str) -> None:
        evict_texture_cache(path)
        if maya_bridge.set_plug_value(node, attr, path):
            self.plug_changed.emit(node)
            self.inspect_node(node, force=True)

    def _browse_and_replace_texture(self, node: str, attr: str, edit: QtWidgets.QLineEdit) -> None:
        start_dir = os.path.dirname(edit.text()) if edit.text() else ""
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            f"Load / Replace Texture — {node}",
            start_dir,
            "Images (*.png *.jpg *.jpeg *.tif *.tiff *.exr *.tx *.hdr *.tga);;All Files (*.*)",
        )
        if path:
            edit.setText(path)
            self._apply_texture_path(node, attr, path)

    def _reload_texture(self, node: str) -> None:
        fsum = maya_bridge.get_file_summary(node)
        evict_texture_cache(fsum.get("path", ""))
        maya_bridge.reload_file_texture(node)
        self.plug_changed.emit(node)
        self.inspect_node(node, force=True)

    @staticmethod
    def _open_folder(path: str) -> None:
        folder = os.path.dirname(path) if path else ""
        if folder and os.path.isdir(folder):
            try:
                subprocess.Popen(["explorer", os.path.normpath(folder)])
            except Exception:
                pass

    def _build_grouped_material_ui(self, node_name: str, node_type: str) -> set[str]:
        import maya.cmds as cmds

        sections = MATERIAL_SECTIONS.get(node_type, [])
        used_attrs: set[str] = set()
        for sec_title, default_open, specs in sections:
            present_specs: list[AttrSpec] = []
            has_activity = False
            for attr, label, rng, map_mode in specs:
                plug = f"{node_name}.{attr}"
                if not cmds.objExists(plug):
                    continue
                present_specs.append((attr, label, rng, map_mode))
                used_attrs.add(attr)
                if cmds.listConnections(plug, source=True, destination=False):
                    has_activity = True
                elif attr.endswith(("_weight", "_amount", "transmission", "subsurface", "coat", "sheen", "emission")) or attr in (
                    "refr_weight",
                    "ms_amount",
                    "coat_weight",
                    "sheen_weight",
                    "thinfilm_thickness",
                    "emission_weight",
                    "transmissionWeight",
                    "subsurfaceWeight",
                    "fuzzWeight",
                    "coatWeight",
                    "thinFilmWeight",
                    "emissionLuminance",
                ):
                    try:
                        v = cmds.getAttr(plug)
                        if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) > 0.001:
                            has_activity = True
                    except Exception:
                        pass

            if not present_specs:
                continue

            should_expand = default_open or has_activity
            self._build_lazy_spec_section(
                sec_title,
                node_name,
                present_specs,
                expanded=should_expand,
                has_active=has_activity,
            )
        return used_attrs

    def _add_uv_section(self, p2d_node: str, owner_file_node: str) -> None:
        def populate(sec: _CollapsibleSection) -> None:
            for attr, lbl in (("repeatUV", "Repeat UV"), ("offset", "Offset UV")):
                info = maya_bridge.get_plug_info(p2d_node, attr)
                if info.get("exists") and isinstance(info.get("value"), (list, tuple)) and len(info["value"]) >= 2:
                    self._add_float2_row(p2d_node, attr, lbl, info["value"], sec.body_layout, notify_node=owner_file_node, section=sec)

            rot_info = maya_bridge.get_plug_info(p2d_node, "rotateUV")
            if rot_info.get("exists"):
                self._add_attr_row(
                    rot_info,
                    sec.body_layout,
                    notify_node=owner_file_node,
                    label_override="Rotate UV",
                    range_override=(-180.0, 180.0),
                    map_mode="none",
                    section=sec,
                )

        sec = _CollapsibleSection(f"UV Placement ({p2d_node})", expanded=True, lazy_builder=populate)
        self._add_section(sec)

    @staticmethod
    def _make_label(text: str, tooltip: str) -> QtWidgets.QLabel:
        lbl = QtWidgets.QLabel(text)
        lbl.setFixedWidth(128)
        lbl.setFixedHeight(22)
        lbl.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        lbl.setStyleSheet("color: #DCDCDC; font-size: 12px; font-weight: 500; border: none; background: transparent;")
        lbl.setToolTip(tooltip)
        f = lbl.font()
        f.setPixelSize(12)
        fm = QtGui.QFontMetrics(f)
        elided = fm.elidedText(text, QtCore.Qt.ElideRight, 125)
        lbl.setText(elided)
        return lbl

    def _make_double_spin(self, val: float, step: float = 0.02, width: int = 52) -> QtWidgets.QDoubleSpinBox:
        sp = QtWidgets.QDoubleSpinBox()
        sp.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
        sp.setFixedHeight(22)
        if width > 0:
            sp.setFixedWidth(width)
        sp.setStyleSheet(_CONTROL_FIELD_QSS)
        sp.setDecimals(3)
        sp.setRange(-100000.0, 100000.0)
        sp.setSingleStep(step)
        sp.setValue(val)
        sp.installEventFilter(self._wheel_filter)
        sp.setAcceptDrops(False)
        return sp

    def _on_header_node_dropped(self, src_node: str) -> None:
        self.inspect_node(src_node)
        self.select_node_requested.emit(src_node)

    def _perform_drop_connect(
        self,
        src_node: str,
        src_attr: str,
        dst_node: str,
        dst_attr: str,
    ) -> None:
        with maya_bridge.suppress_scene_monitor():
            ok, msg = maya_bridge.connect_plugs(src_node, src_attr, dst_node, dst_attr)
        self.status_message.emit(msg)
        if ok:
            self.connection_made.emit(src_node, src_attr, dst_node, dst_attr)
            target_node = self._current_node or dst_node
            QtCore.QTimer.singleShot(
                0,
                lambda n=target_node: (
                    self.inspect_node(n, force=True)
                    if shiboken.isValid(self) and (self._current_node == n or not self._current_node)
                    else None
                ),
            )

    def _on_image_dropped_on_attr(
        self,
        dst_node: str,
        dst_attr: str,
        path: str,
        as_bump: bool,
    ) -> None:
        with maya_bridge.suppress_scene_monitor():
            created = maya_bridge.quick_map_texture_to_plug(
                dst_node,
                dst_attr,
                texture_path=path,
                as_bump=as_bump,
            )
        if created:
            self.status_message.emit(f"Mapped {os.path.basename(path)} -> {dst_node}.{dst_attr}")
            self.texture_mapped.emit(list(created), dst_node, dst_attr)
            target_node = self._current_node or dst_node
            QtCore.QTimer.singleShot(
                0,
                lambda n=target_node: (
                    self.inspect_node(n, force=True)
                    if shiboken.isValid(self) and (self._current_node == n or not self._current_node)
                    else None
                ),
            )

    def _on_node_dropped_on_attr(
        self,
        src_node: str,
        dst_node: str,
        dst_attr: str,
        global_pos: QtCore.QPoint,
    ) -> None:
        src_attr = maya_bridge.get_best_output_attr(src_node)
        if not src_attr:
            self.status_message.emit(f"No connectable output found on {src_node}")
            return
        options = maya_bridge.get_channel_picker_options(src_node, src_attr, dst_node, dst_attr)
        if options:
            menu = QtWidgets.QMenu(self)
            for actual_attr, label in options:
                act = QAction(label, menu)
                act.triggered.connect(
                    lambda _=False, a=actual_attr: self._perform_drop_connect(
                        src_node, a, dst_node, dst_attr
                    )
                )
                menu.addAction(act)
            if hasattr(menu, "exec"):
                menu.exec(global_pos)
            else:
                menu.exec_(global_pos)
        else:
            self._perform_drop_connect(src_node, src_attr, dst_node, dst_attr)

    def _add_float2_row(
        self,
        node: str,
        attr: str,
        label: str,
        val: list | tuple,
        target_layout: QtWidgets.QLayout,
        notify_node: str,
        section: _CollapsibleSection | None = None,
    ) -> None:
        box = _DropAttrRow(
            node,
            attr,
            self._on_node_dropped_on_attr,
            map_mode="none",
            on_image_dropped=self._on_image_dropped_on_attr,
        )
        box.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        box.setFixedHeight(26)
        h = QtWidgets.QHBoxLayout(box)
        h.setContentsMargins(0, 1, 0, 1)
        h.setSpacing(5)

        lbl = self._make_label(label, f"{node}.{attr}")
        h.addWidget(lbl)

        u_spin = self._make_double_spin(float(val[0]), step=0.1, width=0)
        v_spin = self._make_double_spin(float(val[1]), step=0.1, width=0)

        def on_changed(_=None) -> None:
            if maya_bridge.set_plug_value(node, attr, [float(u_spin.value()), float(v_spin.value())]):
                self.plug_changed.emit(notify_node)

        u_spin.valueChanged.connect(on_changed)
        v_spin.valueChanged.connect(on_changed)

        h.addWidget(u_spin, 1)
        h.addWidget(v_spin, 1)

        spacer = QtWidgets.QWidget()
        spacer.setFixedSize(21, 21)
        spacer.setStyleSheet("background: transparent; border: none;")
        h.addWidget(spacer)

        f2_info = maya_bridge.get_plug_info(node, attr)
        if f2_info.get("exists"):
            self._style_row_label_state(lbl, label, f2_info)
            if f2_info.get("is_locked"):
                u_spin.setEnabled(False)
                v_spin.setEnabled(False)
            self._attach_row_context_menu(box, [lbl, u_spin, v_spin, spacer], f2_info, notify_node)

        target_layout.addWidget(box)
        if section is not None:
            section.register_row(box, label, attr)

    @staticmethod
    def _style_row_label_state(lbl: QtWidgets.QLabel, base_text: str, info: dict[str, Any]) -> None:
        is_locked = bool(info.get("is_locked"))
        is_keyed = bool(info.get("is_keyed"))
        has_expr = bool(info.get("has_expression"))
        tags: list[str] = []
        if is_locked:
            tags.append("Locked")
        if is_keyed:
            tags.append("Keyed")
        if has_expr:
            tags.append("Expression")
        if tags:
            lbl.setToolTip(f"{lbl.toolTip()}  [{', '.join(tags)}]")

        text = f"🔒 {base_text}" if is_locked else base_text
        f = lbl.font()
        f.setPixelSize(12)
        fm = QtGui.QFontMetrics(f)
        lbl.setText(fm.elidedText(text, QtCore.Qt.ElideRight, 125))

        if is_locked:
            lbl.setStyleSheet("color: #8E9AA8; font-size: 12px; font-weight: 500; border: none; background: transparent;")
        elif is_keyed:
            lbl.setStyleSheet("color: #FF8E8E; font-size: 12px; font-weight: 600; border: none; background: transparent;")
        elif has_expr:
            lbl.setStyleSheet("color: #C59BFF; font-size: 12px; font-weight: 600; border: none; background: transparent;")

    @staticmethod
    def _classify_plug_copy_kind(info: dict[str, Any]) -> tuple[str, Any] | None:
        val = info.get("value")
        attr_type = str(info.get("attr_type") or "")
        if info.get("is_connected") or val is None:
            return None
        if isinstance(val, (list, tuple)) and len(val) == 3:
            return ("vec3", [float(val[0]), float(val[1]), float(val[2])])
        if isinstance(val, (list, tuple)) and len(val) == 2:
            return ("vec2", [float(val[0]), float(val[1])])
        if attr_type == "bool" or isinstance(val, bool):
            return ("bool", bool(val))
        if attr_type in ("enum", "long", "short", "byte") or isinstance(val, int):
            return ("int", int(val))
        if isinstance(val, float) or attr_type in ("double", "float", "doubleLinear", "doubleAngle"):
            return ("float", float(val))
        if attr_type == "string" or isinstance(val, str):
            return ("str", str(val))
        return None

    @staticmethod
    def _coerce_pasted_value(copied: tuple[str, Any] | None, info: dict[str, Any]) -> Any:
        if copied is None:
            return None
        src_kind, src_val = copied
        attr_type = str(info.get("attr_type") or "")
        cur_val = info.get("value")

        if info.get("is_color") or (isinstance(cur_val, (list, tuple)) and len(cur_val) == 3):
            if src_kind == "vec3":
                return list(src_val)
            if src_kind in ("float", "int"):
                f = float(src_val)
                return [f, f, f]
            return None
        if isinstance(cur_val, (list, tuple)) and len(cur_val) == 2:
            if src_kind == "vec2":
                return list(src_val)
            if src_kind in ("float", "int"):
                f = float(src_val)
                return [f, f]
            return None
        if attr_type == "bool" or isinstance(cur_val, bool):
            if src_kind in ("bool", "int", "float"):
                return bool(src_val)
            return None
        if attr_type in ("enum", "long", "short", "byte") or isinstance(cur_val, int):
            if src_kind in ("int", "float", "bool"):
                return int(round(float(src_val)))
            return None
        if isinstance(cur_val, float) or attr_type in ("double", "float", "doubleLinear", "doubleAngle"):
            if src_kind in ("float", "int", "bool"):
                return float(src_val)
            return None
        if attr_type == "string" or isinstance(cur_val, str):
            return str(src_val)
        return None

    def _attach_row_context_menu(
        self,
        box: _DropAttrRow,
        widgets: list[QtWidgets.QWidget],
        info: dict[str, Any],
        emit_target: str,
    ) -> None:
        def open_menu(global_pos: QtCore.QPoint) -> None:
            self._show_attr_context_menu(info["node"], info["attr"], emit_target, global_pos)

        box.set_context_menu_handler(open_menu)
        for w in widgets:
            if w is None:
                continue
            w.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            w.customContextMenuRequested.connect(
                lambda p, widget=w: open_menu(widget.mapToGlobal(p))
            )

    def _schedule_node_refresh(self, node_to_inspect: str) -> None:
        QtCore.QTimer.singleShot(
            0,
            lambda n=node_to_inspect: (
                self.inspect_node(n, force=True)
                if shiboken.isValid(self) and self._current_node == n
                else None
            ),
        )

    def _show_attr_context_menu(
        self,
        node: str,
        attr: str,
        emit_target: str,
        global_pos: QtCore.QPoint,
    ) -> None:
        info = maya_bridge.get_plug_info(node, attr)
        if not info.get("exists"):
            return
        is_connected = bool(info.get("is_connected"))
        is_keyed = bool(info.get("is_keyed"))
        is_locked = bool(info.get("is_locked"))
        is_writable = bool(info.get("is_writable", True))
        attr_type = str(info.get("attr_type") or "")
        refresh_target = self._current_node or emit_target

        menu = QtWidgets.QMenu(self)

        # Animation actions
        can_key = is_writable and not is_locked and not is_connected and attr_type not in ("string", "message", "generic", "")
        act_set_key = QAction("Set Key", menu)
        act_set_key.setEnabled(can_key)
        act_set_key.triggered.connect(
            lambda: self._ctx_set_key(node, attr, emit_target, refresh_target)
        )
        menu.addAction(act_set_key)

        if is_keyed:
            act_del_key = QAction("Delete Key (Current Frame)", menu)
            act_del_key.setEnabled(not is_locked)
            act_del_key.triggered.connect(
                lambda: self._ctx_delete_key(node, attr, False, emit_target, refresh_target)
            )
            menu.addAction(act_del_key)

            act_del_all = QAction("Delete All Keys", menu)
            act_del_all.setEnabled(not is_locked)
            act_del_all.triggered.connect(
                lambda: self._ctx_delete_key(node, attr, True, emit_target, refresh_target)
            )
            menu.addAction(act_del_all)

        menu.addSeparator()

        if is_connected:
            src = str(info.get("connected_from") or "")
            src_node = src.split(".", 1)[0] if "." in src else src
            act_break = QAction("Break Connection", menu)
            act_break.setEnabled(not is_locked)
            act_break.triggered.connect(lambda: self._disconnect_attr(node, attr))
            menu.addAction(act_break)

            if src_node:
                act_go = QAction(f"Select Connected Node ({src_node})", menu)
                act_go.triggered.connect(lambda _=False, sn=src_node: self.select_node_requested.emit(sn))
                menu.addAction(act_go)

        if attr_type not in ("string", "message", "generic", ""):
            act_expr = QAction("Create / Edit Expression...", menu)
            act_expr.setEnabled(not is_locked and not is_connected)
            act_expr.triggered.connect(lambda: maya_bridge.open_expression_editor(node, attr))
            menu.addAction(act_expr)

        menu.addSeparator()

        # Value copy / paste / reset
        copied_pair = self._classify_plug_copy_kind(info)
        act_copy_val = QAction("Copy Value", menu)
        act_copy_val.setEnabled(copied_pair is not None)
        act_copy_val.triggered.connect(lambda _=False, cp=copied_pair: self._ctx_copy_value(cp))
        menu.addAction(act_copy_val)

        paste_val = self._coerce_pasted_value(self._copied_attr_value, info)
        act_paste_val = QAction("Paste Value", menu)
        act_paste_val.setEnabled(paste_val is not None and not is_locked and not is_connected and is_writable)
        act_paste_val.triggered.connect(
            lambda _=False, pv=paste_val: self._ctx_paste_value(node, attr, pv, emit_target, refresh_target)
        )
        menu.addAction(act_paste_val)

        act_reset = QAction("Reset to Default", menu)
        act_reset.setEnabled(not is_locked and not is_connected and is_writable)
        act_reset.triggered.connect(
            lambda: self._ctx_reset_default(node, attr, emit_target, refresh_target)
        )
        menu.addAction(act_reset)

        menu.addSeparator()

        act_lock = QAction("Unlock Attribute" if is_locked else "Lock Attribute", menu)
        act_lock.triggered.connect(
            lambda: self._ctx_set_locked(node, attr, not is_locked, emit_target, refresh_target)
        )
        menu.addAction(act_lock)

        act_copy_plug = QAction(f"Copy Plug Name ({node}.{attr})", menu)
        act_copy_plug.triggered.connect(
            lambda: QtWidgets.QApplication.clipboard().setText(f"{node}.{attr}")
        )
        menu.addAction(act_copy_plug)

        if hasattr(menu, "exec"):
            menu.exec(global_pos)
        else:
            menu.exec_(global_pos)

    def _ctx_set_key(self, node: str, attr: str, emit_target: str, refresh_target: str) -> None:
        if maya_bridge.set_plug_keyframe(node, attr):
            self.plug_changed.emit(emit_target)
            self.status_message.emit(f"Set keyframe on {node}.{attr}")
            self._schedule_node_refresh(refresh_target)

    def _ctx_delete_key(self, node: str, attr: str, all_keys: bool, emit_target: str, refresh_target: str) -> None:
        if maya_bridge.delete_plug_keyframe(node, attr, all_keys=all_keys):
            self.plug_changed.emit(emit_target)
            self.status_message.emit(f"Deleted {'all keys' if all_keys else 'key'} on {node}.{attr}")
            self._schedule_node_refresh(refresh_target)

    def _ctx_copy_value(self, pair: tuple[str, Any] | None) -> None:
        if pair is None:
            return
        self._copied_attr_value = pair
        QtWidgets.QApplication.clipboard().setText(str(pair[1]))
        self.status_message.emit(f"Copied value: {pair[1]}")

    def _ctx_paste_value(self, node: str, attr: str, val: Any, emit_target: str, refresh_target: str) -> None:
        if val is None:
            return
        self._apply_value(node, attr, val, emit_target)
        self.status_message.emit(f"Pasted value to {node}.{attr}")
        self._schedule_node_refresh(refresh_target)

    def _ctx_reset_default(self, node: str, attr: str, emit_target: str, refresh_target: str) -> None:
        if maya_bridge.reset_plug_to_default(node, attr):
            if self._preview_sphere is not None and self._preview_sphere.isVisible():
                self._refresh_sphere_preview(node)
            self.plug_changed.emit(emit_target)
            self.status_message.emit(f"Reset {node}.{attr} to default")
            self._schedule_node_refresh(refresh_target)

    def _ctx_set_locked(self, node: str, attr: str, locked: bool, emit_target: str, refresh_target: str) -> None:
        if maya_bridge.set_plug_locked(node, attr, locked):
            self.plug_changed.emit(emit_target)
            self.status_message.emit(f"{'Locked' if locked else 'Unlocked'} {node}.{attr}")
            self._schedule_node_refresh(refresh_target)

    def _open_presets_menu(self) -> None:
        if not self._current_node or not self._current_type:
            return
        node = self._current_node
        ntype = self._current_type
        presets = maya_bridge.list_node_presets(ntype)
        user_list = presets.get("user", [])
        factory_list = presets.get("factory", [])

        menu = QtWidgets.QMenu(self)
        act_save = QAction(f"Save {ntype} Preset...", menu)
        act_save.triggered.connect(self._save_preset_dialog)
        menu.addAction(act_save)
        menu.addSeparator()

        def _populate_preset_submenu(sub: QtWidgets.QMenu, p_name: str, p_path: str, is_user: bool) -> None:
            for lbl, blend in (
                ("Replace (100%)", 1.0),
                ("Blend 75%", 0.75),
                ("Blend 50%", 0.50),
                ("Blend 25%", 0.25),
                ("Blend 10%", 0.10),
            ):
                act = QAction(lbl, sub)
                act.triggered.connect(
                    lambda _=False, pn=p_name, pp=p_path, b=blend: self._apply_preset(pn, pp, b)
                )
                sub.addAction(act)
            if is_user:
                sub.addSeparator()
                act_del = QAction("Delete Preset", sub)
                act_del.triggered.connect(
                    lambda _=False, pn=p_name, pp=p_path: self._delete_preset(pn, pp)
                )
                sub.addAction(act_del)

        if user_list:
            for item in user_list:
                sub = menu.addMenu(item["name"])
                _populate_preset_submenu(sub, item["name"], item["path"], is_user=True)

        if factory_list:
            if len(factory_list) <= 12:
                if user_list:
                    menu.addSeparator()
                hdr = QAction("Built-in Presets", menu)
                hdr.setEnabled(False)
                menu.addAction(hdr)
                for item in factory_list:
                    sub = menu.addMenu(item["name"])
                    _populate_preset_submenu(sub, item["name"], item["path"], is_user=False)
            else:
                built_in_menu = menu.addMenu(f"Built-in Presets ({len(factory_list)})")
                for item in factory_list:
                    sub = built_in_menu.addMenu(item["name"])
                    _populate_preset_submenu(sub, item["name"], item["path"], is_user=False)

        if not user_list and not factory_list:
            empty_act = QAction("(No saved presets for this node type)", menu)
            empty_act.setEnabled(False)
            menu.addAction(empty_act)

        menu.addSeparator()
        act_open_dir = QAction("Open User Presets Folder", menu)
        act_open_dir.triggered.connect(lambda: self._open_presets_folder(ntype))
        menu.addAction(act_open_dir)

        gpos = self._presets_btn.mapToGlobal(QtCore.QPoint(0, self._presets_btn.height()))
        if hasattr(menu, "exec"):
            menu.exec(gpos)
        else:
            menu.exec_(gpos)

    def _save_preset_dialog(self) -> None:
        if not self._current_node or not self._current_type:
            return
        node = self._current_node
        ntype = self._current_type
        preset_name, ok = QtWidgets.QInputDialog.getText(
            self,
            f"Save {ntype} Preset",
            "Preset name:",
            QtWidgets.QLineEdit.Normal,
            node,
        )
        clean = os.path.splitext((preset_name or "").strip())[0]
        if not ok or not clean:
            return
        target = os.path.join(maya_bridge.get_user_preset_dir(ntype), f"{clean}.mel")
        if os.path.isfile(target):
            ans = QtWidgets.QMessageBox.question(
                self,
                "Overwrite Preset",
                f"Preset '{clean}' already exists for {ntype}. Overwrite?",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No,
            )
            if ans != QtWidgets.QMessageBox.Yes:
                return
        out = maya_bridge.save_node_preset(node, clean, overwrite=True)
        if out:
            self.status_message.emit(f"Saved preset '{clean}' for {ntype}")
        else:
            self.status_message.emit(f"Failed to save preset '{clean}'")

    def _apply_preset(self, preset_name: str, preset_path: str, blend: float) -> None:
        if not self._current_node:
            return
        node = self._current_node
        with maya_bridge.suppress_scene_monitor():
            ok = maya_bridge.apply_node_preset(node, preset_path, blend=blend)
        if ok:
            self.inspect_node(node, force=True)
            self.plug_changed.emit(node)
            self.status_message.emit(
                f"Applied preset '{preset_name}' ({int(round(blend * 100))}%) to {node}"
            )
        else:
            self.status_message.emit(f"Failed to apply preset '{preset_name}'")

    def _delete_preset(self, preset_name: str, preset_path: str) -> None:
        ans = QtWidgets.QMessageBox.question(
            self,
            "Delete Preset",
            f"Delete user preset '{preset_name}'?",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if ans != QtWidgets.QMessageBox.Yes:
            return
        if maya_bridge.delete_user_preset(preset_path):
            self.status_message.emit(f"Deleted preset '{preset_name}'")
        else:
            self.status_message.emit(f"Could not delete preset '{preset_name}'")

    @staticmethod
    def _open_presets_folder(node_type: str) -> None:
        folder = maya_bridge.get_user_preset_dir(node_type)
        os.makedirs(folder, exist_ok=True)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(folder))

    def _add_attr_row(
        self,
        info: dict[str, Any],
        target_layout: QtWidgets.QLayout,
        notify_node: str | None = None,
        label_override: str | None = None,
        range_override: tuple[float, float] | None = None,
        map_mode: str = "",
        section: _CollapsibleSection | None = None,
    ) -> QtWidgets.QWidget:
        node = info["node"]
        attr = info["attr"]
        attr_type = info["attr_type"]
        val = info["value"]
        emit_target = notify_node or node
        display_label = label_override or info.get("nice_name") or attr

        box = _DropAttrRow(
            node,
            attr,
            self._on_node_dropped_on_attr,
            map_mode=map_mode,
            on_image_dropped=self._on_image_dropped_on_attr,
        )
        box.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        box.setFixedHeight(26)
        row = QtWidgets.QHBoxLayout(box)
        row.setContentsMargins(0, 1, 0, 1)
        row.setSpacing(5)

        row_lbl = self._make_label(display_label, f"{display_label} ({node}.{attr})")
        self._style_row_label_state(row_lbl, display_label, info)
        row.addWidget(row_lbl)

        is_locked = bool(info.get("is_locked"))
        row_widgets: list[QtWidgets.QWidget] = [row_lbl]

        # Connected state: neutral light gray-white pill + Go + Disconnect
        if info.get("is_connected"):
            src = info.get("connected_from", "")
            src_node = src.split(".", 1)[0] if "." in src else src

            chip = QtWidgets.QLabel(src)
            chip.setFixedHeight(22)
            chip.setMinimumWidth(40)
            chip.setToolTip(f"Connected from {src}")
            chip.setStyleSheet(
                "color: #F5F5F5; background-color: #5C5C5C; "
                "border: 1px solid #828282; border-radius: 2px; "
                "padding: 0px 5px; font-size: 12px;"
            )
            row.addWidget(chip, 1)

            go_btn = QtWidgets.QPushButton("→")
            go_btn.setFixedSize(22, 22)
            go_btn.setStyleSheet("padding: 0px; font-size: 12px; font-weight: 700;")
            go_btn.setToolTip(f"Select {src_node} in graph")
            go_btn.clicked.connect(lambda: self.select_node_requested.emit(src_node))
            row.addWidget(go_btn)

            unlink_btn = QtWidgets.QPushButton("×")
            unlink_btn.setFixedSize(22, 22)
            unlink_btn.setStyleSheet("padding: 0px; font-size: 14px; font-weight: 700;")
            unlink_btn.setToolTip("Disconnect")
            unlink_btn.setEnabled(not is_locked)
            unlink_btn.clicked.connect(lambda: self._disconnect_attr(node, attr))
            row.addWidget(unlink_btn)

            row_widgets.extend([chip, go_btn, unlink_btn])
            self._attach_row_context_menu(box, row_widgets, info, emit_target)

            target_layout.addWidget(box)
            if section is not None:
                section.register_row(box, display_label, attr)
            return box

        can_map = False

        # 1. Color / float3 usedAsColor: solid swatch + Value slider (Maya attrColorSliderGrp)
        if info.get("is_color") and isinstance(val, (list, tuple)) and len(val) >= 3:
            rgb = [max(0.0, min(1.0, float(c))) for c in val[:3]]
            swatch_btn = QtWidgets.QPushButton("")
            swatch_btn.setFixedSize(46, 20)
            swatch_btn.setToolTip(f"R {rgb[0]:.3f}  G {rgb[1]:.3f}  B {rgb[2]:.3f}  (Click to pick color)")
            swatch_btn.setStyleSheet(
                f"background-color: rgb({int(rgb[0]*255)}, {int(rgb[1]*255)}, {int(rgb[2]*255)}); "
                "border: 1px solid #222222; border-radius: 2px; padding: 0px;"
            )

            col_state = {"qcol": QtGui.QColor.fromRgbF(rgb[0], rgb[1], rgb[2])}
            val_slider = _MayaSlider()
            val_slider.setRange(0, 1000)
            init_v = max(rgb[0], rgb[1], rgb[2])
            val_slider.setValue(int(round(max(0.0, min(1.0, init_v)) * 1000)))

            def sync_swatch(new_rgb: list[float]) -> None:
                swatch_btn.setStyleSheet(
                    f"background-color: rgb({int(new_rgb[0]*255)}, {int(new_rgb[1]*255)}, {int(new_rgb[2]*255)}); "
                    "border: 1px solid #222222; border-radius: 2px; padding: 0px;"
                )
                swatch_btn.setToolTip(f"R {new_rgb[0]:.3f}  G {new_rgb[1]:.3f}  B {new_rgb[2]:.3f}  (Click to pick color)")

            def on_val_slide(pos: int) -> None:
                target_v = max(0.0, min(1.0, pos / 1000.0))
                qc = col_state["qcol"]
                h_hue = qc.hsvHueF()
                s_sat = qc.hsvSaturationF()
                if h_hue < 0.0:
                    new_col = QtGui.QColor.fromRgbF(target_v, target_v, target_v)
                else:
                    new_col = QtGui.QColor.fromHsvF(h_hue, s_sat, target_v)
                new_rgb = [new_col.redF(), new_col.greenF(), new_col.blueF()]
                col_state["qcol"] = new_col
                sync_swatch(new_rgb)
                self._apply_value(node, attr, new_rgb, emit_target)

            def on_pick() -> None:
                dlg = QtWidgets.QColorDialog(col_state["qcol"], self)
                dlg.setWindowTitle(f"{node}.{attr}")
                if exec_dialog(dlg):
                    chosen = dlg.currentColor()
                    new_rgb = [chosen.redF(), chosen.greenF(), chosen.blueF()]
                    col_state["qcol"] = chosen
                    sync_swatch(new_rgb)
                    val_slider.blockSignals(True)
                    val_slider.setValue(int(round(max(new_rgb) * 1000)))
                    val_slider.blockSignals(False)
                    self._apply_value(node, attr, new_rgb, emit_target)

            val_slider.valueChanged.connect(on_val_slide)
            swatch_btn.clicked.connect(on_pick)
            row.addWidget(swatch_btn)
            row.addWidget(val_slider, 1)
            row_widgets.extend([swatch_btn, val_slider])
            can_map = map_mode != "none"

        # 2. Vector3 / non-color float3
        elif isinstance(val, (list, tuple)) and len(val) == 3:
            if map_mode == "bump":
                hint = QtWidgets.QLabel("Not connected")
                hint.setFixedHeight(21)
                hint.setStyleSheet(
                    "color: #A8A8A8; background-color: #2A2A2A; border: 1px solid #4E4E4E; "
                    "border-radius: 2px; padding: 0px 6px; font-size: 11px;"
                )
                row.addWidget(hint, 1)
                row_widgets.append(hint)
            else:
                sx = self._make_double_spin(float(val[0]), width=0)
                sy = self._make_double_spin(float(val[1]), width=0)
                sz = self._make_double_spin(float(val[2]), width=0)

                def on_vec3(_=None) -> None:
                    self._apply_value(node, attr, [float(sx.value()), float(sy.value()), float(sz.value())], emit_target)

                sx.valueChanged.connect(on_vec3)
                sy.valueChanged.connect(on_vec3)
                sz.valueChanged.connect(on_vec3)
                row.addWidget(sx, 1)
                row.addWidget(sy, 1)
                row.addWidget(sz, 1)
                row_widgets.extend([sx, sy, sz])
            can_map = map_mode != "none"

        # 3. Float2
        elif isinstance(val, (list, tuple)) and len(val) == 2:
            su = self._make_double_spin(float(val[0]), step=0.1, width=0)
            sv = self._make_double_spin(float(val[1]), step=0.1, width=0)

            def on_vec2(_=None) -> None:
                self._apply_value(node, attr, [float(su.value()), float(sv.value())], emit_target)

            su.valueChanged.connect(on_vec2)
            sv.valueChanged.connect(on_vec2)
            row.addWidget(su, 1)
            row.addWidget(sv, 1)
            row_widgets.extend([su, sv])
            can_map = map_mode != "none"

        # 4. File path / ColorSpace string controls
        elif map_mode == "colorspace":
            cs_combo = QtWidgets.QComboBox()
            cs_combo.setFixedHeight(22)
            cs_combo.installEventFilter(self._wheel_filter)
            spaces = maya_bridge.get_color_spaces()
            cur_cs = str(val or "")
            if cur_cs and cur_cs not in spaces:
                spaces.insert(0, cur_cs)
            cs_combo.addItems(spaces)
            if cur_cs:
                cs_combo.setCurrentText(cur_cs)
            cs_combo.currentTextChanged.connect(lambda text: self._apply_value(node, attr, text, emit_target))
            row.addWidget(cs_combo, 1)
            row_widgets.append(cs_combo)

        elif map_mode == "file" or attr in ("fileTextureName", "tex0"):
            edit = QtWidgets.QLineEdit(str(val or ""))
            edit.setFixedHeight(21)
            edit.setStyleSheet(_CONTROL_FIELD_QSS)
            edit.editingFinished.connect(lambda e=edit: self._apply_value(node, attr, e.text(), emit_target))
            row.addWidget(edit, 1)
            browse = QtWidgets.QPushButton("...")
            browse.setFixedSize(24, 21)
            browse.setStyleSheet("padding: 0px;")
            browse.clicked.connect(lambda e=edit: self._browse_file(node, attr, e, emit_target))
            row.addWidget(browse)
            row_widgets.extend([edit, browse])

        elif attr_type == "string":
            edit = QtWidgets.QLineEdit(str(val or ""))
            edit.setFixedHeight(21)
            edit.setStyleSheet(_CONTROL_FIELD_QSS)
            edit.setAcceptDrops(False)
            edit.editingFinished.connect(lambda e=edit: self._apply_value(node, attr, e.text(), emit_target))
            row.addWidget(edit, 1)
            row_widgets.append(edit)

        # 5. Enum (with exact Maya integer value mapping)
        elif attr_type == "enum" and (info.get("enum_pairs") or info.get("enum_items")):
            combo = QtWidgets.QComboBox()
            combo.setFixedHeight(22)
            combo.installEventFilter(self._wheel_filter)
            pairs = info.get("enum_pairs") or [(lbl, idx) for idx, lbl in enumerate(info.get("enum_items", []))]
            cur_idx = 0
            for i, (lbl, ival) in enumerate(pairs):
                combo.addItem(lbl, ival)
                if isinstance(val, int) and val == ival:
                    cur_idx = i
            combo.setCurrentIndex(cur_idx)
            combo.currentIndexChanged.connect(
                lambda idx, cb=combo: self._apply_value(node, attr, int(cb.itemData(idx)), emit_target)
            )
            row.addWidget(combo, 1)
            row_widgets.append(combo)

        # 6. Bool
        elif attr_type == "bool" or isinstance(val, bool):
            chk = QtWidgets.QCheckBox()
            chk.setStyleSheet(_CHECKBOX_QSS)
            chk.setChecked(bool(val))
            chk.toggled.connect(lambda state: self._apply_value(node, attr, bool(state), emit_target))
            row.addWidget(chk, 1)
            row_widgets.append(chk)

        # 7. Float / Double: compact spinbox on LEFT + Maya neutral slider on RIGHT
        elif isinstance(val, float) or attr_type in ("double", "float", "doubleLinear", "doubleAngle"):
            fval = float(val or 0.0)
            if range_override is not None:
                smin, smax = range_override
            elif info.get("soft_min") is not None and info.get("soft_max") is not None:
                smin, smax = float(info["soft_min"]), float(info["soft_max"])
            else:
                smin = float(info["min"]) if info.get("min") is not None else 0.0
                smax = float(info["max"]) if info.get("max") is not None else max(1.0, abs(fval) * 2.0)
            if smax <= smin:
                smax = smin + 1.0

            spin = self._make_double_spin(fval, step=0.02, width=52)
            slider = _MayaSlider()
            slider.setRange(0, 1000)
            clamped = max(smin, min(smax, fval))
            slider.setValue(int(round(((clamped - smin) / (smax - smin)) * 1000)))

            def on_slider(pos: int, sp=spin, mn=smin, mx=smax) -> None:
                v = mn + (pos / 1000.0) * (mx - mn)
                sp.blockSignals(True)
                sp.setValue(v)
                sp.blockSignals(False)
                self._apply_value(node, attr, float(v), emit_target)

            def on_spin(v: float, sl=slider, mn=smin, mx=smax) -> None:
                sl.blockSignals(True)
                c = max(mn, min(mx, v))
                sl.setValue(int(round(((c - mn) / (mx - mn)) * 1000)))
                sl.blockSignals(False)
                self._apply_value(node, attr, float(v), emit_target)

            slider.valueChanged.connect(on_slider)
            spin.valueChanged.connect(on_spin)
            row.addWidget(spin)
            row.addWidget(slider, 1)
            row_widgets.extend([spin, slider])
            can_map = map_mode != "none"

        # 8. Int: compact spinbox (+ neutral slider when bounded with reasonable span)
        elif isinstance(val, int) or attr_type in ("long", "short", "byte"):
            ival = int(val or 0)
            spin = QtWidgets.QSpinBox()
            spin.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
            spin.setFixedHeight(21)
            spin.setStyleSheet(_CONTROL_FIELD_QSS)
            spin.setRange(-1000000, 1000000)
            spin.setValue(ival)
            spin.installEventFilter(self._wheel_filter)
            spin.setAcceptDrops(False)

            imin = imax = None
            if range_override is not None:
                imin, imax = int(range_override[0]), int(range_override[1])
            elif info.get("soft_min") is not None and info.get("soft_max") is not None:
                imin, imax = int(info["soft_min"]), int(info["soft_max"])
            elif info.get("min") is not None and info.get("max") is not None:
                imin, imax = int(info["min"]), int(info["max"])

            if imin is not None and imax is not None and 0 < (imax - imin) <= 10000:
                spin.setFixedWidth(52)
                slider = _MayaSlider()
                slider.setRange(imin, imax)
                slider.setValue(max(imin, min(imax, ival)))

                def on_islider(pos: int, sp=spin) -> None:
                    sp.blockSignals(True)
                    sp.setValue(pos)
                    sp.blockSignals(False)
                    self._apply_value(node, attr, int(pos), emit_target)

                def on_ispin(v: int, sl=slider, mn=imin, mx=imax) -> None:
                    sl.blockSignals(True)
                    sl.setValue(max(mn, min(mx, v)))
                    sl.blockSignals(False)
                    self._apply_value(node, attr, int(v), emit_target)

                slider.valueChanged.connect(on_islider)
                spin.valueChanged.connect(on_ispin)
                row.addWidget(spin)
                row.addWidget(slider, 1)
                row_widgets.extend([spin, slider])
            else:
                spin.valueChanged.connect(lambda v: self._apply_value(node, attr, int(v), emit_target))
                row.addWidget(spin, 1)
                row_widgets.append(spin)

        else:
            ro = QtWidgets.QLabel(str(val))
            ro.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 11px; border: none;")
            row.addWidget(ro, 1)
            row_widgets.append(ro)

        # Right column: aligned 21x21 quick map button (or matching spacer for alignment)
        if map_mode in ("tex", "bump") or (map_mode == "" and can_map):
            is_bump = map_mode == "bump"
            map_btn = QtWidgets.QPushButton("⊞")
            map_btn.setFixedSize(21, 21)
            map_btn.setStyleSheet(
                "QPushButton { background: #484848; border: 1px solid #606060; color: #DCDCDC; "
                "border-radius: 2px; padding: 0px; font-size: 11px; }"
                "QPushButton:hover { background: #5E5E5E; border-color: #828282; }"
            )
            map_btn.setToolTip("Map Bump Texture..." if is_bump else "Map Texture File...")
            map_btn.clicked.connect(lambda _=False, b=is_bump: self.quick_map_requested.emit(node, attr, b))
            row.addWidget(map_btn)
            row_widgets.append(map_btn)
        else:
            spacer = QtWidgets.QWidget()
            spacer.setFixedSize(21, 21)
            spacer.setStyleSheet("background: transparent; border: none;")
            row.addWidget(spacer)
            row_widgets.append(spacer)

        if is_locked:
            for w in row_widgets:
                if w is not row_lbl and not isinstance(w, QtWidgets.QLabel):
                    w.setEnabled(False)

        self._attach_row_context_menu(box, row_widgets, info, emit_target)

        target_layout.addWidget(box)
        if section is not None:
            section.register_row(box, display_label, attr)
        return box

    def _apply_value(self, node: str, attr: str, val: Any, emit_target: str) -> None:
        if maya_bridge.set_plug_value(node, attr, val):
            if node == self._current_node and attr in self._cond_rows:
                try:
                    ival = int(val)
                except (TypeError, ValueError):
                    ival = None
                if ival is not None:
                    for rw, allowed in list(self._cond_rows[attr]):
                        if shiboken.isValid(rw):
                            rw.setVisible(ival in allowed)
                    self._container.updateGeometry()
            if self._preview_sphere is not None and self._preview_sphere.isVisible():
                self._refresh_sphere_preview(node)
            self.plug_changed.emit(emit_target)

    def _browse_file(self, node: str, attr: str, edit: QtWidgets.QLineEdit, emit_target: str) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            f"Select Texture for {node}",
            edit.text() or "",
            "Images (*.png *.jpg *.jpeg *.tif *.tiff *.exr *.tx *.hdr *.tga);;All Files (*.*)",
        )
        if path:
            edit.setText(path)
            self._apply_value(node, attr, path, emit_target)

    def _disconnect_attr(self, node: str, attr: str) -> None:
        with maya_bridge.suppress_scene_monitor():
            removed = maya_bridge.disconnect_input(node, attr)
        if removed:
            self.input_disconnected.emit(node, attr)
            QtCore.QTimer.singleShot(
                0,
                lambda n=node: (
                    self.inspect_node(n, force=True)
                    if shiboken.isValid(self) and (self._current_node == n or not self._current_node)
                    else None
                ),
            )
