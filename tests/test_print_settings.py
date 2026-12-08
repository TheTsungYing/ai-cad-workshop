"""Tests for tools/print_settings.py; every case uses its own temporary repo layout."""

import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import tempfile
import unittest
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

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ps.main(list(argv), root=self.root)
        return code, out.getvalue(), err.getvalue()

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
                                     "printer_file", "printer_projects", "printer_dfm_commands"})
        self.assertEqual(data["model"], "part")
        self.assertEqual(data["unresolved"], ["printer", "layer_height_mm"])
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
        self.assertNotIn("cad model dfm", text)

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

    def test_missing_explicit_project_does_not_fall_back(self):
        model = self.model({})
        self.write(model.parent / "releases/r001/bambu/other.3mf", "x")
        code, _, err = self.run_cli("part", "--printer", "missing.3mf")
        self.assertEqual(code, 1)
        self.assertIn("missing.3mf", err)


if __name__ == "__main__":
    unittest.main()
