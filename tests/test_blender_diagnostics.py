import unittest

from adapters.blender_diagnostics import DependencyCycles


TRACE = [
    "Dependency cycle detected:",
    '  KEKey/DRIVER(key_blocks["Mouse_smile"].value) depends on',
    "  OBhead/GEOMETRY_EVAL() via 'ID -> Driver'",
    "  OBhead/MODIFIER(Armature) via 'modifier stack order'",
    "  KEKey/GEOMETRY_SHAPEKEY() via 'Shapekeys'",
    "Detected 1 dependency cycles",
]


def deformation(subject):
    return {"rule": "deformation", "subject": subject, "status": "PASS",
            "description": "Within threshold.", "details": {"peak": 0.01}}


class DependencyCycleTests(unittest.TestCase):
    def test_cycle_is_reported_once_and_matching_score_is_flagged(self):
        cycles = DependencyCycles()
        for line in TRACE * 2:
            cycles.feed(line)
        report = {"findings": [deformation("head"), deformation("head_proxy")]}
        cycles.add_to_report(report)

        head, proxy, warning = report["findings"]
        self.assertEqual(head["status"], "PASS")
        self.assertTrue(head["details"]["review_required"])
        self.assertEqual(proxy, deformation("head_proxy"))
        self.assertEqual(warning["rule"], "dependency_cycle")
        self.assertEqual(warning["status"], "WARN")
        self.assertEqual(warning["details"], {
            "objects": ["head"],
            "shape_key_drivers": ["Mouse_smile"],
            "occurrences": 2,
            "blender_trace": TRACE[:-1],
        })

    def test_adjacent_cycles_with_no_summary(self):
        cycles = DependencyCycles()
        for line in TRACE[:-1] + [line.replace("Mouse_smile", "Blink") for line in TRACE[:-1]]:
            cycles.feed(line)
        report = {"findings": []}
        cycles.add_to_report(report)
        self.assertEqual([row["details"]["shape_key_drivers"] for row in report["findings"]],
                         [["Mouse_smile"], ["Blink"]])

    def test_startup_warnings_are_not_dependency_cycles(self):
        cycles = DependencyCycles()
        for line in ("TBBmalloc: skip allocation", "Blender quit"):
            cycles.feed(line)
        report = {"findings": []}
        cycles.add_to_report(report)
        self.assertEqual(report, {"findings": []})


if __name__ == "__main__":
    unittest.main()
