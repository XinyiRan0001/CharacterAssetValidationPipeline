# Character Asset Validation Pipeline

A **PySide6 desktop tool for diagnosing and repairing garment clipping in animated GLB characters**. Compare the original and repaired character on a shared timeline, make an automatic or local correction, then re-import the exported GLB in Blender to check the result.

## Case study: skirt clipping on my portfolio character

![Original and candidate skirt silhouettes on the portfolio character in the pose animation at 0.730 seconds](docs/media/skirt-pose-comparison.png)

*My portfolio character in `pose` at **0.730 s**, shown from the same camera. The candidate on the right shows how the skirt silhouette changes around the raised leg. Some clipping is still visible in this pose.*

- **Problem.** The skirt still clipped near the moving leg after the leg skin and shoes passed the collision scan.
- **Diagnosis and repair.** The first scan missed a separate mesh named `pants`. It still intersected the skirt at 150 of 181 sampled poses in a previous `walking` candidate. I added the inner garment as a collider, then baked pose-dependent skirt offsets into GLB blend shapes while preserving the original leg motion.
- **Verification.** I merged the repairs for `walkingEntry` and `walkingIdle` into one GLB and re-imported it in headless Blender. The skirt had zero detected intersections with the configured leg, shoe, and inner-garment surfaces across **802 sampled poses**. The two clips were checked individually. The result does not measure runtime blends or guarantee visual coverage from every camera angle.

I also tested the workflow with Blender Studio's Rain v2. Its body and top are separate skinned meshes. The exported one-second arm raise had no detected intersections across 25 samples. In a test copy with an intentionally introduced top intersection, the workspace located the contact and a local patch reduced intersecting triangle pairs at the edited sample from 163 to 129. The clip still contains intersections. [Rain v2 by Blender Studio](https://studio.blender.org/characters/rain/v2/)

## Launch on Windows

1. Install Python 3.10+, Node.js with npm, and Blender. The Blender workflows were tested with Blender 4.0.2.
2. Double-click **Setup Windows.cmd** once to create the Python environment and install the preview dependencies.
3. Double-click **Launch Character Pipeline.vbs** to open the app without a terminal. Use **Configure Blender** to locate Blender the first time.

## Import into Unity

1. In your Unity project, open **Window → Package Manager** and install Unity glTFast by name, `com.unity.cloud.gltfast`. In a stripped-down project, enable the built-in **Animation**, **Image Conversion**, and **Unity Web Request Texture** modules so the importer can create animation clips and decode embedded textures. See the [glTFast project setup](https://github.com/Unity-Technologies/com.unity.cloud.gltfast/blob/main/Packages/com.unity.cloud.gltfast/Documentation~/ProjectSetup.md).
2. In **GLB Repair Workspace**, click **Export to Unity**, select the Unity project folder, and save the repaired GLB inside its `Assets` folder.
3. In Unity's Project window, expand the imported GLB to find the prefab, meshes, and animation clips. Inspect the character in the scene and play the repaired clip with its blend shapes. See [Unity glTFast Editor import](https://github.com/Unity-Technologies/com.unity.cloud.gltfast/blob/main/Packages/com.unity.cloud.gltfast/Documentation~/ImportEditor.md).

The portfolio candidate was imported in Unity 6000.3.11f1 with glTFast 6.21.0. The Editor imported 16 skinned meshes, all 26 animation clips, and the skirt blend shape curves for both repaired clips.

## Blender asset validation

Add one or more `.blend` files, select rules, and run **Validate Selected** or **Validate All**. The desktop app remembers the asset list and Blender executable. The selected asset panel shows mesh, vertex, armature, and bone counts. Results can be exported as JSON.

| Rule | Coverage |
| --- | --- |
| Skin weights | Unweighted vertices, weight sums, excessive influences, and tiny residual weights |
| Deformation | Saved-pose deformation against rest using the original 0.20 threshold |
| Geometry | Mesh, vertex, and face availability |
| Skeleton | Armatures, deform bones, and mesh bindings |
| Naming | ASCII letters, digits, and underscores, with no leading digit |

Validation uses the saved active view layer. The report includes scene, frame, asset statistics, and individual findings. Unbound meshes skip the skin and deformation rules. The deformation check also skips evaluated meshes whose vertex count changed. Cycles reported by Blender appear as warnings and mark associated deformation scores for review.

The weight scan and deformation scoring are adapted from the [Blender Skin Deformation Validator](validators/skin_deformation.py), which retains its MIT license.

### Locate findings in Blender

**Click through findings with Asset Review**

1. Click **Export JSON Report** in the desktop app. Install and enable [Character Asset Report Review](blender_addons/asset_report_review.py) in Blender.
2. Open the validated `.blend` file. In the 3D View, press **N**, open **Asset Review**, and choose **Load Validation Report**.
3. Click **Review Issues** to open a list of affected objects and findings. Click a deformation finding to jump to its frame and highlight the flagged vertices in Edit Mode. The viewport keeps its angle and zoom. Naming findings select the object and show a suggested name. Dependency-cycle findings can locate objects identified in the log and copy the recorded dependency chain.

In a Blender 4.0.2 test on the portfolio character, clicking the `head` finding jumped from frame 1 to frame 0 and selected all 39 vertices listed in the report.

**Share a review copy that opens in standard Blender**

Select a validated asset in the desktop app. To choose which finding opens first, select a deformation row in the results table, then click **Export Review .blend**. The copy opens at the review frame with the flagged vertices selected and **Validation Notes** visible. It also includes vertex groups and timeline markers so recipients can revisit the flagged areas in Blender.

New reports include a topology fingerprint for checking vertex selection. If you edited the mesh topology, run validation again to refresh the reported vertex indices.

## Portfolio demo

The [rigging handoff demo](demo/README.md) shows an artist finding an unweighted vertex, identifying the affected mesh, and verifying the repair before handing the asset to animation. The sample assets are generated locally from a small Blender script.

## Blender-to-Blender character publish

The publish command opens a source scene in background Blender, exports one rig and its bound meshes to FBX, then imports the FBX in a separate Blender process with an empty scene. This workflow was verified with Blender 4.0.2.

```powershell
.\.venv\Scripts\python.exe pipeline/publish_character.py --blender 'C:\Program Files\Blender Foundation\Blender 4.0\blender.exe' --source 'C:\path\to\your-character.blend' --output reports/publish/character-v001
```

- With one armature in the active view layer, the default scope is all meshes bound to that rig. Use `--armature "Rig Name"` to choose among multiple rigs and repeat `--mesh "Object Name"` to choose specific meshes. Excluded meshes are listed in the manifest. A requested mesh without the expected binding stops export. Source weight findings are recorded for review.
- The active armature action is baked when present. Use `--action "Action Name"` to select a specific action. The report records whether the receiving rig got animated channels.
- Open `received.blend` to inspect the FBX in the receiving scene, and read `publish.json` for the comparison of mesh names, bone names, bindings and animation presence. A round-trip failure returns a nonzero exit code and retains the package for diagnosis. Choose a new version directory for another run.
- FBX is used for mesh, skeleton and baked action handoff. Inspect materials, driver behavior and posed deformation visually when evaluating delivery quality.

## GLB garment intersection diagnostic

Scan an imported rig action frame by frame for surface intersections between two named garments.

```powershell
& 'C:\Program Files\Blender Foundation\Blender 4.0\blender.exe' -b --factory-startup --python-exit-code 1 --python pipeline/check_garment_intersections.py -- 'C:\path\to\character.glb' reports/diagnostics/garments --inner top --outer topVest --clip walking
```

The JSON report lists intersecting triangle pairs per frame. The Blender copy opens at the frame with the most pairs. Select the `DIAG_Overlap_Peak` vertex group in Edit Mode to locate the marked area on either garment. Use the viewport to confirm which surface is visible through the other. The diagnostic preserves the original GLB and garment weights.

## Garment Weight Editor

Install `blender_addons/garment_weight_editor.py` from **Edit → Preferences → Add-ons → Install** in Blender 4.0, then enable **Garment Weight Editor**. In the 3D View, press **N** and open the **Garment** tab.

1. Choose the inner garment as **Reference**. Both garments must use vertex-group skinning on the same armature.
2. Make the outer garment active, enter Edit Mode, deselect everything and select the vertices to adjust. On a diagnostic copy, the `DIAG_Overlap_Peak` group can serve as a starting selection.
3. Choose a **Blend** amount and click **Blend Reference Weights**. **Max Distance** can limit matching to nearby reference faces. The tool samples the undeformed mesh surface, writes normalized deform weights to the selected vertices, and supports Blender undo.
4. Replay the affected action and check the fit before exporting. Matching weights can help the layers follow each other, while areas with insufficient clearance may also need a mesh adjustment.

## GLB Repair Workspace

After Windows setup, open **GLB Repair Workspace** with the original character GLB. The left view keeps the original. Each repair updates the right-hand candidate while retaining the chosen clip, timeline position and camera. Use **Open Comparison GLB** to start with an existing candidate.

Selecting a mesh from a repair dropdown highlights it in cyan on the right, even when another garment covers it. The preview displays its name. Use **Clear Highlight** to return to the normal materials before judging the repair.

Choose a clip and click **Check Collisions** on either repair tab. The orange timeline groups consecutive samples with intersections. Click a mark to pause both views at its peak sample and show the intersecting garment triangles in orange on the candidate.

On either repair tab, click an orange patch on the candidate to edit that spot, or use **Edit Highlighted Area** to start at a highlighted triangle. In **Clothing Layers**, the patch moves the selected outer garment. Adjust the patch size and movement, then click **Apply & Recheck** to rescan the clip at the same timeline position. The status shows the before and after pair counts when the edit started at the reported peak. **Undo Step** restores the previous candidate. Apply the preview patch before switching tabs or changing the editable mesh.

To edit a garment between two meshes, choose **Inner mesh**, **Garment to edit**, and **Covering layer** on the **Clothing Layers** tab. **Check Collisions** adds both pairs to the same timeline. **Apply & Recheck** tries the proposed patch at full, half, and quarter strength. It accepts the first strength that reduces inner intersections at the selected sample and adds no cover intersections by count at any scanned sample. The committed candidate remains available if every strength is rejected, and the draft can be adjusted or cleared.

1. In **Skirt Repair**, choose the skirt, body and optional collider meshes from the current GLB's dropdowns. Select an animation and use **Auto Repair Skirt → Repair Current Clip** before adding manual shape edits. The worker fits the skirt, bakes the correction into a new GLB, reimports it and checks the selected clip at one-eighth-frame intervals. The workspace only applies the result when all samples are clear. This measures geometric intersections between the identified meshes. Check appearance and hem coverage in the viewer. **Reduce Skirt Spikes (Weights)** and **Soft Leg Follow (Weights)** are separate weight-tuning options.
2. For a remaining problem frame, pause and enable **Pick skirt area**. Click the right-hand skirt, then adjust **Outward**, **Down**, and **Fade time**. Uncheck **Pin hem** when the hem needs to move. Click **Apply & Recheck**, then pick another area if needed. You can also open a previously baked automatic candidate with **Open Comparison GLB** and add a patch to its linear skirt animation.
3. In **Clothing Layers**, select the inner garment and the outer garment to repair, then choose the problem clip and click **Repair Clothing Layers**. It stages a blend only when the total overlap count falls and the peak count and affected frames do not increase. Review the visible result from multiple angles.
4. **Undo Step** returns to the preceding candidate and **Save Candidate GLB** saves the combined result to a new file.

After a manual edit, use **Auto Repair Skirt → Verify Current Candidate** to run the same clearance scan without changing the asset.
For several clips, choose **Auto Repair Skirt → Repair Multiple Clips** and select clips from the file's animation list. The solver moves connected cloth around each contact, using outward, vertical, and sideways adjustments. After GLB reimport it refines samples that still fail, with limits on displacement and edge stretch relative to the original posed skirt. The workspace applies a combined GLB only if the requested clips pass. Review the animated silhouette and leg coverage from the side and back before exporting to Unity.
Use **Isolate skirt** at the same time and camera angle to compare the skirt surface on its own with the full character. The leg-clearance check includes eligible pelvis and upper-thigh faces around the waistband, the lower legs, the configured shoes, and the **Under-skirt layer**. For the portfolio character this last mesh is `pants`. Choose **None** if the asset has no inner garment.
