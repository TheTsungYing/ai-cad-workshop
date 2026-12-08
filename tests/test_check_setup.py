"""Exercise the local smoke check with a subprocess standing in for cad run."""

import io
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from check_setup import run_step_check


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
