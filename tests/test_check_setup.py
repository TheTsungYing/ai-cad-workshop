"""Exercise the local smoke check with a subprocess standing in for cad run."""

import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import check_setup
from check_setup import run_step_check

# `cad doctor --json` of cad 0.11.22 on Windows (2026-12-13), paths replaced by neutral ones.
DOCTOR = {"ok": True, "version": "0.11.22", "checks": [
    {"name": "python", "status": "info", "detail": "3.12.15 (C:\\tools\\cad\\Scripts\\python.exe)"},
    {"name": "install", "status": "info", "detail": "C:\\tools\\cad (cad 0.11.22, installed by uv)"},
    {"name": "private", "status": "warning",
     "detail": "uv left files in an app's private folder: C:\\app\\Roaming\\uv. Inside that app a new Python "
               "lands there and fails to install. Delete that folder in File Explorer; deleting it from inside "
               "that app does not work."},
    {"name": "kernel", "status": "ok", "detail": "OK — OCP at C:\\cache\\OCP\\__init__.py"},
    {"name": "netgen", "status": "info", "detail": "cad[netgen] 0.11.22, made on first need in C:\\cache\\b7"},
    {"name": "calculix", "status": "ok", "detail": "cad[calculix] 0.11.22 in C:\\cache\\e7"},
    {"name": "update", "status": "info", "detail": "update auto on, plugin update auto off"},
    {"name": "newest", "status": "info",
     "detail": "cad 0.11.25 is the newest release PyPI names (asked 48 minutes ago)"},
    {"name": "attempt", "status": "warning",
     "detail": "0.11.22 to 0.11.25 on 2026-12-12 19:09: failed (uv could not build the newest cad to update to, "
               "and nothing was changed): uv's output names no cause cad knows; cad 0.11.22 runs again",
     "more": ["cad tries again by itself; `cad update` tries now"]},
    {"name": "plugin", "status": "info", "detail": "no record of the plugin being up to date on this computer"},
    {"name": "fix", "status": "warning", "detail": "cad tries again by itself; `cad update` tries now"},
]}


class SmokeCheckTest(unittest.TestCase):
    def run_fixture(self, script):
        with TemporaryDirectory() as tmp, io.TextIOWrapper(io.BytesIO()) as log:
            output = Path(tmp) / "setup.step"
            with patch("sys.stdout", log):
                run_step_check([sys.executable, "-c", script], output)
            return log.buffer.getvalue()

    def test_requires_export_and_readback(self):
        export = "from pathlib import Path; Path('setup.step').write_bytes(b'fixture')"
        marker = "print('STEP OK: 30.000 x 20.000 x 4.000 mm, through bore 6.000 mm, 1 solid')"
        self.assertIn(b"STEP OK:", self.run_fixture(export + "\n" + marker))
        with self.assertRaisesRegex(RuntimeError, "read-back"):
            self.run_fixture(export)
        for script in ("pass", marker, "from pathlib import Path; Path('setup.step').touch()\n" + marker):
            with self.subTest(script=script), self.assertRaisesRegex(RuntimeError, "non-empty"):
                self.run_fixture(script)
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_fixture(export + "\n" + marker + "\nraise SystemExit(1)")


def checks(**changes):
    """The recorded report with some checks replaced (a dict), added (a list) or left out (None)."""
    result = []
    for check in DOCTOR["checks"]:
        change = changes.pop(check["name"], check)
        if change is not None:
            result.extend(change if isinstance(change, list) else [{**check, **change}])
    return result


class CadUpdateTest(unittest.TestCase):
    QUIET = {"private": None, "fix": None, "attempt": {"status": "info", "detail": "none"}}

    def test_this_machine_s_report(self):
        lines = check_setup.update_lines(DOCTOR["checks"], "0.11.22")
        self.assertEqual(lines[0], "Update available: cad 0.11.25 (installed 0.11.22).")
        self.assertTrue(lines[1].startswith("Last cad update attempt: 0.11.22 to 0.11.25 on 2026-12-12 19:09: failed"))
        self.assertTrue(lines[2].startswith("cad doctor: uv left files in an app's private folder: "))
        self.assertEqual(lines[3], "cad doctor suggests: cad tries again by itself; `cad update` tries now")
        self.assertEqual(lines[4:], [check_setup.NEVER_UPDATES])

    def test_up_to_date_and_untroubled_says_nothing(self):
        self.assertEqual(check_setup.update_lines(checks(**self.QUIET), "0.11.25"), [])
        # A cad newer than the one PyPI named when it was last read is not behind either.
        self.assertEqual(check_setup.update_lines(checks(**self.QUIET), "0.12.0"), [])

    def test_newer_release_alone(self):
        self.assertEqual(check_setup.update_lines(checks(**self.QUIET), "0.11.22"),
                         ["Update available: cad 0.11.25 (installed 0.11.22).", check_setup.NEVER_UPDATES])
        # 0.11.9 is older than 0.11.25: versions are compared as numbers, not as text.
        self.assertEqual(check_setup.update_lines(checks(**self.QUIET), "0.11.9")[0],
                         "Update available: cad 0.11.25 (installed 0.11.9).")

    def test_newest_not_known(self):
        for detail in ("PyPI has not been read on this computer yet", "unknown (OSError: no feed)"):
            with self.subTest(detail):
                lines = check_setup.update_lines(checks(newest={"detail": detail}, **self.QUIET), "0.11.22")
                # Not knowing is said, and is not by itself something to bring to the user.
                self.assertEqual(lines, [f"Newest cad release unknown: {detail}"])
        # A version of this cad that cannot be compared is not guessed at.
        self.assertEqual(check_setup.update_lines(checks(**self.QUIET), "dev"),
                         ["Newest cad release unknown: cad 0.11.25 is the newest release PyPI names "
                          "(asked 48 minutes ago)"])
        self.assertEqual(check_setup.update_lines(checks(newest=None, **self.QUIET), "0.11.22"), [])

    def test_failed_attempt_private_folders_and_fix_each_count(self):
        quiet = dict(self.QUIET, newest={"detail": "cad 0.11.22 is the newest release PyPI names"})
        lines = check_setup.update_lines(checks(**{**quiet, "attempt": {"status": "failed", "detail": "x: failed"}}),
                                         "0.11.22")
        self.assertEqual(lines, ["Last cad update attempt: x: failed", check_setup.NEVER_UPDATES])
        lines = check_setup.update_lines(checks(**{**quiet, "attempt": {"status": "info", "detail": "a to b: done"}}),
                                         "0.11.22")
        self.assertEqual(lines, [])
        two = [{"name": "private", "status": "warning", "detail": "first"},
               {"name": "private", "status": "warning", "detail": "second"}]
        lines = check_setup.update_lines(checks(**{**quiet, "private": two}), "0.11.22")
        self.assertEqual(lines, ["cad doctor: first", "cad doctor: second", check_setup.NEVER_UPDATES])
        lines = check_setup.update_lines(checks(**{**quiet, "fix": {"detail": "reinstall"}}), "0.11.22")
        self.assertEqual(lines, ["cad doctor suggests: reinstall", check_setup.NEVER_UPDATES])

    def report(self, stdout="", returncode=0, error=None):
        def run(argv, **kwargs):
            self.assertEqual(argv, ["cad-exe", "doctor", "--json"])
            self.assertEqual(kwargs["timeout"], check_setup.DOCTOR_TIMEOUT)
            if error:
                raise error
            return subprocess.CompletedProcess(argv, returncode, stdout=stdout, stderr="")
        out = io.StringIO()
        with patch.object(check_setup.subprocess, "run", run), contextlib.redirect_stdout(out):
            check_setup.report_cad_updates("cad-exe", "0.11.22")
        return out.getvalue().splitlines()

    def test_report_is_read_whatever_the_exit_status(self):
        for code in (0, 1):
            with self.subTest(code):
                lines = self.report(json.dumps(DOCTOR), returncode=code)
                self.assertEqual(lines[0], "Update available: cad 0.11.25 (installed 0.11.22).")
                self.assertEqual(len(lines), 5)

    def test_no_report_is_said_and_never_raises(self):
        for kwargs, why in (
                ({"stdout": "usage: cad doctor [-h]", "returncode": 2}, "exit code 2, no JSON report"),
                ({"stdout": "", "returncode": 1}, "exit code 1, no JSON report"),
                ({"stdout": "[]"}, "exit code 0, no JSON report"),
                ({"stdout": json.dumps({"ok": True, "checks": "none"})}, "exit code 0, no JSON report"),
                ({"error": subprocess.TimeoutExpired(["cad"], 60)}, "no answer in 60 s"),
                ({"error": OSError("cannot run cad")}, "cannot run cad")):
            with self.subTest(why):
                self.assertEqual(self.report(**kwargs),
                                 [f"cad doctor --json gave no report ({why}); update status unknown."])
        # Entries of an unexpected shape are passed over, the rest is still read.
        odd = {"checks": ["text", {"name": "newest", "detail": 5},
                          {"name": "newest", "detail": "cad 0.11.23 is the newest release PyPI names"}]}
        self.assertEqual(self.report(json.dumps(odd)),
                         ["Update available: cad 0.11.23 (installed 0.11.22).", check_setup.NEVER_UPDATES])

    def test_main_exit_status_does_not_depend_on_the_update_notes(self):
        def run(argv, **kwargs):
            if argv[1:] == ["--version"]:
                return subprocess.CompletedProcess(argv, 0, stdout="cad 0.11.22\n", stderr="")
            return subprocess.CompletedProcess(argv, 1, stdout=json.dumps(DOCTOR), stderr="")
        out = io.StringIO()
        with patch.object(check_setup.subprocess, "run", run), patch.object(check_setup.shutil, "which",
                lambda name: "cad-exe" if name == "cad" else None), patch.object(sys, "argv", ["check_setup.py"]), \
                contextlib.redirect_stdout(out):
            self.assertEqual(check_setup.main(), 0)
        text = out.getvalue()
        self.assertIn("cad 0.11.22\n", text)
        self.assertIn("Update available: cad 0.11.25 (installed 0.11.22).\n", text)
        self.assertNotIn("Setup incomplete", text)


if __name__ == "__main__":
    unittest.main()
