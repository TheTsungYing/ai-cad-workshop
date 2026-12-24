"""Tests for tools/print_settings.py; every case uses its own temporary repo layout."""

import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import tempfile
import unittest
from unittest import mock
from zipfile import ZipFile
from tools import print_settings as ps


NULLS = {"printer": None, "nozzle_mm": None, "filament": None,
         "build_volume_mm": None, "layer_height_mm": None}


class PrintSettingsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config = self.root / "config"
        self.config.mkdir()
        self.write(self.config / "workshop.json", {"units": "mm", "print_defaults": dict(NULLS)})

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".3mf":
            with ZipFile(path, "w") as project:
                project.writestr("Metadata/project_settings.config", json.dumps({"printer_model": "A1",
                                 "nozzle_diameter": ["0.4"], "printable_height": "256",
                                 "printable_area": ["0x0", "256x0", "256x256", "0x256"]}))
            return path
        text = data if isinstance(data, str) else json.dumps(data)
        path.write_text(text, encoding="utf-8")
        return path

    def local(self, **values):
        self.write(self.config / "workshop.local.json", {"print_defaults": values})

    def model(self, overrides, parent="models", model_id="part"):
        return self.write(self.root / parent / model_id / "model.json",
                          {"name": "x", "parameters_mm": {}, "print_overrides": overrides})

    def resolve(self, model_json=None):
        return ps.resolve(self.config, model_json, self.root)

    def run_cli(self, *argv, dirs=None):
        # No Bambu Studio unless the test builds one: never read this machine's.
        dirs = dirs or {"config": None, "install": None, "executable": None}
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ps.main(list(argv), root=self.root, dirs=dirs)
        return code, out.getvalue(), err.getvalue()

    def studio(self, layer="0.2"):
        """A fake Bambu Studio settings folder and a workshop record naming its process preset."""
        studio = self.root / "studio"
        self.write(studio / "system/BBL/process/Base.json", {"name": "Base", "layer_height": layer})
        self.write(studio / "system/BBL/process/0.20mm Standard @BBL A1.json",
                   {"name": "0.20mm Standard @BBL A1", "inherits": "Base"})
        self.write(self.config / "workshop.local.json", {"print_defaults": {}, "slicer_presets": {
            "machine": "Bambu Lab A1 0.4 nozzle", "process": "0.20mm Standard @BBL A1", "filaments": {}}})
        return {"config": studio, "install": None, "executable": None}

    def test_all_null_public_config(self):
        result = self.resolve()
        self.assertEqual(result["unresolved"], list(NULLS))
        self.assertEqual(len(result["dfm_commands"]), 1)
        self.assertEqual(result["dfm_commands"][0]["argv"], ps.DFM_BASE)
        self.assertIn("to be confirmed", ps.format_text(result))

    def test_local_overrides_shared(self):
        self.write(self.config / "workshop.json",
                   {"print_defaults": dict(NULLS, nozzle_mm=0.6, printer="Generic")})
        self.local(nozzle_mm=0.4)
        result = self.resolve()
        self.assertEqual(result["effective"]["nozzle_mm"], 0.4)
        self.assertEqual(result["sources"]["nozzle_mm"], "config/workshop.local.json")
        self.assertEqual(result["effective"]["printer"], "Generic")
        self.assertEqual(result["sources"]["printer"], "config/workshop.json")

    def test_model_override_beats_local(self):
        self.local(nozzle_mm=0.4, build_volume_mm=[256, 256, 256])
        result = self.resolve(self.model({"nozzle_mm": 0.6}))
        self.assertEqual(result["effective"]["nozzle_mm"], 0.6)
        self.assertEqual(result["sources"]["nozzle_mm"], "models/part/model.json")
        self.assertEqual(result["sources"]["build_volume_mm"], "config/workshop.local.json")
        argv = result["dfm_commands"][0]["argv"]
        self.assertEqual(argv[argv.index("--nozzle") + 1], "0.6")
        self.assertEqual(argv[argv.index("--build-volume") + 1], "256x256x256")

    def test_null_in_higher_layer_falls_through(self):
        self.write(self.config / "workshop.json", {"print_defaults": dict(NULLS, layer_height_mm=0.2)})
        self.local(layer_height_mm=None, nozzle_mm=0.4)
        result = self.resolve(self.model({"nozzle_mm": None}))
        self.assertEqual(result["effective"]["layer_height_mm"], 0.2)
        self.assertEqual(result["sources"]["layer_height_mm"], "config/workshop.json")
        self.assertEqual(result["effective"]["nozzle_mm"], 0.4)
        self.assertEqual(result["sources"]["nozzle_mm"], "config/workshop.local.json")

    def test_several_materials_give_several_commands(self):
        self.local(filament=["PLA", "PETG", "TPU 95A"], layer_height_mm=0.2)
        result = self.resolve()
        self.assertEqual([c["material"] for c in result["dfm_commands"]], ["pla", "petg", "tpu"])
        for command in result["dfm_commands"]:
            self.assertEqual(command["argv"][-4:-2], ["--layer-height", "0.2"])
            self.assertEqual(command["argv"][-2], "--material")
            self.assertNotIn("--nozzle", command["argv"])

    def test_unmapped_material_runs_without_flag(self):
        self.local(filament=["ASA", "PLA"])
        result = self.resolve()
        asa, pla = result["dfm_commands"]
        self.assertIsNone(asa["material"])
        self.assertNotIn("--material", asa["argv"])
        self.assertEqual(pla["argv"][-2:], ["--material", "pla"])
        self.assertEqual(result["unmapped_filaments"], ["ASA"])
        self.assertIn("'ASA' has no matching cad material", ps.format_text(result))

    def test_single_filament_string_is_a_list(self):
        self.local(filament="PETG")
        self.assertEqual(self.resolve()["effective"]["filament"], ["PETG"])

    def test_unknown_keys_are_carried_through(self):
        self.local(bed_type="textured PEI")
        result = self.resolve()
        self.assertEqual(result["effective"]["bed_type"], "textured PEI")
        self.assertIn("bed_type", ps.format_text(result))

    def test_malformed_json_names_file(self):
        self.write(self.config / "workshop.local.json", "{not json")
        code, out, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("config/workshop.local.json", err)
        self.assertIn("not valid JSON", err)

    def test_bad_build_volume(self):
        for bad in ([256, 256], [256, 0, 256], ["256", 256, 256], [256, 256, True]):
            with self.subTest(bad=bad):
                self.local(build_volume_mm=bad)
                with self.assertRaisesRegex(ps.SettingsError, "build_volume_mm"):
                    self.resolve()

    def test_bad_nozzle_in_model_names_model(self):
        model = self.model({"nozzle_mm": "0.4"})
        with self.assertRaisesRegex(ps.SettingsError, "models/part/model.json"):
            self.resolve(model)

    def test_missing_shared_config(self):
        (self.config / "workshop.json").unlink()
        with self.assertRaisesRegex(ps.SettingsError, "missing config/workshop.json"):
            self.resolve()

    def test_json_shape(self):
        self.local(nozzle_mm=0.4, filament=["PLA"], build_volume_mm=[256, 256, 256])
        self.model({})
        code, out, _ = self.run_cli("part", "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(set(data), {"model", "model_json", "effective", "sources", "unresolved",
                                     "id_placeholder", "dfm_commands", "unmapped_filaments",
                                     "printer_file", "printer_projects", "printer_dfm_commands",
                                     "check_layer_height"})
        self.assertEqual(data["model"], "part")
        self.assertEqual(data["unresolved"], ["printer", "layer_height_mm"])
        self.assertIsNone(data["check_layer_height"]["mm"])
        self.assertIn("Bambu Studio", data["check_layer_height"]["note"])
        argv = data["dfm_commands"][0]["argv"]
        self.assertTrue(all(isinstance(arg, str) for arg in argv))
        self.assertEqual(argv[:4], ["cad", "model", "dfm", "<id>"])
        self.assertIsNone(data["printer_file"])

    def test_model_lookup_models_then_examples(self):
        self.model({"nozzle_mm": 0.6}, parent="examples", model_id="clip")
        self.assertEqual(ps.find_model("clip", self.root), self.root / "examples/clip/model.json")
        self.model({"nozzle_mm": 0.8}, parent="models", model_id="clip")
        self.assertEqual(ps.find_model("clip", self.root), self.root / "models/clip/model.json")
        code, out, _ = self.run_cli("clip")
        self.assertEqual(code, 0)
        self.assertIn("--nozzle 0.8", out)

    def test_model_lookup_by_path(self):
        model = self.model({}, model_id="byp")
        self.assertEqual(ps.find_model(str(model.parent), self.root), model)
        self.assertEqual(ps.find_model(str(model), self.root), model)

    def test_unknown_model(self):
        code, _, err = self.run_cli("no-such-model")
        self.assertEqual(code, 1)
        self.assertIn("unknown model 'no-such-model'", err)

    def test_printer_file_from_newest_release(self):
        self.local(nozzle_mm=0.4, build_volume_mm=[256, 256, 256], layer_height_mm=0.2)
        model = self.model({})
        self.write(model.parent / "releases/r002/bambu/a1_new.3mf", "x")
        self.write(model.parent / "releases/r001/bambu/a1_r001.3mf", "x")
        (model.parent / "releases/r010").mkdir()  # newest release, no project saved
        result = self.resolve(model)
        self.assertEqual(result["printer_file"], "releases/r002/bambu/a1_new.3mf")
        argv = result["printer_dfm_commands"][0]["argv"]
        self.assertIn("--printer", argv)
        self.assertNotIn("--nozzle", argv)
        self.assertNotIn("--build-volume", argv)
        self.assertIn("--layer-height", argv)
        self.assertIn("--printer", ps.format_text(result))

    def test_multiple_projects_list_choices_without_guessing(self):
        model = self.model({})
        projects = ["releases/r002/bambu/A1 final.3mf", "releases/r002/bambu/A1 fit.3mf"]
        for path in reversed(projects):
            self.write(model.parent / path, "x")
        self.write(model.parent / "releases/r001/bambu/previous.3mf", "x")
        code, output, _ = self.run_cli("part", "--json")
        self.assertEqual(code, 0)
        result = json.loads(output)
        self.assertEqual(result["printer_projects"], projects)
        self.assertIsNone(result["printer_file"])
        self.assertEqual(result["printer_dfm_commands"], [])
        text = ps.format_text(result)
        for project in projects:
            self.assertIn("--printer " + ps.shell_argument(project), text)
        self.assertIn("  --no-project", text.splitlines())
        self.assertNotIn("cad model dfm", text)
        # The option it names gives the commands.
        code, output, _ = self.run_cli("part", "--no-project")
        self.assertEqual(code, 0)
        self.assertIn("cad model dfm", output)

    def test_projects_of_candidates_and_uploads_are_never_found(self):
        # prints/ holds candidates (rNNN-rcN) and publish/ uploads: neither is a delivered release.
        model = self.model({})
        elsewhere = ("prints/2026-12-23-fit/part_r002-rc1.3mf", "prints/bambu/part.3mf", "publish/part.3mf",
                     "publish/bambu/part.3mf", "releases/r002-rc1/bambu/part_r002-rc1.3mf")
        for path in elsewhere:
            self.write(model.parent / path, "x")
        self.assertEqual(ps.saved_projects(model.parent), ([], []))
        delivered = "releases/r001/bambu/part.3mf"
        self.write(model.parent / delivered, "x")
        self.assertEqual(ps.saved_projects(model.parent), ([delivered], []))
        self.assertEqual(ps.saved_projects(model.parent, selected=elsewhere[0]), ([elsewhere[0]], []))

    def test_explicit_project_and_quoted_command(self):
        model = self.model({})
        project = "releases/r001/bambu/user's fit test.3mf"
        file = self.write(model.parent / project, "x")
        self.write(model.parent / "releases/r002/bambu/final.3mf", "x")
        for arg in (project, str(file)):
            with self.subTest(arg=arg):
                code, out, _ = self.run_cli("part", "--printer", arg, "--json")
                self.assertEqual(code, 0)
                result = json.loads(out)
                self.assertEqual(result["printer_file"], project)
                argv = result["printer_dfm_commands"][0]["argv"]
                self.assertEqual(argv[argv.index("--printer") + 1], project)
                command = next(line.strip() for line in ps.format_text(result).splitlines()
                               if line.startswith("  cad model dfm"))
                if os.name == "nt":
                    self.assertIn("--printer 'releases/r001/bambu/user''s fit test.3mf'", command)
                else:
                    self.assertEqual(shlex.split(command), argv)

    def test_without_check_layer_resolve_reports_the_setting(self):
        self.assertEqual(self.resolve()["check_layer_height"],
                         {"mm": None, "origin": None, "source": None, "note": None})
        self.local(layer_height_mm=0.2)
        self.assertEqual(self.resolve()["check_layer_height"],
                         {"mm": 0.2, "origin": "setting", "source": "config/workshop.local.json", "note": None})

    def test_check_layer_sets_the_flag_but_not_the_setting(self):
        check = {"mm": 0.16, "origin": "project", "source": "專案檔 x.3mf", "note": None, "warnings": ["w"]}
        result = ps.resolve(self.config, None, self.root, check_layer=check)
        self.assertIsNone(result["effective"]["layer_height_mm"])
        self.assertIsNone(result["sources"]["layer_height_mm"])
        self.assertIn("layer_height_mm", result["unresolved"])
        self.assertEqual(result["dfm_commands"][0]["argv"][-2:], ["--layer-height", "0.16"])
        self.assertEqual(result["check_layer_height"], check)
        self.assertEqual(result["warnings"], ["w"])
        unknown = ps.resolve(self.config, None, self.root, check_layer={**check, "mm": None, "warnings": []})
        self.assertNotIn("--layer-height", unknown["dfm_commands"][0]["argv"])
        self.assertNotIn("warnings", unknown)

    def test_preset_layer_height_reaches_dfm_command(self):
        self.model({})
        dirs = self.studio()
        before = (self.config / "workshop.local.json").read_bytes()
        code, out, _ = self.run_cli("part", "--json", dirs=dirs)
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertIsNone(data["effective"]["layer_height_mm"])
        self.assertIn("layer_height_mm", data["unresolved"])
        self.assertEqual(data["check_layer_height"]["origin"], "preset")
        argv = data["dfm_commands"][0]["argv"]
        self.assertEqual(argv[argv.index("--layer-height") + 1], "0.2")
        code, out, _ = self.run_cli("part", dirs=dirs)
        self.assertIn("--layer-height 0.2", out)
        self.assertIn("[列印設定檔 0.20mm Standard @BBL A1（工作室紀錄）]", out)
        row = next(line for line in out.splitlines() if line.startswith("  layer_height_mm"))
        self.assertIn(" 0.2 ", row)
        self.assertFalse(any("--layer-height" in line for line in out.splitlines() if line.startswith("Left off")))
        self.assertEqual((self.config / "workshop.local.json").read_bytes(), before)

    def test_unknown_layer_height_says_why(self):
        self.model({})
        code, out, _ = self.run_cli("part")
        self.assertEqual(code, 0)
        line = next(line for line in out.splitlines() if line.startswith("Left off"))
        self.assertIn("--layer-height（找不到 Bambu Studio 的設定資料夾", line)
        self.assertIn("layer_height_mm  to be confirmed", out)

    def test_incomplete_check_line_names_the_flags_left_off(self):
        self.model({})
        _, out, _ = self.run_cli("part")
        lines = out.splitlines()
        note = next(line for line in lines if line.startswith("Incomplete check:"))
        self.assertIn("without --material and --layer-height", note)
        self.assertIn("release.md", note)
        # Directly under the commands and the "Left off" line.
        command = max(i for i, line in enumerate(lines) if line.startswith("  cad model dfm"))
        self.assertEqual(lines[command + 1][:8], "Left off")
        self.assertEqual(lines[command + 2], note)

        # Layer height from the preset: only the material is left.
        _, out, _ = self.run_cli("part", dirs=self.studio())
        note = next(line for line in out.splitlines() if line.startswith("Incomplete check:"))
        self.assertIn("without --material,", note)
        self.assertNotIn("--layer-height", note)

    def test_incomplete_check_line_for_an_unmapped_filament_and_none_when_complete(self):
        self.local(nozzle_mm=0.4, filament=["ASA"], build_volume_mm=[256, 256, 256], layer_height_mm=0.2)
        self.model({})
        _, out, _ = self.run_cli("part")
        self.assertIn("Incomplete check: without --material,", out)
        self.assertNotIn("Ask the user", out)
        self.local(nozzle_mm=0.4, filament=["PLA"], build_volume_mm=[256, 256, 256], layer_height_mm=0.2)
        code, out, _ = self.run_cli("part")
        self.assertEqual(code, 0)
        self.assertNotIn("Incomplete check", out)

    def test_incomplete_check_line_waits_for_the_project_choice(self):
        model = self.model({})
        for name in ("a.3mf", "b.3mf"):
            self.write(model.parent / "releases/r001/bambu" / name, "x")
        _, out, _ = self.run_cli("part")
        self.assertNotIn("cad model dfm", out)
        self.assertNotIn("Incomplete check", out)

    def test_snapshot_and_compare_check_layer_height(self):
        model = self.model({})
        (model.parent / "work").mkdir()
        dirs = self.studio()
        target = model.parent / "work" / "settings.json"
        code, _, err = self.run_cli("part", "--snapshot", str(target), dirs=dirs)
        self.assertEqual(code, 0, err)
        saved = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(saved["check_layer_height"]["mm"], 0.2)
        self.assertNotIn("snapshot_file", saved)
        code, out, _ = self.run_cli("part", "--json", "--compare", str(target), dirs=dirs)
        self.assertEqual(json.loads(out)["reprint_changes"], [])
        older = model.parent / "work" / "older.json"
        self.write(older, {k: v for k, v in saved.items() if k != "check_layer_height"})
        dirs = self.studio(layer="0.28")
        code, out, _ = self.run_cli("part", "--json", "--compare", str(older), dirs=dirs)
        self.assertEqual(json.loads(out)["reprint_changes"], [])
        code, out, _ = self.run_cli("part", "--json", "--compare", str(target), dirs=dirs)
        self.assertEqual(json.loads(out)["reprint_changes"],
                         [{"field": "check_layer_height", "then": 0.2, "now": 0.28, "recheck": "重新核對層高與細節"}])

    def test_snapshot_is_refused_before_anything_is_looked_up(self):
        model = self.model({})
        target = model.parent / "work" / "settings.json"
        code, _, err = self.run_cli("part", "--snapshot", str(target))
        self.assertEqual(code, 1)
        self.assertIn("不存在", err)
        target.parent.mkdir()
        code, out, err = self.run_cli("part", "--snapshot", str(target))
        self.assertEqual(code, 0, err)
        self.assertIn(f"設備紀錄已存到 {target}", out)
        before = target.read_bytes()
        with mock.patch.object(ps, "resolve", side_effect=AssertionError("looked up")):
            code, _, err = self.run_cli("part", "--snapshot", str(target))
        self.assertEqual((code, target.read_bytes()), (1, before))
        self.assertIn("檔案仍是上次的內容", err)

    def test_step_gives_the_command_for_the_delivered_file(self):
        model = self.model({"filament": ["PLA", "PETG"], "nozzle_mm": 0.4})
        step = model.parent / "work" / "r001 build" / "part_r001.step"
        self.write(step, "ISO-10303-21;")
        _, plain, _ = self.run_cli("part", "--json")
        plain = json.loads(plain)
        for given in (str(step), "work/r001 build/part_r001.step"):  # from any folder, or from the model folder
            with self.subTest(given):
                code, out, err = self.run_cli("part", "--json", "--step", given)
                self.assertEqual(code, 0, err)
                result = json.loads(out)
                self.assertEqual(result["step_file"], "work/r001 build/part_r001.step")
                for command, old in zip(result["dfm_commands"], plain["dfm_commands"]):
                    self.assertEqual(command["argv"][:4], ["cad", "step", "dfm", "work/r001 build/part_r001.step"])
                    self.assertEqual(command["argv"][4:], old["argv"][4:])
        self.assertNotIn("step_file", plain)
        _, out, _ = self.run_cli("part", "--step", str(step))
        self.assertIn("cad step dfm 'work/r001 build/part_r001.step' --process printing", out)
        self.assertNotIn("cad model dfm", out)
        outside = self.root / "elsewhere.stp"
        self.write(outside, "x")
        _, out, _ = self.run_cli("part", "--json", "--step", str(outside))
        self.assertEqual(json.loads(out)["step_file"], outside.resolve().as_posix())

    def test_step_with_a_project_and_with_a_file_that_does_not_fit(self):
        model = self.model({"filament": "PLA"})
        self.write(model.parent / "releases/r001/bambu/a.3mf", "x")
        self.write(model.parent / "work" / "a.step", "x")
        self.write(model.parent / "work" / "a.stl", "x")
        project = {"printer": None, "nozzles_mm": [], "filament_types": ["PLA"], "build_volume_mm": None,
                   "catalog_volume_mm": None, "layer_height_mm": None}
        with mock.patch.object(ps.print_checks, "inspect_project", return_value=project):
            _, out, _ = self.run_cli("part", "--json", "--step", "work/a.step")
        argv = json.loads(out)["printer_dfm_commands"][0]["argv"]
        self.assertEqual(argv[:4], ["cad", "step", "dfm", "work/a.step"])
        self.assertIn("--printer", argv)
        for name, said in (("work/none.step", "not found"), ("work/a.stl", ".step or .stp")):
            code, out, err = self.run_cli("part", "--step", name)
            self.assertEqual((code, out), (1, ""))
            self.assertIn(said, err)

    def test_missing_explicit_project_does_not_fall_back(self):
        model = self.model({})
        self.write(model.parent / "releases/r001/bambu/other.3mf", "x")
        code, _, err = self.run_cli("part", "--printer", "missing.3mf")
        self.assertEqual(code, 1)
        self.assertIn("missing.3mf", err)

    # -- withdrawn releases (model.json release_status) --------------------

    def withdrawn_model(self, *names, **extra):
        record = {"status": "withdrawn", "reason": "裝不上", "date": "2026-12-12"}
        return self.write(self.root / "models" / "part" / "model.json",
                          {"name": "x", "parameters_mm": {}, "print_overrides": {},
                           "release_status": {name: dict(record, **extra) for name in names}})

    def test_withdrawn_newest_release_is_passed_over_with_a_reminder(self):
        model = self.withdrawn_model("r003", superseded_by="r004")
        self.write(model.parent / "releases/r003/bambu/a.3mf", "x")
        self.write(model.parent / "releases/r003/bambu/b.3mf", "x")
        self.write(model.parent / "releases/r002/bambu/good.3mf", "x")
        self.write(model.parent / "releases/r001/bambu/old.3mf", "x")
        (model.parent / "releases/r004").mkdir()
        note = "略過作廢版本 r003（2026-12-12 作廢：裝不上；取代版本 r004）的切片專案 2 個，改用 r002 的專案。"
        self.assertEqual(ps.saved_projects(model.parent), (["releases/r002/bambu/good.3mf"], [note]))
        self.assertEqual(ps.printer_projects(model.parent), ["releases/r002/bambu/good.3mf"])
        result = self.resolve(model)
        self.assertEqual(result["printer_file"], "releases/r002/bambu/good.3mf")
        self.assertEqual(result["warnings"].count(note), 1)
        code, out, _ = self.run_cli("part")
        self.assertEqual(code, 0)
        self.assertIn("提醒：" + note, out)
        self.assertEqual(out.count(note), 1)
        self.assertIn("--printer releases/r002/bambu/good.3mf", out)
        code, out, _ = self.run_cli("part", "--json")
        self.assertEqual(json.loads(out)["warnings"].count(note), 1)
        # --no-project looks at no project: nothing was passed over.
        code, out, _ = self.run_cli("part", "--no-project")
        self.assertNotIn("作廢", out)

    def test_withdrawn_release_older_than_the_chosen_one_is_not_mentioned(self):
        model = self.withdrawn_model("r001")
        self.write(model.parent / "releases/r002/bambu/good.3mf", "x")
        self.write(model.parent / "releases/r001/bambu/old.3mf", "x")
        self.assertEqual(ps.saved_projects(model.parent), (["releases/r002/bambu/good.3mf"], []))
        self.assertFalse(any("作廢" in w for w in self.resolve(model).get("warnings", [])))

    def test_every_release_with_projects_withdrawn_leaves_none(self):
        model = self.withdrawn_model("r001", "r002")
        self.write(model.parent / "releases/r002/bambu/b.3mf", "x")
        self.write(model.parent / "releases/r001/bambu/a.3mf", "x")
        files, notes = ps.saved_projects(model.parent)
        self.assertEqual(files, [])
        self.assertEqual(notes, ["略過作廢版本 r002（2026-12-12 作廢：裝不上）的切片專案 1 個，沒有其他版本存有專案。",
                                 "略過作廢版本 r001（2026-12-12 作廢：裝不上）的切片專案 1 個，沒有其他版本存有專案。"])
        result = self.resolve(model)
        self.assertIsNone(result["printer_file"])
        self.assertEqual(result["printer_dfm_commands"], [])
        self.assertEqual([w for w in result["warnings"] if "作廢" in w], notes)

    def test_named_project_of_a_withdrawn_release_is_used_with_a_reminder(self):
        model = self.withdrawn_model("r001")
        project = "releases/r001/bambu/old.3mf"
        file = self.write(model.parent / project, "x")
        self.write(model.parent / "releases/r002/bambu/good.3mf", "x")
        note = "指定的切片專案屬於作廢版本 r001（2026-12-12 作廢：裝不上），仍照指定使用。"
        for arg in (project, str(file)):
            with self.subTest(arg=arg):
                code, out, _ = self.run_cli("part", "--printer", arg, "--json")
                self.assertEqual(code, 0)
                result = json.loads(out)
                self.assertEqual(result["printer_file"], project)
                self.assertEqual(result["warnings"].count(note), 1)
        # A project of a release that is not withdrawn says nothing.
        code, out, _ = self.run_cli("part", "--printer", "releases/r002/bambu/good.3mf", "--json")
        self.assertNotIn("作廢", out)

    def test_measurements_and_snapshot_of_a_withdrawn_release_are_reminded(self):
        self.local(printer="A1", build_volume_mm=[256, 256, 256])
        model = self.withdrawn_model("r001", superseded_by="r002")
        (model.parent / "work").mkdir()
        old = model.parent / "releases" / "r001"
        measured = self.write(old / "part_r001.measure.json", {
            "file": "part_r001.step", "valid": True, "solid_count": 1,
            "bounds": {"size": [10, 20, 30]}, "solids": [{"index": 1, "bounds": {"size": [10, 20, 30]}}]})
        record = "r001（2026-12-12 作廢：裝不上；取代版本 r002）"
        target = model.parent / "work" / "settings.json"
        code, out, err = self.run_cli("part", "--measurements", str(measured), "--snapshot", str(target))
        self.assertEqual(code, 0, err)
        note = f"輸入檔 part_r001.measure.json 在作廢版本 {record}的資料夾內，仍照指定處理。"
        self.assertIn("提醒：" + note, out)
        saved = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(saved["warnings"], [note])
        # Reprinting a withdrawn release: its settings snapshot is compared, with the reminder.
        snapshot = old / "print-settings.json"
        target.replace(snapshot)
        code, out, err = self.run_cli("part", "--compare", str(snapshot), "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["warnings"],
                         [f"輸入檔 print-settings.json 在作廢版本 {record}的資料夾內，仍照指定處理。"])
        # The same files outside releases/ say nothing.
        elsewhere = self.write(model.parent / "work" / "m.json", json.loads(measured.read_text(encoding="utf-8")))
        code, out, _ = self.run_cli("part", "--measurements", str(elsewhere), "--json")
        self.assertNotIn("warnings", json.loads(out))

    def test_recorded_release_without_a_folder_is_reminded_and_bad_records_fail(self):
        model = self.withdrawn_model("r01")
        self.write(model.parent / "releases/r001/bambu/a.3mf", "x")
        note = "release_status 記了 r01，但 releases/r01/ 不存在。"
        for argv in (("part", "--json"), ("part", "--no-project", "--json")):
            code, out, _ = self.run_cli(*argv)
            self.assertEqual(json.loads(out)["warnings"].count(note), 1, argv)
        self.write(model, {"name": "x", "print_overrides": {}, "release_status": {"r001": {"status": "gone"}}})
        code, out, err = self.run_cli("part")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("models/part/model.json: release_status.r001.status", err)


if __name__ == "__main__":
    unittest.main()
