"""Extract dependency-cycle diagnostics from Blender's background output."""

import re


CYCLE_HEADER = "Dependency cycle detected:"
DEPENDENCY = re.compile(r"^\s+(.+?)\s+(?:depends on|via .+)$")
OBJECT = re.compile(r"^OB(.+)/GEOMETRY_EVAL\(")
DRIVER = re.compile(r"^KE.*?/DRIVER\(key_blocks\[(\"(?:\\.|[^\"])*\")\]\.value\)")


class DependencyCycles:
    def __init__(self):
        self._current = []
        self._cycles = {}

    def feed(self, line):
        if line.strip() == CYCLE_HEADER:
            self._finish_cycle()
            self._current = [CYCLE_HEADER]
        elif self._current:
            if DEPENDENCY.match(line):
                self._current.append(line)
            else:
                self._finish_cycle()

    def _finish_cycle(self):
        if len(self._current) > 1:
            key = tuple(self._current)
            self._cycles[key] = self._cycles.get(key, 0) + 1
        self._current = []

    def add_to_report(self, report):
        self._finish_cycle()
        affected_objects = set()
        rows = []
        for trace, occurrences in self._cycles.items():
            nodes = [DEPENDENCY.match(line).group(1) for line in trace[1:]]
            objects = sorted({match.group(1) for node in nodes if (match := OBJECT.match(node))})
            drivers = sorted({match.group(1)[1:-1] for node in nodes if (match := DRIVER.match(node))})
            affected_objects.update(objects)
            rows.append({
                "rule": "dependency_cycle",
                "status": "WARN",
                "subject": ", ".join(objects),
                "description": "Blender detected a dependency cycle. Review driver targets and evaluated geometry.",
                "details": {
                    "objects": objects,
                    "shape_key_drivers": drivers,
                    "occurrences": occurrences,
                    "blender_trace": list(trace),
                },
            })
        findings = report["findings"]
        for row in findings:
            if row["rule"] == "deformation" and row["subject"] in affected_objects:
                row["details"]["review_required"] = True
                row["description"] += " Review this result alongside the dependency-cycle warning."
        findings.extend(rows)
