"""Generate a minimal, redistributable before/after rig for the portfolio demo."""

import sys
from pathlib import Path

import bpy


def main():
    output = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    output.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.object.armature_add()
    rig = bpy.context.object
    rig.name = "Demo_Rig"
    bone_name = rig.data.bones[0].name

    mesh = bpy.data.meshes.new("Demo_Sleeve_Mesh")
    mesh.from_pydata([(-0.3, 0, 0), (0.3, 0, 0), (0.3, 0, 1), (-0.3, 0, 1)],
                     [], [(0, 1, 2, 3)])
    sleeve = bpy.data.objects.new("Demo_Sleeve", mesh)
    bpy.context.collection.objects.link(sleeve)
    sleeve.modifiers.new("Skin", "ARMATURE").object = rig
    group = sleeve.vertex_groups.new(name=bone_name)
    group.add([0, 1, 3], 1.0, "REPLACE")
    bpy.ops.wm.save_as_mainfile(filepath=str(output / "before.blend"))

    group.add([2], 1.0, "REPLACE")
    bpy.ops.wm.save_as_mainfile(filepath=str(output / "after.blend"))


if __name__ == "__main__":
    main()
