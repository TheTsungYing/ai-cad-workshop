"""Tests for tools/slicer_presets.py; each case builds a fake Bambu Studio tree and workshop."""

import contextlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
from zipfile import ZipFile

from tools import slicer_presets as sp

ROOT = Path(__file__).resolve().parents[1]
A1 = "Bambu Lab A1 0.4 nozzle"
A1_PROCESS = "0.20mm Standard @BBL A1"
P1S = "Bambu Lab P1S 0.4 nozzle"


class SlicerPresetsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / "repo"
        self.config = self.root / "config"
        self.config.mkdir(parents=True)
        nulls = dict.fromkeys(("printer", "nozzle_mm", "filament", "build_volume_mm", "layer_height_mm"))
        self.write(self.config / "workshop.json", {"units": "mm", "print_defaults": nulls})
        shutil.copy(ROOT / "config" / "printer-catalog.json", self.config)
        self.local = self.config / "workshop.local.json"
        self.studio = base / "studio"
        self.install = base / "install"
        self.dirs = {"config": self.studio, "install": self.install, "executable": None}
        self.factory_tree()

    # -- helpers ---------------------------------------------------------

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def preset(self, kind, name, where="install", **data):
        folder = {"install": self.install / "resources" / "profiles" / "BBL",
                  "system": self.studio / "system" / "BBL",
                  "user": self.studio / "user" / "123"}[where]
        return self.write(folder / kind / f"{name}.json", {"name": name, **data})

    def filament(self, name, kind, compatible=(A1,), where="install", **data):
        self.preset("filament", name, where, inherits="fdm_filament_common", filament_type=[kind],
                    compatible_printers=list(compatible), **data)

    def factory_tree(self):
        self.preset("machine", "fdm_machine_common", printable_area=["0x0", "200x0", "200x200", "0x200"],
                    nozzle_diameter=["0.4"], instantiation="false")
        self.preset("machine", "fdm_bbl_3dp_001_common", inherits="fdm_machine_common",
                    printable_area=["0x0", "256x0", "256x256", "0x256"], instantiation="false")
        self.preset("machine", f"{A1} template start", machine_start_gcode="G28 ; A1", instantiation="false")
        self.preset("machine", A1, inherits="fdm_bbl_3dp_001_common", printer_model="Bambu Lab A1",
                    include=[f"{A1} template start"], default_print_profile=A1_PROCESS,
                    default_filament_profile=["Bambu PLA Basic @BBL A1"])
        self.preset("machine", P1S, inherits="fdm_machine_common", printer_model="Bambu Lab P1S",
                    default_print_profile="0.20mm Standard @BBL P1S")
        self.preset("process", "fdm_process_common", layer_height="0.2", sparse_infill_density="10%")
        self.preset("process", A1_PROCESS, inherits="fdm_process_common", sparse_infill_density="15%")
        self.preset("process", "0.20mm Standard @BBL P1S", inherits="fdm_process_common")
        self.preset("filament", "fdm_filament_common", filament_density=["1.24"], nozzle_temperature=["200"])
        self.filament("Generic PLA @BBL A1", "PLA")
        self.filament("Generic PLA Silk @BBL A1", "PLA")
        self.filament("Bambu PLA Basic @BBL A1", "PLA")
        self.filament("Generic PETG @BBL A1", "PETG")
        self.filament("Generic PETG HF @BBL A1", "PETG")
        self.filament("Generic PA-X @BBL A1", "PA")
        self.filament("Generic PA-Y @BBL A1", "PA")
        self.filament("Generic TPU @BBL P1S", "TPU", compatible=(P1S,))

    def conf(self, machine=A1, process=A1_PROCESS, filaments=("Generic PLA @BBL A1",), checksum=True):
        text = json.dumps({"app": {"language": "zh_TW"},
                           "presets": {"machine": machine, "process": process, "filaments": list(filaments)}},
                          indent=4)
        if checksum:
            text += "\n# MD5 checksum 0123456789abcdef\n"
        self.write(self.studio / "BambuStudio.conf", text)

    def legacy(self, **values):
        self.write(self.local, {"print_defaults": {"printer": "Bambu Lab A1", "nozzle_mm": 0.4, **values}})

    def named(self, **extra):
        self.write(self.local, {"default_printer": "家用", "printers": {"家用": {"model": "bambu-a1", **extra}}})

    def stored(self):
        return json.loads(self.local.read_text(encoding="utf-8"))

    def choose(self, **kwargs):
        kwargs.setdefault("dirs", self.dirs)
        return sp.choose(self.config, kwargs.pop("model_json", None), self.root, **kwargs)

    def model(self, overrides, printer_profile=None):
        data = {"name": "part", "parameters_mm": {}, "print_overrides": overrides}
        if printer_profile:
            data["printer_profile"] = printer_profile
        return self.write(self.root / "models" / "part" / "model.json", data)

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                sp.main(list(argv), root=self.root, dirs=self.dirs)
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue(), err.getvalue()

    # -- flattening ------------------------------------------------------

    def test_flatten_merges_inherits_then_include_parent_first(self):
        flat = sp.flatten("machine", A1, self.dirs)
        self.assertEqual(flat["printable_area"][2], "256x256")  # middle layer beats the root
        self.assertEqual(flat["nozzle_diameter"], ["0.4"])  # from the root
        self.assertEqual(flat["machine_start_gcode"], "G28 ; A1")  # from include
        self.assertEqual(flat["inherits"], "")
        self.assertNotIn("include", flat)
        self.assertEqual(flat["name"], A1)
        self.assertEqual(sp.flatten("process", A1_PROCESS, self.dirs)["sparse_infill_density"], "15%")

    def test_child_value_beats_included_template(self):
        self.preset("machine", "Custom A1", inherits=A1, include=[f"{A1} template start"],
                    machine_start_gcode="G28 ; mine")
        self.assertEqual(sp.flatten("machine", "Custom A1", self.dirs)["machine_start_gcode"], "G28 ; mine")

    def test_user_preset_shadows_system_and_system_shadows_install(self):
        self.filament("Generic PLA @BBL A1", "PLA", where="system", nozzle_temperature=["210"])
        self.assertEqual(sp.flatten("filament", "Generic PLA @BBL A1", self.dirs)["nozzle_temperature"], ["210"])
        self.filament("Generic PLA @BBL A1", "PLA", where="user", nozzle_temperature=["220"])
        self.assertIn("user", sp.find_preset("filament", "Generic PLA @BBL A1", self.dirs).parts)
        self.assertEqual(sp.flatten("filament", "Generic PLA @BBL A1", self.dirs)["nozzle_temperature"], ["220"])

    def test_presets_in_subfolders_are_found(self):
        self.write(self.studio / "user" / "123" / "filament" / "base" / "My PLA.json",
                   {"name": "My PLA", "inherits": "", "filament_type": ["PLA"]})
        self.write(self.install / "resources" / "profiles" / "BBL" / "filament" / "SUNLU" / "SUNLU PLA.json",
                   {"name": "SUNLU PLA", "inherits": "fdm_filament_common", "filament_type": ["PLA"]})
        self.assertEqual(sp.flatten("filament", "My PLA", self.dirs)["filament_type"], ["PLA"])
        self.assertEqual(sp.flatten("filament", "SUNLU PLA", self.dirs)["filament_density"], ["1.24"])

    def test_missing_parent_names_the_preset(self):
        self.preset("process", "Broken", inherits="Nowhere")
        with self.assertRaises(sp.SettingsError) as caught:
            sp.flatten("process", "Broken", self.dirs)
        self.assertIn("Broken", str(caught.exception))
        self.assertIn("Nowhere", str(caught.exception))
        self.preset("process", "Broken include", include=["No template"])
        with self.assertRaisesRegex(sp.SettingsError, "Broken include"):
            sp.flatten("process", "Broken include", self.dirs)
        with self.assertRaisesRegex(sp.SettingsError, "Absent"):
            sp.find_preset("process", "Absent", self.dirs)

    def test_cycle_names_the_preset(self):
        self.preset("process", "Loop A", inherits="Loop B")
        self.preset("process", "Loop B", inherits="Loop A")
        with self.assertRaisesRegex(sp.SettingsError, "Loop A.*循環"):
            sp.flatten("process", "Loop A", self.dirs)

    def test_unknown_kind(self):
        with self.assertRaises(sp.SettingsError):
            sp.find_preset("printer", A1, self.dirs)

    # -- BambuStudio.conf ------------------------------------------------

    def test_conf_with_trailing_checksum(self):
        self.conf(filaments=["Generic PLA @BBL A1", "Generic PETG @BBL A1"])
        self.assertEqual(sp.current_selection(self.dirs),
                         {"machine": A1, "process": A1_PROCESS,
                          "filaments": ["Generic PLA @BBL A1", "Generic PETG @BBL A1"]})
        self.conf(checksum=False)
        self.assertEqual(sp.current_selection(self.dirs)["machine"], A1)

    def test_conf_without_presets_or_file_or_json(self):
        self.assertIsNone(sp.current_selection(self.dirs))
        self.assertIsNone(sp.current_selection({"config": None, "install": None, "executable": None}))
        self.write(self.studio / "BambuStudio.conf", json.dumps({"app": {}}) + "\n# MD5 x\n")
        self.assertIsNone(sp.current_selection(self.dirs))
        self.write(self.studio / "BambuStudio.conf", "not json at all")
        self.assertIsNone(sp.current_selection(self.dirs))

    def test_studio_dirs_shape(self):
        dirs = sp.studio_dirs()
        self.assertEqual(set(dirs), {"config", "install", "executable"})

    # -- decision order --------------------------------------------------

    def test_step1_record_wins_and_differing_selection_only_warns(self):
        record = {"app": "Bambu Studio", "machine": A1, "process": A1_PROCESS,
                  "filaments": {"PLA": "Bambu PLA Basic @BBL A1"}}
        self.legacy(filament=["PLA"])
        data = self.stored()
        data["slicer_presets"] = record
        self.write(self.local, data)
        self.conf(process="0.20mm Standard @BBL P1S")
        before = self.local.read_text(encoding="utf-8")
        result = self.choose()
        self.assertEqual(result["status"], "ok")
        self.assertEqual((result["machine"], result["process"], result["filament"]),
                         (A1, A1_PROCESS, "Bambu PLA Basic @BBL A1"))
        self.assertEqual(set(result["sources"].values()), {sp.RECORD})
        self.assertTrue(any("與工作室紀錄不同" in w for w in result["warnings"]))
        self.assertFalse(result["remembered"])
        self.assertEqual(self.local.read_text(encoding="utf-8"), before)

    def test_step1_same_selection_has_no_warning(self):
        self.legacy()
        data = self.stored()
        data["slicer_presets"] = {"machine": A1, "process": A1_PROCESS, "filaments": {"PLA": "Generic PLA @BBL A1"}}
        self.write(self.local, data)
        self.conf()
        self.assertEqual(self.choose()["warnings"], [])

    def test_step2_remembers_at_top_level_for_legacy_setup(self):
        self.legacy()
        self.conf()
        result = self.choose()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["sources"], {"machine": sp.CURRENT, "process": sp.CURRENT, "filament": sp.CURRENT})
        self.assertTrue(result["remembered"])
        self.assertTrue(any("已將" in w and "slicer_presets" in w for w in result["warnings"]))
        record = self.stored()["slicer_presets"]
        self.assertEqual(record["machine"], A1)
        self.assertEqual(record["process"], A1_PROCESS)
        self.assertEqual(record["filaments"], {"PLA": "Generic PLA @BBL A1"})
        self.assertEqual(record["source"], "BambuStudio.conf")
        self.assertIn("print_defaults", self.stored())
        # The next run reads the record.
        self.assertEqual(self.choose()["sources"]["machine"], sp.RECORD)

    def test_step2_remembers_under_named_device(self):
        self.named()
        self.conf()
        result = self.choose()
        self.assertEqual(result["stored_at"], "printers.家用.slicer_presets")
        data = self.stored()
        self.assertNotIn("slicer_presets", data)
        self.assertEqual(data["printers"]["家用"]["slicer_presets"]["machine"], A1)
        self.assertEqual(data["printers"]["家用"]["model"], "bambu-a1")

    def test_step2_model_bound_device(self):
        self.write(self.local, {"default_printer": "家用", "printers": {
            "家用": {"model": "bambu-a1"}, "工作室": {"model": "bambu-a1"}}})
        self.conf()
        model = self.model({}, printer_profile="工作室")
        self.choose(model_json=model)
        data = self.stored()
        self.assertIn("slicer_presets", data["printers"]["工作室"])
        self.assertNotIn("slicer_presets", data["printers"]["家用"])

    def test_step2_without_workshop_printer_is_adopted(self):
        self.conf()
        result = self.choose(remember=False)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["sources"]["machine"], sp.CURRENT)
        self.assertFalse(self.local.exists())

    def test_show_and_remember_false_never_write(self):
        self.legacy()
        self.conf()
        before = self.local.read_text(encoding="utf-8")
        result = self.choose(remember=False)
        self.assertEqual(result["sources"]["machine"], sp.CURRENT)
        self.assertFalse(result["remembered"])
        code, out, _ = self.cli("show")
        self.assertEqual(code, 0)
        self.assertIn(A1, out)
        code, out, _ = self.cli("show", "--json")
        self.assertEqual(json.loads(out)["status"], "ok")
        self.assertEqual(self.local.read_text(encoding="utf-8"), before)

    def test_selection_for_other_machine_is_not_adopted(self):
        self.legacy()
        self.conf(machine=P1S, process="0.20mm Standard @BBL P1S")
        before = self.local.read_text(encoding="utf-8")
        result = self.choose()
        self.assertTrue(any("未採用" in w for w in result["warnings"]))
        self.assertEqual(result["sources"]["machine"], sp.FACTORY)
        self.assertEqual(result["machine"], A1)
        self.assertEqual(self.local.read_text(encoding="utf-8"), before)

    def test_selection_with_other_nozzle_is_not_adopted(self):
        self.legacy()
        wide = "Bambu Lab A1 0.6 nozzle"
        self.preset("machine", wide, inherits="fdm_bbl_3dp_001_common", printer_model="Bambu Lab A1",
                    nozzle_diameter=["0.6"], default_print_profile=A1_PROCESS)
        self.conf(machine=wide)
        before = self.local.read_text(encoding="utf-8")
        result = self.choose()
        self.assertTrue(any("噴嘴" in w and "未採用" in w for w in result["warnings"]))
        self.assertEqual((result["machine"], result["sources"]["machine"]), (A1, sp.FACTORY))
        self.assertEqual(self.local.read_text(encoding="utf-8"), before)

    def test_step3_factory_default_is_not_remembered(self):
        self.legacy()
        before = self.local.read_text(encoding="utf-8")
        result = self.choose()
        self.assertEqual(result["status"], "ok")
        self.assertEqual((result["machine"], result["process"], result["filament"]),
                         (A1, A1_PROCESS, "Bambu PLA Basic @BBL A1"))
        self.assertEqual(set(result["sources"].values()), {sp.FACTORY})
        self.assertFalse(result["remembered"])
        self.assertEqual(self.local.read_text(encoding="utf-8"), before)

    def test_step3_named_device_uses_factory_nozzle(self):
        self.named()
        result = self.choose()
        self.assertEqual(result["machine"], A1)
        self.assertNotIn("slicer_presets", self.stored()["printers"]["家用"])

    def test_step4_undecided(self):
        result = self.choose()
        self.assertEqual(result["status"], "undecided")
        self.assertIn("無法決定", result["reason"])
        self.legacy(nozzle_mm=0.6)  # no "Bambu Lab A1 0.6 nozzle" preset in the fake tree
        result = self.choose()
        self.assertEqual(result["status"], "undecided")
        self.assertTrue(any("原廠預設" in w for w in result["warnings"]))

    def test_record_without_bambu_studio_is_undecided(self):
        self.legacy()
        data = self.stored()
        data["slicer_presets"] = {"machine": A1, "process": A1_PROCESS, "filaments": {}}
        self.write(self.local, data)
        result = self.choose(dirs={"config": None, "install": None, "executable": None})
        self.assertEqual(result["status"], "undecided")
        self.assertIn("remember", result["reason"])

    def test_machine_preset_differing_from_workshop_warns(self):
        self.legacy(nozzle_mm=0.6)
        data = self.stored()
        data["slicer_presets"] = {"machine": A1, "process": A1_PROCESS, "filaments": {}}
        self.write(self.local, data)
        result = self.choose()
        self.assertEqual(result["status"], "ok")
        self.assertTrue(any("噴嘴" in w and "0.6" in w for w in result["warnings"]))
        data["print_defaults"]["printer"] = "Bambu Lab P1S"
        data["print_defaults"]["nozzle_mm"] = 0.4
        self.write(self.local, data)
        self.assertTrue(any("Bambu Lab P1S" in w for w in self.choose()["warnings"]))

    # -- materials -------------------------------------------------------

    def test_material_unique_inference_prefers_plain_generic(self):
        self.legacy()
        self.conf()
        result = self.choose(filament="PETG", remember=False)
        self.assertEqual(result["filament"], "Generic PETG @BBL A1")
        self.assertEqual(result["sources"]["filament"], sp.INFERRED)
        self.assertEqual(result["material"], "PETG")

    def test_material_none(self):
        self.legacy()
        self.conf()
        result = self.choose(filament="TPU", remember=False)
        self.assertEqual(result["status"], "undecided")
        self.assertIn("set-filament", result["reason"])

    def test_material_several(self):
        self.legacy()
        self.conf()
        result = self.choose(filament="PA", remember=False)
        self.assertEqual(result["status"], "undecided")
        self.assertEqual(result["candidates"], ["Generic PA-X @BBL A1", "Generic PA-Y @BBL A1"])
        self.assertIn("Generic PA-X @BBL A1", result["reason"])

    def test_index_finds_what_find_preset_finds(self):
        self.filament("Generic PLA @BBL A1", "PLA", where="system")
        self.filament("Generic PLA @BBL A1", "PLA", where="user")
        self.filament("Generic PETG @BBL A1", "PETG", where="system")
        vendors = self.install / "resources" / "profiles"
        for path in ("BBL/filament/a/Twice.json", "BBL/filament/b/Twice.json", "BBL/filament/a/Direct.json",
                     "BBL/filament/Direct.json", "AAA/filament/Bambu PLA Basic @BBL A1.json", "AAA/filament/Only.json"):
            self.write(vendors / path, {"name": "x"})
        find = sp.preset_finder("filament", self.dirs)
        names = {p.stem for folder in sp.search_folders("filament", self.dirs) for p in folder.rglob("*.json")}
        self.assertLessEqual({"Twice", "Direct", "Only"}, names)
        for name in sorted(names):
            self.assertEqual(find("filament", name, self.dirs), sp.find_preset("filament", name, self.dirs), name)
        # Not in the index: the lookup and its error are find_preset()'s.
        with self.assertRaisesRegex(sp.SettingsError, "Absent"):
            find("filament", "Absent", self.dirs)
        self.assertEqual(find("process", A1_PROCESS, self.dirs), sp.find_preset("process", A1_PROCESS, self.dirs))

    def test_inference_does_not_search_the_folders_for_every_preset(self):
        with mock.patch.object(sp, "find_preset", side_effect=AssertionError("searched again")):
            self.assertEqual(sp.generic_candidates("PETG", A1, self.dirs), ["Generic PETG @BBL A1"])

    def test_user_copies_do_not_count_as_generic_candidates(self):
        self.filament("Generic PETG @BBL A1 - copy", "PETG", where="user")
        self.legacy()
        self.assertEqual(self.choose(filament="PETG", remember=False)["filament"], "Generic PETG @BBL A1")

    def test_material_order(self):
        self.legacy(filament=["PETG", "PLA"])
        self.conf()
        self.assertEqual(self.choose(remember=False)["material"], "PETG")
        self.assertEqual(self.choose(remember=False)["material_source"], "工作室設定")
        model = self.model({"filament": ["PLA"]})
        result = self.choose(model_json=model, remember=False)
        self.assertEqual((result["material"], result["material_source"]), ("PLA", "模型設定"))
        self.assertEqual(self.choose(model_json=model, filament="PETG", remember=False)["material"], "PETG")
        self.legacy()
        data = self.stored()
        data["slicer_presets"] = {"machine": A1, "process": A1_PROCESS,
                                  "filaments": {"PETG": "Generic PETG HF @BBL A1"}}
        self.write(self.local, data)
        result = self.choose(remember=False)
        self.assertEqual((result["material"], result["filament"]), ("PETG", "Generic PETG HF @BBL A1"))
        data.pop("slicer_presets")
        self.write(self.local, data)
        self.assertEqual(self.choose(remember=False)["material"], "PLA")

    # -- commands that write ---------------------------------------------

    def test_remember_replaces_and_keeps_other_materials(self):
        self.legacy()
        data = self.stored()
        data["slicer_presets"] = {"machine": A1, "process": "old", "filaments": {
            "PLA": "Generic PLA Silk @BBL A1", "PETG": "Generic PETG HF @BBL A1"}, "read_on": "2000-01-01"}
        self.write(self.local, data)
        self.conf(filaments=["Generic PLA @BBL A1"])
        code, out, err = self.cli("remember")
        self.assertEqual(code, 0, err)
        record = self.stored()["slicer_presets"]
        self.assertEqual(record["process"], A1_PROCESS)
        self.assertEqual(record["filaments"], {"PETG": "Generic PETG HF @BBL A1", "PLA": "Generic PLA @BBL A1"})
        self.assertNotEqual(record["read_on"], "2000-01-01")
        self.assertEqual(json.loads(out)["stored_at"], "slicer_presets")

    def test_remember_refuses_other_machine_and_missing_conf(self):
        self.named()
        code, _, err = self.cli("remember")
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("slicer_presets: "))
        self.conf(machine=P1S, process="0.20mm Standard @BBL P1S")
        code, _, err = self.cli("remember")
        self.assertEqual(code, 1)
        self.assertIn("P1S", err)
        self.assertNotIn("slicer_presets", self.stored()["printers"]["家用"])

    def test_set_filament_checks_type_and_stores(self):
        self.named()
        code, _, err = self.cli("set-filament", "PETG", "Generic PLA @BBL A1")
        self.assertEqual(code, 1)
        self.assertIn("slicer_presets: ", err)
        self.assertIn("PLA", err)
        code, _, err = self.cli("set-filament", "PETG", "No such preset")
        self.assertEqual(code, 1)
        self.assertIn("No such preset", err)
        self.assertNotIn("slicer_presets", self.stored()["printers"]["家用"])
        code, out, err = self.cli("set-filament", "petg", "Generic PETG HF @BBL A1")
        self.assertEqual(code, 0, err)
        record = self.stored()["printers"]["家用"]["slicer_presets"]
        self.assertEqual(record["filaments"], {"PETG": "Generic PETG HF @BBL A1"})
        # Only a filament is known: machine and process still come from the factory default.
        result = self.choose(filament="PETG")
        self.assertEqual(result["filament"], "Generic PETG HF @BBL A1")
        self.assertEqual(result["sources"], {"machine": sp.FACTORY, "process": sp.FACTORY, "filament": sp.RECORD})

    def test_step2_keeps_filaments_set_before(self):
        self.legacy()
        self.cli("set-filament", "PLA", "Generic PLA Silk @BBL A1")
        self.conf(filaments=["Generic PLA @BBL A1", "Generic PETG @BBL A1"])
        result = self.choose()
        self.assertEqual(result["filament"], "Generic PLA Silk @BBL A1")
        self.assertEqual(result["sources"]["filament"], sp.RECORD)
        self.assertEqual(self.stored()["slicer_presets"]["filaments"],
                         {"PLA": "Generic PLA Silk @BBL A1", "PETG": "Generic PETG @BBL A1"})

    def test_write_presets_writes_complete_files(self):
        self.legacy()
        choice = self.choose()
        out = self.root / "work" / "presets"
        paths = sp.write_presets(choice, out, self.dirs)
        self.assertEqual(set(paths), {"machine", "process", "filament"})
        machine = json.loads(paths["machine"].read_text(encoding="utf-8"))
        self.assertEqual(machine["printable_area"][2], "256x256")
        self.assertEqual(machine["inherits"], "")
        filament = json.loads(paths["filament"].read_text(encoding="utf-8"))
        self.assertEqual(filament["filament_density"], ["1.24"])
        with self.assertRaises(sp.SettingsError):
            sp.write_presets({"status": "undecided", "reason": "x"}, out, self.dirs)

    def test_write_presets_adds_only_missing_type_and_from(self):
        # A preset saved in Bambu Studio without a parent has no "type"; the slicer then refuses the file (-5).
        self.legacy()
        self.preset("filament", "My PETG", "user", inherits="", filament_type=["PETG"], compatible_printers=[A1])
        self.preset("filament", "My PETG 2", "user", inherits="", filament_type=["PETG"], compatible_printers=[A1],
                    type="filament", **{"from": "system"})
        for name, origin in (("My PETG", "User"), ("My PETG 2", "system")):
            with self.subTest(name=name):
                self.cli("set-filament", "PETG", name)
                paths = sp.write_presets(self.choose(filament="PETG"), self.root / "work" / name, self.dirs)
                for kind, path in paths.items():
                    data = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(data["type"], kind)
                    self.assertEqual(data["from"], origin if kind == "filament" else "User")
                self.assertEqual(json.loads(paths["filament"].read_text(encoding="utf-8"))["name"], name)

    def record(self, **filaments):
        data = self.stored()
        data["slicer_presets"] = {"machine": A1, "process": A1_PROCESS, "filaments": filaments}
        self.write(self.local, data)

    def test_inferred_filament_names_the_selected_one(self):
        self.legacy()
        self.record(PLA="Generic PLA @BBL A1")
        self.preset("filament", "My PETG", "user", inherits="", filament_type=["PETG"], compatible_printers=[A1])
        self.conf(filaments=["Generic PLA @BBL A1", "My PETG"])
        result = self.choose(filament="PETG")
        # The inferred preset is still used; the selection is only pointed out.
        self.assertEqual((result["filament"], result["sources"]["filament"]), ("Generic PETG @BBL A1", sp.INFERRED))
        warning, = result["warnings"]
        self.assertIn("Generic PETG @BBL A1", warning)
        self.assertIn('python tools/slicer_presets.py set-filament PETG "My PETG"', warning)
        # Nothing to point out: the same preset is selected, or none of this material, or one for another machine.
        self.filament("Generic PETG @BBL P1S", "PETG", compatible=(P1S,))
        for machine, names in ((A1, ["Generic PETG @BBL A1"]), (A1, ["Generic PLA @BBL A1"]),
                               (P1S, ["Generic PETG @BBL P1S"])):
            with self.subTest(names=names):
                self.conf(machine=machine, filaments=names)
                self.assertFalse([w for w in self.choose(filament="PETG")["warnings"] if "set-filament" in w])

    def test_failed_inference_names_the_selected_one(self):
        self.legacy()
        self.record(PLA="Generic PLA @BBL A1")
        for material in ("PA", "TPU"):  # several candidates; none
            with self.subTest(material=material):
                self.preset("filament", f"My {material}", "user", inherits="", filament_type=[material],
                            compatible_printers=[A1])
                self.conf(filaments=[f"My {material}"])
                result = self.choose(filament=material)
                self.assertEqual(result["status"], "undecided")
                self.assertIn(f'python tools/slicer_presets.py set-filament {material} "My {material}"', result["reason"])

    def test_set_filament_command_reaches_the_model_s_device(self):
        self.write(self.local, {"default_printer": "家用", "printers": {
            "家用": {"model": "bambu-a1"}, "工作室": {"model": "bambu-a1", "slicer_presets": {
                "machine": A1, "process": A1_PROCESS, "filaments": {}}}}})
        self.preset("filament", "My PETG", "user", inherits="", filament_type=["PETG"], compatible_printers=[A1])
        self.conf(filaments=["My PETG"])
        result = self.choose(model_json=self.model({}, printer_profile="工作室"), filament="PETG")
        warning, = result["warnings"]
        self.assertIn('set-filament PETG "My PETG" --model models/part', warning)

    def test_only_this_material_is_compared_with_the_record(self):
        self.legacy()
        self.record(PLA="Generic PLA @BBL A1", PETG="Generic PETG @BBL A1")
        self.conf(filaments=["Generic PLA @BBL A1", "Generic PETG HF @BBL A1"])
        self.assertEqual(self.choose(filament="PLA")["warnings"], [])
        self.assertTrue(any("與工作室紀錄不同" in w for w in self.choose(filament="PETG")["warnings"]))
        # The machine and the process are compared whatever the material.
        self.conf(process="0.20mm Standard @BBL P1S")
        self.assertTrue(any("與工作室紀錄不同" in w for w in self.choose(filament="PLA")["warnings"]))

    # -- layer height for the printability check --------------------------

    def layer(self, model_json=None, **kwargs):
        kwargs.setdefault("dirs", self.dirs)
        return sp.check_layer_height(self.config, model_json, self.root, **kwargs)

    def layer_model(self, overrides=None, slicer_overrides=None, printer_profile=None):
        model = self.model(overrides or {}, printer_profile)
        if slicer_overrides is not None:
            data = json.loads(model.read_text(encoding="utf-8"))
            data["slicer_overrides"] = slicer_overrides
            self.write(model, data)
        return model

    def project(self, model, name, layer="0.16"):
        path = model.parent / "releases" / "r001" / "bambu" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with ZipFile(path, "w") as z:
            z.writestr("Metadata/project_settings.config", json.dumps(
                {"printer_model": "Bambu Lab A1", "nozzle_diameter": ["0.4"], "layer_height": layer}))
        return path

    def test_layer_from_factory_preset_never_writes(self):
        self.legacy()
        self.conf()
        before = self.local.read_bytes()
        result = self.layer()
        self.assertEqual((result["mm"], result["origin"]), (0.2, "preset"))
        self.assertEqual(result["source"], f"列印設定檔 {A1_PROCESS}（{sp.CURRENT}）")
        self.assertIsNone(result["note"])
        self.assertNotIn("warnings", result)
        self.assertEqual(self.local.read_bytes(), before)
        self.write(self.studio / "BambuStudio.conf", "")
        self.assertEqual(self.layer()["source"], f"列印設定檔 {A1_PROCESS}（{sp.FACTORY}）")
        self.assertEqual(self.local.read_bytes(), before)

    def test_layer_from_recorded_process_preset(self):
        self.preset("process", "Fine", inherits="fdm_process_common", layer_height="0.12")
        self.legacy()
        data = self.stored()
        data["slicer_presets"] = {"machine": A1, "process": "Fine", "filaments": {}}
        self.write(self.local, data)
        result = self.layer()
        self.assertEqual((result["mm"], result["source"]), (0.12, f"列印設定檔 Fine（{sp.RECORD}）"))

    def test_layer_order(self):
        self.legacy()
        model = self.layer_model()
        self.project(model, "a1.3mf")
        result = self.layer(model)
        self.assertEqual((result["mm"], result["origin"], result["source"]),
                         (0.16, "project", "專案檔 releases/r001/bambu/a1.3mf"))
        self.assertEqual(self.layer(model, no_project=True)["origin"], "preset")
        model = self.layer_model({"layer_height_mm": 0.24})
        result = self.layer(model)
        self.assertEqual((result["mm"], result["origin"], result["source"]),
                         (0.24, "setting", "models/part/model.json"))
        model = self.layer_model({"layer_height_mm": 0.24}, {"layer_height": "0.08"})
        result = self.layer(model)
        self.assertEqual((result["mm"], result["origin"]), (0.08, "slicer_override"))
        self.assertIn("slicer_overrides.layer_height", result["source"])
        self.assertIn("models/part/model.json", result["source"])
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("slicer_overrides", result["warnings"][0])
        model = self.layer_model({"layer_height_mm": 0.08}, {"layer_height": 0.08})
        self.assertNotIn("warnings", self.layer(model))
        model = self.layer_model({}, ["layer_height", 0.08])  # unusable shape: skipped here
        self.assertEqual(self.layer(model)["origin"], "project")

    def test_layer_unknown_with_reason(self):
        self.legacy()
        model = self.layer_model()
        self.project(model, "a.3mf")
        self.project(model, "b.3mf")
        result = self.layer(model)
        self.assertIsNone(result["mm"])
        self.assertIsNone(result["origin"])
        self.assertIn("選定專案檔後", result["note"])
        self.assertEqual(self.layer(model, project="releases/r001/bambu/b.3mf")["origin"], "project")

        empty = {"config": None, "install": None, "executable": None}
        result = self.layer(dirs=empty)
        self.assertIsNone(result["mm"])
        self.assertIn("設定資料夾", result["note"])

        data = self.stored()
        data["slicer_presets"] = {"machine": A1, "process": "Gone preset", "filaments": {}}
        self.write(self.local, data)
        result = self.layer()
        self.assertIsNone(result["mm"])
        self.assertIn("Gone preset", result["note"])

    def test_layer_unreadable_project_falls_through_with_note(self):
        self.legacy()
        model = self.layer_model()
        self.write(model.parent / "releases" / "r001" / "bambu" / "broken.3mf", "not a zip")
        result = self.layer(model)
        self.assertEqual((result["mm"], result["origin"]), (0.2, "preset"))
        self.assertIn("broken.3mf", result["note"])

    def test_layer_temporary_device_skips_presets(self):
        self.write(self.local, {"default_printer": "家用", "printers": {
            "家用": {"model": "bambu-a1"}, "工作室": {"model": "bambu-a1"}}})
        model = self.layer_model(printer_profile="家用")
        self.assertEqual(self.layer(model, device_name="家用")["origin"], "preset")
        result = self.layer(model, device_name="工作室")
        self.assertIsNone(result["mm"])
        self.assertIn("工作室", result["note"])
        self.project(model, "a1.3mf")
        self.assertEqual(self.layer(model, device_name="工作室")["origin"], "project")

    def test_invalid_record_is_an_error(self):
        self.legacy()
        data = self.stored()
        data["slicer_presets"] = {"machine": A1, "filaments": ["PLA"]}
        self.write(self.local, data)
        with self.assertRaisesRegex(sp.SettingsError, "filaments"):
            self.choose()

    def test_layer_is_not_taken_from_a_withdrawn_release_s_project(self):
        self.legacy()
        model = self.layer_model()
        data = json.loads(model.read_text(encoding="utf-8"))
        data["release_status"] = {"r001": {"status": "withdrawn", "reason": "裝不上", "date": "2026-12-12"}}
        self.write(model, data)
        self.project(model, "a1.3mf")
        layer = self.layer(model)
        self.assertEqual((layer["mm"], layer["origin"]), (0.2, "preset"))
        self.assertEqual(layer["warnings"],
                         ["略過作廢版本 r001（2026-12-12 作廢：裝不上）的切片專案 1 個，沒有其他版本存有專案。"])
        # Named by hand it is used, and said.
        layer = self.layer(model, project="releases/r001/bambu/a1.3mf")
        self.assertEqual((layer["mm"], layer["origin"]), (0.16, "project"))
        self.assertEqual(layer["warnings"], ["指定的切片專案屬於作廢版本 r001（2026-12-12 作廢：裝不上），仍照指定使用。"])
        self.assertNotIn("warnings", self.layer(model, no_project=True))


if __name__ == "__main__":
    unittest.main()
