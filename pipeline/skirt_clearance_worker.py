"""Blender worker for a sampled skirt/leg clearance pass on one GLB clip."""

import argparse
import json
import math
import struct
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.repair_glb_skirt import read_accessor, read_glb


def points(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return np.array([tuple(evaluated.matrix_world @ vertex.co) for vertex in evaluated.data.vertices])


def triangles(obj):
    obj.data.calc_loop_triangles()
    return [tuple(item.vertices) for item in obj.data.loop_triangles]


def surface(vertices, faces):
    return BVHTree.FromPolygons(vertices.tolist(), faces, all_triangles=True)


def set_frame(scene, frame):
    scene.frame_set(math.floor(frame), subframe=frame % 1)


def import_clip(path, document, clip_name, body_name, shoes_name, inner_name=""):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(path))

    def find_mesh(name):
        nodes = [node for node in document["nodes"] if node.get("name") == name and "mesh" in node]
        if len(nodes) != 1:
            raise ValueError(f"Expected one GLB mesh node named {name!r}.")
        mesh_name = document["meshes"][nodes[0]["mesh"]].get("name")
        named = bpy.data.objects.get(name)
        if named and named.type == "MESH":
            return named, nodes[0]
        matches = [obj for obj in bpy.data.objects if obj.type == "MESH" and obj.data.name == mesh_name]
        if len(matches) != 1:
            raise ValueError(f"Could not identify imported mesh {name!r}.")
        return matches[0], nodes[0]

    skirt, node = find_mesh("dress")
    body, _ = find_mesh(body_name)
    shoes = find_mesh(shoes_name)[0] if shoes_name else None
    inner = find_mesh(inner_name)[0] if inner_name else None
    extras = [obj for obj in (shoes, inner) if obj is not None]
    if len({skirt, body, *extras}) != len(extras) + 2:
        raise ValueError("Skirt, body, shoes and inner clothing must be different meshes.")
    rig = skirt.find_armature()
    if not rig or any(obj.find_armature() != rig for obj in (body, *extras)):
        raise ValueError("Collision meshes and dress must use the same armature.")
    actions = [action for action in bpy.data.actions
               if action.name.startswith(clip_name + "_")
               and any(curve.data_path.startswith("pose.bones") for curve in action.fcurves)]
    if len(actions) != 1:
        raise ValueError(f"Could not isolate the rig animation {clip_name!r}.")
    for obj in bpy.context.scene.objects:
        if obj.animation_data:
            for track in obj.animation_data.nla_tracks:
                if obj == rig or all(not strip.action.name.startswith(clip_name + "_")
                                     for strip in track.strips):
                    track.mute = True
    rig.animation_data.action = actions[0]
    if skirt.data.shape_keys and skirt.data.shape_keys.animation_data:
        animation = skirt.data.shape_keys.animation_data
        shapes = [strip.action for track in animation.nla_tracks for strip in track.strips
                  if strip.action.name.startswith(clip_name + "_")]
        for track in animation.nla_tracks:
            track.mute = True
        if len(shapes) == 1:
            animation.action = shapes[0]
    return skirt, node, body, extras, rig, actions[0]


class Clearance:
    def __init__(self, skirt, body, extras, rig):
        self.scene = bpy.context.scene
        self.skirt = skirt
        self.skirt_faces = triangles(skirt)
        self.rest = np.array([tuple(vertex.co) for vertex in skirt.data.vertices])
        rig.data.pose_position = "REST"
        bpy.context.view_layer.update()
        skirt_z = points(skirt)[:, 2]
        body_z = points(body)[:, 2]
        leg_groups = {group.index for group in body.vertex_groups
                      if group.name.startswith(("UpperLeg.", "LowerLeg.", "Foot.", "Toe."))}
        if not leg_groups:
            raise ValueError("Body mesh has no recognized leg vertex groups.")
        leg_weight = [sum(item.weight for item in vertex.groups if item.group in leg_groups)
                      for vertex in body.data.vertices]
        waist = np.quantile(skirt_z, 0.95)
        pelvis_groups = {group.index for group in body.vertex_groups
                         if group.name.casefold() in {"hips", "pelvis", "spine"}}
        pelvis_weight = [sum(item.weight for item in vertex.groups if item.group in pelvis_groups)
                         for vertex in body.data.vertices]
        body_faces = [face for face in triangles(body)
                      if min(body_z[i] for i in face) <= waist + 0.14
                      and (max(leg_weight[i] for i in face) >= 0.05
                           or (min(body_z[i] for i in face) >= waist - 0.22
                               and max(pelvis_weight[i] for i in face) >= 0.15))]
        if not body_faces:
            raise ValueError("No leg faces matched the body mesh.")
        self.colliders = [(body, body_faces)]
        for obj in extras:
            self.colliders.append((obj, triangles(obj)))
        rig.data.pose_position = "POSE"
        bpy.context.view_layer.update()

        height = float(np.ptp(skirt_z))
        if height <= 0:
            raise ValueError("Skirt has no vertical extent.")
        self.pins = np.clip((waist - skirt_z) / (height * 0.2), 0.12, 1.0)
        self.upper = skirt_z >= np.quantile(skirt_z, 0.9)
        self.height = height
        groups = {}
        for index, position in enumerate(self.rest):
            groups.setdefault(tuple(np.round(position, 6)), []).append(index)
        self.groups = list(groups.values())
        self.vertex_group = np.empty(len(self.rest), dtype=int)
        for index, vertices in enumerate(self.groups):
            self.vertex_group[vertices] = index
        self.adjacency = [set() for _ in self.groups]
        for face in self.skirt_faces:
            for a, b in zip(face, face[1:] + face[:1]):
                ga, gb = self.vertex_group[[a, b]]
                if ga != gb:
                    self.adjacency[ga].add(gb)
                    self.adjacency[gb].add(ga)

    def collider_surfaces(self):
        return [surface(points(obj), faces) for obj, faces in self.colliders]

    def intersections(self, colliders, vertices):
        skirt = surface(vertices, self.skirt_faces)
        return [pair for collider in colliders for pair in collider.overlap(skirt)]

    def sample(self, frame):
        set_frame(self.scene, frame)
        return len(self.intersections(self.collider_surfaces(), points(self.skirt)))

    def contact_field(self, contacts):
        groups = {self.vertex_group[v] for _, index in contacts for v in self.skirt_faces[index]}
        field = np.zeros(len(self.groups))
        for value in (1, 0.68, 0.36, 0.16):
            for group in groups:
                field[group] = value
            groups = {other for group in groups for other in self.adjacency[group] if not field[other]}
        return field[self.vertex_group] * self.pins

    def set_rest(self, coordinates):
        self.skirt.data.vertices.foreach_set("co", coordinates.astype(np.float32).ravel())
        self.skirt.data.update()
        bpy.context.view_layer.update()

    def solve(self, frame, inverse):
        set_frame(self.scene, frame)
        posed = points(self.skirt)
        colliders = self.collider_surfaces()
        contacts = self.intersections(colliders, posed)
        baseline = len(contacts)
        if not baseline:
            return None, 0, 0
        radial = posed - posed[self.upper].mean(axis=0)
        radial[:, 2] = 0
        radial /= np.maximum(np.linalg.norm(radial, axis=1), 0.005)[:, None]
        for group in self.groups:
            radial[group] = radial[group].mean(axis=0)

        best, best_count, best_distance = posed, baseline, 0.0

        def try_fit(vertices):
            nonlocal best, best_count, best_distance
            count = len(self.intersections(colliders, vertices))
            distance = np.linalg.norm(vertices - posed, axis=1).max()
            if (count, distance) < (best_count, best_distance):
                best, best_count, best_distance = vertices, count, distance
            return count

        field = self.contact_field(contacts)
        for spread in (0, 0.45, 1):
            influence = (1 - spread) * field + spread * self.pins
            for extent in np.linspace(0.02, 0.45, 22) * self.height:
                if try_fit(posed + radial * (extent * influence)[:, None]) == 0:
                    break
        for _ in range(10):
            remaining = self.intersections(colliders, best)
            if not remaining:
                break
            prior = best
            influence = self.contact_field(remaining)
            for extent in (0.025, 0.05, 0.085, 0.12):
                vertices = prior + radial * (extent * self.height * influence)[:, None]
                if np.linalg.norm(vertices - posed, axis=1).max() <= self.height * 0.5:
                    try_fit(vertices)
            if best is prior:
                break
        if best_count == baseline:
            return None, baseline, baseline

        derivatives = []
        try:
            for axis in range(3):
                delta = np.zeros(3)
                delta[axis] = 0.025
                self.set_rest(self.rest + delta)
                derivatives.append((points(self.skirt) - posed) / 0.025)
            jacobian = np.stack(derivatives, axis=2)
            displacement = np.einsum("nij,nj->ni", np.linalg.pinv(jacobian), best - posed)
            self.set_rest(self.rest + displacement)
            actual = len(self.intersections(colliders, points(self.skirt)))
        finally:
            self.set_rest(self.rest)
        return displacement @ inverse, baseline, actual


def bake(path, document, raw, offset, node, clip_name, samples, fps):
    mesh = document["meshes"][node["mesh"]]
    primitive = mesh["primitives"][0]
    binary = bytearray(raw[offset:offset + document["buffers"][0]["byteLength"]])

    def append(values, kind, bounds=False):
        values = np.asarray(values, dtype="<f4").reshape(-1, 3 if kind == "VEC3" else 1)
        binary.extend(bytes(-len(binary) % 4))
        view = len(document["bufferViews"])
        document["bufferViews"].append({"buffer": 0, "byteOffset": len(binary),
                                        "byteLength": values.nbytes})
        binary.extend(values.tobytes())
        accessor = {"bufferView": view, "componentType": 5126, "count": len(values), "type": kind}
        if bounds:
            accessor["min"] = values.min(axis=0).tolist()
            accessor["max"] = values.max(axis=0).tolist()
        document["accessors"].append(accessor)
        return len(document["accessors"]) - 1

    frames = sorted(samples)
    edited = []
    targets = {}
    frame_targets = {}
    for frame in frames:
        if samples[frame] is None:
            continue
        key = np.round(samples[frame], decimals=6).astype("<f4").tobytes()
        if key not in targets:
            targets[key] = len(edited)
            edited.append(frame)
        frame_targets[frame] = targets[key]
    if len(edited) > 254:
        raise ValueError("Too many corrective poses. Use a shorter animation.")
    primitive["targets"] = [{"POSITION": append(samples[frame], "VEC3", True)} for frame in edited]
    mesh["weights"] = [0] * len(edited)
    mesh.setdefault("extras", {})["targetNames"] = [f"{clip_name} clearance {frame:g}" for frame in edited]
    animation = next(item for item in document["animations"] if item["name"] == clip_name)
    duration = max(document["accessors"][sampler["input"]]["max"][0] for sampler in animation["samplers"])
    limits = {frame: frame / fps for frame in frames}
    limits[frames[-1]] = min(duration, limits[frames[-1]])
    sampler = len(animation["samplers"])
    animation["samplers"].append({"input": append([limits[frame] for frame in frames], "SCALAR", True),
                                  "output": append([float(frame_targets.get(frame) == index)
                                                    for frame in frames for index in range(len(edited))],
                                                   "SCALAR"),
                                  "interpolation": "LINEAR"})
    animation["channels"].append({"sampler": sampler, "target": {
        "node": document["nodes"].index(node), "path": "weights"}})
    document["buffers"][0]["byteLength"] = len(binary)
    binary.extend(bytes(-len(binary) % 4))
    header = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode()
    header += b" " * (-len(header) % 4)
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(header) + len(binary))
                     + struct.pack("<I4s", len(header), b"JSON") + header
                     + struct.pack("<I4s", len(binary), b"BIN\0") + binary)


def clear_clip(args):
    if not args.check_only and args.output.exists():
        raise ValueError(f"Choose a new output file: {args.output}")
    document, raw, offset = read_glb(args.source)
    skirt, node, body, extras, rig, action = import_clip(
        args.source, document, args.clip, args.body, args.shoes, args.skirt_inner
    )
    mesh = document["meshes"][node["mesh"]]
    solver = Clearance(skirt, body, extras, rig)
    start, end = (round(value * 8) for value in action.frame_range)
    if end - start > 8 * 120:
        raise ValueError("Use an animation shorter than 120 Blender frames.")
    schedule = [tick / 8 for tick in range(start, end + 1)]
    if len(schedule) < 2:
        raise ValueError("Choose an animation with more than one sampled pose.")
    fps = solver.scene.render.fps / solver.scene.render.fps_base
    baseline = [solver.sample(frame) for frame in schedule]
    if args.check_only:
        remaining = [(frame, count) for frame, count in zip(schedule, baseline) if count]
        return {"passed": not remaining, "applied": False, "samples": len(schedule),
                "remaining": remaining, "fps": fps}
    if not any(baseline):
        return {"passed": True, "applied": False, "samples": len(schedule), "remaining": [], "fps": fps}
    if (len(mesh["primitives"]) != 1 or mesh["primitives"][0].get("targets")
            or sum(other.get("mesh") == node["mesh"] for other in document["nodes"]) != 1):
        raise ValueError("Run automatic clearance before adding shape edits, or use Verify Current Candidate.")
    accessor = mesh["primitives"][0]["attributes"]["POSITION"]
    source = read_accessor(document, raw, offset, accessor, kind="VEC3")
    if len(source) != len(solver.rest):
        raise ValueError("The source and Blender vertex counts differ.")
    coordinates = np.column_stack((source, np.ones(len(source))))
    transform = np.linalg.lstsq(coordinates, solver.rest, rcond=None)[0]
    if np.max(np.abs(coordinates @ transform - solver.rest)) > 1e-4:
        raise ValueError("Could not map Blender vertices back to the GLB.")
    inverse = np.linalg.inv(transform[:3])

    corrections = {}
    for frame in schedule[::4] + [schedule[-1]]:
        corrections[frame] = solver.solve(frame, inverse)[0]
    scratch = args.output.with_suffix(".trial.glb")
    verified = []
    for _ in range(3):
        if not any(value is not None for value in corrections.values()):
            break
        # Bake a fresh copy because baking appends accessor and animation data.
        trial_document, _, _ = read_glb(args.source)
        trial_node = trial_document["nodes"][document["nodes"].index(node)]
        bake(scratch, trial_document, raw, offset, trial_node, args.clip, corrections, fps)
        trial = import_clip(scratch, trial_document, args.clip, args.body, args.shoes, args.skirt_inner)
        checker = Clearance(trial[0], trial[2], trial[3], trial[4])
        verified = [(frame, count) for frame in schedule if (count := checker.sample(frame))]
        if not verified:
            scratch.replace(args.output)
            return {"passed": True, "applied": True, "samples": len(schedule),
                    "before_pairs": sum(baseline), "remaining": [], "fps": fps}
        missing = [frame for frame, _ in verified if frame not in corrections]
        if not missing:
            break
        original = import_clip(args.source, document, args.clip, args.body, args.shoes, args.skirt_inner)
        solver = Clearance(original[0], original[2], original[3], original[4])
        for frame in missing:
            corrections[frame] = solver.solve(frame, inverse)[0]
    return {"passed": False, "applied": False, "samples": len(schedule), "fps": fps,
            "before_pairs": sum(baseline), "remaining": verified or [
                (frame, count) for frame, count in zip(schedule, baseline) if count
            ]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--clip", required=True)
    parser.add_argument("--body", default="head")
    parser.add_argument("--shoes", default="shoes")
    parser.add_argument("--skirt-inner", default="pants", help="Mesh under the skirt, or an empty name.")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    report = clear_clip(args)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("SKIRT_CLEARANCE", json.dumps(report), flush=True)
