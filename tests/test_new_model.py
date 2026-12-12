"""Tests for tools/new_model.py, run against a temporary copy of the repo.

new_model.py finds the workshop root from its own location, so each test copies
tools/ and templates/ into a temporary folder and runs the copy as a subprocess.
Nothing is written to the real models/ folder.
"""

import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from xml.sax.saxutils import escape, quoteattr
import zipfile


REPO = Path(__file__).resolve().parents[1]
TEMPLATE_FILES = ("brief.md", "model.json", "print-log.md")
MODEL_FOLDERS = ("references", "src", "work", "releases")
INVALID_IDS = ("1abc", "Zz", "a_b", "con")
REMIX_HEADINGS = ("## 來源與授權", "## 原件基線", "## 保持不變的特徵", "## 這次的變更")
STEP_BYTES = b"ISO-10303-21;\nHEADER;\nENDSEC;\n"
UPSTREAM_KEYS = ["url", "title", "author", "license", "retrieved", "route", "files"]
MAKERWORLD_METADATA = {
    "Application": "BambuStudio-01.10.01.50",
    "CopyRight": '"[]"',
    "Description": "&lt;p&gt;This is a gadget ...&lt;/p&gt;",
    "DesignModelId": "US6ea53277ae1d80",
    "DesignProfileId": "78051305",
    "Designer": "Factory_LNG",
    "License": "Standard Digital File License",
    "Origin": "original",
    "ProfileTitle": "0.2mm layer, 2 walls, 15% infill",
    "Title": "Camera Rig for Sony ZV1",
}
PLAIN_BAMBU_METADATA = {name: "" for name in ("Title", "Designer", "License", "Origin", "DesignModelId")}
PLAIN_BAMBU_METADATA["Application"] = "BambuStudio-01.10.01.50"


def make_3mf(metadata):
    """Return the bytes of a minimal 3MF whose model carries the given metadata."""
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="millimeter">']
    for name, value in metadata.items():
        lines.append(f" <metadata name={quoteattr(name)}>{escape(value)}</metadata>")
    lines += [" <resources/>", " <build/>", "</model>"]
    content_types = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
                     '</Types>')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("3D/3dmodel.model", "\n".join(lines).encode("utf-8"))
    return buffer.getvalue()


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
        self.assertEqual(data["print_requirements"], {"supports": None})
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

    def upstream_of(self, model_id):
        return json.loads((self.models / model_id / "model.json").read_text(encoding="utf-8"))["upstream"]

    def assert_details(self, upstream, url, title, author, license):
        self.assertEqual((upstream["url"], upstream["title"], upstream["author"], upstream["license"]),
                         (url, title, author, license))

    def test_step_source_has_no_3mf_details(self):
        source = self.write_download("hook.step", STEP_BYTES)
        result = self.run_tool("cable-hook", "理線掛勾", "--from", str(source))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.upstream_of("cable-hook")), UPSTREAM_KEYS)
        self.assertNotIn(" from ", result.stdout)

    def test_3mf_details_fill_upstream(self):
        data = make_3mf(MAKERWORLD_METADATA)
        source = self.write_download("CameraRig.3mf", data)
        result = self.run_tool("camera-rig", "相機握把", "--from", str(source))
        self.assertEqual(result.returncode, 0, result.stderr)
        copied = self.models / "camera-rig" / "references" / "vendor" / "CameraRig.3mf"
        self.assertEqual(copied.read_bytes(), data)
        digest = hashlib.sha256(data).hexdigest()
        upstream = self.upstream_of("camera-rig")
        self.assertEqual(list(upstream), UPSTREAM_KEYS[:4] + ["design_model_id"] + UPSTREAM_KEYS[4:])
        self.assert_details(upstream, "", "Camera Rig for Sony ZV1", "Factory_LNG", "Standard Digital File License")
        self.assertEqual(upstream["design_model_id"], "US6ea53277ae1d80")
        self.assertEqual(upstream["route"], "")
        self.assertEqual(upstream["files"],
                         [{"path": "references/vendor/CameraRig.3mf", "sha256": digest, "units": ""}])
        self.assertEqual(result.stdout.splitlines(), [
            "Created models/camera-rig",
            f"  references/vendor/CameraRig.3mf  sha256 {digest}",
            "  title from CameraRig.3mf: Camera Rig for Sony ZV1",
            "  author from CameraRig.3mf: Factory_LNG",
            "  license from CameraRig.3mf: Standard Digital File License",
            "  design_model_id from CameraRig.3mf: US6ea53277ae1d80",
        ])
        self.assertEqual([p.name for p in self.models.glob(".new-*")], [])

    def test_3mf_chinese_title_and_web_origin(self):
        metadata = dict(MAKERWORLD_METADATA, Title="  桌邊理線夾  ", Origin="https://example.com/models/1")
        source = self.write_download("clip.3mf", make_3mf(metadata))
        result = self.run_tool("cable-clip", "理線夾", "--from", str(source))
        self.assertEqual(result.returncode, 0, result.stderr)
        raw = (self.models / "cable-clip" / "model.json").read_bytes()
        self.assertIn("桌邊理線夾".encode("utf-8"), raw)
        upstream = json.loads(raw.decode("utf-8"))["upstream"]
        self.assertEqual(upstream["title"], "桌邊理線夾")
        self.assertEqual(upstream["url"], "https://example.com/models/1")
        self.assertIn("  title from clip.3mf: 桌邊理線夾", result.stdout)
        self.assertIn("  url from clip.3mf: https://example.com/models/1", result.stdout)

    def test_command_line_details_win_over_3mf(self):
        metadata = dict(MAKERWORLD_METADATA, Origin="https://example.com/models/1")
        source = self.write_download("CameraRig.3mf", make_3mf(metadata))
        result = self.run_tool("camera-rig", "相機握把", "--from", str(source),
                               "--source-url", "https://makerworld.com/x", "--source-title", "我的標題",
                               "--author", "someone", "--license", "CC BY 4.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        upstream = self.upstream_of("camera-rig")
        self.assert_details(upstream, "https://makerworld.com/x", "我的標題", "someone", "CC BY 4.0")
        self.assertEqual(upstream["design_model_id"], "US6ea53277ae1d80")
        for key in ("url", "title", "author", "license"):
            self.assertNotIn(f"  {key} from ", result.stdout)
        self.assertIn("  design_model_id from CameraRig.3mf: US6ea53277ae1d80", result.stdout)

    def test_plain_bambu_3mf_leaves_details_empty(self):
        source = self.write_download("part.3mf", make_3mf(PLAIN_BAMBU_METADATA))
        result = self.run_tool("plain-part", "零件", "--from", str(source))
        self.assertEqual(result.returncode, 0, result.stderr)
        upstream = self.upstream_of("plain-part")
        self.assertEqual(list(upstream), UPSTREAM_KEYS)
        self.assert_details(upstream, "", "", "", "")
        self.assertNotIn(" from ", result.stdout)
        self.assertNotIn("could not be read", result.stdout)

    def test_several_3mf_agree_or_differ(self):
        first = self.write_download("body.3mf", make_3mf(
            {"Designer": "Factory_LNG", "License": "CC BY 4.0", "Title": "Body"}))
        second = self.write_download("lid.3mf", make_3mf(
            {"Designer": "Factory_LNG", "License": "Standard Digital File License", "Title": " "}))
        result = self.run_tool("camera-rig", "相機握把", "--from", str(first), "--from", str(second))
        self.assertEqual(result.returncode, 0, result.stderr)
        upstream = self.upstream_of("camera-rig")
        self.assert_details(upstream, "", "Body", "Factory_LNG", "")
        self.assertNotIn("design_model_id", upstream)
        self.assertIn("  author from body.3mf, lid.3mf: Factory_LNG", result.stdout)
        self.assertIn("  title from body.3mf: Body", result.stdout)
        self.assertIn("  license differs between the 3MF files; left empty", result.stdout)
        self.assertNotIn("license from", result.stdout)

    def test_unreadable_3mf_is_still_copied(self):
        def zip_of(entries):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                for entry, text in entries.items():
                    archive.writestr(entry, text)
            return buffer.getvalue()

        cases = {
            "not-zip.3mf": b"solid not a zip\n",
            "no-model.3mf": zip_of({"[Content_Types].xml": "<Types/>"}),
            "bad-xml.3mf": zip_of({"3D/3dmodel.model": "<model><metadata name='Title'>x</model"}),
        }
        for index, (name, data) in enumerate(cases.items()):
            with self.subTest(name=name):
                model_id = f"broken-{index}"
                source = self.write_download(name, data)
                result = self.run_tool(model_id, "壞檔", "--from", str(source))
                self.assertEqual(result.returncode, 0, result.stderr)
                copied = self.models / model_id / "references" / "vendor" / name
                self.assertEqual(copied.read_bytes(), data)
                upstream = self.upstream_of(model_id)
                self.assertEqual(upstream["files"][0]["sha256"], hashlib.sha256(data).hexdigest())
                self.assertEqual(list(upstream), UPSTREAM_KEYS)
                self.assert_details(upstream, "", "", "", "")
                self.assertEqual(result.stdout.count(f"  {name}: source details could not be read"), 1)


if __name__ == "__main__":
    unittest.main()
