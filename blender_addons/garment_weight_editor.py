"""Transfer skeletal weights locally between two garment layers."""

bl_info = {
    "name": "Garment Weight Editor",
    "author": "XinyiRan",
    "version": (1, 0, 0),
    "blender": (4, 0, 0),
    "location": "3D View > Sidebar > Garment",
    "description": "Blend deform weights from a reference garment into selected vertices",
    "category": "Rigging",
}

import bmesh
import bpy
from mathutils.bvhtree import BVHTree


def vertex_weights(obj, vertex, deform_bones):
    return {
        group.name: assignment.weight
        for assignment in vertex.groups
        if (group := obj.vertex_groups[assignment.group]).name in deform_bones
        and assignment.weight > 0
    }


def barycentric(point, a, b, c):
    ab, ac, ap = b - a, c - a, point - a
    aa, bb, cc = ab.dot(ab), ab.dot(ac), ac.dot(ac)
    denominator = aa * cc - bb * bb
    if denominator <= 0:
        return None
    u, v = ap.dot(ab), ap.dot(ac)
    wb = (cc * u - bb * v) / denominator
    wc = (aa * v - bb * u) / denominator
    weights = [max(0, 1 - wb - wc), max(0, wb), max(0, wc)]
    return [weight / sum(weights) for weight in weights]


def plan_transfer(source, target, selected, strength, distance_limit, deform_bones):
    source.data.calc_loop_triangles()
    vertices = [source.matrix_world @ vertex.co for vertex in source.data.vertices]
    triangles = [tuple(t.vertices) for t in source.data.loop_triangles]
    if not triangles:
        raise ValueError("The reference garment has no surface faces.")
    surface = BVHTree.FromPolygons(vertices, triangles, all_triangles=True)
    weights = [vertex_weights(source, vertex, deform_bones) for vertex in source.data.vertices]
    updates = {}
    for index in selected:
        vertex = target.data.vertices[index]
        point = target.matrix_world @ vertex.co
        location, _, triangle_index, distance = surface.find_nearest(point)
        if triangle_index is None or (distance_limit and distance > distance_limit):
            continue
        triangle = triangles[triangle_index]
        factors = barycentric(location, *(vertices[i] for i in triangle))
        if factors is None:
            continue
        reference = {}
        for corner, factor in zip(triangle, factors):
            for group, weight in weights[corner].items():
                reference[group] = reference.get(group, 0) + factor * weight
        reference_total = sum(reference.values())
        if reference_total <= 0:
            continue
        current = vertex_weights(target, vertex, deform_bones)
        current_total = sum(current.values())
        blend = strength if current_total else 1.0
        candidate = {
            group: (1 - blend) * current.get(group, 0) / (current_total or 1)
            + blend * reference.get(group, 0) / reference_total
            for group in current.keys() | reference.keys()
        }
        updates[index] = {group: weight for group, weight in candidate.items() if weight > 0}
    return updates


def apply_transfer(target, updates, deform_bones):
    groups = {group.name: group for group in target.vertex_groups if group.name in deform_bones}
    for index, weights in updates.items():
        existing = vertex_weights(target, target.data.vertices[index], deform_bones)
        for group in existing.keys() - weights.keys():
            groups[group].remove([index])
        for name, weight in weights.items():
            if name not in groups:
                groups[name] = target.vertex_groups.new(name=name)
            groups[name].add([index], weight, "REPLACE")


def armature_modifier(obj):
    modifiers = [modifier for modifier in obj.modifiers if modifier.type == "ARMATURE"
                 and modifier.object and modifier.show_viewport]
    return modifiers[0] if len(modifiers) == 1 else None


class GARMENT_OT_transfer_weights(bpy.types.Operator):
    bl_idname = "mesh.garment_transfer_weights"
    bl_label = "Blend Reference Weights"
    bl_description = "Edit the selected vertices using weights from the nearest reference surface"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "EDIT_MESH" and len(context.objects_in_mode) == 1

    def execute(self, context):
        target = context.edit_object
        source = context.scene.garment_reference
        if source is None or source == target:
            self.report({"ERROR"}, "Choose a different mesh as the reference garment.")
            return {"CANCELLED"}
        reference_rig = armature_modifier(source)
        target_rig = armature_modifier(target)
        if not reference_rig or not target_rig or reference_rig.object != target_rig.object:
            self.report({"ERROR"}, "Both garments need one enabled Armature modifier for the same rig.")
            return {"CANCELLED"}
        if not reference_rig.use_vertex_groups or not target_rig.use_vertex_groups:
            self.report({"ERROR"}, "Enable Vertex Groups on both Armature modifiers first.")
            return {"CANCELLED"}
        if target.data.users > 1:
            self.report({"ERROR"}, "Make the target mesh single-user before editing it.")
            return {"CANCELLED"}
        deform_bones = {bone.name for bone in target_rig.object.data.bones if bone.use_deform}
        locked = [group.name for group in target.vertex_groups
                  if group.name in deform_bones and group.lock_weight]
        if locked:
            self.report({"ERROR"}, "Unlock the target's deform groups before transfer.")
            return {"CANCELLED"}
        edit_mesh = bmesh.from_edit_mesh(target.data)
        edit_mesh.verts.index_update()
        selected = [vertex.index for vertex in edit_mesh.verts if vertex.select and not vertex.hide]
        if not selected:
            self.report({"ERROR"}, "Select the target vertices to edit.")
            return {"CANCELLED"}
        bpy.ops.object.mode_set(mode="OBJECT")
        try:
            updates = plan_transfer(source, target, selected, context.scene.garment_strength,
                                    context.scene.garment_max_distance, deform_bones)
            apply_transfer(target, updates, deform_bones)
        except ValueError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        finally:
            bpy.ops.object.mode_set(mode="EDIT")
        if not updates:
            self.report({"WARNING"}, "No selected vertices matched a weighted reference face.")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Updated {len(updates)} vertices, skipped {len(selected) - len(updates)}.")
        return {"FINISHED"}


class GARMENT_PT_weight_editor(bpy.types.Panel):
    bl_label = "Garment Weight Editor"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Garment"

    def draw(self, context):
        layout = self.layout
        layout.prop(context.scene, "garment_reference")
        layout.prop(context.scene, "garment_strength")
        layout.prop(context.scene, "garment_max_distance")
        if context.mode != "EDIT_MESH":
            layout.label(text="Select target vertices in Edit Mode.")
        layout.operator("mesh.garment_transfer_weights")


CLASSES = (GARMENT_OT_transfer_weights, GARMENT_PT_weight_editor)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.garment_reference = bpy.props.PointerProperty(
        name="Reference", type=bpy.types.Object,
        poll=lambda _scene, obj: obj.type == "MESH",
    )
    bpy.types.Scene.garment_strength = bpy.props.FloatProperty(
        name="Blend", default=0.5, min=0.01, max=1, subtype="FACTOR",
    )
    bpy.types.Scene.garment_max_distance = bpy.props.FloatProperty(
        name="Max Distance", description="Maximum reference distance in world units, or 0 for unlimited",
        default=0, min=0, subtype="DISTANCE",
    )


def unregister():
    del bpy.types.Scene.garment_max_distance
    del bpy.types.Scene.garment_strength
    del bpy.types.Scene.garment_reference
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
