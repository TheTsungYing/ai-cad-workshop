"""Check workshop tools. Use --smoke to build, export and read back a test STEP."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


MIN_PYTHON = (3, 10)
REFERENCE_CAD = "0.11.23"


def find_app(command, windows_pattern, mac_path):
    executable = shutil.which(command)
    if executable:
        return executable
    if os.name == "nt":
        programs = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        return next((p for p in sorted(programs.glob(windows_pattern), reverse=True) if p.is_file()), None)
    if sys.platform == "darwin" and Path(mac_path).is_file():
        return mac_path
    return None


def version_tuple(text):
    return tuple(int(part) for part in text.split("."))


def report_cad_version(cad):
    output = subprocess.run([cad, "--version"], check=True, capture_output=True, text=True).stdout.strip()
    print(output, flush=True)
    found = output.split()[-1] if output else ""
    try:
        newer = version_tuple(found) > version_tuple(REFERENCE_CAD)
    except ValueError:
        return
    if found != REFERENCE_CAD:
        print(f"Note: this workshop was verified with cad {REFERENCE_CAD}; found {found} "
              f"({'newer' if newer else 'older'}). The smoke test (--smoke) is the real check.", flush=True)


def server_running(cad):
    result = subprocess.run([cad, "server", "status", "--json"], capture_output=True,
                            encoding="utf-8", errors="replace", timeout=60)
    try:
        status = json.loads(result.stdout)
    except json.JSONDecodeError:
        status = result.stdout.strip()
    if result.returncode == 0:
        if status is None or status == "the cad server is not running":
            return False
        if isinstance(status, dict) and status.get("ok") is True:
            return True
    detail = status.get("error") if isinstance(status, dict) else None
    detail = detail or result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
    raise RuntimeError(f"could not determine cad server status: {detail}")


def run_step_check(command, output):
    """Stream the fixture's output and require both its STEP and its read-back result."""
    verified = False
    with subprocess.Popen(command, cwd=output.parent, stdout=subprocess.PIPE) as process:
        for line in process.stdout:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
            if line.startswith(b"STEP OK: "):
                verified = True
        if process.wait() != 0:
            raise subprocess.CalledProcessError(process.returncode, command)
    if not output.is_file() or output.stat().st_size == 0:
        raise RuntimeError("cad run did not produce a non-empty setup STEP")
    if not verified:
        raise RuntimeError("the setup STEP was exported but the fixture did not report its read-back measurements")


def smoke_test(cad):
    started = not server_running(cad)
    if started:
        print("Starting the cad server for the smoke test", flush=True)
        subprocess.run([cad, "server", "start"], check=True)
    try:
        fixture = Path(__file__).resolve().with_name("setup_plate.py")
        with TemporaryDirectory(prefix="cad-workshop-check-") as folder:
            output = Path(folder) / "setup.step"
            run_step_check([cad, "run", str(fixture), str(output)], output)
    finally:
        if started:
            print("Stopping the cad server started by this check", flush=True)
            subprocess.run([cad, "server", "stop"], check=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="run the CAD test using a temporary STEP")
    args = parser.parse_args()
    missing = []
    print("Python", sys.version.split()[0], flush=True)
    if sys.version_info < MIN_PYTHON:
        print("Use Python {}.{} or newer for the workshop tools.".format(*MIN_PYTHON))
        missing.append("Python")
    for name, location in (
        ("Blender", find_app("blender", "Blender Foundation/Blender */blender.exe",
                             "/Applications/Blender.app/Contents/MacOS/Blender")),
        ("Bambu Studio", find_app("bambu-studio", "Bambu Studio/bambu-studio.exe",
                                  "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio")),
    ):
        print(f"{name} (optional): {location or 'not found on PATH or in a standard location'}")
    cad = shutil.which("cad")
    if cad:
        report_cad_version(cad)
    else:
        print("Missing cad on PATH. See docs/setup.md for text-to-cad installation.")
        missing.append("cad")
    if missing:
        print("Setup incomplete, missing: " + ", ".join(missing))
        return 1
    if args.smoke:
        smoke_test(cad)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"Setup check failed: {error}")
