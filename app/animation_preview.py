import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from PySide6.QtCore import QProcess, QSignalBlocker, QUrl
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
    QInputDialog, QLabel, QListWidget, QMenu, QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from pipeline.export_skirt_patch import export_skirt_patch
from pipeline.repair_glb_skirt import read_glb, repair_skirt


PREVIEW_ROOT = Path(__file__).resolve().parent / "preview"
GARMENT_WORKER = PREVIEW_ROOT.parents[1] / "pipeline" / "check_garment_intersections.py"
SKIRT_WORKER = PREVIEW_ROOT.parents[1] / "pipeline" / "skirt_clearance_worker.py"


class AnimationPreview(QDialog):
    def __init__(self, original, candidate=None, parent=None, *, blender_path=""):
        super().__init__(parent)
        dependency = PREVIEW_ROOT / "node_modules/three/build/three.module.js"
        if not dependency.is_file():
            raise RuntimeError(f'Install the preview dependency with npm install --prefix "{PREVIEW_ROOT}".')
        self.original = Path(original).resolve()
        self.candidate = Path(candidate or original).resolve()
        self.blender_path = blender_path
        self.scratch = TemporaryDirectory(prefix="character-glb-repair-")
        self.history = []
        self.revision = 0
        self.running = False
        self.view_ready = False
        self.highlighted_mesh = ""
        self.collision_reports = {}
        self.setWindowTitle("GLB Repair Workspace")
        self.resize(1200, 780)

        layout = QVBoxLayout(self)
        file_actions = QHBoxLayout()
        layout.addLayout(file_actions)
        self.open_button = self.add_button(file_actions, "Open Comparison GLB…", self.open_candidate)
        self.undo_button = self.add_button(file_actions, "Undo Step", self.undo_step)
        self.clear_highlight_button = self.add_button(file_actions, "Clear Highlight", self.clear_highlight)
        file_actions.addStretch()
        self.export_button = self.add_button(file_actions, "Save Candidate GLB…", self.save_candidate)
        self.unity_button = self.add_button(file_actions, "Export to Unity…", self.export_to_unity)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self.skirt = QComboBox()
        self.body = QComboBox()
        self.shoes = QComboBox()
        self.skirt_inner = QComboBox()
        self.inner = QComboBox()
        self.outer = QComboBox()
        self.cover = QComboBox()
        self.mesh_fields = (
            (self.skirt, "dress", "Select a skirt"),
            (self.body, "head", "Select a body"),
            (self.shoes, "shoes", "None"),
            (self.skirt_inner, "pants", "None"),
            (self.inner, "top", "Select an inner layer"),
            (self.outer, "topVest", "Select an outer layer"),
            (self.cover, "", "None"),
        )
        skirt_actions = self.add_repair_tab(
            "Skirt Repair",
            "Choose the skirt, body and any optional collision meshes. Select a clip and click Check Collisions. "
            "Use Auto Repair Skirt for a whole-clip correction, or select an orange area to make a local patch.",
            (("Skirt", self.skirt), ("Body / legs", self.body), ("Shoes (optional)", self.shoes),
             ("Under-skirt layer (optional)", self.skirt_inner)),
        )
        self.skirt_button = QPushButton("Auto Repair Skirt")
        skirt_menu = QMenu(self.skirt_button)
        skirt_menu.addAction("Repair Current Clip", self.repair_clearance)
        skirt_menu.addAction("Repair Multiple Clips…", self.repair_multiple_clips)
        skirt_menu.addAction("Verify Current Candidate", self.verify_clearance)
        skirt_menu.addSeparator()
        skirt_menu.addAction("Reduce Skirt Spikes (Weights)", self.adjust_skirt)
        skirt_menu.addAction("Soft Leg Follow (Weights)", self.adjust_soft_follow)
        self.skirt_button.setMenu(skirt_menu)
        skirt_actions.addWidget(self.skirt_button)
        self.skirt_check = self.add_button(skirt_actions, "Check Collisions", self.verify_clearance)
        self.edit_button = self.add_button(skirt_actions, "Apply && Recheck", lambda: self.apply_local())
        skirt_actions.addStretch()

        clothing_actions = self.add_repair_tab(
            "Clothing Layers",
            "Choose the inner mesh and garment to edit. Add a covering layer to check both sides. "
            "Select a clip, check collisions, then click an orange area to make a local patch.",
            (("Inner mesh", self.inner), ("Garment to edit", self.outer), ("Covering layer (optional)", self.cover)),
        )
        self.garment_button = self.add_button(clothing_actions, "Repair Clothing Layers", self.repair_layers)
        self.clothing_check = self.add_button(clothing_actions, "Check Collisions", self.check_layers)
        self.clothing_edit = self.add_button(
            clothing_actions, "Apply && Recheck", lambda: self.apply_local("clothing")
        )
        clothing_actions.addStretch()
        self.set_mesh_choices()
        for field, _, _ in self.mesh_fields:
            field.currentIndexChanged.connect(lambda _, combo=field: self.highlight_mesh(combo.currentData()))
            field.activated.connect(lambda _, combo=field: self.highlight_mesh(combo.currentData()))
            mode = "clothing" if field in (self.inner, self.outer, self.cover) else "skirt"
            field.currentIndexChanged.connect(lambda _, mode=mode: self.clear_collision_reports(mode))
        self.skirt.currentIndexChanged.connect(self.refresh_skirt_selection)
        self.outer.currentIndexChanged.connect(self.update_preview_mode)
        self.cover.currentIndexChanged.connect(self.update_controls)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.view = QWebEngineView(self)
        self.view.settings().setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True
        )
        self.view.loadFinished.connect(self.page_loaded)
        self.tabs.currentChanged.connect(self.update_preview_mode)
        layout.addWidget(self.view, 1)

        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.read_worker_output)
        self.process.finished.connect(self.finish_layers)
        self.process.errorOccurred.connect(self.worker_error)
        self.reload_preview({}, "Choose the meshes to check on the active repair tab.")

    def add_repair_tab(self, title, instructions, fields):
        page = QWidget()
        layout = QVBoxLayout(page)
        label = QLabel(instructions)
        label.setWordWrap(True)
        layout.addWidget(label)
        row = QHBoxLayout()
        for name, field in fields:
            row.addWidget(QLabel(name))
            row.addWidget(field, 1)
        layout.addLayout(row)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.tabs.addTab(page, title)
        return actions

    def update_preview_mode(self, *_):
        mode = "skirt" if self.tabs.currentIndex() == 0 else "clothing"
        self.view.page().runJavaScript(
            f"window.repairSelection = {json.dumps([mode, self.outer.currentData()])};"
            "window.setRepairMode?.(...window.repairSelection)"
        )

    def highlight_mesh(self, name):
        self.highlighted_mesh = name or ""
        self.view.page().runJavaScript(
            f"window.highlightCandidateMesh?.({json.dumps(self.highlighted_mesh)})"
        )

    def clear_highlight(self):
        self.highlight_mesh("")
        self.view.page().runJavaScript("window.clearContact?.()")

    @staticmethod
    def add_button(layout, name, action):
        button = QPushButton(name)
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    def page_loaded(self, loaded):
        self.view_ready = loaded
        if loaded:
            self.update_preview_mode()
            self.refresh_collision_reports()
        self.update_controls()
        if not loaded:
            self.status.setText("Could not load the comparison page.")

    def update_controls(self):
        for button in (self.skirt_button, self.edit_button, self.garment_button,
                       self.skirt_check, self.clothing_check, self.clothing_edit,
                       self.export_button, self.unity_button):
            button.setEnabled(self.view_ready and not self.running)
        self.undo_button.setEnabled(bool(self.history) and not self.running)
        self.open_button.setEnabled(not self.running)
        self.garment_button.setEnabled(self.view_ready and not self.running and not self.cover.currentData())
        for field, _, _ in self.mesh_fields:
            field.setEnabled(self.view_ready and not self.running)

    def reload_preview(self, state, message):
        self.view_ready = False
        self.status.setText(message)
        self.update_controls()
        target = QUrl.fromLocalFile(str(PREVIEW_ROOT / "comparison.html"))
        target.setQuery(urlencode({
            "original": self.original.as_uri(),
            "candidate": self.candidate.as_uri(),
            "skirt": self.skirt.currentData(),
            "outer": self.outer.currentData(),
            "highlight": self.highlighted_mesh,
            "state": json.dumps(state),
            "mode": "skirt" if self.tabs.currentIndex() == 0 else "clothing",
        }))
        self.view.load(target)

    def set_mesh_choices(self):
        try:
            document, _, _ = read_glb(self.candidate)
            names = sorted({node["name"] for node in document["nodes"]
                            if "mesh" in node and node.get("name")})
        except (OSError, ValueError, KeyError):
            names = []
        for field, suggested, placeholder in self.mesh_fields:
            selected = field.currentData()
            if field.count() == 0 and suggested in names:
                selected = suggested
            with QSignalBlocker(field):
                field.clear()
                field.addItem(placeholder, "")
                for name in names:
                    field.addItem(name, name)
                index = field.findData(selected)
                field.setCurrentIndex(max(index, 0))
        if self.highlighted_mesh not in names:
            self.highlighted_mesh = ""
            self.clear_highlight_button.setEnabled(False)

    def refresh_skirt_selection(self):
        if self.view_ready and not self.running:
            self.with_preview(self.select_skirt_mesh)

    def select_skirt_mesh(self, state, edit):
        if edit:
            with QSignalBlocker(self.skirt):
                self.skirt.setCurrentIndex(max(0, self.skirt.findData(state["skirt"])))
            self.status.setText("Apply or clear the current edit before changing the skirt mesh.")
            return
        self.reload_preview(state, "Selected skirt mesh updated.")

    def with_preview(self, callback):
        script = """JSON.stringify({
            state: window.previewState?.() ?? null,
            edit: window.exportGarmentEdit?.() ?? null
        })"""
        def read(result):
            payload = json.loads(result) if result else {}
            if payload.get("state") is None:
                self.status.setText("Wait for both models to finish loading.")
                return
            callback(payload["state"], payload.get("edit"))
        self.view.page().runJavaScript(script, read)

    def next_file(self):
        self.revision += 1
        return Path(self.scratch.name) / f"candidate-{self.revision}.glb"

    def set_candidate(self, path, state, message):
        self.history.append(self.candidate)
        self.candidate = path
        self.collision_reports.clear()
        self.reload_preview(state, message)

    def undo_step(self):
        if self.history:
            self.with_preview(self.restore_candidate)

    def restore_candidate(self, state, edit):
        self.candidate = self.history.pop()
        self.collision_reports.clear()
        self.set_mesh_choices()
        self.reload_preview(state, "Reverted the last repair step.")

    def open_candidate(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open Comparison GLB", "", "glTF (*.glb)")
        if path:
            self.history.append(self.candidate)
            self.candidate = Path(path).resolve()
            self.collision_reports.clear()
            self.set_mesh_choices()
            self.reload_preview({}, "Opened an external candidate GLB.")

    def adjust_skirt(self):
        strength, accepted = QInputDialog.getInt(
            self, "Repair Skirt Follow", "Reduce opposite-leg pull at the crease (%)",
            85, 5, 95, 5,
        )
        if accepted:
            self.with_preview(lambda state, edit: self.run_skirt(state, edit, strength))

    def adjust_soft_follow(self):
        self.with_preview(lambda state, edit: self.run_skirt(state, edit, 85, soft_follow=True))

    def run_skirt(self, state, edit, strength, *, soft_follow=False):
        if edit:
            self.status.setText("Apply or clear the local skirt edit in Skirt Repair first.")
            return
        destination = self.next_file()
        try:
            changed = repair_skirt(
                self.candidate, destination, mesh_name=self.skirt.currentData(),
                strength=strength / 100, soft_follow=soft_follow
            )
        except (OSError, ValueError, KeyError, IndexError) as error:
            QMessageBox.warning(self, "Repair Skirt Follow", str(error))
            return
        self.set_candidate(destination, state, f"Auto repair updated {changed} vertices. "
                           "Play the clip or use Pick skirt area to adjust the result manually.")

    def apply_local(self, mode="skirt"):
        self.with_preview(lambda state, edit: self.run_local(state, edit, mode))

    def run_local(self, state, edit, mode):
        target = self.outer.currentData() if mode == "clothing" else self.skirt.currentData()
        if not edit or edit["mesh"] != target:
            self.status.setText("Pause, select an area on the right view, then adjust the patch.")
            return
        if mode == "clothing" and (not self.inner.currentData() or self.inner.currentData() == target):
            self.status.setText("Choose different meshes for Inner mesh and Garment to edit.")
            return
        if not self.ensure_blender():
            return
        if mode == "clothing" and self.cover.currentData():
            baseline = self.collision_reports.get(mode, {}).get(edit["clip"], {}).get("scan")
            if not baseline:
                self.status.setText("Check collisions for the three selected meshes before applying a patch.")
                return
            self.verify_layer_patch({**state, "clip": edit["clip"], "time": edit["time"]},
                                    edit, baseline, iter((1.0, 0.5, 0.25)))
            return
        destination = self.next_file()
        try:
            export_skirt_patch(self.candidate, destination, edit, target, garment=mode == "clothing")
        except (OSError, ValueError, KeyError, TypeError) as error:
            QMessageBox.warning(self, "Local Garment Edit", str(error))
            return
        intervals = self.collision_reports.get(mode, {}).get(edit["clip"], {}).get("intervals", [])
        before = next((interval["count"] for interval in intervals
                       if abs(interval["time"] - edit["time"]) < 0.0001), None)
        state = {**state, "clip": edit["clip"], "time": edit["time"]}
        self.set_candidate(destination, state, "Local patch applied. Starting the collision recheck…")
        scan = self.run_layers if mode == "clothing" else self.run_clearance
        scan(state, None, check_only=True)
        if self.running and before is not None:
            self.recheck_edit = (edit["time"], before)

    def repair_layers(self):
        self.with_preview(self.run_layers)

    def check_layers(self):
        self.with_preview(lambda state, edit: self.run_layers(state, edit, check_only=True))

    def repair_clearance(self):
        self.with_preview(self.run_clearance)

    def repair_multiple_clips(self):
        self.with_preview(self.choose_clearance_clips)

    def choose_clearance_clips(self, state, edit):
        dialog = QDialog(self)
        dialog.setWindowTitle("Select Animations to Repair")
        layout = QVBoxLayout(dialog)
        clips_list = QListWidget()
        clips_list.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        clips_list.addItems(state["clips"])
        layout.addWidget(clips_list)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if not dialog.exec():
            return
        clips = [item.text() for item in clips_list.selectedItems()]
        if not clips:
            self.status.setText("Select at least one animation.")
            return
        self.run_clearance(state, edit, clips=clips)

    def verify_clearance(self):
        self.with_preview(lambda state, edit: self.run_clearance(state, edit, check_only=True))

    def run_clearance(self, state, edit, *, check_only=False, clips=None):
        if edit:
            self.status.setText("Apply or clear the local skirt edit first.")
            return
        body, shoes = self.body.currentData(), self.shoes.currentData()
        if not body or not state.get("clip") or not self.skirt.currentData():
            self.status.setText("Choose the skirt mesh, body mesh and at least one animation.")
            return
        if not self.ensure_blender():
            return
        self.layer_state = state
        self.layer_destination = self.next_file()
        self.clearance_report = self.layer_destination.with_suffix(".json")
        self.clearance_check_only = check_only
        self.recheck_edit = None
        selected_clips = clips or [state["clip"]]
        missing = [name for name in selected_clips if name not in state["clips"]]
        if missing:
            self.status.setText(f"Animation unavailable in both views: {', '.join(missing)}.")
            return
        options = [
            "--python", str(SKIRT_WORKER), "--", str(self.candidate),
            str(self.layer_destination), str(self.clearance_report),
            "--body", body, "--shoes", shoes, "--skirt-inner", self.skirt_inner.currentData(),
            "--skirt", self.skirt.currentData(),
        ]
        for clip in selected_clips:
            options.extend(("--clip", clip))
        if check_only:
            options.append("--check-only")
        action = "Checking skirt collisions" if check_only else "Solving and verifying skirt clearance"
        self.start_worker("clearance", options, f"{action} in {', '.join(selected_clips)}…")

    def run_layers(self, state, edit, *, check_only=False):
        if edit:
            self.status.setText("Apply or clear the local edit first.")
            return
        inner, outer = self.inner.currentData(), self.outer.currentData()
        cover = self.cover.currentData()
        if not inner or not outer or inner == outer or cover in (inner, outer) or not state.get("clip"):
            self.status.setText("Choose an animation and a different mesh for each selected layer.")
            return
        if not self.ensure_blender():
            return
        self.start_layer_scan(state, self.candidate, check_only=check_only)

    def start_layer_scan(self, state, source, *, check_only=True, patch_strength=None):
        inner, outer, cover = (field.currentData() for field in (self.inner, self.outer, self.cover))
        self.layer_state = state
        self.recheck_edit = None
        self.layer_destination = self.next_file()
        self.layer_report = self.layer_destination.with_suffix("")
        options = [
            "--python", str(GARMENT_WORKER), "--", str(source), str(self.layer_report),
            "--inner", inner, "--outer", outer, "--clip", state["clip"],
        ]
        if check_only:
            options.append("--report-only")
            if cover:
                options.extend(("--cover", cover))
        else:
            options.extend(("--repair", "--candidate-glb", str(self.layer_destination)))
        task = "layers_validate" if patch_strength is not None else "layers_check" if check_only else "layers"
        pairs = f"{inner} / {outer}" + (f" and {outer} / {cover}" if cover else "")
        if patch_strength is not None:
            message = f"Testing patch at {patch_strength:.0%} strength in {state['clip']} against both layers…"
        elif check_only:
            message = f"Checking collisions for {pairs} in {state['clip']}…"
        else:
            message = f"Testing clothing weight blends for {pairs} in {state['clip']}…"
        self.start_worker(task, options, message)

    def verify_layer_patch(self, state, edit, baseline, strengths):
        strength = next(strengths, None)
        if strength is None:
            self.status.setText("Patch rejected. Each tested strength must reduce inner intersections at the edit "
                                "frame and avoid increasing cover intersections at any sampled frame. "
                                "Adjust or clear the draft.")
            return
        path = self.next_file()
        scaled = {**edit, "deltas": [value * strength for value in edit["deltas"]]}
        try:
            export_skirt_patch(self.candidate, path, scaled, edit["mesh"], garment=True)
        except (OSError, ValueError, KeyError, TypeError) as error:
            QMessageBox.warning(self, "Local Garment Edit", str(error))
            return
        self.layer_patch = (path, state, edit, baseline, strengths, strength)
        self.start_layer_scan(state, path, patch_strength=strength)

    def finish_layer_patch(self, report):
        path, state, edit, baseline, strengths, strength = self.layer_patch
        before = {row["frame"]: row for row in baseline["frames"]}
        after = {row["frame"]: row for row in report["frames"]}
        if not before or before.keys() != after.keys():
            self.status.setText("Could not verify the patch on the original sample schedule.")
            return
        frame = min(before, key=lambda value: abs(value / baseline["fps"] - edit["time"]))
        inner_before = before[frame]["intersecting_triangle_pairs"]
        inner_after = after[frame]["intersecting_triangle_pairs"]
        if (inner_after >= inner_before or
                any(after[key]["cover_pairs"] > row["cover_pairs"] for key, row in before.items())):
            self.verify_layer_patch(state, edit, baseline, strengths)
            return
        self.highlighted_mesh = ""
        self.set_candidate(path, state, "Verified local garment edit.")
        self.show_collision_report("clothing", report["clip"], report["intervals"], scan=report)
        inner, garment, cover = (field.currentData() for field in (self.inner, self.outer, self.cover))
        self.status.setText(
            f"Patch applied at {strength:.0%}. Recheck at {frame / baseline['fps']:.3f} s. {inner} / {garment} "
            f"{inner_before} → {inner_after} pairs; {garment} / {cover} "
            f"{before[frame]['cover_pairs']} → {after[frame]['cover_pairs']} pairs."
        )

    def ensure_blender(self):
        if self.blender_path and Path(self.blender_path).is_file():
            return True
        selected, _ = QFileDialog.getOpenFileName(
            self, "Select Blender Executable", "", "Blender (blender.exe blender);;All Files (*)"
        )
        if not selected:
            return False
        self.blender_path = selected
        if self.parent():
            self.parent().config.set_blender_path(selected)
        return True

    def start_worker(self, task, options, message):
        self.worker_task = task
        self.worker_output = bytearray()
        self.running = True
        self.status.setText(message)
        self.update_controls()
        self.process.start(self.blender_path, [
            "--background", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
            *options,
        ])

    def read_worker_output(self):
        new_output = bytes(self.process.readAllStandardOutput())
        self.worker_output.extend(new_output)
        if self.worker_task == "clearance":
            progress = [line for line in self.worker_output.splitlines()
                        if line.startswith(b"SKIRT_PROGRESS ")]
            if progress:
                self.status.setText(progress[-1].decode("utf-8", "replace").removeprefix("SKIRT_PROGRESS "))

    def worker_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.running = False
            self.update_controls()
            self.status.setText(f"Could not start Blender. {self.process.errorString()}")

    def finish_layers(self, exit_code, exit_status):
        self.read_worker_output()
        self.running = False
        self.update_controls()
        if exit_code or exit_status != QProcess.ExitStatus.NormalExit:
            output = self.worker_output.decode("utf-8", "replace").splitlines()
            checking = self.worker_task in ("layers_check", "layers_validate") or (
                self.worker_task == "clearance" and self.clearance_check_only
            )
            title = "Collision Check Failed" if checking else "Automatic Repair Failed"
            traceback_start = next((i for i, line in enumerate(output)
                                    if line.startswith("Traceback (most recent call last)")), None)
            details = output[traceback_start:traceback_start + 14] if traceback_start is not None else output[-14:]
            QMessageBox.warning(self, title, "\n".join(details))
            self.status.setText(f"{title}.")
            return
        if self.worker_task == "clearance":
            self.finish_clearance()
            return
        try:
            report = json.loads((self.layer_report / "intersections.json").read_text(encoding="utf-8"))
            if self.worker_task == "layers_validate":
                self.finish_layer_patch(report)
                return
            if self.worker_task == "layers_check":
                self.show_collision_report("clothing", report["clip"], report["intervals"], scan=report)
                self.show_recheck((row["frame"] / report["fps"], row["intersecting_triangle_pairs"])
                                  for row in report["frames"])
                return
            repair = report["repair"]
        except (OSError, ValueError, KeyError):
            self.status.setText("Could not read the clothing repair report.")
            return
        if not repair["applied"]:
            self.status.setText(repair.get("reason", "No tested weight blend improved this animation."))
            return
        before, after = (repair[key]["total_pairs"] for key in ("before", "after"))
        self.set_candidate(self.layer_destination, self.layer_state,
                           f"Clothing weights applied. Intersection pairs {before} → {after}.")

    def show_collision_report(self, mode, clip, intervals, *, scan=None):
        self.collision_reports.setdefault(mode, {})[clip] = {"intervals": intervals, "scan": scan}
        self.refresh_collision_reports()
        count = len(intervals)
        noun = "interval" if count == 1 else "intervals"
        self.status.setText(f"Scan complete for {clip}. {count} collision {noun}. Select an orange track marker."
                            if count else f"Scan complete for {clip}. No intersections at the sampled poses.")

    def show_recheck(self, samples):
        if self.recheck_edit:
            time, before = self.recheck_edit
            after = next((count for seconds, count in samples if abs(seconds - time) < 0.0001), 0)
            self.status.setText(f"{self.status.text()} At {time:.3f} s: {before} → {after} "
                                "intersecting triangle pairs.")

    def clear_collision_reports(self, mode):
        if self.collision_reports.pop(mode, None) is not None:
            self.refresh_collision_reports()

    def refresh_collision_reports(self):
        preview = {mode: {clip: {"intervals": report["intervals"]} for clip, report in clips.items()}
                   for mode, clips in self.collision_reports.items()}
        self.view.page().runJavaScript(
            f"window.collisionReports = {json.dumps(preview)};"
            "window.setCollisionReports?.(window.collisionReports)"
        )

    def finish_clearance(self):
        try:
            report = json.loads(self.clearance_report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.status.setText("Could not read the leg clearance report.")
            return
        if "clips" in report:
            clips = report["clips"]
            failures = [name for name, result in clips.items() if not result["passed"]]
            if failures:
                self.status.setText(f"No shape-preserving repair found for {', '.join(failures)}. "
                                    "The candidate is unchanged.")
                return
            summary = ", ".join(f"{name} ({result['samples']} samples)" for name, result in clips.items())
            message = f"Verified zero intersections: {summary}."
            if report["applied"]:
                self.set_candidate(self.layer_destination, self.layer_state, message)
            else:
                self.status.setText(message)
            return
        clip, samples = self.layer_state["clip"], report["samples"]
        if self.clearance_check_only:
            self.show_collision_report("skirt", clip, report["intervals"])
            self.show_recheck((frame / report["fps"], count) for frame, count in report["remaining"])
            return
        if not report["passed"]:
            remaining = len(report["remaining"])
            frame = report["remaining"][0][0]
            self.status.setText(f"{clip}: no automatic repair passed the intersection and shape "
                                f"checks. First remaining intersection at Blender frame {frame:g}. "
                                "Candidate unchanged.")
        elif report["applied"]:
            self.set_candidate(self.layer_destination, self.layer_state,
                               f"{clip}: verified zero intersections with the selected skirt colliders "
                               f"at {samples} samples.")
        else:
            self.status.setText(f"{clip}: the candidate cleared {samples} samples against the selected skirt colliders.")

    def save_candidate(self):
        self.with_preview(self.write_candidate)

    def export_to_unity(self):
        self.with_preview(self.write_unity_asset)

    def write_unity_asset(self, state, edit):
        if edit and self.tabs.currentIndex() == 1:
            self.status.setText("Apply and recheck the clothing patch, or clear it before exporting.")
            return
        folder = QFileDialog.getExistingDirectory(self, "Select Unity Project Folder")
        if not folder:
            return
        project = Path(folder)
        assets = project / "Assets"
        if not assets.is_dir() or not (project / "ProjectSettings/ProjectVersion.txt").is_file():
            QMessageBox.warning(self, "Export to Unity", "Select the Unity project folder that contains Assets.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save GLB in Unity Assets",
            str(assets / (self.original.stem + "-repaired.glb")), "glTF (*.glb)",
        )
        if not path:
            return
        destination = Path(path).with_suffix(".glb").resolve()
        if not destination.is_relative_to(assets.resolve()):
            QMessageBox.warning(self, "Export to Unity", "Save the GLB inside this project's Assets folder.")
            return
        if self.write_glb(destination, edit, "Export to Unity", state.get("skirt", "")):
            self.status.setText(f"Saved {destination.name} in Unity Assets. Use Unity glTFast to import it.")

    def write_candidate(self, state, edit):
        if edit and self.tabs.currentIndex() == 1:
            self.status.setText("Apply and recheck the clothing patch, or clear it before saving.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Candidate GLB",
            str(self.original.with_name(self.original.stem + "-repaired.glb")), "glTF (*.glb)",
        )
        if not path:
            return
        destination = Path(path)
        if self.write_glb(destination, edit, "Save Candidate GLB", state.get("skirt", "")):
            self.status.setText(f"Saved {destination}")

    def write_glb(self, destination, edit, title, skirt_name=""):
        try:
            if edit:
                export_skirt_patch(self.candidate, destination, edit, skirt_name)
            else:
                with self.candidate.open("rb") as source, destination.open("xb") as output:
                    shutil.copyfileobj(source, output)
        except (OSError, ValueError, KeyError, TypeError) as error:
            QMessageBox.warning(self, title, str(error))
            return False
        return True

    def reject(self):
        if not self.running:
            super().reject()

    def closeEvent(self, event):
        if self.running:
            event.ignore()
        else:
            super().closeEvent(event)
