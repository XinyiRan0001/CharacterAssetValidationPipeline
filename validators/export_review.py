"""Write a Blender review copy with native selection, groups, markers and notes."""

import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_addons.asset_report_review import topology_signature


def write_review(report, destination, preferred):
    source = Path(bpy.data.filepath).resolve()
    destination = destination.resolve()
    if destination == source or destination.exists() or destination.suffix.lower() != ".blend":
        raise ValueError("Choose a new .blend file for the review copy.")
    scene = bpy.context.scene
    if source != Path(report["asset"]).resolve() or scene.name != report["scene"]:
        raise ValueError("This validation result does not match the open file and scene.")
    if bpy.context.view_layer.name != report["view_layer"]:
        raise ValueError("The active view layer has changed. Validate the asset again.")

    inventory = {mesh["name"]: mesh for mesh in report["mesh_objects"]}
    findings = [row for row in report["findings"] if row["status"] in {"WARN", "FAIL", "ERROR"}]
    prepared = []
    for row in findings:
        if row["rule"] != "deformation" or not row["details"].get("vertex_indices"):
            continue
        name = row["subject"]
        obj = bpy.context.view_layer.objects.get(name)
        stored = inventory.get(name, {})
        vertices = row["details"]["vertex_indices"]
        if (not obj or obj.type != "MESH" or len(obj.data.vertices) != stored.get("vertices")
                or topology_signature(obj.data) != stored.get("topology_signature")
                or not all(type(i) is int and 0 <= i < len(obj.data.vertices) for i in vertices)):
            raise ValueError(f"Mesh {name!r} has changed or lacks a topology signature. Validate it again.")
        prepared.append((obj, vertices, row["details"]["frame"]))

    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    notes = [f"Validation review for {source.name}", f"Scene {scene.name} · Frame {report['frame']}", ""]
    summaries = []
    traces = []
    for row in findings:
        summaries.append(f"{row['status']} · {row['subject'] or 'Scene'} · {row['description']}")
        trace = row["details"].get("blender_trace", [])
        if trace:
            traces.extend(["", *trace])
    if not findings:
        summaries.append("No warnings or failures were reported.")
    groups = []
    frames = {}
    for obj, vertices, frame in prepared:
        group = obj.vertex_groups.new(name=f"Review_Deformation_{len(vertices)}")
        group.add(vertices, 1.0, "REPLACE")
        groups.append((obj, vertices, frame, group))
        frames.setdefault(frame, []).append((obj.name, len(vertices)))

    if groups:
        obj, vertices, frame, group = next(
            (entry for entry in groups if entry[0].name == preferred), groups[0])
        scene.frame_set(frame)
        for selected in bpy.context.selected_objects:
            selected.select_set(False)
        obj.hide_set(False)
        obj.hide_select = False
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        obj.vertex_groups.active_index = group.index
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.reveal(select=False)
        bpy.ops.mesh.select_mode(type="VERT")
        bpy.ops.mesh.select_all(action="DESELECT")
        bpy.ops.object.vertex_group_select()
        notes.extend([f"Selected · {obj.name} · {len(vertices)} vertices · Frame {frame}", ""])
    for frame, entries in frames.items():
        name, count = entries[0]
        fallback = f"Review {name} · {count} vertices"
        if groups and frame == scene.frame_current:
            fallback = f"Review {obj.name} · {len(vertices)} vertices"
        label = fallback if len(entries) == 1 else f"{fallback} (+{len(entries) - 1} meshes)"
        scene.timeline_markers.new(label, frame=frame)

    text = bpy.data.texts.new("Validation Notes")
    group_notes = [f"{obj.name} · Frame {frame} · Vertex group {group.name}"
                   for obj, _, frame, group in groups]
    text.write("\n".join([*notes, *summaries, "", *group_notes, *traces]) + "\n")
    text.cursor_set(0)
    screen = bpy.context.screen
    if screen:
        editor = next((area for area in screen.areas if area.type == "TEXT_EDITOR"), None)
        if not editor:
            editor = max((area for area in screen.areas
                          if area.type in {"DOPESHEET_EDITOR", "GRAPH_EDITOR", "NLA_EDITOR"}),
                         key=lambda area: area.width * area.height, default=None)
            if editor:
                editor.type = "TEXT_EDITOR"
        if editor:
            editor.spaces.active.text = text
            editor.spaces.active.show_word_wrap = True
            editor.spaces.active.show_line_numbers = False
        for area in screen.areas:
            if area.type == "VIEW_3D":
                view = area.spaces.active
                view.overlay.show_overlays = True
                view.overlay.show_stats = True
                if groups:
                    view.overlay.show_bones = False
                    view.overlay.show_extras = False
                    view.overlay.show_relationship_lines = False
                    view.overlay.show_cursor = False
                    view.show_gizmo = False

    # Stage beside the output so relative textures and libraries remap correctly.
    with NamedTemporaryFile(prefix=".review-", suffix=".blend", dir=destination.parent,
                            delete=False) as temporary:
        staged = Path(temporary.name)
    try:
        bpy.context.preferences.filepaths.save_version = 0
        result = bpy.ops.wm.save_as_mainfile(filepath=str(staged), relative_remap=True, copy=True)
        if result != {"FINISHED"}:
            raise OSError("Blender could not save the review file.")
        if os.name == "nt":
            staged.rename(destination)
        else:
            os.link(staged, destination)
    finally:
        staged.unlink(missing_ok=True)


if __name__ == "__main__":
    report_path, output_path, preferred = sys.argv[sys.argv.index("--") + 1:]
    write_review(json.loads(Path(report_path).read_text(encoding="utf-8")), Path(output_path), preferred)
