"""Check workshop tools. Use --smoke to build, export and read back a test STEP."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="run the CAD test using a temporary STEP")
    args = parser.parse_args()
    print("Python", sys.version.split()[0], flush=True)
    if sys.version_info < (3, 11):
        print("Use Python 3.11 or newer for this setup.")
        return 1
    for name, location in (
        ("Blender", find_app("blender", "Blender Foundation/Blender */blender.exe",
                             "/Applications/Blender.app/Contents/MacOS/Blender")),
        ("Bambu Studio", find_app("bambu-studio", "Bambu Studio/bambu-studio.exe",
                                  "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio")),
    ):
        print(f"{name} (optional): {location or 'not found on PATH or in a standard location'}")
    cad = shutil.which("cad")
    if not cad:
        print("Missing cad on PATH. See README for text-to-cad installation.")
        return 1
    sys.stdout.flush()
    subprocess.run([cad, "--version"], check=True)
    if args.smoke:
        fixture = Path(__file__).resolve().with_name("setup_plate.py")
        with TemporaryDirectory(prefix="cad-workshop-check-") as folder:
            output = Path(folder) / "setup.step"
            subprocess.run([cad, "run", str(fixture), str(output)], cwd=folder, check=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Setup check failed: {error}")
