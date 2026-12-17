"""Check workshop tools. Use --smoke to build, export and read back a test STEP.

It also says when a newer cad is out or cad's last update of itself failed, as `cad doctor --json`
reports them, and whether cad updates itself (`cad update auto status`). This check never runs an
update; cad itself may install a newer release when its server starts, unless its auto-update is
off. Whether to update, or to turn that off, is the user's decision (AGENTS.md).
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


MIN_PYTHON = (3, 10)
BAMBU_STUDIO_ENV = "WORKSHOP_BAMBU_STUDIO"  # path of the Bambu Studio executable, or "none"
REFERENCE_CAD = "0.11.23"
DOCTOR_TIMEOUT = 60
NEWEST = re.compile(r"cad (\d+(?:\.\d+)+) is the newest release")
NEVER_UPDATES = ("The workshop never runs a cad update itself (AGENTS.md); cad may update itself when its "
                 "server starts, unless its auto-update is off. Tell the user and let them decide.")
AUTO_UPDATE = re.compile(r"^update auto:\s*(on|off)\s*$", re.MULTILINE)
AUTO_UPDATE_ON = ("Note: cad installs a newer release by itself when its server next starts. The workshop "
                  "neither triggers nor blocks this; `cad update auto off` turns it off (the user decides).")


def find_app(command, windows_pattern, mac_path, override=None):
    """Find an optional app on PATH or in its standard location.

    `override` names an environment variable that replaces the search: a path in it is taken as
    the executable (None when no file is there), and `none` means the app is treated as absent.
    Windows resets ProgramFiles for each new process, so the search cannot be redirected through
    it; the variable also serves an app installed outside the standard location.
    """
    chosen = os.environ.get(override, "").strip() if override else ""
    if chosen:
        if chosen.lower() == "none":
            return None
        return chosen if Path(chosen).is_file() else None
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
    """Print cad's version and how it compares with the verified one; return the version found."""
    output = subprocess.run([cad, "--version"], check=True, capture_output=True, text=True).stdout.strip()
    print(output, flush=True)
    found = output.split()[-1] if output else ""
    try:
        newer = version_tuple(found) > version_tuple(REFERENCE_CAD)
    except ValueError:
        return found
    if found != REFERENCE_CAD:
        print(f"Note: this workshop was verified with cad {REFERENCE_CAD}; found {found} "
              f"({'newer' if newer else 'older'}). The smoke test (--smoke) is the real check.", flush=True)
    return found


def doctor_checks(cad):
    """(checks of `cad doctor --json`, None), or (None, why there is no report).

    The report changes nothing and asks nothing of the network. Its exit status is 1 when the
    CAD kernel does not load, with the report printed all the same, so the status is not read.
    """
    try:
        result = subprocess.run([cad, "doctor", "--json"], capture_output=True, encoding="utf-8",
                                errors="replace", timeout=DOCTOR_TIMEOUT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None, f"no answer in {DOCTOR_TIMEOUT} s"
    except OSError as error:
        return None, str(error)
    try:
        checks = json.loads(result.stdout)["checks"]
        if not isinstance(checks, list):
            raise TypeError
    except (ValueError, TypeError, KeyError):
        return None, f"exit code {result.returncode}, no JSON report"
    return [c for c in checks if isinstance(c, dict) and isinstance(c.get("detail"), str)], None


def update_lines(checks, found):
    """What to say about a newer cad and a failed update, from cad doctor's checks.

    Each detail is passed on as cad wrote it. Only the newest version is read out of its text,
    and a text that no longer matches is said as unknown rather than guessed.
    """
    lines, tell = [], False
    by_name = {}
    for check in checks:
        by_name.setdefault(check.get("name"), []).append(check)
    for check in by_name.get("newest", []):
        match = NEWEST.search(check["detail"])
        try:
            if match and version_tuple(match.group(1)) > version_tuple(found):
                lines.append(f"Update available: cad {match.group(1)} (installed {found}).")
                tell = True
            known = bool(match)
        except ValueError:
            known = False
        if not known:
            lines.append(f"Newest cad release unknown: {check['detail']}")
    for check in by_name.get("attempt", []):
        if check.get("status") in ("warning", "failed"):
            lines.append(f"Last cad update attempt: {check['detail']}")
            tell = True
    for check in by_name.get("private", []):
        lines.append(f"cad doctor: {check['detail']}")
        tell = True
    for check in by_name.get("fix", []):
        lines.append(f"cad doctor suggests: {check['detail']}")
        tell = True
    if tell:
        lines.append(NEVER_UPDATES)
    return lines


def report_cad_updates(cad, found):
    """Say when a newer cad is out or its last update failed. A note, never a reason to fail."""
    checks, problem = doctor_checks(cad)
    if checks is None:
        print(f"cad doctor --json gave no report ({problem}); update status unknown.", flush=True)
        return
    for line in update_lines(checks, found):
        print(line, flush=True)


def auto_update_state(cad):
    """'on' or 'off' as `cad update auto status` says, or None when it gives no answer read here.

    The status command only reads cad's setting. Older cad releases without it, or a changed
    wording, give None, which is reported as unknown rather than guessed.
    """
    try:
        result = subprocess.run([cad, "update", "auto", "status"], capture_output=True, encoding="utf-8",
                                errors="replace", timeout=DOCTOR_TIMEOUT, stdin=subprocess.DEVNULL)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if result.returncode != 0:
        return None
    match = AUTO_UPDATE.search(result.stdout or "")
    return match.group(1) if match else None


def report_auto_update(cad):
    """Say whether cad updates itself. A note, never a reason to fail; return the state read."""
    state = auto_update_state(cad)
    if state is None:
        print("cad auto-update: unknown (`cad update auto status` gave no readable answer).", flush=True)
    else:
        print(f"cad auto-update: {state}", flush=True)
        if state == "on":
            print(AUTO_UPDATE_ON, flush=True)
    return state


def read_cad_version(cad):
    """The version `cad --version` prints, or None when it cannot be read."""
    try:
        output = subprocess.run([cad, "--version"], capture_output=True, encoding="utf-8", errors="replace",
                                timeout=DOCTOR_TIMEOUT, stdin=subprocess.DEVNULL).stdout.strip()
    except (subprocess.TimeoutExpired, OSError):
        return None
    return output.split()[-1] if output else None


def uv_tool_bin_dirs():
    """Folders uv puts tool executables in, in uv's order of precedence.

    Per uv's storage reference (docs.astral.sh/uv/reference/storage): UV_TOOL_BIN_DIR when set,
    else XDG_BIN_HOME, else XDG_DATA_HOME/../bin, else ~/.local/bin (%USERPROFILE%\\.local\\bin on
    Windows). Every candidate is returned, since the variables may differ from the install's.
    """
    folders = []
    for name in ("UV_TOOL_BIN_DIR", "XDG_BIN_HOME"):
        if os.environ.get(name):
            folders.append(Path(os.environ[name]))
    if os.environ.get("XDG_DATA_HOME"):
        folders.append(Path(os.environ["XDG_DATA_HOME"]).parent / "bin")
    folders.append(Path.home() / ".local" / "bin")
    return folders


def find_cad_off_path():
    """The path of a cad that uv installed in one of its tool folders, or None."""
    for folder in uv_tool_bin_dirs():
        if folder.is_dir():
            found = shutil.which("cad", path=str(folder))
            if found:
                return found
    return None


def off_path_lines(executable, windows=None):
    """What to say about a cad that is installed but whose folder is not on PATH."""
    if windows is None:
        windows = os.name == "nt"
    folder = os.path.dirname(executable)
    lines = [f"cad is installed at {executable} but its folder is not on PATH; it is not missing, do not reinstall."]
    if windows:
        lines.append("Fix: open a new terminal (the installer added the folder to the user PATH, and terminals "
                     "opened before do not see it). If cad is still not found, run `uv tool update-shell` "
                     "and open a new terminal.")
    else:
        lines.append(f'Fix: run export PATH="{folder}:$PATH" in this shell, and add that line to ~/.zshrc '
                     "(macOS) or ~/.bashrc (Linux) to keep it; or run `uv tool update-shell` and open a new terminal.")
    return lines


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


def report_version_change(before, after):
    """Say when cad's version differs after the smoke test from before it."""
    if before and after and before != after:
        print(f"cad updated itself during this check: {before} -> {after}. "
              "The workshop did not run the update; see `cad update auto` to change this.", flush=True)


def smoke_test(cad, auto_update=None, version_before=None):
    started = not server_running(cad)
    if started:
        if auto_update == "on":
            print("Note: cad auto-update is on, so starting the cad server may update cad first.", flush=True)
        elif auto_update is None:
            print("Note: cad auto-update is unknown; starting the cad server may update cad first.", flush=True)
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
        report_version_change(version_before, read_cad_version(cad))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="run the CAD test using a temporary STEP")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        # cad doctor's words are passed on as written; a console that cannot show one must not fail the check.
        sys.stdout.reconfigure(errors="backslashreplace")
    missing = []
    print("Python", sys.version.split()[0], flush=True)
    if sys.version_info < MIN_PYTHON:
        print("Use Python {}.{} or newer for the workshop tools.".format(*MIN_PYTHON))
        missing.append("Python")
    for name, location in (
        ("Blender", find_app("blender", "Blender Foundation/Blender */blender.exe",
                             "/Applications/Blender.app/Contents/MacOS/Blender")),
        ("Bambu Studio", find_app("bambu-studio", "Bambu Studio/bambu-studio.exe",
                                  "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio",
                                  override=BAMBU_STUDIO_ENV)),
    ):
        print(f"{name} (optional): {location or 'not found on PATH or in a standard location'}")
    cad = shutil.which("cad")
    found = auto_update = None
    if cad:
        found = report_cad_version(cad)
        auto_update = report_auto_update(cad)
        report_cad_updates(cad, found)
    else:
        installed = find_cad_off_path()
        if installed:
            for line in off_path_lines(installed):
                print(line)
            missing.append("cad on PATH")
        else:
            print("Missing cad: not on PATH and not in uv's tool folders. "
                  "See docs/setup.md for text-to-cad installation.")
            missing.append("cad")
    if missing:
        print("Setup incomplete, missing: " + ", ".join(missing))
        return 1
    if args.smoke:
        smoke_test(cad, auto_update, found)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"Setup check failed: {error}")
