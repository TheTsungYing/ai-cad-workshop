"""Decide which Bambu Studio presets a slice uses and merge them into complete preset files.

    python tools/slicer_presets.py show
    python tools/slicer_presets.py show desk-cable-clip --filament PETG
    python tools/slicer_presets.py remember
    python tools/slicer_presets.py set-filament PETG "Generic PETG @BBL A1"

The order is: the workshop's remembered presets, then Bambu Studio's current selection (only for
the workshop's own machine; remembered on first use), then the machine's factory defaults. The
remembered presets live in config/workshop.local.json, under the named device or, for an
unbound legacy setup, at the top level.
"""

import argparse
from datetime import date
import glob
import json
import os
from pathlib import Path
import sys

if __package__:
    from . import check_setup, print_checks, print_settings, printers
else:
    import check_setup
    import print_checks
    import print_settings
    import printers

ROOT = Path(__file__).resolve().parents[1]
APP = "Bambu Studio"
KINDS = ("machine", "process", "filament")
RECORD = "工作室紀錄"
CURRENT = "Bambu Studio 目前選擇"
FACTORY = "原廠預設"
INFERRED = "推定"
DEFAULT_MATERIAL = "PLA"

SettingsError = printers.SettingsError


# ---------------------------------------------------------------------------
# Where Bambu Studio keeps its presets


def studio_dirs():
    """Return Bambu Studio's settings folder, install folder and executable (None when absent)."""
    home = Path.home()
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        config = Path(appdata) / "BambuStudio" if appdata else None
    elif sys.platform == "darwin":
        config = home / "Library" / "Application Support" / "BambuStudio"
    else:
        config = home / ".config" / "BambuStudio"
    executable = check_setup.find_app("bambu-studio", "Bambu Studio/bambu-studio.exe",
                                      "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio",
                                      override=check_setup.BAMBU_STUDIO_ENV)
    install = None
    if executable:
        exe = Path(executable).resolve()
        # Windows: next to the exe. macOS: BambuStudio.app/Contents (Resources/profiles).
        # Linux: next to the binary or under share/.
        for folder in (exe.parent, exe.parent.parent, exe.parent.parent / "share" / "BambuStudio",
                       exe.parent.parent / "share" / "bambu-studio"):
            if (folder / "resources" / "profiles").is_dir():
                install = folder
                break
    return {"config": config if config and config.is_dir() else None,
            "install": install,
            "executable": str(executable) if executable else None}


def vendor_folders(base):
    if not base or not Path(base).is_dir():
        return []
    folders = [f for f in Path(base).iterdir() if f.is_dir()]
    return sorted(folders, key=lambda f: (f.name != "BBL", f.name))


def search_folders(kind, dirs, include_user=True):
    """Folders holding presets of this kind, in search order: user, settings system, install."""
    if kind not in KINDS:
        raise SettingsError(f"unknown preset kind {kind!r}; use one of {', '.join(KINDS)}")
    config = Path(dirs["config"]) if dirs.get("config") else None
    install = Path(dirs["install"]) if dirs.get("install") else None
    folders = []
    if config and include_user and (config / "user").is_dir():
        folders += sorted(user / kind for user in (config / "user").iterdir() if user.is_dir())
    if config:
        folders += [vendor / kind for vendor in vendor_folders(config / "system")]
    if install:
        folders += [vendor / kind for vendor in vendor_folders(install / "resources" / "profiles")]
    return [folder for folder in folders if folder.is_dir()]


def find_preset(kind, name, dirs):
    """Return the first preset file of this kind and name; user presets shadow system ones."""
    if not isinstance(name, str) or not name.strip():
        raise SettingsError(f"invalid {kind} preset name {name!r}")
    for folder in search_folders(kind, dirs):
        direct = folder / f"{name}.json"
        if direct.is_file():
            return direct
        found = next((p for p in sorted(folder.rglob(glob.escape(name) + ".json")) if p.is_file()), None)
        if found:
            return found
    raise SettingsError(f"找不到 {APP} 的{kind}設定檔 {name!r}")


def preset_finder(kind, dirs):
    """find_preset() for many lookups of one kind: the folders are read once, here.

    The first file wins in the same order as there: folder by folder, a file directly in the folder
    before one in a subfolder, those sorted. A name that is not in the index goes to find_preset().
    """
    index = {}
    for folder in search_folders(kind, dirs):
        files = sorted(folder.rglob("*.json"))
        for path in [p for p in files if p.parent == folder] + [p for p in files if p.parent != folder]:
            key = os.path.normcase(path.name[:-len(".json")])  # Windows finds a file in any letter case
            if key not in index and path.is_file():
                index[key] = path

    def find(kind_, name, dirs_):
        if kind_ == kind and isinstance(name, str):
            found = index.get(os.path.normcase(name))
            if found:
                return found
        return find_preset(kind_, name, dirs_)

    return find


def _merge(kind, name, dirs, chain, find):
    if name in chain:
        raise SettingsError(f"{kind}設定檔 {chain[0]!r} 的繼承出現循環：{' -> '.join(chain + (name,))}")
    try:
        path = find(kind, name, dirs)
    except SettingsError:
        if chain:
            raise SettingsError(f"{kind}設定檔 {chain[0]!r} 所依據的 {name!r} 找不到"
                                f"（{' -> '.join(chain + (name,))}）") from None
        raise
    data = printers.read_json(path, path.parent)
    chain = chain + (name,)
    merged = {}
    parent = data.get("inherits")
    if parent:
        if not isinstance(parent, str):
            raise SettingsError(f"{path}: inherits must be a preset name")
        merged.update(_merge(kind, parent, dirs, chain, find))
    included = data.get("include") or []
    if not isinstance(included, list) or not all(isinstance(n, str) and n for n in included):
        raise SettingsError(f"{path}: include must be a list of preset names")
    for other in included:
        merged.update(_merge(kind, other, dirs, chain, find))
    merged.update({k: v for k, v in data.items() if k not in ("inherits", "include")})
    return merged


def flatten(kind, name, dirs, find=None):
    """Merge `inherits` then `include` (parents first, the preset itself last) into one dict."""
    merged = _merge(kind, name, dirs, (), find or find_preset)
    merged["inherits"] = ""
    merged["name"] = name
    return merged


def current_selection(dirs):
    """Return Bambu Studio's last selected presets from BambuStudio.conf, or None."""
    if not dirs.get("config"):
        return None
    path = Path(dirs["config"]) / "BambuStudio.conf"
    try:
        text = path.read_text(encoding="utf-8-sig")
        # The JSON is followed by a checksum line: cut after the last closing brace.
        data = json.loads(text[:text.rindex("}") + 1])
    except (OSError, UnicodeError, ValueError):
        return None
    presets = data.get("presets") if isinstance(data, dict) else None
    if not isinstance(presets, dict):
        return None
    machine, process = presets.get("machine"), presets.get("process")
    filaments = presets.get("filaments")
    if not isinstance(machine, str) or not machine.strip():
        return None
    if not isinstance(process, str) or not process.strip():
        process = None
    if not isinstance(filaments, list):
        filaments = []
    return {"machine": machine, "process": process,
            "filaments": [f for f in filaments if isinstance(f, str) and f.strip()]}


# ---------------------------------------------------------------------------
# Presets and materials


def single(value):
    if isinstance(value, list):
        value = value[0] if value else None
    return value if isinstance(value, str) else None


def filament_type(flat):
    value = single(flat.get("filament_type"))
    return value.strip() if value else None


def same_material(left, right):
    return bool(left and right) and left.strip().casefold() == right.strip().casefold()


def nozzle_text(value):
    return print_settings.format_number(value)


def generic_candidates(material, machine, dirs):
    """System `Generic ` filament presets for this machine whose flattened type is the material."""
    seen, matches = set(), []
    find = preset_finder("filament", dirs)  # hundreds of presets, each with several parents
    for folder in search_folders("filament", dirs, include_user=False):
        for path in sorted(folder.rglob("Generic *.json")):
            name = path.stem
            if name in seen:
                continue
            seen.add(name)
            try:
                flat = flatten("filament", name, dirs, find)
            except SettingsError:
                continue
            compatible = flat.get("compatible_printers") or []
            if (str(flat.get("instantiation", "true")).lower() != "false"
                    and isinstance(compatible, list) and machine in compatible
                    and same_material(filament_type(flat), material)):
                matches.append(name)
    if len(matches) > 1:
        # "Generic PLA High Speed" and "Generic PLA Silk" are PLA too: prefer the plain one.
        plain = [n for n in matches if n.split(" @")[0].casefold() == f"generic {material}".casefold()]
        if len(plain) == 1:
            return plain
    return matches


def lookup_filament(filaments, material):
    for key, name in (filaments or {}).items():
        if same_material(key, material):
            return name
    return None


def filament_map(names, dirs, warnings):
    """Map each preset's flattened filament_type to the first preset of that type."""
    result = {}
    for name in names:
        try:
            kind = filament_type(flatten("filament", name, dirs))
        except SettingsError as error:
            warnings.append(f"{APP} 目前選的耗材設定無法讀取：{error}")
            continue
        if kind and not lookup_filament(result, kind):
            result[kind] = name
    return result


# ---------------------------------------------------------------------------
# Workshop record


def stored_at(device):
    return f"printers.{device}.slicer_presets" if device else "slicer_presets"


def holder_of(local, device):
    return printers.get_profile(local, device) if device else local


def read_record(holder, where):
    record = holder.get("slicer_presets")
    if record is None:
        return None
    if not isinstance(record, dict):
        raise SettingsError(f"{where} must be an object")
    for key in ("machine", "process"):
        if record.get(key) is not None and not (isinstance(record[key], str) and record[key].strip()):
            raise SettingsError(f"{where}.{key} must be a preset name")
    filaments = record.get("filaments", {})
    if not isinstance(filaments, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in filaments.items()):
        raise SettingsError(f"{where}.filaments must map materials to preset names")
    return record


def store(config_dir, device, update):
    """Replace the remembered record under the file lock; update(old record or None) -> new."""
    path = Path(config_dir) / "workshop.local.json"
    with printers.editing(path):
        local = printers.local_settings(Path(config_dir))
        holder = holder_of(local, device)
        record = update(read_record(holder, stored_at(device)))
        holder["slicer_presets"] = record
        printers.save(path, local)
    return record


def workshop(config_dir, model_json, root):
    settings = print_settings.resolve(config_dir, model_json, root, no_project=True)
    config_dir = Path(config_dir)
    book = printers.catalog(config_dir) if (config_dir / "printer-catalog.json").is_file() else {"models": {}}
    printer = settings["effective"]["printer"]
    if printer:
        _, spec = printers.lookup(book, printer)
        printer = spec["name"] if spec else printer
    return settings, book, printer, settings["effective"]["nozzle_mm"], settings.get("printer_profile")


def describe_selection(machine, process, filaments):
    return " / ".join([machine or "?", process or "?", *filaments])


def machine_warnings(flat, book, printer, nozzle):
    warnings = []
    model = single(flat.get("printer_model"))
    if printer and model and not print_checks.same_machine(book, model, printer):
        warnings.append(f"機型設定檔 {flat['name']} 的機型是 {model}，工作室的有效機型是 {printer}。")
    diameter = print_checks.positive(single(flat.get("nozzle_diameter")))
    if nozzle and diameter and abs(diameter - float(nozzle)) > 1e-6:
        warnings.append(f"機型設定檔 {flat['name']} 的噴嘴是 {nozzle_text(diameter)} mm，"
                        f"工作室的有效噴嘴是 {nozzle_text(nozzle)} mm。")
    return warnings


def selected_filaments(current, material, machine, dirs):
    """Bambu Studio's selected filament presets of this material that fit the machine to be sliced for."""
    names = []
    for name in dict.fromkeys(current["filaments"] if current else []):
        flat = flatten_or_empty(name, dirs)
        compatible = flat.get("compatible_printers") or []
        fits = current["machine"] == machine or not isinstance(compatible, list) or not compatible or machine in compatible
        if fits and same_material(filament_type(flat), material):
            names.append(name)
    return names


def set_filament_command(material, preset, config_dir, model_json, root, device):
    """The command that remembers `preset`, on the device this model is sliced for."""
    command = f'python tools/slicer_presets.py set-filament {material} "{preset}"'
    if model_json is not None and device != printers.local_settings(Path(config_dir)).get("default_printer"):
        folder = printers.show_path(Path(model_json).parent, root)
        command += f' --model "{folder}"' if " " in folder else f" --model {folder}"
    return command


# ---------------------------------------------------------------------------
# Decision


def choose(config_dir, model_json=None, root=ROOT, filament=None, dirs=None, remember=True):
    """Decide the machine, process and filament presets for one slice."""
    config_dir = Path(config_dir)
    dirs = studio_dirs() if dirs is None else dirs
    settings, book, printer, nozzle, device = workshop(config_dir, model_json, root)
    local = printers.local_settings(config_dir)
    record = read_record(holder_of(local, device), stored_at(device))
    record_filaments = dict((record or {}).get("filaments") or {})

    if filament:
        material, material_source = filament, "命令列"
    elif settings["effective"]["filament"]:
        material = settings["effective"]["filament"][0]
        from_model = model_json is not None and settings["sources"]["filament"] == printers.show_path(model_json, root)
        material_source = "模型設定" if from_model else "工作室設定"
    elif record_filaments:
        material, material_source = next(iter(record_filaments)), RECORD
    else:
        material, material_source = DEFAULT_MATERIAL, "預設"

    result = {"status": "undecided", "reason": None, "app": APP, "machine": None, "process": None,
              "filament": None, "material": material, "material_source": material_source,
              "sources": {"machine": None, "process": None, "filament": None},
              "warnings": list(settings.get("warnings", [])), "remembered": False,
              "printer_profile": device, "stored_at": stored_at(device),
              "printer": printer, "nozzle_mm": nozzle}
    warnings = result["warnings"]
    current = current_selection(dirs)
    filaments, filament_sources = {}, {}
    for key, name in record_filaments.items():
        filaments[key], filament_sources[key] = name, RECORD
    factory_filament = None

    if record and record.get("machine") and record.get("process"):
        # 1. The workshop's record.
        result.update(machine=record["machine"], process=record["process"])
        result["sources"].update(machine=RECORD, process=RECORD)
        try:
            flatten("process", record["process"], dirs)
        except SettingsError as error:
            result["reason"] = f"{stored_at(device)} 記的設定無法使用：{error}。請用 remember 更新。"
            return result
        if current:
            # Of the filaments only this slice's material counts: the others change nothing here.
            recorded = lookup_filament(record_filaments, material)
            selected = lookup_filament(filament_map(current["filaments"], dirs, []), material)
            if (current["machine"] != record["machine"] or current["process"] != record["process"]
                    or (recorded and selected and recorded != selected)):
                warnings.append(f"{APP} 目前選的是 {describe_selection(current['machine'], current['process'], current['filaments'])}，"
                                f"與工作室紀錄不同；本次沿用工作室紀錄，要更新請執行 slicer_presets.py remember。")
    elif current:
        # 2. Bambu Studio's current selection, only for the workshop's own machine.
        try:
            flat = flatten("machine", current["machine"], dirs)
            if current["process"] is None:
                raise SettingsError(f"{APP} 沒有記錄目前的列印設定")
            flatten("process", current["process"], dirs)
        except SettingsError as error:
            warnings.append(f"{APP} 目前的選擇無法使用：{error}")
            flat = None
        model = single(flat.get("printer_model")) if flat else None
        diameter = print_checks.positive(single(flat.get("nozzle_diameter"))) if flat else None
        if flat and printer and not (model and print_checks.same_machine(book, model, printer)):
            warnings.append(f"{APP} 目前選的機型是 {model or current['machine']}，與工作室的有效機型 {printer} 不同，未採用。")
        elif flat and nozzle and diameter and abs(diameter - float(nozzle)) > 1e-6:
            # A different nozzle slices differently: fall back to the factory preset of the workshop's nozzle.
            warnings.append(f"{APP} 目前選的噴嘴是 {nozzle_text(diameter)} mm，與工作室的有效噴嘴 "
                            f"{nozzle_text(nozzle)} mm 不同，未採用。")
        elif flat:
            result.update(machine=current["machine"], process=current["process"])
            result["sources"].update(machine=CURRENT, process=CURRENT)
            current_map = filament_map(current["filaments"], dirs, warnings)
            for key, name in current_map.items():
                if not lookup_filament(filaments, key):
                    filaments[key], filament_sources[key] = name, CURRENT
            new = {"app": APP, "machine": current["machine"], "process": current["process"],
                   "filaments": dict(filaments), "source": "BambuStudio.conf",
                   "read_on": date.today().isoformat()}
            if remember:
                def update(old):
                    kept = dict((old or {}).get("filaments") or {})
                    kept.update({k: v for k, v in new["filaments"].items() if not lookup_filament(kept, k)})
                    return {**(old or {}), **new, "filaments": kept}
                store(config_dir, device, update)
                result["remembered"] = True
                warnings.append(f"已將 {APP} 目前選擇記入 {stored_at(device)}："
                                f"{describe_selection(new['machine'], new['process'], list(new['filaments'].values()))}")
            else:
                warnings.append(f"採用 {APP} 目前選擇，尚未記入工作室；第一次切片或執行 remember 時會記下。")

    if result["machine"] is None and printer and nozzle:
        # 3. Factory defaults of the workshop's machine and nozzle. Never remembered.
        name = f"{printer} {nozzle_text(nozzle)} nozzle"
        try:
            flat = flatten("machine", name, dirs)
            process = single(flat.get("default_print_profile"))
            if not process:
                raise SettingsError(f"{name} 沒有 default_print_profile")
            flatten("process", process, dirs)
            result.update(machine=name, process=process)
            result["sources"].update(machine=FACTORY, process=FACTORY)
            factory_filament = single(flat.get("default_filament_profile"))
        except SettingsError as error:
            warnings.append(f"找不到可用的原廠預設：{error}")

    if result["machine"] is None:
        # 4. Nothing to slice with.
        missing = "沒有工作室紀錄" + ("" if current else f"、讀不到 {APP} 的目前選擇")
        if not (printer and nozzle):
            missing += "、工作室沒有設定機型與噴嘴"
        result["reason"] = f"無法決定切片設定：{missing}。"
        return result

    try:
        machine_flat = flatten("machine", result["machine"], dirs)
    except SettingsError as error:
        result["reason"] = f"{stored_at(device)} 記的設定無法使用：{error}。請用 remember 更新。"
        return result
    warnings.extend(machine_warnings(machine_flat, book, printer, nozzle))

    # Filament preset for the material.
    chosen = lookup_filament(filaments, material)
    if chosen:
        key = next(k for k in filaments if same_material(k, material))
        source = filament_sources[key]
    elif factory_filament and same_material(filament_type(flatten_or_empty(factory_filament, dirs)), material):
        chosen, source = factory_filament, FACTORY
    else:
        candidates = generic_candidates(material, result["machine"], dirs)
        selected = selected_filaments(current, material, result["machine"], dirs)
        commands = " 或 ".join(f"`{set_filament_command(material, name, config_dir, model_json, root, device)}`"
                              for name in selected)
        hint = f"{APP} 目前選的 {material} 耗材設定是 {'、'.join(selected)}；要用它請在工作室根目錄執行 {commands}。" if selected else ""
        if len(candidates) == 1:
            chosen, source = candidates[0], INFERRED
            if selected and chosen not in selected:
                warnings.append(f"{material} 的耗材設定是推定的 {chosen}，工作室沒有紀錄。{hint}")
        elif not candidates:
            result["reason"] = (f"找不到適用 {result['machine']} 的 {material} 耗材設定（Generic 開頭、"
                                f"filament_type 相符）。請用 set-filament {material} \"<設定檔名稱>\" 指定。{hint}")
            return result
        else:
            result["reason"] = (f"{material} 有多個可用的耗材設定：{'、'.join(candidates)}。"
                                f"請用 set-filament {material} \"<設定檔名稱>\" 指定。{hint}")
            result["candidates"] = candidates
            return result
    try:
        flat = flatten("filament", chosen, dirs)
    except SettingsError as error:
        result["reason"] = f"耗材設定無法使用：{error}"
        return result
    if not same_material(filament_type(flat), material):
        warnings.append(f"耗材設定 {chosen} 的類型是 {filament_type(flat)}，不是 {material}。")
    compatible = flat.get("compatible_printers") or []
    if isinstance(compatible, list) and compatible and result["machine"] not in compatible:
        warnings.append(f"耗材設定 {chosen} 未列出相容機型 {result['machine']}。")
    result.update(status="ok", filament=chosen, material=filament_type(flat) or material)
    result["sources"]["filament"] = source
    return result


def check_layer_height(config_dir, model_json=None, root=ROOT, dirs=None, project=None, no_project=False,
                       device_name=None):
    """The layer height this slice would use, for the printability check. Never writes the record.

    Order, as slice_report.py slices: the model's slicer_overrides.layer_height, the settings
    layers' layer_height_mm, the Bambu Studio project, then the process preset choose() picks.
    """
    config_dir = Path(config_dir)
    result = {"mm": None, "origin": None, "source": None, "note": None}
    notes, warnings = [], []

    def done():
        if notes:
            result["note"] = "；".join(notes)
        if warnings:
            result["warnings"] = warnings
        return result

    model = printers.read_json(model_json, root) if model_json else {}
    where = printers.show_path(model_json, root) if model_json else None
    overrides = model.get("slicer_overrides")
    override = print_checks.positive(overrides.get("layer_height")) if isinstance(overrides, dict) else None
    settings = print_settings.resolve(config_dir, model_json, root, device_name=device_name, no_project=True)
    setting = settings["effective"].get("layer_height_mm")
    if override is not None:
        result.update(mm=override, origin="slicer_override",
                      source=f"模型覆寫 slicer_overrides.layer_height（{where}）")
        if setting is not None and abs(float(setting) - override) > 1e-9:
            warnings.append(f"slicer_overrides.layer_height 是 {print_settings.format_number(override)} mm，"
                            f"{settings['sources']['layer_height_mm']} 的 layer_height_mm 是 "
                            f"{print_settings.format_number(setting)} mm；切片以 slicer_overrides 為準。")
        return done()
    if setting is not None:
        result.update(mm=float(setting), origin="setting", source=settings["sources"]["layer_height_mm"])
        return done()

    book = printers.catalog(config_dir) if (config_dir / "printer-catalog.json").is_file() else {"models": {}}
    model_dir = Path(model_json).parent if model_json else None
    # A withdrawn release's project is passed over here as it is for the slice; the reminders go
    # out with this result so that a caller that looks up no project itself still shows them.
    candidates, reminders = (print_settings.saved_projects(model_dir, project, root)
                             if model_dir and not no_project else ([], []))
    warnings.extend(reminders)
    if len(candidates) > 1:
        notes.append("有多個 Bambu Studio 專案檔，選定專案檔後才能決定層高")
        return done()
    if candidates:
        inspected = print_checks.inspect_project(model_dir / candidates[0], book)
        if "error" in inspected:
            notes.append(f"專案檔 {candidates[0]} 無法讀取（{inspected['error']}）")
        elif inspected.get("layer_height_mm") is None:
            notes.append(f"專案檔 {candidates[0]} 沒有可用的 layer_height")
        else:
            result.update(mm=inspected["layer_height_mm"], origin="project", source=f"專案檔 {candidates[0]}")
            return done()

    bound = model.get("printer_profile") if model_json else printers.local_settings(config_dir).get("default_printer")
    if device_name and device_name != bound:
        notes.append(f"臨時設備 {device_name} 的層高待確認")
        return done()
    dirs = studio_dirs() if dirs is None else dirs
    if not dirs.get("config") and not dirs.get("install"):
        notes.append(f"找不到 {APP} 的設定資料夾，無法讀取列印設定檔的層高")
        return done()
    try:
        choice = choose(config_dir, model_json, root, dirs=dirs, remember=False)
        if not choice["process"]:
            raise SettingsError(choice["reason"] or "無法決定列印設定檔")
        value = flatten("process", choice["process"], dirs).get("layer_height")
    except SettingsError as error:
        notes.append(f"無法讀取列印設定檔的層高：{str(error).rstrip('。')}")
        return done()
    mm = print_checks.positive((value or [None])[0] if isinstance(value, list) else value)
    if mm is None:
        notes.append(f"列印設定檔 {choice['process']} 沒有可用的 layer_height")
        return done()
    result.update(mm=mm, origin="preset", source=f"列印設定檔 {choice['process']}（{choice['sources']['process']}）")
    return done()


def flatten_or_empty(name, dirs):
    try:
        return flatten("filament", name, dirs)
    except SettingsError:
        return {}


def write_presets(choice, out_dir, dirs=None):
    """Write the complete machine, process and filament presets of a decided choice."""
    if choice.get("status") != "ok":
        raise SettingsError(choice.get("reason") or "切片設定尚未決定")
    dirs = studio_dirs() if dirs is None else dirs
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {}
    for kind in KINDS:
        path = out_dir / f"{kind}.json"
        flat = flatten(kind, choice[kind], dirs)
        # A preset the user saved without a parent has no type, and the slicer refuses a file
        # without either key (-5, "The input preset file is invalid").
        for key, value in (("type", kind), ("from", "User")):
            if not flat.get(key):
                flat[key] = value
        path.write_text(json.dumps(flat, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        paths[kind] = path
    return paths


# ---------------------------------------------------------------------------
# Presets for a project file

# Who a preset is, not how it prints: never listed as a change from its system preset.
IDENTITY_KEYS = {"name", "from", "type", "inherits", "include", "version", "instantiation", "setting_id",
                 "filament_id", "base_id", "user_id", "description", "renamed_from", "is_custom_defined",
                 "print_settings_id", "filament_settings_id", "printer_settings_id", "different_settings_to_system",
                 "compatible_printers", "compatible_printers_condition",
                 "compatible_prints", "compatible_prints_condition"}
# Settings of the project itself: Bambu Studio keeps them without listing them.
PROJECT_KEYS = {"curr_bed_type"}


def system_parent(kind, name, dirs):
    """The system preset this one builds on (itself when it is one); None when saved without a parent."""
    user = Path(dirs["config"]) / "user" if dirs.get("config") else None
    seen = set()
    while name:
        if name in seen:
            raise SettingsError(f"{kind}設定檔 {name!r} 的繼承出現循環")
        seen.add(name)
        path = find_preset(kind, name, dirs)
        if user is None or user not in path.parents:
            return name
        name = printers.read_json(path, path.parent).get("inherits")
    return None


def kinds_of(key, flats, dirs):
    """The preset kinds a setting belongs to, or an empty list when no preset names it.

    The chosen presets do not name every setting: one they leave at its built-in default is looked up
    in all the installed presets.
    """
    kinds = [kind for kind in KINDS if key in flats[kind]]
    if kinds:
        return kinds
    word = json.dumps(key).encode()
    for kind in KINDS:
        for folder in search_folders(kind, dirs, include_user=False):
            for path in folder.rglob("*.json"):
                try:
                    text = path.read_bytes()
                    if word in text and key in json.loads(text.decode("utf-8-sig")):
                        return [kind]
                except (OSError, UnicodeError, ValueError, TypeError):
                    continue
    return []


def write_project_presets(choice, out_dir, keys, dirs=None):
    """Write the chosen presets so that a project exported with them keeps its settings when opened.

    Bambu Studio reloads the system preset named by `inherits` when it opens a project and keeps only
    the settings listed in `different_settings_to_system`. Listed here: what a saved preset changed
    from its system preset, and `keys`, the settings overridden for this export. A preset without a
    system preset keeps an empty `inherits` and lists `keys` only.

    Returns the paths, the two fields per kind, and the keys whose kind is a guess.
    """
    dirs = studio_dirs() if dirs is None else dirs
    paths = write_presets(choice, out_dir, dirs)
    flats = {kind: json.loads(paths[kind].read_text(encoding="utf-8")) for kind in KINDS}
    listed, unknown = {kind: [] for kind in KINDS}, []
    parents = {kind: system_parent(kind, choice[kind], dirs) for kind in KINDS}
    for kind in KINDS:
        if parents[kind] and parents[kind] != choice[kind]:
            base = flatten(kind, parents[kind], dirs)
            listed[kind] = sorted(k for k, v in flats[kind].items() if k not in IDENTITY_KEYS and v != base.get(k))
    for key in dict.fromkeys(keys):
        if key in PROJECT_KEYS:
            continue
        kinds = kinds_of(key, flats, dirs)
        if not kinds:
            # Some valid settings are in no preset file; nearly all of those are print settings.
            unknown.append(key)
            kinds = ["filament" if key.startswith("filament_") else "process"]
        for kind in kinds:
            if key not in listed[kind]:
                listed[kind].append(key)
    for kind in KINDS:
        flat = {**flats[kind], "from": "User", "inherits": parents[kind] or ""}
        if listed[kind]:
            # A list with one text: that is how the slicer reads it.
            flat["different_settings_to_system"] = [";".join(listed[kind])]
        paths[kind].write_text(json.dumps(flat, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"paths": paths, "inherits": {kind: parents[kind] or "" for kind in KINDS}, "listed": listed,
            "unknown": unknown}


def write_system_presets(choice, out_dir, dirs=None):
    """Write the system presets behind the chosen ones: what Bambu Studio reloads when it opens a project.

    A preset without a system preset is written as it is saved.
    """
    dirs = studio_dirs() if dirs is None else dirs
    return write_presets({**choice, **{kind: system_parent(kind, choice[kind], dirs) or choice[kind]
                                       for kind in KINDS}}, out_dir, dirs)


# ---------------------------------------------------------------------------
# Commands that change the record


def remember_current(config_dir, model_json=None, root=ROOT, dirs=None):
    """Store Bambu Studio's current selection, replacing the remembered machine and process."""
    config_dir = Path(config_dir)
    dirs = studio_dirs() if dirs is None else dirs
    _, book, printer, nozzle, device = workshop(config_dir, model_json, root)
    current = current_selection(dirs)
    if not current or not current["process"]:
        raise SettingsError(f"讀不到 {APP} 目前選的設定（BambuStudio.conf）。請先開 {APP} 選好機型、列印設定與耗材。")
    flat = flatten("machine", current["machine"], dirs)
    flatten("process", current["process"], dirs)
    model = single(flat.get("printer_model"))
    if printer and not (model and print_checks.same_machine(book, model, printer)):
        raise SettingsError(f"{APP} 目前選的機型是 {model or current['machine']}，與工作室的有效機型 {printer} 不同。"
                            f"請在 {APP} 改選，或先用 printers.py 更新工作室的設備。")
    warnings = machine_warnings(flat, book, printer, nozzle)
    current_map = filament_map(current["filaments"], dirs, warnings)

    def update(old):
        kept = {k: v for k, v in ((old or {}).get("filaments") or {}).items() if not lookup_filament(current_map, k)}
        return {**(old or {}), "app": APP, "machine": current["machine"], "process": current["process"],
                "filaments": {**kept, **current_map}, "source": "BambuStudio.conf",
                "read_on": date.today().isoformat()}

    record = store(config_dir, device, update)
    result = {"stored_at": stored_at(device), "slicer_presets": record}
    if warnings:
        result["warnings"] = warnings
    return result


def set_filament(config_dir, material, preset, model_json=None, root=ROOT, dirs=None):
    """Remember the filament preset to use for one material after checking its filament_type."""
    config_dir = Path(config_dir)
    dirs = studio_dirs() if dirs is None else dirs
    _, _, _, _, device = workshop(config_dir, model_json, root)
    flat = flatten("filament", preset, dirs)
    kind = filament_type(flat)
    if not same_material(kind, material):
        raise SettingsError(f"耗材設定 {preset!r} 的 filament_type 是 {kind or '未設定'}，不是 {material}。")

    def update(old):
        filaments = {k: v for k, v in ((old or {}).get("filaments") or {}).items() if not same_material(k, kind)}
        filaments[kind] = preset
        return {"app": APP, **(old or {}), "filaments": filaments}

    record = store(config_dir, device, update)
    result = {"stored_at": stored_at(device), "slicer_presets": record}
    compatible = flat.get("compatible_printers") or []
    machine = record.get("machine")
    if machine and isinstance(compatible, list) and compatible and machine not in compatible:
        result["warnings"] = [f"耗材設定 {preset} 未列出相容機型 {machine}。"]
    return result


# ---------------------------------------------------------------------------
# CLI


def format_text(result, model):
    lines = [f"Slicer presets ({APP}) for {model or 'the workshop'}:"]
    if result["status"] == "ok":
        for kind in KINDS:
            lines.append(f"  {kind:<9} {result[kind]}  [{result['sources'][kind]}]")
        lines.append(f"  {'material':<9} {result['material']}  [{result['material_source']}]")
    else:
        lines.append(f"  無法決定：{result['reason']}")
    lines.extend("提醒：" + message for message in result["warnings"])
    return "\n".join(lines)


def main(argv=None, root=ROOT, dirs=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    show = sub.add_parser("show", help="show the presets the next slice would use (never writes)")
    show.add_argument("model", nargs="?", help="model id (models/, then examples/), model folder, or model.json")
    show.add_argument("--filament", help="material to slice with, e.g. PETG")
    show.add_argument("--json", action="store_true")
    remember = sub.add_parser("remember", help="store Bambu Studio's current selection")
    remember.add_argument("model", nargs="?", help="store for the device this model is bound to")
    setter = sub.add_parser("set-filament", help="remember the filament preset for a material")
    setter.add_argument("material")
    setter.add_argument("preset")
    setter.add_argument("--model", help="store for the device this model is bound to")
    args = parser.parse_args(argv)
    config = Path(root) / "config"
    try:
        model_json = print_settings.find_model(args.model, root) if args.model else None
        if args.command == "show":
            result = choose(config, model_json, root, filament=args.filament, dirs=dirs, remember=False)
        elif args.command == "remember":
            result = remember_current(config, model_json, root, dirs=dirs)
        else:
            result = set_filament(config, args.material, args.preset, model_json, root, dirs=dirs)
    except (OSError, SettingsError) as error:
        parser.exit(1, f"slicer_presets: {error}\n")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.command == "show" and not args.json:
        print(format_text(result, args.model))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
