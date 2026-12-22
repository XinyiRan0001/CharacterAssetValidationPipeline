bl_info = {
    "name": "Character Asset Report Review",
    "author": "Character Asset Validation Pipeline",
    "version": (1, 1, 0),
    "blender": (4, 0, 0),
    "location": "3D View > Sidebar > Asset Review",
    "category": "3D View",
}

import hashlib
import json
import os
import re
from pathlib import Path

import bpy
from bpy.props import IntProperty, StringProperty
from bpy_extras.io_utils import ImportHelper


def topology_signature(mesh):
    """Fingerprint indexed connectivity independently of pose and vertex positions."""
    connectivity = (len(mesh.vertices), [tuple(edge.vertices) for edge in mesh.edges],
                    [tuple(face.vertices) for face in mesh.polygons])
    return hashlib.sha256(json.dumps(connectivity, separators=(",", ":")).encode()).hexdigest()


# Reports are session data. Bind each cache entry to the currently open file.
_loaded = {}


def path_key(path):
    return os.path.normcase(os.path.normpath(path.replace("\\", "/")))


def report_for_current_file():
    return _loaded.get(path_key(bpy.data.filepath))


class ASSETREVIEW_OT_load(bpy.types.Operator, ImportHelper):
    bl_idname = "asset_review.load_report"
    bl_label = "Load Validation Report"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def execute(self, context):
        if not bpy.data.filepath:
            self.report({"ERROR"}, "Open the saved .blend file before loading its validation report.")
            return {"CANCELLED"}
        key = path_key(bpy.data.filepath)
        try:
            payload = json.loads(Path(self.filepath).read_text(encoding="utf-8-sig"))
            if not isinstance(payload, dict):
                raise ValueError("Expected a validation report.")
            assets = payload.get("assets", [payload])
            if not isinstance(assets, list):
                raise ValueError("Expected a list of validated assets.")
            matches = [asset for asset in assets if isinstance(asset, dict)
                       and isinstance(asset.get("asset"), str) and path_key(asset["asset"]) == key]
            if len(matches) != 1:
                raise ValueError("The report must contain one entry for this exact .blend path. Revalidate if the file moved.")
            asset = matches[0]
            findings = asset.get("findings")
            if not isinstance(findings, list) or not all(
                isinstance(row, dict) and isinstance(row.get("details", {}), dict)
                for row in findings
            ):
                raise ValueError("The asset entry is missing valid findings.")
        except (OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _loaded[key] = asset
        return {"FINISHED"}


class ASSETREVIEW_OT_locate(bpy.types.Operator):
    bl_idname = "asset_review.locate"
    bl_label = "Locate"
    finding_index: IntProperty()
    object_name: StringProperty()

    def execute(self, context):
        asset = report_for_current_file()
        if not asset or not 0 <= self.finding_index < len(asset["findings"]):
            return {"CANCELLED"}
        if asset.get("scene") and asset["scene"] != context.scene.name:
            self.report({"ERROR"}, f"Switch to the reported scene {asset['scene']!r}.")
            return {"CANCELLED"}
        if asset.get("view_layer") and asset["view_layer"] != context.view_layer.name:
            self.report({"ERROR"}, f"Switch to the reported view layer {asset['view_layer']!r}.")
            return {"CANCELLED"}
        row = asset["findings"][self.finding_index]
        detail = row.get("details", {})
        name = self.object_name or row.get("subject", "")
        obj = context.view_layer.objects.get(name)
        if obj is None or not obj.visible_get() or obj.hide_select:
            self.report({"WARNING"}, f"Make {name!r} visible and selectable in the active view layer.")
            return {"CANCELLED"}

        indices = detail.get("vertex_indices") if row.get("rule") == "deformation" else None
        legacy = False
        if indices:
            meshes = asset.get("mesh_objects", [])
            stored = next((mesh for mesh in meshes if mesh.get("name") == name), {})
            if (obj.type != "MESH" or stored.get("vertices") != len(obj.data.vertices)
                    or stored.get("faces") != len(obj.data.polygons)
                    or not all(type(i) is int and 0 <= i < len(obj.data.vertices) for i in indices)):
                self.report({"ERROR"}, "Mesh differs from the report. Run validation again.")
                return {"CANCELLED"}
            fingerprint = stored.get("topology_signature")
            if fingerprint and fingerprint != topology_signature(obj.data):
                self.report({"ERROR"}, "Mesh connectivity differs from the report. Run validation again.")
                return {"CANCELLED"}
            legacy = not fingerprint

        if context.object and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for selected in context.selected_objects:
            selected.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        frame = detail.get("frame", asset.get("frame"))
        if type(frame) is int:
            context.scene.frame_set(frame)
        if indices:
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_mode(type="VERT")
            bpy.ops.mesh.select_all(action="DESELECT")
            # BMesh uses the original mesh's vertex indices in Edit Mode.
            import bmesh
            mesh = bmesh.from_edit_mesh(obj.data)
            mesh.verts.ensure_lookup_table()
            if any(mesh.verts[index].hide for index in indices):
                bpy.ops.mesh.reveal(select=False)
            for index in indices:
                mesh.verts[index].select_set(True)
            mesh.select_flush_mode()
            bmesh.update_edit_mesh(obj.data)
            if context.area and context.area.type == "VIEW_3D":
                overlay = context.area.spaces.active.overlay
                overlay.show_overlays = True
                overlay.show_stats = True
            if legacy:
                self.report({"WARNING"}, "Older report. Vertex and face counts match. Revalidate if topology was edited.")
        return {"FINISHED"}


def report_issues(asset):
    return [(index, row) for index, row in enumerate(asset["findings"])
            if row.get("status") in {"WARN", "FAIL", "ERROR"}]


class ASSETREVIEW_OT_issues(bpy.types.Operator):
    bl_idname = "asset_review.show_issues"
    bl_label = "Review Issues"

    @classmethod
    def poll(cls, context):
        return report_for_current_file() is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=490)

    def execute(self, context):
        return {"FINISHED"}

    def draw(self, context):
        asset = report_for_current_file()
        layout = self.layout
        if not asset:
            return
        warnings = report_issues(asset)
        layout.label(text=f"{Path(asset['asset']).name} · {len(warnings)} issues")
        if not warnings:
            layout.label(text="No warnings or failures in this report.")
            return
        layout.label(text="Click an issue to locate it in the viewport.")
        for index, row in warnings:
            rule = row.get("rule", "")
            detail = row.get("details", {})
            subject = row.get("subject") or "Scene"
            frame = detail.get("frame", asset.get("frame", "?"))
            icon = "ERROR" if row.get("status") != "WARN" else "INFO"
            box = layout.column(align=True)
            if rule == "deformation":
                count = len(detail.get("vertex_indices", []))
                label = f"{subject} · {count} flagged vertices · Frame {frame}"
                if detail.get("review_required"):
                    box.label(text="Review alongside the dependency cycle.")
            elif rule == "naming":
                suggestion = re.sub(r"[^A-Za-z0-9_]+", "_", subject).strip("_") or "Object"
                if suggestion[0].isdigit():
                    suggestion = "_" + suggestion
                label = f"{subject} · Naming · Suggested: {suggestion}"
            else:
                label = f"{subject} · {rule.replace('_', ' ').title() or row.get('status', '')}"
            names = detail.get("objects", []) if rule == "dependency_cycle" else [row.get("subject")]
            for name in names:
                if name:
                    button = box.operator(ASSETREVIEW_OT_locate.bl_idname,
                                          text=f"{name} · Dependency cycle · Frame {frame}"
                                          if rule == "dependency_cycle" else label, icon=icon)
                    button.finding_index = index
                    button.object_name = name
            if rule == "dependency_cycle":
                for driver in detail.get("shape_key_drivers", []):
                    box.label(text=f"Shape key driver · {driver}")
                box.operator("asset_review.copy_trace").finding_index = index
            elif rule not in {"deformation", "naming"} and row.get("description"):
                box.label(text=row["description"])


class ASSETREVIEW_PT_review(bpy.types.Panel):
    bl_label = "Validation Report"
    bl_idname = "ASSETREVIEW_PT_review"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Asset Review"

    def draw(self, context):
        self.layout.operator(ASSETREVIEW_OT_load.bl_idname, icon="FILE_FOLDER")
        asset = report_for_current_file()
        if asset:
            count = len(report_issues(asset))
            self.layout.operator(ASSETREVIEW_OT_issues.bl_idname,
                                 text=f"Review Issues ({count})", icon="VIEWZOOM")


class ASSETREVIEW_OT_copy_trace(bpy.types.Operator):
    bl_idname = "asset_review.copy_trace"
    bl_label = "Copy Blender Cycle Trace"
    finding_index: IntProperty()

    def execute(self, context):
        asset = report_for_current_file()
        if not asset or not 0 <= self.finding_index < len(asset["findings"]):
            return {"CANCELLED"}
        trace = asset["findings"][self.finding_index].get("details", {}).get("blender_trace", [])
        if not trace:
            self.report({"WARNING"}, "No dependency chain was recorded in this report.")
            return {"CANCELLED"}
        context.window_manager.clipboard = "\n".join(trace)
        self.report({"INFO"}, "Blender dependency chain copied.")
        return {"FINISHED"}


classes = (ASSETREVIEW_OT_load, ASSETREVIEW_OT_locate, ASSETREVIEW_OT_copy_trace,
           ASSETREVIEW_OT_issues, ASSETREVIEW_PT_review)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    _loaded.clear()


if __name__ == "__main__":
    register()
