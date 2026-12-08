"""Resolve the effective print settings and print the matching `cad model dfm` commands.

    python tools/print_settings.py                     # workshop layers only
    python tools/print_settings.py desk-cable-clip     # id under models/, then examples/
    python tools/print_settings.py models/my-part      # or a model folder, or its model.json
    python tools/print_settings.py desk-cable-clip --json
    python tools/print_settings.py desk-cable-clip --printer "releases/r001/bambu/A1 fit test.3mf"

Each key of `print_defaults` is taken from the first layer that gives it a non-null value:
the model's `print_overrides` > config/workshop.local.json > config/workshop.json.
A null in a higher layer falls through to the next layer; a key null everywhere is
"to be confirmed" and its dfm flag is left off. Keys this tool does not know are shown as is.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import sys


ROOT = Path(__file__).resolve().parents[1]
ID_PLACEHOLDER = "<id>"
DFM_BASE = ["cad", "model", "dfm", ID_PLACEHOLDER, "--process", "printing", "--technology", "fdm"]
KNOWN_KEYS = ("printer", "nozzle_mm", "filament", "build_volume_mm", "layer_height_mm")

# Plastics `cad model dfm --material` accepts (cad 0.11.22, from its own error message).
CAD_PLASTICS = {
    "abs", "pc", "pc_abs", "pp", "pe", "hdpe", "ldpe", "pps", "pu", "lft", "nylon", "nylon_gf",
    "pom", "pmma", "ps", "peek", "pei", "pbt", "pvc", "tpu", "pla", "petg", "lcp", "ptfe",
}
# Filament names that are the same polymer under another name. Normalised: lowercase,
# spaces and hyphens as underscores. Composites with carbon fibre and polymers cad does not
# list (ASA, PET, PVA, HIPS...) are left unmapped on purpose.
FILAMENT_ALIASES = {
    "pla+": "pla", "pla_plus": "pla", "pla_basic": "pla", "pla_matte": "pla", "pla_silk": "pla",
    "petg_basic": "petg", "petg_hf": "petg",
    "pa": "nylon", "pa6": "nylon", "pa12": "nylon",
    "pa_gf": "nylon_gf", "pa6_gf": "nylon_gf", "pa12_gf": "nylon_gf",
    "pc/abs": "pc_abs", "pc_abs": "pc_abs",
    "tpu_95a": "tpu", "tpu_90a": "tpu", "tpu_85a": "tpu",
}


class SettingsError(Exception):
    """A config or model file that cannot be used; the message names the file."""


def show_path(path, root):
    path = Path(path)
    try:
        return path.resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(path)


def read_json(path, root):
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as error:
        raise SettingsError(f"cannot read {show_path(path, root)}: {error.strerror or error}") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise SettingsError(f"{show_path(path, root)} is not valid JSON: {error}") from None
    if not isinstance(data, dict):
        raise SettingsError(f"{show_path(path, root)} must hold a JSON object")
    return data


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def check_value(key, value, where):
    """Raise SettingsError when a known key holds a value of the wrong shape; null is fine."""
    if value is None:
        return
    if key == "printer" and not (isinstance(value, str) and value.strip()):
        raise SettingsError(f"{where}: printer must be a non-empty string or null, not {value!r}")
    if key in ("nozzle_mm", "layer_height_mm") and not (is_number(value) and value > 0):
        raise SettingsError(f"{where}: {key} must be a positive number in mm or null, not {value!r}")
    if key == "filament":
        names = [value] if isinstance(value, str) else value
        if not (isinstance(names, list) and names and all(isinstance(n, str) and n.strip() for n in names)):
            raise SettingsError(f"{where}: filament must be a name, a non-empty list of names, "
                                f"or null, not {value!r}")
    if key == "build_volume_mm" and not (
            isinstance(value, list) and len(value) == 3 and all(is_number(v) and v > 0 for v in value)):
        raise SettingsError(f"{where}: build_volume_mm must be three positive numbers [x, y, z] "
                            f"in mm or null, not {value!r}")


def load_layer(path, root, section, required):
    """Return the settings object `section` of one file, or None when an optional file is absent."""
    path = Path(path)
    if not path.exists():
        if required:
            raise SettingsError(f"missing {show_path(path, root)}")
        return None
    data = read_json(path, root)
    settings = data.get(section, {})
    if settings is None:
        settings = {}
    if not isinstance(settings, dict):
        raise SettingsError(f"{show_path(path, root)}: {section} must be a JSON object")
    for key, value in settings.items():
        check_value(key, value, f"{show_path(path, root)} {section}")
    return settings


def find_model(arg, root=ROOT):
    """Return the model.json for a model id, a model folder or a model.json path."""
    root = Path(root)
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", arg):
        for parent in ("models", "examples"):
            candidate = root / parent / arg / "model.json"
            if candidate.is_file():
                return candidate
    path = Path(arg)
    if not path.is_absolute() and not path.exists():
        path = root / path
    if path.is_dir():
        path = path / "model.json"
    if path.is_file() and path.name == "model.json":
        return path
    raise SettingsError(f"unknown model {arg!r}: no models/{arg}/model.json, "
                        f"examples/{arg}/model.json, or model folder at that path")


def cad_material(name):
    key = re.sub(r"[\s-]+", "_", name.strip().lower())
    if key in CAD_PLASTICS:
        return key
    return FILAMENT_ALIASES.get(key)


def format_number(value):
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def printer_projects(model_dir, selected=None):
    """Return the requested project, or the choices in the newest release with saved projects."""
    if selected is not None:
        path = (model_dir / selected).resolve()
        if path.suffix.lower() != ".3mf" or not path.is_file():
            raise SettingsError(f"expected a saved Bambu Studio .3mf file at {path}")
        return [show_path(path, model_dir)]
    releases = []
    for folder in (model_dir / "releases").glob("r*"):
        match = re.fullmatch(r"r(\d+)", folder.name)
        if match and folder.is_dir():
            releases.append((int(match.group(1)), folder))
    for _, folder in sorted(releases, reverse=True):
        files = sorted(f.relative_to(model_dir).as_posix() for f in (folder / "bambu").glob("*")
                       if f.suffix.lower() == ".3mf" and f.is_file())
        if files:
            return files
    return []


def resolve(config_dir, model_json=None, root=ROOT, printer=None):
    """Resolve the settings layers and return the result as one JSON-ready dict."""
    config_dir = Path(config_dir)
    layers = []
    if model_json is not None:
        layers.append((model_json, load_layer(model_json, root, "print_overrides", True)))
    local = config_dir / "workshop.local.json"
    layers.append((local, load_layer(local, root, "print_defaults", False)))
    shared = config_dir / "workshop.json"
    layers.append((shared, load_layer(shared, root, "print_defaults", True)))

    keys = list(KNOWN_KEYS)
    for _, settings in reversed(layers):
        for key in settings or {}:
            if key not in keys:
                keys.append(key)

    effective, sources = {}, {}
    for key in keys:
        effective[key], sources[key] = None, None
        for path, settings in layers:
            if settings and settings.get(key) is not None:
                effective[key], sources[key] = settings[key], show_path(path, root)
                break
    if isinstance(effective["filament"], str):
        effective["filament"] = [effective["filament"]]
    unresolved = [key for key in keys if effective[key] is None]

    machine, layer = [], []
    if effective["nozzle_mm"] is not None:
        machine += ["--nozzle", format_number(effective["nozzle_mm"])]
    if effective["build_volume_mm"] is not None:
        machine += ["--build-volume", "x".join(format_number(v) for v in effective["build_volume_mm"])]
    if effective["layer_height_mm"] is not None:
        layer = ["--layer-height", format_number(effective["layer_height_mm"])]
    common = machine + layer

    # With --printer the 3MF supplies nozzle and build volume; flags given would win over it.
    if printer is not None and model_json is None:
        raise SettingsError("give the model id or folder with --printer")
    projects = printer_projects(Path(model_json).parent, printer) if model_json is not None else []
    printer_file = projects[0] if len(projects) == 1 else None
    printer_common = layer

    dfm_commands, printer_commands, unmapped = [], [], []
    for name in effective["filament"] or [None]:
        material = cad_material(name) if name is not None else None
        if name is not None and material is None:
            unmapped.append(name)
        extra = ["--material", material] if material else []
        dfm_commands.append({"filament": name, "material": material,
                             "argv": DFM_BASE + common + extra})
        if printer_file:
            printer_commands.append({"filament": name, "material": material,
                                     "argv": DFM_BASE + ["--printer", printer_file] + printer_common + extra})

    return {
        "model": Path(model_json).parent.name if model_json is not None else None,
        "model_json": show_path(model_json, root) if model_json is not None else None,
        "effective": effective,
        "sources": sources,
        "unresolved": unresolved,
        "id_placeholder": ID_PLACEHOLDER,
        "dfm_commands": dfm_commands,
        "unmapped_filaments": unmapped,
        "printer_file": printer_file,
        "printer_projects": projects,
        "printer_dfm_commands": printer_commands,
    }


def show_value(value):
    if value is None:
        return "to be confirmed"
    if isinstance(value, list) and all(is_number(v) for v in value) and value:
        return " x ".join(format_number(v) for v in value)
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    if is_number(value):
        return format_number(value)
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def shell_argument(arg):
    if os.name != "nt":
        return shlex.quote(arg)
    if re.fullmatch(r"[\w./:-]+", arg):
        return arg
    # PowerShell accepts typographic single quotes as string delimiters too.
    return "'" + re.sub("['‘’‚‛]", lambda match: match[0] * 2, arg) + "'"


def format_text(result):
    lines = []
    if result["model"]:
        lines.append(f"Print settings for {result['model']} ({result['model_json']}):")
    else:
        lines.append("Print settings (workshop layers only, no model given):")
    width = max(len(key) for key in result["effective"])
    shown = {key: show_value(value) for key, value in result["effective"].items()}
    value_width = max(len(text) for text in shown.values())
    for key, text in shown.items():
        source = result["sources"][key]
        line = f"  {key:<{width}}  {text:<{value_width}}" + (f"  [{source}]" if source else "")
        lines.append(line.rstrip())
    lines.append("")
    if len(result["printer_projects"]) > 1:
        lines.append("Multiple Bambu Studio projects found. Rerun with --printer and the project for this print:")
        for project in result["printer_projects"]:
            lines.append("  --printer " + shell_argument(project))
    else:
        if result["printer_file"]:
            lines.append(f"Using Bambu Studio project {result['printer_file']} for nozzle and build volume.")
        lines.append(f"dfm check, from the model folder, with {ID_PLACEHOLDER} the id `cad run` printed:")
        for command in result["printer_dfm_commands"] or result["dfm_commands"]:
            lines.append("  " + " ".join(shell_argument(arg) for arg in command["argv"]))
    flags = {"nozzle_mm": "--nozzle", "build_volume_mm": "--build-volume",
             "layer_height_mm": "--layer-height", "filament": "--material"}
    if result["printer_projects"]:
        del flags["nozzle_mm"], flags["build_volume_mm"]
    missing = [flags[key] for key in result["unresolved"] if key in flags]
    if missing:
        lines.append(f"Left off, to be confirmed: {', '.join(missing)}")
    for name in result["unmapped_filaments"]:
        lines.append(f"Filament {name!r} has no matching cad material: its command runs without "
                     f"--material (cad accepts: {', '.join(sorted(CAD_PLASTICS))})")
    return "\n".join(lines)


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model", nargs="?",
                        help="model id (models/, then examples/), model folder, or model.json")
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    parser.add_argument("--printer", metavar="PROJECT.3mf",
                        help="use this Bambu Studio project (absolute path or relative to the model folder)")
    args = parser.parse_args(argv)
    try:
        model_json = find_model(args.model, root) if args.model else None
        result = resolve(Path(root) / "config", model_json, root, printer=args.printer)
    except SettingsError as error:
        print(f"print_settings: error: {error}", file=sys.stderr)
        return 1
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_text(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
