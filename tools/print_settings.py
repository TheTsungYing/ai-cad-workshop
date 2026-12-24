"""Resolve the effective print settings and print the matching dfm commands.

    python tools/print_settings.py                     # workshop layers only
    python tools/print_settings.py desk-cable-clip     # id under models/, then examples/
    python tools/print_settings.py models/my-part      # or a model folder, or its model.json
    python tools/print_settings.py desk-cable-clip --json
    python tools/print_settings.py desk-cable-clip --printer "releases/r001/bambu/A1 fit test.3mf"
    python tools/print_settings.py desk-cable-clip --step work/r002/desk-cable-clip_r002.step

The command is `cad model dfm <id>`, or with --step `cad step dfm <file>` on the file to be delivered:
the check a delivery is recorded with. Both take the same flags; one of them is enough.
Model overrides take precedence over the bound device, its factory specifications and workshop
defaults. An unbound older model keeps the legacy settings. Unknown values have no dfm flag.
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


if __package__:
    from . import printers, print_checks, releases
else:
    import printers
    import print_checks
    import releases

SettingsError = printers.SettingsError
check_value = printers.check_value
read_json = printers.read_json
show_path = printers.show_path
is_number = printers.is_number


def settings_layer(data, path, root, section):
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


def step_file(given, model_json=None):
    """The --step file as the dfm command names it: relative to the model folder when it lies inside."""
    path = Path(given)
    if not path.is_file() and model_json is not None and not path.is_absolute():
        path = Path(model_json).parent / path
    if not path.is_file():
        raise SettingsError(f"--step file not found: {given}")
    if path.suffix.lower() not in (".step", ".stp"):
        raise SettingsError(f"--step takes a .step or .stp file, not {path.name}")
    path = path.resolve()
    if model_json is not None and path.is_relative_to(Path(model_json).resolve().parent):
        path = path.relative_to(Path(model_json).resolve().parent)
    return path.as_posix()


def cad_material(name):
    key = re.sub(r"[\s-]+", "_", name.strip().lower())
    if key in CAD_PLASTICS:
        return key
    return FILAMENT_ALIASES.get(key)


def format_number(value):
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def saved_projects(model_dir, selected=None, root=None, skip=False):
    """(projects, reminders): the requested project, or the choices in the newest release that
    has saved projects and is not withdrawn (model.json release_status).

    The reminders say which withdrawn release was passed over, that a project named by hand lies
    in a withdrawn release (it is used all the same), and which recorded release has no folder.
    `skip` (--no-project) looks for no project and keeps the last of those reminders only.
    """
    model_dir = Path(model_dir)
    status = releases.model_status(model_dir, root)
    notes = releases.missing_notes(model_dir, status)
    if skip:
        return [], notes
    if selected is not None:
        path = (model_dir / selected).resolve()
        if path.suffix.lower() != ".3mf" or not path.is_file():
            raise SettingsError(f"expected a saved Bambu Studio .3mf file at {path}")
        release = releases.release_of(path, model_dir)
        if release in status:
            notes.append(releases.project_note(release, status[release]))
        return [show_path(path, model_dir)], notes
    passed = []
    for _, folder in reversed(releases.release_folders(model_dir)):
        files = sorted(f.relative_to(model_dir).as_posix() for f in (folder / "bambu").glob("*")
                       if f.suffix.lower() == ".3mf" and f.is_file())
        if not files:
            continue
        if folder.name in status:
            # Withdrawn: its project must not become this slice's settings unnoticed.
            passed.append((folder.name, len(files)))
            continue
        return files, notes + [releases.skipped_note(name, status[name], count, folder.name)
                               for name, count in passed]
    return [], notes + [releases.skipped_note(name, status[name], count, None) for name, count in passed]


def printer_projects(model_dir, selected=None):
    """The projects of saved_projects(), without its reminders."""
    return saved_projects(model_dir, selected)[0]


def add_notes(warnings, notes):
    """Append the reminders not yet listed: the same one can come from more than one lookup."""
    warnings.extend(note for note in dict.fromkeys(notes) if note not in warnings)


def input_notes(model_json, paths, root=None):
    """Reminders for files given by hand that lie in a withdrawn release's folder."""
    model_dir = Path(model_json).parent
    status = releases.read_status(model_json, root)
    return [note for note in (releases.input_note(path, model_dir, status) for path in paths) if note]


def device_layers(config_dir, model_json, root, book, device_name, mode):
    local_path = config_dir / "workshop.local.json"
    shared_path = config_dir / "workshop.json"
    local = printers.local_settings(config_dir)
    if not shared_path.exists():
        raise SettingsError(f"missing {show_path(shared_path, root)}")
    shared = settings_layer(read_json(shared_path, root), shared_path, root, "print_defaults")
    legacy = local.get("print_defaults") or {}
    model = read_json(model_json, root) if model_json else {}
    overrides = settings_layer(model, model_json, root, "print_overrides") if model_json else {}
    name = model.get("printer_profile") if model_json else local.get("default_printer")
    if device_name and device_name != name:
        overrides = {k: v for k, v in overrides.items() if k not in ("printer", "nozzle_mm", "build_volume_mm")}
        name = device_name
    layers = []
    warnings = []
    if model_json:
        layers.append((show_path(model_json, root), overrides))
    if name:
        profile = printers.get_profile(local, name)
        spec = printers.specifications(book, profile)
        if overrides.get("printer") and not print_checks.same_machine(book, overrides["printer"], spec["name"]):
            raise SettingsError("模型指定的機器與 printer_profile 不同，請用 printers.py use 選定實際設備。")
        device = dict(profile.get("print_defaults", {}))
        mode = mode or profile.get("mode")
        volume = profile.get("mode_volumes_mm", {}).get(mode)
        if volume is not None:
            check_value("build_volume_mm", volume, name)
            device["build_volume_mm"] = volume
        layers.append((f"{show_path(local_path, root)} [{name}]", {**device, "printer": spec["name"]}))
    else:
        profile = {}
        selected = overrides.get("printer") or legacy.get("printer") or shared.get("printer")
        _, spec = printers.lookup(book, selected) if selected else (None, None)
        if spec:
            spec = printers.specifications(book, {"model": selected})
        if (overrides.get("printer") and legacy.get("printer")
                and not print_checks.same_machine(book, selected, legacy["printer"])):
            legacy = {}
        layers.append((show_path(local_path, root), legacy))
        if model_json and local.get("default_printer"):
            warnings.append("此模型尚未綁定具名設備，沿用舊設定。要指定機器可用 printers.py use。")
    if mode and not spec:
        raise SettingsError("指定噴嘴模式前需要可辨識的機型。")
    factory = printers.factory_values(spec, mode) if spec else {}
    if spec:
        layers.append((f"原廠預設 [{spec['name']}]", factory))
        if spec.get("volumes_by_mode_mm") and not mode:
            warnings.append(f"請依本次噴嘴模式核對成型尺寸（mm）：{spec['volumes_by_mode_mm']}")
    if name or (shared.get("printer") and not print_checks.same_machine(book, selected, shared["printer"])):
        shared = {k: v for k, v in shared.items() if k not in KNOWN_KEYS or k == "layer_height_mm"}
    layers.append((show_path(shared_path, root), shared))
    return layers, name, profile, spec, factory, mode, warnings


def resolve(config_dir, model_json=None, root=ROOT, printer=None, device_name=None, mode=None, no_project=False,
            check_layer=None, step=None):
    """Resolve the settings layers and return the result as one JSON-ready dict.

    `check_layer` is slicer_presets.check_layer_height(): the layer height the slice would use,
    for the dfm --layer-height flag only. `effective` keeps the explicit settings. `step` is
    step_file()'s name of the STEP to check instead of a model id.
    """
    config_dir = Path(config_dir)
    book = printers.catalog(config_dir) if (config_dir / "printer-catalog.json").is_file() else {"models": {}}
    layers, name, profile, spec, factory, mode, warnings = device_layers(
        config_dir, model_json, root, book, device_name, mode)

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
                effective[key], sources[key] = settings[key], path
                break
    if isinstance(effective["filament"], str):
        effective["filament"] = [effective["filament"]]
    unresolved = [key for key in keys if effective[key] is None or
                  (key == "build_volume_mm" and None in effective[key])]

    machine, layer = [], []
    if effective["nozzle_mm"] is not None:
        machine += ["--nozzle", format_number(effective["nozzle_mm"])]
    if "build_volume_mm" not in unresolved:
        machine += ["--build-volume", "x".join(format_number(v) for v in effective["build_volume_mm"])]
    if check_layer is None:
        check_layer = {"mm": effective["layer_height_mm"],
                       "origin": "setting" if effective["layer_height_mm"] is not None else None,
                       "source": sources["layer_height_mm"], "note": None}
    if check_layer["mm"] is not None:
        layer = ["--layer-height", format_number(check_layer["mm"])]
    common = machine + layer

    # With --printer the 3MF supplies nozzle and build volume; flags given would win over it.
    if printer is not None and model_json is None:
        raise SettingsError("give the model id or folder with --printer")
    projects, project_notes = (saved_projects(Path(model_json).parent, printer, root, skip=no_project)
                               if model_json is not None else ([], []))
    add_notes(warnings, project_notes)
    printer_file = projects[0] if len(projects) == 1 else None
    printer_common = layer

    base = DFM_BASE if step is None else ["cad", "step", "dfm", step, *DFM_BASE[4:]]
    dfm_commands, printer_commands, unmapped = [], [], []
    for filament in effective["filament"] or [None]:
        material = cad_material(filament) if filament is not None else None
        if filament is not None and material is None:
            unmapped.append(filament)
        extra = ["--material", material] if material else []
        dfm_commands.append({"filament": filament, "material": material,
                             "argv": base + common + extra})
        if printer_file:
            printer_commands.append({"filament": filament, "material": material,
                                     "argv": base + ["--printer", printer_file] + printer_common + extra})

    if spec:
        volume = effective["build_volume_mm"]
        nominal = factory["build_volume_mm"]
        conflict = nominal and volume and any(ref is not None and v != ref for v, ref in zip(volume, nominal))
        confirmed = profile.get("mode_volumes_mm", {}).get(mode) if mode else profile.get("confirmed_volume_mm")
        if conflict and volume != confirmed:
            warnings.append(f"設定的成型尺寸 {volume} mm 與原廠 {nominal} mm 不同，請確認實機可用範圍。")
        recommended = spec.get("materials_not_recommended", [])
        supported = spec.get("supported_nozzles_mm")
        if supported and effective["nozzle_mm"] and effective["nozzle_mm"] not in supported:
            warnings.append(f"噴嘴 {effective['nozzle_mm']} mm 未列於此機型原廠支援口徑 {supported} mm，請核對實裝噴嘴。")
        for material in effective["filament"] or []:
            if material.upper() in recommended:
                warnings.append(f"{spec['name']} 原廠不建議使用 {material}，請核對本次材料與設備。")
    project = None
    mode_limits = None
    if printer_file:
        project = print_checks.inspect_project(Path(model_json).parent / printer_file, book)
        mode_limits = print_checks.project_mode_limits(project, spec, mode, profile, book)
        warnings.extend(print_checks.project_warnings(project, effective, book, mode_limits))
        if mode_limits and mode_limits["limit_mm"]:
            # DFM reads the whole platform from this 3MF. Pass the active mode's usable span.
            span = "x".join(format_number(axis) for axis in mode_limits["limit_mm"])
            for command in printer_commands:
                command["argv"].extend(["--build-volume", span])
        if "error" in project:
            printer_commands = []
    result = {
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
        "check_layer_height": check_layer,
    }
    if step is not None:
        result["step_file"] = step
    add_notes(warnings, check_layer.get("warnings") or [])
    if spec or name:
        result.update(printer_profile=name, specifications=spec)
        if conflict and volume != confirmed:
            result["unconfirmed_factory_limit_mm"] = nominal
        if mode:
            result["print_mode"] = mode
    if project is not None:
        result["slicer_settings"] = project
    if mode_limits:
        result["slicer_mode_limits"] = mode_limits
    if warnings:
        result["warnings"] = warnings
    return result


def show_value(value):
    if value is None:
        return "to be confirmed"
    if isinstance(value, list) and value and all(is_number(v) or v is None for v in value):
        return " x ".join("?" if v is None else format_number(v) for v in value)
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


def incomplete_note(result, check):
    """The line under the dfm commands that says what a run of them does not judge.

    A run without --material or --layer-height still ends in OK. Nozzle and build volume are
    left out here: the size checks report those.
    """
    if len(result["printer_projects"]) > 1:
        return []
    flags = []
    unset = "filament" in result["unresolved"]
    if unset or result["unmapped_filaments"]:
        flags.append("--material")
    if check.get("mm") is None:
        flags.append("--layer-height")
        unset = True
    if not flags:
        return []
    # A filament cad has no material for is known already: there is nothing to ask.
    action = ("Ask the user for the value first, or state the omission in release.md." if unset
              else "State the omission in release.md.")
    return [f"Incomplete check: without {' and '.join(flags)}, dfm judges nothing that depends on "
            f"{'them' if len(flags) > 1 else 'it'}, and its OK is not a full printability result. "
            + action]


def format_text(result):
    lines = []
    if result["model"]:
        lines.append(f"Print settings for {result['model']} ({result['model_json']}):")
    else:
        lines.append("Print settings (workshop layers only, no model given):")
    width = max(len(key) for key in result["effective"])
    shown = {key: show_value(value) for key, value in result["effective"].items()}
    sources = dict(result["sources"])
    check = result.get("check_layer_height") or {}
    if result["effective"].get("layer_height_mm") is None and check.get("mm") is not None:
        shown["layer_height_mm"] = format_number(check["mm"])
        sources["layer_height_mm"] = check.get("source")
    value_width = max(len(text) for text in shown.values())
    for key, text in shown.items():
        source = sources[key]
        line = f"  {key:<{width}}  {text:<{value_width}}" + (f"  [{source}]" if source else "")
        lines.append(line.rstrip())
    lines.extend("提醒：" + message for message in result.get("warnings", []))
    lines.append("")
    if len(result["printer_projects"]) > 1:
        lines.append("Multiple Bambu Studio projects found. Rerun with --printer and the project for this print:")
        for project in result["printer_projects"]:
            lines.append("  --printer " + shell_argument(project))
        lines.append("Or, to check without a saved project, with the settings above:")
        lines.append("  --no-project")
    else:
        if result["printer_dfm_commands"]:
            lines.append(f"Checking with Bambu Studio project {result['printer_file']}."
                         " Resolve any equipment differences above before accepting this check.")
        if result.get("step_file"):
            lines.append("dfm check of the STEP to be delivered, from the model folder "
                         "(add --json for tools/dfm_summary.py):")
        else:
            lines.append(f"dfm check, from the model folder, with {ID_PLACEHOLDER} the id `cad run` printed:")
        for command in result["printer_dfm_commands"] or result["dfm_commands"]:
            lines.append("  " + " ".join(shell_argument(arg) for arg in command["argv"]))
    flags = {"nozzle_mm": "--nozzle", "build_volume_mm": "--build-volume",
             "layer_height_mm": "--layer-height", "filament": "--material"}
    if result["printer_dfm_commands"]:
        del flags["nozzle_mm"], flags["build_volume_mm"]
    if check.get("mm") is not None:
        del flags["layer_height_mm"]
    elif check.get("note"):
        flags["layer_height_mm"] += f"（{check['note']}）"
    missing = [flags[key] for key in result["unresolved"] if key in flags]
    if missing:
        lines.append(f"Left off, to be confirmed: {', '.join(missing)}")
    lines.extend(incomplete_note(result, check))
    for name in result["unmapped_filaments"]:
        lines.append(f"Filament {name!r} has no matching cad material: its command runs without "
                     f"--material (cad accepts: {', '.join(sorted(CAD_PLASTICS))})")
    lines.extend(print_checks.describe(result))
    return "\n".join(lines)


def main(argv=None, root=ROOT, dirs=None):
    # Imported here: slicer_presets imports this module at its top and calls resolve().
    if __package__:
        from . import slicer_presets
    else:
        import slicer_presets
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model", nargs="?",
                        help="model id (models/, then examples/), model folder, or model.json")
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    project = parser.add_mutually_exclusive_group()
    project.add_argument("--no-project", action="store_true", help="check geometry without a saved slicer project")
    project.add_argument("--printer", metavar="PROJECT.3mf",
                        help="use this Bambu Studio project (absolute path or relative to the model folder)")
    parser.add_argument("--step", metavar="FILE.step",
                        help="print the check for this STEP, the file to be delivered (cad step dfm), not for a model id")
    group = parser.add_mutually_exclusive_group()
    parser.add_argument("--device", help="use a saved machine for this check only")
    parser.add_argument("--mode", choices=("single", "dual"), help="nozzle mode for this print")
    group.add_argument("--size", nargs=3, type=float, metavar=("X", "Y", "Z"))
    group.add_argument("--measurements", type=Path, action="append", help="oriented STEP read-back JSON, repeat per printed part")
    parser.add_argument("--separate", action="store_true", help="print each measured solid separately")
    parser.add_argument("--snapshot", type=Path, help="new settings snapshot under this model's work folder")
    parser.add_argument("--compare", type=Path, help="compare with a release settings snapshot")
    args = parser.parse_args(argv)
    try:
        model_json = find_model(args.model, root) if args.model else None
        if args.snapshot:
            print_checks.check_snapshot_target(args.snapshot, model_json)
        step = step_file(args.step, model_json) if args.step else None
        check_layer = slicer_presets.check_layer_height(
            Path(root) / "config", model_json, root, dirs=dirs, project=args.printer,
            no_project=args.no_project, device_name=args.device)
        result = resolve(Path(root) / "config", model_json, root, printer=args.printer,
                         device_name=args.device, mode=args.mode, no_project=args.no_project,
                         check_layer=check_layer, step=step)
        given = [*(args.measurements or []), *([args.compare] if args.compare else [])]
        if step:
            # Relative to the model folder; an absolute path stays as it is.
            given.append(Path(model_json).parent / step if model_json else Path(step))
        notes = input_notes(model_json, given, root) if model_json and given else []
        if notes:
            # Before assess(): a snapshot it saves carries these too.
            add_notes(result.setdefault("warnings", []), notes)
        print_checks.assess(result, args, model_json, root)
    except (SettingsError, OSError) as error:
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
