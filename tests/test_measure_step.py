"""Tests for tools/measure_step.py, run through `cad run ... --json` as an agent would.

Skips when cad is not on PATH or the cad server is not running. Run from the repository root:
    python -m unittest discover -s tests -p "test_measure_step.py" -v

With REBUILT_CLIP_STEP set, also check that export and require a working cad server.
"""

import contextlib
import hashlib
import io
import json
import os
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
from tools import print_settings

TOOL = ROOT / "tools" / "measure_step.py"
EXAMPLE = ROOT / "examples" / "desk-cable-clip" / "releases" / "r001" / "desk-cable-clip_r001.step"
CAD = shutil.which("cad")
REBUILT_CLIP = os.environ.get("REBUILT_CLIP_STEP")

# Planted parts with known geometry, so the checker is shown to report what is really there.
FIXTURES = textwrap.dedent("""
    import sys
    from pathlib import Path
    import build123d as bd
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    out = Path(sys.argv[1])
    # Setup plate with the wrong bore: 5 mm instead of 6 mm.
    bd.export_step(bd.Box(30, 20, 4) - bd.Cylinder(2.5, 6), str(out / "plate_hole5.step"))
    # A block with only rounded edges: fillets, no holes.
    block = bd.Box(20, 20, 10)
    bd.export_step(bd.fillet(block.edges(), 2), str(out / "fillets_only.step"))
    # A base with a 6 mm pin standing 10 mm on top.
    pin = bd.Box(20, 20, 4) + bd.Cylinder(3, 10, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)).moved(
        bd.Location((0, 0, 2)))
    bd.export_step(pin, str(out / "pin.step"))
    # A half-round notch on an edge: concave, half a turn, not a hole.
    bd.export_step(bd.Box(20, 20, 4) - bd.Cylinder(3, 6).moved(bd.Location((10, 0, 0))), str(out / "notch.step"))
    # Two separate blocks 1.5 mm apart along X.
    a = bd.Box(10, 10, 5).moved(bd.Location((-5.75, 0, 0)))
    b = bd.Box(10, 10, 5).moved(bd.Location((5.75, 0, 0)))
    bd.export_step(bd.Compound([a, b]), str(out / "two_blocks.step"))
    # An open 4 mm slot in one solid; the same empty space can import differently in an assembly.
    slot = bd.Box(4, 12, 6).moved(bd.Location((0, 0, 2)))
    bd.export_step(bd.Box(12, 10, 8) - slot, str(out / "slotted_block.step"))
    # Two 3 mm plates, each with its own 4 mm bore. Keep their STEP solids separate.
    on_bed = (bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)
    lower = bd.Box(12, 12, 3, align=on_bed) - bd.Cylinder(2, 8)
    upper = lower.moved(bd.Location((0, 0, 3)))
    blind = (bd.Box(12, 12, 4, align=on_bed) - bd.Cylinder(2, 6)).moved(bd.Location((0, 0, 3)))
    peg = bd.Cylinder(0.3, 2).moved(bd.Location((1, 0, 3)))
    stacks = {
        "stacked": [lower, upper],
        "offset": [lower, upper.moved(bd.Location((1, 0, 0)))],
        "separated": [lower, upper.moved(bd.Location((0, 0, 0.0004)))],
        "blind": [lower, blind],
        "plugged": [lower, upper, peg],
    }
    for name, parts in stacks.items():
        bd.export_step(bd.Compound(parts), str(out / (name + ".step")))
    thin_lid = (bd.Box(12, 12, 2, align=on_bed) - bd.Cylinder(2, 8)).moved(bd.Location((0, 0, 3)))
    tilted = bd.Compound(children=[lower, thin_lid]).moved(bd.Location((18, -7, 40), (21, 32, 44)))
    bd.export_step(tilted, str(out / "tilted.step"))
    # A 6 mm bore cut as two half cylinders without merging, so the kernel keeps it in several patches.
    plate = bd.Box(30, 20, 4).wrapped
    for keep in (bd.Keep.BOTTOM, bd.Keep.TOP):
        plate = BRepAlgoAPI_Cut(plate, bd.split(bd.Cylinder(3, 6), bd.Plane.YZ, keep=keep).wrapped).Shape()
    plate = bd.Shape.cast(plate).solids()[0]
    assert len(plate.faces().filter_by(bd.GeomType.CYLINDER)) > 1
    bd.export_step(plate, str(out / "split_bore.step"))
    # A 10 mm round post under a wavy free-form surface, bottom at z = -15. The kernel's box reaches more
    # than 1 mm above the trimmed top, whose real height is measured here as a distance to a plane.
    import json, math
    spots = [i - 12 for i in range(25)]
    waves = bd.Face.make_surface_from_array_of_points([[
        bd.Vector(x, y, 0.02 * (x * x + y * y) + math.sin(x / 3) * math.cos(y / 3)) for y in spots] for x in spots])
    under = bd.Solid.extrude(waves, bd.Vector(0, 0, -40))
    post = (under & bd.Cylinder(5, 30).moved(bd.Location((5, 5, 0)))).solids()[0]
    top = 100 - post.distance_to(bd.Face.make_rect(200, 200, bd.Plane(origin=(0, 0, 100))))
    (out / "wavy.json").write_text(json.dumps({"top": top, "kernel_top": post.bounding_box().max.Z}))
    bd.export_step(post, str(out / "wavy.step"))
    # The same post beside a 5 mm peg, top at z = 3, that no mesh should round down.
    peg5 = bd.Cylinder(2.5, 6).moved(bd.Location((5, 20, 0)))
    bd.export_step(bd.Compound([post, peg5]), str(out / "wavy_and_peg.step"))
    # The same surface cut square, where the kernel's box is right.
    bd.export_step((under & bd.Box(20, 20, 30)).solids()[0], str(out / "wavy_square.step"))
    # A 20 mm block with a step 0.03 mm deep across its top: one face 0.03 mm wide. Beside it a plain
    # block, and one with eight such faces.
    sliver = bd.Box(20, 20, 10) - bd.Box(10, 20, 10).moved(bd.Location((10, 0, 9.97)))
    ridged = bd.Box(20, 20, 10)
    for k in range(4):
        ridged -= bd.Box(2, 20, 10).moved(bd.Location((-7.5 + 5 * k, 0, 9.96)))
    bd.export_step(bd.Compound([sliver, bd.Box(5, 5, 5).moved(bd.Location((40, 0, 0))),
                                ridged.moved(bd.Location((80, 0, 0)))]), str(out / "slivers.step"))
    # A STEP with a face but no solid.
    bd.export_step(bd.Face.make_rect(10, 10), str(out / "face_only.step"))
""")


def run_tool(step, *extra, cwd=None):
    return subprocess.run([CAD, "run", str(TOOL), str(step), *extra], cwd=cwd or ROOT,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)


def measure(step):
    result = run_tool(step, "--json")
    if result.returncode != 0:
        raise AssertionError(f"measure_step failed on {step}:\n{result.stdout}\n{result.stderr}")
    return json.loads(result.stdout)


def of_kind(data, kind):
    return [f for f in data["cylinders"] if f["kind"] == kind]


class MeasureStepTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            if not CAD or not server_running(CAD):
                raise RuntimeError("needs cad on PATH and a running cad server (cad server start)")
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            if REBUILT_CLIP:
                raise
            raise unittest.SkipTest(str(error)) from error
        cls.temp = tempfile.TemporaryDirectory(prefix="measure-step-test-")
        cls.folder = Path(cls.temp.name)
        script = cls.folder / "fixtures.py"
        script.write_text(FIXTURES, encoding="utf-8")
        for command in ([script, cls.folder], [ROOT / "tools" / "setup_plate.py", cls.folder / "setup.step"]):
            result = subprocess.run([CAD, "run", *map(str, command)], cwd=cls.folder, capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", timeout=600)
            if result.returncode != 0:
                cls.temp.cleanup()
                raise RuntimeError(f"building test parts failed:\n{result.stdout}\n{result.stderr}")

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def assertNear(self, value, expected, tol=0.001):
        self.assertAlmostEqual(value, expected, delta=tol)

    def test_example_clip(self):
        paths = [EXAMPLE]
        if REBUILT_CLIP:
            paths.append(Path(REBUILT_CLIP).resolve())
        for path in paths:
            with self.subTest(step=str(path)):
                self.assert_example_clip(measure(path))

    def assert_example_clip(self, data):
        self.assertEqual(data["solid_count"], 1)
        self.assertTrue(data["valid"])
        for value, expected in zip(data["bounds"]["size"], (60, 22, 12)):
            self.assertNear(value, expected)
        channels = of_kind(data, "channel")
        self.assertEqual(len(channels), 3)
        self.assertEqual(sorted(c["center"][0] for c in channels), [-18.0, 0.0, 18.0])
        for c in channels:
            self.assertEqual(c["axis"], "Y")
            self.assertNear(c["diameter"], 5.4)
            self.assertNear(c["center"][2], 5.7)
            self.assertTrue(c["concave"])
            self.assertTrue(0.5 < c["turn_fraction"] < 1)
        # Edge fillets are listed as fillets, never as holes, channels or arcs.
        self.assertEqual([f for f in data["cylinders"] if f["kind"] != "channel"], [])
        radii = {f["radius"]: f["count"] for f in data["fillets"]}
        self.assertEqual(set(radii), {1.5, 3.0})
        self.assertEqual(radii[3.0], 4)
        gaps = [g for g in data["gaps"] if g["axis"] == "X"]
        self.assertEqual(len(gaps), 3)
        self.assertEqual(sorted(g["center"][0] for g in gaps), [-18.0, 0.0, 18.0])
        for g in gaps:
            self.assertNear(g["width"], 4.0)
        self.assertNear(data["volume_mm3"], 12994.8, 0.1)

    def test_human_output_from_another_folder(self):
        relative = EXAMPLE.relative_to(ROOT / "examples" / "desk-cable-clip")
        result = run_tool(relative, cwd=ROOT / "examples" / "desk-cable-clip")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("3 x channel ⌀5.400 along Y", result.stdout)
        self.assertIn("3 x 4.000 across X", result.stdout)
        # The wall line covers flat parallel faces only and must not read as the part's minimum wall.
        self.assertIn("Thinnest material between flat parallel faces: ", result.stdout)
        self.assertIn("(curved and sloped walls not measured; for minimum wall see cad model dfm)", result.stdout)
        self.assertNotIn("Min wall", result.stdout)

    def test_delivery_readback_is_consumed_by_print_settings(self):
        report = self.folder / "clip-readback.json"
        result = run_tool(EXAMPLE, "--output-json", str(report))
        self.assertEqual(result.returncode, 0, result.stderr)
        config = self.folder / "config"
        config.mkdir()
        for filename in ("workshop.json", "printer-catalog.json"):
            shutil.copy(ROOT / "config" / filename, config)
        (config / "workshop.local.json").write_text(
            json.dumps({"default_printer": "desk", "printers": {"desk": {"model": "bambu-a1"}}}), encoding="utf-8")
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = print_settings.main(["--measurements", str(report), "--json"], root=self.folder)
        self.assertEqual(code, 0)
        check, = json.loads(stream.getvalue())["size_checks"]
        self.assertEqual(check["size_mm"], [60, 22, 12])
        self.assertEqual(check["status"], "within")

    def test_setup_plate(self):
        data = measure(self.folder / "setup.step")
        for value, expected in zip(data["bounds"]["size"], (30, 20, 4)):
            self.assertNear(value, expected)
        holes = of_kind(data, "hole")
        self.assertEqual(len(holes), 1)
        self.assertEqual(holes[0]["axis"], "Z")
        self.assertNear(holes[0]["diameter"], 6.0)
        self.assertNear(holes[0]["length"], 4.0)
        self.assertEqual(len(data["cylinders"]), 1)

    def test_planted_wrong_hole_size(self):
        holes = of_kind(measure(self.folder / "plate_hole5.step"), "hole")
        self.assertEqual([h["diameter"] for h in holes], [5.0])

    def test_bore_in_several_patches_is_one_hole(self):
        holes = of_kind(measure(self.folder / "split_bore.step"), "hole")
        self.assertEqual([(h["diameter"], h["turn_fraction"]) for h in holes], [(6.0, 1.0)])
        self.assertGreater(holes[0]["faces"], 1)

    def test_planted_fillets_only(self):
        data = measure(self.folder / "fillets_only.step")
        self.assertEqual(data["cylinders"], [])
        self.assertEqual([(f["radius"], f["concave"], f["count"]) for f in data["fillets"]], [(2.0, False, 12)])

    def test_planted_pin(self):
        data = measure(self.folder / "pin.step")
        self.assertEqual(of_kind(data, "hole"), [])
        bosses = of_kind(data, "boss")
        self.assertEqual(len(bosses), 1)
        self.assertFalse(bosses[0]["concave"])
        self.assertNear(bosses[0]["diameter"], 6.0)
        self.assertNear(bosses[0]["length"], 10.0)

    def test_planted_edge_notch(self):
        data = measure(self.folder / "notch.step")
        self.assertEqual([(f["kind"], f["concave"], f["sweep_deg"]) for f in data["cylinders"]], [("arc", True, 180.0)])

    def test_two_solids_and_gap_between(self):
        data = measure(self.folder / "two_blocks.step")
        self.assertEqual(data["solid_count"], 2)
        self.assertEqual(len(data["solids"]), 2)
        for solid in data["solids"]:
            self.assertNear(solid["volume_mm3"], 500.0)
        self.assertEqual([(g["width"], g["axis"]) for g in data["gaps"]], [(1.5, "X")])
        self.assertNear(data["walls"]["min_thickness"], 5.0)

    def test_gap_within_single_solid(self):
        data = measure(self.folder / "slotted_block.step")
        self.assertEqual(data["solid_count"], 1)
        self.assertEqual([(g["width"], g["axis"]) for g in data["gaps"]], [(4.0, "X")])

    def test_stacked_plates_have_two_holes_and_one_passage(self):
        step = self.folder / "stacked.step"
        data = measure(step)
        holes = sorted(of_kind(data, "hole"), key=lambda h: h["center"][2])
        self.assertEqual([(h["diameter"], h["length"], h["center"][2]) for h in holes],
                         [(4.0, 3.0, 1.5), (4.0, 3.0, 4.5)])
        owners = [h["solid_index"] for h in holes]
        self.assertEqual(set(owners), {0, 1})
        for hole in holes:
            solid = data["solids"][hole["solid_index"]]
            self.assertNear(solid["bounds"]["min"][2], hole["center"][2] - 1.5)
        self.assertEqual(data["assembly_bores"], [{
            "solid_indices": owners, "diameter": 4.0, "length": 6.0, "center": [0.0, 0.0, 3.0],
            "axis": "Z", "direction": [0.0, 0.0, 1.0],
        }])
        result = run_tool(step)
        self.assertEqual(result.returncode, 0, result.stderr)
        for index in owners:
            self.assertIn(f"solid {index}: 1 x hole ⌀4.000 along Z, length 3.000", result.stdout)
        self.assertIn(f"solids {owners[0]}, {owners[1]}: ⌀4.000 along Z, length 6.000", result.stdout)

    def test_assembly_bore_requires_contact_alignment_and_clearance(self):
        for name in ("offset", "separated", "blind", "plugged"):
            with self.subTest(name=name):
                data = measure(self.folder / (name + ".step"))
                self.assertEqual(len({h["solid_index"] for h in of_kind(data, "hole")}), 2)
                self.assertEqual(data["assembly_bores"], [])

    def test_tilted_stack_with_unequal_plate_thickness(self):
        data = measure(self.folder / "tilted.step")
        holes = sorted(of_kind(data, "hole"), key=lambda h: h["length"])
        self.assertEqual([h["length"] for h in holes], [2.0, 3.0])
        passage, = data["assembly_bores"]
        self.assertEqual(set(passage["solid_indices"]), {h["solid_index"] for h in holes})
        self.assertEqual(passage["length"], 5.0)
        self.assertEqual(passage["diameter"], 4.0)
        self.assertEqual(passage["direction"], holes[0]["direction"])

    def test_trimmed_free_form_surface_has_its_real_size(self):
        step = self.folder / "wavy.step"
        real = json.loads((self.folder / "wavy.json").read_text(encoding="utf-8"))
        self.assertGreater(real["kernel_top"], real["top"] + 1)  # else this part no longer shows the fault
        data = measure(step)
        for box in (data["bounds"], data["solids"][0]["bounds"]):
            for value, expected in zip(box["min"] + box["max"][:2], (0, 0, -15, 10, 10)):
                self.assertNear(value, expected)
            self.assertNear(box["max"][2], real["top"], 0.02)
            self.assertNear(box["size"][2], real["top"] + 15, 0.02)
        overall, solid = data["mesh_bounds"]["items"]
        self.assertEqual((overall["solid_index"], solid["solid_index"]), (None, 0))
        self.assertEqual([side["side"] for side in overall["sides"]], ["Z max"])
        self.assertNear(overall["sides"][0]["kernel"], real["kernel_top"])
        self.assertEqual(overall["sides"][0]["mesh"], data["bounds"]["max"][2])
        text = run_tool(step).stdout
        self.assertIn("Size read from a 0.01 mm mesh where free-form surfaces make the kernel's box too large", text)
        self.assertEqual(text.count("Z max"), 1)

    def test_only_the_wrong_side_is_read_from_the_mesh(self):
        data = measure(self.folder / "wavy_and_peg.step")
        self.assertNear(data["bounds"]["max"][2], 3)  # the peg is the highest
        self.assertNear(data["bounds"]["max"][1], 22.5)
        peg, post = sorted(data["solids"], key=lambda s: s["volume_mm3"])
        self.assertEqual(peg["bounds"]["size"], [5.0, 5.0, 6.0])
        real = json.loads((self.folder / "wavy.json").read_text(encoding="utf-8"))
        self.assertNear(post["bounds"]["max"][2], real["top"], 0.02)
        self.assertEqual([item["solid_index"] for item in data["mesh_bounds"]["items"]], [None, post["index"]])

    def test_box_that_needs_no_mesh_is_kept(self):
        for name in ("wavy_square", "pin", "plate_hole5", "fillets_only"):
            with self.subTest(name=name):
                self.assertIsNone(measure(self.folder / (name + ".step"))["mesh_bounds"])
        plain = run_tool(self.folder / "pin.step").stdout
        self.assertNotIn("Size read from", plain)
        self.assertNotIn("narrower than", plain)

    def test_narrow_faces_are_a_reminder(self):
        narrow = measure(self.folder / "slivers.step")["narrow_faces"]
        self.assertEqual(narrow["count"], 9)
        one, many = sorted(narrow["solids"], key=lambda solid: solid["count"])  # the plain block is not listed
        self.assertEqual((one["count"], many["count"], len(many["items"])), (1, 8, 5))
        item, = one["items"]
        self.assertNear(item["width"], 0.03)
        self.assertNear(item["area"], 0.6)
        self.assertEqual(item["surface"], "PLANE")
        result = run_tool(self.folder / "slivers.step")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("9 face(s) narrower than 0.05 mm", result.stdout)
        self.assertIn("... +3 more", result.stdout)

    def test_the_output_file_is_checked_before_measuring(self):
        step = self.folder / "pin.step"
        report = self.folder / "pin.json"
        result = run_tool(step, "--output-json", report)
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = report.read_bytes()
        self.assertEqual(json.loads(saved)["input_file"], {
            "name": "pin.step", "sha256": hashlib.sha256(step.read_bytes()).hexdigest(), "bytes": step.stat().st_size})
        self.assertNotIn("source", json.loads(saved))
        # The second input cannot be measured: the message is about the output all the same.
        for target in (report, self.folder / "no" / "such.json"):
            again = run_tool(self.folder / "face_only.step", "--output-json", target)
            self.assertNotEqual(again.returncode, 0)
            self.assertIn("cannot save measurements", again.stderr)
        self.assertEqual(report.read_bytes(), saved)

    def test_errors_exit_nonzero(self):
        not_step = self.folder / "not_a_step.step"
        not_step.write_text("hello\n", encoding="utf-8")
        for path, words in ((self.folder / "missing.step", "not found"), (not_step, "cannot measure"),
                            (self.folder / "face_only.step", "no solid")):
            result = run_tool(path)
            self.assertNotEqual(result.returncode, 0, path)
            self.assertIn(words, result.stderr)


if __name__ == "__main__":
    unittest.main()
