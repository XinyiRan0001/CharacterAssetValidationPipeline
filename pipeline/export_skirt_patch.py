"""Bake one local skirt adjustment into a single animation in a new GLB."""

import json
import math
import struct
from bisect import bisect_right

from pipeline.repair_glb_skirt import read_accessor, read_glb


def sample_weights(times, rows, time):
    if time <= times[0]:
        return rows[0]
    if time >= times[-1]:
        return rows[-1]
    right = bisect_right(times, time)
    left = right - 1
    mix = (time - times[left]) / (times[right] - times[left])
    return [a + (b - a) * mix for a, b in zip(rows[left], rows[right])]


def float32(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def export_skirt_patch(source, destination, edit, mesh_name="dress", *, garment=False):
    label = "garment" if garment else "skirt"
    doc, raw, offset = read_glb(source)
    nodes = [(i, node) for i, node in enumerate(doc["nodes"])
             if node.get("name") == mesh_name and "mesh" in node and "skin" in node]
    if len(nodes) != 1:
        raise ValueError(f"Expected one skinned mesh named {mesh_name!r}.")
    node_id, node = nodes[0]
    mesh = doc["meshes"][node["mesh"]]
    if (len(mesh["primitives"]) != 1
            or sum(other.get("mesh") == node["mesh"] for other in doc["nodes"]) != 1):
        raise ValueError(f"Use a GLB with one unshared {label} primitive.")
    primitive = mesh["primitives"][0]
    if primitive.get("extensions"):
        raise ValueError("Local repair requires an uncompressed mesh.")
    target_count = len(primitive.get("targets", []))
    if target_count >= 255:
        raise ValueError("The skirt already reaches the preview's morph target limit.")
    count = doc["accessors"][primitive["attributes"]["POSITION"]]["count"]
    values = edit["deltas"]
    if len(values) != count * 3 or not all(math.isfinite(v) for v in values) or not any(values):
        raise ValueError(f"Select a {label} area and enter a nonzero adjustment before exporting.")

    clips = [clip for clip in doc["animations"] if clip.get("name") == edit["clip"]]
    if len(clips) != 1:
        raise ValueError("The selected clip could not be identified in the candidate GLB.")
    clip = clips[0]
    duration = max(doc["accessors"][sampler["input"]]["max"][0] for sampler in clip["samplers"])
    center, radius = float(edit["time"]), float(edit["falloff"])
    if not (math.isfinite(center) and math.isfinite(radius) and 0 <= center <= duration + 0.002
            and 0.001 <= radius <= 2 and duration > 0):
        raise ValueError("Invalid repair time or falloff.")
    if center < 0.001:
        center = 0.0
    if duration - center < 0.001:
        center = duration
    points = {0.0: 0.0, duration: 0.0}
    points.update({max(0, center-radius): max(0, 1-center/radius),
                   min(duration, center+radius): max(0, 1-(duration-center)/radius),
                   center: 1.0})
    points = {float32(time): value for time, value in points.items()}
    times = sorted(points)
    patch_rows = [[points[time]] for time in times]

    binary = bytearray(raw[offset:offset + doc["buffers"][0]["byteLength"]])

    def append_accessor(numbers, kind, width, bounds=False):
        binary.extend(bytes(-len(binary) % 4))
        start = len(binary)
        binary.extend(struct.pack(f"<{len(numbers)}f", *numbers))
        view = len(doc["bufferViews"])
        doc["bufferViews"].append({"buffer": 0, "byteOffset": start,
                                   "byteLength": len(binary) - start})
        accessor = {"bufferView": view, "componentType": 5126, "type": kind,
                    "count": len(numbers) // width}
        if bounds:
            accessor["min"] = [min(numbers[i::width]) for i in range(width)]
            accessor["max"] = [max(numbers[i::width]) for i in range(width)]
        doc["accessors"].append(accessor)
        return len(doc["accessors"]) - 1

    defaults = list(node.get("weights", mesh.get("weights", [0.0] * target_count)))
    if len(defaults) != target_count:
        raise ValueError("Invalid default skirt weights.")
    for animation in doc["animations"]:
        channels = [channel for channel in animation["channels"]
                    if channel["target"].get("node") == node_id and channel["target"].get("path") == "weights"]
        if len(channels) > 1:
            raise ValueError("Expected at most one skirt weight channel per animation.")
        if not channels and animation is not clip:
            continue
        if channels:
            channel = channels[0]
            sampler = animation["samplers"][channel["sampler"]]
            interpolation = sampler.get("interpolation", "LINEAR")
            source_times = [row[0] for row in read_accessor(
                doc, raw, offset, sampler["input"], kind="SCALAR", weight=True
            )]
            source_values = [row[0] for row in read_accessor(
                doc, raw, offset, sampler["output"], kind="SCALAR", weight=True
            )]
            expected_rows = len(source_times) * (3 if interpolation == "CUBICSPLINE" else 1)
            if not source_times or not target_count or len(source_values) != target_count * expected_rows:
                raise ValueError("Invalid existing skirt animation weights.")
            rows = [source_values[i:i + target_count]
                    for i in range(0, len(source_values), target_count)]
            if animation is clip:
                if interpolation != "LINEAR":
                    raise ValueError("This clip has a nonlinear skirt track. Use a linear baked candidate.")
                key_times = sorted(set(source_times) | set(times))
                output = [value for time in key_times
                          for value in (*sample_weights(source_times, rows, time),
                                        sample_weights(times, patch_rows, time)[0])]
                input_id = append_accessor(key_times, "SCALAR", 1, True)
            else:
                output = [value for row in rows for value in (*row, 0.0)]
                input_id = sampler["input"]
        else:
            interpolation = "LINEAR"
            input_id = append_accessor(times, "SCALAR", 1, True)
            output = [value for time in times for value in (*defaults, points[time])]
            channel = {"target": {"node": node_id, "path": "weights"}}
            animation["channels"].append(channel)
        channel["sampler"] = len(animation["samplers"])
        animation["samplers"].append({"input": input_id,
                                      "output": append_accessor(output, "SCALAR", 1),
                                      "interpolation": interpolation})

    primitive.setdefault("targets", []).append({"POSITION": append_accessor(values, "VEC3", 3, True)})
    mesh["weights"] = [*mesh.get("weights", [0.0] * target_count), 0.0]
    if "weights" in node:
        node["weights"] = [*node["weights"], 0.0]
    extras = mesh.setdefault("extras", {})
    names = extras.get("targetNames", [])
    if len(names) != target_count:
        names = [f"{label.capitalize()} shape {index + 1}" for index in range(target_count)]
    extras["targetNames"] = [*names, f"Local {label} correction {target_count + 1}"]
    doc["buffers"][0]["byteLength"] = len(binary)
    binary.extend(bytes(-len(binary) % 4))
    header = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()
    header += b" " * (-len(header) % 4)
    with destination.open("xb") as output:
        output.write(struct.pack("<4sII", b"glTF", 2, 28 + len(header) + len(binary)))
        output.write(struct.pack("<I4s", len(header), b"JSON") + header)
        output.write(struct.pack("<I4s", len(binary), b"BIN\0") + binary)
