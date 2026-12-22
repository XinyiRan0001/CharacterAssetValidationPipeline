"""Validate the saved active view layer in a background Blender process."""

import json
import re
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from validators.skin_deformation import analyze_distortion, get_armature, scan_weights
from blender_addons.asset_report_review import topology_signature

DEFORMATION_THRESHOLD = 0.20


def finding(status, description, subject="", **details):
    return dict(status=status, description=description, subject=subject, details=details)


def validate_weights(meshes, armatures):
    for mesh in meshes:
        if get_armature(mesh) is None:
            yield finding("SKIP", "Mesh has no armature binding.", mesh.name)
            continue
        data = scan_weights(mesh)
        if data["error"]:
            yield finding("FAIL", data["error"], mesh.name)
            continue
        checks = (
            ("unweighted", "Unweighted vertices", "FAIL"),
            ("raw_sum", "Vertices with weights that do not sum to one", "WARN"),
            ("too_many", "Vertices with more than four meaningful influences", "WARN"),
            ("tiny", "Vertices with tiny relative influences", "WARN"),
        )
        issues = False
        for key, description, status in checks:
            values = data[key]
            if values:
                issues = True
                yield finding(status, f"{description} ({len(values)})", mesh.name,
                              check=key, values=values)
        if not issues:
            yield finding("PASS", "Skin weights passed all checks.", mesh.name)


def validate_deformation(meshes, armatures):
    for mesh in meshes:
        if get_armature(mesh) is None:
            yield finding("SKIP", "Mesh has no armature binding.", mesh.name)
            continue
        result = analyze_distortion(mesh, DEFORMATION_THRESHOLD)
        if result["error"]:
            yield finding("SKIP", result["error"], mesh.name)
            continue
        high = result["high_problem"]
        yield finding(
            "WARN" if high else "PASS",
            f"{len(high)} vertices at or above the problem threshold "
            f"({DEFORMATION_THRESHOLD:.2f}).",
            mesh.name,
            frame=bpy.context.scene.frame_current,
            threshold=DEFORMATION_THRESHOLD,
            vertex_indices=high,
            peak_scores={mode: result[f"max_{mode}"] for mode in
                         ("combined", "stretch", "compression", "collapse", "problem")},
        )


def validate_geometry(meshes, armatures):
    if not meshes:
        yield finding("FAIL", "No mesh objects found.")
    for mesh in meshes:
        vertices = len(mesh.data.vertices)
        faces = len(mesh.data.polygons)
        yield finding(
            "PASS" if vertices and faces else "FAIL",
            f"{vertices:,} vertices and {faces:,} faces.",
            mesh.name, vertices=vertices, faces=faces,
        )


def validate_skeleton(meshes, armatures):
    if not armatures:
        yield finding("FAIL", "No armature objects found.")
    for armature in armatures:
        deform_bones = sum(bone.use_deform for bone in armature.data.bones)
        yield finding("PASS" if deform_bones else "FAIL",
                      f"{deform_bones} deform bones.", armature.name,
                      deform_bones=deform_bones)
    if meshes and armatures and all(get_armature(mesh) is None for mesh in meshes):
        yield finding("FAIL", "No mesh has an armature binding.")


def validate_names(meshes, armatures):
    for obj in [*meshes, *armatures]:
        valid = re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", obj.name)
        yield finding("PASS" if valid else "WARN",
                      "Object name passed." if valid else
                      "Use ASCII letters, digits and underscores, with no leading digit.",
                      obj.name)


CHECKS = {
    "weights": validate_weights,
    "deformation": validate_deformation,
    "geometry": validate_geometry,
    "skeleton": validate_skeleton,
    "naming": validate_names,
}


def main():
    output, *rules = sys.argv[sys.argv.index("--") + 1:]
    objects = sorted(bpy.context.view_layer.objects, key=lambda obj: obj.name)
    meshes = [obj for obj in objects if obj.type == "MESH"]
    armatures = [obj for obj in objects if obj.type == "ARMATURE"]
    mesh_inventory = []
    for mesh in meshes:
        rig = get_armature(mesh)
        mesh_inventory.append({
            "name": mesh.name,
            "vertices": len(mesh.data.vertices),
            "faces": len(mesh.data.polygons),
            "topology_signature": topology_signature(mesh.data),
            "armature": rig.name if rig else None,
        })
    findings = []
    for rule in rules:
        try:
            rows = list(CHECKS[rule](meshes, armatures))
        except Exception as error:
            rows = [finding("ERROR", f"{type(error).__name__}: {error}")]
        for row in rows or [finding("SKIP", "No applicable objects found.")]:
            findings.append(dict(rule=rule, **row))
    report = {
        "asset": bpy.data.filepath,
        "blender_version": bpy.app.version_string,
        "scene": bpy.context.scene.name,
        "view_layer": bpy.context.view_layer.name,
        "frame": bpy.context.scene.frame_current,
        "inventory": {
            "meshes": len(meshes),
            "armatures": len(armatures),
            "vertices": sum(len(obj.data.vertices) for obj in meshes),
            "faces": sum(len(obj.data.polygons) for obj in meshes),
        },
        "mesh_objects": mesh_inventory,
        "armature_objects": [
            {"name": rig.name, "bones": len(rig.data.bones)} for rig in armatures
        ],
        "findings": findings,
    }
    Path(output).write_text(json.dumps(report, ensure_ascii=False, allow_nan=False),
                            encoding="utf-8")


if __name__ == "__main__":
    main()
