"""Dynamic Maya & Redshift node catalog, smart port presets, and fuzzy search."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from . import ae_template

SKIP_BASE_ATTRS = {
    "message",
    "caching",
    "frozen",
    "isHistoricallyInteresting",
    "nodeState",
    "binMembership",
    "version",
    "shaderNodeTemplate",
    "outApiType",
    "outApiClassification",
    "aiUserOptions",
    "aiFilter",
    "aiAutoTx",
    "aiMipBias",
    "aiUseDefaultColor",
    "aiOverride",
    "aiCustomAOVs",
    "aiCurveImplicitUvs",
}

SMART_PORTS: dict[str, dict[str, list[str]]] = {
    "RedshiftStandardMaterial": {
        "in": [
            "base_color",
            "base_color_weight",
            "diffuse_roughness",
            "metalness",
            "refl_color",
            "refl_weight",
            "refl_roughness",
            "refr_color",
            "refr_weight",
            "refr_roughness",
            "ms_color",
            "ms_amount",
            "sheen_color",
            "sheen_weight",
            "thinfilm_thickness",
            "coat_color",
            "coat_weight",
            "coat_roughness",
            "emission_color",
            "emission_weight",
            "opacity_color",
            "bump_input",
            "overall_color",
            "rs_uv_context",
        ],
        "out": ["outColor"],
    },
    "RedshiftOpenPBRMaterial": {
        "in": [
            "base_weight",
            "base_color",
            "base_diffuse_roughness",
            "base_metalness",
            "specular_weight",
            "specular_color",
            "specular_ior",
            "specular_roughness",
            "transmission_weight",
            "transmission_color",
            "subsurface_weight",
            "subsurface_color",
            "fuzz_weight",
            "fuzz_color",
            "coat_weight",
            "coat_color",
            "coat_roughness",
            "thin_film_weight",
            "thin_film_thickness",
            "emission_luminance",
            "emission_color",
            "geometry_opacity",
            "geometry_normal",
            "rs_uv_context",
        ],
        "out": ["outColor"],
    },
    "RedshiftMaterial": {
        "in": [
            "diffuse_color",
            "diffuse_weight",
            "diffuse_roughness",
            "refl_color",
            "refl_weight",
            "refl_roughness",
            "refl_aniso",
            "refl_aniso_rotation",
            "refl_metalness",
            "refl_ior",
            "sheen_color",
            "sheen_weight",
            "refr_color",
            "refr_weight",
            "refr_roughness",
            "refr_ior",
            "ms_amount",
            "ms_color0",
            "coat_color",
            "coat_weight",
            "coat_roughness",
            "overall_color",
            "opacity_color",
            "emission_color",
            "emission_weight",
            "bump_input",
            "rs_uv_context",
        ],
        "out": ["outColor"],
    },
    "RedshiftBumpMap": {
        "in": ["input", "scale"],
        "out": ["out"],
    },
    "RedshiftNormalMap": {
        "in": ["uvCoord", "scale", "flipY"],
        "out": ["outDisplacementVector"],
    },
    "RedshiftColorCorrection": {
        "in": ["input", "gamma", "contrast", "hue", "saturation"],
        "out": ["outColor"],
    },
    "RedshiftColorLayer": {
        "in": [
            "base_color",
            "layer1_color",
            "layer1_mask",
            "layer2_color",
            "layer2_mask",
        ],
        "out": ["outColor", "outAlpha"],
    },
    "RedshiftMaterialBlender": {
        "in": [
            "baseColor",
            "layerColor1",
            "blendColor1",
            "layerColor2",
            "blendColor2",
        ],
        "out": ["outColor"],
    },
    "RedshiftMaxonNoise": {
        "in": [
            "color1",
            "color2",
            "coord_scale_global",
            "octaves",
            "brightness",
            "contrast",
        ],
        "out": ["outColor"],
    },
    "RedshiftTriPlanar": {
        "in": ["imageX", "imageY", "imageZ", "blendAmount", "scale"],
        "out": ["outColor", "outAlpha"],
    },
    "RedshiftAmbientOcclusion": {
        "in": ["bright", "dark", "spread", "maxDistance"],
        "out": ["outColor"],
    },
    "RedshiftCurvature": {
        "in": ["radius", "contrastVal", "outputMin", "outputMax"],
        "out": ["out"],
    },
    "RedshiftFresnel": {
        "in": ["facing_color", "perp_color", "ior", "bump_input"],
        "out": ["outColor"],
    },
    "RedshiftRoundCorners": {
        "in": ["radius", "numSamples"],
        "out": ["out"],
    },
    "file": {
        "in": ["uvCoord", "colorGain", "colorOffset"],
        "out": ["outColor", "outAlpha", "outTransparency"],
    },
    "place2dTexture": {
        "in": ["repeatUV", "offset", "rotateUV"],
        "out": ["outUV"],
    },
    "ramp": {
        "in": ["uvCoord", "colorGain", "colorOffset"],
        "out": ["outColor", "outAlpha"],
    },
    "remapValue": {
        "in": ["inputValue", "inputMin", "inputMax", "outputMin", "outputMax"],
        "out": ["outValue", "outColor"],
    },
    "remapHsv": {
        "in": ["color", "inputMin", "inputMax", "outputMin", "outputMax"],
        "out": ["outColor"],
    },
    "remapColor": {
        "in": ["color", "inputMin", "inputMax", "outputMin", "outputMax"],
        "out": ["outColor"],
    },
    "setRange": {
        "in": ["value", "min", "max", "oldMin", "oldMax"],
        "out": ["outValue"],
    },
    "clamp": {
        "in": ["input", "min", "max"],
        "out": ["output"],
    },
    "blendColors": {
        "in": ["blender", "color1", "color2"],
        "out": ["output"],
    },
    "reverse": {
        "in": ["input"],
        "out": ["output"],
    },
    "condition": {
        "in": ["operation", "firstTerm", "secondTerm", "colorIfTrue", "colorIfFalse"],
        "out": ["outColor"],
    },
    "multiplyDivide": {
        "in": ["operation", "input1", "input2"],
        "out": ["output"],
    },
    "shadingEngine": {
        "in": [
            "surfaceShader",
            "rsSurfaceShader",
            "aiSurfaceShader",
            "displacementShader",
            "rsDisplacementShader",
            "volumeShader",
        ],
        "out": [],
    },
    "RedshiftPhysicalLight": {
        "in": ["color", "intensity", "exposure", "temperature", "tex0"],
        "out": [],
    },
    "RedshiftDomeLight": {
        "in": ["tex0", "tint_color", "intensity", "exposure"],
        "out": [],
    },
    "RedshiftIESLight": {
        "in": ["color", "intensity", "exposure", "temperature"],
        "out": [],
    },
    "RedshiftPortalLight": {
        "in": ["tint_color", "intensity", "exposure"],
        "out": [],
    },
    "directionalLight": {
        "in": ["color", "intensity", "exposure"],
        "out": [],
    },
    "pointLight": {
        "in": ["color", "intensity", "exposure"],
        "out": [],
    },
    "spotLight": {
        "in": ["color", "intensity", "exposure"],
        "out": [],
    },
    "areaLight": {
        "in": ["color", "intensity", "exposure"],
        "out": [],
    },
    "samplerInfo": {
        "in": [],
        "out": [
            "facingRatio",
            "flippedNormal",
            "normalCamera",
            "pointWorld",
            "uvCoord",
            "rayDirection",
        ],
    },
    # Maya native shaders & utilities
    "openPBRSurface": {
        "in": [
            "baseWeight",
            "baseColor",
            "baseDiffuseRoughness",
            "baseMetalness",
            "specularWeight",
            "specularColor",
            "specularIOR",
            "specularRoughness",
            "transmissionWeight",
            "transmissionColor",
            "subsurfaceWeight",
            "subsurfaceColor",
            "fuzzWeight",
            "fuzzColor",
            "coatWeight",
            "coatColor",
            "coatRoughness",
            "thinFilmWeight",
            "thinFilmThickness",
            "emissionLuminance",
            "emissionColor",
            "geometryOpacity",
            "normalCamera",
        ],
        "out": ["outColor"],
    },
    "standardSurface": {
        "in": [
            "base",
            "baseColor",
            "diffuseRoughness",
            "metalness",
            "specular",
            "specularColor",
            "specularRoughness",
            "specularIOR",
            "transmission",
            "transmissionColor",
            "subsurface",
            "subsurfaceColor",
            "coat",
            "coatColor",
            "coatRoughness",
            "sheen",
            "sheenColor",
            "emission",
            "emissionColor",
            "thinFilmThickness",
            "opacity",
            "normalCamera",
        ],
        "out": ["outColor"],
    },
    "lambert": {
        "in": ["color", "transparency", "ambientColor", "incandescence", "normalCamera", "diffuse"],
        "out": ["outColor"],
    },
    "blinn": {
        "in": [
            "color",
            "transparency",
            "ambientColor",
            "incandescence",
            "normalCamera",
            "diffuse",
            "eccentricity",
            "specularRollOff",
            "specularColor",
            "reflectivity",
        ],
        "out": ["outColor"],
    },
    "phong": {
        "in": [
            "color",
            "transparency",
            "ambientColor",
            "incandescence",
            "normalCamera",
            "diffuse",
            "cosinePower",
            "specularColor",
            "reflectivity",
        ],
        "out": ["outColor"],
    },
    "bump2d": {
        "in": ["bumpValue", "bumpDepth"],
        "out": ["outNormal"],
    },
    # Arnold
    "aiStandardSurface": {
        "in": [
            "base",
            "baseColor",
            "diffuseRoughness",
            "metalness",
            "specular",
            "specularColor",
            "specularRoughness",
            "specularIOR",
            "transmission",
            "transmissionColor",
            "subsurface",
            "subsurfaceColor",
            "coat",
            "coatColor",
            "coatRoughness",
            "sheen",
            "sheenColor",
            "emission",
            "emissionColor",
            "thinFilmThickness",
            "opacity",
            "normalCamera",
        ],
        "out": ["outColor"],
    },
    "aiBump2d": {
        "in": ["bumpMap", "bumpHeight", "normal"],
        "out": ["outValue"],
    },
    "aiNormalMap": {
        "in": ["input", "strength", "normal"],
        "out": ["outValue"],
    },
    "aiColorCorrect": {
        "in": ["input", "gamma", "hueShift", "saturation", "contrast", "exposure"],
        "out": ["outColor"],
    },
    "aiNoise": {
        "in": ["color1", "color2", "scale", "octaves", "amplitude"],
        "out": ["outColor"],
    },
    "aiMixShader": {
        "in": ["mix", "shader1", "shader2"],
        "out": ["outColor"],
    },
    "aiLayerRgba": {
        "in": ["input1", "input2", "mix2"],
        "out": ["outColor"],
    },
    "aiRange": {
        "in": ["input", "inputMin", "inputMax", "outputMin", "outputMax"],
        "out": ["outColor"],
    },
    "aiAmbientOcclusion": {
        "in": ["samples", "spread", "nearClip", "farClip", "white", "black"],
        "out": ["outColor"],
    },
    "aiCurvature": {
        "in": ["samples", "radius", "spread", "multiply", "bias"],
        "out": ["outColor"],
    },
    "aiTriplanar": {
        "in": ["input", "scale", "blend", "coordSpace"],
        "out": ["outColor"],
    },
    "aiRampRgb": {
        "in": ["input"],
        "out": ["outColor"],
    },
    "aiRampFloat": {
        "in": ["input"],
        "out": ["outValue"],
    },
    "aiImage": {
        "in": ["uvcoords", "multiply", "offset"],
        "out": ["outColor"],
    },
    # V-Ray
    "VRayMtl": {
        "in": [
            "color",
            "diffuseColorAmount",
            "roughnessAmount",
            "metalness",
            "reflectionColor",
            "reflectionColorAmount",
            "reflectionGlossiness",
            "refractionColor",
            "refractionColorAmount",
            "refractionGlossiness",
            "coatColor",
            "coatAmount",
            "coatGlossiness",
            "illumColor",
            "opacityMap",
            "bumpMap",
        ],
        "out": ["outColor"],
    },
    "VRayBlendMtl": {
        "in": ["base_material", "coat_material_0", "blend_amount_0"],
        "out": ["outColor"],
    },
    "VRayBumpMtl": {
        "in": ["base_mtl", "bump_map", "bump_amount"],
        "out": ["outColor"],
    },
    "VRayNormalMap": {
        "in": ["normalMap", "bumpMap", "normalAmount"],
        "out": ["outColor"],
    },
    "VRayColor": {
        "in": ["color", "rgbMultiplier"],
        "out": ["outColor"],
    },
    "VRayDirt": {
        "in": ["radius", "occludedColor", "unoccludedColor"],
        "out": ["outColor"],
    },
    "VRayTriplanar": {
        "in": ["textureX", "textureY", "textureZ", "scale", "blend"],
        "out": ["outColor"],
    },
}

# Canonical Maya Attribute Editor (AE) top-to-bottom control ordering per node type.
# Used to keep Graph Node Cards, Inspector sections, and Other-Port Pickers 100% aligned.
AE_PORT_ORDER: dict[str, list[str]] = {
    "RedshiftStandardMaterial": [
        # Base
        "base_color", "base_color_weight", "diffuse_model", "diffuse_roughness", "metalness",
        # Reflection
        "refl_color", "refl_weight", "refl_roughness", "refl_ior", "refl_aniso", "refl_aniso_rotation", "refl_samples",
        # Transmission
        "refr_color", "refr_weight", "refr_roughness", "refr_samples", "ss_depth", "ss_scatter_color", "ss_phase", "ss_samples", "refr_abbe",
        # Subsurface
        "ms_color", "ms_amount", "ms_radius", "ms_radius_scale", "ms_phase", "ms_mode", "ms_samples", "ms_include_mode",
        # Sheen
        "sheen_color", "sheen_weight", "sheen_roughness", "sheen_samples",
        # Thin Film
        "thinfilm_ior", "thinfilm_thickness",
        # Coat
        "coat_color", "coat_weight", "coat_roughness", "coat_ior", "coat_aniso", "coat_aniso_rotation", "coat_samples", "coat_bump_input",
        # Emission
        "emission_color", "emission_weight",
        # Geometry
        "opacity_color", "refr_thin_walled", "bump_input", "overall_color", "overallAffectsEmission",
        # Optimizations
        "depth_override", "refl_depth", "refl_enablecutoff", "refl_cutoff", "refr_depth", "refr_enablecutoff", "refr_cutoff", "combined_depth",
        # Advanced
        "diffuse_direct", "diffuse_indirect", "refl_direct", "refl_indirect", "refl_isGlossiness", "refl_endmode",
        "refr_direct", "shadow_affected_by_fresnel_mode", "shadow_opacity", "refr_isGlossiness", "affects_alpha",
        "block_volumes", "refr_legacy_light_sampling", "sheen_direct", "sheen_indirect", "sheen_isGlossiness",
        "coat_direct", "coat_indirect", "coat_isGlossiness", "refl_enableMultiScatterComp",
        "anisotropy_orientation", "uvSet", "rs_uv_context",
    ],
    "RedshiftOpenPBRMaterial": [
        # Base
        "base_weight", "base_color", "base_diffuse_roughness", "base_metalness",
        # Specular
        "specular_weight", "specular_color", "specular_ior", "specular_roughness", "specular_roughness_anisotropy", "geometry_tangent",
        # Transmission
        "transmission_weight", "transmission_color", "transmission_depth", "transmission_scatter",
        "transmission_scatter_anisotropy", "transmission_dispersion_scale", "transmission_dispersion_abbe_number",
        # Subsurface
        "subsurface_weight", "subsurface_color", "subsurface_radius", "subsurface_radius_scale", "subsurface_scatter_anisotropy",
        # Fuzz
        "fuzz_weight", "fuzz_color", "fuzz_roughness",
        # Coat
        "coat_weight", "coat_color", "coat_darkening", "coat_ior", "coat_roughness", "coat_roughness_anisotropy",
        "geometry_coat_tangent", "geometry_coat_normal",
        # Thin Film
        "thin_film_weight", "thin_film_thickness", "thin_film_ior",
        # Emission
        "emission_luminance", "emission_color",
        # Geometry
        "geometry_thin_walled", "geometry_opacity", "geometry_normal",
        # Redshift Optimizations
        "rs_depth_override", "rs_specular_depth", "rs_specular_enablecutoff", "rs_specular_cutoff",
        "rs_transmission_depth", "rs_transmission_enablecutoff", "rs_transmission_cutoff", "rs_combined_depth",
        # Redshift Advanced
        "rs_base_diffuse_direct", "rs_base_diffuse_indirect", "rs_specular_direct", "rs_specular_indirect",
        "rs_specular_endmode", "rs_specular_samples", "rs_transmission_direct", "rs_shadow_affected_by_fresnel_mode",
        "rs_shadow_opacity", "rs_transmission_affects_alpha", "rs_transmission_block_volumes",
        "rs_transmission_samples", "rs_transmission_scatter_samples",
        "rs_subsurface_mode", "rs_subsurface_samples", "rs_subsurface_include_mode",
        "rs_fuzz_direct", "rs_fuzz_indirect", "rs_fuzz_samples",
        "rs_coat_direct", "rs_coat_indirect", "rs_coat_samples", "rs_uv_context",
    ],
    "RedshiftMaterial": [
        "diffuse_color", "diffuse_weight", "diffuse_roughness", "transl_color", "transl_weight",
        "refl_color", "refl_weight", "refl_roughness", "refl_samples", "refl_brdf", "refl_aniso", "refl_aniso_rotation",
        "refl_fresnel_mode", "refl_reflectivity", "refl_edge_tint", "refl_ior3", "refl_k3", "refl_metalness", "refl_ior",
        "sheen_color", "sheen_weight", "sheen_roughness", "sheen_samples",
        "refr_color", "refr_weight", "refr_roughness", "refr_samples", "refr_ior", "refr_use_base_IOR", "refr_abbe", "refr_thin_walled",
        "ss_scatter_coeff", "ss_amount", "ss_phase", "ss_samples",
        "ms_amount", "ms_radius_scale", "ms_mode", "ms_samples", "ms_include_mode",
        "ms_color0", "ms_weight0", "ms_radius0", "ms_color1", "ms_weight1", "ms_radius1", "ms_color2", "ms_weight2", "ms_radius2",
        "coat_color", "coat_weight", "coat_roughness", "coat_samples", "coat_brdf", "coat_transmittance", "coat_thickness", "coat_bump_input",
        "overall_color", "opacity_color", "emission_color", "emission_weight", "bump_input", "rs_uv_context",
    ],
    "openPBRSurface": [
        "baseWeight", "baseColor", "baseDiffuseRoughness", "baseMetalness",
        "specularWeight", "specularColor", "specularIOR", "specularRoughness", "specularRoughnessAnisotropy", "tangentUCamera",
        "transmissionWeight", "transmissionColor", "transmissionDepth", "transmissionScatter",
        "transmissionScatterAnisotropy", "transmissionDispersionScale", "transmissionDispersionAbbeNumber",
        "subsurfaceWeight", "subsurfaceColor", "subsurfaceRadius", "subsurfaceRadiusScale", "subsurfaceScatterAnisotropy",
        "fuzzWeight", "fuzzColor", "fuzzRoughness",
        "coatWeight", "coatColor", "coatDarkening", "coatIOR", "coatRoughness", "coatRoughnessAnisotropy",
        "geometryCoatTangent", "geometryCoatNormal",
        "thinFilmWeight", "thinFilmThickness", "thinFilmIOR",
        "emissionLuminance", "emissionColor",
        "geometryThinWalled", "geometryOpacity", "normalCamera",
    ],
    "standardSurface": [
        "base", "baseColor", "diffuseRoughness", "metalness",
        "specular", "specularColor", "specularRoughness", "specularIOR", "specularAnisotropy", "specularRotation",
        "transmission", "transmissionColor", "transmissionDepth", "transmissionScatter",
        "transmissionScatterAnisotropy", "transmissionDispersion", "transmissionExtraRoughness",
        "subsurface", "subsurfaceColor", "subsurfaceRadius", "subsurfaceScale", "subsurfaceAnisotropy",
        "coat", "coatColor", "coatRoughness", "coatIOR", "coatAnisotropy", "coatRotation",
        "coatAffectColor", "coatAffectRoughness", "coatNormal",
        "sheen", "sheenColor", "sheenRoughness",
        "emission", "emissionColor",
        "thinFilmThickness", "thinFilmIOR",
        "thinWalled", "opacity", "normalCamera", "tangentUCamera",
    ],
    "aiStandardSurface": [
        "base", "baseColor", "diffuseRoughness", "metalness",
        "specular", "specularColor", "specularRoughness", "specularIOR", "specularAnisotropy", "specularRotation",
        "transmission", "transmissionColor", "transmissionDepth", "transmissionScatter",
        "transmissionScatterAnisotropy", "transmissionDispersion", "transmissionExtraRoughness",
        "subsurface", "subsurfaceColor", "subsurfaceRadius", "subsurfaceScale", "subsurfaceAnisotropy", "subsurfaceType",
        "coat", "coatColor", "coatRoughness", "coatIOR", "coatAnisotropy", "coatRotation", "coatNormal",
        "sheen", "sheenColor", "sheenRoughness",
        "emission", "emissionColor",
        "thinFilmThickness", "thinFilmIOR",
        "thinWalled", "opacity", "normalCamera",
    ],
    "VRayMtl": [
        "color", "diffuseColorAmount", "roughnessAmount", "metalness",
        "reflectionColor", "reflectionColorAmount", "reflectionGlossiness", "refractionIOR", "anisotropy", "anisotropyRotation",
        "refractionColor", "refractionColorAmount", "refractionGlossiness", "dispersionOn", "dispersionAbbe",
        "coatColor", "coatAmount", "coatGlossiness", "coatIOR",
        "sheenColor", "sheenGlossiness", "illumColor", "opacityMap", "bumpMap",
    ],
    "lambert": ["color", "transparency", "ambientColor", "incandescence", "normalCamera", "diffuse", "translucence", "translucenceDepth", "translucenceFocus"],
    "blinn": ["color", "transparency", "ambientColor", "incandescence", "normalCamera", "diffuse", "eccentricity", "specularRollOff", "specularColor", "reflectivity"],
    "phong": ["color", "transparency", "ambientColor", "incandescence", "normalCamera", "diffuse", "cosinePower", "specularColor", "reflectivity"],
    "RedshiftColorCorrection": ["input", "gamma", "contrast", "hue", "saturation", "level", "updatedMode"],
    "RedshiftBumpMap": ["input", "scale", "inputType", "flipY"],
}

AE_PORT_RANK: dict[str, dict[str, int]] = {
    nt: {attr: idx for idx, attr in enumerate(attrs)}
    for nt, attrs in AE_PORT_ORDER.items()
}

ALIASES: dict[str, list[str]] = {
    "RedshiftStandardMaterial": ["rsm", "rsstd", "standard", "material", "pbr"],
    "RedshiftOpenPBRMaterial": ["rso", "openpbr", "pbr"],
    "RedshiftBumpMap": ["rsb", "bump"],
    "RedshiftNormalMap": ["rsn", "normal"],
    "RedshiftColorCorrection": ["rscc", "cc", "colorcorrect", "hsv", "gamma"],
    "RedshiftColorLayer": ["rscl", "layer", "mix"],
    "RedshiftMaterialBlender": ["rsmb", "blend", "mixshader"],
    "RedshiftMaxonNoise": ["rsnoise", "noise", "maxon"],
    "RedshiftTriPlanar": ["rstp", "triplanar", "boxmap"],
    "RedshiftAmbientOcclusion": ["rsao", "ao", "occlusion"],
    "RedshiftCurvature": ["rscurv", "curvature", "edgewear"],
    "RedshiftFresnel": ["rsf", "fresnel"],
    "RedshiftRoundCorners": ["rsrc", "bevel", "roundcorners"],
    "RedshiftDisplacement": ["rsdisp", "displacement"],
    "RedshiftSprite": ["rssprite", "opacity", "cutout"],
    "RedshiftCarPaint": ["rscarpaint", "carpaint"],
    "RedshiftIncandescent": ["rsemissive", "emission", "glow"],
    "RedshiftHair": ["rshair", "hair"],
    "aiStandardSurface": ["ass", "aistd", "arnold", "standard"],
    "aiBump2d": ["aibump", "bump"],
    "aiNormalMap": ["ainormal", "normal"],
    "aiColorCorrect": ["aicc", "cc", "colorcorrect"],
    "aiNoise": ["ainoise", "noise"],
    "aiMixShader": ["aimix", "mix"],
    "aiTriplanar": ["aitp", "triplanar"],
    "VRayMtl": ["vrm", "vray", "material"],
    "VRayBlendMtl": ["vrblend", "blend"],
    "VRayBumpMtl": ["vrbump", "bump"],
    "openPBRSurface": ["openpbr", "pbr"],
    "standardSurface": ["std", "standardsurface"],
    "samplerInfo": ["si", "sampler", "facingratio", "fresnel"],
    "file": ["texture", "image", "bitmap", "tex"],
    "place2dTexture": ["p2d", "uv", "tiling"],
    "ramp": ["gradient", "ramp"],
    "remapValue": ["remap", "fit", "range"],
    "multiplyDivide": ["md", "mul", "div", "math"],
    "shadingEngine": ["sg", "shadinggroup"],
}

PORT_DATA_TYPE_OVERRIDES: dict[str, str] = {
    "outColor": "color",
    "outTransparency": "color",
    "base_color": "color",
    "refl_color": "color",
    "refr_color": "color",
    "overall_color": "color",
    "coat_color": "color",
    "sheen_color": "color",
    "ms_color": "color",
    "ss_scatter_color": "color",
    "emission_color": "color",
    "opacity_color": "color",
    "colorGain": "color",
    "colorOffset": "color",
    "surfaceShader": "shader",
    "rsSurfaceShader": "shader",
    "displacementShader": "vector",
    "rsDisplacementShader": "vector",
    "volumeShader": "shader",
    "bump_input": "vector",
    "coat_bump_input": "vector",
    "geometry_normal": "vector",
    "outDisplacementVector": "vector",
    "uvCoord": "vector",
    "outUV": "vector",
    "repeatUV": "vector",
    "offset": "vector",
    "out": "vector",
    "rs_uv_context": "other",
}


_CONVERTIBLE_PORT_TYPES = frozenset({"color", "vector", "float", "int", "bool", "enum"})


def port_compatibility_tier(src_type: str, dst_type: str, is_other: bool = False) -> int | None:
    """Return compatibility tier (0=exact, 1=convertible, 2=other-picker, None=incompatible)."""
    if is_other:
        return 2
    if src_type == dst_type:
        return 0
    if {src_type, dst_type} == {"color", "shader"}:
        return 0
    if src_type == "other" or dst_type == "other":
        return 0
    if src_type in _CONVERTIBLE_PORT_TYPES and dst_type in _CONVERTIBLE_PORT_TYPES:
        return 1
    return None


@dataclass(frozen=True)
class NodeCatalogEntry:
    node_type: str
    label: str
    category: str
    maya_kind: str  # shader | texture | utility | shadingEngine
    is_redshift: bool
    acronym: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class PortSpec:
    name: str
    direction: str  # "in" | "out"
    data_type: str  # color | float | vector | shader | int | bool | enum | string | other
    children: tuple["PortSpec", ...] = ()
    parent_name: str = ""


def _prettify_label(node_type: str) -> str:
    if node_type.startswith("Redshift"):
        rest = node_type[len("Redshift") :]
        spaced = re.sub(r"(?<!^)(?=[A-Z])", " ", rest)
        return f"RS {spaced}".strip()
    if node_type.startswith("ai") and len(node_type) > 2 and node_type[2].isupper():
        rest = node_type[2:]
        spaced = re.sub(r"(?<!^)(?=[A-Z])", " ", rest)
        return f"Arnold {spaced}".strip()
    if node_type.startswith("VRay"):
        rest = node_type[4:]
        spaced = re.sub(r"(?<!^)(?=[A-Z])", " ", rest)
        return f"VRay {spaced}".strip()
    if node_type == "shadingEngine":
        return "Shading Group"
    spaced = re.sub(r"(?<!^)(?=[A-Z])", " ", node_type)
    return spaced[0].upper() + spaced[1:] if spaced else node_type


def _make_acronym(node_type: str) -> str:
    if node_type.startswith("Redshift"):
        rest = node_type[len("Redshift") :]
        caps = "".join(ch for ch in rest if ch.isupper())
        return ("rs" + caps).lower()
    if node_type.startswith("ai") and len(node_type) > 2 and node_type[2].isupper():
        rest = node_type[2:]
        caps = "".join(ch for ch in rest if ch.isupper())
        return ("ai" + caps).lower()
    if node_type.startswith("VRay"):
        rest = node_type[4:]
        caps = "".join(ch for ch in rest if ch.isupper())
        return ("vr" + caps).lower()
    caps = "".join(ch for ch in node_type if ch.isupper())
    if len(caps) >= 2:
        return caps.lower()
    return node_type[:3].lower()


def _classify_node(node_type: str, maya_kind: str) -> str:
    if maya_kind == "shadingEngine":
        return "Shading Group"
    low = node_type.lower()
    if maya_kind == "light":
        if "redshift" in low or node_type.startswith("rs"):
            return "RS Light"
        if node_type.startswith("ai") and len(node_type) > 2 and node_type[2].isupper():
            return "Arnold Light"
        if "vray" in low:
            return "VRay Light"
        return "Light"
    if "redshift" in low or node_type.startswith("rs"):
        if maya_kind == "shader":
            return "RS Shader"
        if maya_kind == "texture":
            return "RS Texture"
        return "RS Utility"
    if node_type.startswith("ai") and len(node_type) > 2 and node_type[2].isupper():
        if maya_kind == "shader":
            return "Arnold Shader"
        if maya_kind == "texture":
            return "Arnold Texture"
        return "Arnold Utility"
    if "vray" in low:
        if maya_kind == "shader":
            return "VRay Shader"
        if maya_kind == "texture":
            return "VRay Texture"
        return "VRay Utility"
    if maya_kind == "shader":
        return "Shader"
    if maya_kind == "texture":
        return "Texture"
    return "Utility"


def infer_port_data_type(attr_name: str, api_type: str = "", is_color: bool = False) -> str:
    if attr_name in PORT_DATA_TYPE_OVERRIDES:
        return PORT_DATA_TYPE_OVERRIDES[attr_name]
    lower = attr_name.lower()
    if is_color or "color" in lower or "tint" in lower or lower in {"bright", "dark", "color1", "color2"}:
        return "color"
    if any(tok in lower for tok in ("bump", "normal", "vector", "uv", "tangent", "coord", "offset")):
        return "vector"
    if "shader" in lower or lower == "material":
        return "shader"
    if api_type == "kAttribute3Float":
        return "color"
    if api_type == "kAttribute2Float":
        return "vector"
    if api_type == "kEnumAttribute":
        return "enum"
    if api_type == "kTypedAttribute":
        return "string"
    if api_type == "kNumericAttribute":
        if any(tok in lower for tok in ("enable", "invert", "flip", "use", "same", "is", "affect")):
            return "bool"
        if any(tok in lower for tok in ("samples", "depth", "mode", "type", "seed", "octaves")):
            return "int"
        return "float"
    return "float"


class NodeCatalog:
    """Discovers available Maya/Redshift nodes, smart ports, and performs fuzzy search."""

    def __init__(self) -> None:
        self._entries: dict[str, NodeCatalogEntry] = {}
        self._all_attrs_cache: dict[str, tuple[list[PortSpec], list[PortSpec]]] = {}
        self.refresh()

    def refresh(self) -> None:
        self._entries.clear()
        self._all_attrs_cache.clear()
        try:
            import maya.cmds as cmds

            kind_lists = [
                ("shader", cmds.listNodeTypes("shader") or []),
                ("texture", cmds.listNodeTypes("texture") or []),
                ("utility", cmds.listNodeTypes("utility") or []),
                ("utility", cmds.listNodeTypes("rendernode/redshift/shader/utility") or []),
                ("light", cmds.listNodeTypes("light") or []),
                ("shadingEngine", ["shadingEngine"]),
            ]
        except Exception:
            kind_lists = [
                ("shader", ["RedshiftStandardMaterial", "RedshiftOpenPBRMaterial", "lambert", "blinn"]),
                ("texture", ["RedshiftMaxonNoise", "file", "ramp"]),
                ("utility", ["RedshiftBumpMap", "RedshiftNormalMap", "RedshiftColorCorrection", "place2dTexture", "remapValue"]),
                ("light", ["RedshiftPhysicalLight", "RedshiftDomeLight", "directionalLight", "pointLight", "areaLight"]),
                ("shadingEngine", ["shadingEngine"]),
            ]

        for maya_kind, types in kind_lists:
            for node_type in types:
                if node_type in self._entries:
                    continue
                # Hide legacy/internal noise or Arnold nodes unless explicitly searched
                is_rs = "redshift" in node_type.lower() or node_type.startswith("rs")
                entry = NodeCatalogEntry(
                    node_type=node_type,
                    label=_prettify_label(node_type),
                    category=_classify_node(node_type, maya_kind),
                    maya_kind=maya_kind,
                    is_redshift=is_rs,
                    acronym=_make_acronym(node_type),
                    aliases=tuple(ALIASES.get(node_type, [])),
                )
                self._entries[node_type] = entry

    def get_entry(self, node_type: str) -> NodeCatalogEntry | None:
        return self._entries.get(node_type)

    def all_entries(self) -> list[NodeCatalogEntry]:
        return list(self._entries.values())

    def get_all_connectable_attrs(self, node_type: str) -> tuple[list[PortSpec], list[PortSpec]]:
        if node_type in self._all_attrs_cache:
            return self._all_attrs_cache[node_type]

        ins: list[PortSpec] = []
        outs: list[PortSpec] = []
        try:
            import maya.cmds as cmds
            import maya.api.OpenMaya as om

            nc = om.MNodeClass(node_type)
            attr_count = nc.attributeCount() if callable(nc.attributeCount) else nc.attributeCount
            for i in range(attr_count):
                mobj = nc.attribute(i)
                fn = om.MFnAttribute(mobj)
                if not fn.parent.isNull() or not fn.connectable:
                    continue
                name = fn.name
                if name in SKIP_BASE_ATTRS:
                    continue
                api_type = mobj.apiTypeStr
                is_color = fn.usedAsColor if hasattr(fn, "usedAsColor") else False
                dtype = infer_port_data_type(name, api_type, is_color=is_color)

                if fn.readable and not fn.writable:
                    direction = "out"
                elif fn.writable:
                    direction = "in"
                else:
                    continue

                child_specs: list[PortSpec] = []
                if mobj.hasFn(om.MFn.kCompoundAttribute):
                    cfn = om.MFnCompoundAttribute(mobj)
                    nch = cfn.numChildren() if callable(cfn.numChildren) else cfn.numChildren
                    if 2 <= nch <= 4:
                        for ci in range(nch):
                            cobj = cfn.child(ci)
                            cfn_child = om.MFnAttribute(cobj)
                            if not cfn_child.connectable:
                                continue
                            c_dtype = infer_port_data_type(cfn_child.name, cobj.apiTypeStr)
                            if c_dtype not in ("int", "bool", "enum"):
                                c_dtype = "float"
                            child_specs.append(
                                PortSpec(
                                    name=cfn_child.name,
                                    direction=direction,
                                    data_type=c_dtype,
                                    parent_name=name,
                                )
                            )
                else:
                    try:
                        ch_names = cmds.attributeQuery(name, type=node_type, listChildren=True) or []
                    except Exception:
                        ch_names = []
                    if 2 <= len(ch_names) <= 4:
                        for cn in ch_names:
                            c_dtype = "int" if "int" in api_type.lower() else "float"
                            child_specs.append(
                                PortSpec(
                                    name=cn,
                                    direction=direction,
                                    data_type=c_dtype,
                                    parent_name=name,
                                )
                            )

                spec = PortSpec(
                    name=name,
                    direction=direction,
                    data_type=dtype,
                    children=tuple(child_specs) if len(child_specs) >= 2 else (),
                )
                if direction == "out":
                    outs.append(spec)
                else:
                    ins.append(spec)
        except Exception:
            preset = SMART_PORTS.get(node_type, {"in": [], "out": ["outColor"]})
            ins = [PortSpec(n, "in", infer_port_data_type(n)) for n in preset.get("in", [])]
            outs = [PortSpec(n, "out", infer_port_data_type(n)) for n in preset.get("out", [])]

        self._all_attrs_cache[node_type] = (ins, outs)
        return ins, outs

    def get_smart_ports(
        self,
        node_type: str,
        extra_inputs: Iterable[str] = (),
        extra_outputs: Iterable[str] = (),
    ) -> tuple[list[PortSpec], list[PortSpec]]:
        all_in, all_out = self.get_all_connectable_attrs(node_type)
        in_map = {p.name: p for p in all_in}
        out_map = {p.name: p for p in all_out}

        rank_map = ae_template.get_ae_attr_order(node_type) or AE_PORT_RANK.get(node_type)

        preset = SMART_PORTS.get(node_type)
        if preset is not None:
            in_names = list(preset.get("in", []))
            out_names = list(preset.get("out", []))
        else:
            sorted_all_in = list(all_in)
            if rank_map:
                sorted_all_in.sort(key=lambda p: rank_map.get(p.name, 100000))
            in_names = [p.name for p in sorted_all_in[:8]]
            out_names = [p.name for p in all_out[:3]]

        for n in extra_inputs:
            if n and n not in in_names:
                in_names.append(n)
        for n in extra_outputs:
            if n and n not in out_names:
                out_names.append(n)

        if rank_map:
            orig_pos = {name: i for i, name in enumerate(in_names)}
            in_names.sort(key=lambda n: (rank_map.get(n, 100000 + orig_pos[n]), orig_pos[n]))

        res_in = [
            in_map.get(n) or PortSpec(n, "in", infer_port_data_type(n))
            for n in in_names
            if (not in_map or n in in_map or n in extra_inputs)
        ]
        res_out = []
        for n in out_names:
            if n in out_map:
                res_out.append(out_map[n])
            elif n in in_map:
                # Some Maya nodes (e.g. samplerInfo) expose outputs as readable+writable plugs
                src_spec = in_map[n]
                out_children = tuple(
                    PortSpec(c.name, "out", c.data_type, parent_name=n)
                    for c in src_spec.children
                )
                res_out.append(PortSpec(n, "out", src_spec.data_type, children=out_children))
            elif (not out_map and not in_map) or n in extra_outputs:
                res_out.append(PortSpec(n, "out", infer_port_data_type(n)))
        return res_in, res_out

    def search(
        self,
        query: str,
        recent: list[str] | None = None,
        favorites: Iterable[str] = (),
        limit: int = 30,
    ) -> list[NodeCatalogEntry]:
        q = query.strip().lower()
        recent_list = recent or []
        recent_rank = {nt: idx for idx, nt in enumerate(recent_list)}
        fav_set = set(favorites)

        if not q:
            ordered: list[NodeCatalogEntry] = []
            seen: set[str] = set()
            for nt in recent_list:
                entry = self._entries.get(nt)
                if entry and nt not in seen:
                    ordered.append(entry)
                    seen.add(nt)
            for nt in fav_set:
                entry = self._entries.get(nt)
                if entry and nt not in seen:
                    ordered.append(entry)
                    seen.add(nt)
            # Fill with Redshift shaders/textures first
            rs_rest = sorted(
                (e for e in self._entries.values() if e.is_redshift and e.node_type not in seen),
                key=lambda e: e.node_type,
            )
            ordered.extend(rs_rest)
            return ordered[:limit]

        scored: list[tuple[float, NodeCatalogEntry]] = []
        for entry in self._entries.values():
            score = self._score_entry(q, entry)
            if score <= 0:
                continue
            if entry.node_type in fav_set:
                score += 15.0
            if entry.node_type in recent_rank:
                score += max(4.0, 22.0 - recent_rank[entry.node_type] * 1.5)
            scored.append((score, entry))

        scored.sort(key=lambda pair: (-pair[0], len(pair[1].node_type), pair[1].node_type))
        return [entry for _, entry in scored[:limit]]

    @staticmethod
    def _score_entry(q: str, entry: NodeCatalogEntry) -> float:
        nt_lower = entry.node_type.lower()
        lbl_lower = entry.label.lower()

        if nt_lower == q or lbl_lower == q:
            return 200.0
        if q in entry.aliases:
            return 180.0
        if entry.acronym == q:
            return 170.0
        if entry.acronym.startswith(q) and len(q) >= 2:
            return 145.0
        if nt_lower.startswith(q) or lbl_lower.startswith(q):
            return 135.0
        if any(al.startswith(q) for al in entry.aliases):
            return 125.0
        if q in nt_lower:
            idx = nt_lower.find(q)
            return 110.0 - min(idx, 30) * 0.5
        if q in lbl_lower:
            return 95.0

        # Subsequence fuzzy match (e.g. "rsstd" -> RedshiftStandardMaterial)
        pos = 0
        for ch in nt_lower:
            if pos < len(q) and ch == q[pos]:
                pos += 1
        if pos == len(q):
            return 55.0 - min(len(nt_lower), 40) * 0.3

        return 0.0
