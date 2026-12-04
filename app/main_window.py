import json
from collections import deque
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QListWidget, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from adapters.blender_adapter import BlenderAdapter
from core.config import AppConfig
from core.report import build_report, save_report
from core.rules import RULES


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Character Asset Validation Pipeline")
        self.resize(1200, 800)
        self.config = AppConfig()
        self.blender_adapter = BlenderAdapter(self)
        self.pending = deque()
        self.results = []
        self.findings = []
        self.busy = False
        self.report = None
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
        self.import_button = QPushButton("Import Assets")
        self.remove_button = QPushButton("Remove Selected")
        self.run_button = QPushButton("Validate All")
        self.export_button = QPushButton("Export JSON Report")
        self.settings_button = QPushButton("Configure Blender")
        for button, callback in (
            (self.import_button, self.import_assets),
            (self.remove_button, self.remove_assets),
            (self.run_button, self.run_validation),
            (self.export_button, self.export_report),
        ):
            toolbar.addWidget(button)
            button.clicked.connect(callback)
        toolbar.addStretch()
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
        assets.addWidget(self.asset_list)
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
        self.remove_button.setEnabled(not self.busy and bool(self.asset_list.selectedItems()))
        self.run_button.setEnabled(
            not self.busy and self.asset_list.count() > 0 and bool(self.selected_rules())
        )
        self.export_button.setEnabled(not self.busy and self.report is not None)

    def run_validation(self):
        if not self.config.is_blender_configured():
            self.configure_blender()
        if not self.config.is_blender_configured():
            return
        self.pending = deque(self.asset_paths())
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
            self.statusBar().showMessage(f"Validated {len(self.results)} assets | {counts}")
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
        for finding in result["findings"]:
            row = self.table.rowCount()
            self.findings.append(finding)
            self.table.insertRow(row)
            values = (
                Path(self.current_asset).name, finding["subject"],
                RULES.get(finding["rule"], "Blender"),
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

    def closeEvent(self, event):
        if self.busy:
            self.statusBar().showMessage("Validation in progress. Close after the batch finishes.")
            event.ignore()
            return
        super().closeEvent(event)
