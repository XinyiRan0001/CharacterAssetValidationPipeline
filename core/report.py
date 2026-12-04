import json
from collections import Counter
from datetime import datetime, timezone

from PySide6.QtCore import QIODevice, QSaveFile


def build_report(rules, assets):
    counts = Counter(row["status"] for asset in assets for row in asset["findings"])
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "rules": list(rules),
        "summary": {"asset_count": len(assets), "findings_by_status": dict(counts)},
        "assets": assets,
    }


def save_report(path, report):
    data = (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    file = QSaveFile(path)
    if not file.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(file.errorString())
    if file.write(data) != len(data):
        file.cancelWriting()
        raise OSError(file.errorString())
    if not file.commit():
        raise OSError(file.errorString())
