"""Tests for tools/compare_orientations.py.

The unit tests need neither cad nor Bambu Studio: candidates are injected, and the fake slicer from
test_slice_report.py is reused with two changes: it reads binary STL, and a plan.json beside it picks
each turned mesh's behaviour and time by the mesh's number (01-..., 02-...). The integration class
runs only when a real Bambu Studio with the `Bambu Lab A1 0.4 nozzle` preset is installed.
"""

import contextlib
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest

try:
    import test_slice_report as base
except ImportError:  # run as tests.test_compare_orientations
    from tests import test_slice_report as base

from tools import compare_orientations as co
from tools import measure_mesh
from tools import slice_report as sr

HERE = Path(__file__).resolve().parent
CLIP = HERE / "orientation-candidates-clip.json"
UPRIGHT = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
LYING = [[1, 0, 0], [0, 0, -1], [0, 1, 0]]
UPSIDE_DOWN = [[1, 0, 0], [0, -1, 0], [0, 0, -1]]
T_PROFILE = [(15, 0), (25, 0), (25, 20), (40, 20), (40, 25), (0, 25), (0, 20), (15, 20)]
T_CAPS = [(0, 1, 2), (0, 2, 7), (6, 7, 5), (7, 2, 4), (7, 4, 5), (2, 3, 4)]

READ_HEIGHTS = r'''
def read_heights(mesh):
    import struct
    data = mesh.read_bytes()
    if len(data) >= 84 and len(data) == 84 + 50 * struct.unpack_from("<I", data, 80)[0]:
        return [rec[2 + 3 * k] for rec in struct.iter_unpack("<12fH", data[84:]) for k in range(1, 4)]
    return [float(line.split()[3]) for line in data.decode("latin-1").splitlines()
            if line.strip().startswith("vertex")]
'''


def fake_slicer():
    """test_slice_report's fake slicer, reading binary STL and following plan.json."""
    text = base.FAKE_SLICER
    swaps = [
        ('heights = [float(line.split()[3]) for line in mesh.read_text().splitlines() '
         'if line.strip().startswith("vertex")]', "heights = read_heights(mesh)"),
        ('mode = mesh.stem.split("_")[0]',
         'mode = mesh.stem.split("_")[0]\n'
         'plan_file = Path(__file__).with_name("plan.json")\n'
         'step = (json.loads(plan_file.read_text()) if plan_file.is_file() else {}).get(mesh.stem.split("-")[0], {})\n'
         'mode = step.get("mode", mode)\n'
         'base_time = step.get("time", 900)'),
        ('"total_predication": 900.0 + (120', '"total_predication": base_time + (120'),
        ("% (900 + (120", "% (base_time + (120"),
    ]
    for old, new in swaps:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return text.replace("\nargs = sys.argv[1:]", READ_HEIGHTS + "\nargs = sys.argv[1:]", 1)


def candidate(name, matrix, rank, *, height=10.0, contact=100.0, support=0.0, fits=True, bbox=None):
    return {"orientation": name, "rotation": matrix, "rotate": f"bd.Rot({name})", "rank": rank,
            "score": rank / 10, "build_height_mm": height, "bed_contact_mm2": contact,
            "support_volume_mm3": support, "fits": fits, "bbox_mm": bbox}


def cad_answer(*candidates):
    return {"ok": True, "measurements": {"orientations": {"candidates": list(candidates)}}}


def four_boxes():
    """Four candidates for a 10 mm cube: identity and three distinct others."""
    return cad_answer(candidate("current_plus_z", UPRIGHT, 1, contact=100),
                      candidate("a", LYING, 2, contact=200),
                      candidate("b", UPSIDE_DOWN, 3, contact=300),
                      candidate("c", [[0, 0, 1], [0, 1, 0], [-1, 0, 0]], 4, contact=400))


class Workshop(base.Workshop):
    def setUp(self):
        super().setUp()
        self.fake.write_text(fake_slicer(), encoding="utf-8")
        self.calls = []

    def plan(self, **steps):
        """Behaviour per turned mesh number, e.g. plan(o1=("support", 900), o2=("ok", 800))."""
        data = {key[1:].zfill(2): {"mode": mode, "time": time} for key, (mode, time) in steps.items()}
        self.write(self.base / "plan.json", data)

    def given(self, answer):
        def candidates(path, kind, flags, folder):
            self.calls.append((Path(path), kind, list(flags), Path(folder)))
            return answer
        return candidates

    def compare(self, file, answer=None, **kwargs):
        kwargs.setdefault("dirs", self.dirs)
        kwargs.setdefault("command", self.command)
        kwargs.setdefault("root", self.root)
        kwargs.setdefault("cwd", self.base)
        kwargs.setdefault("candidates", self.given(answer if answer is not None else four_boxes()))
        return co.compare("part", str(file), str(self.out), **kwargs)

    def run_cli(self, *argv, answer=None, **kwargs):
        kwargs.setdefault("dirs", self.dirs)
        kwargs.setdefault("command", self.command)
        kwargs.setdefault("candidates", self.given(answer if answer is not None else four_boxes()))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = co.main([str(a) for a in argv], root=self.root, **kwargs)
        if "--json" in argv:
            json.loads(out.getvalue())
        else:
            last = (out.getvalue().strip() or err.getvalue().strip()).splitlines()[-1]
            self.assertTrue(last.startswith(f"結束碼 {code}："), last)
        return code, out.getvalue(), err.getvalue()

    def rows(self, doc):
        return {r["index"]: r for r in doc["orientations"]}


class ChooseTest(unittest.TestCase):
    def names(self, chosen):
        return [c["orientation"] for c in chosen]

    def test_current_first_then_rank(self):
        listed = [candidate("b", LYING, 3, height=20), candidate("current_plus_z", UPRIGHT, 2),
                  candidate("a", UPSIDE_DOWN, 1, height=30), candidate("c", LYING, 4, height=40)]
        chosen, considered = co.choose(listed, 3)
        self.assertEqual(self.names(chosen), ["current_plus_z", "a", "b"])
        skipped = {e["orientation"]: e["skipped"] for e in considered if not e["chosen"]}
        self.assertIn("--count 3", skipped["c"])

    def test_current_synthesized_when_not_listed(self):
        chosen, considered = co.choose([candidate("a", LYING, 1, height=30)], 4)
        self.assertEqual(self.names(chosen), ["current_plus_z", "a"])
        self.assertTrue(co.is_identity(chosen[0]["rotation"]))
        self.assertTrue(chosen[0]["synthesized"])
        self.assertIn("單位矩陣", considered[0]["note"])

    def test_unfit_and_identity_duplicates_skipped(self):
        listed = [candidate("current_plus_z", UPRIGHT, 1), candidate("big", LYING, 2, height=300, fits=False),
                  candidate("again", UPRIGHT, 3, height=50), candidate("ok", UPSIDE_DOWN, 4, height=20)]
        chosen, considered = co.choose(listed, 4)
        self.assertEqual(self.names(chosen), ["current_plus_z", "ok"])
        skipped = {e["orientation"]: e["skipped"] for e in considered if not e["chosen"]}
        self.assertIn("成型範圍", skipped["big"])
        self.assertIn("單位矩陣", skipped["again"])

    def test_current_kept_even_when_unfit(self):
        chosen, _ = co.choose([candidate("current_plus_z", UPRIGHT, 1, fits=False)], 4)
        self.assertEqual(self.names(chosen), ["current_plus_z"])

    def test_mirror_twins_skipped(self):
        listed = [candidate("current_plus_z", UPRIGHT, 1, height=12, contact=1249, support=0),
                  candidate("p45", LYING, 2, height=23.137, contact=30.55, support=1.23),
                  candidate("m45", UPSIDE_DOWN, 3, height=23.137, contact=30.55, support=1.28),
                  candidate("near", LYING, 4, height=23.137, contact=30.55, support=2.5),
                  candidate("big1", LYING, 5, height=50, contact=5.37, support=4710.84),
                  candidate("big2", UPSIDE_DOWN, 6, height=50, contact=5.37, support=4705.6)]
        chosen, considered = co.choose(listed, 10)
        self.assertEqual(self.names(chosen), ["current_plus_z", "p45", "near", "big1"])
        skipped = {e["orientation"]: e["skipped"] for e in considered if not e["chosen"]}
        self.assertIn("p45", skipped["m45"])
        self.assertIn("鏡像", skipped["big2"])

    def test_count_larger_than_available_takes_all(self):
        chosen, _ = co.choose(four_boxes()["measurements"]["orientations"]["candidates"], 10)
        self.assertEqual(self.names(chosen), ["current_plus_z", "a", "b", "c"])

    def test_real_cad_sample(self):
        listed = co.candidate_list(json.loads(CLIP.read_text(encoding="utf-8")))
        self.assertEqual(len(listed), 10)
        chosen, considered = co.choose(listed, 4)
        self.assertEqual(self.names(chosen), ["current_plus_z", "face_down:clip/clip/face 23", "rot_minus_90_x",
                                              "flip_180_x"])
        self.assertEqual(chosen[2]["rotate"], "bd.Rot(-90, 0, 0)")
        self.assertEqual(len(considered), 10)
        skipped = {e["orientation"]: e["skipped"] for e in considered if not e["chosen"]}
        self.assertIn("鏡像", skipped["face_down:clip/clip/face 45"])
        self.assertIn("鏡像", skipped["rot_plus_90_x"])
        chosen, _ = co.choose(listed, 10)
        self.assertNotIn("face_down:clip/clip/face 9", self.names(chosen))
        self.assertIn("face_down:clip/clip/face 12", self.names(chosen))
        # cad's support estimate is sampled: these mirror twins differ by 2.6% (1982 vs 2035 mm3).
        self.assertIn("rot_plus_90_y", self.names(chosen))
        self.assertNotIn("rot_minus_90_y", self.names(chosen))
        self.assertEqual(len(chosen), 6)

    def test_bad_answers(self):
        for answer in ({}, {"measurements": {"orientations": {"candidates": []}}}, [], [{"orientation": "x"}],
                       [{"rotation": [[1, 0], [0, 1]]}]):
            with self.subTest(answer), self.assertRaises(co.CandidateError):
                co.candidate_list(answer)


class TurnTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.tee = base.extrusion_stl(self.base / "t.stl", T_PROFILE, T_CAPS, 10)

    def test_matrix_applied_and_rested_on_bed(self):
        moved, size = co.rotate([((0, 0, 25), (40, 0, 20), (0, 10, 0))], LYING)
        # p' = R·p: (x, y, z) -> (x, -z, y), then shifted so every axis starts at 0.
        self.assertEqual(moved, [((0, 0, 0), (40, 5, 0), (0, 25, 10))])
        self.assertEqual(size, [40, 25, 10])

    def test_sizes_of_the_t(self):
        _, triangles = measure_mesh.read_stl(self.tee)
        for matrix, expected in ((UPRIGHT, [40, 10, 25]), (LYING, [40, 25, 10]), (UPSIDE_DOWN, [40, 10, 25])):
            with self.subTest(matrix):
                moved, size = co.rotate(triangles, matrix)
                self.assertEqual([round(v, 6) for v in size], expected)
                self.assertEqual(min(p[2] for t in moved for p in t), 0)

    def test_binary_written_and_read_back(self):
        _, triangles = measure_mesh.read_stl(self.tee)  # ASCII input
        moved, _ = co.rotate(triangles, LYING)
        out = co.write_binary_stl(self.base / "out" / "lying.stl", moved)
        self.assertEqual(out.stat().st_size, 84 + 50 * len(triangles))
        data = measure_mesh.measure(out)
        self.assertEqual(data["format"], "stl-binary")
        self.assertTrue(data["valid"])
        self.assertEqual(data["normals"], "outward")  # a rotation keeps the winding
        self.assertEqual(data["bounds"]["size"], [40.0, 25.0, 10.0])
        self.assertEqual(data["bounds"]["min"], [0.0, 0.0, 0.0])
        # Binary input turned again.
        fmt, again = measure_mesh.read_stl(out)
        self.assertEqual(fmt, "stl-binary")
        _, size = co.rotate(again, [[1, 0, 0], [0, 0, 1], [0, -1, 0]])
        self.assertEqual([round(v, 4) for v in size], [40, 10, 25])

    def test_size_mismatch(self):
        self.assertIsNone(co.size_mismatch([40, 25, 10], [40, 25, 10.05]))
        self.assertIsNone(co.size_mismatch([60, 23.1, 23.1], [60.0, 23.137, 23.137]))
        self.assertIsNone(co.size_mismatch([40, 25, 10], None))
        self.assertIn("各軸對調", co.size_mismatch([40, 25, 10], [40, 10, 25]))
        self.assertIn("尺寸不同", co.size_mismatch([40, 25, 10], [40, 25, 12]))


class CompareTest(Workshop):
    def test_ranking_recommendation_and_files(self):
        self.plan(o1=("support", 900), o2=("ok", 1000), o3=("ok", 800), o4=("error", 900))
        stl = self.stl("cube.stl")
        doc = self.compare(stl)
        self.assertEqual((doc["status"], doc["exit_code"]), ("done", 0), doc["reason"])
        rows = self.rows(doc)
        self.assertEqual(doc["ranking"], [3, 2, 1])
        self.assertEqual(doc["excluded"], [4])
        self.assertIs(rows[1]["slice"]["needs_support"], True)
        self.assertEqual(rows[1]["slice"]["printed_run"], "supported")
        self.assertEqual(rows[1]["slice"]["printed_time_s"], 1020)
        self.assertEqual(rows[4]["slice"]["status"], "failed")
        advice = doc["recommendation"]
        self.assertEqual((advice["action"], advice["index"], advice["rotate"]), ("switch", 3, "bd.Rot(b)"))
        self.assertIn("可以免除支撐", advice["reasons"])
        self.assertEqual(advice["differences"]["printed_time_s"], [1020, 800])
        self.assertEqual(advice["differences"]["support_g"][1], 0)
        # Files: one binary STL per orientation, the slice report, the comparison report.
        meshes = sorted(p.name for p in (self.out / "meshes").iterdir())
        self.assertEqual(meshes, ["01-current_plus_z.stl", "02-a.stl", "03-b.stl", "04-c.stl"])
        self.assertTrue((self.out / "slices" / sr.REPORT_NAME).is_file())
        self.assertEqual(doc["slice_report"], str(self.out / "slices" / sr.REPORT_NAME))
        saved = json.loads((self.out / co.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(saved["ranking"], [3, 2, 1])
        self.assertEqual(saved["material"], "PLA")
        self.assertEqual(saved["model"], "part")
        self.assertEqual(saved["orientations"][1]["mesh_size_mm"], [10, 10, 10])
        # The candidates were asked for with the workshop's nozzle and the A1's build volume.
        path, kind, flags, folder = self.calls[0]
        self.assertEqual((path, kind, folder), (stl.resolve(), "stl", self.out))
        self.assertEqual(flags[:2], ["--nozzle", "0.4"])
        self.assertIn("--build-volume", flags)
        # And with the layer height of the process preset the slices use.
        self.assertEqual(flags[2:4], ["--layer-height", "0.2"])
        self.assertEqual(saved["cad_flags"], flags)
        self.assertEqual((saved["check_layer_height"]["mm"], saved["check_layer_height"]["origin"]), (0.2, "preset"))
        self.assertEqual((saved["mesh_closed"], [c["role"] for c in saved["source_mesh_checks"]]), (True, ["sliced"]))

    def test_failed_requirement_goes_last(self):
        self.model(print_requirements={"max_time_min": 16})
        self.plan(o1=("support", 800), o2=("ok", 1000), o3=("ok", 1100), o4=("ok", 950))
        doc = self.compare(self.stl("cube.stl"))
        rows = self.rows(doc)
        self.assertEqual(doc["ranking"], [4, 1, 2, 3])
        self.assertEqual(rows[1]["requirements_state"], "pass")
        self.assertEqual(rows[2]["failed_requirements"], ["max_time_min"])
        self.assertEqual(doc["recommendation"]["action"], "switch")  # 950 s against 920 s with supports
        self.assertEqual(doc["recommendation"]["index"], 4)
        self.assertEqual(doc["recommendation"]["reasons"], ["可以免除支撐"])

    def test_time_breaks_ties_and_threshold(self):
        cases = [(905, "keep"), (900, "switch"), (850, "switch")]
        for time, action in cases:
            with self.subTest(time):
                self.plan(o1=("ok", 1000), o2=("ok", time), o3=("ok", 1200), o4=("ok", 1100))
                doc = self.compare(self.stl("cube.stl"))
                self.assertEqual(doc["ranking"], [2, 1, 4, 3])
                advice = doc["recommendation"]
                self.assertEqual(advice["action"], action)
                if action == "keep":
                    self.assertEqual(advice["index"], 1)
                    self.assertEqual(advice["best"]["index"], 2)
                    self.assertIn("差距不大", advice["reasons"][0])
                else:
                    self.assertEqual(advice["index"], 2)
                    self.assertTrue(advice["reasons"][0].startswith("時間少"))

    def test_current_failing_a_requirement_switches(self):
        self.model(print_requirements={"max_time_min": 15.5})
        self.plan(o1=("ok", 950), o2=("ok", 900), o3=("ok", 1200), o4=("ok", 1100))
        doc = self.compare(self.stl("cube.stl"))
        advice = doc["recommendation"]
        self.assertEqual((advice["action"], advice["index"]), ("switch", 2))
        self.assertEqual(len(advice["reasons"]), 1)
        self.assertIn("目前的擺法不符合列印要求（時間上限）", advice["reasons"][0])

    def test_current_best_keeps(self):
        self.plan(o1=("ok", 800), o2=("support", 700), o3=("ok", 900), o4=("ok", 1000))
        code, out, _ = self.run_cli("part", self.stl("cube.stl"), "--output", self.out)
        self.assertEqual(code, 0)
        saved = json.loads((self.out / co.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(saved["ranking"], [1, 3, 4, 2])
        self.assertEqual(saved["recommendation"]["action"], "keep")
        self.assertIn("建議：維持目前的擺法。", out)
        self.assertNotIn("轉向後重新匯出", out)

    def test_current_not_sliced(self):
        self.plan(o1=("error", 900), o2=("ok", 1000), o3=("ok", 1200), o4=("ok", 1100))
        doc = self.compare(self.stl("cube.stl"))
        self.assertEqual(doc["excluded"], [1])
        advice = doc["recommendation"]
        self.assertEqual((advice["action"], advice["index"]), ("switch", 2))
        self.assertIn("無法切片", advice["reasons"][0])
        self.assertIsNone(advice["differences"])

    def test_untrusted_rows_do_not_take_part(self):
        self.plan(o1=("ok", 1000), o2=("wrong", 100), o3=("ok", 1200), o4=("ok", 1100))
        doc = self.compare(self.stl("cube.stl"))
        self.assertEqual(doc["exit_code"], 0)
        self.assertEqual(doc["excluded"], [2])
        self.assertEqual(doc["ranking"], [1, 4, 3])

    def test_text_output(self):
        self.model(print_requirements={"supports": "none"})
        self.plan(o1=("support", 900), o2=("ok", 1000), o3=("ok", 850), o4=("error", 900))
        code, out, _ = self.run_cli("part", self.stl("cube.stl"), "--output", self.out)
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "Orientation comparison for part (Bambu Studio 02.09.01.70)")
        header = lines[1]
        for name in ("#", "擺法", "高度", "需要支撐", "支撐", "總用料", "時間", "列印要求", "幾何名次"):
            self.assertIn(name, header)
        self.assertTrue(lines[2].startswith("  1  bd.Rot(b)"), lines[2])
        current = next(line for line in lines if "目前  bd.Rot(current_plus_z)" in line)
        self.assertIn("不符合（支撐）", current)
        self.assertIn("約 0.15 g", current)
        self.assertIn("15 分 0 秒", current)  # supports forbidden: the configured run's time
        # Columns line up by display width.
        starts = {sr.width(line[:line.index("10 mm")]) for line in lines[2:6]}
        self.assertEqual(len(starts), 1, lines[1:6])
        self.assertIn("不參與排序", out)
        self.assertIn("建議：改用 bd.Rot(b)（b），可以免除支撐、目前的擺法不符合列印要求（支撐），這個擺法符合。", out)
        self.assertIn("在模型腳本以 bd.Rot(b) 轉向後重新匯出", out)
        self.assertIn("bd.Rot(b) 與目前相比：支撐 約 0.15 g → 0 g", out)
        self.assertIn("以 PLA 計算。", out)
        code, out, _ = self.run_cli("part", self.stl("cube.stl"), "--output", self.out, "--json")
        self.assertEqual(json.loads(out)["recommendation"]["index"], 3)

    def test_bbox_mismatch_warns(self):
        answer = cad_answer(candidate("current_plus_z", UPRIGHT, 1),
                            candidate("flat", LYING, 2, contact=300, bbox=[40, 10, 25]),
                            candidate("good", LYING, 3, contact=500, bbox=[40, 25, 10]))
        tee = base.extrusion_stl(self.parts / "t.stl", T_PROFILE, T_CAPS, 10)
        doc = self.compare(tee, answer)
        rows = self.rows(doc)
        self.assertTrue(any("旋轉矩陣" in w for w in rows[2]["warnings"]))
        self.assertFalse(any("旋轉矩陣" in w for w in rows[3]["warnings"]))
        self.assertEqual(rows[2]["mesh_size_mm"], [40, 25, 10])

    def test_step_is_converted_once(self):
        step = self.write(self.parts / "body.step", "ISO-10303-21;")
        calls = []

        def converts(src, dst, tolerance):
            calls.append((Path(src), Path(dst), tolerance))
            base.box_stl(Path(dst), (10, 10, 12))

        doc = self.compare(step, converter=converts, tolerance=0.01)
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        self.assertEqual(calls, [(step.resolve(), self.out / "meshes" / "body_source.stl", 0.01)])
        self.assertEqual(self.calls[0][1], "step")
        self.assertEqual(self.rows(doc)[2]["mesh_size_mm"], [10, 12, 10])
        # At cad's default tolerance a second, finer mesh is made for the closed-mesh check only.
        del calls[:]
        doc = self.compare(step, converter=converts)
        self.assertEqual([(dst, tolerance) for _, dst, tolerance in calls],
                         [(self.out / "meshes" / "body_source.stl", None),
                          (self.out / "mesh-check" / "body_0.01.stl", 0.01)])
        self.assertEqual([(c["role"], c["closed"]) for c in doc["source_mesh_checks"]],
                         [("sliced", True), ("fine", True)])
        self.assertEqual((doc["exit_code"], doc["mesh_closed"]), (0, True))

    def test_explicit_layer_height_setting_is_used_for_the_candidates(self):
        self.legacy(layer_height_mm=0.16)
        self.compare(self.stl("cube.stl"))
        flags = self.calls[0][2]
        self.assertEqual(flags[flags.index("--layer-height") + 1], "0.16")


class MeshAndOutputTest(Workshop):
    def test_open_source_mesh_is_compared_and_exits_5(self):
        mesh = base.holed_stl(self.parts / "cube.stl")
        code, out, _ = self.run_cli("part", mesh, "--output", self.out)
        self.assertEqual(code, co.EXIT_MESH)
        saved = json.loads((self.out / co.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual((saved["status"], saved["exit_code"], saved["mesh_closed"]), ("done", 5, False))
        self.assertEqual(len(saved["ranking"]), 4)
        self.assertEqual(saved["source_mesh_checks"][0]["open_edges"], 3)
        lines = out.splitlines()
        self.assertIn("來源網格不封閉：切片用的網格 3 條破邊，位於 x 0–10、y 0–10、z 10–10。比較結果僅供參考", lines[1])
        # Said once above the table, not once per orientation.
        self.assertEqual(out.count(sr.MESH_OPEN_WARNING), 0)
        self.assertFalse(any(sr.MESH_OPEN_WARNING in w for row in saved["orientations"] for w in row["warnings"]))
        self.assertEqual(saved["warnings"].count("切片用的網格有 1 個退化三角形"), 0)
        # The turned meshes keep the hole.
        self.assertEqual(measure_mesh.measure(self.out / "meshes" / "02-a.stl")["open_edges"], 3)

    def test_hole_only_in_the_fine_mesh_exits_5(self):
        step = self.write(self.parts / "body.step", "ISO-10303-21;")

        def converts(src, dst, tolerance):
            (base.holed_stl if tolerance == sr.FINE_CHECK_TOLERANCE_MM else base.box_stl)(Path(dst))

        doc = self.compare(step, converter=converts)
        self.assertEqual((doc["status"], doc["exit_code"], doc["mesh_closed"]), ("done", 5, False))
        self.assertIn("切片用的網格封閉；0.01 mm 的網格 3 條破邊", co.format_text(doc))

    def test_mesh_findings_are_listed_once(self):
        triangles = base.box_triangles()
        a, b, _ = triangles[0]
        mesh = base.write_stl(self.parts / "cube.stl", triangles + [[a, a, b]])
        code, out, _ = self.run_cli("part", mesh, "--output", self.out)
        self.assertEqual(code, 0)
        self.assertEqual(out.count("退化三角形"), 1)

    def test_busy_meshes_folder_fails_with_a_report(self):
        from unittest import mock
        mesh = self.stl("cube.stl")
        self.assertEqual(self.compare(mesh)["exit_code"], 0)
        folder = self.out / "meshes"

        def rmtree(path, *args, **kwargs):
            raise PermissionError(32, "程序無法存取檔案，因為檔案正由另一個程序使用。", str(path))

        with mock.patch.object(sr.shutil, "rmtree", rmtree), mock.patch.object(sr.time, "sleep", lambda s: None):
            code, out, err = self.run_cli("part", mesh, "--output", self.out)
        self.assertEqual((code, err), (1, ""))
        self.assertIn(f"無法清除上一次的輸出 {folder}", out)
        self.assertIn("--output", out)
        saved = json.loads((self.out / co.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual((saved["status"], saved["exit_code"]), ("failed", 1))
        self.assertIn("正由另一個程序使用", saved["reason"])

    def test_retried_crash_is_noted_on_its_row(self):
        self.plan(o1=("ok", 900), o2=("crash", 800), o3=("ok", 1000), o4=("dead", 900))
        code, out, _ = self.run_cli("part", self.stl("cube.stl"), "--output", self.out)
        self.assertEqual(code, 0)
        saved = json.loads((self.out / co.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(saved["ranking"], [2, 1, 3])
        self.assertEqual(saved["excluded"], [4])
        self.assertIn("重試後成功", out)
        self.assertIn("重試一次後仍然失敗", out)


class ExitCodeTest(Workshop):
    def test_candidates_failure_exits_1(self):
        def not_running(path, kind, flags, folder):
            raise co.CandidateError("cad 服務沒有在執行，無法取得候選擺向。請先執行 `cad server start` 再比較")

        code, out, _ = self.run_cli("part", self.stl("cube.stl"), "--output", self.out, candidates=not_running)
        self.assertEqual(code, 1)
        self.assertIn("cad server start", out)
        saved = json.loads((self.out / co.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual((saved["status"], saved["exit_code"]), ("failed", 1))
        self.assertFalse((self.out / "slices").exists())
        for answer in ({"ok": False, "reason": "no body"}, []):
            with self.subTest(answer):
                code, out, _ = self.run_cli("part", self.stl("cube.stl"), "--output", self.out, answer=answer)
                self.assertEqual(code, 1)
                self.assertIn("候選擺向", out)

    def test_cad_missing_or_not_running(self):
        from unittest import mock
        with mock.patch.object(co.shutil, "which", return_value=None):
            with self.assertRaisesRegex(co.CandidateError, "找不到 cad"):
                co.cad_candidates(Path("a.step"), "step", [], self.base)
        done = mock.Mock(returncode=1, stdout="", stderr="Error: the cad server is not running")
        with mock.patch.object(co.shutil, "which", return_value="cad"), \
                mock.patch.object(co.subprocess, "run", return_value=done) as run:
            with self.assertRaisesRegex(co.CandidateError, "cad server start"):
                co.cad_candidates(Path("a.step"), "step", ["--nozzle", "0.4"], self.base)
        argv = run.call_args.args[0]
        self.assertEqual(argv[:4], ["cad", "step", "dfm", "a.step"])
        self.assertEqual(argv[-2:], ["--candidates", "--json"])
        self.assertIn("--nozzle", argv)
        garbage = mock.Mock(returncode=2, stdout="Traceback", stderr="")
        with mock.patch.object(co.shutil, "which", return_value="cad"), \
                mock.patch.object(co.subprocess, "run", return_value=garbage):
            with self.assertRaisesRegex(co.CandidateError, "JSON"):
                co.cad_candidates(Path("a.stl"), "stl", [], self.base)
        sample = mock.Mock(returncode=0, stdout=CLIP.read_text(encoding="utf-8"), stderr="")
        with mock.patch.object(co.shutil, "which", return_value="cad"), \
                mock.patch.object(co.subprocess, "run", return_value=sample):
            self.assertEqual(len(co.candidate_list(co.cad_candidates(Path("a.step"), "step", [], self.base))), 10)

    def test_conversion_failure_exits_1(self):
        step = self.write(self.parts / "body.step", "ISO-10303-21;")

        def fails(src, dst, tolerance):
            raise sr.ConversionError("cad 服務沒有在執行，STEP 無法轉成網格。請先執行 `cad server start` 再切片")

        code, out, _ = self.run_cli("part", step, "--output", self.out, converter=fails)
        self.assertEqual(code, 1)
        self.assertIn("cad server start", out)

    def test_bad_inputs_exit_1(self):
        code, out, _ = self.run_cli("part", self.parts / "missing.stl", "--output", self.out)
        self.assertEqual(code, 1)
        self.assertIn("找不到輸入檔", out)
        code, out, _ = self.run_cli("part", self.write(self.parts / "x.3mf", "x"), "--output", self.out)
        self.assertEqual(code, 1)
        self.assertIn("STEP 或 STL", out)
        code, _, err = self.run_cli("part", self.stl("cube.stl"), "--output", self.out, "--count", "0")
        self.assertEqual(code, 1)
        self.assertIn("--count", err)

    def test_every_slice_failing_exits_1(self):
        self.plan(o1=("error", 900), o2=("error", 900), o3=("error", 900), o4=("wrong", 900))
        code, out, _ = self.run_cli("part", self.stl("cube.stl"), "--output", self.out)
        self.assertEqual(code, 1)
        self.assertIn("所有擺法都沒有切片成功", out)

    def test_no_slicer_exits_3_with_geometric_ranking(self):
        code, out, _ = self.run_cli("part", self.stl("cube.stl"), "--output", self.out, command=None)
        self.assertEqual(code, 3)
        self.assertIn("找不到 Bambu Studio", out)
        self.assertIn("cad 的幾何估算（不是切片結果）", out)
        self.assertIn("估計支撐體積", out)
        self.assertIn("目前  bd.Rot(current_plus_z)", out)
        self.assertEqual(sum("bd.Rot(" in line for line in out.splitlines()), 4)
        saved = json.loads((self.out / co.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual((saved["status"], saved["exit_code"]), ("skipped", 3))
        self.assertEqual(len(saved["orientations"]), 4)
        self.assertIsNone(saved["recommendation"])

    def test_undecided_settings_exit_3(self):
        self.write(self.config / "workshop.local.json", {})
        doc = self.compare(self.stl("cube.stl"))
        self.assertEqual((doc["status"], doc["exit_code"]), ("skipped", 3))
        self.assertIn("無法決定", doc["reason"])

    def test_nothing_left_in_cwd(self):
        work = self.base / "cwd"
        work.mkdir()
        base.box_stl(work / "cube.stl")
        self.plan(o1=("support", 900))
        before = os.getcwd()
        os.chdir(work)
        try:
            code, out, err = self.run_cli("part", "cube.stl", "--output", self.out)
        finally:
            os.chdir(before)
        self.assertEqual(code, 0, err + out)
        self.assertEqual(sorted(p.name for p in work.iterdir()), ["cube.stl"])
        self.assertFalse(any(self.root.glob("**/result.json")))
        self.assertFalse(any(self.root.glob("**/*.stl")))

    def test_relative_output_resolves_against_cwd(self):
        work = self.base / "cwd"
        base.box_stl(work / "cube.stl")
        doc = co.compare("part", "cube.stl", "work/orientations", root=self.root, cwd=work, dirs=self.dirs,
                         command=self.command, candidates=self.given(four_boxes()))
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        self.assertTrue((work / "work" / "orientations" / co.REPORT_NAME).is_file())


@unittest.skipUnless(base.real_studio(), "needs Bambu Studio with the Bambu Lab A1 0.4 nozzle preset")
class BambuStudioIntegrationTest(unittest.TestCase):
    def test_upright_t_is_turned(self):
        real = base.real_studio()
        with tempfile.TemporaryDirectory() as tmp:
            root_base = Path(tmp).resolve()
            root = root_base / "repo"
            config = root / "config"
            config.mkdir(parents=True)
            (config / "workshop.json").write_text(json.dumps({"units": "mm", "print_defaults": base.NULLS}),
                                                  encoding="utf-8")
            (config / "printer-catalog.json").write_bytes((base.ROOT / "config" / "printer-catalog.json").read_bytes())
            (config / "workshop.local.json").write_text(json.dumps(
                {"print_defaults": {"printer": "Bambu Lab A1", "nozzle_mm": 0.4}}), encoding="utf-8")
            model = root / "models" / "part" / "model.json"
            model.parent.mkdir(parents=True)
            model.write_text(json.dumps({"name": "part", "parameters_mm": {}, "print_overrides": {}}),
                             encoding="utf-8")
            # A 10 x 10 x 20 post under a 40 x 10 x 5 slab: upright, the slab's arms overhang.
            base.extrusion_stl(root_base / "t.stl", T_PROFILE, T_CAPS, 10)
            answer = [candidate("current_plus_z", UPRIGHT, 1, height=25, contact=100, bbox=[40, 10, 25]),
                      candidate("lying", LYING, 2, height=10, contact=250, bbox=[40, 25, 10]),
                      candidate("upside_down", UPSIDE_DOWN, 3, height=25, contact=400, bbox=[40, 10, 25])]
            dirs = {"config": None, "install": real["install"], "executable": real["executable"]}
            doc = co.compare("part", "t.stl", "orientations", root=root, cwd=root_base, dirs=dirs, count=3,
                             candidates=lambda path, kind, flags, folder: answer)
            self.assertEqual((doc["status"], doc["exit_code"]), ("done", 0), doc["reason"])
            rows = {r["index"]: r for r in doc["orientations"]}
            for row in rows.values():
                self.assertEqual(row["slice"]["status"], "ok", row["slice"]["reason"])
                self.assertFalse(row["warnings"], row["warnings"])
            self.assertIs(rows[1]["slice"]["needs_support"], True)
            advice = doc["recommendation"]
            self.assertEqual(advice["action"], "switch", advice)
            self.assertIs(rows[advice["index"]]["slice"]["needs_support"], False)
            self.assertIn("可以免除支撐", advice["reasons"])
            self.assertEqual(sorted(p.name for p in root_base.iterdir()), ["orientations", "repo", "t.stl"])
            self.assertIn("在模型腳本以 bd.Rot(lying) 轉向後重新匯出", co.format_text(doc))


class WithdrawnReleaseTest(Workshop):
    RECORD = {"status": "withdrawn", "reason": "裝不上", "date": "2026-12-12"}

    def test_input_file_of_a_withdrawn_release_is_compared_with_a_reminder(self):
        self.model(release_status={"r001": self.RECORD})
        old = base.box_stl(self.model_dir / "releases" / "r001" / "cube.stl")
        code, out, err = self.run_cli("part", old, "--output", self.out)
        self.assertEqual(code, 0, err)
        saved = json.loads((self.out / co.REPORT_NAME).read_text(encoding="utf-8"))
        note = "輸入檔 cube.stl 在作廢版本 r001（2026-12-12 作廢：裝不上）的資料夾內，仍照指定處理。"
        self.assertEqual(saved["warnings"].count(note), 1)
        self.assertEqual(out.count("提醒：" + note), 1)
        # The turned copies it slices are not in the release folder: no reminder per orientation.
        self.assertFalse(any("作廢" in w for row in saved["orientations"] for w in row["warnings"]))

    def test_project_reminders_come_through_once(self):
        self.project(release="r002")
        self.project(release="r001")
        self.model(release_status={"r002": self.RECORD})
        doc = self.compare(self.stl("cube.stl"))
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        note = "略過作廢版本 r002（2026-12-12 作廢：裝不上）的切片專案 1 個，改用 r001 的專案。"
        self.assertEqual(doc["warnings"].count(note), 1)
        doc = self.compare(self.stl("cube.stl"), project="releases/r002/bambu/A1.3mf")
        self.assertEqual(doc["warnings"].count("指定的切片專案屬於作廢版本 r002（2026-12-12 作廢：裝不上），仍照指定使用。"), 1)

    def test_a_release_without_a_folder_is_said_once(self):
        self.model(release_status={"r09": self.RECORD})
        note = "release_status 記了 r09，但 releases/r09/ 不存在。"
        doc = self.compare(self.stl("cube.stl"))
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        self.assertEqual(doc["warnings"].count(note), 1)
        self.project(release="r001")
        doc = self.compare(self.stl("cube.stl"))
        self.assertEqual(doc["warnings"].count(note), 1)

    def test_malformed_status_exits_1(self):
        self.model(release_status={"r1": {"status": "gone"}})
        code, out, err = self.run_cli("part", self.stl("cube.stl"), "--output", self.out)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("release_status.r1.status", err)


if __name__ == "__main__":
    unittest.main()
