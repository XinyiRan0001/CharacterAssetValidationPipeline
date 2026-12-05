# Character Asset Validation Pipeline

独立的 PySide6 桌面工具，用于管理角色资产清单、批量调用 Blender 验证并导出 JSON 报告。权重扫描和姿势评分直接沿用 [Blender Skin Deformation Validator](validators/skin_deformation.py) 的分析函数，原工具的 MIT 许可随代码保留。

## 快速开始

需要 Python 3.10+、PySide6 和本机安装的 Blender。当前流程使用 Blender 4.0.2 验证。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

1. 用 **Configure Blender** 指向 Blender 可执行文件。
2. 用 **Add .blend Files** 将自己的角色文件加入清单。选中一项后，用 **Open in Blender** 打开该源文件并查看模型。桌面端会记住资产路径和 Blender 配置。
3. 勾选规则后点击 **Validate Selected** 或 **Validate All**。工具在独立 Blender 后台进程中读取文件。**Selected Asset** 显示源文件路径、网格、顶点数量、绑定骨架和骨骼数量。单个资产打不开时，批次会记录错误并继续。
4. 在 **Validation Results** 选择一行查看顶点索引等详情，使用 **Export JSON Report** 导出整个批次。

## 检查范围

每个文件以保存时的活动视图层为检查范围，源文件只读。变形检查比较静止状态与保存帧的姿势，沿用原工具的 0.20 阈值。

| 规则 | 检查内容 |
| --- | --- |
| Skin Weights | 未赋权顶点、权重和偏差、过多有效骨骼影响和微小残余权重 |
| Deformation | 保存帧的变形问题评分、超过阈值的顶点及各评分模式峰值 |
| Geometry | 网格是否存在、是否有顶点和面，以及对应数量 |
| Skeleton | 骨架、变形骨及网格与骨架的绑定情况 |
| Naming Convention | 网格和骨架对象名可使用 ASCII 字母、数字和下划线，首字符不能是数字 |

报告包含格式版本、运行时间、启用规则、各状态计数、每个资产的场景和帧、资产统计及逐条检查结果。检查状态包括 `PASS`、`WARN`、`FAIL`、`SKIP` 和 `ERROR`。未绑定的网格会跳过权重和变形两项。原算法要求求值后的网格保留顶点数量，数量发生变化时会记录跳过原因。

Blender 后台输出中的依赖循环会自动生成 `Dependency Cycle` 警告。详情记录可识别的对象和形态键驱动器、重复次数及原始依赖链。能够按对象名匹配的变形结果会保留原评分，并标记为需要复核。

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

Install the local preview dependency once with `npm install --prefix app/preview`. Start the desktop app and open **GLB Repair Workspace** with the original character GLB. The left view keeps the original. Each repair updates the right-hand candidate while retaining the chosen clip, timeline position and camera. Use **Open Comparison GLB** to start with an existing candidate.

1. For clipping, select an animation and use **Auto Repair Skirt → Repair and Verify Leg Clipping** before adding manual shape edits. Enter the body and shoe mesh names. The worker fits the skirt, bakes the correction into a new GLB, reimports it and checks the selected clip at one-eighth-frame intervals. The workspace only applies the result when all samples are clear. This measures geometric intersections between the identified meshes. Check appearance and hem coverage in the viewer. **Reduce Skirt Spikes (Weights)** and **Soft Leg Follow (Weights)** are separate weight-tuning options.
2. For a remaining problem frame, pause and enable **Pick skirt area**. Click the right-hand skirt, then adjust **Outward**, **Down**, and **Falloff**. The waist stays fixed. Uncheck **Pin hem** only when the hem needs to move. Click **Apply Local Skirt Edit** to stage the patch, then pick another area if needed. You can also open a previously baked automatic candidate with **Open Comparison GLB** and add a patch to its linear skirt animation.
3. **Repair Clothing Layers** tests weight blends for the named inner and outer garments during the selected animation. It stages a blend only when the total overlap count falls and the peak count and affected frames do not increase. This measures geometric overlap; review the visible result from multiple angles.
4. **Undo Step** returns to the preceding candidate and **Save Candidate GLB** saves the combined result to a new file.

After a manual edit, use **Auto Repair Skirt → Verify Current Candidate** to run the same clearance scan without changing the asset.
Use **Isolate skirt** at the same time and camera angle to compare the skirt surface on its own with the full character. The leg-clearance check includes eligible pelvis and upper-thigh faces around the waistband, the lower legs, the configured shoes, and the **Under skirt** mesh. For the portfolio character this last mesh is `pants`. Leave the field empty if the asset has no inner garment.
