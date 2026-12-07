"""Tests for tools/new_model.py, run against a temporary copy of the repo.

new_model.py finds the workshop root from its own location, so each test copies
tools/ and templates/ into a temporary folder and runs the copy as a subprocess.
Nothing is written to the real models/ folder.
"""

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


if __name__ == "__main__":
    unittest.main()
