"""Create a GLB weight repair candidate while preserving its animation data."""

import json
import struct
from collections import defaultdict
from pathlib import Path


def read_glb(path):
    data = path.read_bytes()
    if len(data) < 28:
        raise ValueError("The GLB is missing a complete header.")
    magic, version, length = struct.unpack_from("<4sII", data)
    if (magic, version, length) != (b"glTF", 2, len(data)):
        raise ValueError("Expected a valid GLB 2.0 file.")
    json_length, json_type = struct.unpack_from("<I4s", data, 12)
    bin_offset = 20 + json_length
    if bin_offset + 8 > len(data):
        raise ValueError("The GLB is missing its binary chunk header.")
    bin_length, bin_type = struct.unpack_from("<I4s", data, bin_offset)
    if json_type != b"JSON" or bin_type != b"BIN\0" or bin_offset + 8 + bin_length != len(data):
        raise ValueError("Expected a GLB with one JSON chunk and one binary chunk.")
    return json.loads(data[20:bin_offset]), data, bin_offset + 8


def accessor_layout(doc, index, *, weight=False, kind="VEC4"):
    accessor = doc["accessors"][index]
    view = doc["bufferViews"][accessor["bufferView"]]
    component = accessor["componentType"]
    supported = {5126: "f"} if weight or kind == "VEC3" else {5121: "B", 5123: "H", 5125: "I"}
    if (accessor["type"] != kind or component not in supported
            or "sparse" in accessor or view.get("extensions") or view["buffer"] != 0):
        raise ValueError(f"Repair requires an uncompressed {kind} accessor.")
    size = {"VEC3": 3, "VEC4": 4, "SCALAR": 1}[kind]
    layout = struct.Struct(f"<{size}" + supported[component])
    offset = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    return layout, offset, view.get("byteStride", layout.size), accessor["count"]


def read_accessor(doc, data, base, index, *, kind="VEC4", weight=False):
    layout, offset, stride, count = accessor_layout(doc, index, kind=kind, weight=weight)
    return [layout.unpack_from(data, base + offset + i * stride) for i in range(count)]


def leg_side(influences):
    totals = [
        sum(weight for name, weight in influences if name.startswith(("UpperLeg.", "LowerLeg."))
            and name.endswith("." + side))
        for side in ("L", "R")
    ]
    if max(totals) < 0.25 or min(totals) > 0.1:
        return None
    return "L" if totals[0] > totals[1] else "R"


def local_falloff(doc, data, base, primitive, influences):
    if primitive.get("mode", 4) != 4 or "indices" not in primitive:
        raise ValueError("Skirt repair requires indexed triangles.")
    positions = read_accessor(doc, data, base, primitive["attributes"]["POSITION"], kind="VEC3")
    triangles = read_accessor(doc, data, base, primitive["indices"], kind="SCALAR")
    if len(positions) != len(influences) or len(triangles) % 3:
        raise ValueError("Invalid skirt vertex or triangle count.")
    welded = [tuple(round(value, 6) for value in point) for point in positions]
    adjacency = defaultdict(set)
    sides = [leg_side(values) for values in influences]
    hem = [{name for name, weight in values if name.startswith("Hem.") and weight >= 0.15}
           for values in influences]
    seeds = set()
    indices = [entry[0] for entry in triangles]
    for a, b, c in zip(indices[::3], indices[1::3], indices[2::3]):
        for left, right in ((a, b), (b, c), (c, a)):
            x, y = welded[left], welded[right]
            adjacency[x].add(y)
            adjacency[y].add(x)
            if sides[left] and sides[right] and sides[left] != sides[right] and hem[left] & hem[right]:
                seeds.update((x, y))
    factors = dict.fromkeys(seeds, 1.0)
    frontier = seeds
    for factor in (0.55, 0.25):
        frontier = {other for point in frontier for other in adjacency[point] if other not in factors}
        factors.update(dict.fromkeys(frontier, factor))
    return [factors.get(point, 0.0) for point in welded]


def soft_leg_weights(doc, data, base, primitive, influences, joint_names):
    """Blend a thigh-led skirt field across the front and back seams."""
    if primitive.get("mode", 4) != 4 or "indices" not in primitive:
        raise ValueError("Skirt repair requires indexed triangles.")
    positions = read_accessor(doc, data, base, primitive["attributes"]["POSITION"], kind="VEC3")
    indices = [item[0] for item in
               read_accessor(doc, data, base, primitive["indices"], kind="SCALAR")]
    if len(positions) != len(influences) or len(indices) % 3:
        raise ValueError("Invalid skirt vertex or triangle count.")
    points = [tuple(round(value, 6) for value in position) for position in positions]
    adjacency = {point: set() for point in points}
    for a, b, c in zip(indices[::3], indices[1::3], indices[2::3]):
        for i, j in ((a, b), (b, c), (c, a)):
            if points[i] != points[j]:
                adjacency[points[i]].add(points[j])
                adjacency[points[j]].add(points[i])

    names = ("UpperLeg.L", "LowerLeg.L", "UpperLeg.R", "LowerLeg.R")
    if not all(name in joint_names for name in names):
        raise ValueError("The skin needs named left and right thigh and shin joints.")
    seeds = defaultdict(list)
    for point, entries in zip(points, influences):
        weights = dict(entries)
        left = weights.get(names[0], 0) + weights.get(names[1], 0)
        right = weights.get(names[2], 0) + weights.get(names[3], 0)
        if left + right >= 0.05:
            seeds[point].append(left / (left + right))
    if not seeds:
        raise ValueError("The skirt has no leg influences to guide the blend.")
    anchors = {point: sum(values) / len(values) for point, values in seeds.items()}
    field = {point: anchors.get(point, 0.5) for point in adjacency}
    for _ in range(60):
        smoothed = {}
        for point, neighbors in adjacency.items():
            mean = sum(field[neighbor] for neighbor in neighbors) / len(neighbors) if neighbors else field[point]
            smoothed[point] = 0.035 * anchors[point] + 0.965 * mean if point in anchors else mean
        field = smoothed

    low = min(point[1] for point in points)
    high = max(point[1] for point in points)
    if high <= low:
        raise ValueError("The skirt needs a nonzero vertical extent.")
    joint_ids = {name: index for index, name in enumerate(joint_names)}
    for point, entries in zip(points, influences):
        height = (point[1] - low) / (high - low)
        # Leave the waist attached to its existing rig and let the lower skirt follow the legs.
        waist = max(0, min(1, (height - 0.55) / 0.32))
        blend = 1 - waist * waist * (3 - 2 * waist)
        if blend <= 0:
            yield None
            continue
        left = field[point]
        shin = 0.12 * (1 - height)
        mixed = {name: weight * (1 - blend) for name, weight in entries if weight > 0}
        leg = (left * (1 - shin), left * shin, (1 - left) * (1 - shin), (1 - left) * shin)
        for name, weight in zip(names, leg):
            mixed[name] = mixed.get(name, 0) + blend * weight
        strongest = sorted(mixed.items(), key=lambda item: (-item[1], item[0]))[:4]
        total = sum(weight for _, weight in strongest)
        joints = [joint_ids[name] for name, _ in strongest]
        weights = [weight / total for _, weight in strongest]
        yield (joints + [0] * (4 - len(joints)), weights + [0.0] * (4 - len(weights)))


def repair_skirt(source, destination, mesh_name="dress", strength=0.85, *, soft_follow=False):
    if not 0 < strength <= 1:
        raise ValueError("Weight blend must be above zero and at most one.")
    doc, original, base = read_glb(source)
    data = bytearray(original)
    nodes = doc["nodes"]
    matches = [node for node in nodes if node.get("name") == mesh_name and "skin" in node]
    if len(matches) != 1:
        raise ValueError(f"Expected one skinned mesh named {mesh_name!r}.")
    node = matches[0]
    if sum(other.get("mesh") == node["mesh"] for other in nodes) != 1:
        raise ValueError("Repair requires a mesh that is used by only one node.")
    joint_names = [nodes[index].get("name", "") for index in doc["skins"][node["skin"]]["joints"]]
    if not any(name.startswith("Hem.") for name in joint_names):
        raise ValueError("The skin has no Hem.* joints to receive weight.")
    accessors_used = {}
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            for index in primitive["attributes"].values():
                accessors_used[index] = accessors_used.get(index, 0) + 1
    changed = 0
    for primitive in doc["meshes"][node["mesh"]]["primitives"]:
        attrs = primitive["attributes"]
        if (primitive.get("extensions") or "JOINTS_1" in attrs or "WEIGHTS_1" in attrs
                or "JOINTS_0" not in attrs or "WEIGHTS_0" not in attrs
                or accessors_used[attrs["WEIGHTS_0"]] != 1):
            raise ValueError("Repair requires an exclusive, uncompressed four-influence weight stream.")
        joint_layout, joint_offset, joint_stride, count = accessor_layout(doc, attrs["JOINTS_0"])
        weight_layout, weights, weight_stride, weight_count = accessor_layout(
            doc, attrs["WEIGHTS_0"], weight=True
        )
        if count != weight_count:
            raise ValueError("Joint and weight counts differ.")
        influences = [
            list(zip((joint_names[joint] for joint in joint_ids), values))
            for joint_ids, values in zip(
                read_accessor(doc, original, base, attrs["JOINTS_0"]),
                read_accessor(doc, original, base, attrs["WEIGHTS_0"], weight=True),
            )
        ]
        if soft_follow:
            if accessors_used[attrs["JOINTS_0"]] != 1:
                raise ValueError("Soft follow requires a joint stream unique to the skirt.")
            for index, update in enumerate(
                soft_leg_weights(doc, original, base, primitive, influences, joint_names)
            ):
                if update is None:
                    continue
                joints, values = update
                joint_layout.pack_into(data, base + joint_offset + index * joint_stride, *joints)
                weight_layout.pack_into(data, base + weights + index * weight_stride, *values)
                changed += 1
            continue
        factors = local_falloff(doc, original, base, primitive, influences)
        for index, (entries, factor) in enumerate(zip(influences, factors)):
            if not factor:
                continue
            weight_offset = base + weights + index * weight_stride
            names, weights_at_vertex = zip(*entries)
            values = list(weights_at_vertex)
            hem = [slot for slot, name in enumerate(names) if name.startswith("Hem.")]
            legs = [slot for slot, name in enumerate(names)
                    if name.startswith(("UpperLeg.", "LowerLeg."))]
            hem_total = sum(values[slot] for slot in hem)
            blend = strength * factor
            transfer = blend * sum(values[slot] for slot in legs)
            if hem_total <= 0 or transfer <= 0:
                continue
            for slot in legs:
                values[slot] *= 1 - blend
            for slot in hem:
                values[slot] *= 1 + transfer / hem_total
            weight_layout.pack_into(data, weight_offset, *values)
            changed += 1
    if not changed:
        raise ValueError("No neighboring vertices pulled by opposite legs were found for local repair.")
    with destination.open("xb") as output:
        output.write(data)
    return changed


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--mesh", default="dress")
    parser.add_argument("--blend", type=float, default=0.85)
    parser.add_argument("--soft-follow", action="store_true")
    args = parser.parse_args()
    changed = repair_skirt(args.source, args.destination, args.mesh, args.blend,
                           soft_follow=args.soft_follow)
    print(f"Updated {changed} vertices.")
