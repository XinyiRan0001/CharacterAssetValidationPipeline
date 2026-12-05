# Rigging Handoff Demo

A rigging artist needs to locate validation failures before passing a character asset to animation. This demo uses a minimal sleeve mesh and a one-bone rig to make the failure and repair easy to reproduce.

## Generate the sample assets

From the repository root, substitute your Blender executable path as needed.

```powershell
& 'C:\Program Files\Blender Foundation\Blender 4.0\blender.exe' --background --factory-startup --python-exit-code 1 --python demo/generate_assets.py -- reports/demo
```

## Run the handoff check

1. Import `reports/demo/before.blend` and `reports/demo/after.blend` into the desktop app. Enable **Skin Weights** and select **Validate All**.
2. In `before.blend`, select the failed row for `Demo_Sleeve`. **Finding Details** identifies vertex index `2` as unweighted.
3. Open `before.blend` in Blender to demonstrate the repair. Assign vertex `2` to the rig's deform-bone vertex group at weight `1.0` and save a copy. The generated `after.blend` already contains this repair.
4. Validate the repaired asset. The skin weight check returns **PASS**. Export the batch report so the next person can see the asset paths, check outcomes, and vertex evidence.

## Driver diagnostics

The desktop tool also surfaces dependency-cycle messages from Blender as **Dependency Cycle** warnings. When a trace identifies an object shown in the deformation results, the tool flags that score for review. This is a separate place in the workflow to inspect a driver or rig evaluation issue. The sleeve sample is focused on the weight repair.

Verified with Blender 4.0.2 and PySide6. The synthetic sample produced **FAIL** for vertex `2` before the repair and **PASS** afterward. A separate local character validation surfaced six distinct dependency cycles and flagged the affected head mesh for review. The local character file is kept outside the demo.
