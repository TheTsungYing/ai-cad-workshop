"""Tests for tools/strength_check.py.

The unit tests need no cad: a fake cad answers `doctor --json`, lists the faces of a 60 x 10 x 5 mm
block and, for a solve, writes a result.json, result.vtu and result.glb in the format cad 0.11.22
writes (a VTU with UInt64 headers and base64 binary arrays; a GLB in metres, Y up, with the scaled
deformation added). The block is split into tetrahedra on a 1 mm grid and its stress is a known
function, so what the tool must read beyond a distance from the held faces' edges is known.

SolveTest runs a real `cad step solve` on a cantilever; it is skipped unless cad is on PATH, the cad
server is running (to build the STEP) and `cad doctor --json` says calculix is `ok`. It never passes
--allow-download.
"""

import base64
import contextlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

from tools import strength_check as sc

ROOT = Path(__file__).resolve().parents[1]
MATERIALS = ROOT / "config" / "print-materials.json"
TEMPLATE = ROOT / "templates" / "strength.json"
L, W, H = 60, 10, 5
FACE_NAMES = ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")
REFS = [f"block/f:{name}" for name in FACE_NAMES]
# face -> (fixed axis, value, outward normal)
FACE_GEOMETRY = {"xmin": (0, 0, (-1, 0, 0)), "xmax": (0, L, (1, 0, 0)), "ymin": (1, 0, (0, -1, 0)),
                 "ymax": (1, W, (0, 1, 0)), "zmin": (2, 0, (0, 0, -1)), "zmax": (2, H, (0, 0, 1))}
SIZES = (L, W, H)
DOCTOR_OK = {"ok": True, "version": "0.11.22", "checks": [
    {"name": "kernel", "status": "ok", "detail": "OK"},
    {"name": "netgen", "status": "info", "detail": "cad[netgen] 0.11.22, made on first need in C:\\cache\\b706: ..."},
    {"name": "calculix", "status": "ok", "detail": "cad[calculix] 0.11.22 in C:\\cache\\e709"}]}
DOCTOR_MISSING = {"ok": True, "version": "0.11.22", "checks": [
    {"name": "calculix", "status": "info",
     "detail": "cad[calculix] 0.11.22, made on first need in C:\\cache\\e709d5b1: the first command that needs it"}]}
UPDATE_NOTE = "cad: this cad is 0.11.22 and has not been able to update itself to 0.11.25 (uv's output names no cause cad knows)\n"
MESH_ERROR = ("face block/f:ymax (area 600.0 mm^2 at (30.0, 10.0, 2.5)) has 0 geometric matches in the mesher's "
              "faces; cannot place loads on it")


# ---------------------------------------------------------------------------
# Synthetic results


def grid_points():
    return [(float(x), float(y), float(z)) for z in range(H + 1) for y in range(W + 1) for x in range(L + 1)]


def node_index(x, y, z):
    return x + (L + 1) * (y + (W + 1) * z)


def tetrahedra():
    """Every 1 mm cube split into six tetrahedra around its main diagonal."""
    cells = []
    for z in range(H):
        for y in range(W):
            for x in range(L):
                v = [node_index(x + (i & 1), y + ((i >> 1) & 1), z + ((i >> 2) & 1)) for i in range(8)]
                for a, b in ((1, 3), (1, 5), (2, 3), (2, 6), (4, 5), (4, 6)):
                    cells.append((v[0], v[a], v[b], v[7]))
    return cells


def b64_array(code, values):
    raw = struct.pack(f"<{len(values)}{code}", *values)
    return base64.b64encode(struct.pack("<Q", len(raw)) + raw).decode("ascii")


def write_vtu(path, points, stress, displacement):
    cells = tetrahedra()
    flat = [c for p in points for c in p]
    connectivity = [i for cell in cells for i in cell]
    offsets = list(range(4, 4 * len(cells) + 1, 4))
    text = "\n".join([
        '<?xml version="1.0"?>',
        '<VTKFile type="UnstructuredGrid" version="1.0" byte_order="LittleEndian" header_type="UInt64">',
        "<UnstructuredGrid>",
        f'<Piece NumberOfPoints="{len(points)}" NumberOfCells="{len(cells)}">',
        f'<Points><DataArray type="Float64" NumberOfComponents="3" format="binary">{b64_array("d", flat)}</DataArray></Points>',
        "<Cells>",
        f'<DataArray type="Int64" Name="connectivity" format="binary">{b64_array("q", connectivity)}</DataArray>',
        f'<DataArray type="Int64" Name="offsets" format="binary">{b64_array("q", offsets)}</DataArray>',
        f'<DataArray type="UInt8" Name="types" format="binary">{b64_array("B", [10] * len(cells))}</DataArray>',
        "</Cells>",
        '<PointData Scalars="von_mises" Vectors="displacement">',
        f'<DataArray type="Float64" Name="von_mises" format="binary">{b64_array("d", stress)}</DataArray>',
        f'<DataArray type="Float64" Name="displacement" NumberOfComponents="3" format="binary">'
        f'{b64_array("d", [c for d in displacement for c in d])}</DataArray>',
        "</PointData>", "</Piece>", "</UnstructuredGrid>", "</VTKFile>", ""])
    Path(path).write_text(text, encoding="ascii")


def surface():
    """(points, face index per point, triangles) of the block's skin, one copy of a vertex per face."""
    points, faces, triangles = [], [], []
    for index, name in enumerate(FACE_NAMES):
        axis, value, _ = FACE_GEOMETRY[name]
        a, b = [i for i in range(3) if i != axis]
        start = len(points)
        for j in range(SIZES[b] + 1):
            for i in range(SIZES[a] + 1):
                p = [0.0, 0.0, 0.0]
                p[axis], p[a], p[b] = float(value), float(i), float(j)
                points.append(tuple(p))
                faces.append(index)
        row = SIZES[a] + 1
        for j in range(SIZES[b]):
            for i in range(SIZES[a]):
                q = start + i + j * row
                triangles += [(q, q + 1, q + row + 1), (q, q + row + 1, q + row)]
    return points, faces, triangles


def gltf(vector):
    """Part mm (Z up) -> glTF metres (Y up)."""
    return (vector[0] / 1000.0, vector[2] / 1000.0, -vector[1] / 1000.0)


def write_glb(path, field, displacement, study, scale=5.0):
    points, faces, triangles = surface()
    stress = [field(p) for p in points]
    peak = max(stress) or 1.0
    moved = [gltf(displacement(p)) for p in points]
    positions = [tuple(g + scale * m for g, m in zip(gltf(p), d)) for p, d in zip(points, moved)]
    normals = [gltf(FACE_GEOMETRY[FACE_NAMES[f]][2]) for f in faces]
    columns = {
        "POSITION": ("VEC3", 5126, [c for p in positions for c in p]),
        "NORMAL": ("VEC3", 5126, [c * 1000 for n in normals for c in n]),
        "TEXCOORD_0": ("VEC2", 5126, [c for s in stress for c in (s / peak, 0.5)]),
        "_VON_MISES": ("SCALAR", 5126, stress),
        "_DISPLACEMENT": ("VEC3", 5126, [c for d in moved for c in d]),
        "_FACE": ("SCALAR", 5126, [float(f) for f in faces]),
    }
    binary, views, accessors, attributes = bytearray(), [], [], {}
    for name, (kind, component, values) in columns.items():
        data = struct.pack(f"<{len(values)}f", *values)
        views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(data), "target": 34962})
        accessor = {"bufferView": len(views) - 1, "componentType": component,
                    "count": len(values) // sc.GLTF_WIDTH[kind], "type": kind}
        if name == "POSITION":
            accessor["min"] = [min(p[i] for p in positions) for i in range(3)]
            accessor["max"] = [max(p[i] for p in positions) for i in range(3)]
        accessors.append(accessor)
        attributes[name] = len(accessors) - 1
        binary += data
    indices = struct.pack(f"<{3 * len(triangles)}I", *[i for t in triangles for i in t])
    views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(indices), "target": 34963})
    accessors.append({"bufferView": len(views) - 1, "componentType": 5125, "count": 3 * len(triangles), "type": "SCALAR"})
    binary += indices
    doc = {"asset": {"version": "2.0", "generator": "cad solve"}, "scene": 0, "scenes": [{"nodes": [0]}],
           "nodes": [{"mesh": 0, "name": "block von Mises"}],
           "materials": [{"name": "fea ramp", "pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 1]}}],
           "buffers": [{"byteLength": len(binary)}], "bufferViews": views, "accessors": accessors,
           "meshes": [{"name": "block von Mises",
                       "extras": {"generator": "cad solve", "deformation_scale": scale, "faces": REFS,
                                  "study": {"fixtures": study["fixtures"], "loads": study["loads"]}},
                       "primitives": [{"attributes": attributes, "indices": len(accessors) - 1, "material": 0,
                                       "mode": 4}]}]}
    Path(path).write_bytes(sc.join_glb(doc, binary))


def faces_of(point):
    found = []
    for index, name in enumerate(FACE_NAMES):
        axis, value, _ = FACE_GEOMETRY[name]
        if abs(point[axis] - value) < 1e-9:
            found.append(REFS[index])
    return found


def listing():
    faces = []
    for index, name in enumerate(FACE_NAMES):
        axis, value, normal = FACE_GEOMETRY[name]
        a, b = [i for i in range(3) if i != axis]
        center = [L / 2, W / 2, H / 2]
        center[axis] = value
        faces.append({"ref": REFS[index], "area_mm2": float(SIZES[a] * SIZES[b]), "center_mm": center,
                      "surface": "plane", "normal": [float(n) for n in normal], "hint": f"plane, {name}"})
    return faces


def edge_field(p):
    """Peak 150 at the corner (0, 0, 0); falls along X; unique maximum away from the corner."""
    x, y, z = p
    return 50 - x - 0.1 * abs(y - 5) - 0.1 * abs(z - 2) + (100 if p == (0.0, 0.0, 0.0) else 0)


def far_field(p):
    x, y, z = p
    return 10 + x - 0.1 * abs(y - 5) - 0.1 * abs(z - 2)


def steep_field(p):
    return 100 / (1 + p[0])


def scaled(field, factor):
    return lambda p: factor * field(p)


def bending(p):
    return (0.0, 0.0, -0.002 * p[0] * p[0])


def edge_distance(p):
    """Exact distance from a grid node to the outline of the end face x = 0 (10 x 5)."""
    x, y, z = p
    inside = min(y, W - y, z, H - z)
    return math.sqrt(x * x + inside * inside)


def write_results(out, study, field, findings=("yields",)):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    points = grid_points()
    stress = [field(p) for p in points]
    moves = [bending(p) for p in points]
    write_vtu(out / "result.vtu", points, stress, moves)
    write_glb(out / "result.glb", field, bending, study)
    peak_index = max(range(len(points)), key=lambda i: stress[i])
    peak_at = points[peak_index]
    lengths = [math.sqrt(sum(c * c for c in m)) for m in moves]
    far = max(range(len(points)), key=lambda i: lengths[i])
    forces = [load["vector_N"] for load in study["loads"] if load.get("type") == "force"]
    applied = [sum(f[i] for f in forces) for i in range(3)]
    # One result per check, in the study's order; without checks cad makes the stress check alone.
    where = {"stress": {"ref": faces_of(peak_at)[0] if faces_of(peak_at) else None, "at": list(peak_at)},
             "displacement": {"ref": "block/f:xmax", "at": list(points[far])}}
    checks = [{"kind": check["kind"], "where": where[check["kind"]]} for check in study.get("checks") or [{"kind": "stress"}]]
    for check, asked in zip(checks, study.get("checks") or []):
        if check["kind"] == "displacement":
            check.update(label="Displacement", value=lengths[far], limit=asked["limit_mm"],
                         status="fails" if lengths[far] > asked["limit_mm"] else "passes", faces=asked.get("faces", []))
    result = {"ok": not findings, "findings": [{"severity": "error" if code == "yields" else "warning", "code": code,
                                                "message": code} for code in findings],
              "measurements": {"max_von_mises_MPa": stress[peak_index], "max_von_mises_at_mm": list(peak_at),
                               "max_displacement_mm": lengths[far], "max_displacement_at_mm": list(points[far]),
                               "applied_force_N": applied, "reaction_force_N": [-v for v in applied],
                               "deformation_scale": 5.0, "safety_factor": 0.5,
                               "checks": checks,
                               "mesh": {"elements": len(tetrahedra()), "nodes": len(points), "size_mm": 1.0,
                                        "order": 2, "mesher": "netgen", "solver": "calculix 2.23 (C3D10)"},
                               "study": study},
              "status": "failed" if findings else "ok", "written": []}
    (out / "result.json").write_text(json.dumps(result), encoding="utf-8")
    for name in ("stress.png", "displacement.png"):
        (out / name).write_bytes(b"\x89PNG upstream")


class FakeCad:
    """A cad that answers from canned data; `calls` keeps every argv it was given."""

    def __init__(self, doctor=DOCTOR_OK, field=edge_field, solve=None, snapshot_fails=False, missing=False,
                 findings=("yields",), faces=None):
        self.doctor, self.field, self.solve = doctor, field, solve
        self.snapshot_fails, self.missing, self.findings = snapshot_fails, missing, findings
        self.faces = faces if faces is not None else listing()
        self.calls = []

    def solves(self):
        return [call for call in self.calls if call[:2] == ["step", "solve"]]

    def __call__(self, args, timeout=None):
        args = [str(a) for a in args]
        self.calls.append(args)
        if self.missing:
            raise sc.CadMissing("找不到 cad 命令（不在 PATH 上）")
        if args[:1] == ["doctor"]:
            text = self.doctor if isinstance(self.doctor, str) else json.dumps(self.doctor)
            return 0, text, UPDATE_NOTE
        if args[:2] == ["step", "inspect"]:
            return 0, json.dumps({"summary": {"bounds": {"size": [float(L), float(W), float(H)]},
                                              "volume": float(L * W * H)}}), UPDATE_NOTE
        if args[:2] == ["glb", "snapshot"]:
            if self.snapshot_fails:
                return 1, json.dumps({"ok": False, "error": "no display"}), ""
            Path(args[3]).write_bytes(b"\x89PNG drawn")
            return 0, "", ""
        if args[:2] == ["step", "solve"]:
            if "--study" not in args:
                return 0, json.dumps({"ok": True, "faces": self.faces, "occurrence": "block/block"}), UPDATE_NOTE
            study = json.loads(Path(args[args.index("--study") + 1]).read_text(encoding="utf-8"))
            out = Path(args[args.index("--out") + 1])
            if self.solve is not None:
                return self.solve(study, out)
            write_results(out, study, self.field, self.findings)
            return (1 if self.findings else 0), json.dumps({"ok": not self.findings}), UPDATE_NOTE
        raise AssertionError(f"unexpected cad call {args}")


def scenario(**changes):
    data = {
        "format": 1,
        "material": {"name": "PLA"},
        "layers": {"normal": "+Z"},
        "margin": 2,
        "mesh": {"size_mm": 1.0},
        "faces": {
            "wall": {"label": "靠牆的端面", "surface": "plane", "normal": "-X", "center": {"x": 0}, "area_mm2": [40, 60]},
            "tip": {"label": "受力的端面", "surface": "plane", "normal": "+X", "center": {"x": 60}, "area_mm2": [40, 60]},
        },
        "cases": {
            "hang": {"label": "掛重", "meaning": "末端掛 10 N", "fixtures": [{"faces": ["wall"], "type": "fixed"}],
                     "loads": [{"faces": ["tip"], "type": "force", "vector_N": [0, 0, -10]}],
                     "judged_by": "in_layer", "why": "彎曲，應力沿層"},
        },
    }
    data.update(changes)
    return data


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="strength-check-test-")
        self.root = Path(self._tmp.name).resolve()  # as the tool resolves it: runners hand out a short or linked temp path
        config = self.root / "config"
        config.mkdir()
        shutil.copyfile(MATERIALS, config / "print-materials.json")
        (config / "workshop.json").write_text(json.dumps({"units": "mm", "print_defaults": {
            "printer": None, "nozzle_mm": None, "filament": None, "build_volume_mm": None, "layer_height_mm": None}}),
            encoding="utf-8")
        self.model = self.root / "models" / "block"
        (self.model / "src").mkdir(parents=True)
        (self.model / "work").mkdir()
        (self.model / "model.json").write_text(json.dumps({
            "name": "測試塊", "parameters_mm": {}, "print_overrides": {"filament": ["PLA"]},
            "print_requirements": {"supports": "none", "orientation": "平放，60 × 10 面貼平台"}}), encoding="utf-8")
        self.step = self.model / "work" / "block.step"
        self.step.write_text("ISO-10303-21; fake", encoding="utf-8")
        self.write_scenario(scenario())

    def tearDown(self):
        self._tmp.cleanup()

    def write_scenario(self, data):
        (self.model / "src" / "strength.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def run_tool(self, *extra, cad=None, output="work/strength", step="work/block.step"):
        cad = cad or FakeCad()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sc.main(["block", step, "--output", output, *extra], root=self.root, runner=cad, cwd=self.model)
        # Every run ends by naming its exit code, on stderr when there is no report; --json prints only JSON.
        if "--json" in extra:
            json.loads(out.getvalue())
        else:
            last = (out.getvalue().strip() or err.getvalue().strip()).splitlines()[-1]
            self.assertTrue(last.startswith(f"結束碼 {code}："), last)
        return code, out.getvalue(), err.getvalue(), cad

    def report(self, output="work/strength"):
        return json.loads((self.model / output / sc.REPORT_NAME).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# The solver check


class SolverCheckTest(Base):
    def test_not_installed_stops_before_any_solve(self):
        for extra in ((), ("--faces-only",)):
            with self.subTest(extra=extra):
                cad = FakeCad(doctor=DOCTOR_MISSING)
                code, out, err, _ = self.run_tool(*extra, cad=cad)
                self.assertEqual(code, 3)
                self.assertEqual(cad.solves(), [])
                self.assertIn("沒有執行：求解器還沒安裝", out)
                self.assertIn("C:\\cache\\e709d5b1", out)
                self.assertIn("--allow-download", out)
                self.assertFalse((self.model / "work" / "strength").exists())

    def test_allow_download_goes_on(self):
        cad = FakeCad(doctor=DOCTOR_MISSING)
        code, out, err, _ = self.run_tool("--allow-download", cad=cad)
        self.assertEqual(code, 4)
        self.assertTrue(any("--study" in call for call in cad.solves()))
        self.assertIn("--allow-download", " ".join(self.report()["warnings"]))

    def test_no_cad_or_unreadable_doctor(self):
        for cad in (FakeCad(missing=True), FakeCad(doctor="not json at all"),
                    FakeCad(doctor={"ok": True, "checks": [{"name": "kernel", "status": "ok"}]})):
            with self.subTest(doctor=cad.doctor, missing=cad.missing):
                code, out, err, _ = self.run_tool(cad=cad)
                self.assertEqual(code, 3)
                self.assertEqual(cad.solves(), [])
                self.assertIn("沒有執行", out)

    def test_doctor_check(self):
        state, detail, version = sc.check_solver(FakeCad())
        self.assertEqual((state, version), ("ok", "0.11.22"))
        state, detail, _ = sc.check_solver(FakeCad(doctor=DOCTOR_MISSING))
        self.assertEqual(state, "missing")
        self.assertIn("made on first need", detail)


# ---------------------------------------------------------------------------
# Material values


class MaterialTest(unittest.TestCase):
    def resolve(self, spec, default="PLA"):
        return sc.resolve_material(spec, MATERIALS, ROOT, default)

    def test_pla(self):
        m = self.resolve({"name": "PLA"})
        self.assertEqual(m["E_MPa"]["value"], 2060)
        self.assertEqual(m["E_MPa"]["from"], "Bambu PLA Basic")
        self.assertEqual(m["E_MPa"]["direction"], "across_layers")
        self.assertEqual(m["strength_in_layer_MPa"]["value"], 31)
        self.assertEqual((m["strength_in_layer_MPa"]["nominal"], m["strength_in_layer_MPa"]["tolerance"]), (35, 4))
        self.assertEqual(m["strength_in_layer_MPa"]["kind"], "tensile strength")
        self.assertEqual(m["strength_across_layers_MPa"]["value"], 14)
        self.assertEqual(m["strength_across_layers_MPa"]["from"], "Prusament PLA")
        self.assertEqual(m["strength_across_layers_MPa"]["kind"], "tensile yield strength")
        self.assertEqual(m["density_g_cm3"], 1.24)
        self.assertEqual(m["poisson_ratio"], {"value": 0.35, "assumed": True, "why": sc.POISSON_WHY})
        self.assertIn("蒲松比", m["assumptions"])
        self.assertEqual(sc.study_material(m)["yield_MPa"], 14)

    def test_petg_and_aliases(self):
        m = self.resolve({"name": "PETG"})
        self.assertEqual(m["E_MPa"]["value"], 1500)
        self.assertAlmostEqual(m["strength_in_layer_MPa"]["value"], 41.9)
        self.assertEqual(m["strength_across_layers_MPa"]["value"], 14)
        self.assertEqual(self.resolve({}, default="PLA Basic")["name"], "PLA")

    def test_product_falls_back_and_says_so(self):
        m = self.resolve({"name": "PLA", "product": "Prusament PLA"})
        self.assertEqual(m["product"], "Prusament PLA")
        self.assertEqual(m["strength_in_layer_MPa"]["value"], 48)
        self.assertEqual(m["strength_across_layers_MPa"]["value"], 14)
        # Prusament has no across-layer modulus: that direction falls back to Bambu's 2060.
        self.assertEqual(m["E_MPa"]["value"], 2060)
        self.assertTrue(m["E_MPa"]["fallback"])
        self.assertTrue(any("彈性模數" in note and "退回" in note for note in m["fallbacks"]))
        m = self.resolve({"name": "PLA", "product": "Bambu PLA Basic"})
        self.assertEqual(m["strength_across_layers_MPa"]["value"], 28)
        self.assertEqual(m["fallbacks"], [])
        with self.assertRaises(sc.CheckError):
            self.resolve({"name": "PLA", "product": "Nobody PLA"})

    def test_unknown_material_and_assumed_values(self):
        with self.assertRaises(sc.CheckError) as caught:
            self.resolve({"name": "ABS"})
        self.assertIn("material.assumed", str(caught.exception))
        m = self.resolve({"name": "ABS", "assumed": {"E_MPa": 1800, "strength_in_layer_MPa": 30,
                                                      "strength_across_layers_MPa": 12, "why": "廠商網頁的典型值"}})
        self.assertTrue(all(m[key]["assumed"] for key in ("E_MPa", "strength_in_layer_MPa", "strength_across_layers_MPa")))
        self.assertEqual(set(m["assumptions"]), {"彈性模數", "層內強度", "層間強度", "蒲松比"})
        self.assertIn("**假設**", sc.material_text(m, markdown=True))

    def test_poisson_override(self):
        m = self.resolve({"name": "PLA", "poisson_ratio": {"value": 0.38, "why": "文獻"}})
        self.assertEqual(m["poisson_ratio"], {"value": 0.38, "assumed": True, "why": "文獻"})


class MaterialRunTest(Base):
    def test_unknown_material_stops_with_exit_1(self):
        self.write_scenario(scenario(material={"name": "ABS"}))
        cad = FakeCad()
        code, out, err, _ = self.run_tool(cad=cad)
        self.assertEqual(code, 1)
        self.assertIn("ABS", err)
        self.assertEqual(cad.calls, [])

    def test_material_from_model_json(self):
        data = scenario()
        del data["material"]
        self.write_scenario(data)
        code, out, err, _ = self.run_tool("--faces-only")
        self.assertEqual(code, 0)
        material = self.report()["material"]
        self.assertEqual((material["name"], material["name_source"]), ("PLA", "model.json print_overrides.filament"))


# ---------------------------------------------------------------------------
# Picking faces


class PickTest(unittest.TestCase):
    FACES = listing() + [
        {"ref": "block/f:hole", "area_mm2": 30.0, "center_mm": [30, 5, 2.5], "surface": "cylinder", "normal": None},
        {"ref": "block/f:tilted", "area_mm2": 50.0, "center_mm": [30, 5, 5.2], "surface": "plane",
         "normal": [math.sin(math.radians(4)), 0, math.cos(math.radians(4))]},
    ]

    def pick(self, **cond):
        return sc.pick_faces(self.FACES, {"c": cond})["c"]

    def refs(self, entry):
        return [face["ref"] for face in entry["faces"]]

    def test_conditions(self):
        self.assertEqual(self.refs(self.pick(surface="cylinder")), ["block/f:hole"])
        self.assertEqual(self.refs(self.pick(surface="plane", normal="-X")), ["block/f:xmin"])
        self.assertEqual(self.refs(self.pick(normal=[0, -2, 0])), ["block/f:ymin"])
        # The tilted face is 4 degrees off +Z: inside the default 5 degrees, outside 3.
        self.assertEqual(self.refs(self.pick(normal="+Z", pick="all")), ["block/f:zmax", "block/f:tilted"])
        self.assertEqual(self.refs(self.pick(normal="+Z", normal_tolerance_deg=3)), ["block/f:zmax"])
        self.assertEqual(self.refs(self.pick(center={"z": 5})), ["block/f:zmax"])
        self.assertEqual(self.refs(self.pick(center={"z": 5}, tolerance_mm=0.3, pick="all")),
                         ["block/f:zmax", "block/f:tilted"])
        self.assertEqual(self.refs(self.pick(center={"z": [5, None], "x": [None, 30]}, pick="all")),
                         ["block/f:zmax", "block/f:tilted"])
        entry = self.pick(center={"z": [4.9, None]}, surface="plane", pick="all")
        self.assertEqual(self.refs(entry), ["block/f:zmax", "block/f:tilted"])
        self.assertEqual(self.refs(self.pick(area_mm2=[40, 60], pick="all")),
                         ["block/f:xmin", "block/f:xmax", "block/f:tilted"])
        self.assertEqual(self.refs(self.pick(area_mm2=[25, 35])), ["block/f:hole"])
        self.assertEqual(self.refs(self.pick(ref="block/f:ymax")), ["block/f:ymax"])
        self.assertEqual(self.refs(self.pick(ref="f:ymax")), ["block/f:ymax"])
        self.assertEqual(self.refs(self.pick(ref=2)), ["block/f:xmax"])
        self.assertTrue(self.pick(ref=2)["by_ref"])

    def test_only_needs_exactly_one(self):
        none = self.pick(surface="plane", normal="+X", center={"x": 61})
        self.assertEqual(none["faces"], [])
        self.assertEqual(none["problem"], "沒有符合的面")
        nearest = none["candidates"][0]
        self.assertEqual(nearest["ref"], "block/f:xmax")
        self.assertEqual(len(nearest["failed"]), 1)
        self.assertIn("中心 x", nearest["failed"][0])
        two = self.pick(area_mm2=[40, 60])
        self.assertEqual(two["faces"], [])
        self.assertIn("3 個面符合", two["problem"])
        self.assertEqual(len(two["candidates"]), 3)

    def test_largest_and_all(self):
        largest = self.pick(center={"z": [None, 2.5]}, pick="largest")
        self.assertEqual(self.refs(largest), ["block/f:zmin"])
        self.assertEqual(largest["matched"], 6)
        everything = self.pick(surface="plane", pick="all")
        self.assertEqual(len(everything["faces"]), 7)


class PickRunTest(Base):
    def test_no_match_and_two_matches_exit_5(self):
        for cond, words in (({"surface": "plane", "normal": "+X", "center": {"x": 61}}, "沒有符合的面"),
                            ({"surface": "plane", "area_mm2": [40, 60]}, "2 個面符合")):
            with self.subTest(cond=cond):
                data = scenario()
                data["faces"]["tip"] = cond
                self.write_scenario(data)
                cad = FakeCad()
                code, out, err, _ = self.run_tool(cad=cad)
                self.assertEqual(code, 5)
                self.assertIn(words, out)
                self.assertIn("候選 #", out)
                self.assertFalse(any("--study" in call for call in cad.solves()))
                self.assertEqual(self.report()["status"], "faces_not_matched")

    def test_one_face_held_and_loaded_is_stopped(self):
        data = scenario()
        data["faces"]["tip"] = {"surface": "plane", "normal": "-X"}
        self.write_scenario(data)
        cad = FakeCad()
        code, out, err, _ = self.run_tool(cad=cad)
        self.assertEqual(code, 5)
        self.assertIn("同時被 wall（固定）與 tip（受力）挑到", out)
        self.assertFalse(any("--study" in call for call in cad.solves()))

    def test_faces_only_lists_and_does_not_solve(self):
        cad = FakeCad()
        code, out, err, _ = self.run_tool("--faces-only", cad=cad)
        self.assertEqual(code, 0)
        self.assertEqual(len(cad.solves()), 1)
        self.assertIn("#1 block/f:xmin", out)
        report = self.report()
        self.assertEqual(report["status"], "faces_only")
        self.assertEqual(report["faces"]["wall"][0]["area_mm2"], 50.0)
        self.assertTrue((self.model / "work" / "strength" / "faces.json").is_file())


# ---------------------------------------------------------------------------
# The scenario file


class ScenarioTest(Base):
    def assertRejected(self, data, *words):
        self.write_scenario(data)
        cad = FakeCad()
        code, out, err, _ = self.run_tool(cad=cad)
        self.assertEqual(code, 1, err)
        for word in words:
            self.assertIn(word, err)
        self.assertEqual(cad.calls, [])

    def test_unknown_fields(self):
        self.assertRejected(scenario(colour="red"), "colour")
        data = scenario()
        data["faces"]["wall"]["nromal"] = "-X"
        self.assertRejected(data, "faces.wall", "nromal")
        data = scenario()
        data["cases"]["hang"]["judgedby"] = "in_layer"
        self.assertRejected(data, "cases.hang", "judgedby")

    def test_missing_fixtures_or_loads(self):
        for key in ("fixtures", "loads"):
            data = scenario()
            del data["cases"]["hang"][key]
            self.assertRejected(data, f"cases.hang.{key}")

    def test_judged_by_and_face_names(self):
        data = scenario()
        data["cases"]["hang"]["judged_by"] = "sideways"
        self.assertRejected(data, "cases.hang.judged_by", "sideways")
        data = scenario()
        data["cases"]["hang"]["loads"][0]["faces"] = ["top"]
        self.assertRejected(data, "cases.hang.loads[0].faces", "'top'")
        data = scenario()
        data["cases"]["hang"]["loads"][0]["faces"] = ["wall"]
        self.assertRejected(data, "'wall'", "既固定又受力")

    def test_each_load_takes_the_fields_cad_takes(self):
        tip = {"faces": ["tip"]}
        for load, words in (
                ({**tip, "type": "force"}, ("loads[0].vector_N", "[Fx, Fy, Fz]")),
                ({**tip, "type": "force", "vector_N": [0, 0]}, ("loads[0].vector_N",)),
                ({**tip, "type": "force", "vector_N": [0, 0, 0]}, ("loads[0].vector_N", "不能是 0")),
                ({**tip, "type": "force", "vector_N": [0, 0, 1], "MPa": 1}, ("loads[0]", "'MPa'")),
                ({**tip, "type": "pressure", "MPa": 0.2}, ("'MPa'", "pressure_MPa")),
                ({**tip, "type": "pressure", "pressure_MPa": 0}, ("loads[0].pressure_MPa",)),
                ({**tip, "type": "pressure", "pressure_MPa": [1, 0, 0]}, ("loads[0].pressure_MPa",)),
                ({"type": "pressure", "pressure_MPa": 1}, ("缺 faces",)),
                ({"type": "gravity", "vector_mm_s2": [0, 0, -9810]}, ("'vector_mm_s2'", "vector_g")),
                ({"type": "gravity"}, ("loads[0].vector_g",)),
                ({**tip, "type": "acceleration", "vector_g": [5, 0, 0]}, ("'faces'", "整個零件"))):
            with self.subTest(load=load):
                data = scenario()
                data["cases"]["hang"]["loads"] = [load]
                self.assertRejected(data, "cases.hang.loads[0]", *words)
        data = scenario()
        data["cases"]["hang"]["fixtures"][0]["stiffness"] = 1
        self.assertRejected(data, "cases.hang.fixtures[0]", "'stiffness'")
        for load in ({**tip, "type": "pressure", "pressure_MPa": -0.2}, {"type": "acceleration", "vector_g": [5, 0, 0]}):
            data["cases"]["hang"].update(loads=[load], fixtures=scenario()["cases"]["hang"]["fixtures"])
            sc.check_scenario(data)

    def test_checks_are_validated_before_solving(self):
        for checks, words in (({"kind": "stress"}, "清單"), ([], "清單"), ([{"kind": "buckling"}], "'buckling'"),
                              ([{"kind": ["stress"]}], "'stress'"), ([{"kind": "stress", "label": None}], "label"),
                              ([{"kind": "displacement"}], "limit_mm"),
                              ([{"kind": "displacement", "limit_mm": 0}], "limit_mm"),
                              ([{"kind": "displacement", "limit_mm": 1, "faces": ["top"]}], "'top'"),
                              ([{"kind": "stress", "limit_mm": 1}], "'limit_mm'"),
                              ([{"kind": "stress"}, {"kind": "stress"}], "只能有一個")):
            with self.subTest(checks=checks):
                data = scenario()
                data["cases"]["hang"]["checks"] = checks
                self.assertRejected(data, "cases.hang.checks", words)

    def test_a_load_on_the_whole_part_needs_a_density(self):
        assumed = {"E_MPa": 1800, "strength_in_layer_MPa": 30, "strength_across_layers_MPa": 12, "why": "網頁"}
        data = scenario(material={"name": "ABS", "assumed": assumed})
        data["cases"]["hang"]["loads"] = [{"type": "gravity", "vector_g": [0, 0, -1]}]
        self.assertRejected(data, "hang", "density_g_cm3")
        assumed["density_g_cm3"] = 1.04
        self.write_scenario(data)
        self.assertEqual(self.run_tool("--faces-only")[0], 0)

    def test_analysis_model_required_for_an_analysis_file(self):
        analysis = self.model / "work" / "block_analysis.step"
        analysis.write_text("fake", encoding="utf-8")
        code, out, err, cad = self.run_tool(step="work/block_analysis.step")
        self.assertEqual(code, 1)
        self.assertIn("analysis_model", err)

    def test_template_passes(self):
        sc.check_scenario(json.loads(TEMPLATE.read_text(encoding="utf-8")), "templates/strength.json")

    def test_unknown_case_on_command_line(self):
        code, out, err, cad = self.run_tool("--case", "drop")
        self.assertEqual(code, 1)
        self.assertIn("drop", err)


# ---------------------------------------------------------------------------
# Reading the result files


class ReadResultsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="strength-read-test-")
        self.folder = Path(self._tmp.name).resolve()

    def tearDown(self):
        self._tmp.cleanup()

    def study(self, held):
        return {"fixtures": [{"faces": [f"block/f:{name}" for name in held], "type": "fixed"}],
                "loads": [{"faces": ["block/f:xmax"], "type": "force", "vector_N": [0, 0, -10]}]}

    def test_vtu_and_glb(self):
        write_results(self.folder, self.study(["xmin"]), edge_field)
        vtu = sc.read_vtu(self.folder / "result.vtu", names=("Points", "von_mises", "displacement"))
        points = grid_points()
        self.assertEqual(len(vtu["Points"]), (L + 1) * (W + 1) * (H + 1))
        self.assertEqual(vtu["Points"][node_index(3, 4, 5)], (3.0, 4.0, 5.0))
        self.assertAlmostEqual(vtu["von_mises"][0], edge_field((0.0, 0.0, 0.0)))
        self.assertAlmostEqual(vtu["displacement"][node_index(10, 0, 0)][2], -0.2)
        glb = sc.read_glb(self.folder / "result.glb")
        skin, faces, triangles = surface()
        self.assertEqual(len(glb["points"]), len(skin))
        self.assertEqual(glb["faces"], faces)
        self.assertEqual(len(glb["triangles"]), len(triangles))
        self.assertEqual(glb["scale"], 5.0)
        # Metres, Y up, with 5 x the deformation added: undone to the part's undeformed mm.
        worst = max(abs(a - b) for p, q in zip(glb["points"], skin) for a, b in zip(p, q))
        self.assertLess(worst, 1e-3)
        corner = skin.index((60.0, 10.0, 5.0))
        self.assertAlmostEqual(glb["points_gltf"][corner][1] * 1000, 5.0, places=3)
        self.assertEqual(glb["face_refs"], REFS)
        self.assertEqual(sc.study_refs(glb["study"], "fixtures"), ["block/f:xmin"])
        self.assertAlmostEqual(glb["stress"][0], edge_field(skin[0]), places=4)

    def test_fixture_edges(self):
        write_results(self.folder, self.study(["xmin"]), edge_field)
        segments = sc.fixture_edges(sc.read_glb(self.folder / "result.glb"))
        length = sum(sc.norm([b[i] - a[i] for i in range(3)]) for a, b in segments)
        self.assertAlmostEqual(length, 2 * (W + H), places=3)
        self.assertEqual(len(segments), 2 * (W + H))
        # Two held faces that meet: the edge they share is inside, not on the outline.
        write_results(self.folder, self.study(["xmin", "zmin"]), edge_field)
        segments = sc.fixture_edges(sc.read_glb(self.folder / "result.glb"))
        length = sum(sc.norm([b[i] - a[i] for i in range(3)]) for a, b in segments)
        self.assertAlmostEqual(length, 2 * (W + H) + 2 * (L + W) - 2 * W, places=3)

    def test_distances(self):
        write_results(self.folder, self.study(["xmin"]), edge_field)
        segments = sc.fixture_edges(sc.read_glb(self.folder / "result.glb"))
        points = grid_points()
        distances = sc.distances_to_edges(points, segments, 3.0 + 1e-6)
        for point, d in zip(points, distances):
            exact = edge_distance(point)
            if exact <= 3.0:
                self.assertAlmostEqual(d, exact, places=6, msg=point)
            else:
                self.assertEqual(d, math.inf, msg=point)


# ---------------------------------------------------------------------------
# A whole run with the fake cad


def expected_beyond(field, distance):
    best = max((p for p in grid_points() if edge_distance(p) > distance), key=field)
    return field(best), best


class RunTest(Base):
    def case(self, output="work/strength", name="hang"):
        return self.report(output)["cases"][name]

    def summary(self):
        return (self.model / "work" / "strength" / sc.SUMMARY_NAME).read_text(encoding="utf-8")

    def test_study_file(self):
        code, out, err, cad = self.run_tool()
        study = json.loads((self.model / "work" / "strength" / "hang" / "study.json").read_text(encoding="utf-8"))
        self.assertEqual(study["fixtures"], [{"faces": ["block/f:xmin"], "type": "fixed"}])
        self.assertEqual(study["loads"], [{"faces": ["block/f:xmax"], "type": "force", "vector_N": [0, 0, -10]}])
        self.assertEqual(study["material"]["E_MPa"], 2060)
        self.assertEqual(study["material"]["nu"], 0.35)
        self.assertEqual(study["material"]["yield_MPa"], 14)
        self.assertAlmostEqual(study["material"]["density_t_per_mm3"], 1.24e-9)
        self.assertEqual(study["mesh"], {"size_mm": 1.0})
        self.assertEqual(study["margin"], 2)
        call = next(call for call in cad.solves() if "--study" in call)
        self.assertEqual(Path(call[2]), self.step)

    def test_peak_on_the_edge_is_left_out(self):
        code, out, err, cad = self.run_tool()
        case = self.case()
        self.assertAlmostEqual(case["solver"]["peak_MPa"], edge_field((0.0, 0.0, 0.0)), places=3)
        self.assertNotIn("peak_at_fixture", case["solver"]["findings"])
        self.assertTrue(case["solver"]["peak_on_fixture"])
        self.assertEqual(case["exclude_mm"], 1.5)
        value, where = expected_beyond(edge_field, 1.5)
        self.assertEqual(case["adopted"]["source"], "away_from_fixture_edges")
        self.assertAlmostEqual(case["adopted"]["stress_MPa"], value, places=2)
        self.assertEqual(case["adopted"]["at_mm"], list(where))
        self.assertEqual(where, (0.0, 5.0, 2.0))  # the middle of the held face is far from its edges
        self.assertEqual(case["fixture_edges"], {"segments": 30, "length_mm": 30.0})
        self.assertIn("不採用", " ".join(case["notes"]))
        self.assertEqual(case["findings"][0]["note"], "依求解器峰值判定，該峰值不採用")

    def test_exclude_mm_and_readings_by_distance(self):
        code, out, err, cad = self.run_tool("--exclude-mm", "2.5")
        case = self.case()
        value, where = expected_beyond(edge_field, 2.5)
        self.assertEqual(case["exclude_mm"], 2.5)
        self.assertAlmostEqual(case["adopted"]["stress_MPa"], value, places=2)
        self.assertEqual(case["adopted"]["at_mm"], list(where))
        readings = {entry["mm"]: entry["stress_MPa"] for entry in case["adopted"]["by_distance"]}
        self.assertEqual(sorted(readings), [0.5, 1.0, 1.5, 2.0, 2.5, 3.0])
        for mm, stress in readings.items():
            self.assertAlmostEqual(stress, expected_beyond(edge_field, mm)[0], places=2)
        self.assertFalse(case["adopted"]["sensitive_to_distance"])

    def test_sensitive_to_distance(self):
        code, out, err, cad = self.run_tool(cad=FakeCad(field=steep_field))
        adopted = self.case()["adopted"]
        self.assertEqual(adopted["stress_MPa"], 100)
        self.assertTrue(adopted["sensitive_to_distance"])
        self.assertEqual(adopted["range_MPa"], [50, 100])
        self.assertIn("讀數隨排除距離變化", out)

    def test_peak_far_from_the_held_face_is_used(self):
        code, out, err, cad = self.run_tool(cad=FakeCad(field=far_field))
        case = self.case()
        self.assertEqual(case["adopted"]["source"], "solver_peak")
        self.assertAlmostEqual(case["adopted"]["stress_MPa"], 70.0)
        self.assertEqual(case["adopted"]["at_mm"], [60.0, 5.0, 2.0])
        self.assertAlmostEqual(case["solver"]["peak_distance_to_fixture_edge_mm"], edge_distance((60.0, 5.0, 2.0)), places=3)

    def test_a_displacement_check_first_does_not_hide_the_peak_on_the_held_face(self):
        def middle(p):  # peak in the middle of the held face, farther from its edges than the exclusion
            return 100 - 10 * p[0] - abs(p[1] - 5) - abs(p[2] - 2)
        stress, moves = {"kind": "stress"}, {"kind": "displacement", "limit_mm": 0.5, "faces": ["tip"]}
        for checks in ([stress, moves], [moves, stress], [moves]):
            with self.subTest(checks=checks):
                data = scenario()
                data["cases"]["hang"]["checks"] = checks
                self.write_scenario(data)
                self.run_tool(cad=FakeCad(field=middle))
                case = self.case()
                self.assertTrue(case["solver"]["peak_on_fixture"])
                self.assertEqual(case["solver"]["peak_face"], "wall")
                self.assertEqual(case["adopted"]["source"], "away_from_fixture_edges")
                study = json.loads((self.model / "work" / "strength" / "hang" / "study.json").read_text(encoding="utf-8"))
                self.assertEqual(sum(check["kind"] == "stress" for check in study["checks"]), 1)
                named = next(check for check in study["checks"] if check["kind"] == "displacement")
                self.assertEqual(named["faces"], ["block/f:xmax"])

    def test_a_reading_across_the_strength_has_no_conclusion(self):
        # 40 / (1 + x): 40 at the wall, 20 at 1 mm from it, 13.3 at 2 mm; in-layer strength 31.
        cad = FakeCad(field=lambda p: 40 / (1 + p[0]) if p[1:] == (5.0, 2.0) or p[0] else 13)
        code, out, err, _ = self.run_tool(cad=cad)
        case = self.case()
        self.assertEqual(case["adopted"]["range_MPa"], [20, 40])
        self.assertTrue(case["adopted"]["inconclusive"])
        self.assertEqual(case["verdict"], "inconclusive")
        self.assertAlmostEqual(case["factor"]["judged"], round(31 / 40, 3))
        self.assertEqual(code, 4)
        self.assertIn("沒有可用的結論", out)
        self.assertIn("跨過層內強度 31 MPa，餘裕以範圍上限 40.0 MPa 計", out)
        self.assertIn("沒有可用的結論", (self.model / "work" / "strength" / sc.SUMMARY_NAME).read_text(encoding="utf-8"))

    def test_the_margin_uses_the_upper_end_when_the_adopted_reading_is_lower(self):
        # Up to 1.41 mm from the edges the nodes read 40, those past 1.5 only 20.
        def field(p):
            return 100 if edge_distance(p) < 0.9 else (40 if edge_distance(p) < 1.45 else 20)
        code, out, err, _ = self.run_tool(cad=FakeCad(field=field))
        case = self.case()
        self.assertEqual((case["adopted"]["stress_MPa"], case["adopted"]["range_MPa"]), (20, [20, 40]))
        self.assertAlmostEqual(case["factor"]["judged"], round(31 / 40, 3))
        self.assertEqual((case["verdict"], code), ("inconclusive", 4))
        # The same spread below the strength keeps its margin from the adopted reading, and is still not enough.
        code, out, err, _ = self.run_tool(cad=FakeCad(field=scaled(field, 0.5)))
        case = self.case()
        self.assertTrue(case["adopted"]["sensitive_to_distance"])
        self.assertFalse(case["adopted"]["inconclusive"])
        self.assertAlmostEqual(case["factor"]["judged"], 3.1)
        self.assertEqual((case["verdict"], code), ("range_below_margin", 4))

    def test_the_top_of_the_range_below_the_margin_is_exit_4(self):
        def field(p):  # adopted 10 (margin 3.1); the readings from 1 mesh size on reach 20 (margin 1.55)
            return 50 if edge_distance(p) < 0.9 else (20 if edge_distance(p) < 1.45 else 10)
        code, out, err, _ = self.run_tool(cad=FakeCad(field=field))
        case, summary = self.case(), self.summary()
        self.assertEqual((case["verdict"], code), ("range_below_margin", 4))
        # The adopted stress and what follows from it are not replaced.
        self.assertEqual((case["adopted"]["stress_MPa"], case["adopted"]["margin_stress_MPa"]), (10, 10))
        self.assertAlmostEqual(case["factor"]["judged"], 3.1)
        self.assertAlmostEqual(case["load_to_reach_strength_N"]["in_layer"], 31.0)
        self.assertEqual((case["adopted"]["range_top_MPa"], case["adopted"]["range_top_factor"]), (20, 1.55))
        said = "讀數範圍上限 20.0 MPa 的餘裕 1.55 低於門檻 2"
        self.assertIn(said, out)
        self.assertIn("採用的 10.0 MPa 餘裕 3.1，達到門檻", out)
        self.assertIn(said, summary)
        self.assertNotIn("餘裕低於 2", summary)
        self.assertNotIn("沒有可用的結論", out + summary)

    def test_the_top_of_the_range_at_or_above_the_margin_is_fine(self):
        def field(p):
            return 20 if edge_distance(p) < 1.45 else 10
        data = scenario()
        for margin, wanted in ((1.55, 0), (1.5, 0), (1.56, 4)):  # 31 / 20 is 1.55
            with self.subTest(margin=margin):
                data["margin"] = margin
                self.write_scenario(data)
                code, out, err, _ = self.run_tool(cad=FakeCad(field=field))
                self.assertEqual(self.case()["adopted"]["range_top_factor"], 1.55)
                self.assertEqual((self.case()["verdict"], code), ("range_below_margin" if wanted else "ok", wanted))
                self.assertEqual("讀數範圍上限 20.0 MPa" in out, wanted == 4)

    def test_a_low_top_of_the_range_with_a_reading_outside_it(self):
        def field(p):  # 1 to 2 mesh sizes from the edges reads 18 to 20; 5 mm away only 1
            return 20 if edge_distance(p) < 1.45 else (18 if edge_distance(p) < 2.6 else 1)
        code, out, err, _ = self.run_tool("--exclude-mm", "5", cad=FakeCad(field=field))
        case = self.case()
        self.assertEqual((case["adopted"]["stress_MPa"], case["adopted"]["range_MPa"]), (1, [18, 20]))
        self.assertEqual((case["verdict"], code), ("range_below_margin", 4))
        self.assertAlmostEqual(case["factor"]["judged"], 31.0)

    def test_a_low_adopted_reading_keeps_its_own_verdict(self):
        def field(p):  # adopted 18 is already below the margin of 2, and so is 20
            return 20 if edge_distance(p) < 1.45 else 18
        code, out, err, _ = self.run_tool(cad=FakeCad(field=field))
        self.assertEqual((self.case()["verdict"], code), ("low_margin", 4))
        self.assertFalse(self.case()["adopted"]["range_below_margin"])

    def test_a_low_top_of_the_range_still_lists_a_displacement_over_its_limit(self):
        def field(p):
            return 20 if edge_distance(p) < 1.45 else 10
        data = scenario()
        data["cases"]["hang"]["checks"] = [{"kind": "displacement", "limit_mm": 7.0, "faces": ["tip"]}]
        self.write_scenario(data)
        code, out, err, _ = self.run_tool(cad=FakeCad(field=field))
        self.assertEqual((self.case()["verdict"], code), ("range_below_margin", 4))
        for text in (out, self.summary()):
            self.assertIn("位移超過上限：block/f:xmax 最大 7.2 mm，上限 7 mm", text)
            self.assertIn("讀數範圍上限 20.0 MPa 的餘裕 1.55 低於門檻 2", text)

    def test_a_region_says_the_same_about_the_top_of_its_range(self):
        def field(p):
            return 20 if edge_distance(p) < 1.45 else 10
        self.write_scenario(scenario(regions={"root": {"label": "根部", "x": [0, 5]}, "far": {"x": [50, None]}}))
        code, out, err, _ = self.run_tool(cad=FakeCad(field=field))
        root, far = (self.case()["regions"][name] for name in ("root", "far"))
        self.assertEqual((root["range_below_margin"], far["range_below_margin"]), (True, False))
        self.assertAlmostEqual(root["factor"], 3.1)
        said = "讀數範圍上限 20.0 MPa 的餘裕 1.55 低於門檻 2"
        self.assertTrue(any(note.startswith(f"範圍 根部：{said}") for note in self.case()["notes"]))
        for text in (out, self.summary()):
            line = next(line for line in text.splitlines() if "根部：10.0 MPa" in line)
            self.assertIn(said, line)

    def test_a_reading_beyond_the_range_does_not_hide_it(self):
        # 1 to 2 mesh sizes from the edges reads 35 to 40, all over the strength of 31; 5 mm away only 1.
        def field(p):
            return 40 if edge_distance(p) < 1.45 else (35 if edge_distance(p) < 2.6 else 1)
        code, out, err, _ = self.run_tool("--exclude-mm", "5", cad=FakeCad(field=field))
        case = self.case()
        self.assertEqual((case["adopted"]["stress_MPa"], case["adopted"]["range_MPa"]), (1, [35, 40]))
        self.assertEqual((case["verdict"], code), ("inconclusive", 4))
        self.assertAlmostEqual(case["factor"]["judged"], round(31 / 40, 3))
        self.assertIn("（含採用的 1.0 MPa）", out)

    def test_moving_more_than_the_limit_is_exit_4(self):
        for limit, wanted in ((7.0, 4), (7.5, 0)):  # the free end moves 7.2 mm
            with self.subTest(limit=limit):
                data = scenario()
                data["cases"]["hang"]["checks"] = [{"kind": "displacement", "limit_mm": limit, "faces": ["tip"]}]
                self.write_scenario(data)
                code, out, err, _ = self.run_tool(cad=FakeCad(field=scaled(edge_field, 0.1)))
                self.assertEqual(code, wanted)
                self.assertEqual(self.case()["verdict"], "displacement_over_limit" if wanted else "ok")
                self.assertEqual("位移超過上限：block/f:xmax 最大 7.2 mm，上限 7 mm" in out, wanted == 4)
                summary = (self.model / "work" / "strength" / sc.SUMMARY_NAME).read_text(encoding="utf-8")
                self.assertEqual("位移超過上限" in summary, wanted == 4)

    def test_results_without_a_peak_are_not_read(self):
        def solve(study, folder):
            write_results(folder, study, edge_field)
            result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
            del result["measurements"]["max_von_mises_MPa"]
            (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")
            return 0, "{}", ""
        code, out, err, _ = self.run_tool(cad=FakeCad(solve=solve))
        self.assertEqual((code, self.case()["status"]), (1, "failed"))
        self.assertIn("沒有最大應力", out)

    def test_an_earlier_summary_is_said_to_be_earlier(self):
        self.run_tool()
        code, out, err, _ = self.run_tool("--faces-only")
        self.assertIn("strength-summary.md 是先前執行留下的", out)
        self.assertTrue(any("先前執行" in w for w in self.report()["warnings"]))

    def test_margins_and_exit_codes(self):
        code, out, err, cad = self.run_tool(cad=FakeCad(field=scaled(edge_field, 0.1)))
        case = self.case()
        self.assertEqual(code, 0)
        self.assertAlmostEqual(case["factor"]["in_layer"], round(31 / 5.0, 3))
        self.assertAlmostEqual(case["factor"]["across_layers"], round(14 / 5.0, 3))
        self.assertEqual(case["factor"]["judged"], case["factor"]["in_layer"])
        self.assertAlmostEqual(case["load_to_reach_strength_N"]["in_layer"], 10 * 31 / 5.0, places=0)
        self.assertAlmostEqual(case["load_to_reach_strength_N"]["across_layers"], 10 * 14 / 5.0, places=0)
        self.assertEqual(case["verdict"], "ok")
        # judged_by not given: across the layers. 10 MPa against 14 is below the margin of 2.
        data = scenario()
        del data["cases"]["hang"]["judged_by"]
        self.write_scenario(data)
        code, out, err, cad = self.run_tool(cad=FakeCad(field=scaled(edge_field, 0.2)))
        case = self.case()
        self.assertEqual(case["judged_by"], "across_layers")
        self.assertIn("judged_by 未指定，以層間強度判讀", case["notes"])
        self.assertEqual(case["verdict"], "low_margin")
        self.assertEqual(code, 4)
        code, out, err, cad = self.run_tool()
        self.assertEqual(self.case()["verdict"], "below_strength")
        self.assertEqual(code, 4)

    def test_gravity_case_has_no_force_to_reach(self):
        data = scenario()
        data["cases"]["hang"]["loads"] = [{"type": "gravity", "vector_g": [0, 0, -1]}]
        self.write_scenario(data)
        code, out, err, cad = self.run_tool(cad=FakeCad(field=scaled(edge_field, 0.1)))
        case = self.case()
        self.assertIsNone(case["load_to_reach_strength_N"])
        self.assertAlmostEqual(case["load_scale_to_strength"]["in_layer"], case["factor"]["in_layer"])
        self.assertEqual(code, 0)

    def test_force_to_reach_only_for_forces_that_add_up(self):
        def force(*vector):
            return {"faces": ["tip"], "type": "force", "vector_N": list(vector)}
        pressure = {"faces": ["tip"], "type": "pressure", "pressure_MPa": 0.2}
        for label, loads, newtons in (("couple", [force(0, 0, 50), force(0, 0, -50)], None),
                                      ("partly cancelling", [force(0, 0, 50), force(0, 0, -45)], None),
                                      ("at right angles", [force(0, 0, 5), force(0, 5, 0)], None),
                                      ("pressure", [pressure], None),
                                      ("force and pressure", [force(0, 0, -10), pressure], None),
                                      ("same direction", [force(0, 0, -4), force(0, 0, -6)], 10 * 31 / 5.0)):
            with self.subTest(label=label):
                data = scenario()
                data["cases"]["hang"]["loads"] = loads
                self.write_scenario(data)
                code, out, err, cad = self.run_tool(cad=FakeCad(field=scaled(edge_field, 0.1)))
                case = self.case()
                summary = (self.model / "work" / "strength" / sc.SUMMARY_NAME).read_text(encoding="utf-8")
                if newtons is None:
                    self.assertIsNone(case["load_to_reach_strength_N"])
                    self.assertAlmostEqual(case["load_scale_to_strength"]["in_layer"], 6.2, places=1)
                    self.assertIn("負載的 6.2 倍／2.8 倍", out)
                    self.assertIn("負載的 6.2 倍／2.8 倍", summary)
                    self.assertTrue(any("負載要放大幾倍" in note for note in case["notes"]))
                else:
                    self.assertAlmostEqual(case["load_to_reach_strength_N"]["in_layer"], newtons, places=0)

    def test_regions(self):
        self.write_scenario(scenario(regions={"far_end": {"label": "末端", "x": [50, None]}}))
        self.run_tool()
        region = self.case()["regions"]["far_end"]
        self.assertAlmostEqual(region["stress_MPa"], edge_field((50.0, 5.0, 2.0)), places=2)
        self.assertEqual(region["at_mm"], [50.0, 5.0, 2.0])
        self.assertEqual(region["nodes"], 11 * 11 * 6)
        self.assertFalse(region["sensitive_to_distance"])

    def test_a_region_says_how_its_reading_depends_on_the_distance(self):
        self.write_scenario(scenario(regions={"root": {"label": "根部", "x": [0, 5]}, "far": {"x": [50, None]}}))
        code, out, err, cad = self.run_tool(cad=FakeCad(field=scaled(steep_field, 0.4)))
        root, far = (self.case()["regions"][name] for name in ("root", "far"))
        self.assertEqual((root["stress_MPa"], root["range_MPa"]), (40, [20, 40]))
        self.assertTrue(root["sensitive_to_distance"])
        self.assertTrue(root["inconclusive"])
        self.assertAlmostEqual(root["factor"], round(31 / 40, 3))
        self.assertFalse(far["sensitive_to_distance"])
        self.assertFalse(far["inconclusive"])
        self.assertIn("範圍 根部：讀數隨排除距離變化", out)
        self.assertIn("範圍 根部：沒有可用的結論", out)
        self.assertNotIn("範圍 far：", "".join(self.case()["notes"]))
        self.assertEqual(code, 4)

    def test_no_analysis_mesh(self):
        def refuse(study, out):
            return 1, json.dumps({"ok": False, "error": MESH_ERROR, "reason": "failed"}), UPDATE_NOTE
        data = scenario()
        data["cases"]["other"] = dict(data["cases"]["hang"])
        self.write_scenario(data)
        cad = FakeCad(solve=refuse)
        code, out, err, _ = self.run_tool(cad=cad)
        self.assertEqual(code, 6)
        self.assertIn("block/f:ymax", out)
        self.assertIn("另建分析用簡化模型", out)
        report = self.report()
        self.assertEqual(report["cases"]["hang"]["status"], "no_mesh")
        self.assertEqual(report["cases"]["other"]["status"], "skipped")
        self.assertEqual(len([c for c in cad.solves() if "--study" in c]), 1)

    def test_every_way_the_mesher_gives_up_is_exit_6(self):
        for message in ("the mesher sees 41 faces but the document has 40; heal the part",
                        "the mesher produced no volume elements for block/block; is it a closed solid?", MESH_ERROR):
            with self.subTest(message):
                code, out, err, _ = self.run_tool(cad=FakeCad(solve=lambda study, folder: (
                    1, json.dumps({"ok": False, "error": message, "reason": "failed"}), "")))
                self.assertEqual(code, 6)
                self.assertIn("不一定是要改的面", out)
                self.assertIn("共邊的碎面、小倒角或自由曲面", out)

    def couple(self, **case):
        data = scenario()
        data["faces"].update(front={"surface": "plane", "normal": "-Y"}, back={"surface": "plane", "normal": "+Y"})
        # 50 N along +X on the back (y = 10) and -X on the front (y = 0): 500 N·mm about -Z.
        data["cases"]["hang"]["loads"] = [{"faces": ["back"], "type": "force", "vector_N": [50, 0, 0]},
                                          {"faces": ["front"], "type": "force", "vector_N": [-50, 0, 0]}]
        data["cases"]["hang"].update(case)
        return data

    def test_the_moment_of_a_couple_is_shown_before_solving(self):
        self.write_scenario(self.couple())
        code, out, err, cad = self.run_tool("--faces-only")
        self.assertEqual(code, 0)
        self.assertIn("hang：力偶，對原點的力矩 (0.0, 0.0, -500.0) N·mm，大小 500", out)
        moment = self.report()["load_moments"]["hang"]
        self.assertEqual((moment["couple"], moment["resultant_N"], moment["moment_N_mm"], moment["not_counted"]),
                         (True, [0, 0, 0], [0, 0, -500], []))
        # One force: its moment depends on where the origin is, so it is not printed.
        self.write_scenario(scenario())
        code, out, err, cad = self.run_tool("--faces-only")
        self.assertNotIn("力矩", out)
        self.assertEqual(self.report()["load_moments"]["hang"]["moment_N_mm"], [-50, 600, 0])

    def test_an_expected_moment_that_is_not_met_stops_before_solving(self):
        for expected, code_wanted in (([0, 0, -500], 4), ([0, 0, -510], 4), ([0, 0, -520], 1), ([0, 0, 500], 1)):
            for extra in ((), ("--faces-only",)):
                with self.subTest(expected=expected, extra=extra):
                    self.write_scenario(self.couple(expected_moment_N_mm=expected))
                    code, out, err, cad = self.run_tool(*extra)
                    self.assertEqual(code, 0 if extra and code_wanted == 4 else code_wanted)
                    self.assertEqual(any("--study" in call for call in cad.solves()), not extra and code_wanted == 4)
                    self.assertEqual("超過 3%" in out, code_wanted == 1)
        self.write_scenario(self.couple(expected_moment_N_mm=500))
        code, out, err, _ = self.run_tool()
        self.assertEqual(code, 1)
        self.assertIn("expected_moment_N_mm", err)

    def test_what_the_moment_leaves_out_is_said(self):
        data = self.couple(expected_moment_N_mm=[0, 0, 90])
        data["cases"]["hang"]["loads"].append({"type": "gravity", "vector_g": [0, 0, -1]})
        self.write_scenario(data)
        code, out, err, _ = self.run_tool("--faces-only")
        self.assertEqual(code, 0)
        self.assertIn("未計入：重力", out)
        self.assertIn("沒有比對", out)

    def test_pressure_acts_at_the_centre_of_a_flat_face_only(self):
        faces = listing() + [{"ref": "block/f:hole", "area_mm2": 30.0, "center_mm": [30, 5, 2.5], "surface": "cylinder",
                              "normal": None}]
        push = {"type": "pressure", "pressure_MPa": 0.1}
        # 0.1 MPa on the 600 mm^2 top: 60 N down at (30, 5, 5).
        moment = sc.load_moment([{**push, "faces": ["block/f:zmax"]}], faces)
        self.assertEqual((moment["resultant_N"], moment["moment_N_mm"]), ([0, 0, -60], [-300, 1800, 0]))
        moment = sc.load_moment([{**push, "faces": ["block/f:hole"]}], faces)
        self.assertEqual((moment["not_counted"], moment["couple"]), (["曲面上的壓力"], False))
        # A force over two faces of different size acts at their area centroid.
        moment = sc.load_moment([{"type": "force", "vector_N": [0, 0, 650], "faces": ["block/f:zmax", "block/f:xmax"]}], faces)
        self.assertEqual(moment["moment_N_mm"], [3250, -(600 * 30 + 50 * 60), 0])

    def test_other_refusal_is_exit_1(self):
        def refuse(study, out):
            return 1, json.dumps({"ok": False, "error": "the part is free to move: add a fixture", "reason": "failed"}), ""
        code, out, err, _ = self.run_tool(cad=FakeCad(solve=refuse))
        self.assertEqual(code, 1)
        self.assertIn("free to move", out)
        self.assertEqual(self.case()["status"], "failed")

    def test_exit_1_with_results_is_read(self):
        cad = FakeCad(field=scaled(edge_field, 0.1), findings=("yields", "solver_note"))
        code, out, err, _ = self.run_tool(cad=cad)
        self.assertEqual(code, 0)
        self.assertEqual(self.case()["status"], "ok")
        self.assertEqual(self.case()["solver"]["findings"], ["yields", "solver_note"])

    def test_outputs(self):
        code, out, err, cad = self.run_tool()
        output = self.model / "work" / "strength"
        large = self.model / "work" / "strength-recompute" / "strength"
        kept = {p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()}
        self.assertFalse([name for name in kept if name.endswith((".vtu", ".glb"))])
        for name in ("strength-report.json", "strength-summary.md", "strength.json", "faces.json", "hang/study.json",
                     "hang/result.json", "hang/stress.png", "hang/displacement.png", "hang/setup.png",
                     "hang/stress-away-from-fixture.png"):
            self.assertIn(name, kept)
        self.assertTrue((large / "hang" / "result.vtu").is_file())
        self.assertTrue((large / "hang" / "result.glb").is_file())
        self.assertEqual(self.case()["files"]["large"], ["work/strength-recompute/strength/hang/result.vtu",
                                                         "work/strength-recompute/strength/hang/result.glb"])
        summary = (output / "strength-summary.md").read_text(encoding="utf-8")
        for words in ("Bambu PLA Basic", "Prusament PLA 17 − 3", "**假設**", "層的法向 +Z", "平放，60 × 10 面貼平台",
                      "離固定面邊緣 1.5 mm 以內", "求解器的峰值 149.3 MPa", "不採用", "| 結論 | 待填 |",
                      "線性靜力、剛性固定", "排除區內的應力沒有讀", "setup.png", "stress-away-from-fixture.png"):
            self.assertIn(words, summary)
        # A --large of its own.
        code, out, err, cad = self.run_tool("--large", "work/big")
        self.assertTrue((self.model / "work" / "big" / "hang" / "result.vtu").is_file())

    def test_large_folder_differs_per_output(self):
        # work/r002/strength and work/r003/strength must not share one folder of results.
        folders = {output: sc.default_large(self.model, self.model / output)
                   for output in ("work/strength", "work/r002/strength", "work/r003/strength",
                                  "releases/r002/addenda/2026-12-13-strength")}
        recompute = self.model / "work" / "strength-recompute"
        self.assertEqual(folders["work/strength"], recompute / "strength")
        self.assertEqual(folders["work/r002/strength"], recompute / "r002-strength")
        self.assertEqual(folders["work/r003/strength"], recompute / "r003-strength")
        self.assertEqual(folders["releases/r002/addenda/2026-12-13-strength"],
                         recompute / "releases-r002-addenda-2026-12-13-strength")
        outside = sc.default_large(self.model, self.root / "elsewhere" / "strength")
        self.assertEqual(outside.parent, recompute)
        self.assertTrue(outside.name.startswith("strength-"))

    def test_output_in_a_release(self):
        (self.model / "releases" / "r001").mkdir(parents=True)
        cad = FakeCad()
        code, out, err, _ = self.run_tool(output="releases/r001/strength", cad=cad)
        self.assertEqual(code, 1)
        self.assertIn("已交付的版本不能改", err)
        self.assertEqual(cad.calls, [])
        code, out, err, _ = self.run_tool(output="releases/r001/addenda/2026-12-13-strength")
        self.assertEqual(code, 4)
        self.assertTrue((self.model / "releases" / "r001" / "addenda" / "2026-12-13-strength" / sc.REPORT_NAME).is_file())

    def test_drawing_failure_is_a_warning(self):
        code, out, err, cad = self.run_tool(cad=FakeCad(snapshot_fails=True))
        self.assertEqual(code, 4)
        case = self.case()
        self.assertEqual(case["status"], "ok")
        self.assertTrue(any("setup.png 沒有畫出" in w for w in case["warnings"]))
        self.assertFalse((self.model / "work" / "strength" / "hang" / "setup.png").exists())

    def test_picture_glb(self):
        self.run_tool()
        large = self.model / "work" / "strength-recompute" / "strength" / "hang"
        setup = sc.read_glb(large / "setup.glb")
        doc, binary = sc.split_glb((large / "setup.glb").read_bytes())
        attributes = doc["meshes"][0]["primitives"][0]["attributes"]
        uv = sc.read_accessor(doc, binary, attributes["TEXCOORD_0"])
        held = [u for (u, _), face in zip(uv, setup["faces"]) if face == 0]
        loaded = [u for (u, _), face in zip(uv, setup["faces"]) if face == 1]
        other = [u for (u, _), face in zip(uv, setup["faces"]) if face > 1]
        self.assertEqual({round(u, 3) for u in held}, {sc.SETUP_U["fixture"]})
        self.assertEqual({round(u, 3) for u in loaded}, {sc.SETUP_U["load"]})
        self.assertEqual({round(u, 3) for u in other}, {sc.SETUP_U["other"]})
        # setup.png is drawn on the undeformed shape.
        positions = sc.read_accessor(doc, binary, attributes["POSITION"])
        skin, _, _ = surface()
        self.assertLess(1000 * max(abs(a - b) for p, q in zip(positions, skin) for a, b in zip(p, gltf(q))), 1e-3)
        away_doc, away_binary = sc.split_glb((large / "stress-away.glb").read_bytes())
        away = sc.read_accessor(away_doc, away_binary, away_doc["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"])
        self.assertTrue(all(sc.RAMP_LOW - 1e-6 <= u <= sc.RAMP_HIGH + 1e-6 for u, _ in away))
        self.assertAlmostEqual(max(u for u, _ in away), sc.RAMP_HIGH, places=5)

    def test_baseline(self):
        self.run_tool()
        baseline = self.report()
        baseline["faces"]["tip"][0]["area_mm2"] = 40.0       # 20 % smaller before
        baseline["faces"]["wall"][0]["center_mm"] = [0, 5, 2.4]  # 0.1 mm: not a change
        baseline["faces"]["wall"][0]["ref"] = "block/f:renamed"  # a new name alone is not a change
        baseline["cases"]["hang"]["adopted"]["stress_MPa"] = 60.0
        (self.model / "work" / "before.json").write_text(json.dumps(baseline, ensure_ascii=False), encoding="utf-8")
        code, out, err, cad = self.run_tool("--baseline", "work/before.json")
        report = self.report()
        self.assertEqual([change["face"] for change in report["face_changes"]], ["tip"])
        self.assertEqual(report["face_changes"][0]["area_change_pct"], 25.0)
        self.assertEqual(report["baseline"]["cases"][0]["before"]["stress_MPa"], 60.0)
        summary = (self.model / "work" / "strength" / sc.SUMMARY_NAME).read_text(encoding="utf-8")
        self.assertIn("### 和前一版對照", summary)
        self.assertIn("60.0 → 50.0", summary)
        self.assertIn("面積或位置變了", summary)

    def test_summarize_only(self):
        self.run_tool()
        first = self.case()
        cad = FakeCad(solve=lambda study, out: self.fail("solved again"))
        code, out, err, _ = self.run_tool("--summarize-only", cad=cad)
        self.assertEqual(code, 4)
        self.assertEqual(cad.solves(), [])
        self.assertTrue(any(call[:1] == ["doctor"] for call in cad.calls))
        again = self.case()
        self.assertEqual(again["adopted"], first["adopted"])
        # It needs no solver either.
        code, out, err, _ = self.run_tool("--summarize-only", cad=FakeCad(doctor=DOCTOR_MISSING))
        self.assertEqual(code, 4)

    def baseline(self, change=None, name="before.json"):
        """Run once, keep the report (changed by `change`) as an earlier release's."""
        self.run_tool()
        report = self.report()
        if change:
            change(report)
        (self.model / "work" / name).write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        return report

    def against_baseline(self):
        code, out, err, cad = self.run_tool("--baseline", "work/before.json")
        summary = (self.model / "work" / "strength" / sc.SUMMARY_NAME).read_text(encoding="utf-8")
        section = summary.split("### 和前一版對照")[1].split("### findings")[0]
        return code, out, section, self.report()["baseline"]["cases"][0]

    def test_baseline_without_a_force_uses_the_scale(self):
        def couple(report):
            report["cases"]["hang"]["load_to_reach_strength_N"] = {"in_layer": 0.0, "across_layers": 0.0}
            report["cases"]["hang"]["load_scale_to_strength"] = {"in_layer": 0.5, "across_layers": 0.25}
        data = scenario()
        data["cases"]["hang"]["loads"] = [{"faces": ["tip"], "type": "force", "vector_N": [0, 0, v]} for v in (50, -50)]
        self.write_scenario(data)
        self.baseline(couple)  # an old report wrote 0 N for a couple
        code, out, section, row = self.against_baseline()
        self.assertIn("負載的 0.5 倍／0.25 倍 → 負載的 0.62 倍／0.28 倍", section)
        self.assertNotIn("0 N", section)
        self.assertNotIn("?", section)

    def test_baseline_same_conditions_say_nothing(self):
        self.baseline()
        code, out, section, row = self.against_baseline()
        self.assertEqual(code, 4)
        self.assertEqual(row["conditions"], [])
        for text in (out, section):
            self.assertNotIn("計算條件不同", text)
            self.assertNotIn("無法判斷", text)
            self.assertNotIn("受力不同", text)

    def test_baseline_names_each_different_condition(self):
        def change(report):
            case = report["cases"]["hang"]
            report["mesh_settings"] = {"size_mm": 1.0, "refine": [{"center_mm": [0, 5, 2], "radius_mm": 3, "size_mm": 0.5}]}
            report["material"]["name"] = "PETG"
            report["material"]["E_MPa"]["value"] = 1500
            case["mesh"]["size_mm"] = 0.5
            case["exclude_mm"] = 0.8
            case["load_items"][0]["load"]["vector_N"] = [0, 0, -5]
            case["load_items"][0]["area_mm2"] = 40.0
        self.baseline(change)
        code, out, section, row = self.against_baseline()
        self.assertEqual(code, 4)  # a reminder only
        self.assertEqual([c["item"] for c in row["conditions"]],
                         ["mesh_size_mm", "mesh_settings", "exclude_mm", "material", "loads", "load_area_mm2"])
        self.assertEqual({c["state"] for c in row["conditions"]}, {"different"})
        for text in (out, section):
            self.assertIn("計算條件不同，應力不能直接比較", text)
            for words in ("0.5 mm → 1 mm", "refine", "0.8 mm → 1.5 mm", "PETG", "1500 MPa → ", "2060 MPa", "受力不同",
                          "5 N，−Z → ", "10 N，−Z", "40 mm² → 50 mm²"):
                self.assertIn(words, text)

    def test_baseline_mesh_and_area_within_five_percent_are_the_same(self):
        def mesh(report, before):
            report["cases"]["hang"]["mesh"]["size_mm"] = before

        def area(report, before):
            report["cases"]["hang"]["load_items"][0]["area_mm2"] = before

        # This release has a 1 mm mesh and a 50 mm2 loaded face.
        for item, change, now in (("mesh_size_mm", mesh, 1.0), ("load_area_mm2", area, 50.0)):
            for ratio, different in ((1.04, False), (0.96, False), (1.06, True), (0.94, True)):
                with self.subTest(item=item, ratio=ratio):
                    self.baseline(lambda report: change(report, now / ratio))
                    code, out, section, row = self.against_baseline()
                    self.assertEqual([c["item"] for c in row["conditions"]], [item] if different else [])
                    self.assertEqual("計算條件不同" in out, different)

    def test_baseline_exclusion_distance_is_rounded(self):
        # Against 1.5 mm: one step of the rounding is the same, two steps (more than 10 %) are not.
        for mm, different in ((1.4, False), (1.6, False), (1.3, True), (1.7, True)):
            with self.subTest(mm=mm):
                self.baseline(lambda report: report["cases"]["hang"].update(exclude_mm=mm))
                row = self.against_baseline()[3]
                self.assertEqual([c["item"] for c in row["conditions"]], ["exclude_mm"] if different else [])

    def test_baseline_with_another_reading_compares_like_with_like(self):
        def change(report):
            adopted = report["cases"]["hang"]["adopted"]
            adopted.update(source="solver_peak", stress_MPa=93.5)
            next(e for e in adopted["by_distance"] if e["mm"] == 1.5)["stress_MPa"] = 88.0
        self.baseline(change)
        code, out, section, row = self.against_baseline()
        self.assertEqual([c["item"] for c in row["conditions"]], ["reading"])
        self.assertEqual((row["before"]["stress_beyond_exclusion_MPa"], row["after"]["stress_beyond_exclusion_MPa"]),
                         (88.0, 50.0))
        self.assertIn("93.5 → 50.0", section)
        self.assertIn("88.0 → 50.0", section)
        self.assertIn("88.0 → 50.0", out)

    def test_baseline_renamed_faces_are_not_different(self):
        def change(report):
            for entries in report["faces"].values():
                for face in entries:
                    face["ref"] += "_old"
            report["cases"]["hang"]["load_items"][0]["load"]["faces"] = ["block/f:xmax_old"]
        self.baseline(change)
        self.assertEqual(self.against_baseline()[3]["conditions"], [])

    def test_baseline_old_report_without_the_fields(self):
        def strip(report):
            case = report["cases"]["hang"]
            for key in ("load_items", "exclude_mm", "mesh"):
                del case[key]
            del case["adopted"]["source"], case["adopted"]["by_distance"]
            del report["mesh_settings"], report["material"]
        self.baseline(strip)
        code, out, section, row = self.against_baseline()
        self.assertEqual(code, 4)
        self.assertEqual({c["state"] for c in row["conditions"]}, {"unknown"})
        self.assertEqual({c["item"] for c in row["conditions"]},
                         {"mesh_size_mm", "mesh_settings", "exclude_mm", "reading", "material", "loads", "load_area_mm2"})
        for text in (out, section):
            self.assertIn("無法判斷", text)
            self.assertNotIn("計算條件不同，應力不能直接比較", text)
        # Not even a case that failed, or one with nothing in it.
        for before in ({"status": "failed", "adopted": None, "mesh": None}, {"status": "ok"}):
            self.baseline(lambda report: report["cases"].update(hang=before))
            self.assertEqual(self.against_baseline()[0], 4)

    def test_baseline_loads_of_an_old_report_come_from_its_results(self):
        # An older report has no load_items; the result.json beside it records what was solved.
        data = scenario()
        data["cases"]["hang"]["loads"][0]["vector_N"] = [0, 0, -5]
        self.write_scenario(data)
        self.run_tool(output="work/old")
        path = self.model / "work" / "old" / sc.REPORT_NAME
        report = json.loads(path.read_text(encoding="utf-8"))
        del report["cases"]["hang"]["load_items"]
        path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        self.write_scenario(scenario())
        code, out, err, cad = self.run_tool("--baseline", f"work/old/{sc.REPORT_NAME}")
        row, = self.report()["baseline"]["cases"]
        self.assertEqual([(c["item"], c["state"]) for c in row["conditions"]], [("loads", "different")])
        self.assertIn("5 N，−Z → 10 N，−Z", out)

    def two_cases(self):
        data = scenario()
        data["cases"]["other"] = json.loads(json.dumps(data["cases"]["hang"]))
        return data

    def summarize(self):
        cad = FakeCad(solve=lambda study, out: self.fail("solved again"))
        code, out, err, _ = self.run_tool("--summarize-only", cad=cad)
        return code, out, self.report()["cases"]

    def test_summarize_only_refuses_results_of_another_study(self):
        self.write_scenario(self.two_cases())
        self.run_tool()
        solved = self.report()["cases"]
        study_file = self.model / "work" / "strength" / "hang" / "study.json"
        recorded = json.loads(study_file.read_text(encoding="utf-8"))

        def loads(data):
            data["cases"]["hang"]["loads"][0]["vector_N"] = [0, 0, -100]

        def held(data):
            data["cases"]["hang"]["loads"][0]["faces"] = ["top"]
            data["faces"]["top"] = {"surface": "plane", "normal": "+Z"}

        for change, words in ((loads, ("負載", "-10", "-100")), (held, ("負載", "block/f:xmax", "block/f:zmax"))):
            with self.subTest(words=words):
                data = self.two_cases()
                change(data)
                self.write_scenario(data)
                study_file.write_text("{}", encoding="utf-8")
                code, out, cases = self.summarize()
                self.assertEqual(code, 1)
                self.assertEqual(cases["hang"]["status"], "failed")
                for word in words:
                    self.assertIn(word, cases["hang"]["reason"])
                self.assertEqual(cases["other"]["status"], "ok")
                self.assertEqual(cases["other"]["adopted"], solved["other"]["adopted"])
                # The study beside the results is the one that was solved.
                self.assertEqual(json.loads(study_file.read_text(encoding="utf-8")), recorded)
        # Both cases use the mesh and the material.
        for changes, word in (({"mesh": {"size_mm": 0.5}}, "網格"), ({"material": {"name": "PETG"}}, "材料")):
            with self.subTest(word=word):
                self.write_scenario({**self.two_cases(), **changes})
                code, out, cases = self.summarize()
                self.assertEqual(code, 1)
                self.assertEqual({c["status"] for c in cases.values()}, {"failed"})
                self.assertIn(word, cases["hang"]["reason"])

    def test_summarize_only_accepts_what_does_not_change_the_solve(self):
        self.run_tool()
        data = scenario(margin=1.2, regions={"far_end": {"label": "末端", "x": [50, None]}})
        data["cases"]["hang"].update(judged_by="across_layers", why="改用層間", label="新名稱")
        data["cases"]["hang"]["loads"][0]["vector_N"] = [0, 0, -10.0]
        self.write_scenario(data)
        code, out, cases = self.summarize()
        self.assertEqual(code, 4)
        self.assertEqual((cases["hang"]["status"], cases["hang"]["judged_by"]), ("ok", "across_layers"))
        self.assertIn("far_end", cases["hang"]["regions"])

    def test_summarize_only_checks_the_step_and_keeps_the_time(self):
        self.run_tool()
        large = self.model / "work" / "strength-recompute" / "strength" / "hang"
        record = json.loads((large / sc.SOLVE_RECORD).read_text(encoding="utf-8"))
        self.assertEqual(record["step_sha256"], sc.sha256(self.step))
        record["elapsed_s"] = 47.5
        (large / sc.SOLVE_RECORD).write_text(json.dumps(record), encoding="utf-8")
        code, out, cases = self.summarize()
        self.assertEqual((code, cases["hang"]["elapsed_s"]), (4, 47.5))
        self.assertNotIn("無法確認是同一個 STEP", out)
        # Results of an older version of the tool have no record: summarised, and said.
        (large / sc.SOLVE_RECORD).unlink()
        code, out, cases = self.summarize()
        self.assertEqual((code, cases["hang"]["status"], cases["hang"]["elapsed_s"]), (4, "ok", None))
        self.assertIn("無法確認是同一個 STEP", out)
        self.assertIn("無法確認是同一個 STEP",
                      (self.model / "work" / "strength" / sc.SUMMARY_NAME).read_text(encoding="utf-8"))
        # Another STEP.
        (large / sc.SOLVE_RECORD).write_text(json.dumps(record), encoding="utf-8")
        self.step.write_text("ISO-10303-21; changed", encoding="utf-8")
        code, out, cases = self.summarize()
        self.assertEqual((code, cases["hang"]["status"]), (1, "failed"))
        self.assertIn("STEP", cases["hang"]["reason"])

    def test_failed_solve_leaves_no_solve_record(self):
        self.run_tool()
        large = self.model / "work" / "strength-recompute" / "strength" / "hang"
        self.assertTrue((large / sc.SOLVE_RECORD).is_file())
        self.run_tool(cad=FakeCad(solve=lambda study, out: (1, json.dumps({"ok": False, "error": "no"}), "")))
        self.assertFalse((large / sc.SOLVE_RECORD).exists())

    def test_json_output(self):
        code, out, err, cad = self.run_tool("--json")
        self.assertEqual(json.loads(out)["exit_code"], code)


# ---------------------------------------------------------------------------
# A real solve


CANTILEVER = textwrap.dedent("""
    import sys
    import build123d as bd
    bd.export_step(bd.Box(60, 10, 5, align=(bd.Align.MIN, bd.Align.MIN, bd.Align.MIN)), sys.argv[1])
""")


class SolveTest(unittest.TestCase):
    """A 60 x 10 x 5 mm cantilever held at x = 0, 1 N down at x = 60."""

    FORCE_N = 1.0

    @classmethod
    def setUpClass(cls):
        cad = shutil.which("cad")
        if not cad:
            raise unittest.SkipTest("needs cad on PATH")
        state, detail, _ = sc.check_solver(sc.cad_runner)
        if state != "ok":
            raise unittest.SkipTest(f"needs the calculix integration installed (cad doctor: {detail})")
        sys.path.insert(0, str(ROOT / "tools"))
        from check_setup import server_running
        try:
            if not server_running(cad):
                raise unittest.SkipTest("needs a running cad server to build the STEP (cad server start)")
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            raise unittest.SkipTest(str(error)) from error
        cls.temp = tempfile.TemporaryDirectory(prefix="strength-solve-test-")
        root = Path(cls.temp.name).resolve()
        (root / "config").mkdir()
        shutil.copyfile(MATERIALS, root / "config" / "print-materials.json")
        (root / "config" / "workshop.json").write_text(json.dumps({"units": "mm", "print_defaults": {}}), encoding="utf-8")
        model = root / "models" / "beam"
        (model / "src").mkdir(parents=True)
        (model / "work").mkdir()
        (model / "model.json").write_text(json.dumps({"name": "懸臂", "parameters_mm": {},
                                                      "print_overrides": {"filament": ["PLA"]}}), encoding="utf-8")
        script = root / "build.py"
        script.write_text(CANTILEVER, encoding="utf-8")
        step = model / "work" / "beam.step"
        result = subprocess.run([cad, "run", str(script), str(step)], cwd=root, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=600)
        if result.returncode != 0 or not step.is_file():
            cls.temp.cleanup()
            raise RuntimeError(f"building the cantilever failed:\n{result.stdout}\n{result.stderr}")
        data = scenario(mesh={"size_mm": 1.5})
        data["cases"]["hang"]["loads"][0]["vector_N"] = [0, 0, -cls.FORCE_N]
        (model / "src" / "strength.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        started = time.monotonic()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            cls.code = sc.main(["beam", "work/beam.step", "--output", "work/strength"], root=root, cwd=model)
        cls.elapsed = time.monotonic() - started
        cls.out, cls.err, cls.model = out.getvalue(), err.getvalue(), model
        report = model / "work" / "strength" / sc.REPORT_NAME
        cls.report = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else None

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.assertIsNotNone(self.report, f"no report (exit {self.code}):\n{self.out}\n{self.err}")
        self.case = self.report["cases"]["hang"]
        self.assertEqual(self.case["status"], "ok", self.out)

    def test_deflection(self):
        e = self.report["material"]["E_MPa"]["value"]
        inertia = W * H ** 3 / 12
        expected = self.FORCE_N * L ** 3 / (3 * e * inertia)
        self.assertLess(abs(self.case["max_displacement_mm"] - expected) / expected, 0.15,
                        f"{self.case['max_displacement_mm']} vs {expected}")

    def test_stress_away_from_the_wall(self):
        adopted = self.case["adopted"]
        x = adopted["at_mm"][0]
        expected = self.FORCE_N * (L - x) * (H / 2) / (W * H ** 3 / 12)
        self.assertLess(abs(adopted["stress_MPa"] - expected) / expected, 0.2, f"{adopted} vs {expected}")

    def test_solver_peak_on_the_held_edge_is_not_used(self):
        solver = self.case["solver"]
        self.assertTrue(solver["peak_on_fixture"] or solver["peak_distance_to_fixture_edge_mm"] < self.case["exclude_mm"],
                        solver)
        self.assertEqual(self.case["adopted"]["source"], "away_from_fixture_edges")
        self.assertGreater(solver["peak_MPa"], self.case["adopted"]["stress_MPa"])
        self.assertEqual(self.case["fixture_edges"]["length_mm"], 30.0)

    def test_files(self):
        output = self.model / "work" / "strength"
        for name in ("strength-report.json", "strength-summary.md", "hang/study.json", "hang/result.json",
                     "hang/stress.png", "hang/displacement.png", "hang/setup.png", "hang/stress-away-from-fixture.png"):
            self.assertTrue((output / name).is_file(), name)
        self.assertEqual(self.case["warnings"], [])
        print(f"\n[strength_check real solve: {self.elapsed:.0f} s, exit {self.code}]", file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
