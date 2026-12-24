"""Tests for tools/compare_shapes.py, run through `cad run` as an agent would.

Skips when cad is not on PATH or the cad server is not running. Run from the repository root:
    python -m unittest discover -s tests -p "test_compare_shapes.py" -v

One `cad run` builds the planted parts and compares them, so the whole file costs a few starts of
the runtime, not one per case; the command line's own behaviour is checked in a few runs of its own.
"""

import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from check_setup import server_running

TOOL = ROOT / "tools" / "compare_shapes.py"
CAD = shutil.which("cad")

# Planted parts with known differences, compared in the same run. Writes results.json:
# "docs" holds compare()'s report per case, "runs" what main() printed and returned per case.
DRIVER = textwrap.dedent('''
    import contextlib
    import io
    import json
    import struct
    import sys
    from pathlib import Path

    import build123d as bd

    out = Path(sys.argv[1])
    sys.path.insert(0, sys.argv[2])
    import compare_shapes as cs

    BED = (bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)


    def step(name, shape):
        bd.export_step(shape, str(out / (name + ".step")))


    def at(shape, x, y, z):
        return shape.moved(bd.Location((x, y, z)))


    # A 30 x 20 x 4 plate standing on Z = 0, and what was done to it.
    plate = bd.Box(30, 20, 4, align=BED)
    step("plate", plate)
    step("plate_again", bd.Box(30, 20, 4, align=BED))
    step("hole", plate - at(bd.Cylinder(2.5, 10), 5, 2, 0))
    step("boss", plate + at(bd.Box(5, 5, 2, align=BED), -8, 3, 4))
    step("raised_02", bd.Box(30, 20, 4.2, align=BED))
    step("raised_003", bd.Box(30, 20, 4.03, align=BED))
    step("moved", at(plate, 3, 0, 5))
    step("turned", plate.moved(bd.Location((0, 0, 0), (90, 0, 0))))  # stood on its long side
    step("other", bd.Cylinder(12, 30, align=BED))
    bosses = plate
    for i in range(14):  # two rows of seven, 3 mm apart
        bosses += at(bd.Box(1, 1, 0.5, align=BED), -12 + 4 * (i % 7), -5 + 10 * (i // 7), 4)
    step("bosses", bosses)
    # Two blocks in one file; the second one lifted by 1 mm.
    left, right = at(bd.Box(10, 10, 5, align=BED), -8, 0, 0), at(bd.Box(10, 10, 5, align=BED), 8, 0, 0)
    step("two", bd.Compound([left, right]))
    step("two_lifted", bd.Compound([left, at(right, 0, 0, 1)]))
    step("cylinder", bd.Cylinder(10, 20, align=BED))


    def curved(height):
        """A bar whose top follows one curve through five points; the second point is the one moved."""
        top = bd.Edge.make_spline([bd.Vector(x, 0, z) for x, z in ((0, 6), (10, height), (20, 10), (30, 9), (40, 6))])
        rest = [bd.Edge.make_line(a, b) for a, b in (((40, 0, 6), (40, 0, 0)), ((40, 0, 0), (0, 0, 0)),
                                                    ((0, 0, 0), (0, 0, 6)))]
        return bd.Solid.extrude(bd.Face(bd.Wire([top, *rest])), bd.Vector(0, 5, 0))


    step("curve", curved(9.0))
    step("curve_moved", curved(9.6))


    def grid_box(lift=(), n=10, size=20.0, height=5.0):
        """A closed box whose top and bottom are n x n squares of two triangles; lift = {(i, j): dz} on the top."""
        lift = dict(lift)
        d = size / n

        def top(i, j):
            return (i * d, j * d, height + lift.get((i, j), 0.0))

        def bottom(i, j):
            return (i * d, j * d, 0.0)

        tri = []
        for i in range(n):
            for j in range(n):
                tri += [(top(i, j), top(i + 1, j), top(i + 1, j + 1)), (top(i, j), top(i + 1, j + 1), top(i, j + 1)),
                        (bottom(i, j), bottom(i + 1, j + 1), bottom(i + 1, j)),
                        (bottom(i, j), bottom(i, j + 1), bottom(i + 1, j + 1))]
        for k in range(n):
            for a, b, flip in ((bottom(k, 0), bottom(k + 1, 0), False), (bottom(k, n), bottom(k + 1, n), True),
                               (bottom(0, k), bottom(0, k + 1), True), (bottom(n, k), bottom(n, k + 1), False)):
                c, e = (b[0], b[1], height), (a[0], a[1], height)
                tri += [(b, a, e), (b, e, c)] if flip else [(a, b, c), (a, c, e)]
        return tri


    def binary_stl(name, tri):
        data = b"\\0" * 80 + struct.pack("<I", len(tri))
        for t in tri:
            data += struct.pack("<12fH", 0, 0, 0, *[v for p in t for v in p], 0)
        (out / (name + ".stl")).write_bytes(data)


    def ascii_stl(name, tri):
        lines = ["solid part"]
        for t in tri:
            lines += ["facet normal 0 0 0", "outer loop", *["vertex %r %r %r" % p for p in t], "endloop", "endfacet"]
        (out / (name + ".stl")).write_text("\\n".join(lines + ["endsolid part"]), encoding="ascii")


    box, pulled = grid_box(), grid_box({(4, 6): 0.5})
    binary_stl("box", box)
    ascii_stl("box_ascii", box)
    binary_stl("pulled", pulled)
    binary_stl("pulled_open", pulled[:-1])
    binary_stl("pulled_flipped", [t[::-1] if i == 150 else t for i, t in enumerate(pulled)])
    binary_stl("pulled_inside_out", [t[::-1] for t in pulled])
    # The cylinder as an STL whose facets lie within 0.02 mm of it, written from the tool's own mesh.
    binary_stl("cylinder_002", [tuple(map(tuple, t)) for t in cs.read_step(out / "cylinder.step", 0.02)["tri"].tolist()])
    (out / "empty.stl").write_bytes(b"")
    (out / "part.3mf").write_bytes(b"PK")
    # A model whose r001 is withdrawn, holding the box.
    (out / "model" / "releases" / "r001").mkdir(parents=True)
    binary_stl("model/releases/r001/box_r001", box)
    (out / "model" / "model.json").write_text(json.dumps({"release_status": {"r001": {
        "status": "withdrawn", "reason": "the bore is too small", "date": "2026-01-02", "superseded_by": None}}}),
        encoding="utf-8")

    CASES = {
        "same_file": ("plate.step", "plate.step", {}),
        "exported_twice": ("plate.step", "plate_again.step", {}),
        "hole": ("plate.step", "hole.step", {}),
        "boss": ("plate.step", "boss.step", {}),
        "raised_02": ("plate.step", "raised_02.step", {}),
        "raised_02_half": ("plate.step", "raised_02.step", {"expect": [(-16, -11, 3, 0, 11, 5)]}),
        "raised_003": ("plate.step", "raised_003.step", {}),
        "raised_003_fine": ("plate.step", "raised_003.step", {"threshold": 0.02}),
        "curve": ("curve.step", "curve_moved.step", {}),
        "curve_corner": ("curve.step", "curve_moved.step", {"expect": [(2, -1, 5, 18, 6, 12)]}),
        "curve_whole": ("curve.step", "curve_moved.step", {"expect": [(-1, -1, 5, 41, 6, 12)]}),
        "moved": ("plate.step", "moved.step", {}),
        "moved_back": ("plate.step", "moved.step", {"move_after": (-3, 0, -5)}),
        "turned": ("plate.step", "turned.step", {}),
        "other": ("plate.step", "other.step", {}),
        "two_lifted": ("two.step", "two_lifted.step", {}),
        "bosses": ("plate.step", "bosses.step", {}),
        "mesh_same": ("box.stl", "box.stl", {}),
        "mesh_ascii": ("box.stl", "box_ascii.stl", {}),
        "mesh_pulled": ("box.stl", "pulled.stl", {}),
        "mesh_open": ("box.stl", "pulled_open.stl", {}),
        "mesh_flipped": ("box.stl", "pulled_flipped.stl", {}),
        "mesh_inside_out": ("box.stl", "pulled_inside_out.stl", {}),
        "step_to_mesh": ("cylinder.step", "cylinder_002.stl", {}),
        "step_to_mesh_fine": ("cylinder.step", "cylinder_002.stl", {"threshold": 0.005, "tolerance": 0.0025}),
    }
    # Sampled at 0.6 mm, not the 0.3 mm these small parts would get: a quarter of the points, the same steps.
    # The runs through `cad run` in the tests use the tool as it is.
    cs.SPACING_RANGE_MM = (0.6, 1.0)
    # A part far from the other shape is where the search is capped; a low cap keeps these three quick.
    CAPPED = {"moved", "turned", "other"}
    full = cs.STEP_PAIRS, cs.FINISH_PAIRS
    docs = {}
    for name, (before, after, options) in CASES.items():
        cs.STEP_PAIRS, cs.FINISH_PAIRS = ({32: 400_000, 128: 400_000, 512: 400_000}, 100_000) if name in CAPPED else full
        tolerance = options.get("tolerance", cs.TOLERANCE_MM)
        docs[name] = cs.compare(cs.load(out / before, tolerance), cs.load(out / after, tolerance), **options)
        docs[name]["text"] = cs.human(docs[name])
    cs.STEP_PAIRS, cs.FINISH_PAIRS = full

    existing = out / "kept.json"
    existing.write_text("an older report", encoding="utf-8")
    RUNS = {
        "missing": ["nowhere.step", "plate.step"],
        "threemf": ["plate.step", "part.3mf"],
        "empty": ["empty.stl", "box.stl"],
        "other_suffix": ["plate.step", "model/model.json"],
        "tolerance_too_coarse": ["plate.step", "hole.step", "--tolerance", "0.05"],
        "meshes_need_no_tolerance": ["box.stl", "pulled.stl", "--tolerance", "0.05"],
        "zero_threshold": ["plate.step", "hole.step", "--threshold", "0"],
        "one_file": ["plate.step"],
        "withdrawn": ["model/releases/r001/box_r001.stl", "pulled.stl", "--output-json", str(out / "withdrawn.json")],
        "saved": ["box.stl", "pulled.stl", "--output-json", str(existing)],
        "not_saved": ["box.stl", "pulled.stl", "--output-json", str(out / "no-such-folder" / "report.json"),
                      "--expect", "0", "0", "0", "1", "1", "1"],
        "unexpected": ["plate.step", "hole.step", "--json", "--expect", "-14", "-9", "-1", "-10", "-5", "5"],
        "expected": ["plate.step", "hole.step", "--json", "--expect", "2", "-1", "-1", "8", "5", "5"],
    }
    runs = {}
    for name, arguments in RUNS.items():
        printed, errors = io.StringIO(), io.StringIO()
        arguments = [str(out / a) if a.endswith((".step", ".stl", ".3mf", "model.json")) else a for a in arguments]
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(errors):
            try:
                code = cs.main(arguments)
            except SystemExit as stop:
                code = stop.code
        runs[name] = {"code": code, "out": printed.getvalue(), "err": errors.getvalue()}
    (out / "results.json").write_text(json.dumps({"docs": docs, "runs": runs}, ensure_ascii=False), encoding="utf-8")
''')


def cad_run(*arguments, cwd):
    return subprocess.run([CAD, "run", *map(str, arguments)], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=900)


class CompareShapesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            if not CAD or not server_running(CAD):
                raise RuntimeError("needs cad on PATH and a running cad server (cad server start)")
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            raise unittest.SkipTest(str(error)) from error
        cls.temp = tempfile.TemporaryDirectory(prefix="compare-shapes-test-")
        cls.folder = Path(cls.temp.name)
        script = cls.folder / "driver.py"
        script.write_text(DRIVER, encoding="utf-8")
        result = cad_run(script, cls.folder, ROOT / "tools", cwd=cls.folder)
        if result.returncode != 0:
            cls.temp.cleanup()
            raise RuntimeError(f"building and comparing the test parts failed:\n{result.stdout}\n{result.stderr}")
        results = json.loads((cls.folder / "results.json").read_text(encoding="utf-8"))
        cls.docs, cls.runs = results["docs"], results["runs"]

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def assertNear(self, value, expected, tol=0.001):
        self.assertAlmostEqual(value, expected, delta=tol)

    def assertInside(self, region, low, high, slack=0.02):
        for axis in range(3):
            self.assertGreaterEqual(region["bounds"]["min"][axis], low[axis] - slack, region)
            self.assertLessEqual(region["bounds"]["max"][axis], high[axis] + slack, region)

    # ------------------------------------------------------------ nothing changed

    def test_a_file_against_itself_is_identical(self):
        for name in ("same_file", "exported_twice", "mesh_same", "mesh_ascii"):
            with self.subTest(case=name):
                doc = self.docs[name]
                self.assertTrue(doc["identical"])
                self.assertTrue(doc["within_threshold"])
                self.assertEqual(doc["regions"], [])
                self.assertEqual(doc["max_difference_mm"], 0)
                self.assertIsNone(doc["offset_hint"])
                self.assertIn("\nIdentical.\n", doc["text"])

    def test_a_change_under_the_threshold_is_not_a_region_but_is_not_identical(self):
        doc = self.docs["raised_003"]
        self.assertTrue(doc["within_threshold"])
        self.assertFalse(doc["identical"])
        self.assertEqual(doc["regions"], [])
        self.assertNear(doc["largest_under_threshold_mm"], 0.03)
        self.assertNear(doc["volume_change_mm3"]["change"], 30 * 20 * 0.03)
        self.assertIn("No difference over 0.05 mm (largest 0.030 mm; volume +18.000 mm3).", doc["text"])
        fine = self.docs["raised_003_fine"]
        self.assertFalse(fine["within_threshold"])
        self.assertEqual(len(fine["regions"]), 1)
        self.assertNear(fine["max_difference_mm"], 0.03)

    # ------------------------------------------------------------ local changes

    def test_a_new_hole_is_one_removed_region_around_it(self):
        doc = self.docs["hole"]
        self.assertFalse(doc["within_threshold"])
        self.assertEqual(len(doc["regions"]), 1)
        region = doc["regions"][0]
        self.assertEqual(region["change"], "removed")
        self.assertInside(region, (2.5, -0.5, 0), (7.5, 4.5, 4))
        self.assertGreater(region["bounds"]["max"][0] - region["bounds"]["min"][0], 4.9)
        # Surface to surface, not the diameter: the old top face is at most a radius from the new wall.
        self.assertGreater(region["max_mm"], 2.0)
        self.assertLessEqual(region["max_mm"], 2.5)
        volume = doc["volume_change_mm3"]
        self.assertTrue(volume["exact"])
        self.assertNear(volume["change"], -math.pi * 2.5 ** 2 * 4, 0.002)
        self.assertIsNone(region["expected"])
        self.assertIsNone(doc["expected"])
        self.assertLess(max(doc["changed_area_percent"].values()), 10)

    def test_a_new_boss_is_one_added_region(self):
        doc = self.docs["boss"]
        self.assertEqual(len(doc["regions"]), 1)
        region = doc["regions"][0]
        self.assertEqual(region["change"], "added")
        self.assertInside(region, (-10.5, 0.5, 4), (-5.5, 5.5, 6))
        self.assertNear(doc["volume_change_mm3"]["change"], 50)
        self.assertNear(region["max_mm"], 2.0, 0.01)

    def test_a_face_moved_by_a_fifth_of_a_millimetre(self):
        doc = self.docs["raised_02"]
        self.assertEqual(len(doc["regions"]), 1)
        region = doc["regions"][0]
        self.assertEqual(region["change"], "added")
        self.assertNear(region["max_mm"], 0.2)
        self.assertNear(region["added_mm3_estimate"], 30 * 20 * 0.2, 12)
        self.assertEqual(region["removed_mm3_estimate"], 0)
        self.assertNear(doc["volume_change_mm3"]["change"], 120)
        self.assertEqual(doc["area_over_mm2"]["0.2"], 0)  # nothing moved by more than 0.2
        self.assertGreater(doc["area_over_mm2"]["0.1"], 590)

    def test_moving_one_point_of_a_curve_moves_the_curve_beyond_it(self):
        doc = self.docs["curve"]
        self.assertNear(doc["max_difference_mm"], 0.6, 0.1)
        reach = max(g["bounds"]["max"][0] for g in doc["regions"])
        self.assertGreater(reach, 20, "the curve changes past the next point, not only around the moved one")
        corner = self.docs["curve_corner"]
        self.assertGreater(corner["expected"]["outside"]["regions"], 0)
        self.assertGreater(corner["expected"]["outside"]["max_mm"], 0.05)
        self.assertGreater(corner["expected"]["inside"]["max_mm"], corner["expected"]["outside"]["max_mm"])
        self.assertIn("NOT expected:", corner["text"])
        whole = self.docs["curve_whole"]
        self.assertEqual(whole["expected"]["outside"], {"regions": 0, "max_mm": 0.0, "area_mm2": 0.0})
        self.assertIn("Nothing differs outside the expected box.", whole["text"])

    def test_one_solid_of_two_moved(self):
        doc = self.docs["two_lifted"]
        self.assertEqual(doc["before"]["solid_count"], 2)
        # The lifted block's new top and the gap under it; its walls in between still coincide.
        self.assertEqual(sorted(g["change"] for g in doc["regions"]), ["added", "removed"])
        for region in doc["regions"]:
            self.assertInside(region, (3, -5, 0), (13, 5, 6))
        self.assertNear(doc["max_difference_mm"], 1.0)
        self.assertNear(doc["volume_change_mm3"]["change"], 0)
        self.assertFalse(doc["identical"])

    # ------------------------------------------------------------ the expected box

    def test_expected_boxes_split_the_regions(self):
        self.assertEqual(self.runs["expected"]["code"], 0)
        inside = json.loads(self.runs["expected"]["out"])
        self.assertEqual(inside["expected"]["outside"]["regions"], 0)
        self.assertEqual(inside["expected"]["inside"]["regions"], 1)
        self.assertTrue(inside["regions"][0]["expected"])
        self.assertEqual(inside["expected"]["boxes"], [[2.0, -1.0, -1.0, 8.0, 5.0, 5.0]])
        # Differences outside every box: the exit code says so.
        self.assertEqual(self.runs["unexpected"]["code"], 4)
        elsewhere = json.loads(self.runs["unexpected"]["out"])
        self.assertEqual(elsewhere["expected"]["outside"]["regions"], 1)
        self.assertEqual(elsewhere["expected"]["inside"]["regions"], 0)
        self.assertFalse(elsewhere["regions"][0]["expected"])

    def test_a_difference_across_the_box_edge_is_cut_in_two(self):
        doc = self.docs["raised_02_half"]
        self.assertEqual(doc["expected"]["outside"]["regions"], 1)
        self.assertEqual(doc["expected"]["inside"]["regions"], 1)
        outside, inside = doc["regions"]
        self.assertFalse(outside["expected"])  # the unexpected ones come first
        self.assertTrue(inside["expected"])
        self.assertGreater(outside["bounds"]["min"][0], 0)
        self.assertLessEqual(inside["bounds"]["max"][0], 0)
        self.assertEqual([g["index"] for g in doc["regions"]], [1, 2])

    # ------------------------------------------------------------ parts that are not in one frame

    def test_a_part_moved_as_a_whole_gets_the_way_back(self):
        doc = self.docs["moved"]
        self.assertGreater(max(doc["changed_area_percent"].values()), 90)
        self.assertEqual(doc["offset_hint"], {"kind": "translation", "move_after_mm": [-3.0, 0.0, -5.0]})
        self.assertIn("Try --move-after -3 0 -5", doc["text"])
        self.assertNotIn("about", doc["text"].split("Try --move-after")[1], "no volume guesses for a moved part")
        back = self.docs["moved_back"]
        self.assertTrue(back["identical"])
        self.assertEqual(back["settings"]["move_after_mm"], [-3.0, 0.0, -5.0])
        self.assertIn("The after file was moved by (-3.00, 0.00, -5.00) before comparing.", back["text"])

    def test_a_part_turned_as_a_whole_is_said_to_be_turned(self):
        hint = self.docs["turned"]["offset_hint"]
        self.assertEqual(hint["kind"], "rotation")
        self.assertEqual(hint["size_before_mm"], [30.0, 20.0, 4.0])
        self.assertEqual(hint["size_after_mm"], [30.0, 4.0, 20.0])
        self.assertIn("the part looks turned", self.docs["turned"]["text"])

    def test_two_different_parts_are_compared_within_the_cap(self):
        doc = self.docs["other"]
        self.assertEqual(doc["offset_hint"], {"kind": "different"})
        self.assertTrue(any(g["approximate"] for g in doc["regions"]))
        self.assertTrue(any("not measured exactly" in note for note in doc["warnings"]))
        self.assertIn("(max is an upper bound)", doc["text"])
        self.assertIn("two different designs", doc["text"])
        # A capped distance is never too small: the cylinder's top is 26 mm above the plate.
        self.assertGreaterEqual(doc["max_difference_mm"], 26)

    # ------------------------------------------------------------ meshes

    def test_one_vertex_of_a_mesh_pulled_out(self):
        doc = self.docs["mesh_pulled"]
        self.assertEqual((doc["before"]["source"], doc["after"]["source"]), ("mesh", "mesh"))
        self.assertEqual(len(doc["regions"]), 1)
        region = doc["regions"][0]
        self.assertNear(region["max_mm"], 0.5)
        self.assertEqual(region["at"], [8.0, 12.0, 5.5])
        self.assertEqual(region["change"], "added")
        self.assertInside(region, (6, 10, 5), (10, 14, 5.5))
        volume = doc["volume_change_mm3"]
        self.assertFalse(volume["exact"])
        self.assertNear(volume["change"], 6 * 2 * 0.5 / 3)  # six 2 mm2 triangles meet at the vertex
        self.assertIn("from a mesh", doc["text"])
        self.assertIn("A mesh is compared as given", doc["text"])
        self.assertIn("a mesh's own facet error, which is counted as difference", doc["not_compared"])

    def test_an_open_mesh_is_compared_without_a_volume(self):
        doc = self.docs["mesh_open"]
        self.assertFalse(doc["after"]["closed"])
        self.assertGreater(doc["after"]["open_edges"], 0)
        self.assertIsNone(doc["after"]["volume_mm3"])
        self.assertIsNone(doc["volume_change_mm3"]["change"])
        self.assertTrue(any("the after mesh is not closed" in note for note in doc["warnings"]))
        self.assertIn("NOT closed", doc["text"])
        # The pulled vertex, and the missing triangle of the side wall.
        self.assertEqual(len(doc["regions"]), 2)
        self.assertIn(0.5, [g["max_mm"] for g in doc["regions"]])

    def test_added_and_removed_need_triangles_that_face_one_way(self):
        doc = self.docs["mesh_flipped"]
        self.assertEqual([g["change"] for g in doc["regions"]], ["unknown"])
        self.assertIsNone(doc["regions"][0]["added_mm3_estimate"])
        self.assertTrue(any("do not face one way" in note for note in doc["warnings"]))
        # All of them facing inward is still one way: the tool turns them round.
        self.assertEqual([g["change"] for g in self.docs["mesh_inside_out"]["regions"]], ["added"])

    def test_a_step_against_its_own_mesh(self):
        doc = self.docs["step_to_mesh"]
        self.assertEqual((doc["before"]["source"], doc["after"]["source"]), ("step", "mesh"))
        self.assertTrue(doc["within_threshold"])
        self.assertFalse(doc["identical"])
        self.assertLess(doc["largest_under_threshold_mm"], 0.03)
        self.assertFalse(doc["volume_change_mm3"]["exact"])
        self.assertLess(doc["volume_change_mm3"]["change"], 0)  # facets lie inside a cylinder
        # The facet error is real: a threshold under it reports it.
        fine = self.docs["step_to_mesh_fine"]
        self.assertFalse(fine["within_threshold"])
        self.assertGreater(fine["max_difference_mm"], 0.005)
        self.assertLessEqual(fine["max_difference_mm"], 0.0225)
        self.assertEqual(fine["warnings"], [], "every distance is exact, though most of the surface is over")

    # ------------------------------------------------------------ the report

    def test_text_lists_twelve_regions_and_counts_the_rest(self):
        doc = self.docs["bosses"]
        self.assertEqual(len(doc["regions"]), 14)
        self.assertEqual({g["change"] for g in doc["regions"]}, {"added"})
        listed = [line for line in doc["text"].splitlines() if " added " in line]
        self.assertEqual(len(listed), 12)
        self.assertIn("... 2 more, largest 0.500 mm (all of them are in the JSON)", doc["text"])
        self.assertIn("Differences over 0.05 mm: 14 regions, largest 0.500 mm", doc["text"])

    def test_the_report_says_what_it_did_not_compare(self):
        doc = self.docs["hole"]
        self.assertIn("differences of 0.05 mm or less", doc["not_compared"])
        self.assertTrue(any("compare_measurements.py" in line for line in doc["not_compared"]))
        self.assertIn("Not compared:", doc["text"])
        self.assertEqual(doc["settings"]["threshold_mm"], 0.05)
        self.assertEqual(doc["settings"]["tolerance_mm"], 0.01)
        self.assertEqual(doc["before"]["bounds"]["size"], [30.0, 20.0, 4.0])

    # ------------------------------------------------------------ the command line, called in the driver

    def test_files_that_cannot_be_compared_end_with_1(self):
        for name, said in (("missing", "file not found"), ("threemf", "cad threemf export part.3mf part.stl"),
                           ("empty", "cannot read"), ("other_suffix", "only STEP and STL files are compared")):
            with self.subTest(case=name):
                run = self.runs[name]
                self.assertEqual(run["code"], 1)
                self.assertEqual(run["out"], "")
                self.assertIn(said, run["err"])
        self.assertIn("nowhere.step", self.runs["missing"]["err"])
        self.assertIn("empty.stl", self.runs["empty"]["err"])

    def test_tolerance_must_be_half_the_threshold_or_less(self):
        run = self.runs["tolerance_too_coarse"]
        self.assertEqual(run["code"], 1)
        self.assertIn("more than half of --threshold 0.05", run["err"])
        self.assertIn("Use --tolerance 0.025 or less", run["err"])
        # No STEP is meshed for two STLs, so the tolerance does not matter there.
        self.assertEqual(self.runs["meshes_need_no_tolerance"]["code"], 0)

    def test_the_last_line_names_the_exit_code(self):
        for name, stream in (("saved", "out"), ("not_saved", "out"), ("missing", "err")):
            run = self.runs[name]
            self.assertTrue(run[stream].splitlines()[-1].startswith(f"exit code {run['code']}: "), run[stream][-300:])
        self.assertIn("not saved", self.runs["not_saved"]["out"].splitlines()[-1])
        for name in ("unexpected", "expected"):
            run = self.runs[name]
            self.assertEqual(json.loads(run["out"])["exit_code"], run["code"])  # nothing but JSON on stdout
        self.assertEqual((self.runs["unexpected"]["code"], self.runs["expected"]["code"]), (4, 0))

    def test_the_report_names_the_files_it_is_about(self):
        doc = json.loads(self.runs["unexpected"]["out"])
        for side, name in (("before", "plate.step"), ("after", "hole.step")):
            data = (self.folder / name).read_bytes()
            self.assertEqual(doc[side]["input_file"],
                             {"name": name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
            self.assertEqual(doc[side]["source"], "step")

    def test_bad_arguments_end_with_2(self):
        self.assertEqual(self.runs["zero_threshold"]["code"], 2)
        self.assertIn("--threshold must be greater than 0", self.runs["zero_threshold"]["err"])
        self.assertEqual(self.runs["one_file"]["code"], 2)

    def test_a_file_in_a_withdrawn_release_is_compared_with_a_reminder(self):
        run = self.runs["withdrawn"]
        self.assertEqual(run["code"], 0)
        doc = json.loads((self.folder / "withdrawn.json").read_text(encoding="utf-8"))
        self.assertEqual(len(doc["warnings"]), 1)
        self.assertIn("box_r001.stl", doc["warnings"][0])
        self.assertIn("作廢版本 r001", doc["warnings"][0])
        self.assertEqual(len(doc["regions"]), 1)
        self.assertIn("Note: 輸入檔 box_r001.stl 在作廢版本 r001", run["out"])

    def test_output_json_replaces_an_older_report(self):
        run = self.runs["saved"]
        self.assertEqual(run["code"], 0)
        saved = json.loads((self.folder / "kept.json").read_text(encoding="utf-8"))
        self.assertEqual(len(saved["regions"]), 1)
        self.assertEqual(saved["regions"][0]["change"], "added")
        self.assertIn("Differences over 0.05 mm: 1 region", run["out"])  # the text is still printed

    def test_a_report_that_cannot_be_saved_is_still_printed(self):
        run = self.runs["not_saved"]
        # The comparison was made and is shown; 1, not the 4 its unexpected region would give: there is no file.
        self.assertEqual(run["code"], 1)
        self.assertIn("NOT expected: 1 region, largest 0.500 mm", run["out"])
        self.assertIn("Not compared:", run["out"])
        self.assertIn("the comparison is printed, but its report was not saved", run["err"])
        self.assertIn("no-such-folder", run["err"])
        self.assertFalse((self.folder / "no-such-folder").exists())

    # ------------------------------------------------------------ the command line, through cad run

    def test_cad_run_from_another_folder_with_relative_paths(self):
        result = cad_run(TOOL, "plate.step", "hole.step", "--json", cwd=self.folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        doc = json.loads(result.stdout)
        self.assertEqual(len(doc["regions"]), 1)
        self.assertEqual(Path(doc["before"]["file"]), (self.folder / "plate.step").resolve())

    def test_cad_run_passes_the_exit_codes_on(self):
        unexpected = cad_run(TOOL, "plate.step", "hole.step", "--expect", -14, -9, -1, -10, -5, 5, cwd=self.folder)
        self.assertEqual(unexpected.returncode, 4, unexpected.stderr)
        self.assertIn("NOT expected: 1 region", unexpected.stdout)
        missing = cad_run(TOOL, "nowhere.step", "plate.step", cwd=self.folder)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("compare_shapes: file not found", missing.stderr)


if __name__ == "__main__":
    unittest.main()
