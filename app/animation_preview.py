import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from PySide6.QtCore import QProcess, QUrl
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QMenu, QMessageBox, QPushButton, QVBoxLayout,
)

from pipeline.export_skirt_patch import export_skirt_patch
from pipeline.repair_glb_skirt import repair_skirt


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
        self.setWindowTitle("GLB Repair Workspace")
        self.resize(1200, 780)

        layout = QVBoxLayout(self)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.skirt_button = QPushButton("1  Auto Repair Skirt")
        skirt_menu = QMenu(self.skirt_button)
        skirt_menu.addAction("Repair and Verify Leg Clipping", self.repair_clearance)
        skirt_menu.addAction("Verify Current Candidate", self.verify_clearance)
        skirt_menu.addSeparator()
        skirt_menu.addAction("Reduce Skirt Spikes (Weights)", self.adjust_skirt)
        skirt_menu.addAction("Soft Leg Follow (Weights)", self.adjust_soft_follow)
        self.skirt_button.setMenu(skirt_menu)
        actions.addWidget(self.skirt_button)
        self.edit_button = self.add_button(actions, "2  Apply Local Skirt Edit", self.apply_local)
        self.garment_button = self.add_button(actions, "3  Repair Clothing Layers", self.repair_layers)
        self.skirt_button.setToolTip("Solve and verify leg clearance in the selected clip, or tune weights.")
        self.edit_button.setToolTip("Stage the patch selected with Pick skirt area in the right view.")
        self.garment_button.setToolTip("Test inner-to-outer weight blends in the current animation.")
        actions.addStretch()
        self.undo_button = self.add_button(actions, "Undo Step", self.undo_step)
        self.open_button = self.add_button(actions, "Open Comparison GLB…", self.open_candidate)
        self.export_button = self.add_button(actions, "Save Candidate GLB…", self.save_candidate)
        fields = QHBoxLayout()
        self.inner = QLineEdit("top")
        self.outer = QLineEdit("topVest")
        self.body = QLineEdit("head")
        self.shoes = QLineEdit("shoes")
        self.skirt_inner = QLineEdit("pants")
        for label, field in (("Inner clothing", self.inner), ("Outer clothing", self.outer),
                             ("Body mesh", self.body), ("Shoes", self.shoes),
                             ("Under skirt", self.skirt_inner)):
            field.setMaximumWidth(120)
            fields.addWidget(QLabel(label))
            fields.addWidget(field)
        fields.addStretch()
        layout.addLayout(fields)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.view = QWebEngineView(self)
        self.view.settings().setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True
        )
        self.view.loadFinished.connect(self.page_loaded)
        layout.addWidget(self.view, 1)

        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.read_worker_output)
        self.process.finished.connect(self.finish_layers)
        self.process.errorOccurred.connect(self.worker_error)
        self.reload_preview({}, "Choose an animation. The left view always shows the original GLB.")

    @staticmethod
    def add_button(layout, name, action):
        button = QPushButton(name)
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    def page_loaded(self, loaded):
        self.view_ready = loaded
        self.update_controls()
        if not loaded:
            self.status.setText("Could not load the comparison page.")

    def update_controls(self):
        for button in (self.skirt_button, self.edit_button, self.garment_button, self.export_button):
            button.setEnabled(self.view_ready and not self.running)
        self.undo_button.setEnabled(bool(self.history) and not self.running)
        self.open_button.setEnabled(not self.running)

    def reload_preview(self, state, message):
        self.view_ready = False
        self.status.setText(message)
        self.update_controls()
        target = QUrl.fromLocalFile(str(PREVIEW_ROOT / "comparison.html"))
        target.setQuery(urlencode({
            "original": self.original.as_uri(),
            "candidate": self.candidate.as_uri(),
            "state": json.dumps(state),
        }))
        self.view.load(target)

    def with_preview(self, callback):
        script = """JSON.stringify({
            state: window.previewState?.() ?? null,
            edit: window.exportSkirtEdit?.() ?? null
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
        self.reload_preview(state, message)

    def undo_step(self):
        if self.history:
            self.with_preview(self.restore_candidate)

    def restore_candidate(self, state, edit):
        self.candidate = self.history.pop()
        self.reload_preview(state, "Reverted the last repair step.")

    def open_candidate(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open Comparison GLB", "", "glTF (*.glb)")
        if path:
            self.set_candidate(Path(path).resolve(), {}, "Opened an external candidate GLB.")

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
            self.status.setText("Apply or clear the local skirt edit first.")
            return
        destination = self.next_file()
        try:
            changed = repair_skirt(
                self.candidate, destination, strength=strength / 100, soft_follow=soft_follow
            )
        except (OSError, ValueError, KeyError, IndexError) as error:
            QMessageBox.warning(self, "Repair Skirt Follow", str(error))
            return
        self.set_candidate(destination, state, f"Auto repair updated {changed} vertices. "
                           "Play the clip or use Pick skirt area to adjust the result manually.")

    def apply_local(self):
        self.with_preview(self.run_local)

    def run_local(self, state, edit):
        if not edit:
            self.status.setText("Pause and use Pick skirt area on the right view, then adjust the patch.")
            return
        destination = self.next_file()
        try:
            export_skirt_patch(self.candidate, destination, edit)
        except (OSError, ValueError, KeyError, TypeError) as error:
            QMessageBox.warning(self, "Local Skirt Edit", str(error))
            return
        self.set_candidate(destination, state, "Local skirt correction applied. Re-run Verify Current Candidate "
                           "to check clearance after this edit.")

    def repair_layers(self):
        self.with_preview(self.run_layers)

    def repair_clearance(self):
        self.with_preview(self.run_clearance)

    def verify_clearance(self):
        self.with_preview(lambda state, edit: self.run_clearance(state, edit, check_only=True))

    def run_clearance(self, state, edit, *, check_only=False):
        if edit:
            self.status.setText("Apply or clear the local skirt edit first.")
            return
        body, shoes = self.body.text().strip(), self.shoes.text().strip()
        if not body or not state.get("clip"):
            self.status.setText("Enter the body mesh name and select an animation.")
            return
        if not self.ensure_blender():
            return
        self.layer_state = state
        self.layer_destination = self.next_file()
        self.clearance_report = self.layer_destination.with_suffix(".json")
        options = [
            "--python", str(SKIRT_WORKER), "--", str(self.candidate),
            str(self.layer_destination), str(self.clearance_report), "--clip", state["clip"],
            "--body", body, "--shoes", shoes, "--skirt-inner", self.skirt_inner.text().strip(),
        ]
        if check_only:
            options.append("--check-only")
        self.start_worker("clearance", options, f"Checking leg clearance in {state['clip']}…")

    def run_layers(self, state, edit):
        if edit:
            self.status.setText("Apply or clear the local skirt edit first.")
            return
        inner, outer = self.inner.text().strip(), self.outer.text().strip()
        if not inner or not outer or inner == outer or not state.get("clip"):
            self.status.setText("Enter two different clothing mesh names and choose an animation.")
            return
        if not self.ensure_blender():
            return
        self.layer_state = state
        self.layer_destination = self.next_file()
        self.layer_report = self.layer_destination.with_suffix("")
        self.start_worker("layers", [
            "--python", str(GARMENT_WORKER), "--", str(self.candidate), str(self.layer_report),
            "--inner", inner, "--outer", outer, "--clip", state["clip"], "--repair",
            "--candidate-glb", str(self.layer_destination),
        ], f"Checking {inner} against {outer} in {state['clip']}…")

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
        self.worker_output.extend(bytes(self.process.readAllStandardOutput()))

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
            QMessageBox.warning(self, "Automatic Repair Failed", "\n".join(output[-14:]))
            self.status.setText("Automatic repair failed. The candidate is unchanged.")
            return
        if self.worker_task == "clearance":
            self.finish_clearance()
            return
        try:
            repair = json.loads((self.layer_report / "intersections.json").read_text(encoding="utf-8"))["repair"]
        except (OSError, ValueError, KeyError):
            self.status.setText("Could not read the clothing repair report.")
            return
        if not repair["applied"]:
            self.status.setText(repair.get("reason", "No tested weight blend improved this animation."))
            return
        before, after = (repair[key]["total_pairs"] for key in ("before", "after"))
        self.set_candidate(self.layer_destination, self.layer_state,
                           f"Clothing weights applied. Intersection pairs {before} → {after}.")

    def finish_clearance(self):
        try:
            report = json.loads(self.clearance_report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.status.setText("Could not read the leg clearance report.")
            return
        clip, samples = self.layer_state["clip"], report["samples"]
        if not report["passed"]:
            remaining = len(report["remaining"])
            frame = report["remaining"][0][0]
            self.status.setText(
                f"{clip}: {remaining} of {samples} samples still intersect (first at Blender frame "
                f"{frame:g}). No automatic candidate was applied."
            )
        elif report["applied"]:
            self.set_candidate(self.layer_destination, self.layer_state,
                               f"{clip}: verified zero intersections with the selected skirt colliders "
                               f"at {samples} samples.")
        else:
            self.status.setText(f"{clip}: the candidate cleared {samples} samples against the selected skirt colliders.")

    def save_candidate(self):
        self.with_preview(self.write_candidate)

    def write_candidate(self, state, edit):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Candidate GLB",
            str(self.original.with_name(self.original.stem + "-repaired.glb")), "glTF (*.glb)",
        )
        if not path:
            return
        destination = Path(path)
        try:
            if edit:
                export_skirt_patch(self.candidate, destination, edit)
            else:
                with self.candidate.open("rb") as source, destination.open("xb") as output:
                    shutil.copyfileobj(source, output)
        except (OSError, ValueError, KeyError, TypeError) as error:
            QMessageBox.warning(self, "Save Candidate GLB", str(error))
        else:
            self.status.setText(f"Saved {destination}")

    def reject(self):
        if not self.running:
            super().reject()

    def closeEvent(self, event):
        if self.running:
            event.ignore()
        else:
            super().closeEvent(event)
