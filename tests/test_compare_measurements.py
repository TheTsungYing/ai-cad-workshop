"""Tests for tools/compare_measurements.py on hand-made measure_step.py reports.

The tool reads JSON only, so these need no cad. Run from the repository root:
    python -m unittest discover -s tests -p "test_compare_measurements.py" -v
"""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "compare_measurements.py"
sys.path.insert(0, str(ROOT / "tools"))
import compare_measurements

DIRECTIONS = {"X": [1.0, 0.0, 0.0], "Y": [0.0, 1.0, 0.0], "Z": [0.0, 0.0, 1.0]}


def cylinder(kind, diameter, axis, center, length, sweep=360.0, concave=True):
    return {"kind": kind, "solid_index": 0, "diameter": diameter, "axis": axis, "direction": DIRECTIONS[axis],
            "center": center, "length": length, "turn_fraction": round(sweep / 360, 4), "sweep_deg": sweep,
            "concave": concave, "faces": 1}


def plane_pair(size, value, axis, center, area):
    return {size: value, "axis": axis, "direction": DIRECTIONS[axis], "center": center, "area": area}


def report():
    """A 40 x 20 x 6 plate with one 4 mm hole, one 5 mm slot and its top-to-bottom wall."""
    return {
        "file": "plate.step",
        "solid_count": 1,
        "valid": True,
        "bounds": {"min": [-20.0, -10.0, 0.0], "max": [20.0, 10.0, 6.0], "size": [40.0, 20.0, 6.0]},
        "volume_mm3": 4500.0,
        "solids": [],
        "cylinders": [cylinder("hole", 4.0, "Z", [-10.0, 0.0, 3.0], 6.0)],
        "assembly_bores": [],
        "fillets": [{"radius": 2.0, "concave": False, "sweep_deg": 90.0, "count": 4}],
        "gaps": [plane_pair("width", 5.0, "X", [10.0, 0.0, 4.0], 80.0)],
        "walls": {"scope": "", "min_thickness": 6.0,
                  "items": [plane_pair("thickness", 6.0, "Z", [-5.0, 0.0, 3.0], 500.0)]},
        "other_faces": {"CONE": 2},
        "not_measured": [],
    }


class CompareTest(unittest.TestCase):
    def setUp(self):
        self.before = report()
        self.after = copy.deepcopy(self.before)
        self.after["file"] = "plate-changed.step"

    def compare(self, **options):
        return compare_measurements.compare(self.before, self.after, **options)

    def assert_group(self, group, unchanged=0, changed=0, removed=0, added=0):
        self.assertEqual((group["unchanged"], len(group["changed"]), len(group["removed"]), len(group["added"])),
                         (unchanged, changed, removed, added))

    def test_identical_reports(self):
        result = self.compare()
        self.assertTrue(result["identical"])
        for name, count in (("cylinders", 1), ("gaps", 1), ("walls", 1), ("assembly_bores", 0)):
            self.assert_group(result[name], unchanged=count)
        self.assertEqual(result["fillets"], [])
        self.assertEqual(result["other_faces"], [])
        self.assertFalse(any(item["changed"] for item in result["summary"].values()))

    def test_rounding_noise_is_not_a_difference(self):
        self.after["volume_mm3"] += 0.001
        self.after["cylinders"][0]["center"][0] += 0.004
        self.after["bounds"]["size"][0] += 0.0005
        self.assertTrue(self.compare()["identical"])

    def test_added_hole(self):
        self.after["cylinders"].append(cylinder("hole", 3.4, "Z", [5.0, 0.0, 3.0], 6.0))
        self.after["volume_mm3"] = 4445.526
        result = self.compare()
        self.assertFalse(result["identical"])
        self.assert_group(result["cylinders"], unchanged=1, added=1)
        self.assertEqual(result["cylinders"]["added"][0]["diameter"], 3.4)
        volume = result["summary"]["volume_mm3"]
        self.assertTrue(volume["changed"])
        self.assertEqual((volume["baseline"], volume["current"]), (4500.0, 4445.526))
        self.assertFalse(result["summary"]["size"]["changed"])

    def test_removed_hole(self):
        self.after["cylinders"] = []
        self.assert_group(self.compare()["cylinders"], removed=1)

    def test_enlarged_hole_is_one_change(self):
        self.after["cylinders"][0]["diameter"] = 5.0
        group = self.compare()["cylinders"]
        self.assert_group(group, changed=1)
        self.assertEqual(group["changed"][0]["differences"], {"diameter": [4.0, 5.0]})

    def test_hole_shortened_from_one_end_is_one_change(self):
        # The plate was thinned from the top: the hole is 4 mm long and its mid-length moved down 1 mm.
        hole = self.after["cylinders"][0]
        hole["length"], hole["center"] = 4.0, [-10.0, 0.0, 2.0]
        group = self.compare()["cylinders"]
        self.assert_group(group, changed=1)
        self.assertEqual(group["changed"][0]["differences"],
                         {"length": [6.0, 4.0], "center": [[-10.0, 0.0, 3.0], [-10.0, 0.0, 2.0]]})

    def test_hole_moved_sideways_is_removed_and_added(self):
        self.after["cylinders"][0]["center"] = [-8.0, 0.0, 3.0]
        self.assert_group(self.compare()["cylinders"], removed=1, added=1)

    def test_a_different_kind_or_direction_is_not_the_same_feature(self):
        for change in ({"kind": "channel"}, {"axis": "Y", "direction": DIRECTIONS["Y"]}, {"concave": False}):
            with self.subTest(change=change):
                self.after = copy.deepcopy(self.before)
                self.after["cylinders"][0].update(change)
                self.assert_group(self.compare()["cylinders"], removed=1, added=1)

    def test_nearest_of_two_holes_on_one_axis_is_paired(self):
        self.before["cylinders"].append(cylinder("hole", 4.0, "Z", [-10.0, 0.0, 20.0], 6.0))
        self.after = copy.deepcopy(self.before)
        self.after["cylinders"][1]["length"], self.after["cylinders"][1]["center"] = 8.0, [-10.0, 0.0, 21.0]
        group = self.compare()["cylinders"]
        self.assert_group(group, unchanged=1, changed=1)
        self.assertEqual(group["changed"][0]["baseline"]["center"], [-10.0, 0.0, 20.0])

    def test_wall_cut_through_by_a_hole_keeps_its_planes(self):
        # Same top and bottom planes, less area, and the region's centre moved within the plane.
        wall = self.after["walls"]["items"][0]
        wall["area"], wall["center"] = 490.921, [-5.3, 0.0, 3.0]
        group = self.compare()["walls"]
        self.assert_group(group, changed=1)
        self.assertEqual(set(group["changed"][0]["differences"]), {"area", "center"})

    def test_widened_slot_is_one_change(self):
        # One face moved 1 mm: the slot is 6 mm wide and its centre moved 0.5 mm across.
        gap = self.after["gaps"][0]
        gap["width"], gap["center"], gap["area"] = 6.0, [10.5, 0.0, 4.0], 80.0
        group = self.compare()["gaps"]
        self.assert_group(group, changed=1)
        self.assertEqual(group["changed"][0]["differences"]["width"], [5.0, 6.0])

    def test_thinner_wall_changes_the_summary(self):
        self.after["walls"]["min_thickness"] = 1.2
        self.after["walls"]["items"].append(plane_pair("thickness", 1.2, "X", [15.0, 0.0, 3.0], 60.0))
        result = self.compare()
        self.assertEqual(result["summary"]["min_wall_thickness"], {"baseline": 6.0, "current": 1.2, "changed": True})
        self.assert_group(result["walls"], unchanged=1, added=1)
        # The text must not read as the part's minimum wall: it covers flat parallel faces only.
        text = compare_measurements.human(result)
        self.assertIn("Thinnest material between flat parallel faces (curved and sloped walls not measured; "
                      "for minimum wall see cad model dfm): 6.000 -> 1.200", text)
        self.assertNotIn("Min wall", text)

    def test_fillet_and_other_face_counts(self):
        self.after["fillets"] = [{"radius": 2.0, "concave": False, "sweep_deg": 90.0, "count": 2},
                                 {"radius": 1.0, "concave": True, "sweep_deg": 90.0, "count": 3}]
        self.after["other_faces"] = {"TORUS": 1}
        result = self.compare()
        self.assertEqual(result["fillets"], [
            {"radius": 1.0, "concave": True, "sweep_deg": 90.0, "baseline": 0, "current": 3},
            {"radius": 2.0, "concave": False, "sweep_deg": 90.0, "baseline": 4, "current": 2}])
        self.assertEqual(result["other_faces"], [{"type": "CONE", "baseline": 2, "current": 0},
                                                 {"type": "TORUS", "baseline": 0, "current": 1}])
        self.assertFalse(result["identical"])

    def test_size_and_solid_count(self):
        self.after["bounds"]["size"] = [40.0, 20.0, 4.0]
        self.after["solid_count"] = 2
        summary = self.compare()["summary"]
        self.assertTrue(summary["size"]["changed"])
        self.assertTrue(summary["solid_count"]["changed"])

    def test_tolerance_decides_what_counts_as_the_same_place(self):
        self.after["cylinders"][0]["center"] = [-9.96, 0.0, 3.0]
        self.assert_group(self.compare()["cylinders"], removed=1, added=1)
        self.assert_group(self.compare(tol=0.05)["cylinders"], unchanged=1)


def mesh_report(volume=4500.0, size=(40.0, 20.0, 6.0), shells=1, valid=True):
    """What measure_mesh.py writes for an STL: totals only, no holes, gaps or walls."""
    return {"file": "plate.stl", "source": "mesh", "format": "stl-binary", "units": "mm", "triangles": 44,
            "vertices": 24, "solid_count": shells, "valid": valid, "watertight": valid, "winding_consistent": True,
            "bounds": {"min": [-20.0, -10.0, 0.0], "max": [20.0, 10.0, 6.0], "size": list(size)},
            "volume_mm3": volume, "solids": [], "not_measured": []}


class MeshReportTest(unittest.TestCase):
    def test_two_mesh_reports_compare_totals_only(self):
        result = compare_measurements.compare(mesh_report(), mesh_report(volume=4445.6))
        self.assertEqual(result["sources"], {"baseline": "mesh", "current": "mesh"})
        self.assertFalse(result["features_compared"])
        self.assertFalse(result["identical"])
        self.assertEqual(set(result["summary"]), {"solid_count", "valid", "size", "volume_mm3"})
        self.assertTrue(result["summary"]["volume_mm3"]["changed"])
        self.assertFalse(result["summary"]["size"]["changed"])
        for name in ("cylinders", "gaps", "walls", "fillets"):
            self.assertNotIn(name, result)
        self.assertTrue(any("baseline and current reports are of a mesh" in text for text in result["not_compared"]))
        self.assertNotIn(compare_measurements.MESH_NOTE, result["not_compared"])

    def test_identical_mesh_reports(self):
        self.assertTrue(compare_measurements.compare(mesh_report(), mesh_report())["identical"])

    def test_mesh_that_stopped_being_closed(self):
        result = compare_measurements.compare(mesh_report(), mesh_report(volume=None, valid=False, shells=2))
        summary = result["summary"]
        self.assertEqual(summary["volume_mm3"], {"baseline": 4500.0, "current": None, "changed": True})
        self.assertTrue(summary["valid"]["changed"])
        self.assertTrue(summary["solid_count"]["changed"])
        text = compare_measurements.human(result)
        self.assertIn("Volume: 4500.000 mm3 -> not measured", text)
        self.assertIn("Valid: True -> False", text)

    def test_mesh_against_step_compares_totals_and_says_why(self):
        # A part rebuilt from a mesh's measurements: the original is the mesh, the delivery a STEP.
        result = compare_measurements.compare(mesh_report(volume=4498.7), report())
        self.assertEqual(result["sources"], {"baseline": "mesh", "current": "step"})
        self.assertFalse(result["features_compared"])
        self.assertTrue(result["summary"]["volume_mm3"]["changed"])
        self.assertIn(compare_measurements.MESH_NOTE, result["not_compared"])
        self.assertTrue(any("the baseline report is of a mesh" in text for text in result["not_compared"]))
        text = compare_measurements.human(result)
        self.assertIn("baseline: plate.stl (mesh)", text)
        self.assertIn("current:  plate.step\n", text)
        self.assertNotIn("Cylindrical features", text)
        self.assertNotIn("Thinnest material", text)

    def test_step_reports_still_compare_features(self):
        result = compare_measurements.compare(report(), report())
        self.assertTrue(result["features_compared"])
        self.assertEqual(result["sources"], {"baseline": "step", "current": "step"})
        self.assertIn("min_wall_thickness", result["summary"])


class CommandLineTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="compare-measurements-test-")
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.before = self.write("before.json", report())
        changed = report()
        changed["file"] = "plate-changed.step"
        changed["cylinders"].append(cylinder("hole", 3.4, "Z", [5.0, 0.0, 3.0], 6.0))
        changed["walls"]["items"] = []
        self.after = self.write("after.json", changed)

    def write(self, name, data):
        path = self.folder / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def run_tool(self, *args):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, text=True,
                              encoding="utf-8", env=env, timeout=60)

    def test_text_report_lists_differences_and_exits_zero(self):
        result = self.run_tool(self.before, self.after)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Cylindrical features: 1 unchanged, 0 changed, 0 removed, 1 added", result.stdout)
        self.assertIn("added    hole ⌀3.400 along Z, length 6.000, 360 deg at (5.000, 0.000, 3.000)", result.stdout)
        self.assertIn("removed  6.000 across Z", result.stdout)
        self.assertIn("may only have been cut through", result.stdout)
        self.assertIn("Size: 40.000 x 20.000 x 6.000 mm (unchanged)", result.stdout)
        self.assertNotIn("No differences found", result.stdout)

    def test_same_file_twice_reports_no_differences(self):
        result = self.run_tool(self.before, self.before)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No differences found.", result.stdout)

    def test_json_output(self):
        result = self.run_tool(self.before, self.after, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertFalse(data["identical"])
        self.assertEqual((data["baseline_file"], data["current_file"]), ("plate.step", "plate-changed.step"))
        self.assertEqual(len(data["cylinders"]["added"]), 1)

    def test_bad_input_exits_nonzero(self):
        other = self.write("settings.json", {"name": "not a report"})
        broken = self.folder / "broken.json"
        broken.write_text("{", encoding="utf-8")
        for path, words in ((self.folder / "missing.json", "cannot read"), (other, "not a measurement report"),
                            (broken, "is not JSON")):
            with self.subTest(path=path.name):
                result = self.run_tool(self.before, path)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(words, result.stderr)
                self.assertEqual(result.stdout, "")

    def test_rejects_non_positive_tolerance(self):
        result = self.run_tool(self.before, self.after, "--tolerance", "0")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--tolerance must be greater than 0", result.stderr)


if __name__ == "__main__":
    unittest.main()
