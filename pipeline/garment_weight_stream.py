"""Map Blender's repaired garment weights back to the original GLB vertex stream."""

import numpy as np

from pipeline.repair_glb_skirt import accessor_layout, read_accessor, read_glb


class GarmentWeightStream:
    def __init__(self, source, name, obj):
        self.doc, self.original, self.base = read_glb(source)
        nodes = self.doc["nodes"]
        matches = [node for node in nodes if node.get("name") == name and "skin" in node]
        if len(matches) != 1:
            raise ValueError(f"Expected one skinned GLB node named {name!r}.")
        node = matches[0]
        if sum(n.get("mesh") == node["mesh"] for n in nodes) != 1:
            raise ValueError("The outer garment must have its own mesh.")
        primitives = self.doc["meshes"][node["mesh"]]["primitives"]
        if len(primitives) != 1 or primitives[0].get("extensions"):
            raise ValueError("The outer garment must have one uncompressed primitive.")
        attrs = primitives[0]["attributes"]
        if "JOINTS_1" in attrs or "WEIGHTS_1" in attrs:
            raise ValueError("Only four influences per vertex are supported.")
        joints, weights = attrs["JOINTS_0"], attrs["WEIGHTS_0"]
        for stream in (joints, weights):
            uses = sum(stream in p["attributes"].values() for mesh in self.doc["meshes"]
                       for p in mesh["primitives"])
            if uses != 1:
                raise ValueError("The outer garment's weight streams must be exclusive.")
        positions = read_accessor(self.doc, self.original, self.base, attrs["POSITION"], kind="VEC3")
        if len(positions) != len(obj.data.vertices):
            raise ValueError("Blender reordered or merged the outer garment's vertices.")
        actual = np.array([tuple(vertex.co) for vertex in obj.data.vertices])
        input_points = np.column_stack((positions, np.ones(len(positions))))
        transform = np.linalg.lstsq(input_points, actual, rcond=None)[0]
        if np.max(np.abs(input_points @ transform - actual)) > 1e-4:
            raise ValueError("Could not match Blender's garment vertices to GLB indices.")
        self.joints = {nodes[index]["name"]: slot
                       for slot, index in enumerate(self.doc["skins"][node["skin"]]["joints"])}
        self.joint_layout = accessor_layout(self.doc, joints)
        self.weight_layout = accessor_layout(self.doc, weights, weight=True)
        if self.joint_layout[-1] != len(actual) or self.weight_layout[-1] != len(actual):
            raise ValueError("Unexpected garment weight count.")

    def limit(self, updates):
        result = {}
        for index, weights in updates.items():
            strongest = sorted(((name, value) for name, value in weights.items()
                                if name in self.joints), key=lambda item: (-item[1], item[0]))[:4]
            total = sum(value for _, value in strongest)
            if total:
                result[index] = {name: value / total for name, value in strongest}
        return result

    def write(self, destination, updates):
        data = bytearray(self.original)
        joint_struct, joint_start, joint_stride, _ = self.joint_layout
        weight_struct, weight_start, weight_stride, _ = self.weight_layout
        for index, entry in updates.items():
            slots = [self.joints[name] for name in entry]
            values = list(entry.values())
            padding = [0] * (4 - len(slots))
            joint_struct.pack_into(data, self.base + joint_start + joint_stride * index, *slots, *padding)
            weight_struct.pack_into(data, self.base + weight_start + weight_stride * index, *values, *padding)
        with destination.open("xb") as stream:
            stream.write(data)
