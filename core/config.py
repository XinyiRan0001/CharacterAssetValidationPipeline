from pathlib import Path

from PySide6.QtCore import QSettings

ASSET_INSPECTOR_SCRIPT = Path(__file__).resolve().parents[1] / "validators" / "asset_inspector.py"


class AppConfig:
    def __init__(self):
        self.settings = QSettings("CharacterAssetTools", "CharacterAssetValidator")

    def get_blender_path(self):
        return self.settings.value("blender/executable", "", type=str)

    def set_blender_path(self, path):
        self.settings.setValue("blender/executable", path)

    def is_blender_configured(self):
        return Path(self.get_blender_path()).is_file()

    def get_assets(self):
        return self.settings.value("assets/paths", [], type=list)

    def set_assets(self, paths):
        self.settings.setValue("assets/paths", paths)
