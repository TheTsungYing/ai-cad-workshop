"""Tests for tools/export_project.py.

The unit tests need no Bambu Studio: they use the fake slicer and preset tree of test_slice_report.py,
whose --uptodate drops every setting the project does not list, as Bambu Studio does when it opens a
project. The integration class runs only with a real Bambu Studio.
"""

import contextlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
from zipfile import ZipFile

from tests import test_slice_report as fakes
from tools import export_project as ep
from tools import slice_report as sr
from tools import slicer_presets as sp

A1, A1_PROCESS, PLA = fakes.A1, fakes.A1_PROCESS, "Bambu PLA Basic @BBL A1"
MY_PLA, BARE_PLA = "My PLA", "Bare PLA"


class ExportCase(fakes.Workshop):
    def setUp(self):
        super().setUp()
        self.studio = self.base / "studio"
        self.dirs = {"config": self.studio, "install": self.install, "executable": None}
        self.preset("process", A1_PROCESS, layer_height="0.2", enable_support="0", sparse_infill_density="15%",
                    sparse_infill_pattern="grid", wall_loops="2")
        self.preset("filament", PLA, filament_type=["PLA"], filament_density=["1.24"], filament_diameter=["1.75"],
                    compatible_printers=[A1], nozzle_temperature=["220"], fan_max_speed=["80"])

    def user_filament(self, name, **data):
        return self.write(self.studio / "user" / "123" / "filament" / f"{name}.json",
                          {"name": name, "compatible_printers": [A1], **data})

    def choose_filament(self, name):
        self.write(self.config / "workshop.local.json",
                   {"print_defaults": {"printer": "Bambu Lab A1", "nozzle_mm": 0.4},
                    "slicer_presets": {"machine": A1, "process": A1_PROCESS, "filaments": {"PLA": name}}})

    def export(self, *items, output=None, **kwargs):
        kwargs.setdefault("dirs", self.dirs)
        kwargs.setdefault("command", self.command)
        kwargs.setdefault("root", self.root)
        kwargs.setdefault("cwd", self.base)
        return ep.export("part", [(str(f), n) for f, n in items], str(output or self.out), **kwargs)

    def cli(self, *argv, **kwargs):
        kwargs.setdefault("dirs", self.dirs)
        kwargs.setdefault("command", self.command)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ep.main([str(a) for a in argv], root=self.root, **kwargs)
        return code, out.getvalue(), err.getvalue()

    def settings(self, path):
        with ZipFile(path) as archive:
            return json.loads(archive.read("Metadata/project_settings.config"))

    def assertNoProject(self, doc, code, reason):
        self.assertEqual(doc["exit_code"], code, doc["reason"])
        self.assertRegex(doc["reason"], reason)
        self.assertIsNone(doc["project"])
        self.assertEqual(list(self.out.glob("*.3mf")), [])


class SettingsTest(ExportCase):
    def test_overrides_are_listed_and_survive_the_reload(self):
        self.model(slicer_overrides={"layer_height": 0.12, "wall_loops": 4, "fan_max_speed": 50})
        doc = self.export((self.stl("ok_x.stl"), 1))
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        self.assertEqual(Path(doc["project"]), self.out / "part_A1.3mf")
        data = self.settings(doc["project"])
        self.assertEqual(data["inherits_group"], [A1_PROCESS, PLA, A1])
        self.assertEqual(data["different_settings_to_system"], ["layer_height;wall_loops", "fan_max_speed", ""])
        self.assertEqual((data["layer_height"], data["wall_loops"], data["fan_max_speed"]), ("0.12", "4", ["50"]))
        # The plate type is passed but never listed: Bambu Studio keeps it as the project's own.
        self.assertEqual(data["curr_bed_type"], "Textured PEI Plate")
        with ZipFile(doc["project"]) as archive:
            self.assertFalse([n for n in archive.namelist() if "gcode" in n])
        self.assertEqual(json.loads((self.out / ep.REPORT_NAME).read_text(encoding="utf-8"))["listed"]["process"],
                         ["layer_height", "wall_loops"])

    def test_same_settings_as_the_slice_report(self):
        self.legacy(layer_height_mm=0.16)
        self.model(slicer_overrides={"wall_loops": 4})
        part = self.stl("ok_x.stl")
        report = self.report(part, no_project=True)
        doc = self.export((part, 1), output=self.base / "project")
        self.assertEqual(doc["overrides"], report["overrides"])
        self.assertEqual([o["key"] for o in doc["overrides"]], ["wall_loops", "curr_bed_type", "layer_height"])
        self.assertEqual(doc["presets"]["filament"], report["presets"]["filament"])

    def test_saved_filament_lists_what_it_changed(self):
        self.user_filament(MY_PLA, inherits=PLA, nozzle_temperature=["205"], filament_settings_id=[MY_PLA])
        self.choose_filament(MY_PLA)
        self.model(slicer_overrides={"fan_max_speed": 50})
        doc = self.export((self.stl("ok_x.stl"), 1))
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        self.assertEqual(doc["inherits"]["filament"], PLA)
        self.assertEqual(doc["listed"]["filament"], ["nozzle_temperature", "fan_max_speed"])
        checked = self.settings(self.out / "runs" / "uptodate" / "check.gcode.3mf")
        self.assertEqual((checked["nozzle_temperature"], checked["fan_max_speed"]), (["205"], ["50"]))
        self.assertIn("nozzle_temperature", ep.format_text(doc))

    def test_saved_filament_of_a_saved_filament(self):
        self.user_filament(MY_PLA, inherits=PLA, nozzle_temperature=["205"])
        self.user_filament("My PLA 2", inherits=MY_PLA, fan_max_speed=["60"])
        self.choose_filament("My PLA 2")
        doc = self.export((self.stl("ok_x.stl"), 1))
        self.assertEqual((doc["exit_code"], doc["inherits"]["filament"]), (0, PLA), doc["reason"])
        self.assertEqual(doc["listed"]["filament"], ["fan_max_speed", "nozzle_temperature"])

    def test_filament_without_a_system_preset(self):
        self.user_filament(BARE_PLA, inherits="", filament_type=["PLA"], filament_density=["1.3"],
                           filament_diameter=["1.75"], fan_max_speed=["100"], nozzle_temperature=["215"])
        self.choose_filament(BARE_PLA)
        self.model(slicer_overrides={"fan_max_speed": 50})
        doc = self.export((self.stl("ok_x.stl"), 1))
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        self.assertEqual((doc["inherits"]["filament"], doc["listed"]["filament"]), ("", ["fan_max_speed"]))
        self.assertIn("按「確認」", ep.format_text(doc))

    def test_setting_only_another_preset_names(self):
        self.preset("process", "Other", ironing_inset="0.2")
        self.model(slicer_overrides={"ironing_inset": 0.3})
        doc = self.export((self.stl("ok_x.stl"), 1))
        self.assertEqual((doc["exit_code"], doc["listed"]["process"]), (0, ["ironing_inset"]), doc["reason"])
        self.assertFalse(any("ironing_inset" in w for w in doc["warnings"]))

    def test_setting_no_preset_names_is_listed_with_a_reminder(self):
        self.model(slicer_overrides={"interlocking_beam": True, "filament_odd": 1})
        doc = self.export((self.stl("ok_x.stl"), 1))
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        self.assertEqual((doc["listed"]["process"], doc["listed"]["filament"]), (["interlocking_beam"], ["filament_odd"]))
        self.assertTrue(any("interlocking_beam、filament_odd" in w for w in doc["warnings"]))

    def test_saved_project_is_not_used_and_said(self):
        self.project(layer_height="0.28")
        doc = self.export((self.stl("ok_x.stl"), 1))
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        self.assertEqual(self.settings(doc["project"])["layer_height"], "0.2")
        self.assertTrue(any("releases/r001/bambu/A1.3mf" in w for w in doc["warnings"]))


class CheckTest(ExportCase):
    """What the read-back catches: each mode of the fake breaks one thing."""

    def test_blank_fields(self):
        self.model(slicer_overrides={"layer_height": 0.12})
        self.assertNoProject(self.export((self.stl("forget_x.stl"), 1)), 1, "inherits_group.*different_settings")

    def test_override_not_applied(self):
        self.model(slicer_overrides={"layer_height": 0.12})
        self.assertNoProject(self.export((self.stl("unset_x.stl"), 1)), 1, "layer_height 是 0.2，預期 0.12")

    def test_setting_lost_on_reload(self):
        self.model(slicer_overrides={"layer_height": 0.12})
        self.assertNoProject(self.export((self.stl("lose_x.stl"), 1)), 1, "重新載入系統設定後.*layer_height 是 0.2")

    def test_part_left_out(self):
        self.assertNoProject(self.export((self.stl("drop_x.stl"), 3)), 1, "drop_x.stl 有 2 件，預期 3 件")

    def test_part_tipped(self):
        self.assertNoProject(self.export((self.stl("tilt_x.stl"), 1)), 1, "高 15.00 mm，輸入網格高 10.00 mm")

    def test_does_not_fit(self):
        cases = (("split_x.stl", (10, 10, 10), "分成 2 盤"), ("off_x.stl", (10, 10, 10), "沒有排上盤面"),
                 ("out_x.stl", (10, 10, 10), "超出盤面"), ("ok_tall.stl", (10, 10, 251), "超過成型高度 250 mm"),
                 ("empty_x.stl", (10, 10, 10), "-50"))
        for name, size, reason in cases:
            with self.subTest(name):
                self.assertNoProject(self.export((self.stl(name, size), 2)), 4, reason)

    def test_refused_settings_and_crash(self):
        self.model(slicer_overrides={"brim_type": "foo"})
        self.assertNoProject(self.export((self.stl("ok_x.stl"), 1)), 1, "不接受這次的設定")
        self.model()
        doc = self.export((self.stl("crash_x.stl"), 1))
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        self.assertEqual(self.slicer_calls()[:3], ["export", "export", "export"])

    def test_same_value(self):
        self.assertTrue(ep.same_value(["205", "210"], ["205.0", "210"]))
        self.assertFalse(ep.same_value(["205", "210"], ["205", "220"]))
        self.assertTrue(ep.same_value("0.12", "0.12"))
        self.assertTrue(ep.same_value("50", ["50"]))
        self.assertTrue(ep.same_value("50,60", ["50", "60"]))
        self.assertFalse(ep.same_value("50", ["50", "60"]))
        self.assertFalse(ep.same_value(["; start\nM106 S10"], ["; start\nM106 S20"]))
        self.assertFalse(ep.same_value(["0,1"], ["0,2"]))

    def test_saved_gcode_lost_on_reload(self):
        self.preset("filament", PLA, filament_type=["PLA"], filament_density=["1.24"], filament_diameter=["1.75"],
                    compatible_printers=[A1], filament_start_gcode=["; start\nM106 S20"])
        self.user_filament(MY_PLA, inherits=PLA, filament_start_gcode=["; start\nM106 S10"])
        self.choose_filament(MY_PLA)
        self.assertNoProject(self.export((self.stl("lose_x.stl"), 1)), 1, "重新載入系統設定後.*filament_start_gcode")

    def test_unwritable_project_is_reported(self):
        with mock.patch.object(ep.shutil, "copyfile", side_effect=OSError("disk full")):
            doc = self.export((self.write(self.parts / "ok_x.step", "ISO"), 1),
                              converter=lambda step, stl, tolerance: fakes.box_stl(Path(stl)))
        self.assertNoProject(doc, 1, "disk full")
        self.assertTrue((self.out / ep.REPORT_NAME).is_file())


class PartsTest(ExportCase):
    def converter(self, tolerances, shape=fakes.box_stl):
        def convert(step, stl, tolerance):
            tolerances.append(tolerance)
            shape(Path(stl))
        return convert

    def step(self, name):
        return self.write(self.parts / name, "ISO-10303-21;")

    def test_several_files_and_copies(self):
        self.write(self.model_dir / "a" / "part.stl", fakes.box_stl(self.parts / "p.stl").read_text())
        self.write(self.model_dir / "b" / "part.stl", fakes.box_stl(self.parts / "p.stl", (10, 10, 20)).read_text())
        doc = self.export((self.model_dir / "a" / "part.stl", 2), (self.model_dir / "b" / "part.stl", 1),
                          (self.stl("turn_x.stl"), 1))
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        self.assertEqual([o["name"] for o in doc["objects"]], ["part.stl", "part.stl", "part-2.stl", "turn_x.stl"])
        self.assertEqual(doc["plate"]["time_s"], 900)
        text = ep.format_text(doc)
        self.assertIn("繞 Z 軸轉向，不會傾倒；這次轉了 turn_x.stl", text)
        self.assertIn("整盤時間        15 分 0 秒", text)

    def test_step_is_meshed_finely(self):
        for given, expected in ((None, [0.01]), (0.02, [0.02, 0.01])):
            with self.subTest(given):
                seen = []
                doc = self.export((self.step("ok_x.step"), 1), output=self.base / f"o{given}", tolerance=given,
                                  converter=self.converter(seen))
                self.assertEqual((doc["exit_code"], seen), (0, expected), doc["reason"])

    def test_open_mesh_stops_before_the_slicer(self):
        doc = self.export((self.stl("ok_x.stl"), 1), (fakes.holed_stl(self.parts / "ok_hole.stl"), 1))
        self.assertNoProject(doc, 5, "ok_hole.stl 不封閉.*3 條破邊")
        self.assertEqual(self.slicer_calls(), [])

    def test_bad_inputs(self):
        def fails(step, stl, tolerance):
            raise sr.ConversionError("cad 服務沒有在執行")
        self.assertNoProject(self.export((self.step("x.step"), 1), converter=fails), 1, "cad 服務沒有在執行")
        self.assertNoProject(self.export((self.parts / "none.stl", 1)), 1, "找不到輸入檔")
        self.assertNoProject(self.export((self.write(self.parts / "x.3mf", ""), 1)), 1, "只接受 STEP 或 STL")

    def support(self, name, **model):
        """The report's (support_enabled, support_used), its 支撐 row and the whole text for one part."""
        self.model(**model)
        doc = self.export((self.stl(name), 1))
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        plate = json.loads((self.out / ep.REPORT_NAME).read_text(encoding="utf-8"))["plate"]
        text = ep.format_text(doc)
        row = next(line for line in text.splitlines() if line.startswith("  支撐 "))
        return (plate.get("support_enabled", "missing"), plate["support_used"]), row, text

    def test_support_enabled_and_used(self):
        state, row, text = self.support("support_x.stl", slicer_overrides={"enable_support": 1})
        self.assertEqual(state, (True, True))
        self.assertIn("專案已開啟支撐，這一盤有切出支撐", row)
        self.assertNotIn("slice_report.py", text)

    def test_support_enabled_and_not_used(self):
        state, row, text = self.support("ok_x.stl", slicer_overrides={"enable_support": 1})
        self.assertEqual(state, (True, False))
        self.assertIn("專案已開啟支撐，這一盤沒有切出支撐", row)
        self.assertNotIn("slice_report.py", text)

    def test_support_made(self):
        # Bambu Studio writes support_used true for every slice with support turned on.
        for used, grams, seconds, expected in ((True, 1.0, 9, True), (True, 0, 0, False), (False, None, None, False),
                                               (True, None, 9, True), (True, None, 0, None), (None, None, 0, None)):
            with self.subTest((used, grams, seconds)):
                run = {"support_used": used, "support_g": grams, "support_s": seconds}
                self.assertIs(ep.support_made(run), expected)

    def test_support_not_enabled_is_not_a_verdict(self):
        # The part needs support (support_), but nothing of it shows in a slice without support.
        for name, supports, said, unsaid in (
                ("allowed", "allowed", "`enable_support`", "結束碼 4"), ("none", "none", "結束碼 4", "`enable_support`"),
                ("unset", None, "先問使用者", "結束碼 4")):
            with self.subTest(name):
                self.out = self.base / name
                state, row, text = self.support("support_x.stl", print_requirements={"supports": supports})
                self.assertEqual(state, (False, False))
                self.assertIn("專案沒有開啟支撐", row)
                self.assertIn("沒有檢查需不需要", row)
                self.assertIn("slice_report.py", row)
                self.assertIn("「需要支撐」", row)
                self.assertIn(said, text)
                self.assertNotIn(unsaid, text)
                self.assertFalse([line for line in text.splitlines() if line.startswith("提醒：") and "支撐" in line])

    def test_support_setting_not_readable(self):
        state, row, _ = self.support("nokey_x.stl")
        self.assertEqual(state, (None, False))
        self.assertIn("無法判斷專案有沒有開啟支撐", row)
        self.assertIn("slice_report.py", row)

    def test_supports_not_wanted(self):
        self.model(slicer_overrides={"enable_support": True}, print_requirements={"supports": "none"})
        doc = self.export((self.stl("support_x.stl"), 1))
        self.assertEqual((doc["exit_code"], doc["plate"]["support_used"]), (0, True), doc["reason"])
        self.assertTrue(any("不用支撐" in w for w in doc["warnings"]))


class CommandLineTest(ExportCase):
    def test_success_and_never_overwritten(self):
        part = self.stl("ok_x.stl")
        code, out, err = self.cli("part", "--plate", f"{part}=2", "--output", self.out)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines()[-1], "結束碼 0：專案已匯出並通過回讀，畫面待使用者確認")
        project = self.out / "part_A1.3mf"
        project.write_bytes(b"changed by the user")
        report, calls = (self.out / ep.REPORT_NAME).read_bytes(), self.slicer_calls()
        code, out, err = self.cli("part", "--plate", f"{part}=2", "--output", self.out)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("已有專案檔 part_A1.3mf，不覆寫", err)
        self.assertEqual(err.splitlines()[-1], "結束碼 1：沒有匯出專案，或匯出的專案沒有通過檢查")
        self.assertEqual(project.read_bytes(), b"changed by the user")
        self.assertEqual(((self.out / ep.REPORT_NAME).read_bytes(), self.slicer_calls()), (report, calls))

    def test_output_in_a_release_is_refused(self):
        folder = self.model_dir / "releases" / "r001" / "bambu"
        code, _, err = self.cli("part", "--plate", f"{self.stl('ok_x.stl')}=1", "--output", folder)
        self.assertEqual(code, 1)
        self.assertIn("不能放在 releases/", err)
        self.assertFalse(folder.exists())

    def test_no_slicer(self):
        code, out, _ = self.cli("part", "--plate", f"{self.stl('ok_x.stl')}=1", "--output", self.out, command=None)
        self.assertEqual((code, out.splitlines()[-1]), (3, "結束碼 3：沒有匯出專案"))
        self.assertIn("找不到 Bambu Studio", out)

    def test_plate_argument(self):
        self.assertEqual(ep.plate_item("a=b/c.step=12"), ("a=b/c.step", 12))
        for text in ("c.step", "c.step=", "c.step=0", "c.step=-1", "c.step=1.5", "=3"):
            with self.subTest(text), self.assertRaises(ep.SettingsError):
                ep.plate_item(text)
        code, _, err = self.cli("part", "--plate", "c.step", "--output", self.out)
        self.assertEqual(code, 1)
        self.assertIn("<檔案>=<數量>", err)
        self.assertFalse(self.out.exists())

    def test_plate_can_be_repeated_and_json(self):
        a, b = self.stl("ok_a.stl"), self.stl("ok_b.stl")
        code, out, _ = self.cli("part", "--plate", f"{a}=1", "--plate", f"{b}=2", "--output", self.out, "--json")
        self.assertEqual(code, 0)
        self.assertEqual([p["count"] for p in json.loads(out)["parts"]], [1, 2])

    def test_project_name(self):
        self.assertEqual(ep.project_name("clip", "Bambu Lab A1"), "clip_A1.3mf")
        self.assertEqual(ep.project_name("clip", "Bambu Lab X1 Carbon"), "clip_X1-Carbon.3mf")
        self.assertEqual(ep.project_name("clip", None), "clip.3mf")


@unittest.skipUnless(fakes.real_studio(), "needs Bambu Studio with the Bambu Lab A1 0.4 nozzle preset")
class BambuStudioIntegrationTest(unittest.TestCase):
    def setUp(self):
        real = fakes.real_studio()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "repo"
        config = self.root / "config"
        config.mkdir(parents=True)
        (config / "workshop.json").write_text(json.dumps({"units": "mm", "print_defaults": fakes.NULLS}),
                                              encoding="utf-8")
        shutil.copy(fakes.ROOT / "config" / "printer-catalog.json", config)
        (config / "workshop.local.json").write_text(json.dumps(
            {"print_defaults": {"printer": "Bambu Lab A1", "nozzle_mm": 0.4}}), encoding="utf-8")
        self.model = self.root / "models" / "part" / "model.json"
        self.model.parent.mkdir(parents=True)
        self.overrides(layer_height=0.12, sparse_infill_density="100%", sparse_infill_pattern="zig-zag",
                       fan_max_speed=50)
        self.dirs = {"config": None, "install": real["install"], "executable": real["executable"]}
        self.cube = fakes.box_stl(self.base / "cube.stl", (20, 20, 10))

    def overrides(self, **values):
        self.model.write_text(json.dumps({"name": "part", "parameters_mm": {}, "print_overrides": {},
                                          "slicer_overrides": values}), encoding="utf-8")

    def export(self, items, output):
        return ep.export("part", items, output, root=self.root, cwd=self.base, dirs=self.dirs)

    def test_overrides_survive_the_reload(self):
        bar = fakes.box_stl(self.base / "bar.stl", (60, 10, 5))
        doc = self.export([(str(self.cube), 2), (str(bar), 1)], "good")
        self.assertEqual(doc["exit_code"], 0, doc["reason"])
        self.assertEqual(sorted(o["name"] for o in doc["objects"]), ["bar.stl", "cube.stl", "cube.stl"])
        self.assertGreater(doc["plate"]["total_g"], 0)
        data = sr.project_settings(doc["project"])
        self.assertEqual(data["inherits_group"], [A1_PROCESS, doc["presets"]["filament"], A1])
        self.assertEqual((data["layer_height"], data["sparse_infill_density"], data["fan_max_speed"]),
                         ("0.12", "100%", ["50"]))

    def test_without_the_two_fields_the_overrides_are_lost(self):
        # The control: the same presets as slice_report.py writes them. The reload check has to see it.
        def blank(choice, out_dir, keys, dirs=None):
            return {**real(choice, out_dir, keys, dirs), "paths": sp.write_presets(choice, out_dir, dirs)}

        def values_only(data, written, wanted):
            return [p for p in problems(data, written, wanted) if "_group" not in p and "different_settings" not in p]
        real, problems = sp.write_project_presets, ep.setting_problems
        with mock.patch.object(sp, "write_project_presets", blank), mock.patch.object(ep, "setting_problems", values_only):
            doc = self.export([(str(self.cube), 1)], "blank")
        self.assertEqual(doc["exit_code"], 1)
        self.assertIn("重新載入系統設定後，專案的 layer_height 是 0.2，預期 0.12", doc["reason"])

    def test_two_plates_are_reported(self):
        self.overrides()
        doc = self.export([(str(fakes.box_stl(self.base / "sheet.stl", (200, 200, 2))), 2)], "two")
        self.assertEqual((doc["exit_code"], doc["project"]), (4, None))
        self.assertIn("分成 2 盤", doc["reason"])


if __name__ == "__main__":
    unittest.main()
