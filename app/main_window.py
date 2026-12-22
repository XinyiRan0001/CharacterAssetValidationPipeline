import json
from collections import deque
from pathlib import Path

from PySide6.QtCore import QProcess, QTemporaryDir, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QListWidget, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from adapters.blender_adapter import BlenderAdapter
from app.animation_preview import AnimationPreview
from core.config import AppConfig
from core.report import build_report, save_report
from core.rules import RULES

RESULT_LABELS = {**RULES, "dependency_cycle": "Dependency Cycle"}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Character Asset Validation Pipeline")
        self.resize(1200, 800)
        self.config = AppConfig()
        self.blender_adapter = BlenderAdapter(self)
        self.pending = deque()
        self.results = []
        self.asset_results = {}
        self.findings = []
        self.busy = False
        self.report = None
        self.review_process = QProcess(self)
        self.review_process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.review_process.readyReadStandardOutput.connect(self.read_review_output)
        self.review_process.finished.connect(self.finish_review_export)
        self.review_process.errorOccurred.connect(self.review_process_error)
        self.setup_ui()
        self.asset_list.addItems(self.config.get_assets())
        self.blender_adapter.log_received.connect(self.log.appendPlainText)
        self.blender_adapter.inspection_completed.connect(self.on_completed)
        self.blender_adapter.inspection_failed.connect(self.on_failed)
        self.update_controls()

    def setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        toolbar = QHBoxLayout()
        layout.addLayout(toolbar)
        self.import_button = QPushButton("Add .blend Files")
        self.remove_button = QPushButton("Remove Selected")
        self.selected_button = QPushButton("Validate Selected")
        self.run_button = QPushButton("Validate All")
        self.open_button = QPushButton("Open in Blender")
        self.export_button = QPushButton("Export JSON Report")
        self.review_button = QPushButton("Export Review .blend")
        self.preview_button = QPushButton("GLB Repair Workspace")
        self.settings_button = QPushButton("Configure Blender")
        self.preview_button.clicked.connect(self.open_repair_workspace)
        for button, callback in (
            (self.import_button, self.import_assets),
            (self.remove_button, self.remove_assets),
            (self.selected_button, self.run_selected),
            (self.run_button, self.run_validation),
            (self.open_button, self.open_asset),
            (self.export_button, self.export_report),
            (self.review_button, self.export_review),
        ):
            toolbar.addWidget(button)
            button.clicked.connect(callback)
        toolbar.addStretch()
        toolbar.addWidget(self.preview_button)
        toolbar.addWidget(self.settings_button)
        self.settings_button.clicked.connect(self.configure_blender)

        splitter = QSplitter()
        layout.addWidget(splitter, 1)
        left = QWidget()
        assets = QVBoxLayout(left)
        assets.addWidget(QLabel("Character Assets"))
        self.asset_list = QListWidget()
        self.asset_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.asset_list.itemSelectionChanged.connect(self.update_controls)
        self.asset_list.currentItemChanged.connect(self.show_asset_details)
        assets.addWidget(self.asset_list)
        assets.addWidget(QLabel("Selected Asset"))
        self.asset_details = QPlainTextEdit(readOnly=True)
        assets.addWidget(self.asset_details)
        self.rule_group = QGroupBox("Validation Rules")
        rule_layout = QFormLayout(self.rule_group)
        self.checkboxes = {}
        for rule, label in RULES.items():
            checkbox = QCheckBox(label)
            checkbox.setChecked(True)
            checkbox.toggled.connect(self.update_controls)
            rule_layout.addRow(checkbox)
            self.checkboxes[rule] = checkbox
        assets.addWidget(self.rule_group)
        splitter.addWidget(left)

        right = QWidget()
        output = QVBoxLayout(right)
        output.addWidget(QLabel("Validation Results"))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Asset", "Object", "Rule", "Status", "Description"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.currentCellChanged.connect(self.show_details)
        output.addWidget(self.table, 4)
        output.addWidget(QLabel("Finding Details"))
        self.details = QPlainTextEdit(readOnly=True)
        output.addWidget(self.details, 1)
        output.addWidget(QLabel("Blender Log"))
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(2000)
        output.addWidget(self.log, 1)
        splitter.addWidget(right)
        splitter.setSizes([320, 880])
        self.statusBar().showMessage("Ready")
        self.show_asset_details()

    def show_asset_details(self, *_):
        item = self.asset_list.currentItem()
        if item is None:
            self.asset_details.setPlainText("Add a .blend file to the asset list.")
            return
        path = item.text()
        result = self.asset_results.get(path)
        lines = [path]
        if result is None:
            lines.extend(["", "Run validation to read this file's scene and object inventory."])
        elif "inventory" not in result:
            lines.extend(["", result["findings"][0]["description"]])
        else:
            inventory = result["inventory"]
            lines.extend([
                "", f"{result['scene']} / {result['view_layer']} | Frame {result['frame']}",
                f"{inventory['meshes']} meshes | {inventory['armatures']} armatures",
                f"{inventory['vertices']:,} vertices | {inventory['faces']:,} faces",
            ])
            for mesh in result["mesh_objects"]:
                rig = mesh["armature"] or "unbound"
                lines.append(f"{mesh['name']} | {mesh['vertices']:,} vertices | {rig}")
            for rig in result["armature_objects"]:
                lines.append(f"{rig['name']} | {rig['bones']} bones")
        self.asset_details.setPlainText("\n".join(lines))

    def asset_paths(self):
        return [self.asset_list.item(row).text() for row in range(self.asset_list.count())]

    def selected_rules(self):
        return [rule for rule, checkbox in self.checkboxes.items() if checkbox.isChecked()]

    def configure_blender(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Blender Executable", self.config.get_blender_path(),
            "Blender (blender.exe blender);;All Files (*)",
        )
        if path:
            self.config.set_blender_path(path)
            self.log.appendPlainText(f"Blender executable: {path}")

    def import_assets(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Import Character Assets", "", "Blender Assets (*.blend)",
        )
        existing = set(self.asset_paths())
        for path in paths:
            canonical = str(Path(path).resolve())
            if canonical not in existing:
                self.asset_list.addItem(canonical)
                existing.add(canonical)
        self.config.set_assets(self.asset_paths())
        self.update_controls()

    def remove_assets(self):
        for item in self.asset_list.selectedItems():
            self.asset_list.takeItem(self.asset_list.row(item))
        self.config.set_assets(self.asset_paths())
        self.update_controls()

    def update_controls(self):
        for control in (self.import_button, self.settings_button, self.asset_list, self.rule_group):
            control.setEnabled(not self.busy)
        selection = self.asset_list.selectedItems()
        self.remove_button.setEnabled(not self.busy and bool(selection))
        self.selected_button.setEnabled(not self.busy and bool(selection) and bool(self.selected_rules()))
        self.open_button.setEnabled(not self.busy and len(selection) == 1)
        self.preview_button.setEnabled(not self.busy)
        self.run_button.setEnabled(
            not self.busy and self.asset_list.count() > 0 and bool(self.selected_rules())
        )
        self.export_button.setEnabled(not self.busy and self.report is not None)
        result = self.asset_results.get(selection[0].text(), {}) if len(selection) == 1 else {}
        self.review_button.setEnabled(not self.busy and "inventory" in result)

    def open_asset(self):
        selection = self.asset_list.selectedItems()
        if len(selection) != 1:
            return
        if not self.config.is_blender_configured():
            self.configure_blender()
        if not self.config.is_blender_configured():
            return
        path = Path(selection[0].text())
        if not path.is_file():
            QMessageBox.warning(self, "Cannot Open Asset", f"File not found:\n{path}")
            return
        started, _ = QProcess.startDetached(
            self.config.get_blender_path(), ["--disable-autoexec", str(path)]
        )
        if not started:
            QMessageBox.warning(self, "Cannot Open Asset", "Blender failed to start.")

    def run_selected(self):
        self.start_batch([item.text() for item in self.asset_list.selectedItems()])

    def open_repair_workspace(self):
        source, _ = QFileDialog.getOpenFileName(self, "Select Character GLB", "", "glTF (*.glb)")
        if not source:
            return
        try:
            preview = AnimationPreview(source, parent=self, blender_path=self.config.get_blender_path())
        except RuntimeError as error:
            QMessageBox.warning(self, "GLB Repair Workspace", str(error))
            return
        preview.exec()
        preview.deleteLater()

    def run_validation(self):
        self.start_batch(self.asset_paths())

    def start_batch(self, paths):
        if not paths or not self.selected_rules():
            return
        if not self.config.is_blender_configured():
            self.configure_blender()
        if not self.config.is_blender_configured():
            return
        self.pending = deque(paths)
        self.rules = self.selected_rules()
        self.results.clear()
        self.findings.clear()
        self.table.setRowCount(0)
        self.details.clear()
        self.log.clear()
        self.report = None
        self.busy = True
        self.update_controls()
        self.run_next()

    def run_next(self):
        if not self.pending:
            self.report = build_report(self.rules, list(self.results))
            summary = self.report["summary"]
            counts = ", ".join(f"{status} {count}" for status, count
                               in sorted(summary["findings_by_status"].items()))
            summary_text = counts or "No findings reported"
            self.statusBar().showMessage(f"Validation complete · {len(self.results)} asset(s) · {summary_text}")
            self.busy = False
            self.update_controls()
            return
        self.current_asset = self.pending.popleft()
        current = len(self.results) + 1
        total = current + len(self.pending)
        self.statusBar().showMessage(
            f"Validating {current}/{total} | {Path(self.current_asset).name}"
        )
        self.blender_adapter.inspect_asset(
            self.config.get_blender_path(), self.current_asset, self.rules
        )

    def on_completed(self, result):
        result["asset"] = self.current_asset
        self.results.append(result)
        self.asset_results[self.current_asset] = result
        self.show_asset_details()
        for finding in result["findings"]:
            row = self.table.rowCount()
            self.findings.append(finding)
            self.table.insertRow(row)
            values = (
                Path(self.current_asset).name, finding["subject"],
                RESULT_LABELS.get(finding["rule"], "Blender"),
                finding["status"], finding["description"],
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(self.current_asset if column == 0 else value)
                self.table.setItem(row, column, cell)
        QTimer.singleShot(0, self.run_next)

    def on_failed(self, message):
        self.log.appendPlainText(f"[ERROR] {self.current_asset} | {message}")
        self.on_completed({"findings": [{
            "rule": None, "subject": "", "status": "ERROR",
            "description": message, "details": {},
        }]})

    def show_details(self, row, *_):
        details = self.findings[row]["details"] if 0 <= row < len(self.findings) else {}
        self.details.setPlainText(json.dumps(details, ensure_ascii=False, indent=2) if details else "")

    def export_report(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Batch Report", "character-validation.json", "JSON (*.json)"
        )
        if path:
            try:
                save_report(path, self.report)
            except OSError as error:
                QMessageBox.warning(self, "Report Export Failed", str(error))
            else:
                self.statusBar().showMessage(f"Report saved to {path}")

    def export_review(self):
        selection = self.asset_list.selectedItems()
        if self.busy or len(selection) != 1:
            return
        source = Path(selection[0].text()).resolve()
        result = self.asset_results.get(selection[0].text(), {})
        if "inventory" not in result or not self.config.is_blender_configured():
            return
        name, _ = QFileDialog.getSaveFileName(
            self, "Export Review Copy", str(source.with_name(f"{source.stem}_review.blend")),
            "Blender (*.blend)")
        if not name:
            return
        destination = Path(name).with_suffix(".blend").resolve()
        if destination == source or destination.exists():
            QMessageBox.warning(self, "Export Review Copy", "Choose a new .blend filename.")
            return
        scratch = QTemporaryDir()
        try:
            if not scratch.isValid():
                raise OSError("Could not create a temporary report directory.")
            payload = Path(scratch.path()) / "review.json"
            payload.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(self, "Export Review Copy", str(error))
            return
        preferred = ""
        row = self.table.currentRow()
        asset_cell = self.table.item(row, 0)
        if asset_cell and asset_cell.toolTip() == selection[0].text():
            finding = self.findings[row]
            if finding["rule"] == "deformation":
                preferred = finding["subject"]
        self.review_scratch = scratch
        self.review_destination = destination
        self.review_output = bytearray()
        self.busy = True
        self.update_controls()
        self.statusBar().showMessage(f"Exporting review copy · {source.name}")
        worker = Path(__file__).resolve().parents[1] / "validators" / "export_review.py"
        self.review_process.start(self.config.get_blender_path(), [
            "--background", "--factory-startup", "--disable-autoexec", str(source),
            "--python-exit-code", "1", "--python", str(worker),
            "--", str(payload), str(destination), preferred,
        ])

    def read_review_output(self):
        self.review_output.extend(bytes(self.review_process.readAllStandardOutput()))

    def finish_review_export(self, exit_code, exit_status):
        self.read_review_output()
        self.complete_review_export(exit_code == 0 and exit_status == QProcess.ExitStatus.NormalExit)

    def review_process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.complete_review_export(False, self.review_process.errorString())

    def complete_review_export(self, success, error=""):
        self.review_scratch = None
        self.busy = False
        self.update_controls()
        if success and self.review_destination.is_file():
            self.statusBar().showMessage(f"Review copy saved to {self.review_destination}")
        else:
            self.statusBar().showMessage("Review copy export failed.")
            details = self.review_output.decode("utf-8", "replace")
            self.log.appendPlainText(details)
            traceback = details.find("Traceback (most recent call last)")
            summary = details[traceback:].splitlines()[:8] if traceback >= 0 else []
            QMessageBox.warning(self, "Export Review Copy", error or "\n".join(summary)
                                or "Blender could not export the review copy. See the Blender log.")

    def closeEvent(self, event):
        if self.busy:
            self.statusBar().showMessage("Blender is working. Close after the operation finishes.")
            event.ignore()
            return
        super().closeEvent(event)
