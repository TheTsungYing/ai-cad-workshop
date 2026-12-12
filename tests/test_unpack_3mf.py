"""Tests for tools/unpack_3mf.py on 3MF files built here from XML with known geometry.

The tool uses the Python standard library only, so these need no cad. Run from the repository root:
    python -m unittest discover -s tests -p "test_unpack_3mf.py" -v
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "unpack_3mf.py"
sys.path.insert(0, str(ROOT / "tools"))
from measure_mesh import measure  # noqa: E402

CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
PROD = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
ROTATE_Y = "0 0 -1 0 1 0 1 0 0"  # x' = z, z' = -x: 90 degrees about Y, row-vector convention


def box_mesh(size, origin=(0.0, 0.0, 0.0)):
    """<mesh> XML of an axis-aligned box: 8 vertices, 12 triangles wound counter-clockwise seen from outside."""
    (x0, y0, z0), (dx, dy, dz) = origin, size
    corners = [(i, j, k) for i in (0, 1) for j in (0, 1) for k in (0, 1)]
    index = {c: n for n, c in enumerate(corners)}
    quads = [((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)), ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)),
             ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)), ((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)),
             ((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1))]
    vertices = "".join(f'<vertex x="{x0 + i * dx}" y="{y0 + j * dy}" z="{z0 + k * dz}"/>' for i, j, k in corners)
    triangles = ""
    for a, b, c, d in quads:
        for t in ((a, b, c), (a, c, d)):
            triangles += '<triangle v1="{}" v2="{}" v3="{}"/>'.format(*(index[p] for p in t))
    return f"<mesh><vertices>{vertices}</vertices><triangles>{triangles}</triangles></mesh>"


def model_xml(resources, build, metadata="", unit="millimeter"):
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<model xmlns="{CORE}" xmlns:p="{PROD}" unit="{unit}">'
            f"{metadata}<resources>{resources}</resources><build>{build}</build></model>")


def mesh_object(oid, size, origin=(0, 0, 0), name=None):
    attr = f' name="{name}"' if name else ""
    return f'<object id="{oid}" type="model"{attr}>{box_mesh(size, origin)}</object>'


def components_object(oid, comps):
    """comps: (objectid, path or None, transform or None)."""
    body = ""
    for target, path, transform in comps:
        body += (f'<component objectid="{target}"' + (f' p:path="{path}"' if path else "")
                 + (f' transform="{transform}"' if transform else "") + "/>")
    return f'<object id="{oid}" type="model"><components>{body}</components></object>'


def item(oid, transform=None, printable=None):
    return (f'<item objectid="{oid}"' + (f' transform="{transform}"' if transform else "")
            + (f' printable="{printable}"' if printable is not None else "") + "/>")


def settings_xml(objects, plates=()):
    """objects: (id, name, [(part id, name, subtype)]); plates: (plate number, [object ids])."""
    body = ""
    for oid, name, parts in objects:
        body += f'<object id="{oid}"><metadata key="name" value="{name}"/>'
        for pid, pname, subtype in parts:
            body += f'<part id="{pid}" subtype="{subtype}"><metadata key="name" value="{pname}"/></part>'
        body += "</object>"
    for number, oids in plates:
        body += f'<plate><metadata key="plater_id" value="{number}"/>'
        for oid in oids:
            body += (f'<model_instance><metadata key="object_id" value="{oid}"/>'
                     f'<metadata key="instance_id" value="0"/></model_instance>')
        body += "</plate>"
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<config>{body}</config>'


def part_file(objects):
    return model_xml("".join(objects), "")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="unpack3mf-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self, entries, name="test.3mf"):
        path = self.tmp / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for entry, text in entries.items():
                z.writestr(entry, text)
        return path

    def run_tool(self, *args):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, text=True,
                              encoding="utf-8", env=env, cwd=str(self.tmp))

    def ok(self, *args):
        result = self.run_tool(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def listing(self, *args):
        return json.loads(self.ok(*args, "--json").stdout)

    def fails(self, *args, message):
        result = self.run_tool(*args)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("unpack_3mf: ", result.stderr)
        self.assertIn(message, result.stderr)
        return result

    def files_in(self, folder):
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def bambu_file(base):
    """Two objects in separate 3D/Objects entries, named by model_settings.config, both on plate 1."""
    meta = ('<metadata name="Application">BambuStudio-01.10.01.50</metadata>'
            '<metadata name="Title"> Hook set </metadata><metadata name="Designer">Maker</metadata>'
            '<metadata name="License">CC BY</metadata><metadata name="Description">  </metadata>')
    root = model_xml(
        components_object(2, [(1, "/3D/Objects/object_1.model", "1 0 0 0 1 0 0 0 1 0 0 0")])
        + components_object(4, [(3, "/3D/Objects/object_2.model", None)]),
        item(2, "1 0 0 0 1 0 0 0 1 100 50 5") + item(4, "1 0 0 0 1 0 0 0 1 20 30 2"), meta)
    return base.make({
        "3D/3dmodel.model": root,
        "3D/Objects/object_1.model": part_file([mesh_object(1, (10, 20, 10), (-5, -10, -5))]),
        "3D/Objects/object_2.model": part_file([mesh_object(3, (4, 4, 4), (-2, -2, -2))]),
        "Metadata/model_settings.config": settings_xml(
            [(2, "Hook.stl", [(1, "Hook.stl", "normal_part")]), (4, "Clip.STL", [(3, "Clip.STL", "normal_part")])],
            [(1, [2, 4])]),
    })


class Listing(Base):
    def test_bambu_listing_json(self):
        path = bambu_file(self)
        data = self.listing(path)
        self.assertEqual(data["file"], str(path.resolve()))
        self.assertEqual((data["unit"], data["application"], data["frame"], data["output"]),
                         ("millimeter", "BambuStudio-01.10.01.50", "object", None))
        self.assertEqual((data["title"], data["designer"], data["license"]), ("Hook set", "Maker", "CC BY"))
        a, b = data["objects"]
        self.assertEqual((a["index"], a["id"], a["name"], a["plate"], a["printable"], a["instances"]),
                         (0, "2", "Hook.stl", 1, True, 1))
        self.assertEqual(a["triangles"], 12)
        self.assertEqual(a["bounds"], {"min": [-5.0, -10.0, -5.0], "max": [5.0, 10.0, 5.0], "size": [10.0, 20.0, 10.0]})
        self.assertEqual(a["placement"], {"position": [100.0, 50.0, 5.0], "rotated": False})
        self.assertEqual(a["parts"], [{"id": "1", "name": "Hook.stl", "subtype": "normal_part", "triangles": 12}])
        self.assertEqual((a["written"], a["skipped"]), (None, None))
        self.assertEqual((b["name"], b["id"], b["bounds"]["size"]), ("Clip.STL", "4", [4.0, 4.0, 4.0]))
        self.assertEqual(b["placement"]["position"], [20.0, 30.0, 2.0])

    def test_bambu_listing_text(self):
        path = bambu_file(self)
        lines = self.ok(path).stdout.splitlines()
        self.assertEqual(lines[0], str(path.resolve()))
        self.assertEqual(lines[1], "Hook set by Maker; license CC BY; written by BambuStudio-01.10.01.50")
        self.assertEqual(lines[2], "2 objects, coordinates of each object's own frame (mm)")
        self.assertEqual(lines[3], "  0: Hook.stl, plate 1, 12 triangles, size 10.000 x 20.000 x 10.000, "
                                   "on the plate at (100.000, 50.000, 5.000)")
        self.assertTrue(lines[4].startswith("  1: Clip.STL, plate 1, 12 triangles, size 4.000 x 4.000 x 4.000"))
        self.assertEqual(len(lines), 5)
        self.assertEqual(self.files_in(self.tmp), ["test.3mf"])

    def test_title_line_left_out_or_partial(self):
        root = model_xml(mesh_object(1, (1, 1, 1)), item(1), '<metadata name="Designer">Maker</metadata>')
        lines = self.ok(self.make({"3D/3dmodel.model": root})).stdout.splitlines()
        self.assertEqual(lines[1], "by Maker")
        root = model_xml(mesh_object(1, (1, 1, 1)), item(1))
        lines = self.ok(self.make({"3D/3dmodel.model": root}, "b.3mf")).stdout.splitlines()
        self.assertEqual(lines[1], "1 object, coordinates of each object's own frame (mm)")

    def test_writes_bambu_objects(self):
        path = bambu_file(self)
        out = self.tmp / "deep" / "out"
        result = self.ok(path, out)
        self.assertEqual(self.files_in(out), ["Clip.stl", "Hook.stl"])
        self.assertIn("      wrote Hook.stl", result.stdout)
        self.assertTrue(result.stdout.rstrip().endswith(f"Wrote 2 STL file(s) to {out.resolve()}"))
        mesh = measure(out / "Hook.stl")
        self.assertEqual((mesh["triangles"], mesh["solid_count"], mesh["valid"]), (12, 1, True))
        self.assertEqual(mesh["bounds"]["min"], [-5.0, -10.0, -5.0])
        self.assertAlmostEqual(mesh["volume_mm3"], 2000.0, places=3)
        header = (out / "Hook.stl").read_bytes()[:80]
        self.assertTrue(header.startswith(b"unpack_3mf Hook.stl"))
        self.assertFalse(header.lower().startswith(b"solid"))


class Frames(Base):
    def rotated_box(self):
        root = model_xml(components_object(2, [(1, "/3D/Objects/object_1.model", None)]),
                         item(2, ROTATE_Y + " 100 50 10"))
        return self.make({"3D/3dmodel.model": root,
                          "3D/Objects/object_1.model": part_file([mesh_object(1, (10, 20, 30))])})

    def test_object_frame_keeps_own_coordinates(self):
        path = self.rotated_box()
        obj = self.listing(path)["objects"][0]
        self.assertEqual(obj["bounds"]["min"], [0.0, 0.0, 0.0])
        self.assertEqual(obj["bounds"]["size"], [10.0, 20.0, 30.0])
        self.assertEqual(obj["placement"], {"position": [100.0, 50.0, 10.0], "rotated": True})
        out = self.tmp / "obj"
        self.ok(path, out)
        mesh = measure(out / "object_2.stl")
        self.assertEqual(mesh["bounds"]["size"], [10.0, 20.0, 30.0])
        self.assertAlmostEqual(mesh["volume_mm3"], 6000.0, places=3)

    def test_plate_frame_applies_build_item(self):
        path = self.rotated_box()
        data = self.listing(path, "--frame", "plate")
        self.assertEqual(data["frame"], "plate")
        obj = data["objects"][0]
        # x' = z + 100 (0..30 -> 100..130), y' = y + 50, z' = -x + 10 (0..10 -> 0..10)
        self.assertEqual(obj["bounds"], {"min": [100.0, 50.0, 0.0], "max": [130.0, 70.0, 10.0],
                                         "size": [30.0, 20.0, 10.0]})
        self.assertIn("coordinates of the plate (mm)", self.ok(path, "--frame", "plate").stdout)
        out = self.tmp / "plate"
        self.ok(path, out, "--frame", "plate")
        mesh = measure(out / "object_2.stl")
        self.assertEqual(mesh["bounds"]["min"], [100.0, 50.0, 0.0])
        self.assertEqual(mesh["bounds"]["size"], [30.0, 20.0, 10.0])
        self.assertTrue(mesh["valid"])
        self.assertAlmostEqual(mesh["volume_mm3"], 6000.0, places=3)

    def test_component_translation_in_both_frames(self):
        root = model_xml(components_object(2, [(1, None, "1 0 0 0 1 0 0 0 1 5 6 7")]) + mesh_object(1, (1, 2, 3)),
                         item(2, "1 0 0 0 1 0 0 0 1 100 0 0"))
        path = self.make({"3D/3dmodel.model": root})
        self.assertEqual(self.listing(path)["objects"][0]["bounds"]["min"], [5.0, 6.0, 7.0])
        self.assertEqual(self.listing(path, "--frame", "plate")["objects"][0]["bounds"]["min"], [105.0, 6.0, 7.0])
        out = self.tmp / "out"
        self.ok(path, out)
        self.assertEqual(measure(out / "object_2.stl")["bounds"]["min"], [5.0, 6.0, 7.0])

    def test_nested_components_two_levels(self):
        root = model_xml(
            components_object(3, [(2, None, "1 0 0 0 1 0 0 0 1 10 0 0")])
            + components_object(2, [(1, "/3D/Objects/leaf.model", "1 0 0 0 1 0 0 0 1 0 20 0")]),
            item(3, "1 0 0 0 1 0 0 0 1 0 0 30"))
        path = self.make({"3D/3dmodel.model": root,
                          "3D/Objects/leaf.model": part_file([mesh_object(1, (1, 1, 1))])})
        obj = self.listing(path)["objects"][0]
        self.assertEqual(obj["bounds"]["min"], [10.0, 20.0, 0.0])
        self.assertEqual(obj["parts"][0]["id"], "1")
        self.assertEqual(self.listing(path, "--frame", "plate")["objects"][0]["bounds"]["min"], [10.0, 20.0, 30.0])

    def test_mirror_keeps_normals_outward(self):
        root = model_xml(components_object(2, [(1, None, "-1 0 0 0 1 0 0 0 1 0 0 0")]) + mesh_object(1, (2, 3, 4)),
                         item(2))
        path = self.make({"3D/3dmodel.model": root})
        out = self.tmp / "out"
        self.ok(path, out)
        mesh = measure(out / "object_2.stl")
        self.assertEqual(mesh["bounds"]["min"], [-2.0, 0.0, 0.0])
        self.assertTrue(mesh["valid"])
        self.assertEqual(mesh["normals"], "outward")
        self.assertAlmostEqual(mesh["volume_mm3"], 24.0, places=3)

    def test_inch_unit(self):
        root = model_xml(components_object(2, [(1, None, "1 0 0 0 1 0 0 0 1 1 0 0")]) + mesh_object(1, (1, 1, 1)),
                         item(2, "1 0 0 0 1 0 0 0 1 2 0 0"), unit="inch")
        path = self.make({"3D/3dmodel.model": root})
        data = self.listing(path)
        self.assertEqual(data["unit"], "inch")
        obj = data["objects"][0]
        self.assertEqual(obj["bounds"]["size"], [25.4, 25.4, 25.4])
        self.assertEqual(obj["bounds"]["min"], [25.4, 0.0, 0.0])
        self.assertEqual(obj["placement"]["position"], [50.8, 0.0, 0.0])
        out = self.tmp / "out"
        self.ok(path, out)
        self.assertAlmostEqual(measure(out / "object_2.stl")["volume_mm3"], 25.4 ** 3, places=1)


class Parts(Base):
    def multi(self, parts, extra_objects=()):
        """Object 10 with components 1.. (boxes side by side) and its parts' subtypes from settings."""
        comps = [(pid, "/3D/Objects/object_1.model", None) for pid, _, _ in parts]
        meshes = [mesh_object(pid, (10, 10, 10), (20 * n, 0, 0)) for n, (pid, _, _) in enumerate(parts)]
        root = model_xml(components_object(10, comps), item(10))
        return self.make({"3D/3dmodel.model": root, "3D/Objects/object_1.model": part_file(meshes),
                          "Metadata/model_settings.config": settings_xml([(10, "Multi", parts)], [(2, [10])])})

    def test_two_normal_parts_one_stl(self):
        path = self.multi([(1, "a", "normal_part"), (2, "b", "normal_part")])
        obj = self.listing(path)["objects"][0]
        self.assertEqual((obj["triangles"], obj["plate"], len(obj["parts"])), (24, 2, 2))
        self.assertEqual(obj["bounds"]["size"], [30.0, 10.0, 10.0])
        text = self.ok(path).stdout
        self.assertIn("      part 1: a, normal_part, 12 triangles", text)
        self.assertIn("      part 2: b, normal_part, 12 triangles", text)
        out = self.tmp / "out"
        self.ok(path, out)
        self.assertEqual(self.files_in(out), ["Multi.stl"])
        mesh = measure(out / "Multi.stl")
        self.assertEqual((mesh["triangles"], mesh["solid_count"]), (24, 2))
        self.assertAlmostEqual(mesh["volume_mm3"], 2000.0, places=3)

    def test_negative_part(self):
        path = self.multi([(1, "body", "normal_part"), (2, "hole", "negative_part")])
        data = self.listing(path)
        obj = data["objects"][0]
        self.assertEqual(obj["triangles"], 12)
        self.assertEqual(obj["bounds"]["size"], [10.0, 10.0, 10.0])
        self.assertEqual([p["subtype"] for p in obj["parts"]], ["normal_part", "negative_part"])
        self.assertIn("has 1 negative part", obj["skipped"])
        out = self.tmp / "out"
        result = self.ok(path, out)
        self.assertIn("      part 2: hole, negative_part, 12 triangles", result.stdout)
        self.assertIn("      not written: has 1 negative part: its shape is not the normal parts alone "
                      "(--ignore-negative-parts writes them anyway)", result.stdout)
        self.assertIn("Wrote 0 STL file(s)", result.stdout)
        self.assertEqual(self.files_in(out), [])
        result = self.ok(path, out, "--ignore-negative-parts", "--json")
        obj = json.loads(result.stdout)["objects"][0]
        self.assertEqual((obj["written"], obj["skipped"]), ("Multi.stl", None))
        mesh = measure(out / "Multi.stl")
        self.assertEqual((mesh["triangles"], mesh["solid_count"]), (12, 1))
        self.assertEqual(mesh["bounds"]["size"], [10.0, 10.0, 10.0])

    def test_modifier_part_left_out(self):
        path = self.multi([(1, "body", "normal_part"), (2, "mod", "modifier_part")])
        out = self.tmp / "out"
        result = self.ok(path, out)
        self.assertIn("      part 2: mod, modifier_part, 12 triangles", result.stdout)
        mesh = measure(out / "Multi.stl")
        self.assertEqual((mesh["triangles"], mesh["solid_count"]), (12, 1))

    def test_no_normal_part(self):
        path = self.multi([(1, "m", "modifier_part")])
        out = self.tmp / "out"
        obj = json.loads(self.ok(path, out, "--json").stdout)["objects"][0]
        self.assertEqual((obj["bounds"], obj["triangles"], obj["written"], obj["skipped"]),
                         (None, 0, None, "no normal part"))
        self.assertEqual(self.files_in(out), [])


class PlainFile(Base):
    def test_plain_3mf(self):
        root = model_xml(mesh_object(1, (1, 2, 3), name="Bracket") + mesh_object(5, (4, 4, 4)) + mesh_object(9, (1, 1, 1)),
                         item(1) + item(5, printable="0"))
        path = self.make({"3D/3dmodel.model": root})
        data = self.listing(path)
        self.assertEqual((data["application"], data["title"], data["designer"], data["license"]),
                         (None, None, None, None))
        a, b = data["objects"]
        self.assertEqual((a["name"], a["plate"], a["printable"]), ("Bracket", None, True))
        self.assertEqual((b["name"], b["plate"], b["printable"]), ("object_5", None, False))
        self.assertEqual(a["parts"], [{"id": "1", "name": "Bracket", "subtype": "normal_part", "triangles": 12}])
        lines = self.ok(path).stdout.splitlines()
        self.assertEqual(lines[1], "2 objects, coordinates of each object's own frame (mm)")
        self.assertEqual(lines[2], "  0: Bracket, 12 triangles, size 1.000 x 2.000 x 3.000, on the plate at "
                                   "(0.000, 0.000, 0.000)")
        self.assertIn("not printable", lines[3])
        out = self.tmp / "out"
        self.ok(path, out)
        self.assertEqual(self.files_in(out), ["Bracket.stl", "object_5.stl"])
        self.assertEqual(measure(out / "Bracket.stl")["bounds"]["size"], [1.0, 2.0, 3.0])

    def test_instances(self):
        root = model_xml(mesh_object(1, (1, 1, 1)), item(1, "1 0 0 0 1 0 0 0 1 5 0 0") + item(1, "1 0 0 0 1 0 0 0 1 9 0 0"))
        data = self.listing(self.make({"3D/3dmodel.model": root}))
        self.assertEqual(len(data["objects"]), 1)
        self.assertEqual(data["objects"][0]["instances"], 2)
        self.assertEqual(data["objects"][0]["placement"]["position"], [5.0, 0.0, 0.0])


class FileNames(Base):
    def named(self, names):
        objects = "".join(mesh_object(n + 1, (1, 1, 1)) for n in range(len(names)))
        root = model_xml(objects, "".join(item(n + 1) for n in range(len(names))))
        settings = settings_xml([(n + 1, name, []) for n, name in enumerate(names)])
        return self.make({"3D/3dmodel.model": root, "Metadata/model_settings.config": settings})

    def test_names(self):
        path = self.named(["Part 1.STL", "a/b:c*.stl", "Same.stl", "same.3mf", "...", "零件 A.step", "con"])
        out = self.tmp / "out"
        data = json.loads(self.ok(path, out, "--json").stdout)
        written = [o["written"] for o in data["objects"]]
        self.assertEqual(written, ["Part 1.stl", "a_b_c_.stl", "Same.stl", "same-2.stl", "object_5.stl",
                                   "零件 A.stl", "con_.stl"])
        self.assertEqual(self.files_in(out), sorted(written))
        self.assertEqual(data["output"], str(out.resolve()))

    def test_never_overwrites(self):
        path = self.named(["A", "B"])
        out = self.tmp / "out"
        out.mkdir()
        (out / "B.stl").write_bytes(b"keep")
        self.fails(path, out, message=f"{out.resolve() / 'B.stl'} already exists")
        self.assertEqual(self.files_in(out), ["B.stl"])
        self.assertEqual((out / "B.stl").read_bytes(), b"keep")

    def test_listing_writes_nothing(self):
        path = self.named(["A"])
        before = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*"))
        self.ok(path)
        self.ok(path, "--json")
        self.assertEqual(sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*")), before)


class Errors(Base):
    def test_missing_file(self):
        self.fails(self.tmp / "none.3mf", message="file not found")

    def test_wrong_suffix(self):
        path = self.tmp / "model.stl"
        path.write_bytes(b"x")
        self.fails(path, message="only .3mf files are read")

    def test_not_a_zip(self):
        path = self.tmp / "bad.3MF"
        path.write_bytes(b"this is not a zip")
        self.fails(path, message=f"cannot read {path.resolve()}")

    def test_no_root_model(self):
        self.fails(self.make({"3D/other.model": "x"}), message="no 3D/3dmodel.model in the file")

    def test_malformed_xml(self):
        truncated = f'<model xmlns="{CORE}"><resources><object id="1"><mesh>'
        self.fails(self.make({"3D/3dmodel.model": truncated}), message="malformed XML in 3D/3dmodel.model")
        self.fails(self.make({"3D/3dmodel.model": "<model/>"}, "b.3mf"), message="is not a 3MF model")

    def test_component_missing_entry(self):
        root = model_xml(components_object(2, [(1, "/3D/Objects/missing.model", None)]), item(2))
        self.fails(self.make({"3D/3dmodel.model": root}), message="3D/Objects/missing.model, which is not in the file")

    def test_component_missing_object(self):
        root = model_xml(components_object(2, [(7, None, None)]), item(2))
        self.fails(self.make({"3D/3dmodel.model": root}), message="object 7 in 3D/3dmodel.model, which does not exist")

    def test_build_item_missing_object(self):
        root = model_xml(mesh_object(1, (1, 1, 1)), item(3))
        self.fails(self.make({"3D/3dmodel.model": root}), message="object 3")

    def test_triangle_index_out_of_range(self):
        mesh = ('<object id="1" type="model"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/>'
                '<vertex x="0" y="1" z="0"/></vertices><triangles><triangle v1="0" v2="1" v3="3"/></triangles>'
                '</mesh></object>')
        self.fails(self.make({"3D/3dmodel.model": model_xml(mesh, item(1))}), message="uses vertex 3")

    def test_no_build_items(self):
        self.fails(self.make({"3D/3dmodel.model": model_xml(mesh_object(1, (1, 1, 1)), "")}),
                   message="the file has no build items")

    def test_component_cycle(self):
        root = model_xml(components_object(1, [(2, None, None)]) + components_object(2, [(1, None, None)]), item(1))
        self.fails(self.make({"3D/3dmodel.model": root}), message="cycle")

    def test_entity_declaration_refused(self):
        text = '<?xml version="1.0"?><!DOCTYPE m [<!ENTITY a "aaaa">]><model>&a;</model>'
        self.fails(self.make({"3D/3dmodel.model": text}), message="entities")


if __name__ == "__main__":
    unittest.main()
