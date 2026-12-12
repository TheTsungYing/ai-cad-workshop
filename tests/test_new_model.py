"""Tests for tools/new_model.py, run against a temporary copy of the repo.

new_model.py finds the workshop root from its own location, so each test copies
tools/ and templates/ into a temporary folder and runs the copy as a subprocess.
Nothing is written to the real models/ folder.
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest


REPO = Path(__file__).resolve().parents[1]
TEMPLATE_FILES = ("brief.md", "model.json", "print-log.md")
MODEL_FOLDERS = ("references", "src", "work", "releases")
INVALID_IDS = ("1abc", "Zz", "a_b", "con")
REMIX_HEADINGS = ("## 來源與授權", "## 原件基線", "## 保持不變的特徵", "## 這次的變更")
STEP_BYTES = b"ISO-10303-21;\nHEADER;\nENDSEC;\n"


class NewModelTest(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory(prefix="new-model-test-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        shutil.copytree(REPO / "tools", self.root / "tools",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(REPO / "templates", self.root / "templates")
        self.models = self.root / "models"

    def run_tool(self, *args):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        return subprocess.run(
            [sys.executable, str(self.root / "tools" / "new_model.py"), *args],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)

    def assert_rejected(self, result, message):
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(message, result.stderr)

    def model_folders(self):
        if not self.models.exists():
            return []
        return sorted(p.name for p in self.models.iterdir() if not p.name.startswith(".new-"))

    def test_creates_model_with_chinese_name(self):
        result = self.run_tool("desk-cable-clip", "  桌邊理線夾  ")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Created models/desk-cable-clip", result.stdout)
        target = self.models / "desk-cable-clip"
        for name in TEMPLATE_FILES:
            self.assertTrue((target / name).is_file(), name)
        for name in MODEL_FOLDERS:
            self.assertTrue((target / name).is_dir(), name)
        raw = (target / "model.json").read_bytes()
        self.assertIn("桌邊理線夾".encode("utf-8"), raw)  # stored as UTF-8, not \u escapes
        data = json.loads(raw.decode("utf-8"))
        self.assertEqual(data["name"], "桌邊理線夾")
        template = json.loads((REPO / "templates" / "model" / "model.json").read_text(encoding="utf-8"))
        self.assertEqual(set(data), set(template))
        self.assertEqual([p.name for p in self.models.glob(".new-*")], [])

    def test_rejects_invalid_ids(self):
        for model_id in INVALID_IDS:
            with self.subTest(model_id=model_id):
                result = self.run_tool(model_id, "名稱")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("error:", result.stderr)
                self.assertEqual(self.model_folders(), [])

    def test_rejects_windows_reserved_name(self):
        self.assert_rejected(self.run_tool("con", "名稱"), "valid on Windows")

    def test_rejects_existing_id(self):
        self.assertEqual(self.run_tool("box", "盒子").returncode, 0)
        brief = self.models / "box" / "brief.md"
        brief.write_text("kept", encoding="utf-8")
        self.assert_rejected(self.run_tool("box", "另一個盒子"), "Model already exists")
        self.assertEqual(brief.read_text(encoding="utf-8"), "kept")
        self.assertEqual(json.loads((self.models / "box" / "model.json").read_text(encoding="utf-8"))["name"], "盒子")

    def test_rejects_empty_name(self):
        for name in ("", "   "):
            with self.subTest(name=repr(name)):
                self.assert_rejected(self.run_tool("box", name), "display name is required")
                self.assertEqual(self.model_folders(), [])

    def test_removes_only_stale_staging(self):
        self.models.mkdir()
        stale = self.models / ".new-stale"
        fresh = self.models / ".new-fresh"
        for folder in (stale, fresh):
            (folder / "half-done").mkdir(parents=True)
        # The tool removes .new-* folders older than STALE_STAGING_SECONDS (10 minutes).
        old = time.time() - 11 * 60
        os.utime(stale, (old, old))
        recent = time.time() - 60
        os.utime(fresh, (recent, recent))
        result = self.run_tool("box", "盒子")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(stale.exists())
        self.assertTrue((fresh / "half-done").is_dir())
        self.assertEqual(self.model_folders(), ["box"])

    def write_download(self, relative, data):
        """Create a fake downloaded file outside models/ and return its absolute path."""
        path = self.root / "downloads" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_creates_model_from_step(self):
        source = self.write_download("hook.step", STEP_BYTES)
        result = self.run_tool("cable-hook", "理線掛勾", "--from", str(source),
                               "--source-url", " https://example.com/hook ",
                               "--source-title", "理線掛勾原件", "--author", "someone",
                               "--license", "CC BY 4.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        target = self.models / "cable-hook"
        copied = target / "references" / "vendor" / "hook.step"
        self.assertEqual(copied.read_bytes(), STEP_BYTES)
        raw = (target / "model.json").read_bytes()
        self.assertIn("理線掛勾原件".encode("utf-8"), raw)
        data = json.loads(raw.decode("utf-8"))
        self.assertIn("print_overrides", data)
        self.assertIn("parameters_mm", data)
        upstream = data["upstream"]
        digest = hashlib.sha256(STEP_BYTES).hexdigest()
        self.assertEqual(upstream["files"],
                         [{"path": "references/vendor/hook.step", "sha256": digest, "units": ""}])
        self.assertEqual(upstream["route"], "solid-edit")
        self.assertRegex(upstream["retrieved"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(upstream["url"], "https://example.com/hook")
        self.assertEqual(upstream["title"], "理線掛勾原件")
        self.assertEqual(upstream["author"], "someone")
        self.assertEqual(upstream["license"], "CC BY 4.0")
        self.assertIn("Created models/cable-hook", result.stdout)
        self.assertIn(f"  references/vendor/hook.step  sha256 {digest}", result.stdout)
        self.assertEqual([p.name for p in self.models.glob(".new-*")], [])

    def test_creates_model_from_step_and_mesh(self):
        step = self.write_download("Body.STEP", STEP_BYTES)
        mesh_bytes = b"solid hook\nendsolid hook\n"
        mesh = self.write_download("hook.stl", mesh_bytes)
        result = self.run_tool("cable-hook", "理線掛勾", "--from", str(step), "--from", str(mesh))
        self.assertEqual(result.returncode, 0, result.stderr)
        vendor = self.models / "cable-hook" / "references" / "vendor"
        self.assertEqual((vendor / "Body.STEP").read_bytes(), STEP_BYTES)
        self.assertEqual((vendor / "hook.stl").read_bytes(), mesh_bytes)
        upstream = json.loads((self.models / "cable-hook" / "model.json").read_text(encoding="utf-8"))["upstream"]
        self.assertEqual([f["path"] for f in upstream["files"]],
                         ["references/vendor/Body.STEP", "references/vendor/hook.stl"])
        self.assertEqual([f["sha256"] for f in upstream["files"]],
                         [hashlib.sha256(STEP_BYTES).hexdigest(), hashlib.sha256(mesh_bytes).hexdigest()])
        self.assertEqual(upstream["route"], "")
        self.assertEqual((upstream["url"], upstream["title"], upstream["author"], upstream["license"]),
                         ("", "", "", ""))

    def test_remix_brief_sections(self):
        source = self.write_download("hook.step", STEP_BYTES)
        self.assertEqual(self.run_tool("cable-hook", "理線掛勾", "--from", str(source)).returncode, 0)
        self.assertEqual(self.run_tool("plain-box", "盒子").returncode, 0)
        template = (REPO / "templates" / "model" / "brief.md").read_text(encoding="utf-8")
        brief = (self.models / "cable-hook" / "brief.md").read_text(encoding="utf-8")
        acceptance = brief.index("## 驗收條件")
        for heading in REMIX_HEADINGS:
            self.assertEqual(brief.count(heading), 1, heading)
            self.assertLess(brief.index(heading), acceptance, heading)
        for line in template.splitlines():
            if line.startswith("#"):
                self.assertEqual(brief.splitlines().count(line), 1, line)
        self.assertNotIn("\n\n\n", brief)  # one blank line between sections
        self.assertTrue(brief.endswith("\n") and not brief.endswith("\n\n"))
        plain = (self.models / "plain-box" / "brief.md").read_text(encoding="utf-8")
        self.assertEqual(plain, template)
        for heading in REMIX_HEADINGS:
            self.assertNotIn(heading, plain)
        self.assertNotIn("upstream", json.loads((self.models / "plain-box" / "model.json").read_text(encoding="utf-8")))

    def test_rejects_missing_source(self):
        missing = self.root / "downloads" / "missing.step"
        self.assert_rejected(self.run_tool("cable-hook", "理線掛勾", "--from", str(missing)),
                             "Source file not found")
        self.assertEqual(self.model_folders(), [])

    def test_rejects_unsupported_source(self):
        source = self.write_download("hook.obj", b"v 0 0 0\n")
        result = self.run_tool("cable-hook", "理線掛勾", "--from", str(source))
        self.assert_rejected(result, "Unsupported source file")
        for suffix in (".step", ".stp", ".stl", ".3mf"):
            self.assertIn(suffix, result.stderr)
        self.assertEqual(self.model_folders(), [])

    def test_rejects_duplicate_source_names(self):
        first = self.write_download("a/hook.step", STEP_BYTES)
        second = self.write_download("b/HOOK.step", STEP_BYTES)
        self.assert_rejected(self.run_tool("cable-hook", "理線掛勾", "--from", str(first), "--from", str(second)),
                             "same file name")
        self.assertEqual(self.model_folders(), [])

    def test_rejects_source_details_without_from(self):
        for option in ("--source-url", "--source-title", "--author", "--license"):
            with self.subTest(option=option):
                self.assert_rejected(self.run_tool("cable-hook", "理線掛勾", option, "x"), "need --from")
                self.assertEqual(self.model_folders(), [])

    def test_accepts_relative_source_path(self):
        self.write_download("hook.stp", STEP_BYTES)
        result = self.run_tool("cable-hook", "理線掛勾", "--from", "downloads/hook.stp")
        self.assertEqual(result.returncode, 0, result.stderr)
        copied = self.models / "cable-hook" / "references" / "vendor" / "hook.stp"
        self.assertEqual(copied.read_bytes(), STEP_BYTES)


if __name__ == "__main__":
    unittest.main()
