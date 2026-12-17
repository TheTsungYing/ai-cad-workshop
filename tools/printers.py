"""Look up printer specifications and remember the workshop's physical printers."""

import argparse
from contextlib import contextmanager
from datetime import date
import json
import math
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import unicodedata

ROOT = Path(__file__).resolve().parents[1]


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
    except (OSError, UnicodeError) as error:
        raise SettingsError(f"cannot read {show_path(path, root)}: {error}") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise SettingsError(f"{show_path(path, root)} is not valid JSON: {error}") from None
    if not isinstance(data, dict):
        raise SettingsError(f"{show_path(path, root)} must hold a JSON object")
    return data


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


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


def normalized(name):
    value = unicodedata.normalize("NFKC", name).casefold().replace("+", "plus")
    for alias, brand in (("創想三維", "creality"), ("创想三维", "creality"), ("縱維立方", "anycubic"),
                         ("纵维立方", "anycubic"), ("拓竹", "bambulab")):
        value = value.replace(alias, brand)
    return "".join(c for c in value if c.isalnum())


def catalog(config):
    return read_json(config / "printer-catalog.json", config.parent)


def lookup(book, query):
    target = normalized(query)
    for model_id, record in book.get("models", {}).items():
        if any(target == normalized(s) for s in (model_id, record["name"], *record["aliases"])):
            return model_id, record
    return None, None


def local_settings(config):
    path = config / "workshop.local.json"
    data = read_json(path, config.parent) if path.exists() else {}
    defaults = data.get("print_defaults")
    if defaults is not None:
        if not isinstance(defaults, dict):
            raise SettingsError(f"{path}: print_defaults must be an object")
        for key, value in defaults.items():
            check_value(key, value, str(path))
    profiles = data.get("printers", {})
    if not isinstance(profiles, dict):
        raise SettingsError(f"{path}: printers must be an object")
    default = data.get("default_printer")
    if default is not None and (not isinstance(default, str) or default not in profiles):
        raise SettingsError(f"{path}: unknown default_printer {default!r}")
    return data


def get_profile(local, name):
    profiles = local.get("printers", {})
    if not isinstance(name, str) or name not in profiles:
        raise SettingsError(f"Unknown saved printer {name!r}")
    profile = profiles[name]
    if not isinstance(profile, dict) or not isinstance(profile.get("model"), str):
        raise SettingsError(f"Invalid saved printer {name!r}")
    if not isinstance(profile.get("print_defaults", {}), dict):
        raise SettingsError(f"{name}: print_defaults must be an object")
    if not isinstance(profile.get("mode_volumes_mm", {}), dict):
        raise SettingsError(f"{name}: mode_volumes_mm must be an object")
    for key, value in profile.get("print_defaults", {}).items():
        check_value(key, value, name)
    return profile


def specifications(book, profile):
    model_id, spec = lookup(book, profile["model"])
    if spec:
        return {**spec, "id": model_id}
    factory = profile.get("factory", {})
    if not isinstance(factory, dict):
        raise SettingsError("factory must be an object")
    check_factory_volume(factory.get("build_volume_mm"), profile["model"])
    check_value("nozzle_mm", factory.get("factory_nozzle_mm"), profile["model"])
    return {**factory, "name": profile["model"]}


def factory_values(spec, mode=None):
    volume = spec.get("build_volume_mm")
    if mode:
        modes = spec.get("volumes_by_mode_mm", {})
        if mode not in modes:
            raise SettingsError(f"{spec['name']}: unknown print mode {mode!r}")
        volume = modes[mode]
    return {"printer": spec["name"], "build_volume_mm": volume, "nozzle_mm": spec.get("factory_nozzle_mm")}


def check_factory_volume(volume, where):
    if volume is None:
        return
    if not isinstance(volume, list) or len(volume) != 3 or not all(v is None or is_number(v) and v > 0 for v in volume):
        raise SettingsError(f"{where}: 原廠成型尺寸需要三軸正數，未知軸可填 ?。")


def factory_axis(value):
    return None if value == "?" else float(value)


@contextmanager
def editing(path):
    # Serialize read-modify-replace across simultaneous chats. OS releases the lock on exit/crash.
    with path.with_suffix(path.suffix + ".lock").open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def save(path, data):
    tmp = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
        tmp.replace(path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def set_values(args, profile, spec):
    if args.mode:
        factory_values(spec, args.mode)
        profile["mode"] = args.mode
    defaults = profile.setdefault("print_defaults", {})
    for key, value in (("nozzle_mm", args.nozzle), ("filament", args.filament), ("build_volume_mm", args.volume)):
        if value is None:
            continue
        check_value(key, value, profile["model"])
        if key == "build_volume_mm":
            mode = profile.get("mode")
            if spec.get("volumes_by_mode_mm") and not mode:
                raise SettingsError("此機型的範圍依噴嘴模式而異，請用 --mode 指定實測模式。")
            expected = factory_values(spec, mode)["build_volume_mm"]
            if expected and any(v != ref for v, ref in zip(value, expected) if ref is not None) and not args.confirm_volume:
                raise SettingsError(f"{spec['name']} 原廠 {expected} mm，本次輸入 {value} mm。"
                                    "確認改裝或實際可用範圍後，加 --confirm-volume 儲存。")
            if mode:
                profile.setdefault("mode_volumes_mm", {})[mode] = value
                continue
            profile["confirmed_volume_mm"] = value
        defaults[key] = value


def register(args, book, local, profiles):
    model_id, spec = lookup(book, args.model)
    name = args.name or (spec["name"] if spec else args.model)
    if not name.strip() or not args.model.strip() or name in profiles:
        raise SettingsError(f"Choose a new printer name: {name!r}")
    if not spec and not args.custom:
        raise SettingsError("請確認完整型號，表外機型查過原廠資料後可用 --custom 登記。")
    profile = {"model": model_id or args.model}
    if args.factory_volume is not None or args.factory_nozzle is not None or args.source:
        if spec or not args.source or not args.source.startswith("https://"):
            raise SettingsError("表外原廠數據需要 --source https://...。")
        check_factory_volume(args.factory_volume, name)
        check_value("nozzle_mm", args.factory_nozzle, name)
        profile["factory"] = {"sources": [args.source], "checked_on": date.today().isoformat(),
                              "build_volume_mm": args.factory_volume, "factory_nozzle_mm": args.factory_nozzle}
    # Carry existing device settings only when converting the first matching legacy printer.
    legacy = local.get("print_defaults") or {}
    old_name = legacy.get("printer")
    if not profiles and old_name and (normalized(old_name) == normalized(args.model)
                                      or model_id and lookup(book, old_name)[0] == model_id):
        profile["print_defaults"] = {k: v for k, v in legacy.items() if k != "printer" and v is not None}
    profiles[name] = profile
    set_values(args, profile, specifications(book, profile))
    if not local.get("default_printer"):
        local["default_printer"] = name
    return name, profile


def added_summary(result, spec):
    """Lines for a person about the printer `add` just saved: what is known, what is not, what next."""
    name = result["name"]
    defaults = result.get("print_defaults", {})
    mode = result.get("mode")

    def axes(volume):
        return " x ".join("?" if v is None else f"{v:g}" for v in volume) + " mm"

    volume = result.get("mode_volumes_mm", {}).get(mode) or defaults.get("build_volume_mm")
    if volume:
        size = axes(volume) + "  [confirmed]"
    elif spec.get("volumes_by_mode_mm") and not mode:
        size = ("depends on the nozzle mode: " +
                ", ".join(f"{key} {axes(value)}" for key, value in spec["volumes_by_mode_mm"].items()))
    else:
        factory = factory_values(spec, mode)["build_volume_mm"]
        size = axes(factory) + "  [factory]" if factory else "to be confirmed"
    if defaults.get("nozzle_mm") is not None:
        nozzle = f"{defaults['nozzle_mm']:g} mm  [confirmed]"
    elif spec.get("factory_nozzle_mm") is not None:
        nozzle = f"{spec['factory_nozzle_mm']:g} mm  [factory default, installed nozzle not confirmed]"
    else:
        nozzle = "to be confirmed"
    filament = defaults.get("filament")
    filament = [filament] if isinstance(filament, str) else filament
    lines = [f"Saved printer {name!r}: {spec['name']}"
             + (" (default printer)" if result.get("default_printer") == name else ""),
             f"  build volume  {size}",
             f"  nozzle        {nozzle}",
             f"  filament      {', '.join(filament) if filament else 'to be confirmed'}"]
    missing = [flag for flag, known in (("--nozzle <mm>", defaults.get("nozzle_mm") is not None),
                                        ("--filament <name>", bool(filament))) if not known]
    if missing:
        lines.append(f"Next: python tools/printers.py edit \"{name}\" {' '.join(missing)}")
    if not filament:
        lines.append("Until a filament is set, the dfm commands from print_settings.py run without "
                     "--material: ask the user before the first printability check.")
    return lines


def run(args, root):
    config = root / "config"
    book = catalog(config)
    if args.command == "catalog":
        if not args.query:
            return list(book["models"])
        model_id, record = lookup(book, args.query)
        if record:
            return specifications(book, {"model": model_id})
        matches = [r["name"] for r in book["models"].values()
                   if any(normalized(args.query) in normalized(s) for s in [r["name"], *r["aliases"]])]
        raise SettingsError("請確認完整型號：" + "、".join(matches) if matches else "表中查無此機型，請先查原廠規格。")
    local_path = config / "workshop.local.json"
    if args.command == "list":
        local = local_settings(config)
        return {k: local.get(k) for k in ("default_printer", "printers", "print_defaults")}
    if args.command == "use":
        get_profile(local_settings(config), args.name)
        path = root / "models" / args.model_id / "model.json"
        if path.resolve().parent.parent != (root / "models").resolve() or not path.is_file():
            raise SettingsError(f"Unknown workshop model {args.model_id!r}")
        with editing(path):
            data = read_json(path, root)
            values = data.get("print_overrides") or {}
            if not isinstance(values, dict):
                raise SettingsError(f"{path}: print_overrides must be an object")
            if data.get("printer_profile") != args.name or values.get("printer"):
                for key in ("printer", "nozzle_mm", "build_volume_mm"):
                    values.pop(key, None)
            data["printer_profile"] = args.name
            data["print_overrides"] = values
            save(path, data)
        return {"model": args.model_id, "printer_profile": args.name}
    with editing(local_path):
        local = local_settings(config)
        profiles = local.setdefault("printers", {})
        if args.command == "add":
            name, profile = register(args, book, local, profiles)
        else:
            name = args.name
            profile = get_profile(local, name)
            if args.command == "default":
                local["default_printer"] = name
            else:
                set_values(args, profile, specifications(book, profile))
        save(local_path, local)
        return {"name": name, **profile, "default_printer": local.get("default_printer")}


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("catalog").add_argument("query", nargs="?")
    sub.add_parser("list")
    add = sub.add_parser("add")
    add.add_argument("model")
    add.add_argument("--name", help="local name for this physical machine")
    add.add_argument("--custom", action="store_true")
    add.add_argument("--source", help="official specification URL for an unlisted model")
    add.add_argument("--factory-volume", nargs=3, type=factory_axis, help="factory X Y Z in mm, ? for unknown")
    add.add_argument("--factory-nozzle", type=float)
    edit = sub.add_parser("edit")
    edit.add_argument("name")
    for command in (add, edit):
        command.add_argument("--nozzle", type=float, help="confirmed installed nozzle in mm")
        command.add_argument("--volume", nargs=3, type=float, help="actual usable X Y Z in mm")
        command.add_argument("--confirm-volume", action="store_true")
        command.add_argument("--filament", nargs="+")
        command.add_argument("--mode", choices=["single", "dual"])
    sub.add_parser("default").add_argument("name")
    use = sub.add_parser("use")
    use.add_argument("model_id")
    use.add_argument("name")
    args = parser.parse_args(argv)
    try:
        result = run(args, root)
    except (OSError, SettingsError) as error:
        parser.exit(1, f"printers: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.command == "add":
        # On stderr: stdout stays one JSON object for callers that parse it.
        spec = specifications(catalog(root / "config"), result)
        print("\n".join(added_summary(result, spec)), file=sys.stderr)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
