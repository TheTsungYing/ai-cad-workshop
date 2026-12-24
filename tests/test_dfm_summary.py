"""Tests for tools/dfm_summary.py. The reports are shaped like cad 0.11.30's `cad step dfm --json`."""

import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from tools import dfm_summary as ds


def finding(severity, code, message="said by cad", location=None, value=None, limit=None, items=()):
    return {"severity": severity, "code": code, "message": message, "location": location, "hint": None,
            "items": list(items), "value": value, "limit": limit, "refs": []}


def plane(height, area=18.0, name="part/face 1", angle=0.0, surface="plane"):
    return {"location": name, "angle_deg": angle, "area_mm2": area, "height_mm": height, "surface": surface}


def report(status="ok", findings=(), overhangs=(), reason=None, **measurements):
    return {"ok": status == "ok", "path": "part.step", "status": status, "reason": reason, "summary": "OK part.step",
            "findings": list(findings), "measurements": {"overhangs": {"items": list(overhangs)}, **measurements}}


BED = finding("warning", ds.NO_BED_CONTACT, "nothing flat rests on the plate", "bed")


class DfmSummaryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def save(self, data, name="dfm.json", encoding="utf-8"):
        path = self.folder / name
        path.write_bytes((data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)).encode(encoding))
        return path

    def cli(self, *paths):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ds.main([str(p) for p in paths])
        return code, out.getvalue(), err.getvalue()

    def test_only_the_findings_are_problems(self):
        outcomes = [{"rule": "printing.escape_hole", "severity": "error", "verdict": "pass"}]
        path = self.save(report(findings=[finding("warning", "printing.gap", "gap 0.2 mm", "part/face 3", 0.2, 0.5)],
                                rules={"outcomes": outcomes}))
        before = path.read_bytes()
        code, out, _ = self.cli(path)
        self.assertEqual(code, 0)
        self.assertIn("結果：通過（OK）；錯誤 0 項、警告 1 項、資訊 0 項。", out)
        self.assertIn("| 警告 | `printing.gap` | 1 | gap 0.2 mm | part/face 3 |", out)
        self.assertNotIn("escape_hole", out)
        self.assertIn("未檢查的項目：無。", out)
        self.assertEqual(path.read_bytes(), before)

    def test_findings_are_grouped_and_the_rest_counted(self):
        walls = [finding("error", "printing.wall", f"wall {v} mm", f"part/face {i}", v, 0.8)
                 for i, v in enumerate((0.7, 0.3, 0.5, 0.6))]
        rest = finding("error", "printing.wall", "9 more of the same", ds.THE_REST, items=[{"value": 0.7}] * 9)
        code, out, _ = self.cli(self.save(report("failed", [BED, *walls, rest])))
        self.assertEqual(code, 0)  # the summary was made; what the check found is in it
        self.assertIn("結果：不通過（FAILED）；錯誤 13 項、警告 1 項", out)
        self.assertIn("| 錯誤 | `printing.wall` | 13 | wall 0.3 mm | part/face 0、part/face 1、part/face 2 等 13 處 |", out)
        self.assertLess(out.index("| 錯誤 |"), out.index("| 警告 |"))

    def test_what_was_not_checked_is_said(self):
        code, out, _ = self.cli(self.save(report("not_checked", [
            finding("warning", "rays_unintersected", "3 face(s) not measured")], reason="rays_unintersected")))
        self.assertEqual(code, 0)
        self.assertIn("未完整檢查（NOT CHECKED）", out)
        self.assertIn("- 原因代號 `rays_unintersected`", out)
        self.assertIn("- `rays_unintersected`：3 face(s) not measured", out)
        self.assertNotIn("未檢查的項目：無", out)

    def test_flat_bottom_just_above_the_plate_is_a_suspected_false_alarm(self):
        planes = [plane(0.027, 18.002), plane(0.027, 14.031, "part/face 2"), plane(4.227, 54.915, "part/face 9"),
                  plane(0.05, 7, "part/face 3", angle=3.0), plane(0.05, 7, "part/face 4", surface="bspline")]
        doc = report(findings=[BED], overhangs=planes)
        contact = ds.bed_contact(doc)
        self.assertTrue(contact["suspected_false"])
        self.assertEqual((contact["planes"], contact["area_mm2"], contact["max_height_mm"]), (2, 32.033, 0.027))
        _, out, _ = self.cli(self.save(doc))
        self.assertIn("**疑似誤判**", out)
        self.assertIn("合計 32.03 mm²", out)
        self.assertIn("確認方法", out)
        # Marked, not removed.
        self.assertIn("| 警告 | `no_bed_contact`（疑似誤判） | 1 | nothing flat rests on the plate | bed |", out)

    def test_a_part_that_does_not_stand_flat_is_not_marked(self):
        for planes in ([], [plane(0.11)], [plane(4.2)]):
            with self.subTest(planes=planes):
                _, out, _ = self.cli(self.save(report(findings=[BED], overhangs=planes)))
                self.assertNotIn("疑似誤判", out)
                self.assertIn("不像誤判", out)
        # Planes near the plate without the finding say nothing.
        self.assertIsNone(ds.bed_contact(report(overhangs=[plane(0.02)])))
        # Without the measurement there is no telling.
        doc = report(findings=[BED])
        del doc["measurements"]
        _, out, _ = self.cli(self.save(doc))
        self.assertIn("無法判斷是不是誤判", out)

    def test_missing_fields_and_other_files_end_with_1(self):
        good = self.save(report(), "good.json")
        no_status, no_findings, no_code = report(), report(), report(findings=[{"severity": "error", "message": "x"}])
        del no_status["status"], no_findings["findings"]
        cases = {"status.json": (no_status, "缺欄位 status"), "findings.json": (no_findings, "缺欄位 findings"),
                 "code.json": (no_code, "findings[0] 缺欄位 code"), "list.json": ([], "最外層不是物件"),
                 "text.json": ("OK part.step: printing fdm", "--json"),
                 "state.json": (report("fine"), "不認得的 status")}
        for name, (data, said) in cases.items():
            with self.subTest(name):
                code, out, err = self.cli(good, self.save(data, name))
                self.assertEqual((code, out), (1, ""))
                self.assertIn(name, err)
                self.assertIn(said, err)
        self.assertEqual(self.cli(self.folder / "none.json")[0], 1)

    def test_a_check_cad_did_not_finish_gives_its_reason(self):
        path = self.save({"ok": False, "error": "the engine stopped", "reason": "stopped", "status": "not_checked"})
        code, out, err = self.cli(path)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("cad 沒有完成檢查：the engine stopped（stopped）", err)

    def test_a_status_of_another_type_is_an_input_error(self):
        code, _, err = self.cli(self.save(report(["ok"])))
        self.assertEqual(code, 1)
        self.assertIn("不認得的 status", err)

    def test_a_turned_flat_bottom_is_still_flat(self):
        self.assertTrue(ds.bed_contact(report(findings=[BED], overhangs=[plane(0.027, angle=8.54e-07)]))["suspected_false"])
        self.assertFalse(ds.bed_contact(report(findings=[BED], overhangs=[plane(0.027, angle=0.01)]))["suspected_false"])

    def test_several_parts_and_files_powershell_wrote(self):
        body = self.save(report(), "body.json", "utf-16")
        lid = self.save(report("failed", [finding("error", "a|b", "x | y")]), "lid.json", "utf-8-sig")
        code, out, err = self.cli(body, lid)
        self.assertEqual(code, 0, err)
        self.assertLess(out.index("### body.json"), out.index("### lid.json"))
        self.assertIn("| `a\\|b` | 1 | x \\| y |", out)


@unittest.skipUnless(shutil.which("cad"), "needs cad")
class RealCadTest(unittest.TestCase):
    """The fields the summary reads are still where cad writes them."""

    def test_the_example_part(self):
        step = Path(__file__).resolve().parents[1] / "examples/desk-cable-clip/releases/r001/desk-cable-clip_r001.step"
        ran = subprocess.run([shutil.which("cad"), "step", "dfm", str(step), "--process", "printing", "--technology",
                              "fdm", "--json"], capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dfm.json"
            path.write_bytes(ran.stdout)
            doc = ds.read(path)
        self.assertIsNotNone(ds.planes_at_plate(doc))
        self.assertIsNone(ds.bed_contact(doc))
        self.assertIn("結果：通過", ds.summary(step, doc))


if __name__ == "__main__":
    unittest.main()
