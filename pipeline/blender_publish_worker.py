"""Run inside Blender to export a character or verify an FBX in an empty scene."""

import argparse
import json
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from validators.skin_deformation import get_armature, scan_weights


def inventory(meshes, rig):
    return {
        "armature": rig.name,
        "bones": sorted(bone.name for bone in rig.data.bones),
        "meshes": {
            mesh.name: {
                "vertices": len(mesh.data.vertices),
                "faces": len(mesh.data.polygons),
                "armature": binding.name if (binding := get_armature(mesh)) else None,
            }
            for mesh in meshes
        },
    }


def export_character(args):
    objects = bpy.context.view_layer.objects
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    rigs = [obj for obj in objects if obj.type == "ARMATURE"]
    if args.armature:
        rigs = [obj for obj in rigs if obj.name == args.armature]
    if len(rigs) != 1:
        raise ValueError("Select one source armature with --armature. Found: "
                         + ", ".join(obj.name for obj in rigs))
    rig = rigs[0]
    candidates = [obj for obj in objects if obj.type == "MESH"]
    if args.mesh:
        by_name = {obj.name: obj for obj in candidates}
        unknown = set(args.mesh) - by_name.keys()
        if unknown:
            raise ValueError("Mesh objects not found: " + ", ".join(sorted(unknown)))
        meshes = [by_name[name] for name in dict.fromkeys(args.mesh)]
    else:
        meshes = [obj for obj in candidates if get_armature(obj) == rig]
    if not meshes or not rig.data.bones:
        raise ValueError("The publish requires at least one mesh and an armature with bones.")
    for mesh in meshes:
        if get_armature(mesh) != rig or not mesh.data.polygons:
            raise ValueError(f"{mesh.name}: expected a mesh with faces bound to {rig.name}.")
    if any(not obj.visible_get() or obj.hide_select for obj in [*meshes, rig]):
        raise ValueError("Make the publish meshes and armature visible and selectable in the active view layer.")

    result = inventory(meshes, rig)
    result["excluded_meshes"] = sorted(obj.name for obj in candidates if obj not in meshes)
    result["skin_weights"] = {}
    for mesh in meshes:
        modifiers = [
            modifier for modifier in mesh.modifiers
            if modifier.type == "ARMATURE" and modifier.object == rig
        ]
        result["meshes"][mesh.name]["binding_method"] = {
            "vertex_groups": any(modifier.use_vertex_groups for modifier in modifiers),
            "bone_envelopes": any(modifier.use_bone_envelopes for modifier in modifiers),
        }
        scan = scan_weights(mesh)
        result["skin_weights"][mesh.name] = {
            "error": scan["error"],
            **{key: len(scan[key]) for key in ("unweighted", "raw_sum", "too_many", "tiny")},
        }

    animation = rig.animation_data
    action = animation.action if animation else None
    if args.action:
        action = bpy.data.actions.get(args.action)
        if action is None:
            raise ValueError(f"Action not found: {args.action}")
        animation = rig.animation_data_create()
        animation.action = action
    result["action"] = action.name if action else None
    result["action_frame_range"] = None
    if action:
        start, end = action.frame_range
        bpy.context.scene.frame_start = int(start // 1)
        bpy.context.scene.frame_end = int(-(-end // 1))
        result["action_frame_range"] = [bpy.context.scene.frame_start, bpy.context.scene.frame_end]
        for track in animation.nla_tracks:
            track.mute = True

    for obj in list(bpy.context.selected_objects):
        obj.select_set(False)
    for obj in [*meshes, rig]:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = rig
    status = bpy.ops.export_scene.fbx(
        filepath=str(args.directory / "character.fbx"),
        use_selection=True,
        object_types={"MESH", "ARMATURE"},
        add_leaf_bones=False,
        use_mesh_modifiers=False,
        bake_anim=action is not None,
        bake_anim_use_nla_strips=False,
        bake_anim_use_all_actions=False,
        bake_anim_simplify_factor=0,
        path_mode="STRIP",
    )
    if "FINISHED" not in status:
        raise RuntimeError("Blender did not finish FBX export.")
    return result


def verify_character(args):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    status = bpy.ops.import_scene.fbx(filepath=str(args.directory / "character.fbx"))
    if "FINISHED" not in status:
        raise RuntimeError("Blender did not finish FBX import.")
    objects = bpy.context.scene.objects
    rigs = [obj for obj in objects if obj.type == "ARMATURE"]
    if len(rigs) != 1:
        raise ValueError(f"Expected one imported armature, found {len(rigs)}.")
    rig = rigs[0]
    result = inventory([obj for obj in objects if obj.type == "MESH"], rig)
    action = rig.animation_data.action if rig.animation_data else None
    result["animation"] = None
    if action:
        result["animation"] = {
            "name": action.name,
            "frame_range": list(action.frame_range),
            "animated_channels": sum(bool(curve.keyframe_points) for curve in action.fcurves),
        }
        start, end = action.frame_range
        bpy.context.scene.frame_start = int(start // 1)
        bpy.context.scene.frame_end = int(-(-end // 1))
        bpy.context.scene.frame_set(bpy.context.scene.frame_start)
    bpy.ops.wm.save_as_mainfile(filepath=str(args.directory / "received.blend"))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["export", "verify"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--armature")
    parser.add_argument("--mesh", action="append")
    parser.add_argument("--action")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    result = export_character(args) if args.stage == "export" else verify_character(args)
    (args.directory / f"{args.stage}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
