"""Tests for tools/releases.py; every case uses its own temporary workshop layout."""

import contextlib
from datetime import date
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import releases as rel

ROOT = Path(__file__).resolve().parents[1]
RECORD = {"status": "withdrawn", "reason": "裝不上相機", "date": "2026-12-12"}
TABLE = "# 交付紀錄 r001\n\n| 項目 | 內容 |\n| --- | --- |\n| 模型 | `grip` |\n| 版本 | r001 |\n\n## 進度\n\n內容\n"
WITH_ROW = TABLE.replace("| --- | --- |\n", "| --- | --- |\n| 狀態 | 有效 |\n")


class ReleasesCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.model_dir = self.root / "models" / "grip"
        self.model_json = self.model_dir / "model.json"
        self.save({"name": "握把", "parameters_mm": {"a": 1}, "print_overrides": {}})

    def tearDown(self):
        self._tmp.cleanup()

    def save(self, data):
        self.model_dir.mkdir(parents=True, exist_ok=True)
        self.model_json.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def data(self):
        return json.loads(self.model_json.read_text(encoding="utf-8"))

    def release(self, name, text=TABLE, newline="\n"):
        folder = self.model_dir / "releases" / name
        folder.mkdir(parents=True, exist_ok=True)
        if text is not None:
            (folder / "release.md").write_bytes(text.replace("\n", newline).encode("utf-8"))
        return folder

    def notes(self, name):
        return (self.model_dir / "releases" / name / "release.md").read_bytes().decode("utf-8")

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rel.main(list(argv), root=self.root)
        return code, out.getvalue(), err.getvalue()


class StatusTest(ReleasesCase):
    def test_no_field_and_empty_field_mean_every_release_is_valid(self):
        self.assertEqual(rel.read_status(self.model_json, self.root), {})
        self.save({"name": "x", "release_status": {}})
        self.assertEqual(rel.read_status(self.model_json, self.root), {})
        self.save({"name": "x", "release_status": None})
        self.assertEqual(rel.read_status(self.model_json, self.root), {})
        self.assertEqual(rel.model_status(self.root / "models" / "nothing-here"), {})

    def test_a_valid_record_is_returned(self):
        record = {**RECORD, "superseded_by": "r002"}
        self.save({"name": "x", "release_status": {"r001": record}})
        self.assertEqual(rel.read_status(self.model_json, self.root), {"r001": record})
        self.assertEqual(rel.describe("r001", record), "r001（2026-12-12 作廢：裝不上相機；取代版本 r002）")
        self.assertEqual(rel.describe("r001", RECORD), "r001（2026-12-12 作廢：裝不上相機）")

    def test_malformed_records_name_the_file_and_the_field(self):
        bad = {
            "not an object": ["r001"],
            "key is not a release": {"v1": RECORD},
            "short key is still a release name but r01x is not": {"r01x": RECORD},
            "record is not an object": {"r001": "withdrawn"},
            "status": {"r001": {**RECORD, "status": "obsolete"}},
            "missing status": {"r001": {"reason": "x", "date": "2026-12-12"}},
            "missing reason": {"r001": {"status": "withdrawn", "date": "2026-12-12"}},
            "empty reason": {"r001": {**RECORD, "reason": "  "}},
            "two-line reason": {"r001": {**RECORD, "reason": "a\nb"}},
            "missing date": {"r001": {"status": "withdrawn", "reason": "x"}},
            "date format": {"r001": {**RECORD, "date": "12/12/2026"}},
            "impossible date": {"r001": {**RECORD, "date": "2026-02-30"}},
            "superseded_by format": {"r001": {**RECORD, "superseded_by": "next"}},
            "superseded by itself": {"r001": {**RECORD, "superseded_by": "r001"}},
            "unknown key": {"r001": {**RECORD, "note": "x"}},
        }
        for label, value in bad.items():
            with self.subTest(label):
                self.save({"name": "x", "release_status": value})
                with self.assertRaisesRegex(rel.SettingsError, r"models/grip/model\.json: release_status"):
                    rel.read_status(self.model_json, self.root)

    def test_a_recorded_release_without_a_folder_is_a_reminder(self):
        self.release("r001")
        status = {"r001": RECORD, "r01": RECORD}
        self.assertEqual(rel.missing_notes(self.model_dir, status),
                         ["release_status 記了 r01，但 releases/r01/ 不存在。"])

    def test_release_of_and_input_note(self):
        folder = self.release("r001")
        self.release("r002")
        status = {"r001": RECORD}
        self.assertEqual(rel.release_of(folder / "bambu" / "A1.3mf", self.model_dir), "r001")
        self.assertIsNone(rel.release_of(self.model_dir / "work" / "r001" / "part.step", self.model_dir))
        self.assertIsNone(rel.release_of(self.model_dir / "releases" / "notes.txt", self.model_dir))
        self.assertEqual(rel.input_note(folder / "grip_r001.step", self.model_dir, status),
                         "輸入檔 grip_r001.step 在作廢版本 r001（2026-12-12 作廢：裝不上相機）的資料夾內，仍照指定處理。")
        self.assertIsNone(rel.input_note(self.model_dir / "releases" / "r002" / "grip_r002.step",
                                         self.model_dir, status))
        self.assertIsNone(rel.input_note(folder / "grip_r001.step", self.model_dir, {}))

    def test_a_candidate_is_not_a_release(self):
        self.release("r001")
        candidate = self.release("r002-rc1")
        self.assertEqual([folder.name for _, folder in rel.release_folders(self.model_dir)], ["r001"])
        self.assertIsNone(rel.release_of(candidate / "grip_r002-rc1.step", self.model_dir))
        code, out, _ = self.cli("status", "grip")
        self.assertEqual((code, "rc1" in out), (0, False))
        self.assertNotEqual(self.cli("withdraw", "grip", "r002-rc1", "--reason", "x")[0], 0)

    def test_status_command_lists_each_release(self):
        first = self.release("r001")
        self.release("r002")
        self.release("r010", text=None)
        (first / "bambu").mkdir()
        (first / "bambu" / "A1.3mf").write_bytes(b"x")
        (self.model_dir / "releases" / "r002" / "addenda" / "2026-12-13-strength").mkdir(parents=True)
        self.save({"name": "x", "release_status": {"r001": {**RECORD, "superseded_by": "r002"}, "r005": RECORD}})
        code, out, err = self.cli("status", "grip")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines(), [
            "Releases of grip:",
            "  r001  作廢  2026-12-12：裝不上相機；取代版本 r002  [切片專案 1 個]",
            "  r002  有效  [交付後補充：2026-12-13-strength]",
            "  r010  有效",
            "提醒：release_status 記了 r005，但 releases/r005/ 不存在。",
        ])
        code, out, _ = self.cli("status", "grip", "--json")
        doc = json.loads(out)
        self.assertEqual([r["status"] for r in doc["releases"]], ["withdrawn", "valid", "valid"])
        self.assertEqual(doc["releases"][0]["projects"], ["A1.3mf"])

    def test_status_command_fails_on_a_malformed_record(self):
        self.save({"name": "x", "release_status": {"r001": {"status": "gone"}}})
        code, out, err = self.cli("status", "grip")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("release_status.r001.status", err)


class WithdrawTest(ReleasesCase):
    def test_writes_model_json_and_replaces_the_status_row(self):
        self.release("r001", WITH_ROW)
        self.release("r002")
        before = self.notes("r002")
        code, out, err = self.cli("withdraw", "grip", "r001", "--reason", "裝不上相機", "--superseded-by", "r002",
                                  "--date", "2026-12-12")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("已標示作廢：r001（2026-12-12 作廢：裝不上相機；取代版本 r002）", out)
        data = self.data()
        self.assertEqual(list(data), ["name", "parameters_mm", "print_overrides", "release_status"])
        self.assertEqual(data["release_status"], {"r001": {**RECORD, "superseded_by": "r002"}})
        self.assertTrue(self.model_json.read_text(encoding="utf-8").endswith("}\n"))
        row = "| 狀態 | **作廢，請勿列印**（2026-12-12）：裝不上相機。取代版本：r002 |\n"
        self.assertEqual(self.notes("r001"), WITH_ROW.replace("| 狀態 | 有效 |\n", row))
        self.assertEqual(self.notes("r002"), before)

    def test_inserts_the_row_when_the_table_has_none(self):
        # The grip's r001 had a hand-written note above the table; it must stay as it was.
        text = TABLE.replace("# 交付紀錄 r001\n", "# 交付紀錄 r001\n\n> **更正：請勿列印。**\n> 原因在此。\n")
        self.release("r001", text)
        self.cli("withdraw", "grip", "r001", "--reason", "裝不上。", "--date", "2026-12-12")
        row = "| --- | --- |\n| 狀態 | **作廢，請勿列印**（2026-12-12）：裝不上。尚無取代版本 |\n"
        self.assertEqual(self.notes("r001"), text.replace("| --- | --- |\n", row))

    def test_keeps_each_file_s_line_endings(self):
        for newline in ("\n", "\r\n"):
            with self.subTest(newline):
                self.model_json.write_bytes(b'{"name": "x"}' + newline.encode())
                self.release("r001", WITH_ROW, newline="\n" if newline == "\r\n" else "\r\n")
                self.cli("withdraw", "grip", "r001", "--reason", "x", "--date", "2026-12-12")
                raw = self.model_json.read_bytes().decode("utf-8")
                self.assertEqual(raw.count("\r\n"), raw.count("\n") if newline == "\r\n" else 0)
                self.assertEqual(self.cli("restore", "grip", "r001")[0], 0)
        self.release("r001", WITH_ROW, newline="\r\n")
        self.cli("withdraw", "grip", "r001", "--reason", "x", "--date", "2026-12-12")
        text = self.notes("r001")
        self.assertEqual(text.count("\r\n"), text.count("\n"))
        self.assertIn("| 狀態 | **作廢，請勿列印**（2026-12-12）：x。尚無取代版本 |\r\n| 模型 |", text)

    def test_without_a_table_adds_a_quoted_line_and_restore_removes_it(self):
        for text in ("# 交付紀錄 r001\n\n手寫的紀錄，沒有表格。\n\n## 進度\n\n| a | b |\n| --- | --- |\n",
                     "沒有標題也沒有表格。\n"):
            with self.subTest(text):
                self.save({"name": "x"})
                self.release("r001", text)
                self.cli("withdraw", "grip", "r001", "--reason", "尺寸錯誤", "--date", "2026-12-12")
                changed = self.notes("r001")
                self.assertIn("> **作廢，請勿列印**（2026-12-12）：尺寸錯誤。尚無取代版本\n", changed)
                self.assertEqual(changed.replace("> **作廢，請勿列印**（2026-12-12）：尺寸錯誤。尚無取代版本\n", "")
                                 .count("\n"), text.count("\n") + 1)
                # A second run rewrites the same line.
                self.cli("withdraw", "grip", "r001", "--reason", "尺寸錯誤很多")
                self.assertEqual(self.notes("r001").count("**作廢，請勿列印**"), 1)
                self.assertEqual(self.cli("restore", "grip", "r001")[0], 0)
                self.assertEqual(self.notes("r001"), text)

    def test_without_release_md_only_model_json_is_written(self):
        self.release("r001", text=None)
        code, out, _ = self.cli("withdraw", "grip", "r001", "--reason", "x")
        self.assertEqual(code, 0)
        self.assertIn("提醒：releases/r001/release.md 不存在，只記在 model.json。", out)
        self.assertEqual(self.data()["release_status"]["r001"]["date"], date.today().isoformat())

    def test_running_again_updates_and_keeps_the_date(self):
        self.release("r001", WITH_ROW)
        self.release("r002")
        self.cli("withdraw", "grip", "r001", "--reason", "裝不上", "--date", "2026-12-01")
        code, _, _ = self.cli("withdraw", "grip", "r001", "--superseded-by", "r002")
        self.assertEqual(code, 0)
        self.assertEqual(self.data()["release_status"]["r001"],
                         {"status": "withdrawn", "reason": "裝不上", "date": "2026-12-01", "superseded_by": "r002"})
        self.assertIn("（2026-12-01）：裝不上。取代版本：r002 |", self.notes("r001"))
        self.cli("withdraw", "grip", "r001", "--reason", "裝不上相機")
        self.assertEqual(self.data()["release_status"]["r001"],
                         {"status": "withdrawn", "reason": "裝不上相機", "date": "2026-12-01",
                          "superseded_by": "r002"})
        self.assertEqual(self.notes("r001").count("| 狀態 |"), 1)

    def test_a_pipe_in_the_reason_is_escaped_in_the_table_only(self):
        self.release("r001", WITH_ROW)
        self.cli("withdraw", "grip", "r001", "--reason", "孔徑 6|7 mm 弄反", "--date", "2026-12-12")
        self.assertEqual(self.data()["release_status"]["r001"]["reason"], "孔徑 6|7 mm 弄反")
        self.assertIn("：孔徑 6\\|7 mm 弄反。尚無取代版本 |", self.notes("r001"))

    def test_refusals_change_nothing(self):
        self.release("r001", WITH_ROW)
        self.release("r002")
        model_before = self.model_json.read_bytes()
        for argv, message in (
                (("withdraw", "grip", "r009", "--reason", "x"), "找不到版本資料夾"),
                (("withdraw", "grip", "v1", "--reason", "x"), "不是版本名稱"),
                (("withdraw", "grip", "r001"), "需要 --reason"),
                (("withdraw", "grip", "r001", "--reason", " "), "--reason 需要一行"),
                (("withdraw", "grip", "r001", "--reason", "x", "--date", "2026-13-01"), "--date"),
                (("withdraw", "grip", "r001", "--reason", "x", "--superseded-by", "r001"), "自己"),
                (("withdraw", "grip", "r001", "--reason", "x", "--superseded-by", "r007"), "找不到版本資料夾"),
                (("restore", "grip", "r001"), "沒有作廢紀錄"),
                (("status", "nothing"), "unknown model")):
            with self.subTest(argv):
                code, out, err = self.cli(*argv)
                self.assertEqual((code, out), (1, ""))
                self.assertIn(message, err)
                self.assertEqual(self.model_json.read_bytes(), model_before)
                self.assertEqual(self.notes("r001"), WITH_ROW)

    def test_a_successor_that_is_withdrawn_too_is_a_reminder(self):
        self.release("r001")
        self.release("r002")
        self.cli("withdraw", "grip", "r002", "--reason", "也不行", "--date", "2026-12-13")
        code, out, _ = self.cli("withdraw", "grip", "r001", "--reason", "x", "--superseded-by", "r002")
        self.assertEqual(code, 0)
        self.assertIn("提醒：取代版本 r002（2026-12-13 作廢：也不行）本身也已作廢。", out)

    def test_nothing_is_half_written_when_a_file_cannot_be_replaced(self):
        self.release("r001", WITH_ROW)
        model_before = self.model_json.read_bytes()
        real = rel.NamedTemporaryFile
        calls = []

        def second_fails(*args, **kwargs):
            # model.json is staged first; the failure comes while staging release.md.
            calls.append(kwargs.get("dir"))
            if len(calls) == 2:
                raise PermissionError("cannot stage")
            return real(*args, **kwargs)

        with patch.object(rel, "NamedTemporaryFile", side_effect=second_fails):
            code, _, err = self.cli("withdraw", "grip", "r001", "--reason", "x")
        self.assertEqual(code, 1)
        self.assertIn("cannot stage", err)
        self.assertEqual(self.model_json.read_bytes(), model_before)
        self.assertEqual(self.notes("r001"), WITH_ROW)
        self.assertEqual(sorted(p.name for p in self.model_dir.iterdir()), ["model.json", "releases"])

    def test_restore_puts_both_files_back(self):
        self.release("r001", WITH_ROW)
        self.release("r002")
        model_before = self.model_json.read_bytes()
        self.cli("withdraw", "grip", "r001", "--reason", "x", "--superseded-by", "r002")
        code, out, _ = self.cli("restore", "grip", "r001")
        self.assertEqual(code, 0)
        self.assertIn("已還原：r001 恢復為有效", out)
        self.assertEqual(self.model_json.read_bytes(), model_before)
        self.assertEqual(self.notes("r001"), WITH_ROW)

    def test_restore_keeps_the_other_records(self):
        for name in ("r001", "r002"):
            self.release(name)
        self.cli("withdraw", "grip", "r001", "--reason", "x", "--superseded-by", "r002")
        self.cli("withdraw", "grip", "r002", "--reason", "y")
        code, out, _ = self.cli("restore", "grip", "r002")
        self.assertEqual((code, out), (0, "已還原：r002 恢復為有效\n"))
        self.assertEqual(self.data()["release_status"], {"r001": {**RECORD, "reason": "x",
                                                                  "date": date.today().isoformat(),
                                                                  "superseded_by": "r002"}})
        # A release whose table never had the row keeps a row that says it is valid.
        self.assertIn("| --- | --- |\n| 狀態 | 有效 |\n| 模型 |", self.notes("r002"))


class AddendumTest(ReleasesCase):
    SECTION = ("\n## 交付後補充\n\n交付後才做的檢查或發現，一項一列，只追加。以上各節維持交付時的內容。\n\n"
               "| 日期 | 主題 | 結論 | 資料夾 |\n| --- | --- | --- | --- |\n")

    def row(self, day, topic, title):
        return f"| {day} | {title} | 待填 | [addenda/{day}-{topic}/](addenda/{day}-{topic}/addendum.md) |\n"

    def test_makes_the_folder_and_adds_the_section_to_an_older_release(self):
        self.release("r002")
        code, out, err = self.cli("addendum", "grip", "r002", "strength", "強度初步估算", "--date", "2026-12-13")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("已建立：models/grip/releases/r002/addenda/2026-12-13-strength", out)
        folder = self.model_dir / "releases" / "r002" / "addenda" / "2026-12-13-strength"
        text = (folder / "addendum.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# 交付後補充：強度初步估算\n"))
        self.assertIn("| 模型與版本 | `grip` r002 |", text)
        self.assertIn("| 日期 | 2026-12-13 |", text)
        self.assertNotIn("YYYY-MM-DD", text)
        self.assertEqual(self.notes("r002"),
                         TABLE + self.SECTION + self.row("2026-12-13", "strength", "強度初步估算"))

    def test_adds_a_row_to_the_template_section(self):
        template = (ROOT / "templates" / "release.md").read_text(encoding="utf-8")
        self.assertTrue(template.rstrip().endswith("| --- | --- | --- | --- |"))
        self.release("r001", template)
        self.cli("addendum", "grip", "r001", "strength", "強度初步估算", "--date", "2026-12-13")
        self.cli("addendum", "grip", "r001", "fit-check", "補做干涉 | 檢查", "--date", "2026-12-14")
        self.assertEqual(self.notes("r001"),
                         template + self.row("2026-12-13", "strength", "強度初步估算")
                         + self.row("2026-12-14", "fit-check", "補做干涉 \\| 檢查"))

    def test_the_row_stays_inside_its_section_and_line_endings_are_kept(self):
        text = TABLE + self.SECTION + "\n## 之後另加的一節\n\n| x | y |\n| --- | --- |\n"
        self.release("r001", text, newline="\r\n")
        self.cli("addendum", "grip", "r001", "strength", "強度", "--date", "2026-12-13")
        changed = self.notes("r001")
        self.assertEqual(changed.count("\r\n"), changed.count("\n"))
        expected = text.replace("| --- | --- | --- | --- |\n",
                                "| --- | --- | --- | --- |\n" + self.row("2026-12-13", "strength", "強度"))
        self.assertEqual(changed.replace("\r\n", "\n"), expected)

    def test_a_heading_without_its_table_gets_the_table(self):
        text = TABLE + "\n## 交付後補充\n\n（無）\n\n## 之後\n\n內容\n"
        self.release("r001", text)
        self.cli("addendum", "grip", "r001", "strength", "強度", "--date", "2026-12-13")
        self.assertEqual(self.notes("r001"), text.replace(
            "（無）\n", "（無）\n\n| 日期 | 主題 | 結論 | 資料夾 |\n| --- | --- | --- | --- |\n"
            + self.row("2026-12-13", "strength", "強度")))

    def test_a_file_without_a_final_newline(self):
        self.release("r001", TABLE.rstrip("\n"))
        self.cli("addendum", "grip", "r001", "strength", "強度", "--date", "2026-12-13")
        self.assertEqual(self.notes("r001"), TABLE + self.SECTION + self.row("2026-12-13", "strength", "強度"))

    def test_works_on_a_withdrawn_release_and_defaults_to_today(self):
        self.release("r001")
        self.cli("withdraw", "grip", "r001", "--reason", "x")
        code, _, _ = self.cli("addendum", "grip", "r001", "evidence", "作廢的依據")
        self.assertEqual(code, 0)
        today = date.today().isoformat()
        self.assertTrue((self.model_dir / "releases" / "r001" / "addenda" / f"{today}-evidence").is_dir())
        self.assertIn("**作廢，請勿列印**", self.notes("r001"))

    def test_refusals_change_nothing(self):
        self.release("r001")
        self.cli("addendum", "grip", "r001", "strength", "強度", "--date", "2026-12-13")
        before = self.notes("r001")
        for argv, message in (
                (("addendum", "grip", "r001", "strength", "再一次", "--date", "2026-12-13"), "已存在"),
                (("addendum", "grip", "r001", "Strength", "x"), "小寫英數"),
                (("addendum", "grip", "r001", "a_b", "x"), "小寫英數"),
                (("addendum", "grip", "r001", "fit", " "), "標題"),
                (("addendum", "grip", "r001", "fit", "x", "--date", "13-12-2026"), "--date"),
                (("addendum", "grip", "r007", "fit", "x"), "找不到版本資料夾")):
            with self.subTest(argv):
                code, out, err = self.cli(*argv)
                self.assertEqual((code, out), (1, ""))
                self.assertIn(message, err)
                self.assertEqual(self.notes("r001"), before)
        self.assertEqual([p.name for p in (self.model_dir / "releases" / "r001" / "addenda").iterdir()],
                         ["2026-12-13-strength"])

    def test_without_release_md_the_folder_is_still_made(self):
        self.release("r001", text=None)
        code, out, _ = self.cli("addendum", "grip", "r001", "strength", "強度", "--date", "2026-12-13")
        self.assertEqual(code, 0)
        self.assertIn("提醒：releases/r001/release.md 不存在，沒有登記這一項補充。", out)
        self.assertTrue((self.model_dir / "releases" / "r001" / "addenda" / "2026-12-13-strength"
                         / "addendum.md").is_file())

    def test_the_new_folder_is_removed_when_release_md_cannot_be_written(self):
        self.release("r001")
        before = self.notes("r001")
        with patch.object(rel, "write_all", side_effect=PermissionError("release.md is open elsewhere")):
            code, _, err = self.cli("addendum", "grip", "r001", "strength", "強度", "--date", "2026-12-13")
        self.assertEqual(code, 1)
        self.assertIn("open elsewhere", err)
        self.assertFalse((self.model_dir / "releases" / "r001" / "addenda").exists())
        self.assertEqual(self.notes("r001"), before)


class TemplateTest(unittest.TestCase):
    def test_the_release_template_has_the_status_row_first(self):
        text = (ROOT / "templates" / "release.md").read_text(encoding="utf-8")
        lines = text.splitlines(keepends=True)
        rule, _ = rel.first_table(lines)
        self.assertEqual(lines[rule + 1], rel.VALID_ROW + "\n")
        changed = rel.set_status(text, {**RECORD, "superseded_by": "r002"})
        self.assertEqual(changed, text.replace(
            rel.VALID_ROW, "| 狀態 | **作廢，請勿列印**（2026-12-12）：裝不上相機。取代版本：r002 |"))
        self.assertEqual(rel.set_status(changed, None), text)

    def test_the_addendum_template_has_what_the_command_fills_in(self):
        text = (ROOT / "templates" / "addendum.md").read_text(encoding="utf-8")
        for placeholder in ("<標題>", "`<id>` rNNN", "YYYY-MM-DD"):
            self.assertEqual(text.count(placeholder), 1, placeholder)


if __name__ == "__main__":
    unittest.main()
