"""Tests for tools/measure_mesh.py on STL files written here with known geometry.

The tool uses the Python standard library only, so these need no cad. Run from the repository root:
    python -m unittest discover -s tests -p "test_measure_mesh.py" -v
"""

import contextlib
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "measure_mesh.py"
sys.path.insert(0, str(ROOT / "tools"))
import measure_mesh
from tools import print_settings


def box(size, origin=(0.0, 0.0, 0.0)):
    """The 12 triangles of an axis-aligned box, wound counter-clockwise seen from outside."""
    (x0, y0, z0), (dx, dy, dz) = origin, size
    x1, y1, z1 = x0 + dx, y0 + dy, z0 + dz
    p = {(i, j, k): (x, y, z) for i, x in enumerate((x0, x1)) for j, y in enumerate((y0, y1))
         for k, z in enumerate((z0, z1))}
    quads = [  # each listed counter-clockwise seen from outside
        ((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)),  # bottom, -Z
        ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)),  # top, +Z
        ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)),  # front, -Y
        ((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)),  # back, +Y
        ((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)),  # left, -X
        ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)),  # right, +X
    ]
    triangles = []
    for a, b, c, d in quads:
        triangles += [(p[a], p[b], p[c]), (p[a], p[c], p[d])]
    return triangles


def flipped(triangle):
    a, b, c = triangle
    return (a, c, b)


def write_binary(path, triangles, header=b"made by test_measure_mesh"):
    with open(path, "wb") as f:
        f.write(header.ljust(80, b"\0")[:80])
        f.write(struct.pack("<I", len(triangles)))
        for tri in triangles:
            f.write(struct.pack("<12fH", 0.0, 0.0, 0.0, *tri[0], *tri[1], *tri[2], 0))
    return path


def write_ascii(path, triangles, upper=False):
    lines = ["solid test"]
    for a, b, c in triangles:
        lines += ["  facet normal 0 0 0", "    outer loop"]
        lines += ["      vertex {:.6f} {:.6f} {:.6f}".format(*v) for v in (a, b, c)]
        lines += ["    endloop", "  endfacet"]
    lines.append("endsolid test")
    text = "\n".join(lines) + "\n"
    Path(path).write_text(text.upper() if upper else text, encoding="ascii")
    return path


class MeasureMeshTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def run_tool(self, *args):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, text=True,
                              encoding="utf-8", env=env, timeout=60)

    def measure(self, path, *args):
        result = self.run_tool(path, "--json", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def assert_closed_box(self, data, size, volume):
        self.assertEqual(data["bounds"]["size"], list(size))
        self.assertEqual(data["volume_mm3"], volume)
        self.assertEqual(data["solid_count"], 1)
        self.assertTrue(data["watertight"])
        self.assertTrue(data["winding_consistent"])
        self.assertTrue(data["valid"])

    # ------------------------------------------------------------ reading

    def test_binary_box(self):
        data = self.measure(write_binary(self.folder / "box.stl", box((30, 20, 4))))
        self.assert_closed_box(data, (30.0, 20.0, 4.0), 2400.0)
        self.assertEqual(data["file"], str((self.folder / "box.stl").resolve()))
        self.assertEqual((data["source"], data["format"], data["units"]), ("mesh", "stl-binary", "mm"))
        self.assertEqual((data["triangles"], data["vertices"], data["degenerate_triangles"]), (12, 8, 0))
        self.assertEqual(data["normals"], "outward")
        self.assertIsNone(data["unit_hint"])
        self.assertTrue(data["not_measured"])
        shell, = data["solids"]
        self.assertEqual(shell["index"], 0)
        self.assertEqual(shell["triangles"], 12)
        self.assertEqual(shell["volume_mm3"], 2400.0)
        self.assertTrue(shell["valid"])

    def test_ascii_box_matches_binary(self):
        binary = self.measure(write_binary(self.folder / "b.stl", box((30, 20, 4))))
        ascii_ = self.measure(write_ascii(self.folder / "a.stl", box((30, 20, 4))))
        self.assertEqual(ascii_["format"], "stl-ascii")
        for key in ("bounds", "volume_mm3", "triangles", "vertices", "solid_count", "valid", "normals"):
            self.assertEqual(ascii_[key], binary[key], key)

    def test_ascii_upper_case_keywords_and_suffix(self):
        data = self.measure(write_ascii(self.folder / "UPPER.STL", box((30, 20, 4)), upper=True))
        self.assertEqual(data["format"], "stl-ascii")
        self.assert_closed_box(data, (30.0, 20.0, 4.0), 2400.0)

    def test_binary_with_solid_header_is_binary(self):
        path = write_binary(self.folder / "solid.stl", box((30, 20, 4)), header=b"solid exported by some tool")
        data = self.measure(path)
        self.assertEqual(data["format"], "stl-binary")
        self.assert_closed_box(data, (30.0, 20.0, 4.0), 2400.0)

    # ------------------------------------------------------------ geometry

    def test_translated_box_bounds(self):
        data = self.measure(write_binary(self.folder / "moved.stl", box((10, 10, 10), origin=(100, -50, 7))))
        self.assertEqual(data["bounds"]["min"], [100.0, -50.0, 7.0])
        self.assertEqual(data["bounds"]["max"], [110.0, -40.0, 17.0])
        self.assertEqual(data["volume_mm3"], 1000.0)

    def test_two_boxes_are_two_shells_in_order(self):
        far, near = box((5, 5, 5), origin=(20, 0, 0)), box((10, 4, 2))
        data = self.measure(write_binary(self.folder / "two.stl", far + near))
        self.assertEqual(data["solid_count"], 2)
        self.assertEqual(data["volume_mm3"], 80.0 + 125.0)
        first, second = data["solids"]
        self.assertEqual((first["index"], first["bounds"]["min"], first["volume_mm3"]), (0, [0.0, 0.0, 0.0], 80.0))
        self.assertEqual(first["bounds"]["size"], [10.0, 4.0, 2.0])
        self.assertEqual((second["index"], second["bounds"]["min"], second["volume_mm3"]),
                         (1, [20.0, 0.0, 0.0], 125.0))
        again = self.measure(write_binary(self.folder / "two_swapped.stl", near + far))
        self.assertEqual(again["solids"], data["solids"])
        text = self.run_tool(self.folder / "two.stl").stdout
        self.assertIn("2 shells", text)
        self.assertIn("  shell 1:", text)

    def test_open_box(self):
        path = write_binary(self.folder / "open.stl", box((30, 20, 4))[1:])
        data = self.measure(path)
        self.assertFalse(data["watertight"])
        self.assertFalse(data["valid"])
        self.assertIsNone(data["volume_mm3"])
        self.assertIsNone(data["normals"])
        self.assertIsNone(data["solids"][0]["volume_mm3"])
        self.assertEqual(data["bounds"]["size"], [30.0, 20.0, 4.0])
        text = self.run_tool(path).stdout
        self.assertIn("NOT watertight (3 open edges)", text)
        self.assertEqual((data["open_edges"], data["nonmanifold_edges"]), (3, 0))
        self.assertIn("volume not measured (the mesh is not closed)", text)

    def test_boxes_touching_along_an_edge_are_closed(self):
        # Downloaded files often hold bodies that touch: merged vertices make them share an edge,
        # used by four triangles. That is not a hole, and the volume is still the sum.
        touching = box((10, 10, 5)) + box((10, 10, 5), origin=(10, 10, 0))
        path = write_binary(self.folder / "touching.stl", touching)
        data = self.measure(path)
        self.assertTrue(data["watertight"])
        self.assertTrue(data["winding_consistent"])
        self.assertTrue(data["valid"])
        self.assertEqual((data["open_edges"], data["nonmanifold_edges"]), (0, 1))
        self.assertEqual(data["solid_count"], 1)  # joined through the shared edge
        self.assertEqual(data["volume_mm3"], 1000.0)
        self.assertEqual(data["normals"], "outward")
        text = self.run_tool(path).stdout
        self.assertIn("1 shell, watertight, 1 edges shared by more than two triangles (bodies that touch)", text)
        self.assertNotIn("NOT watertight", text)

    def test_edge_used_three_times_is_open(self):
        # A stray triangle hung on a box's edge: that edge is used three times, its other two once.
        fin = [((0.0, 0.0, 0.0), (30.0, 0.0, 0.0), (15.0, -5.0, 0.0))]
        data = self.measure(write_binary(self.folder / "fin.stl", box((30, 20, 4)) + fin))
        self.assertFalse(data["watertight"])
        self.assertEqual((data["open_edges"], data["nonmanifold_edges"]), (3, 1))
        self.assertIsNone(data["volume_mm3"])
        # Where to look for the hole: the box around the open edges (the fin's two free edges and the
        # box edge it hangs on).
        self.assertEqual(data["open_edges_bounds"],
                         {"min": [0.0, -5.0, 0.0], "max": [30.0, 0.0, 0.0], "size": [30.0, 5.0, 0.0]})
        text = self.run_tool(self.folder / "fin.stl").stdout
        self.assertIn("Open edges lie within min (0.000, -5.000, 0.000) max (30.000, 0.000, 0.000)", text)

    def test_closed_box_has_no_shared_or_open_edges(self):
        data = self.measure(write_binary(self.folder / "plain.stl", box((30, 20, 4))))
        self.assertEqual((data["open_edges"], data["nonmanifold_edges"]), (0, 0))
        self.assertEqual(data["solids"][0]["nonmanifold_edges"], 0)
        self.assertIsNone(data["open_edges_bounds"])
        self.assertNotIn("Open edges", self.run_tool(self.folder / "plain.stl").stdout)

    def test_one_flipped_triangle(self):
        triangles = box((30, 20, 4))
        triangles[5] = flipped(triangles[5])
        data = self.measure(write_binary(self.folder / "flip1.stl", triangles))
        self.assertTrue(data["watertight"])
        self.assertFalse(data["winding_consistent"])
        self.assertFalse(data["valid"])
        self.assertIsNone(data["volume_mm3"])
        self.assertIn("inconsistent winding", self.run_tool(self.folder / "flip1.stl").stdout)

    def test_all_flipped_is_inward(self):
        data = self.measure(write_binary(self.folder / "inward.stl", [flipped(t) for t in box((30, 20, 4))]))
        self.assert_closed_box(data, (30.0, 20.0, 4.0), 2400.0)
        self.assertEqual(data["normals"], "inward")

    def test_degenerate_triangle_ignored(self):
        triangles = box((30, 20, 4)) + [((0, 0, 0), (0, 0, 0), (30, 20, 4))]
        path = write_binary(self.folder / "degenerate.stl", triangles)
        data = self.measure(path)
        self.assertEqual((data["triangles"], data["degenerate_triangles"]), (13, 1))
        self.assert_closed_box(data, (30.0, 20.0, 4.0), 2400.0)
        self.assertEqual(data["solids"][0]["triangles"], 12)
        self.assertIn("1 degenerate triangles ignored", self.run_tool(path).stdout)

    # ------------------------------------------------------------ units

    def test_inches(self):
        data = self.measure(write_binary(self.folder / "inch.stl", box((1, 1, 1))), "--units", "in")
        self.assertEqual(data["units"], "in")
        self.assertEqual(data["bounds"]["size"], [25.4, 25.4, 25.4])
        self.assertEqual(data["volume_mm3"], 16387.064)

    def test_metres(self):
        data = self.measure(write_binary(self.folder / "m.stl", box((0.06, 0.022, 0.012))), "--units", "m")
        self.assertEqual(data["bounds"]["size"], [60.0, 22.0, 12.0])
        self.assertAlmostEqual(data["volume_mm3"], 15840.0, delta=0.01)
        self.assertIsNone(data["unit_hint"])

    def test_unit_hint(self):
        path = write_binary(self.folder / "tiny.stl", box((0.06, 0.022, 0.012)))
        data = self.measure(path)
        self.assertEqual(data["unit_hint"], "largest dimension 0.060 mm: check the file's units (--units)")
        self.assertIn("check the file's units", self.run_tool(path).stdout)
        big = self.measure(write_binary(self.folder / "big.stl", box((2500, 10, 10))))
        self.assertIn("2500.000 mm", big["unit_hint"])

    # ------------------------------------------------------------ output

    def test_text_output(self):
        path = write_binary(self.folder / "box.stl", box((30, 20, 4)))
        lines = self.run_tool(path).stdout.splitlines()
        self.assertEqual(lines[0], str(path.resolve()))
        self.assertEqual(lines[1], "STL (binary), units mm; 12 triangles, 8 vertices")
        self.assertEqual(lines[2], "1 shell, watertight; size 30.000 x 20.000 x 4.000 mm; volume 2400.000 mm3")
        self.assertTrue(lines[-1].startswith("Not measured on a mesh:"))

    def test_output_json_matches_and_refuses_overwrite(self):
        path = write_binary(self.folder / "box.stl", box((30, 20, 4)))
        report = self.folder / "report.json"
        result = self.run_tool(path, "--json", "--output-json", report)
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = report.read_text(encoding="utf-8")
        self.assertTrue(saved.endswith("}\n"))
        self.assertEqual(json.loads(saved), json.loads(result.stdout))
        self.assertEqual(json.loads(saved)["input_file"], {
            "name": "box.stl", "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size})
        self.assertEqual(json.loads(saved)["source"], "mesh")  # compare_measurements.py tells the kinds apart by it
        again = self.run_tool(path, "--output-json", report)
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("measure_mesh: cannot save measurements", again.stderr)
        self.assertEqual(report.read_text(encoding="utf-8"), saved)
        missing = self.run_tool(path, "--output-json", self.folder / "no" / "such" / "r.json")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("measure_mesh: cannot save measurements", missing.stderr)
        # Refused before measuring: said even for a mesh that cannot be read.
        self.assertIn("still holds the earlier result", again.stderr)
        broken = self.folder / "broken.stl"
        broken.write_bytes(b"")
        self.assertIn("cannot save measurements", self.run_tool(broken, "--output-json", report).stderr)

    def test_report_is_consumed_by_print_settings(self):
        report = self.folder / "mesh-readback.json"
        mesh = write_binary(self.folder / "hook.stl", box((60, 22, 12)))
        result = self.run_tool(mesh, "--output-json", report)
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

    def test_measure_function_directly(self):
        data = measure_mesh.measure(write_ascii(self.folder / "a.stl", box((2, 3, 4))), "cm")
        self.assertEqual(data["bounds"]["size"], [20.0, 30.0, 40.0])
        self.assertEqual(data["volume_mm3"], 24000.0)

    # ------------------------------------------------------------ errors

    def assert_fails(self, path, *needles):
        result = self.run_tool(path)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("measure_mesh:", result.stderr)
        for needle in needles:
            self.assertIn(needle, result.stderr)

    def test_missing_file(self):
        self.assert_fails(self.folder / "nothing.stl", "file not found")

    def test_3mf(self):
        path = self.folder / "hook.3mf"
        path.write_bytes(b"PK")
        self.assert_fails(path, "cad threemf export")

    def test_obj(self):
        path = self.folder / "hook.obj"
        path.write_text("v 0 0 0\n", encoding="ascii")
        self.assert_fails(path, "only STL files are read")

    def test_empty_stl(self):
        path = self.folder / "empty.stl"
        path.write_bytes(b"")
        self.assert_fails(path, "cannot measure")

    def test_truncated_binary(self):
        path = write_binary(self.folder / "cut.stl", box((30, 20, 4)))
        path.write_bytes(path.read_bytes()[:-20])
        self.assert_fails(path, "cannot measure")

    def test_ascii_with_four_vertices(self):
        path = self.folder / "four.stl"
        path.write_text("solid x\n" + "vertex 0 0 0\n" * 4 + "endsolid x\n", encoding="ascii")
        self.assert_fails(path, "cannot measure")

    def test_ascii_with_bad_number(self):
        path = self.folder / "bad.stl"
        path.write_text("solid x\nvertex 0 0 0\nvertex 1 0 zero\nvertex 0 1 0\nendsolid x\n", encoding="ascii")
        self.assert_fails(path, "cannot measure")


if __name__ == "__main__":
    unittest.main()
