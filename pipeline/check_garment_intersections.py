"""Inspect two evaluated garment meshes across one imported glTF animation."""

import argparse
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils.bvhtree import BVHTree


def scan_frames(scene, inner, outer):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    frames = []
    for frame in range(scene.frame_start, scene.frame_end + 1):
        scene.frame_set(frame)
        inner_tree, inner_triangles = surface(inner, depsgraph)
        outer_tree, outer_triangles = surface(outer, depsgraph)
        pairs = inner_tree.overlap(outer_tree)
        frames.append({
            "frame": frame,
            "seconds": (frame - scene.frame_start) * scene.render.fps_base / scene.render.fps,
            "intersecting_triangle_pairs": len(pairs),
            "inner_vertices": sorted({v for i, _ in pairs for v in inner_triangles[i]}),
            "outer_vertices": sorted({v for _, j in pairs for v in outer_triangles[j]}),
        })
    return frames


def surface(obj, depsgraph):
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.data
    mesh.calc_loop_triangles()
    vertices = [evaluated.matrix_world @ vertex.co for vertex in mesh.vertices]
    triangles = [tuple(triangle.vertices) for triangle in mesh.loop_triangles]
    return BVHTree.FromPolygons(vertices, triangles, all_triangles=True), triangles


def main(args):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(args.source))
    inner, outer = (bpy.data.objects[name] for name in (args.inner, args.outer))
    rig = inner.find_armature()
    if rig is None or outer.find_armature() != rig:
        raise ValueError("Expected both garments to be skinned to the same rig.")
    actions = [
        action for action in bpy.data.actions
        if action.name.startswith(args.clip + "_")
        and any(curve.data_path.startswith("pose.bones") for curve in action.fcurves)
    ]
    if len(actions) != 1:
        raise ValueError(f"Expected one imported rig action for {args.clip!r}, found {len(actions)}.")
    animation = rig.animation_data
    for track in animation.nla_tracks:
        track.mute = True
    animation.action = actions[0]
    scene = bpy.context.scene
    start, end = actions[0].frame_range
    scene.frame_start, scene.frame_end = math.ceil(start), math.floor(end)
    frames = scan_frames(scene, inner, outer)
    peak = max(frames, key=lambda row: row["intersecting_triangle_pairs"])
    args.output.mkdir(parents=True, exist_ok=True)
    report = {"clip": args.clip, "inner": inner.name, "outer": outer.name,
              "peak": peak, "frames": frames}
    if args.repair:
        weight_stream = None
        if args.candidate_glb:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from pipeline.garment_weight_stream import GarmentWeightStream
            weight_stream = GarmentWeightStream(args.source, args.outer, outer)
        report["repair"] = repair_weights(scene, inner, outer, rig, frames, weight_stream,
                                          args.candidate_glb)
    (args.output / "intersections.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    if args.candidate_glb:
        return
    if peak["intersecting_triangle_pairs"]:
        for obj, key in ((inner, "inner_vertices"), (outer, "outer_vertices")):
            indices = set(peak[key])
            if indices and all(index < len(obj.data.vertices) for index in indices):
                group = obj.vertex_groups.new(name="DIAG_Overlap_Peak")
                group.add(sorted(indices), 1.0, "REPLACE")
                for vertex in obj.data.vertices:
                    vertex.select = vertex.index in indices
    scene.frame_set(peak["frame"])
    bpy.ops.object.select_all(action="DESELECT")
    inner.select_set(True)
    bpy.context.view_layer.objects.active = inner
    bpy.ops.wm.save_as_mainfile(filepath=str((args.output / "garment-intersection.blend").resolve()))
    print("GARMENT_RESULT", len(frames), sum(row["intersecting_triangle_pairs"] > 0 for row in frames),
          peak["frame"], peak["intersecting_triangle_pairs"], frames[0]["intersecting_triangle_pairs"])


def intersection_score(frames):
    counts = [row["intersecting_triangle_pairs"] for row in frames]
    return {"total_pairs": sum(counts), "peak_pairs": max(counts),
            "affected_frames": sum(count > 0 for count in counts)}


def repair_weights(scene, inner, outer, rig, before, weight_stream=None, destination=None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from blender_addons.garment_weight_editor import (
        apply_transfer, armature_modifier, plan_transfer, vertex_weights,
    )

    result = {"before": intersection_score(before), "trials": [], "applied": False}
    selected = sorted({index for row in before for index in row["outer_vertices"]})
    if not selected:
        return dict(result, reason="No intersecting vertices.")
    if any(index >= len(outer.data.vertices) for index in selected) or any(
        not (modifier := armature_modifier(obj)) or not modifier.use_vertex_groups
        for obj in (inner, outer)
    ):
        return dict(result, reason="Expected matching vertex-group skinned meshes.")

    bones = {bone.name for bone in rig.data.bones if bone.use_deform}
    original_names = set(outer.vertex_groups.keys())
    original = {index: vertex_weights(outer, outer.data.vertices[index], bones)
                for index in selected}
    baseline = result["before"]
    best_score = baseline
    best = {}
    for strength in (0.25, 0.5, 0.75, 1.0):
        scene.frame_set(scene.frame_start)
        updates = plan_transfer(inner, outer, selected, strength, 0, bones)
        if weight_stream:
            updates = weight_stream.limit(updates)
        if not updates:
            break
        apply_transfer(outer, updates, bones)
        outer.data.update()
        after = scan_frames(scene, inner, outer)
        score = intersection_score(after)
        result["trials"].append({"blend": strength, **score})
        if (score["total_pairs"] < best_score["total_pairs"]
                and score["peak_pairs"] <= baseline["peak_pairs"]
                and score["affected_frames"] <= baseline["affected_frames"]):
            best_score = score
            best = updates
            result["blend"] = strength
            result["after_frames"] = after
        apply_transfer(outer, original, bones)
        for group in list(outer.vertex_groups):
            if group.name not in original_names:
                outer.vertex_groups.remove(group)
        outer.data.update()
    if best:
        apply_transfer(outer, best, bones)
        outer.data.update()
        if weight_stream:
            weight_stream.write(destination, best)
    return dict(result, applied=bool(best), after=best_score, updated_vertices=len(best))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--inner", default="top")
    parser.add_argument("--outer", default="topVest")
    parser.add_argument("--clip", default="walking")
    parser.add_argument("--repair", action="store_true")
    parser.add_argument("--candidate-glb", type=Path)
    main(parser.parse_args(sys.argv[sys.argv.index("--") + 1:]))
