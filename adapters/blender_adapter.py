import codecs
import json
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTemporaryDir, Signal

from core.config import ASSET_INSPECTOR_SCRIPT
from adapters.blender_diagnostics import DependencyCycles


class BlenderAdapter(QObject):
    log_received = Signal(str)
    inspection_completed = Signal(dict)
    inspection_failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.read_output)
        self.process.finished.connect(self.on_process_finished)
        self.process.errorOccurred.connect(self.on_process_error)
        self.scratch = None

    def inspect_asset(self, blender_path, asset_path, rules):
        if not Path(blender_path).is_file():
            self.inspection_failed.emit("Blender executable was not found.")
            return
        asset = Path(asset_path)
        if not asset.is_file() or asset.suffix.lower() != ".blend":
            self.inspection_failed.emit("Expected an existing .blend asset.")
            return
        if not ASSET_INSPECTOR_SCRIPT.is_file():
            self.inspection_failed.emit("Asset inspector script was not found.")
            return
        self.scratch = QTemporaryDir()
        if not self.scratch.isValid():
            self._complete(error="Could not create a temporary report directory.")
            return
        self.output_path = Path(self.scratch.path()) / "inspection.json"
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.partial_line = ""
        self.cycles = DependencyCycles()
        arguments = [
            "--background", "--factory-startup", "--disable-autoexec", str(asset),
            "--python-exit-code", "1", "--python", str(ASSET_INSPECTOR_SCRIPT),
            "--", str(self.output_path), *rules,
        ]
        self.log_received.emit(f"Inspecting {asset}")
        self.process.start(blender_path, arguments)

    def read_output(self):
        self._read_output(final=False)

    def _read_output(self, *, final):
        data = bytes(self.process.readAllStandardOutput())
        message = self.decoder.decode(data, final=final)
        lines = (self.partial_line + message).split("\n")
        self.partial_line = "" if final else lines.pop()
        for line in lines:
            self.cycles.feed(line.rstrip("\r"))
        if message.strip():
            self.log_received.emit(message.rstrip())

    def on_process_finished(self, exit_code, exit_status):
        self._read_output(final=True)
        if exit_status != QProcess.ExitStatus.NormalExit or exit_code:
            self._complete(error=f"Blender exited with code {exit_code}.")
            return
        try:
            result = json.loads(self.output_path.read_text(encoding="utf-8"))
            if not isinstance(result, dict) or not isinstance(result.get("findings"), list):
                raise ValueError("Invalid inspection report.")
        except (OSError, ValueError) as error:
            self._complete(error=str(error))
            return
        self.cycles.add_to_report(result)
        self._complete(result=result)

    def on_process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._complete(error=self.process.errorString())

    def _complete(self, *, result=None, error=None):
        self.scratch = None
        if error is not None:
            self.inspection_failed.emit(error)
        else:
            self.inspection_completed.emit(result)
