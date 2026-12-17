"""Exercise a copied workshop so the CLI workflow never writes to the user's equipment or models."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from tools import printers

ROOT = Path(__file__).resolve().parents[1]


class PrinterWorkflowTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for folder in ("tools", "templates"):
            shutil.copytree(ROOT / folder, self.root / folder, ignore=shutil.ignore_patterns("__pycache__"))
        config = self.root / "config"
        config.mkdir()
        for name in ("workshop.json", "printer-catalog.json"):
            shutil.copy(ROOT / "config" / name, config)
        self.local = config / "workshop.local.json"

    def cli(self, tool, *args, success=True):
        cmd = [sys.executable, str(self.root / "tools" / (tool + ".py")), *map(str, args)]
        # Keep this machine's Bambu Studio out: its settings folder is pointed at an empty one, and
        # the install is declared absent, since Windows resets ProgramFiles for each new process.
        away = str(self.root / "no-bambu-studio")
        env = dict(os.environ, PYTHONIOENCODING="utf-8", APPDATA=away, HOME=away,
                   WORKSHOP_BAMBU_STUDIO="none")
        process = subprocess.run(cmd, cwd=self.root, capture_output=True, text=True, encoding="utf-8",
                                 env=env, timeout=30)
        if success:
            self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
            return process.stdout
        self.assertNotEqual(process.returncode, 0)
        self.assertNotIn("Traceback", process.stderr)
        return process.stderr

    def add(self, model, name, *args):
        self.cli("printers", "add", model, "--name", name, *args)

    def create(self, slug="box"):
        self.cli("new_model", slug, slug)
        return self.root / "models" / slug

    def settings(self, *args):
        return json.loads(self.cli("print_settings", *args, "--json"))

    def record(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_catalog_round_trips_source_and_distinguishes_variants(self):
        book = printers.catalog(self.root / "config")
        seen = {}
        for model_id, spec in book["models"].items():
            self.assertRegex(spec["checked_on"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertTrue(all(url.startswith("https://") for url in spec["sources"]))
            for alias in [model_id, spec["name"], *spec["aliases"]]:
                self.assertEqual(printers.lookup(book, alias)[0], model_id)
                seen[alias] = model_id
            for volume in [spec["build_volume_mm"], *spec.get("volumes_by_mode_mm", {}).values()]:
                printers.check_value("build_volume_mm", volume, model_id)
        self.assertGreaterEqual(len(set(seen.values())), 22)
        self.assertNotEqual(seen["CORE One"], seen["CORE One+"])
        self.assertIn("Ender-3 V3 KE", self.cli("printers", "catalog", "Ender", success=False))

    def test_skip_then_bind_and_change_default(self):
        self.create("unbound")
        self.add("拓竹 A1", "家用")
        self.assertIsNone(self.settings("unbound")["effective"]["printer"])
        box = self.create()
        settings = self.settings("box")
        self.assertEqual(settings["printer_profile"], "家用")
        self.assertIn("原廠預設", settings["sources"]["nozzle_mm"])
        self.assertIsNone(settings["effective"]["filament"])
        self.add("A1", "實驗室", "--nozzle", "0.6", "--filament", "PETG")
        self.cli("printers", "default", "實驗室")
        self.create("lid")
        self.assertEqual(self.settings("lid")["effective"]["nozzle_mm"], 0.6)
        self.assertEqual(self.settings("box")["effective"]["nozzle_mm"], 0.4)
        model = json.loads((box / "model.json").read_text(encoding="utf-8"))
        model["print_overrides"] = {"filament": "PLA"}
        self.record(box / "model.json", model)
        self.cli("printers", "use", "box", "實驗室")
        self.assertEqual(self.settings("box")["effective"]["filament"], ["PLA"])
        self.assertEqual(self.settings("lid")["effective"]["filament"], ["PETG"])

    def run_printers(self, *args):
        cmd = [sys.executable, str(self.root / "tools" / "printers.py"), *map(str, args)]
        process = subprocess.run(cmd, cwd=self.root, capture_output=True, text=True, encoding="utf-8",
                                 env=dict(os.environ, PYTHONIOENCODING="utf-8"), timeout=30)
        self.assertEqual(process.returncode, 0, process.stderr)
        return process.stdout, process.stderr

    def test_add_keeps_json_on_stdout_and_summarises_on_stderr(self):
        out, err = self.run_printers("add", "拓竹 A1", "--name", "家用")
        data = json.loads(out)
        self.assertEqual((data["name"], data["default_printer"]), ("家用", "家用"))
        self.assertIn("Saved printer '家用': Bambu Lab A1 (default printer)", err)
        self.assertIn("build volume  256 x 256 x 256 mm  [factory]", err)
        self.assertIn("0.4 mm  [factory default, installed nozzle not confirmed]", err)
        self.assertIn("filament      to be confirmed", err)
        self.assertIn('Next: python tools/printers.py edit "家用" --nozzle <mm> --filament <name>', err)
        self.assertIn("without --material", err)

        out, err = self.run_printers("add", "A1 mini", "--name", "小台", "--nozzle", 0.6, "--filament", "PETG")
        json.loads(out)
        self.assertIn("Saved printer '小台':", err)
        self.assertNotIn("(default printer)", err)
        self.assertIn("0.6 mm  [confirmed]", err)
        self.assertIn("filament      PETG", err)
        self.assertNotIn("Next:", err)
        self.assertNotIn("--material", err)

        out, err = self.run_printers("add", "H2D", "--name", "dual")
        json.loads(out)
        self.assertIn("depends on the nozzle mode: single 325 x 320 x 325 mm, dual 300 x 320 x 325 mm", err)
        out, err = self.run_printers("add", "Partial", "--name", "bed", "--custom", "--source",
                                     "https://example.org/manual", "--factory-volume", 110, 120, "?")
        json.loads(out)
        self.assertIn("build volume  110 x 120 x ? mm  [factory]", err)
        self.assertIn("nozzle        to be confirmed", err)
        # Only `add` explains itself.
        self.assertEqual(self.run_printers("edit", "家用", "--nozzle", 0.4)[1], "")
        self.assertEqual(self.run_printers("list")[1], "")

    def test_original_volume_conflict_then_confirm(self):
        err = self.cli("printers", "add", "A1", "--volume", 300, 300, 300, success=False)
        self.assertIn("256", err)
        self.assertIn("300", err)
        self.assertFalse(self.local.exists())
        self.add("A1", "desk", "--volume", 300, 300, 300, "--confirm-volume", "--filament", "ABS")
        result = self.settings("--size", 305, 10, 3)
        self.assertEqual(result["size_checks"][0]["excess_mm"], {"X": 5})
        self.assertFalse(any("成型尺寸" in w for w in result["warnings"]))
        self.assertTrue(any("ABS" in w for w in result["warnings"]))

    def test_two_chats_register_machines_without_losing_either(self):
        self.record(self.local, {"slicer": "Bambu Studio"})
        with ThreadPoolExecutor(max_workers=2) as pool:
            edits = [pool.submit(self.add, "A1", name) for name in ("left", "right")]
            for edit in edits:
                edit.result()
        saved = json.loads(self.local.read_text(encoding="utf-8"))
        self.assertEqual(set(saved["printers"]), {"left", "right"})
        self.assertIn(saved["default_printer"], saved["printers"])
        self.assertEqual(saved["slicer"], "Bambu Studio")

    def test_legacy_model_and_conflicting_machine_override(self):
        self.record(self.local, {"print_defaults": {"printer": "拓竹 A1", "nozzle_mm": 0.6,
                                                    "build_volume_mm": [300, 300, 300]}})
        folder = self.create()
        self.record(folder / "model.json", {"name": "pre-existing", "print_overrides": {}})
        self.add("A1", "home")
        self.add("A1 mini", "mini")
        self.cli("printers", "default", "mini")
        old = self.settings("box")
        self.assertEqual(old["effective"]["nozzle_mm"], 0.6)
        self.assertIn("256", " ".join(old["warnings"]))
        self.assertEqual(self.settings()["effective"]["build_volume_mm"], [180, 180, 180])
        self.record(folder / "model.json", {"print_overrides": {"printer": "A1 mini"}})
        self.assertEqual(self.settings("box")["effective"]["build_volume_mm"], [180, 180, 180])
        self.assertEqual(self.settings("box")["effective"]["nozzle_mm"], 0.4)

    def test_table_external_and_multi_mode_devices(self):
        self.add("Unlisted FDM", "external", "--custom", "--nozzle", 0.6)
        self.assertEqual(self.settings("--size", 10, 10, 10)["size_checks"][0]["status"], "unknown")
        self.add("Unlisted Plus", "from-manual", "--custom", "--source", "https://example.org/manual",
                 "--factory-volume", 110, 120, 130, "--factory-nozzle", 0.25)
        self.assertEqual(self.settings("--device", "from-manual")["effective"]["nozzle_mm"], 0.25)
        self.add("Partial", "known-bed", "--custom", "--source", "https://example.org/manual",
                 "--factory-volume", 110, 120, "?")
        partial = self.settings("--device", "known-bed", "--size", 100, 10, 40)
        self.assertEqual(partial["size_checks"][0]["unknown_axes"], ["Z"])
        self.assertEqual(partial["size_checks"][0]["status"], "unknown")
        self.assertNotIn("--build-volume", partial["dfm_commands"][0]["argv"])
        self.add("H2D", "dual")
        self.assertIsNone(self.settings("--device", "dual")["effective"]["build_volume_mm"])
        for mode, width in [("single", 325), ("dual", 300)]:
            self.assertEqual(self.settings("--device", "dual", "--mode", mode)["effective"]["build_volume_mm"][0], width)
        self.cli("printers", "edit", "dual", "--mode", "single", "--volume", 320, 320, 325, "--confirm-volume")
        self.assertEqual(self.settings("--device", "dual")["effective"]["build_volume_mm"][0], 320)
        self.assertEqual(self.settings("--device", "dual", "--mode", "dual")["effective"]["build_volume_mm"][0], 300)

    def test_project_checks_both_devices_and_preserves_snapshot(self):
        self.add("A1", "desk")
        box = self.create()
        project = box / "work" / "slice.3mf"
        with ZipFile(project, "w") as z:
            z.writestr("Metadata/project_settings.config", json.dumps({
                "printer_settings_id": "Bambu Lab A1 mini 0.6 nozzle", "nozzle_diameter": ["0.6"],
                "printable_area": ["-10x0", "170x0", "170x180", "-10x180"], "printable_height": "180"}))
        target = box / "work" / "print-settings.json"
        result = self.settings("box", "--size", 200, 20, 4, "--printer", project, "--snapshot", target)
        self.assertEqual([r["status"] for r in result["size_checks"]], ["within", "exceeds"])
        self.assertEqual(result["size_checks"][1]["excess_mm"], {"X": 20})
        self.assertTrue(any("Bambu Lab A1 mini" in w for w in result["warnings"]))
        before = target.read_bytes()
        self.cli("printers", "edit", "desk", "--nozzle", 0.6)
        changes = self.settings("box", "--printer", project, "--compare", target)["reprint_changes"]
        self.assertEqual([c["field"] for c in changes], ["nozzle_mm"])
        self.assertIn("薄壁", changes[0]["recheck"])
        self.cli("print_settings", "box", "--snapshot", target, success=False)
        self.assertEqual(before, target.read_bytes())
        self.create("lid")
        self.cli("print_settings", "lid", "--compare", target, success=False)
        project.write_bytes(b"invalid")
        bad = self.settings("box", "--printer", project)
        self.assertTrue(bad["slicer_settings"]["error"])
        self.assertFalse(bad["printer_dfm_commands"])

    def test_project_layer_height_reaches_dfm_and_reprint_check(self):
        self.add("A1", "desk")
        box = self.create()
        project = box / "work" / "slice.3mf"

        def save(layer):
            with ZipFile(project, "w") as z:
                z.writestr("Metadata/project_settings.config", json.dumps({
                    "printer_model": "Bambu Lab A1", "nozzle_diameter": ["0.4"], "layer_height": layer,
                    "printable_area": ["0x0", "256x0", "256x256", "0x256"], "printable_height": "256"}))

        save("0.16")
        target = box / "work" / "print-settings.json"
        result = self.settings("box", "--printer", project, "--snapshot", target)
        self.assertEqual(result["check_layer_height"]["origin"], "project")
        self.assertEqual(result["check_layer_height"]["mm"], 0.16)
        self.assertIsNone(result["effective"]["layer_height_mm"])
        argv = result["printer_dfm_commands"][0]["argv"]
        self.assertEqual(argv[argv.index("--layer-height") + 1], "0.16")
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["check_layer_height"]["mm"], 0.16)
        save("0.28")
        changes = self.settings("box", "--printer", project, "--compare", target)["reprint_changes"]
        layer = next(c for c in changes if c["field"] == "check_layer_height")
        self.assertEqual((layer["then"], layer["now"]), (0.16, 0.28))
        self.assertIn("層高", layer["recheck"])
        text = self.cli("print_settings", "box", "--printer", project)
        self.assertFalse(any("--layer-height" in line for line in text.splitlines() if line.startswith("Left off")))
        self.assertIn("專案檔 work/slice.3mf", text)

    def test_h2d_project_platform_depends_on_print_mode(self):
        self.add("H2D", "desk")
        box = self.create()
        project = box / "work" / "dual.3mf"
        with ZipFile(project, "w") as z:
            z.writestr("Metadata/project_settings.config", json.dumps({
                "printer_model": "Bambu Lab H2D", "nozzle_diameter": ["0.4", "0.4"],
                "printable_area": ["0x0", "350x0", "350x320", "0x320"], "printable_height": "325"}))
        args = ("box", "--printer", project, "--size", 340, 20, 4)
        pending = self.settings(*args)["size_checks"][-1]
        self.assertEqual(pending["status"], "unknown")
        self.assertTrue(pending["pending_mode"])
        for mode, width in [("single", 325), ("dual", 300)]:
            result = self.settings(*args, "--mode", mode)
            check = result["size_checks"][-1]
            self.assertEqual(check["excess_mm"], {"X": 340 - width})
            self.assertEqual(result["printer_dfm_commands"][0]["argv"][-2:],
                             ["--build-volume", f"{width}x320x325"])
        self.assertEqual(self.settings("box", "--printer", project, "--size", 355, 20, 4)
                         ["size_checks"][-1]["excess_mm"], {"X": 5})

    def test_reprint_one_time_device_and_separate_vs_one_piece(self):
        self.add("A1 mini", "mini")
        box = self.create()
        self.add("A1", "desk")
        report = box / "work" / "measurements.json"
        self.record(report, {"valid": True, "file": "bracket.step", "solid_count": 2,
                             "bounds": {"size": [240, 80, 15]}, "solids": [
                                 {"index": i, "bounds": {"size": [120, 80, 15]}} for i in range(2)]})
        args = ("box", "--measurements", report)
        self.assertEqual(self.settings(*args)["size_checks"][0]["excess_mm"], {"X": 60})
        parts = self.settings(*args, "--separate")["size_checks"]
        self.assertEqual([p["status"] for p in parts], ["within", "within"])
        self.assertEqual(self.settings(*args, "--device", "desk")["size_checks"][0]["status"], "within")
        self.assertEqual(self.settings("box")["printer_profile"], "mini")
        self.cli("print_settings", "box", "--size", "NaN", 1, 1, success=False)
        self.cli("print_settings", "box", "--snapshot", box / "releases" / "s.json", success=False)
