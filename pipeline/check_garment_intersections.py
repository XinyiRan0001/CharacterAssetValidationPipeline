"""Inspect two evaluated garment meshes across one imported glTF animation."""

import argparse
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils.bvhtree import BVHTree


def scan_frames(scene, inner, outer, cover=None):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    frames = []
    for frame in range(scene.frame_start, scene.frame_end + 1):
        scene.frame_set(frame)
        inner_tree, inner_triangles, _ = surface(inner, depsgraph)
        outer_tree, outer_triangles, _ = surface(outer, depsgraph)
        pairs = inner_tree.overlap(outer_tree)
        row = {
            "frame": frame,
            "seconds": (frame - scene.frame_start) * scene.render.fps_base / scene.render.fps,
            "intersecting_triangle_pairs": len(pairs),
            "inner_vertices": sorted({v for i, _ in pairs for v in inner_triangles[i]}),
            "outer_vertices": sorted({v for _, j in pairs for v in outer_triangles[j]}),
        }
        if cover:
            cover_tree, _, _ = surface(cover, depsgraph)
            row["cover_pairs"] = len(outer_tree.overlap(cover_tree))
        frames.append(row)
    return frames


def surface(obj, depsgraph):
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.data
    mesh.calc_loop_triangles()
    vertices = [evaluated.matrix_world @ vertex.co for vertex in mesh.vertices]
    triangles = [tuple(triangle.vertices) for triangle in mesh.loop_triangles]
    return BVHTree.FromPolygons(vertices, triangles, all_triangles=True), triangles, vertices


def main(args):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(args.source))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from pipeline.repair_glb_skirt import read_glb
    document, _, _ = read_glb(args.source)

    def imported_mesh(name):
        obj = bpy.data.objects.get(name)
        if obj and obj.type == "MESH":
            return obj
        if obj:
            children = [child for child in obj.children_recursive if child.type == "MESH"]
            if len(children) == 1:
                return children[0]
        nodes = [node for node in document["nodes"] if node.get("name") == name and "mesh" in node]
        if len(nodes) == 1:
            mesh_name = document["meshes"][nodes[0]["mesh"]].get("name")
            matches = [obj for obj in bpy.data.objects if obj.type == "MESH" and obj.data.name == mesh_name]
            if len(matches) == 1:
                return matches[0]
        raise ValueError(f"Could not identify imported mesh {name!r}.")

    inner, outer = (imported_mesh(name) for name in (args.inner, args.outer))
    cover = imported_mesh(args.cover) if args.cover else None
    meshes = (inner, outer, cover) if cover else (inner, outer)
    rig = inner.find_armature()
    if len(set(meshes)) != len(meshes) or rig is None or any(obj.find_armature() != rig for obj in meshes):
        raise ValueError("Choose distinct meshes skinned to the same rig.")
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
    for obj in meshes:
        keys = obj.data.shape_keys
        if not keys or not keys.animation_data:
            continue
        weights = keys.animation_data
        matching = [strip for track in weights.nla_tracks for strip in track.strips
                    if strip.action.name.startswith(args.clip + "_")]
        if len(matching) > 1:
            raise ValueError(f"Multiple morph tracks for {obj.name!r} in {args.clip!r}.")
        if matching:
            weights.action = matching[0].action
        elif not (weights.action and weights.action.name.startswith(args.clip + "_")):
            weights.action = None
        for track in weights.nla_tracks:
            track.mute = True
    scene = bpy.context.scene
    start, end = actions[0].frame_range
    scene.frame_start, scene.frame_end = math.ceil(start), math.floor(end)
    frames = scan_frames(scene, inner, outer, cover)
    peak = max(frames, key=lambda row: row["intersecting_triangle_pairs"])
    args.output.mkdir(parents=True, exist_ok=True)
    report = {"clip": args.clip, "inner": inner.name, "outer": outer.name,
              "peak": peak, "frames": frames}
    if args.report_only:
        from pipeline.collision_timeline import collision_intervals, contact_triangles
        report["fps"] = scene.render.fps / scene.render.fps_base
        report["intervals"] = []
        pairs = [(args.inner, "intersecting_triangle_pairs")]
        if cover:
            pairs.append((args.cover, "cover_pairs"))
        for lane, (name, field) in enumerate(pairs):
            samples = [(row["frame"], {args.outer: 0, name: row[field]} if row[field] else {})
                       for row in frames]
            intervals = collision_intervals(samples, 1, report["fps"])
            for interval in intervals:
                if cover:
                    interval["lane"] = lane
                    interval["label"] = f"{args.inner} / {args.outer}" if lane == 0 else f"{args.outer} / {args.cover}"
            report["intervals"].extend(intervals)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        rows = {row["frame"]: row for row in frames}
        for interval in report["intervals"]:
            scene.frame_set(interval["frame"])
            inner_tree, _, _ = surface(inner, depsgraph)
            outer_tree, faces, vertices = surface(outer, depsgraph)
            indices = {index for _, index in inner_tree.overlap(outer_tree)}
            if cover:
                cover_tree, _, _ = surface(cover, depsgraph)
                indices.update(index for index, _ in outer_tree.overlap(cover_tree))
                row = rows[interval["frame"]]
                interval["pairs"] = {
                    f"{args.inner} / {args.outer}": row["intersecting_triangle_pairs"],
                    f"{args.outer} / {args.cover}": row["cover_pairs"],
                }
            interval["faces"] = contact_triangles(vertices, faces, indices)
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
    if args.candidate_glb or args.report_only:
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
    parser.add_argument("--cover", help="Optional covering mesh to check against the editable garment.")
    parser.add_argument("--clip", default="walking")
    parser.add_argument("--repair", action="store_true")
    parser.add_argument("--candidate-glb", type=Path)
    parser.add_argument("--report-only", action="store_true")
    main(parser.parse_args(sys.argv[sys.argv.index("--") + 1:]))
