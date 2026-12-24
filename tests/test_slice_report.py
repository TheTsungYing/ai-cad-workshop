"""Tests for tools/slice_report.py.

The unit tests need no Bambu Studio: a fake slicer script reads the argv it is given and writes canned
result.json, plate_1.gcode and a sliced 3MF. Its behaviour is chosen by the input mesh's name prefix
(ok_, support_, error_, wrong_, hang_, abs_, tilt_, crash_, dead_). crash_ dies without a result.json
the first time it is run for a mesh, dead_ every time; plates_ spreads over two plates. Settings it does
not take (see `refuses`) end with -2 and no result.json, as in Bambu Studio 2.9.2, or with -51. Each run
adds a line to calls.log beside the script. Without --slice it writes a project of every mesh given, and
with --uptodate it reloads the presets given over a project and slices that, dropping what the project
does not list as changed (see PROJECT_MODES; tests/test_export_project.py uses both). The integration class runs only when a real Bambu Studio with the `Bambu Lab A1 0.4 nozzle`
preset is installed.
"""

import contextlib
import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock
from zipfile import ZipFile

from tools import slice_report as sr
from tools import slicer_presets as sp

ROOT = Path(__file__).resolve().parents[1]
A1 = "Bambu Lab A1 0.4 nozzle"
A1_PROCESS = "0.20mm Standard @BBL A1"
AREA = ["0x0", "256x0", "256x256", "0x256"]
NULLS = dict.fromkeys(("printer", "nozzle_mm", "filament", "build_volume_mm", "layer_height_mm"))

FAKE_SLICER = r'''
import json, math, os, re, sys, time, zipfile
from pathlib import Path

args = sys.argv[1:]
opts, files, overrides = {}, [], {}
UPTODATE = "--uptodate" in args
if UPTODATE:
    args.remove("--uptodate")
i = 0
while i < len(args):
    a = args[i]
    if a.startswith("--") and "=" in a:
        key, value = a[2:].split("=", 1)
        overrides[key.replace("-", "_")] = value
    elif a.startswith("--"):
        opts[a[2:]] = args[i + 1]
        i += 1
    else:
        files.append(a)
    i += 1

def flat(key, value):
    if isinstance(value, list):
        return ",".join(value) if key == "printable_area" else (value[0] if value else "")
    return str(value)

cfg = {"printer_model": "", "nozzle_diameter": "0.4", "printable_area": "0x0,200x0,200x200,0x200",
       "filament_type": "PLA", "filament_density": "0", "filament_diameter": "1.75",
       "layer_height": "0.2", "enable_support": "0", "support_type": "normal(auto)"}
def load(data):
    for key, value in data.items():
        if isinstance(value, (str, list)):
            cfg[key] = flat(key, value)
for path in opts.get("load-settings", "").split(";") + opts.get("load-filaments", "").split(";"):
    if path:
        load(json.loads(Path(path).read_text(encoding="utf-8")))
project_ids = []
if len(files) > 1 and files[0].lower().endswith(".3mf"):
    with zipfile.ZipFile(files[0]) as project:
        load(json.loads(project.read("Metadata/project_settings.config")))
    project_ids = [x for x in opts.get("skip-objects", "").split(",") if x]
cfg.update(overrides)

KIND_ORDER = ("process", "filament", "machine")
SETTINGS, MODEL, PLATES = ("Metadata/project_settings.config", "3D/3dmodel.model", "Metadata/model_settings.config")

def bare(preset):
    skip = ("name", "from", "type", "inherits", "different_settings_to_system")
    return {k: v for k, v in preset.items() if k not in skip}

def write_project(path):
    """What an export without --slice writes: complete settings, the two fields and the parts on plates."""
    machine, process = (json.loads(Path(p).read_text(encoding="utf-8")) for p in opts["load-settings"].split(";"))
    presets = {"machine": machine, "process": process,
               "filament": json.loads(Path(opts["load-filaments"]).read_text(encoding="utf-8"))}
    data = {}
    for preset in presets.values():
        data.update(bare(preset))
    for key, value in overrides.items():
        data[key] = [value] if isinstance(data.get(key), list) else value
    data["inherits_group"] = [presets[k].get("inherits", "") for k in KIND_ORDER]
    data["different_settings_to_system"] = [(presets[k].get("different_settings_to_system") or [""])[0]
                                            for k in KIND_ORDER]
    names = [Path(f).name for f in files]
    modes = {n.split("_")[0] for n in names}
    if "forget" in modes:
        data["inherits_group"] = data["different_settings_to_system"] = ["", "", ""]
    if "unset" in modes:
        data["layer_height"] = "0.2"
    if "nokey" in modes:
        del data["enable_support"]
    if "drop" in modes:
        files.pop()
    objects = items = settings = ""
    plates = {}
    for n, f in enumerate(files, 1):
        mode = Path(f).stem.split("_")[0]
        points = [line.split()[1:] for line in Path(f).read_text().splitlines() if line.strip().startswith("vertex")]
        if mode == "tilt":
            points = [(x, y, str(float(z) * 1.5)) for x, y, z in points]
        vertices = "".join('<vertex x="%s" y="%s" z="%s"/>' % tuple(p) for p in points)
        triangles = "".join('<triangle v1="%d" v2="%d" v3="%d"/>' % (i, i + 1, i + 2) for i in range(0, len(points), 3))
        objects += ('<object id="%d" type="model"><mesh><vertices>%s</vertices><triangles>%s</triangles></mesh></object>'
                    % (n, vertices, triangles))
        turn = "0 1 0 -1 0 0 0 0 1" if mode == "turn" else "1 0 0 0 1 0 0 0 1"
        items += '<item objectid="%d" transform="%s %d 100 0"/>' % (n, turn, 300 if mode == "out" else 100)
        settings += '<object id="%d"><metadata key="name" value="%s"/></object>' % (n, Path(f).name)
        if mode != "off":
            plates.setdefault(n if mode == "split" else 1, []).append(n)
    settings += "".join('<plate><metadata key="plater_id" value="%d"/>%s</plate>' % (number, "".join(
        '<model_instance><metadata key="object_id" value="%d"/></model_instance>' % n for n in members))
        for number, members in plates.items())
    with zipfile.ZipFile(path, "w") as project:
        project.writestr(SETTINGS, json.dumps(data))
        project.writestr(MODEL, '<?xml version="1.0"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/'
                         '3dmanufacturing/core/2015/02"><resources>%s</resources><build>%s</build></model>'
                         % (objects, items))
        project.writestr(PLATES, '<?xml version="1.0"?><config>%s</config>' % settings)

if "slice" not in opts:
    with Path(__file__).with_name("calls.log").open("a", encoding="utf-8") as log:
        log.write("export\n")
    if cfg.get("brim_type") == "foo":
        sys.exit(-2)
    marker = Path(__file__).with_name("export.crashed")
    if any(Path(f).stem.startswith("crash") for f in files) and not marker.exists():
        marker.write_text("x")
        sys.exit(7)
    write_project(Path(opts["outputdir"]) / opts["export-3mf"])
    Path("result.json").write_text(json.dumps({"return_code": 0, "error_string": "Success."}))
    sys.exit(0)

project_data, project_names = None, []
if UPTODATE:
    with zipfile.ZipFile(files[-1]) as project:
        project_data = json.loads(project.read(SETTINGS))
        project_names = re.findall(r'key="name" value="([^"]*)"', project.read(PLATES).decode())
        vertices = re.findall(r'z="([^"]*)"', project.read(MODEL).decode())
    kept = {k for text in project_data["different_settings_to_system"] for k in text.split(";")}
    for path in opts["uptodate-settings"].split(";") + [opts["uptodate-filaments"]]:
        for key, value in bare(json.loads(Path(path).read_text(encoding="utf-8"))).items():
            if key not in kept or any(n.startswith("lose") for n in project_names):
                project_data[key] = value
    load(project_data)
    if any(n.startswith("empty") for n in project_names):
        Path("result.json").write_text(json.dumps({"return_code": -50, "error_string": "One of the plate is empty."}))
        sys.exit(-50)

mesh = Path(files[-1])
if UPTODATE:
    mesh = Path(project_names[0])  # the rest of this script reads a mesh file
    mesh.write_text("\n".join("vertex 0 0 " + z for z in vertices))
mode = mesh.stem.split("_")[0]
out = Path(opts["outputdir"])
with Path(__file__).with_name("calls.log").open("a", encoding="utf-8") as log:
    log.write(mesh.name + "\n")
marker = mesh.with_name(mesh.name + ".crashed")
if not UPTODATE and (mode == "dead" or (mode == "crash" and not marker.exists())):
    marker.write_text("x")
    sys.stderr.write("access violation\n")
    sys.exit(7)
refuses = (float(cfg.get("sparse_infill_density", "15%").rstrip("%")) >= 100
           and cfg.get("sparse_infill_pattern", "grid") != "zig-zag") or cfg.get("brim_type") == "foo"
if refuses:
    sys.exit(-2)
if float(cfg["layer_height"]) > 0.32:
    Path("result.json").write_text(json.dumps({"return_code": -51, "error_string": "Incorrect slicing parameters."}))
    sys.exit(-51)
if "wall_loops" in cfg:
    cfg["wall_loops"] = str(int(float(cfg["wall_loops"])))
cfg.pop("not_echoed", None)
if mode == "hang":
    time.sleep(60)
if mode == "error":
    Path("result.json").write_text(json.dumps({"return_code": -6, "error_string": "Failed loading the input model file."}))
    sys.exit(-6)
if mode == "wrong":
    cfg["printer_model"] = "Bambu Lab P1S"
    cfg["filament_density"] = "0"

support = cfg["enable_support"] == "1" and mode in ("support", "abs")
heights = [float(line.split()[3]) for line in mesh.read_text().splitlines() if line.strip().startswith("vertex")]
height = (max(heights) - min(heights)) if heights else 10.0
if mode == "tilt":
    height += 5

lines = ["; HEADER_BLOCK_START", "; BambuStudio 02.09.01.70",
         "; model printing time: 10m 0s; total estimated time: 15m 0s", "; HEADER_BLOCK_END", "",
         "; CONFIG_BLOCK_START"]
lines += ["; %s = %s" % (k, v) for k, v in sorted(cfg.items())]
lines += ["; CONFIG_BLOCK_END", ""]
if mode == "abs":
    lines += ["M82", "; FEATURE: Outer wall", "G1 X1 Y1 E100", "G1 E99.2", "G1 E100"]
    if support:
        lines += ["; FEATURE: Support", "G1 X2 E150", "G1 E149.2", "G1 X3 E150"]
else:
    lines += ["M83", "; FEATURE: Custom", "G1 E2", "; FEATURE: Outer wall", "G1 X1 Y1 E100", "G1 E-.8",
              "G1 E.8 ; unretract"]
    if support:
        lines += ["; FEATURE: Support", "G1 X2 E40", "G1 E-0.8", "; FEATURE: Support interface",
                  "G1 X3 E10.8"]
gcode = "\n".join(lines) + "\n"
density = float(cfg["filament_density"] or 0)
area = math.pi * (float(cfg["filament_diameter"]) / 2) ** 2
length = 102.0 + (50.0 if support else 0.0)
grams = round(length * area * density / 1000, 2)
times = {"Outer wall": 60.0, "Custom": 5.0}
if support:
    times.update({"Support": 30.0, "Support interface": 3.0})
warning = "It seems object %s has floating cantilever." % mesh.name if mode == "support" and not support else ""
objects = [{"name": name, "bbox": {"height": height, "width": 10, "depth": 10}, "id": 5}
           for name in project_names or [mesh.name]]
Path("result.json").write_text(json.dumps({"return_code": 0, "error_string": "Success.", "sliced_plates": [{
    "feature_type_times": times, "objects": objects, "warning_message": warning,
    "main_predication": 600.0, "total_predication": 900.0 + (120 if support else 0),
    "filaments": [{"id": 1, "total_used_g": grams}]}] * (2 if mode == "plates" else 1)}))
skipped = "".join('<object identify_id="%s" name="old.stl" skipped="true" />' % x for x in project_ids)
info = ('<?xml version="1.0" encoding="UTF-8"?><config><header>'
        '<header_item key="X-BBL-Client-Version" value="02.09.01.70"/></header><plate>'
        '<metadata key="prediction" value="%d"/><metadata key="weight" value="%.2f"/>'
        '<metadata key="support_used" value="%s"/>'
        '<object identify_id="99" name="%s" skipped="false" />%s'
        '<filament id="1" type="%s" used_m="%.2f" used_g="%.2f"/>'
        '<warning msg="not_support_traditional_timelapse" level="2" error_code ="10018003"  />'
        '</plate></config>') % (900 + (120 if support else 0), grams, "true" if cfg["enable_support"] == "1" else "false",  # as 2.9.2: on, not made
                                mesh.name, skipped, cfg["filament_type"], length / 1000, grams)
(out / "plate_1.gcode").write_text(gcode)
with zipfile.ZipFile(out / opts["export-3mf"], "w") as sliced:
    sliced.writestr("Metadata/slice_info.config", info)
    sliced.writestr("Metadata/plate_1.gcode", gcode)
    if project_data is not None:
        sliced.writestr(SETTINGS, json.dumps(project_data))
'''
# First part of a mesh's name -> what the fake does wrong when it exports a project of it.
PROJECT_MODES = ("split_ a plate of its own, off_ on no plate, out_ past the plate's edge, tilt_ taller than given, "
                 "turn_ turned about Z, drop_ the last part left out, unset_ an override not applied, nokey_ no enable_support, "
                 "forget_ both fields blank, lose_ the list ignored on reload, empty_ -50 on reload, "
                 "crash_ dies the first time")


def box_triangles(size=(10, 10, 10)):
    x, y, z = size
    corners = [(a, b, c) for a in (0, x) for b in (0, y) for c in (0, z)]
    faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4),
             (2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
    return [[corners[i] for i in face] for face in faces]


def box_stl(path, size=(10, 10, 10)):
    """An ASCII STL box; the fake slicer reads only its Z extent."""
    return write_stl(path, box_triangles(size))


def holed_stl(path, size=(10, 10, 10)):
    """A box with its last triangle left out: three open edges around the hole in its top face."""
    return write_stl(path, box_triangles(size)[:-1])


def write_stl(path, triangles):
    lines = ["solid part"]
    for triangle in triangles:
        lines += ["facet normal 0 0 0", "outer loop"]
        lines += ["vertex %g %g %g" % point for point in triangle]
        lines += ["endloop", "endfacet"]
    lines.append("endsolid part")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


def extrusion_stl(path, profile, caps, depth):
    """Extrude a counter-clockwise (x, z) profile along Y; `caps` triangulates the profile."""
    front = [(x, 0.0, z) for x, z in profile]
    back = [(x, depth, z) for x, z in profile]
    triangles = [[front[a], front[b], front[c]] for a, b, c in caps]
    triangles += [[back[a], back[c], back[b]] for a, b, c in caps]
    for i in range(len(profile)):
        j = (i + 1) % len(profile)
        triangles += [[front[i], back[j], front[j]], [front[i], back[i], back[j]]]
    return write_stl(path, triangles)


class Workshop(unittest.TestCase):
    """A temporary repo with a fake Bambu Studio preset tree and a fake slicer."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # The tool resolves the paths it reports. Resolve the temp folder too, so the expected
        # paths match where it is a symlink (macOS) or a short name (Windows CI runners).
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "repo"
        self.config = self.root / "config"
        self.config.mkdir(parents=True)
        self.write(self.config / "workshop.json", {"units": "mm", "print_defaults": dict(NULLS)})
        shutil.copy(ROOT / "config" / "printer-catalog.json", self.config)
        self.install = self.base / "install"
        self.dirs = {"config": None, "install": self.install, "executable": None}
        self.factory_tree()
        self.legacy()
        self.model_dir = self.root / "models" / "part"
        self.model()
        self.out = self.base / "out"
        self.fake = self.base / "fake_slicer.py"
        self.fake.write_text(FAKE_SLICER, encoding="utf-8")
        self.command = [sys.executable, str(self.fake)]
        self.parts = self.base / "parts"

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def preset(self, kind, name, **data):
        return self.write(self.install / "resources" / "profiles" / "BBL" / kind / f"{name}.json",
                          {"name": name, **data})

    def factory_tree(self):
        self.preset("machine", "fdm_machine_common", printable_area=["0x0", "200x0", "200x200", "0x200"],
                    nozzle_diameter=["0.4"], printable_height="250", instantiation="false")
        self.preset("machine", A1, inherits="fdm_machine_common", printer_model="Bambu Lab A1",
                    printable_area=AREA, default_print_profile=A1_PROCESS,
                    default_filament_profile=["Bambu PLA Basic @BBL A1"])
        self.preset("machine", "Bambu Lab A1", type="machine_model", default_bed_type="Textured PEI Plate")
        self.preset("process", A1_PROCESS, layer_height="0.2", enable_support="0", sparse_infill_density="15%")
        self.preset("filament", "Bambu PLA Basic @BBL A1", filament_type=["PLA"], filament_density=["1.24"],
                    filament_diameter=["1.75"], compatible_printers=[A1])
        self.preset("filament", "Generic PETG @BBL A1", filament_type=["PETG"], filament_density=["1.27"],
                    filament_diameter=["1.75"], compatible_printers=[A1])

    def legacy(self, **values):
        self.write(self.config / "workshop.local.json",
                   {"print_defaults": {"printer": "Bambu Lab A1", "nozzle_mm": 0.4, **values}})

    def model(self, **extra):
        return self.write(self.root / "models" / "part" / "model.json",
                          {"name": "part", "parameters_mm": {}, "print_overrides": {}, **extra})

    def project(self, name="A1.3mf", release="r001", ids=("15", "22"), **settings):
        path = self.model_dir / "releases" / release / "bambu" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"printer_model": "Bambu Lab A1", "printer_settings_id": A1, "nozzle_diameter": ["0.4"],
                "printable_area": AREA, "printable_height": "256", "filament_type": ["PLA"],
                "filament_density": ["1.24"], "filament_diameter": ["1.75"], "layer_height": "0.2",
                "enable_support": "0", **settings}
        instances = "".join(f'<model_instance><metadata key="object_id" value="{n}"/>'
                            f'<metadata key="identify_id" value="{i}"/></model_instance>'
                            for n, i in enumerate(ids, 2))
        objects = "".join(f'<object id="{n}"><metadata key="name" value="old.stl"/></object>'
                          for n, _ in enumerate(ids, 2))
        with ZipFile(path, "w") as project:
            project.writestr("Metadata/project_settings.config", json.dumps(data))
            project.writestr("Metadata/model_settings.config",
                             f'<?xml version="1.0"?><config>{objects}<plate>{instances}</plate></config>')
        return path

    def stl(self, name, size=(10, 10, 10)):
        return box_stl(self.parts / name, size)

    def report(self, *files, **kwargs):
        kwargs.setdefault("dirs", self.dirs)
        kwargs.setdefault("command", self.command)
        kwargs.setdefault("root", self.root)
        kwargs.setdefault("cwd", self.base)
        return sr.report("part", [str(f) for f in files], str(self.out), **kwargs)

    def cli(self, *argv, **kwargs):
        kwargs.setdefault("dirs", self.dirs)
        kwargs.setdefault("command", self.command)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sr.main([str(a) for a in argv], root=self.root, **kwargs)
        return code, out.getvalue(), err.getvalue()

    def slicer_calls(self):
        """The mesh names the fake slicer was run for, in order."""
        log = self.base / "calls.log"
        return log.read_text(encoding="utf-8").split() if log.is_file() else []


class ParseTest(unittest.TestCase):
    def test_gcode_signed_relative_sum_and_settings(self):
        text = "\n".join([
            "; HEADER_BLOCK_START", "; BambuStudio 02.09.01.70",
            "; model printing time: 19m 42s; total estimated time: 1h 5m 57s", "; HEADER_BLOCK_END",
            "; CONFIG_BLOCK_START", "; enable_support = 1", "; filament_settings_id = \"Bambu PLA Basic @BBL A1\"",
            "; printable_area = 0x0,256x0,256x256,0x256", "; bed_custom_model = ", "; CONFIG_BLOCK_END",
            "M83", "G1 E5", "; FEATURE: Support", "G1 X1 E10", "G1 E-.8", "G1 X2 Y2", "G1 E.8 ; back",
            "G2 X3 I1 J1 E1.5", "; FEATURE: Outer wall", "G1 X4 E20", "G92 E0"])
        gcode = sr.parse_gcode(text)
        self.assertFalse(gcode["absolute_e"])
        self.assertAlmostEqual(gcode["extrusion_mm"]["Support"], 11.5)
        self.assertAlmostEqual(gcode["extrusion_mm"]["Outer wall"], 20)
        self.assertAlmostEqual(gcode["extrusion_mm"][sr.UNTAGGED], 5)
        self.assertEqual(gcode["settings"]["enable_support"], "1")
        self.assertEqual(gcode["settings"]["bed_custom_model"], "")
        self.assertEqual(sr.first(gcode["settings"]["filament_settings_id"]), "Bambu PLA Basic @BBL A1")
        self.assertEqual(sr.area_points(gcode["settings"]["printable_area"]), sr.area_points(AREA))
        self.assertEqual(gcode["header"]["model_time_s"], 19 * 60 + 42)
        self.assertEqual(gcode["header"]["total_time_s"], 3600 + 5 * 60 + 57)
        self.assertAlmostEqual(sr.grams_of(1000, 1.75, 1.24), 2.98, places=2)

    def test_gcode_absolute_e_is_not_computed(self):
        gcode = sr.parse_gcode("; CONFIG_BLOCK_START\n; a = 1\n; CONFIG_BLOCK_END\nM82\n; FEATURE: Support\nG1 E5\n")
        self.assertTrue(gcode["absolute_e"])
        self.assertIsNone(gcode["extrusion_mm"])

    def test_trailer_without_markers(self):
        gcode = sr.parse_gcode("M83\nG1 E1\n; printer_model = Bambu Lab A1\n; nozzle_diameter = 0.4,0.4\n")
        self.assertEqual(gcode["settings"]["printer_model"], "Bambu Lab A1")
        self.assertEqual(sr.first(gcode["settings"]["nozzle_diameter"]), "0.4")

    def test_slice_info_and_result_json(self):
        info = sr.parse_slice_info(b"""<?xml version="1.0" encoding="UTF-8"?>
<config><header><header_item key="X-BBL-Client-Version" value="02.09.01.70"/></header>
<plate><metadata key="prediction" value="1557"/><metadata key="weight" value="3.84"/>
<metadata key="support_used" value="true"/>
<object identify_id="60" name="t.stl" skipped="false" /><object identify_id="15" name="clip.stl" skipped="true" />
<filament id="1" type="PLA" used_m="1.27" used_g="3.84"/>
<warning msg="not_support_traditional_timelapse" level="2" error_code ="10018003"  />
</plate></config>""")
        self.assertEqual(info["version"], "02.09.01.70")
        self.assertEqual((info["prediction_s"], info["weight_g"], info["support_used"]), (1557, 3.84, True))
        self.assertEqual(info["filaments"][0]["used_m"], 1.27)
        self.assertEqual(info["warnings"][0]["msg"], "not_support_traditional_timelapse")
        self.assertEqual([o["skipped"] for o in info["objects"]], [False, True])
        result = sr.parse_result({"return_code": 0, "error_string": "Success.", "sliced_plates": [{
            "feature_type_times": {"Support": 201.8}, "warning_message": "",
            "objects": [{"name": "t.stl", "bbox": {"height": 25.0}}], "main_predication": 940.2,
            "total_predication": 1340.8}]})
        self.assertIsNone(result["warning_message"])
        self.assertEqual(result["feature_times_s"]["Support"], 201.8)
        self.assertEqual(sr.object_height({"objects": result["objects"]}, "t.stl"), 25.0)

    def test_override_forms_and_validation(self):
        overrides = sr.slicer_overrides({"slicer_overrides": {
            "sparse_infill_density": "30%", "wall_loops": 3, "enable_support": True, "ironing": False,
            "top_shell_thickness": 0.8}}, "model.json")
        self.assertEqual([o["arg"] for o in overrides],
                         ["--sparse-infill-density=30%", "--wall-loops=3", "--enable-support=1",
                          "--ironing=0", "--top-shell-thickness=0.8"])
        self.assertEqual({o["source"] for o in overrides}, {sr.MODEL_OVERRIDE})
        self.assertEqual(sr.slicer_overrides({}, "x"), [])
        for bad in ([1], {"Wall-Loops": 3}, {"wall_loops": None}, {"wall_loops": [3]}, {"a": ""},
                    {"a": float("nan")}):
            with self.assertRaises(sr.SettingsError, msg=repr(bad)):
                sr.slicer_overrides({"slicer_overrides": bad}, "model.json")

    def test_worst_status(self):
        self.assertEqual(sr.worst(["ok", "skipped"]), "skipped")
        self.assertEqual(sr.worst(["skipped", "untrusted", "ok"]), "untrusted")
        self.assertEqual(sr.worst(["untrusted", "failed", "ok"]), "failed")
        self.assertEqual(sr.signed(2 ** 32 - 6), -6)

    def test_cad_missing_fails_conversion(self):
        with mock.patch.object(sr.shutil, "which", return_value=None):
            with self.assertRaisesRegex(sr.ConversionError, "cad"):
                sr.cad_convert(Path("a.step"), Path("a.stl"))


class FakeSliceTest(Workshop):
    def test_ok_without_support(self):
        doc = self.report(self.stl("ok_cube.stl"))
        self.assertEqual((doc["status"], doc["exit_code"]), ("ok", 0))
        part = doc["parts"][0]
        self.assertEqual(part["status"], "ok", part["reason"])
        configured, supported = part["runs"]["configured"], part["runs"]["supported"]
        argv = configured["argv"]
        self.assertEqual(argv[:2], self.command)
        self.assertNotIn("--orient", argv)
        for flag, value in (("--arrange", "1"), ("--slice", "0"), ("--export-3mf", "ok_cube.gcode.3mf")):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        outdir = Path(argv[argv.index("--outputdir") + 1])
        self.assertTrue(outdir.is_absolute())
        self.assertEqual(outdir, Path(configured["folder"]))
        self.assertTrue((outdir / "result.json").is_file())
        settings = argv[argv.index("--load-settings") + 1].split(";")
        self.assertEqual([Path(p).name for p in settings], ["machine.json", "process.json"])
        self.assertEqual(Path(argv[argv.index("--load-filaments") + 1]).name, "filament.json")
        self.assertEqual(argv[-1], str(self.parts / "ok_cube.stl"))
        self.assertNotIn("--enable-support=1", argv)
        self.assertIn("--enable-support=1", supported["argv"])
        self.assertNotEqual(supported["folder"], configured["folder"])
        summary = part["summary"]
        self.assertIs(summary["needs_support"], False)
        self.assertEqual(summary["support_g"], 0)
        self.assertGreater(summary["total_g"], 0)
        self.assertEqual(summary["time_s"], 900)
        self.assertEqual(summary["model_time_s"], 600)
        self.assertEqual(summary["slicer_warnings"], [])
        self.assertTrue(any("timelapse" in w for w in configured["slicer_warnings"]))
        self.assertEqual(doc["app_version"], "02.09.01.70")
        self.assertEqual(doc["material"], "PLA")
        self.assertEqual(doc["presets"]["machine"], A1)
        self.assertEqual(set(doc["presets"]["sources"].values()), {sp.FACTORY})
        rows = {r["key"]: r["source"] for r in part["settings_read_back"]}
        self.assertEqual(rows["printer_model"], sp.FACTORY)
        self.assertEqual(rows["filament_type"], sp.FACTORY)
        self.assertTrue((self.out / "ok_cube_slice-check.gcode.3mf").is_file())
        self.assertTrue((self.out / "presets" / "machine.json").is_file())
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(saved["parts"][0]["status"], "ok")
        self.assertEqual(saved["model"], "part")
        self.assertIn("created", saved)

    def test_support_generated_in_supported_run(self):
        doc = self.report(self.stl("support_t.stl"))
        part = doc["parts"][0]
        self.assertEqual(part["status"], "ok", part["reason"])
        summary = part["summary"]
        self.assertIs(summary["needs_support"], True)
        expected = 50 * math.pi * (1.75 / 2) ** 2 * 1.24 / 1000
        self.assertAlmostEqual(summary["support_g"], expected, places=3)
        self.assertGreater(summary["supported_total_g"], summary["total_g"])
        self.assertEqual(summary["supported_time_s"], 1020)
        self.assertTrue(any("floating cantilever" in w for w in summary["slicer_warnings"]))
        supported = part["runs"]["supported"]
        self.assertEqual(set(supported["features"]) >= {"Support", "Support interface"}, True)
        self.assertEqual(supported["features"]["Support"]["s"], 30.0)

    def test_error_return_code_fails(self):
        doc = self.report(self.stl("error_x.stl"))
        part = doc["parts"][0]
        self.assertEqual((doc["status"], doc["exit_code"]), ("failed", 1))
        self.assertIn("-6", part["reason"])
        self.assertIn("Failed loading", part["reason"])
        self.assertIsNone(part["runs"]["supported"])

    def test_wrong_settings_are_untrusted(self):
        doc = self.report(self.stl("wrong_x.stl"))
        part = doc["parts"][0]
        self.assertEqual((part["status"], doc["exit_code"]), ("untrusted", 1))
        text = " ".join(part["trust_issues"])
        self.assertIn("Bambu Lab P1S", text)
        self.assertIn("密度", text)

    def test_other_material_than_chosen_is_untrusted(self):
        doc = self.report(self.stl("ok_x.stl"), filament="PETG")
        self.assertEqual(doc["material"], "PETG")
        self.assertEqual(doc["presets"]["sources"]["filament"], sp.INFERRED)
        self.assertEqual(doc["status"], "ok", doc["parts"][0]["reason"])
        self.assertIn("filament_type = PETG", (Path(doc["parts"][0]["runs"]["configured"]["folder"])
                                               / "plate_1.gcode").read_text())
        # G-code that reads back another material than the one chosen.
        expected = {"material": "PETG", "printer_model": None, "nozzle_mm": None, "printable_area": None}
        run = {"settings": {"filament_type": "PLA", "filament_density": "1.24"}, "total_g": 1}
        self.assertTrue(any("PLA" in issue for issue in sr.trust_issues(run, expected, {"models": {}})))

    def test_timeout_kills_and_fails(self):
        doc = self.report(self.stl("hang_x.stl"), timeout=1)
        part = doc["parts"][0]
        self.assertEqual(part["status"], "failed")
        self.assertIn("逾時", part["reason"])

    def test_absolute_e_leaves_grams_empty(self):
        doc = self.report(self.stl("abs_x.stl"))
        part = doc["parts"][0]
        self.assertEqual(part["status"], "ok", part["reason"])
        supported = part["runs"]["supported"]
        self.assertIsNone(supported["support_g"])
        self.assertIn("M82", supported["extrusion_note"])
        self.assertIsNone(supported["features"]["Support"]["g"])
        self.assertIs(part["summary"]["needs_support"], True)  # from slice_info support_used
        self.assertIn("M82", part["summary"]["support_note"])

    def test_tilted_object_warns(self):
        part = self.report(self.stl("tilt_x.stl"))["parts"][0]
        self.assertEqual(part["status"], "ok")
        self.assertTrue(any("擺向" in w for w in part["warnings"]))
        part = self.report(self.stl("ok_y.stl"))["parts"][0]
        self.assertFalse(any("擺向" in w for w in part["warnings"]))

    def test_overrides_argv_and_sources(self):
        self.model(slicer_overrides={"sparse_infill_density": "30%", "wall_loops": 3,
                                     "enable_support": True, "ironing": False})
        self.legacy(layer_height_mm=0.16)
        doc = self.report(self.stl("ok_x.stl"))
        part = doc["parts"][0]
        argv = part["runs"]["configured"]["argv"]
        for arg in ("--sparse-infill-density=30%", "--wall-loops=3", "--enable-support=1", "--ironing=0",
                    "--layer-height=0.16"):
            self.assertIn(arg, argv)
        self.assertIsNone(part["runs"]["supported"])  # supports already on: one run
        self.assertIs(part["summary"]["support_enabled_in_settings"], True)
        sources = {o["key"]: o["source"] for o in doc["overrides"]}
        self.assertEqual(sources["wall_loops"], sr.MODEL_OVERRIDE)
        self.assertEqual(sources["layer_height"], "工作室設定")
        rows = {r["key"]: (r["value"], r["source"]) for r in part["settings_read_back"]}
        self.assertEqual(rows["enable_support"], ("1", sr.MODEL_OVERRIDE))
        self.assertEqual(rows["layer_height"], ("0.16", "工作室設定"))

    def test_layer_height_equal_to_preset_is_not_overridden(self):
        self.legacy(layer_height_mm=0.2)
        doc = self.report(self.stl("ok_x.stl"))
        self.assertEqual([o["key"] for o in doc["overrides"]], ["curr_bed_type"])

    def test_machine_default_bed_type_and_model_override(self):
        doc = self.report(self.stl("ok_x.stl"))
        self.assertIn("--curr-bed-type=Textured PEI Plate", doc["parts"][0]["runs"]["configured"]["argv"])
        self.assertEqual(doc["overrides"][0]["source"], sp.FACTORY)
        self.model(slicer_overrides={"curr_bed_type": "Cool Plate"})
        argv = self.report(self.stl("ok_x.stl"))["parts"][0]["runs"]["configured"]["argv"]
        self.assertIn("--curr-bed-type=Cool Plate", argv)
        self.assertNotIn("--curr-bed-type=Textured PEI Plate", argv)
        # No bed type in the project route: the project carries its own plate.
        self.project()
        argv = self.report(self.stl("ok_y.stl"))["parts"][0]["runs"]["configured"]["argv"]
        self.assertFalse(any(a.startswith("--curr-bed-type=Textured") for a in argv))

    def test_malformed_overrides_exit_1(self):
        self.model(slicer_overrides={"Wall-Loops": 3})
        code, _, err = self.cli("part", self.stl("ok_x.stl"), "--output", self.out)
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("slice_report: "), err)
        self.assertIn("slicer_overrides", err)
        self.model(slicer_overrides=["sparse_infill_density"])
        code, _, err = self.cli("part", self.stl("ok_x.stl"), "--output", self.out)
        self.assertEqual(code, 1)

    def test_project_route_argv(self):
        project = self.project()
        doc = self.report(self.stl("ok_x.stl"))
        self.assertEqual(doc["settings_route"], "project")
        self.assertEqual(doc["project"], "releases/r001/bambu/A1.3mf")
        part = doc["parts"][0]
        self.assertEqual(part["status"], "ok", part["reason"])
        argv = part["runs"]["configured"]["argv"]
        self.assertEqual(argv[-2:], [str(project.resolve()), str(self.parts / "ok_x.stl")])
        self.assertEqual(argv[argv.index("--skip-objects") + 1], "15,22")
        self.assertNotIn("--load-settings", argv)
        self.assertFalse((self.out / "presets").exists())
        self.assertEqual((doc["material"], doc["material_source"]), ("PLA", sr.PROJECT))
        self.assertEqual({r["source"] for r in part["settings_read_back"]}, {sr.PROJECT})
        # --no-project goes back to the presets.
        doc = self.report(self.stl("ok_x.stl"), no_project=True)
        self.assertEqual(doc["settings_route"], "presets")
        # --project relative to the model folder.
        doc = self.report(self.stl("ok_x.stl"), project="releases/r001/bambu/A1.3mf")
        self.assertEqual(doc["settings_route"], "project")

    def test_project_layer_height_is_not_overridden_by_the_preset(self):
        # The printability check derives a layer height from the process preset (0.2 here) when
        # none is set. That value must never reach a slice: the project's own 0.16 is sliced.
        self.project(layer_height="0.16")
        self.assertEqual(sp.check_layer_height(self.config, self.model_dir / "model.json", self.root,
                                               dirs=self.dirs, no_project=True)["mm"], 0.2)
        doc = self.report(self.stl("ok_x.stl"))
        self.assertEqual(doc["settings_route"], "project")
        part = doc["parts"][0]
        self.assertEqual(part["status"], "ok", part["reason"])
        self.assertFalse(any(a.startswith("--layer-height") for a in part["runs"]["configured"]["argv"]))
        self.assertEqual(doc["overrides"], [])
        rows = {r["key"]: (r["value"], r["source"]) for r in part["settings_read_back"]}
        self.assertEqual(rows["layer_height"], ("0.16", sr.PROJECT))

    def test_project_with_other_machine_is_untrusted_and_material_warns(self):
        self.project(printer_model="Bambu Lab P1S", printer_settings_id="Bambu Lab P1S 0.4 nozzle",
                     filament_type=["PETG"])
        doc = self.report(self.stl("ok_x.stl"), filament="PLA")
        self.assertTrue(any("PLA" in w and "PETG" in w for w in doc["warnings"]))
        # The fake slicer echoes the project's machine: it matches the project, so the part is trusted.
        self.assertEqual(doc["parts"][0]["status"], "ok", doc["parts"][0]["reason"])
        self.assertEqual(doc["material"], "PETG")

    def test_several_projects_skip(self):
        self.project("A1 fit.3mf")
        self.project("A1 final.3mf")
        code, out, _ = self.cli("part", self.stl("ok_x.stl"), "--output", self.out)
        self.assertEqual(code, 3)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        reason = saved["parts"][0]["reason"]
        self.assertEqual(saved["parts"][0]["status"], "skipped")
        self.assertIn("A1 fit.3mf", reason)
        self.assertIn("A1 final.3mf", reason)
        self.assertIn("[skipped]", out)

    def test_no_executable_skips_with_exit_3(self):
        code, out, _ = self.cli("part", self.stl("ok_a.stl"), self.stl("ok_b.stl"), "--output", self.out,
                                command=None)
        self.assertEqual(code, 3)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual([p["status"] for p in saved["parts"]], ["skipped", "skipped"])
        self.assertIn("找不到 Bambu Studio", saved["parts"][0]["reason"])
        self.assertIn("[skipped]", out)
        self.assertFalse((self.out / "presets").exists())

    def test_missing_slicer_path_skips(self):
        code, _, _ = self.cli("part", self.stl("ok_a.stl"), "--output", self.out, "--slicer",
                              self.base / "missing.exe", command=None)
        self.assertEqual(code, 3)

    def test_undecided_presets_skip(self):
        self.write(self.config / "workshop.local.json", {})
        doc = self.report(self.stl("ok_x.stl"))
        self.assertEqual((doc["status"], doc["exit_code"]), ("skipped", 3))
        self.assertIn("無法決定", doc["parts"][0]["reason"])

    def test_most_severe_status_across_parts(self):
        doc = self.report(self.stl("ok_a.stl"), self.stl("wrong_b.stl"))
        self.assertEqual([p["status"] for p in doc["parts"]], ["ok", "untrusted"])
        self.assertEqual((doc["status"], doc["exit_code"]), ("untrusted", 1))
        doc = self.report(self.stl("ok_a.stl"), self.stl("wrong_b.stl"), self.stl("error_c.stl"))
        self.assertEqual(doc["status"], "failed")
        self.assertTrue((self.out / "ok_a_slice-check.gcode.3mf").is_file())

    def test_same_stem_parts_get_their_own_folders(self):
        first = self.stl("ok_a.stl")
        second = box_stl(self.parts / "other" / "ok_a.stl")
        doc = self.report(first, second)
        folders = {p["runs"]["configured"]["folder"] for p in doc["parts"]}
        self.assertEqual(len(folders), 2)
        self.assertTrue((self.out / "ok_a-2_slice-check.gcode.3mf").is_file())

    def test_nothing_left_in_cwd(self):
        work = self.base / "cwd"
        work.mkdir()
        box_stl(work / "ok_cube.stl")
        before = os.getcwd()
        os.chdir(work)
        try:
            code, out, err = self.cli("part", "ok_cube.stl", "--output", self.out)
        finally:
            os.chdir(before)
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(p.name for p in work.iterdir()), ["ok_cube.stl"])
        self.assertFalse(any(self.root.glob("**/result.json")))
        self.assertIn("需要支撐", out)
        self.assertIn("以 PLA 計算", out)

    def test_relative_output_resolves_against_cwd(self):
        work = self.base / "cwd"
        box_stl(work / "ok_cube.stl")
        doc = sr.report("part", ["ok_cube.stl"], "work/slice", root=self.root, cwd=work, dirs=self.dirs,
                        command=self.command)
        self.assertEqual(doc["status"], "ok")
        self.assertTrue((work / "work" / "slice" / sr.REPORT_NAME).is_file())

    def test_step_conversion(self):
        step = self.write(self.parts / "ok_body.step", "ISO-10303-21;")

        def fails(src, dst, tolerance):
            raise sr.ConversionError("cad 服務沒有在執行，請先執行 `cad server start`")

        doc = self.report(step, converter=fails)
        part = doc["parts"][0]
        self.assertEqual((part["status"], doc["exit_code"]), ("failed", 1))
        self.assertIn("cad server start", part["reason"])
        calls = []

        def converts(src, dst, tolerance):
            calls.append((Path(src), Path(dst), tolerance))
            box_stl(Path(dst), (10, 10, 12))

        doc = self.report(step, converter=converts, tolerance=0.01)
        part = doc["parts"][0]
        self.assertEqual(part["status"], "ok", part["reason"])
        self.assertEqual(calls, [(step.resolve(), self.out / "ok_body.stl", 0.01)])
        self.assertEqual(part["mesh"], str(self.out / "ok_body.stl"))
        self.assertEqual(part["runs"]["configured"]["argv"][-1], str(self.out / "ok_body.stl"))

    def test_missing_and_unsupported_inputs_fail(self):
        doc = self.report(self.parts / "nothing.stl")
        self.assertEqual(doc["parts"][0]["status"], "failed")
        doc = self.report(self.write(self.parts / "ok.obj", "o x"))
        self.assertEqual(doc["parts"][0]["status"], "failed")

    def test_text_and_json_output(self):
        code, out, _ = self.cli("part", self.stl("support_t.stl"), "--output", self.out)
        self.assertEqual(code, 0)
        self.assertIn("Slice report for part (Bambu Studio 02.09.01.70)", out)
        self.assertIn("support_t.stl  [ok]", out)
        self.assertIn("需要支撐        是", out)
        self.assertIn("支撐用料        約", out)
        self.assertIn(f"設定            {A1} / {A1_PROCESS} / Bambu PLA Basic @BBL A1 [{sp.FACTORY}]", out)
        code, out, _ = self.cli("part", self.stl("ok_x.stl"), "--output", self.out, "--json")
        self.assertEqual(json.loads(out)["status"], "ok")


class MeshCheckTest(Workshop):
    """Whether the meshes are closed: checked before slicing, reported with exit code 5."""

    def converter(self, coarse=box_stl, fine=box_stl, calls=None):
        def convert(src, dst, tolerance):
            if calls is not None:
                calls.append((Path(dst), tolerance))
            (fine if tolerance == sr.FINE_CHECK_TOLERANCE_MM else coarse)(Path(dst))
        return convert

    def test_open_mesh_is_still_sliced_and_exits_5(self):
        mesh = holed_stl(self.parts / "ok_holed.stl")
        code, out, _ = self.cli("part", mesh, "--output", self.out)
        self.assertEqual(code, sr.MESH_NOT_CLOSED)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        part = saved["parts"][0]
        self.assertEqual((saved["status"], saved["exit_code"], saved["mesh_closed"]), ("ok", 5, False))
        self.assertEqual((part["status"], part["mesh_closed"]), ("ok", False))
        self.assertGreater(part["summary"]["total_g"], 0)
        check, = part["mesh_checks"]
        self.assertEqual((check["role"], check["tolerance_mm"], check["open_edges"], check["closed"]),
                         ("sliced", None, 3, False))
        self.assertEqual((check["open_edges_bounds"]["min"], check["open_edges_bounds"]["max"]),
                         ([0, 0, 10], [10, 10, 10]))
        self.assertIn(sr.MESH_OPEN_WARNING, part["warnings"])
        self.assertIn("網格            不封閉：切片用的網格 3 條破邊，位於 x 0–10、y 0–10、z 10–10", out)
        self.assertIn("網格不封閉：通常是零厚度的薄邊", out)

    def test_closed_stl_is_checked_once(self):
        code, out, _ = self.cli("part", self.stl("ok_cube.stl"), "--output", self.out)
        self.assertEqual(code, 0)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertIs(saved["mesh_closed"], True)
        self.assertEqual([c["role"] for c in saved["parts"][0]["mesh_checks"]], ["sliced"])
        self.assertIn("網格            封閉（切片用的網格）", out)
        self.assertNotIn("網格不封閉", out)
        self.assertFalse((self.out / "mesh-check").exists())

    def test_step_is_also_checked_at_a_fine_tolerance(self):
        step = self.write(self.parts / "ok_body.step", "ISO-10303-21;")
        calls = []
        doc = self.report(step, converter=self.converter(calls=calls))
        fine = self.out / "mesh-check" / "ok_body_0.01.stl"
        self.assertEqual(calls, [(self.out / "ok_body.stl", None), (fine, 0.01)])
        part = doc["parts"][0]
        self.assertEqual([(c["role"], c["tolerance_mm"], c["closed"]) for c in part["mesh_checks"]],
                         [("sliced", None, True), ("fine", 0.01, True)])
        self.assertEqual((doc["exit_code"], doc["mesh_closed"]), (0, True))
        # Only the mesh made at the slicing tolerance is sliced.
        self.assertEqual(part["runs"]["configured"]["argv"][-1], str(self.out / "ok_body.stl"))
        self.assertIn("封閉（切片用的網格與 0.01 mm 的網格）", sr.format_text(doc))

    def test_hole_only_in_the_fine_mesh_exits_5(self):
        step = self.write(self.parts / "ok_body.step", "ISO-10303-21;")
        doc = self.report(step, converter=self.converter(fine=holed_stl))
        part = doc["parts"][0]
        self.assertEqual([c["closed"] for c in part["mesh_checks"]], [True, False])
        self.assertEqual((part["status"], doc["exit_code"]), ("ok", 5))
        self.assertIn("不封閉：切片用的網格封閉；0.01 mm 的網格 3 條破邊，位於", sr.format_text(doc))

    def test_fine_mesh_is_not_made_twice(self):
        step = self.write(self.parts / "ok_body.step", "ISO-10303-21;")
        for tolerance in (0.01, 0.005):
            calls = []
            doc = self.report(step, converter=self.converter(calls=calls), tolerance=tolerance)
            self.assertEqual(calls, [(self.out / "ok_body.stl", tolerance)])
            self.assertEqual([(c["role"], c["tolerance_mm"]) for c in doc["parts"][0]["mesh_checks"]],
                             [("sliced", tolerance)])
        calls = []
        self.report(step, converter=self.converter(calls=calls), tolerance=0.05)
        self.assertEqual([t for _, t in calls], [0.05, 0.01])

    def test_failed_fine_conversion_only_warns(self):
        step = self.write(self.parts / "ok_body.step", "ISO-10303-21;")

        def convert(src, dst, tolerance):
            if tolerance == sr.FINE_CHECK_TOLERANCE_MM:
                raise sr.ConversionError("cad step export 失敗")
            box_stl(Path(dst))

        doc = self.report(step, converter=convert)
        part = doc["parts"][0]
        self.assertEqual((part["status"], doc["exit_code"], doc["mesh_closed"]), ("ok", 0, True))
        self.assertEqual(len(part["mesh_checks"]), 1)
        self.assertTrue(any("細網格未檢查" in w and "cad step export 失敗" in w for w in part["warnings"]))

    def test_checked_without_a_slicer(self):
        code, out, _ = self.cli("part", holed_stl(self.parts / "ok_holed.stl"), self.stl("ok_cube.stl"),
                                "--output", self.out, command=None)
        self.assertEqual(code, 5)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual([(p["status"], p["mesh_closed"]) for p in saved["parts"]],
                         [("skipped", False), ("skipped", True)])
        self.assertIn("不封閉：切片用的網格 3 條破邊", out)
        code, out, _ = self.cli("part", self.stl("ok_cube.stl"), "--output", self.out, command=None)
        self.assertEqual(code, 3)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertIs(saved["mesh_closed"], True)
        self.assertIn("封閉（切片用的網格）", out)

    def test_exit_5_comes_before_the_other_codes(self):
        holed = holed_stl(self.parts / "ok_holed.stl")
        doc = self.report(holed, self.stl("error_x.stl"))
        self.assertEqual((doc["status"], doc["exit_code"]), ("failed", 5))
        self.model(print_requirements={"supports": "none"})
        doc = self.report(holed_stl(self.parts / "support_holed.stl"))
        self.assertIs(doc["requirements_met"], False)
        self.assertEqual((doc["status"], doc["exit_code"]), ("ok", 5))
        doc = self.report(self.stl("support_t.stl"))
        self.assertEqual(doc["exit_code"], 4)

    def test_3mf_input_is_not_checked(self):
        project = self.write(self.parts / "ok_part.3mf", "PK")
        code, _, _ = self.cli("part", project, "--output", self.out, command=None)
        self.assertEqual(code, 3)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        part = saved["parts"][0]
        self.assertIsNone(part["mesh_closed"])
        self.assertIsNone(saved["mesh_closed"])
        self.assertEqual(part["mesh_checks"], [])
        self.assertTrue(any(sr.MESH_NOT_CHECKED in w and "3MF" in w for w in part["warnings"]))

    def test_winding_and_degenerate_triangles_only_warn(self):
        triangles = box_triangles()
        a, b, c = triangles[0]
        flipped = write_stl(self.parts / "ok_flipped.stl", [[a, c, b]] + triangles[1:])
        degenerate = write_stl(self.parts / "ok_degenerate.stl", triangles + [[a, a, b]])
        doc = self.report(flipped, degenerate)
        self.assertEqual((doc["exit_code"], doc["mesh_closed"]), (0, True))
        first, second = doc["parts"]
        self.assertIs(first["mesh_checks"][0]["winding_consistent"], False)
        self.assertTrue(any("繞向不一致" in w for w in first["warnings"]))
        self.assertEqual(second["mesh_checks"][0]["degenerate_triangles"], 1)
        self.assertTrue(any("1 個退化三角形" in w for w in second["warnings"]))
        self.assertNotIn(sr.MESH_OPEN_WARNING, first["warnings"] + second["warnings"])

    def test_unreadable_mesh_is_not_checked_but_still_sliced(self):
        doc = self.report(self.write(self.parts / "ok_empty.stl", "solid part\nendsolid part\n"))
        part = doc["parts"][0]
        self.assertIsNone(part["mesh_closed"])
        self.assertTrue(any(sr.MESH_NOT_CHECKED in w for w in part["warnings"]))
        self.assertEqual(part["status"], "ok", part["reason"])
        self.assertIn("網格            未檢查", sr.format_text(doc))

    def test_failed_conversion_shows_when_the_slices_are_skipped(self):
        # No Bambu Studio and the cad server is down: the part is not just "skipped", its mesh
        # was never checked and the output says so.
        step = self.write(self.parts / "ok_body.step", "ISO-10303-21;")

        def fails(src, dst, tolerance):
            raise sr.ConversionError("cad 服務沒有在執行，STEP 無法轉成網格")

        code, out, _ = self.cli("part", step, self.stl("ok_cube.stl"), "--output", self.out, command=None,
                                converter=fails)
        self.assertEqual(code, 1)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        first, second = saved["parts"]
        self.assertEqual((first["status"], first["mesh_closed"], first["mesh_checks"]), ("failed", None, []))
        self.assertIn("cad 服務沒有在執行", first["reason"])
        self.assertIn(f"{sr.MESH_NOT_CHECKED}：cad 服務沒有在執行，STEP 無法轉成網格", first["warnings"])
        self.assertEqual((second["status"], second["mesh_closed"]), ("skipped", True))
        self.assertIn("找不到 Bambu Studio", second["reason"])
        lines = out.splitlines()
        self.assertIn("網格            未檢查", lines[lines.index("  ok_body.step  [failed]") + 2])
        self.assertIn(f"提醒：{sr.MESH_NOT_CHECKED}：cad 服務沒有在執行", out)
        # With a slicer the same part fails the same way.
        doc = self.report(step, converter=fails)
        self.assertEqual((doc["parts"][0]["status"], doc["exit_code"]), ("failed", 1))
        self.assertIn(sr.MESH_NOT_CHECKED, doc["parts"][0]["warnings"][0])


class NextStepsTest(Workshop):
    """What the output tells the reader to do about each exit code, and its last line."""

    DELIVER = "可以照常交付"
    PENDING = "切片進度維持待確認"

    def run_parts(self, *files, **kwargs):
        """Run the command line; return (exit code, the disposition lines, the last line)."""
        code, out, err = self.cli("part", *files, "--output", self.out, **kwargs)
        self.assertEqual(err, "")
        lines = out.splitlines()
        steps = [line.split("：", 1)[1] for line in lines if line.startswith("處置：")]
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(saved["next_steps"], steps)
        return code, steps, lines[-1]

    def test_every_exit_code_ends_with_its_own_line(self):
        self.model(print_requirements={"supports": "none"})
        cases = {0: self.stl("ok_a.stl"), 1: self.stl("error_a.stl"), 4: self.stl("support_a.stl"),
                 5: holed_stl(self.parts / "ok_holed.stl")}
        last = {}
        for expected, mesh in cases.items():
            with self.subTest(expected):
                code, steps, last[expected] = self.run_parts(mesh)
                self.assertEqual(code, expected)
                self.assertTrue(last[expected].startswith(f"結束碼 {expected}："))
                self.assertEqual(bool(steps), expected != 0)
        code, steps, last[3] = self.run_parts(self.stl("ok_a.stl"), command=None)
        self.assertEqual((code, len(steps)), (3, 1))
        self.assertTrue(last[3].startswith("結束碼 3："))
        self.assertEqual(len({text.split("：", 1)[1] for text in last.values()}), 5)

    def test_failed_and_skipped_may_be_delivered_with_the_slice_pending(self):
        for mesh, command in ((self.stl("error_a.stl"), self.command), (self.stl("ok_a.stl"), None)):
            with self.subTest(mesh.name):
                _, steps, _ = self.run_parts(mesh, command=command)
                self.assertEqual(len(steps), 1)
                self.assertIn(self.DELIVER, steps[0])
                self.assertIn(self.PENDING, steps[0])

    def test_untrusted_numbers_are_named_as_not_counted(self):
        _, steps, _ = self.run_parts(self.stl("ok_a.stl"), self.stl("wrong_b.stl"))
        self.assertEqual(len(steps), 1)
        self.assertIn("wrong_b.stl", steps[0])
        self.assertNotIn("ok_a.stl", steps[0])
        self.assertIn("不採計", steps[0])
        self.assertIn(self.DELIVER, steps[0])

    def test_unreadable_input_is_not_reported_as_a_failed_slice(self):
        _, steps, _ = self.run_parts(self.parts / "missing.stl")
        self.assertEqual(len(steps), 1)
        self.assertIn("missing.stl", steps[0])
        self.assertIn("網格也沒有檢查", steps[0])

    def test_unmet_requirements_are_the_user_s_decision(self):
        self.model(print_requirements={"supports": "none"})
        _, steps, _ = self.run_parts(self.stl("support_a.stl"))
        self.assertEqual(len(steps), 1)
        for text in ("由使用者決定", "print_requirements", "brief.md"):
            self.assertIn(text, steps[0])
        self.assertNotIn(self.DELIVER, steps[0])

    def test_several_projects_must_be_chosen_before_delivery(self):
        self.project("A1 fit.3mf")
        self.project("A1 final.3mf")
        code, steps, _ = self.run_parts(self.stl("ok_a.stl"), self.parts / "missing.stl")
        self.assertEqual(code, 1)
        self.assertEqual(len(steps), 2)
        self.assertIn("--project", steps[0])
        self.assertIn("--no-project", steps[0])
        self.assertIn(self.PENDING, steps[0])
        self.assertNotIn(self.DELIVER, steps[1])
        code, steps, last = self.run_parts(self.stl("ok_a.stl"))
        self.assertEqual((code, len(steps)), (3, 1))
        self.assertTrue(last.startswith("結束碼 3："))
        # Either option settles it.
        for given in ({"no_project": True}, {"project": "releases/r001/bambu/A1 fit.3mf"}):
            with self.subTest(given):
                self.assertEqual(self.report(self.stl("ok_a.stl"), **given)["exit_code"], 0)

    def test_nothing_is_said_to_be_deliverable_beside_an_open_mesh(self):
        code, steps, last = self.run_parts(holed_stl(self.parts / "ok_holed.stl"), command=None)
        self.assertEqual(code, 5)
        self.assertEqual(len(steps), 2)
        self.assertIn("封閉後才交付", steps[0])
        self.assertIn("基線", steps[0])
        self.assertFalse(any(self.DELIVER in step for step in steps))
        self.assertTrue(last.startswith("結束碼 5："))

    def test_no_report_says_so_on_stderr(self):
        self.model(print_requirements={"supports": "maybe"})
        code, out, err = self.cli("part", self.stl("ok_a.stl"), "--output", self.out)
        self.assertEqual((code, out), (1, ""))
        lines = err.splitlines()
        self.assertTrue(lines[-2].startswith("處置："))
        self.assertEqual(lines[-1], "結束碼 1：沒有產生報告")

    def test_json_output_stays_json(self):
        code, out, _ = self.cli("part", self.stl("error_a.stl"), "--output", self.out, "--json")
        self.assertEqual(code, 1)
        self.assertEqual(len(json.loads(out)["next_steps"]), 1)


class RetryTest(Workshop):
    """A slicer process that dies without a result.json is run once more; reported errors are not."""

    def test_crash_then_success(self):
        doc = self.report(self.stl("crash_x.stl"))
        part = doc["parts"][0]
        self.assertEqual((part["status"], doc["exit_code"]), ("ok", 0), part["reason"])
        configured, supported = part["runs"]["configured"], part["runs"]["supported"]
        self.assertEqual(configured["attempts"], 2)
        self.assertEqual(configured["first_failure"]["exit_code"], 7)
        self.assertIn("access violation", configured["first_failure"]["stderr"])
        self.assertEqual((supported["attempts"], supported["first_failure"]), (1, None))
        notes = [w for w in part["warnings"] if "重試後成功" in w]
        self.assertEqual(len(notes), 1)
        self.assertIn("照設定那次", notes[0])
        self.assertIn("結束碼 7", notes[0])
        self.assertEqual(self.slicer_calls(), ["crash_x.stl"] * 3)
        self.assertIn("重試後成功", sr.format_text(doc))

    def test_crash_twice_fails(self):
        doc = self.report(self.stl("dead_x.stl"))
        part = doc["parts"][0]
        self.assertEqual((part["status"], doc["exit_code"]), ("failed", 1))
        self.assertIn("重試一次後仍然失敗", part["reason"])
        self.assertIn("結束碼 7", part["reason"])
        self.assertEqual(part["runs"]["configured"]["attempts"], 2)
        self.assertEqual(self.slicer_calls(), ["dead_x.stl"] * 2)

    def test_reported_error_is_not_retried(self):
        doc = self.report(self.stl("error_x.stl"))
        run = doc["parts"][0]["runs"]["configured"]
        self.assertEqual((run["attempts"], run["first_failure"], run["return_code"]), (1, None, -6))
        self.assertEqual(self.slicer_calls(), ["error_x.stl"])

    def test_timeout_is_not_retried(self):
        doc = self.report(self.stl("hang_x.stl"), timeout=1)
        self.assertEqual(doc["parts"][0]["runs"]["configured"]["attempts"], 1)
        self.assertEqual(self.slicer_calls(), ["hang_x.stl"])


class RefusedSettingsTest(Workshop):
    """Settings the slicer does not take: said so, not retried, and the refused ones are named."""

    def refused(self, mesh="ok_x.stl", **overrides):
        self.model(slicer_overrides=overrides)
        doc = self.report(self.stl(mesh))
        return doc, doc["parts"][0]

    def test_refusal_is_not_a_crash_and_lists_every_override(self):
        doc, part = self.refused(brim_type="foo", wall_loops=3)
        run = part["runs"]["configured"]
        self.assertEqual((part["status"], doc["exit_code"], run["attempts"], run["refused"]), ("failed", 1, 1, True))
        self.assertIn("不接受這次的設定（結束碼 -2）", part["reason"])
        for text in ("brim_type=foo［模型覆寫］", "wall_loops=3［模型覆寫］", "curr_bed_type=Textured PEI Plate［原廠預設］"):
            self.assertIn(text, part["reason"])
        self.assertNotIn("異常結束", part["reason"])
        self.assertEqual(self.slicer_calls().count("ok_x.stl"), 1)
        self.assertEqual(part["refused_overrides"], ["brim_type"])
        self.assertEqual(len(doc["next_steps"]), 1)
        self.assertIn("slicer_overrides", doc["next_steps"][0])

    def test_valid_combination_is_not_blamed(self):
        # In any order: solid infill is refused until the pattern is there too.
        for order in (("sparse_infill_density", "sparse_infill_pattern", "brim_type"),
                      ("brim_type", "sparse_infill_density", "sparse_infill_pattern")):
            with self.subTest(order[0]):
                values = {"sparse_infill_density": "100%", "sparse_infill_pattern": "zig-zag", "brim_type": "foo"}
                _, part = self.refused(**{key: values[key] for key in order})
                self.assertEqual(part["refused_overrides"], ["brim_type"])
                self.assertNotIn(sr.SOLID_INFILL_HINT, part["reason"])

    def test_solid_infill_without_a_pattern_gets_the_way_out(self):
        _, part = self.refused(sparse_infill_density="100%", brim_type="foo")
        self.assertEqual(part["refused_overrides"], ["sparse_infill_density", "brim_type"])
        self.assertIn(sr.SOLID_INFILL_HINT, part["reason"])
        _, part = self.refused(sparse_infill_density="100%", sparse_infill_pattern="grid")
        self.assertNotIn(sr.SOLID_INFILL_HINT, part["reason"])

    def test_refused_preset_is_not_blamed_on_the_overrides(self):
        self.preset("process", A1_PROCESS, layer_height="0.2", enable_support="0", brim_type="foo")
        _, part = self.refused(wall_loops=3)
        self.assertEqual(part["refused_overrides"], [])
        self.assertIn("不加任何覆寫也被拒絕", part["reason"])
        # Without any override there is no list to print.
        self.preset("machine", "Bambu Lab A1", type="machine_model")
        _, part = self.refused()
        self.assertIn("設定檔本身被拒絕", part["reason"])
        self.assertNotIn("本次的覆寫", part["reason"])

    def test_two_parts_are_diagnosed_once(self):
        self.model(slicer_overrides={"brim_type": "foo"})
        doc = self.report(self.stl("ok_a.stl"), self.stl("ok_b.stl"))
        self.assertEqual([p["refused_overrides"] for p in doc["parts"]], [["brim_type"]] * 2)
        # One bare try, one per override, and the refused one again after the bed type was kept.
        self.assertEqual(self.slicer_calls().count("settings-probe.stl"), 4)

    def test_bad_parameters_list_the_overrides(self):
        _, part = self.refused(layer_height=0.9)
        self.assertEqual(part["runs"]["configured"]["return_code"], -51)
        self.assertIn("Incorrect slicing parameters。本次的覆寫：layer_height=0.9［模型覆寫］", part["reason"])
        self.assertNotIn("settings-probe.stl", self.slicer_calls())

    def test_a_try_without_a_verdict_is_neither_taken_nor_refused(self):
        real, state = sr.run_slicer, {}

        def slicer(command, args, folder, timeout):
            if "settings-probe" in str(folder):
                state["tries"] = state.get("tries", 0) + 1
                if state["tries"] in state["bad"]:
                    Path(folder).mkdir(parents=True, exist_ok=True)
                    (Path(folder) / "result.json").unlink(missing_ok=True)
                    return {"argv": args, "folder": str(folder), "timed_out": state["timeout"], "error": None,
                            "exit_code": None if state["timeout"] else 7}
            return real(command, args, folder, timeout)

        # The second try is brim_type alone: read as taken, it would put the blame on every other override.
        for bad, timeout, refused in (((2,), False, ["brim_type"]), ((2, 3), False, []), ((2,), True, [])):
            with self.subTest(bad=bad, timeout=timeout), mock.patch.object(sr, "run_slicer", slicer):
                state.clear()
                state.update(bad=bad, timeout=timeout)
                _, part = self.refused(brim_type="foo", wall_loops=3)
                self.assertEqual(part["refused_overrides"], refused)
                self.assertEqual("無法逐項診斷" in part["reason"], not refused)

    def test_the_diagnosis_leaves_a_part_of_the_same_name_alone(self):
        self.model(slicer_overrides={"brim_type": "foo"})
        doc = self.report(self.stl("settings-probe.stl"))
        self.assertEqual(doc["parts"][0]["refused_overrides"], ["brim_type"])
        self.assertTrue(Path(doc["parts"][0]["runs"]["configured"]["folder"]).is_dir())
        self.assertFalse(list(self.base.rglob("runs/settings-probe/probe.gcode.3mf")))

    def test_the_probe_is_a_closed_cube_facing_out(self):
        measured = sr.measure_mesh.measure(sr.probe_mesh(self.base / "probe.stl"))
        self.assertEqual((measured["watertight"], measured["normals"], measured["volume_mm3"]), (True, "outward", 1000))

    def test_an_unreadable_file_fails_alone(self):
        self.model()
        real = sr.file_record.describe

        def describe(path):
            if Path(path).name == "ok_a.stl":
                raise PermissionError("locked")
            return real(path)
        with mock.patch.object(sr.file_record, "describe", describe):
            doc = self.report(self.stl("ok_a.stl"), self.stl("ok_b.stl"))
        self.assertEqual([p["status"] for p in doc["parts"]], ["failed", "ok"])
        self.assertIn("無法讀取輸入檔", doc["parts"][0]["reason"])

    def test_missing_file_code_is_not_a_refusal(self):
        for code, refused, died in ((-2, True, False), (254, True, False), (-3, False, True), (7, False, True)):
            with self.subTest(code):
                outcome = {"argv": [], "folder": str(self.base), "exit_code": code, "timed_out": False, "error": None}
                self.assertEqual(sr.read_run(outcome, "x.3mf")["refused"], refused)
                self.assertEqual(sr.crashed(outcome), died)


class ReadBackTest(Workshop):
    def test_every_override_is_compared_with_the_gcode(self):
        self.model(slicer_overrides={"wall_loops": 2.5, "fan_max_speed": 60, "not_echoed": 1})
        doc = self.report(self.stl("ok_x.stl"))
        part = doc["parts"][0]
        self.assertEqual((part["status"], doc["exit_code"]), ("ok", 0))  # reminders, not a verdict
        self.assertEqual([w for w in part["warnings"] if "覆寫" in w], [
            "覆寫 wall_loops=2.5 沒有照設定生效：G-code 裡是 2",
            "覆寫 not_echoed=1 未回讀：G-code 沒有這個設定，無法確認是否生效"])
        rows = {row["key"]: row["value"] for row in part["settings_read_back"]}
        self.assertEqual((rows["wall_loops"], rows["fan_max_speed"], rows["not_echoed"]), ("2", "60", None))

    def test_the_same_value_in_another_form_is_no_difference(self):
        for wanted, have in (("60", "60.0"), ("30%", "30"), ("3", "3.0,3.0"), ("PLA", '"PLA";"PLA"'), ("1", "true"),
                             ("Textured PEI Plate", "Textured PEI Plate")):
            self.assertTrue(sr.same_setting(wanted, have), (wanted, have))
        for wanted, have in (("2.5", "2"), ("grid", "gyroid"), ("1", ""), ("0.2", "0.20001")):
            self.assertFalse(sr.same_setting(wanted, have), (wanted, have))

    def test_more_than_one_plate_is_not_counted(self):
        doc = self.report(self.stl("plates_x.stl"))
        part = doc["parts"][0]
        self.assertEqual((part["status"], doc["exit_code"], part["plates"]), ("untrusted", 1, 2))
        self.assertIn("切成 2 盤", part["reason"])
        self.assertNotIn("設定與預期不同", part["reason"])
        self.assertEqual(len(doc["next_steps"]), 1)
        self.assertIn("只含第一盤，不採計", doc["next_steps"][0])

    def test_times_of_several_parts_do_not_add_up(self):
        self.assertIn(sr.SEVERAL_PARTS_TIME, sr.format_text(self.report(self.stl("ok_a.stl"), self.stl("ok_b.stl"))))
        self.assertNotIn(sr.SEVERAL_PARTS_TIME, sr.format_text(self.report(self.stl("ok_a.stl"))))

    def test_the_report_names_the_file_it_is_about(self):
        mesh = self.stl("ok_a.stl")
        parts = self.report(mesh, self.parts / "missing.stl")["parts"]
        self.assertEqual(parts[0]["input_file"], {"name": "ok_a.stl", "bytes": mesh.stat().st_size,
                                                  "sha256": hashlib.sha256(mesh.read_bytes()).hexdigest()})
        self.assertIsNone(parts[1]["input_file"])


class BusyOutputTest(Workshop):
    """Leftovers of an earlier run that cannot be removed."""

    def busy(self, *names, times=None):
        """Patch rmtree to fail for folders under a path part in `names`, `times` times each (None: always)."""
        real, seen = shutil.rmtree, {}

        def rmtree(path, *args, **kwargs):
            path = Path(path)
            if any(name in path.parts for name in names):
                seen[path] = seen.get(path, 0) + 1
                if times is None or seen[path] <= times:
                    raise PermissionError(32, "程序無法存取檔案，因為檔案正由另一個程序使用。", str(path))
            return real(path, *args, **kwargs)

        self.patch(sr.shutil, "rmtree", rmtree)
        self.patch(sr.time, "sleep", lambda seconds: None)
        return seen

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_one_part_with_a_busy_folder_fails_alone(self):
        files = [self.stl("ok_a.stl"), self.stl("ok_b.stl")]
        self.assertEqual(self.report(*files)["status"], "ok")
        seen = self.busy("ok_b")
        doc = self.report(*files)
        first, second = doc["parts"]
        self.assertEqual((first["status"], second["status"], doc["exit_code"]), ("ok", "failed", 1))
        folder = self.out / "runs" / "ok_b" / "configured"
        self.assertIn(f"無法清除上一次的輸出 {folder}", second["reason"])
        self.assertIn("正由另一個程序使用", second["reason"])
        self.assertIn("--output", second["reason"])
        self.assertEqual(seen[folder], sr.CLEAR_TRIES)
        self.assertEqual(second["runs"]["configured"]["attempts"], 1)

    def test_a_folder_busy_for_a_moment_is_cleared(self):
        mesh = self.stl("ok_a.stl")
        self.report(mesh)
        seen = self.busy("ok_a", times=2)
        doc = self.report(mesh)
        self.assertEqual((doc["status"], doc["exit_code"]), ("ok", 0), doc["parts"][0]["reason"])
        self.assertEqual(seen[self.out / "runs" / "ok_a" / "configured"], 3)

    def test_busy_converted_mesh_fails_the_part(self):
        step = self.write(self.parts / "ok_body.step", "ISO-10303-21;")
        old = self.out / "ok_body.stl"
        box_stl(old)
        real = Path.unlink

        def unlink(path, *args, **kwargs):
            if Path(path) == old:
                raise PermissionError(32, "busy", str(path))
            return real(path, *args, **kwargs)

        self.patch(Path, "unlink", unlink)
        self.patch(sr.time, "sleep", lambda seconds: None)
        doc = self.report(step, converter=lambda src, dst, tolerance: box_stl(Path(dst)))
        part = doc["parts"][0]
        self.assertEqual((part["status"], doc["exit_code"]), ("failed", 1))
        self.assertIn(f"無法清除上一次的輸出 {old}", part["reason"])

    def test_check_copy_that_cannot_be_written_keeps_the_results(self):
        # The earlier _slice-check.gcode.3mf is open in another program and refuses writing.
        def copyfile(src, dst, *args, **kwargs):
            raise PermissionError(13, "Permission denied", str(dst))

        self.patch(sr.shutil, "copyfile", copyfile)
        doc = self.report(self.stl("ok_a.stl"), self.stl("ok_b.stl"))
        self.assertEqual((doc["status"], doc["exit_code"]), ("ok", 0))
        for part in doc["parts"]:
            self.assertGreater(part["summary"]["total_g"], 0)
            self.assertEqual(part["slice_check_3mf"], part["runs"]["configured"]["sliced_3mf"])
            self.assertTrue(any("_slice-check.gcode.3mf" in w and "Permission denied" in w for w in part["warnings"]))
        self.assertTrue((self.out / sr.REPORT_NAME).is_file())

    def test_report_that_cannot_be_written_names_what_failed(self):
        with mock.patch.object(sr, "finish", side_effect=PermissionError(13, "Permission denied")):
            code, _, err = self.cli("part", self.stl("ok_a.stl"), "--output", self.out)
        self.assertEqual(code, 1)
        self.assertIn("slice_report: 無法寫入輸出資料夾或報告", err)


class RequirementsTest(Workshop):
    """print_requirements judged against the fake slicer's figures.

    The fake reports 900 s and 0.30 g for the configured run and, for support_ parts, 1020 s and
    0.45 g for the run with supports on.
    """

    def entries(self, part):
        return {e["key"]: e for e in part["requirements"]}

    def test_requirements_met_is_unknown_when_a_part_was_not_checked(self):
        def part(*results):
            return {"requirements": [{"result": r} for r in results]}

        self.assertIs(sr.requirements_met([part("pass", "not_set")]), True)
        self.assertIs(sr.requirements_met([part("pass"), part("fail")]), False)
        self.assertIsNone(sr.requirements_met([part("pass"), part("not_checked")]))
        self.assertIsNone(sr.requirements_met([part("not_set")]))
        self.assertIs(sr.requirements_met([part("not_checked"), part("fail")]), False)

    def test_supports_none_without_support_passes(self):
        self.model(print_requirements={"supports": "none", "orientation": "平面朝下"})
        code, out, _ = self.cli("part", self.stl("ok_cube.stl"), "--output", self.out)
        self.assertEqual(code, 0)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(saved["exit_code"], 0)
        self.assertIs(saved["requirements_met"], True)
        self.assertEqual(saved["print_requirements"], {"supports": "none", "orientation": "平面朝下"})
        part = saved["parts"][0]
        self.assertEqual([e["key"] for e in part["requirements"]], ["supports", "max_time_min", "max_filament_g"])
        supports = self.entries(part)["supports"]
        self.assertEqual((supports["required"], supports["measured"], supports["result"]), ("none", False, "pass"))
        self.assertEqual(self.entries(part)["max_time_min"]["result"], "not_set")
        self.assertEqual(part["orientation"], "平面朝下")
        self.assertIn("列印要求", out)
        self.assertIn("不可 → 實測不需要支撐", out)
        self.assertIn("符合", out)
        self.assertIn("用料上限      未設定", out)
        self.assertNotIn("處置：", out)

    def test_supports_none_with_support_fails_with_exit_4(self):
        self.model(print_requirements={"supports": "none"})
        code, out, _ = self.cli("part", self.stl("support_t.stl"), "--output", self.out)
        self.assertEqual(code, 4)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual((saved["status"], saved["exit_code"], saved["requirements_met"]), ("ok", 4, False))
        supports = self.entries(saved["parts"][0])["supports"]
        self.assertEqual((supports["measured"], supports["result"]), (True, "fail"))
        self.assertIn("約 0.15 g", supports["detail"])
        self.assertIn("實測需要支撐（約 0.15 g）", out)
        self.assertIn("不符合", out)
        self.assertEqual(out.count("處置：不符合列印要求"), 1)

    def test_supports_allowed_takes_figures_from_supported_run(self):
        self.model(print_requirements={"supports": "allowed", "max_time_min": 16, "max_filament_g": 0.45})
        doc = self.report(self.stl("support_t.stl"))
        entries = self.entries(doc["parts"][0])
        self.assertEqual((entries["supports"]["required"], entries["supports"]["result"]), ("allowed", "not_set"))
        self.assertIs(entries["supports"]["measured"], True)
        time = entries["max_time_min"]
        self.assertEqual((time["run"], time["measured"], time["result"]), ("supported", 17, "fail"))
        grams = entries["max_filament_g"]
        self.assertEqual((grams["run"], grams["measured"], grams["result"]), ("supported", 0.45, "pass"))
        self.assertEqual(doc["exit_code"], 4)
        # Unset supports behave like allowed: the part would be printed with supports.
        self.model(print_requirements={"supports": None, "max_time_min": 17})
        doc = self.report(self.stl("support_t.stl"))
        time = self.entries(doc["parts"][0])["max_time_min"]
        self.assertEqual((time["run"], time["result"]), ("supported", "pass"))
        self.assertEqual(self.entries(doc["parts"][0])["supports"]["result"], "not_set")
        # Supports not allowed: the part is judged as configured.
        self.model(print_requirements={"supports": "none", "max_time_min": 15})
        doc = self.report(self.stl("support_t.stl"))
        time = self.entries(doc["parts"][0])["max_time_min"]
        self.assertEqual((time["run"], time["result"]), ("configured", "pass"))

    def test_time_and_filament_limits(self):
        cases = [({"max_time_min": 15}, "max_time_min", "pass", 0),  # exactly 900 s
                 ({"max_time_min": 14.9}, "max_time_min", "fail", 4),
                 ({"max_time_min": 30}, "max_time_min", "pass", 0),
                 ({"max_filament_g": 0.3}, "max_filament_g", "pass", 0),  # exactly 0.30 g
                 ({"max_filament_g": 0.29}, "max_filament_g", "fail", 4),
                 ({"max_filament_g": 5}, "max_filament_g", "pass", 0)]
        for values, key, result, code in cases:
            with self.subTest(values):
                self.model(print_requirements=values)
                doc = self.report(self.stl("ok_x.stl"))
                entry = self.entries(doc["parts"][0])[key]
                self.assertEqual((entry["result"], entry["run"]), (result, "configured"))
                self.assertEqual(doc["exit_code"], code)
                self.assertIs(doc["requirements_met"], result == "pass")
        self.model(print_requirements={"max_time_min": 15})
        code, out, _ = self.cli("part", self.stl("ok_x.stl"), "--output", self.out)
        self.assertIn("15 分 → 實測 15 分 0 秒", out)

    def test_nothing_to_judge(self):
        doc = self.report(self.stl("support_t.stl"))
        self.assertIsNone(doc["print_requirements"])
        self.assertIsNone(doc["requirements_met"])
        self.assertEqual(doc["exit_code"], 0)
        self.assertEqual({e["result"] for e in doc["parts"][0]["requirements"]}, {"not_set"})
        code, out, _ = self.cli("part", self.stl("ok_x.stl"), "--output", self.out)
        self.assertEqual(code, 0)
        self.assertIn("列印要求：未設定，只列數字。", out)
        self.assertNotIn("    列印要求\n", out)
        self.model(print_requirements={"supports": None})
        doc = self.report(self.stl("support_t.stl"))
        self.assertIsNone(doc["requirements_met"])
        self.assertEqual(doc["exit_code"], 0)

    def test_unsliced_parts_are_not_checked(self):
        self.model(print_requirements={"supports": "none", "max_time_min": 1, "max_filament_g": 0.01})
        for name, status, code in (("error_x.stl", "failed", 1), ("wrong_x.stl", "untrusted", 1)):
            with self.subTest(status):
                doc = self.report(self.stl(name))
                self.assertEqual((doc["status"], doc["exit_code"]), (status, code))
                self.assertEqual({e["result"] for e in doc["parts"][0]["requirements"]}, {"not_checked"})
                self.assertIsNone(doc["requirements_met"])
        code, out, _ = self.cli("part", self.stl("ok_x.stl"), "--output", self.out, command=None)
        self.assertEqual(code, 3)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual({e["result"] for e in saved["parts"][0]["requirements"]}, {"not_checked"})
        self.assertIn("未判定", out)
        # A failing part among failed ones keeps the failed exit code.
        doc = self.report(self.stl("ok_a.stl"), self.stl("error_b.stl"))
        self.assertIs(doc["requirements_met"], False)
        self.assertEqual(doc["exit_code"], 1)

    def test_unknown_need_for_support_is_not_checked(self):
        part = {"status": "ok", "summary": {"needs_support": None, "support_g": None, "support_note": "M82",
                                             "support_run": "supported", "time_s": 60, "total_g": 1,
                                             "supported_time_s": None, "supported_total_g": None}}
        entries = {e["key"]: e for e in sr.judge(part, {"supports": "none", "max_time_min": 2})}
        self.assertEqual(entries["supports"]["result"], "not_checked")
        self.assertEqual(entries["max_time_min"]["result"], "pass")

    def test_one_failing_part_of_several_exits_4(self):
        self.model(print_requirements={"supports": "none"})
        code, out, _ = self.cli("part", self.stl("ok_a.stl"), self.stl("support_b.stl"), "--output", self.out)
        self.assertEqual(code, 4)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual([self.entries(p)["supports"]["result"] for p in saved["parts"]], ["pass", "fail"])
        self.assertEqual(out.count("處置：不符合列印要求"), 1)

    def test_invalid_requirements_name_the_file(self):
        bad = [{"support": "none"}, {"supports": "no"}, {"supports": False}, {"max_time_min": 0},
               {"max_time_min": "30"}, {"max_filament_g": -1}, {"max_filament_g": True},
               {"orientation": 3}, ["supports"]]
        for value in bad:
            with self.subTest(value):
                self.model(print_requirements=value)
                with self.assertRaisesRegex(sr.SettingsError, "models/part/model.json.*print_requirements"):
                    self.report(self.stl("ok_x.stl"))
        self.model(print_requirements={"max_time_min": "30"})
        code, _, err = self.cli("part", self.stl("ok_x.stl"), "--output", self.out)
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("slice_report: models/part/model.json"), err)
        self.assertIn("max_time_min", err)


def real_studio():
    dirs = sp.studio_dirs()
    if not dirs["executable"] or not dirs["install"]:
        return None
    try:
        sp.flatten("machine", A1, {"config": None, "install": dirs["install"]})
    except sp.SettingsError:
        return None
    return dirs


@unittest.skipUnless(real_studio(), "needs Bambu Studio with the Bambu Lab A1 0.4 nozzle preset")
class BambuStudioIntegrationTest(unittest.TestCase):
    def test_cube_and_upright_t(self):
        real = real_studio()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "repo"
            config = root / "config"
            config.mkdir(parents=True)
            (config / "workshop.json").write_text(json.dumps({"units": "mm", "print_defaults": NULLS}),
                                                  encoding="utf-8")
            shutil.copy(ROOT / "config" / "printer-catalog.json", config)
            (config / "workshop.local.json").write_text(json.dumps(
                {"print_defaults": {"printer": "Bambu Lab A1", "nozzle_mm": 0.4}}), encoding="utf-8")
            model = root / "models" / "part" / "model.json"
            model.parent.mkdir(parents=True)
            model.write_text(json.dumps({"name": "part", "parameters_mm": {}, "print_overrides": {}}),
                             encoding="utf-8")
            extrusion_stl(base / "cube.stl", [(0, 0), (20, 0), (20, 20), (0, 20)], [(0, 1, 2), (0, 2, 3)], 20)
            # A 10 x 10 x 20 post under a 40 x 10 x 5 slab: the slab's arms overhang.
            extrusion_stl(base / "t.stl", [(15, 0), (25, 0), (25, 20), (40, 20), (40, 25), (0, 25), (0, 20), (15, 20)],
                          [(0, 1, 2), (0, 2, 7), (6, 7, 5), (7, 2, 4), (7, 4, 5), (2, 3, 4)], 10)
            dirs = {"config": None, "install": real["install"], "executable": real["executable"]}
            doc = sr.report("part", ["cube.stl", "t.stl"], "slice", root=root, cwd=base, dirs=dirs)
            cube, tee = doc["parts"]
            self.assertEqual(cube["status"], "ok", cube["reason"])
            self.assertGreater(cube["summary"]["total_g"], 0)
            self.assertIs(cube["summary"]["needs_support"], False)
            self.assertEqual(tee["status"], "ok", tee["reason"])
            self.assertIs(tee["summary"]["needs_support"], True)
            self.assertGreater(tee["summary"]["support_g"], 0)
            self.assertFalse(any("擺向" in w for w in cube["warnings"] + tee["warnings"]))
            self.assertEqual(sorted(p.name for p in base.iterdir()), ["cube.stl", "repo", "slice", "t.stl"])
            # PETG presets refuse the command line's default Cool Plate; the machine's bed type is passed.
            doc = sr.report("part", ["cube.stl"], "petg", root=root, cwd=base, dirs=dirs, filament="PETG")
            cube = doc["parts"][0]
            self.assertEqual(cube["status"], "ok", cube["reason"])
            read = {r["key"]: r["value"] for r in cube["settings_read_back"]}
            self.assertEqual(read["filament_type"], "PETG")
            # No supports allowed: the cube meets it, the T does not.
            model.write_text(json.dumps({"name": "part", "parameters_mm": {}, "print_overrides": {},
                                         "print_requirements": {"supports": "none"}}), encoding="utf-8")
            doc = sr.report("part", ["cube.stl"], "req-cube", root=root, cwd=base, dirs=dirs)
            self.assertEqual((doc["status"], doc["exit_code"], doc["requirements_met"]), ("ok", 0, True))
            doc = sr.report("part", ["t.stl"], "req-t", root=root, cwd=base, dirs=dirs)
            self.assertEqual((doc["status"], doc["exit_code"], doc["requirements_met"]), ("ok", 4, False))
            self.assertEqual(doc["parts"][0]["requirements"][0]["result"], "fail")


class MeshFixtureTest(unittest.TestCase):
    def test_extrusions_are_closed_and_outward(self):
        from tools import measure_mesh
        with tempfile.TemporaryDirectory() as tmp:
            t = extrusion_stl(Path(tmp) / "t.stl",
                              [(15, 0), (25, 0), (25, 20), (40, 20), (40, 25), (0, 25), (0, 20), (15, 20)],
                              [(0, 1, 2), (0, 2, 7), (6, 7, 5), (7, 2, 4), (7, 4, 5), (2, 3, 4)], 10)
            data = measure_mesh.measure(t)
            self.assertTrue(data["valid"])
            self.assertEqual(data["normals"], "outward")
            self.assertEqual(data["bounds"]["size"], [40.0, 10.0, 25.0])
            self.assertAlmostEqual(data["volume_mm3"], 10 * 20 * 10 + 40 * 5 * 10)


class WithdrawnReleaseTest(Workshop):
    """model.json release_status: a withdrawn release's project is never picked unnoticed."""

    RECORD = {"status": "withdrawn", "reason": "裝不上", "date": "2026-12-12"}
    SAID = "（2026-12-12 作廢：裝不上）"

    def withdraw(self, *names, **extra):
        self.model(release_status={name: dict(self.RECORD, **extra) for name in names})

    def test_newest_project_of_a_withdrawn_release_is_passed_over(self):
        self.project(release="r002", layer_height="0.28")
        older = self.project(release="r001")
        self.withdraw("r002")
        code, out, err = self.cli("part", self.stl("ok_x.stl"), "--output", self.out)
        self.assertEqual(code, 0, err)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        note = f"略過作廢版本 r002{self.SAID}的切片專案 1 個，改用 r001 的專案。"
        self.assertEqual((saved["settings_route"], saved["project"]), ("project", "releases/r001/bambu/A1.3mf"))
        self.assertEqual(saved["warnings"].count(note), 1)
        self.assertIn(str(older.resolve()), saved["parts"][0]["runs"]["configured"]["argv"])
        self.assertEqual(out.count("提醒：" + note), 1)

    def test_only_a_withdrawn_release_has_projects(self):
        self.project(release="r001")
        self.withdraw("r001", superseded_by="r002")
        (self.model_dir / "releases" / "r002").mkdir()
        doc = self.report(self.stl("ok_x.stl"))
        self.assertEqual((doc["settings_route"], doc["project"], doc["exit_code"]), ("presets", None, 0))
        self.assertIn("略過作廢版本 r001（2026-12-12 作廢：裝不上；取代版本 r002）的切片專案 1 個，"
                      "沒有其他版本存有專案。", doc["warnings"])
        # --no-project never looked: nothing to say.
        doc = self.report(self.stl("ok_x.stl"), no_project=True)
        self.assertFalse(any("作廢" in w for w in doc["warnings"]))

    def test_named_project_of_a_withdrawn_release_is_used(self):
        project = self.project(release="r001")
        self.project(release="r002")
        self.withdraw("r001")
        for given in ("releases/r001/bambu/A1.3mf", str(project)):
            with self.subTest(given):
                doc = self.report(self.stl("ok_x.stl"), project=given)
                self.assertEqual((doc["project"], doc["status"], doc["exit_code"]),
                                 ("releases/r001/bambu/A1.3mf", "ok", 0))
                self.assertEqual(doc["warnings"].count(f"指定的切片專案屬於作廢版本 r001{self.SAID}，仍照指定使用。"), 1)

    def test_input_file_of_a_withdrawn_release_is_sliced_with_a_reminder(self):
        self.withdraw("r001")
        old = box_stl(self.model_dir / "releases" / "r001" / "ok_old.stl")
        code, out, err = self.cli("part", old, self.stl("ok_new.stl"), "--output", self.out)
        self.assertEqual(code, 0, err)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        note = f"輸入檔 ok_old.stl 在作廢版本 r001{self.SAID}的資料夾內，仍照指定處理。"
        first, second = saved["parts"]
        self.assertEqual((first["status"], second["status"]), ("ok", "ok"))
        self.assertIn(note, first["warnings"])
        self.assertFalse(any("作廢" in w for w in second["warnings"] + saved["warnings"]))
        self.assertEqual(out.count("提醒：" + note), 1)

    def test_reminders_are_kept_when_nothing_is_sliced(self):
        self.withdraw("r001", "r09")
        old = box_stl(self.model_dir / "releases" / "r001" / "ok_old.stl")
        code, _, _ = self.cli("part", old, "--output", self.out, command=None)
        self.assertEqual(code, 3)
        saved = json.loads((self.out / sr.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(saved["warnings"], ["release_status 記了 r09，但 releases/r09/ 不存在。"])
        self.assertTrue(any("作廢版本 r001" in w for w in saved["parts"][0]["warnings"]))

    def test_a_release_without_a_folder_is_said_once_on_the_presets_route(self):
        # The workshop's settings are resolved again for the presets, and say the same reminder.
        self.withdraw("r09")
        note = "release_status 記了 r09，但 releases/r09/ 不存在。"
        for no_project in (False, True):
            with self.subTest(no_project=no_project):
                doc = self.report(self.stl("ok_x.stl"), no_project=no_project)
                self.assertEqual((doc["settings_route"], doc["exit_code"]), ("presets", 0))
                self.assertEqual(doc["warnings"].count(note), 1)
        code, out, err = self.cli("part", self.stl("ok_x.stl"), "--output", self.out)
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("提醒：" + note), 1)

    def test_malformed_status_exits_1(self):
        self.model(release_status={"r001": {"status": "withdrawn", "reason": "x"}})
        code, out, err = self.cli("part", self.stl("ok_x.stl"), "--output", self.out)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("release_status.r001.date", err)
        self.assertFalse(self.slicer_calls())


if __name__ == "__main__":
    unittest.main()
