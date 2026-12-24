"""Export a Bambu Studio project with the workshop's settings and every part on one plate.

Run from the model folder; each file is given with the number of copies, axes in the print orientation:
    python ../../tools/export_project.py desk-cable-clip --plate work/r002-build/clip.step=4 --output work/r002-build/project
    python ../../tools/export_project.py pen-box --plate work/r001/body.step=1 work/r001/lid.step=1 --output work/r001/project
    python ../../tools/export_project.py pen-box --plate work/r001/lid.stl=2 --output work/r001/lids --filament PETG

The settings are the ones slice_report.py uses without a saved project: the workshop's presets, the
model's slicer_overrides, its layer height and the machine's plate. The project also names the system
presets behind them and lists every changed setting. Without that, Bambu Studio puts the system
values back when the project is opened.

STEP files are meshed at 0.01 mm (the cad server must be running): this mesh is what gets printed.
Every mesh must be closed. Bambu Studio arranges the parts and may turn them about Z, never tilt them.
The project is then read back (the two fields, the settings, parts, heights, one plate) and sliced
once more with --uptodate, which reloads the system presets as opening it does. Only a project that
passes is written into the output folder, where an existing one is never replaced. export-report.json
has the details. The user still opens the project and checks it before printing.
Whether the parts need support is not checked here: that is slice_report.py's 需要支撐. This tool only
says whether the project turns support on and whether the plate then got any.
Exit codes: 0 exported, 1 failed or a check did not pass, 3 skipped (no Bambu Studio, or no settings
decided), 4 the parts do not fit on one plate, 5 a mesh is not closed.
"""

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import sys

if __package__:
    from . import file_record, print_settings, printers, releases, slice_report as sr, slicer_presets, unpack_3mf
else:
    import file_record
    import print_settings
    import printers
    import releases
    import slice_report as sr
    import slicer_presets
    import unpack_3mf

ROOT = Path(__file__).resolve().parents[1]
APP = sr.APP
REPORT_NAME = "export-report.json"
TOLERANCE_MM = 0.01
KINDS = ("process", "filament", "machine")  # the order of the two fields in a project
KIND_TEXT = {"process": "列印設定", "filament": "耗材", "machine": "機型"}
FAILED, SKIPPED, DOES_NOT_FIT, MESH_NOT_CLOSED = 1, 3, 4, sr.MESH_NOT_CLOSED
EXIT_TEXT = {
    0: "專案已匯出並通過回讀，畫面待使用者確認",
    FAILED: "沒有匯出專案，或匯出的專案沒有通過檢查",
    SKIPPED: "沒有匯出專案",
    DOES_NOT_FIT: "零件放不下一盤，沒有匯出專案",
    MESH_NOT_CLOSED: "網格不封閉，沒有匯出專案",
}
NEXT_STEPS = {
    FAILED: "處置：依上面的原因修正後重跑。沒有通過檢查的專案留在 runs/ 供查看，不要交給使用者。",
    SKIPPED: "處置：排除上面的原因後重跑；或由使用者在 Bambu Studio 匯入零件，逐項套用覆寫後另存專案。",
    DOES_NOT_FIT: "處置：減少件數，或分成幾盤各匯出一個專案（每盤用不同的 --output）；單件就放不下時改擺向或拆件。",
    MESH_NOT_CLOSED: "處置：修正模型的破洞後重跑。原件既有的破洞由使用者決定怎麼處理。",
}
NO_OBJECT_ON_PLATE = -50  # result.json: a plate is empty or nothing lies fully inside it
EDGE_MM = 0.01

SettingsError = printers.SettingsError


class Stop(Exception):
    """No project comes out of this run: the exit code and the reason."""

    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code


def plate_item(text):
    """`FILE=COUNT` as (file, count); the count is what follows the last `=`."""
    path, separator, count = text.rpartition("=")
    if not separator or not path or not re.fullmatch(r"[0-9]+", count) or int(count) < 1:
        raise SettingsError(f"--plate 要寫成 <檔案>=<數量>，數量是 1 以上的整數，不是 {text!r}")
    return path, int(count)


def project_name(model, printer_model):
    machine = re.sub(r"[^0-9A-Za-z]+", "-", (printer_model or "").replace("Bambu Lab ", "")).strip("-")
    return f"{model}_{machine}.3mf" if machine else f"{model}.3mf"


def prepare_parts(items, cwd, output, tolerance, converter):
    """The mesh of every file, closed and under its own name: Bambu Studio names the parts after them."""
    folder = output / "meshes"
    folder.mkdir(parents=True, exist_ok=True)
    parts, used = [], set()
    for given, count in items:
        path = (cwd / given).resolve()
        part = sr.new_part(given, path)
        part["stem"] = sr.unique_stem(path, used)
        if path.suffix.lower() not in (".step", ".stp", ".stl"):
            raise Stop(FAILED, f"只接受 STEP 或 STL：{given}")
        sr.prepare_mesh(part, folder, tolerance, converter)
        if part["mesh_error"]:
            raise Stop(FAILED, f"{given}：{part['mesh_error']}")
        mesh = folder / f"{part['stem']}.stl"
        if Path(part["mesh"]) != mesh:
            sr.clear_path(mesh)
            shutil.copyfile(part["mesh"], mesh)
        parts.append({"input": given, "input_file": part["input_file"], "count": count, "mesh": str(mesh),
                      "mesh_checks": part["mesh_checks"], "mesh_closed": part["mesh_closed"],
                      "warnings": part["warnings"]})
    opened = [p for p in parts if p["mesh_closed"] is False]
    if opened:
        raise Stop(MESH_NOT_CLOSED, "；".join(f"{p['input']} {sr.mesh_text(p['mesh_checks'], False)}" for p in opened))
    unread = [p["input"] for p in parts if p["mesh_closed"] is None]
    if unread:
        raise Stop(FAILED, "無法讀取網格：" + "、".join(unread))
    return parts


def run_export(command, args, folder, timeout, name):
    """Write the project without slicing it; run once more when the slicer process crashed."""
    outcome = sr.run_slicer(command, args, folder, timeout)
    if sr.crashed(outcome):
        outcome = sr.run_slicer(command, args, folder, timeout)
    if outcome["error"]:
        raise Stop(FAILED, outcome["error"])
    if outcome["timed_out"]:
        raise Stop(FAILED, "匯出逾時，已結束本次啟動的程序")
    result = {}
    if (folder / "result.json").is_file():
        try:
            result = json.loads((folder / "result.json").read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, ValueError):
            result = {}
    result = result if isinstance(result, dict) else {}
    code = result.get("return_code")
    code = outcome["exit_code"] if code is None else code
    if code in sr.REFUSED_CODES:
        raise Stop(FAILED, f"{APP} 不接受這次的設定（結束碼 {sr.REFUSED_CODES[0]}）；"
                           f"用 slice_report.py --no-project 切其中一件，它會找出是哪一項")
    if code != 0:
        raise Stop(FAILED, f"{APP} 回報錯誤碼 {code}：{result.get('error_string') or '沒有訊息'}")
    if not (folder / name).is_file():
        raise Stop(FAILED, f"{APP} 結束碼 0，但沒有寫出專案檔")
    return folder / name


def plate_problems(objects, area, height):
    """Why the parts are not all on one plate, or an empty list."""
    problems = []
    plates = {o["plate"] for o in objects}
    if len(plates - {None}) > 1:
        problems.append(f"{APP} 把零件分成 {len(plates - {None})} 盤")
    if None in plates:
        problems.append("沒有排上盤面：" + "、".join(o["name"] for o in objects if o["plate"] is None))
    if problems:
        return problems
    for o in objects:
        low, high = o["bounds"]["min"], o["bounds"]["max"]
        if height and high[2] > height + EDGE_MM:
            problems.append(f"{o['name']} 高 {high[2]:.2f} mm，超過成型高度 {print_settings.format_number(height)} mm")
        if area and any(low[i] < min(p[i] for p in area) - EDGE_MM or high[i] > max(p[i] for p in area) + EDGE_MM
                        for i in (0, 1)):
            problems.append(f"{o['name']} 超出盤面")
    return problems


def listed_values(written, flats, overrides):
    """The value every listed setting has to keep: the override, else the chosen preset's."""
    asked = {o["key"]: o["value"] for o in overrides}
    values = {}
    for kind in KINDS:
        for key in written["listed"][kind]:
            values[key] = asked[key] if key in asked else flats[kind].get(key)
    values.update(asked)
    return values


def setting_problems(data, written, wanted):
    """Where the project's two fields or its settings are not what was asked for."""
    problems = []
    fields = {"inherits_group": [written["inherits"][k] for k in KINDS],
              "different_settings_to_system": [";".join(written["listed"][k]) for k in KINDS]}
    for field, expected in fields.items():
        have = data.get(field)
        same = isinstance(have, list) and len(have) == len(expected) and all(
            sorted(str(a).split(";")) == sorted(b.split(";")) for a, b in zip(have, expected))
        if not same:
            problems.append(f"專案的 {field} 是 {have!r}，預期 {expected!r}")
    for key, value in wanted.items():
        if key not in data:
            problems.append(f"專案沒有設定 {key}（預期 {value}）")
        elif not same_value(value, data[key]):
            problems.append(f"專案的 {key} 是 {data[key]}，預期 {value}")
    return problems


def same_value(wanted, have):
    """Whether two preset values are the same: every entry of a list in full, numbers as numbers.

    sr.same_setting() reads the first value only, up to a `;` or `,`: custom G-code would always match.
    """
    if isinstance(have, list) and isinstance(wanted, str) and len(have) > 1:
        wanted = wanted.split(",")
    wanted, have = (value if isinstance(value, list) else [value] for value in (wanted, have))
    return len(wanted) == len(have) and all(same_entry(str(a), str(b)) for a, b in zip(wanted, have))


def same_entry(wanted, have):
    a, b = sr.number(wanted), sr.number(have)
    if a is not None and b is not None:
        return abs(a - b) < 1e-6
    switch = {"true": "1", "false": "0"}
    a, b = (text.replace("\r\n", "\n").strip().casefold() for text in (wanted, have))
    return switch.get(a, a) == switch.get(b, b)


def part_problems(objects, parts):
    """Where the parts in the project are not the ones given: number of each and height."""
    problems = []
    for part in parts:
        name = Path(part["mesh"]).name
        found = [o for o in objects if o["name"] == name]
        count = sum(o["instances"] for o in found)
        if count != part["count"]:
            problems.append(f"{name} 有 {count} 件，預期 {part['count']} 件")
        want = part["mesh_checks"][0]["size_mm"][2]
        for height in sorted({round(o["bounds"]["size"][2], 3) for o in found}):
            if abs(height - want) > sr.HEIGHT_TOLERANCE_MM:
                problems.append(f"{name} 在專案裡高 {height:.2f} mm，輸入網格高 {want:.2f} mm：擺向被改動")
    total, expected = sum(o["instances"] for o in objects), sum(p["count"] for p in parts)
    if total != expected:
        problems.append(f"專案有 {total} 個物件，預期 {expected} 個")
    return problems


def read_project(path):
    try:
        objects = unpack_3mf.unpack(path, frame="plate")["objects"]
    except (unpack_3mf.UnpackError, OSError) as error:
        raise Stop(FAILED, f"無法讀回專案的物件：{error}") from None
    if not objects or any(o["bounds"] is None for o in objects):
        raise Stop(FAILED, "專案裡有沒有網格的物件")
    return sr.project_settings(path), objects


def export(model, items, output, *, root=ROOT, cwd=None, filament=None, tolerance=None, timeout=sr.DEFAULT_TIMEOUT,
           slicer=None, dirs=None, command=None, converter=sr.cad_convert, remember=True):
    """Export one plate and return the report; export-report.json is written into `output`.

    `items` are (file, count) pairs. `command` replaces the slicer executable (tests pass a fake one).
    """
    root = Path(root)
    cwd = Path(cwd) if cwd is not None else Path.cwd()
    config = root / "config"
    model_json = print_settings.find_model(model, root)
    model_dir = model_json.parent
    where = printers.show_path(model_json, root)
    model_data = printers.read_json(model_json, root)
    overrides = sr.slicer_overrides(model_data, where)
    requirements = sr.print_requirements(model_data, where) or {}
    withdrawn = releases.check_status(model_data.get("release_status"), where)
    settings = print_settings.resolve(config, model_json, root, no_project=True)
    output = (cwd / output).resolve()
    if (model_dir / "releases").resolve() in (output, *output.parents):
        raise SettingsError("--output 不能放在 releases/ 裡：已交付的版本維持交付時的內容，請放在 work/")
    # Before anything is written: a project the user may already have changed stays as it is.
    existing = sorted(p.name for p in output.glob("*.3mf"))
    if existing:
        raise SettingsError(f"{output} 已有專案檔 {'、'.join(existing)}，不覆寫；用 --output 指定另一個資料夾")
    output.mkdir(parents=True, exist_ok=True)

    doc = {"format": 1, "tool": "export_project", "model": model_dir.name, "model_json": where, "exit_code": None,
           "reason": None, "created": datetime.now().astimezone().isoformat(timespec="seconds"), "app": APP,
           "app_version": None, "output": str(output), "project": None, "project_file": None, "presets": None,
           "material": None, "material_source": None, "overrides": overrides, "inherits": None, "listed": None,
           "print_requirements": requirements,
           "parts": [], "objects": [], "plate": None, "warnings": releases.missing_notes(model_dir, withdrawn)}
    try:
        build(doc, items, output, root=root, cwd=cwd, config=config, model_json=model_json, overrides=overrides,
              requirements=requirements, withdrawn=withdrawn, settings=settings, filament=filament,
              tolerance=TOLERANCE_MM if tolerance is None else tolerance, timeout=timeout, slicer=slicer, dirs=dirs,
              command=command, converter=converter, remember=remember)
        doc["exit_code"] = 0
    except Stop as stop:
        doc.update(exit_code=stop.code, reason=str(stop))
    except (SettingsError, OSError) as error:
        doc.update(exit_code=FAILED, reason=str(error))
    path = output / REPORT_NAME
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2, default=list) + "\n", encoding="utf-8")
    doc["report_file"] = str(path)
    return doc


def build(doc, items, output, *, root, cwd, config, model_json, overrides, requirements, withdrawn, settings,
          filament, tolerance, timeout, slicer, dirs, command, converter, remember):
    """Fill `doc` step by step; raises Stop where no project can come out."""
    model_dir = model_json.parent
    command, dirs, missing = sr.locate_slicer(command, slicer, dirs, cwd)
    if missing:
        raise Stop(SKIPPED, missing)
    saved, _ = print_settings.saved_projects(model_dir, None, root)
    if saved:
        doc["warnings"].append(f"這個模型已有存好的專案（{'、'.join(saved)}）；本次用工作室的切片設定匯出，"
                               f"沒有採用那個專案裡的設定。")
    got = sr.preset_settings(config, model_json, root, settings, overrides, output / "settings" / "chosen",
                             filament=filament, dirs=dirs, remember=remember)
    print_settings.add_notes(doc["warnings"], got["warnings"])
    doc.update(material=got["material"], material_source=got["material_source"], presets=got["presets"])
    if got["error"]:
        raise Stop(SKIPPED, got["error"])
    overrides, flats, expected = got["overrides"], got["flats"], got["expected"]
    doc["overrides"] = overrides
    written = slicer_presets.write_project_presets(got["choice"], output / "settings" / "project",
                                                   [o["key"] for o in overrides], dirs)
    system = slicer_presets.write_system_presets(got["choice"], output / "settings" / "system", dirs)
    doc.update(inherits=written["inherits"], listed=written["listed"])
    if written["unknown"]:
        doc["warnings"].append(f"覆寫 {'、'.join(written['unknown'])} 不在任何內建設定檔裡，無法確認屬於哪一類設定；"
                               f"開啟專案後請核對這幾項的值。")

    for given, _ in items:
        note = releases.input_note((cwd / given).resolve(), model_dir, withdrawn)
        if note:
            doc["warnings"].append(note)
    parts = doc["parts"] = prepare_parts(items, cwd, output, tolerance, converter)
    doc["warnings"].extend(f"{p['input']}：{w}" for p in parts for w in p["warnings"])

    name = project_name(model_dir.name, expected["printer_model"])
    folder = output / "runs" / "export"
    files = [p["mesh"] for p in parts for _ in range(p["count"])]
    # Not sliced here: a project with G-code inside opens on the old result instead of the settings.
    project = run_export(command, [*sr.preset_args(written["paths"]), *(o["arg"] for o in overrides),
                                   "--arrange", "1", "--outputdir", str(folder), "--export-3mf", name, *files],
                         folder, timeout, name)
    data, objects = read_project(project)
    enabled = support_enabled(data)
    doc["objects"] = [{"name": o["name"], "plate": o["plate"], "instances": o["instances"],
                       "size_mm": o["bounds"]["size"], "turned": o["placement"]["rotated"]} for o in objects]
    height = sr.number(sr.first(flats["machine"].get("printable_height")))
    problems = plate_problems(objects, expected["printable_area"], height)
    if problems:
        raise Stop(DOES_NOT_FIT, "；".join(problems))
    wanted = listed_values(written, flats, overrides)
    problems = setting_problems(data, written, wanted) + part_problems(objects, parts)
    if problems:
        raise Stop(FAILED, "；".join(problems))

    check = output / "runs" / "uptodate"
    run = sr.slice_run(command, ["--uptodate", "--uptodate-settings", f"{system['machine']};{system['process']}",
                                 "--uptodate-filaments", str(system["filament"]), "--slice", "0",
                                 "--outputdir", str(check), "--export-3mf", "check.gcode.3mf", str(project)],
                       check, timeout, "check.gcode.3mf")
    doc["app_version"] = run["app_version"]
    if not run["ok"]:
        code = DOES_NOT_FIT if run["return_code"] == NO_OBJECT_ON_PLATE else FAILED
        raise Stop(code, f"重新載入系統設定後切片失敗：{run['error']}")
    if (run["plates"] or 0) != 1:
        raise Stop(DOES_NOT_FIT, f"切成 {run['plates']} 盤")
    data = sr.project_settings(check / "check.gcode.3mf")
    problems = [f"重新載入系統設定後，{p}" for p in setting_problems(data, written, wanted)]
    problems += sr.trust_issues(run, expected, printers.catalog(config)
                                if (config / "printer-catalog.json").is_file() else {"models": {}})
    if len(run["objects"]) != len(files):
        problems.append(f"切片結果有 {len(run['objects'])} 個物件，預期 {len(files)} 個")
    if problems:
        raise Stop(FAILED, "；".join(problems))
    # support_used False with support not enabled does not mean that no support is needed.
    doc["plate"] = {"time_s": run["time_s"], "total_g": run["total_g"], "total_m": run["total_m"],
                    "support_enabled": enabled, "support_used": support_made(run), "support_g": run["support_g"],
                    "slicer_warnings": run["part_warnings"]}
    if requirements.get("supports") == "none" and doc["plate"]["support_used"]:
        doc["warnings"].append("列印要求是不用支撐，但這一盤切出了支撐。")

    # Under its own name only when complete: a part of a file would stop the next run as a project.
    target, partial = output / name, output / f"{name}.partial"
    shutil.copyfile(project, partial)
    partial.replace(target)
    doc.update(project=str(target), project_file=file_record.describe(target))


def support_enabled(data):
    """Whether the project's own settings turn support on; None when they do not say."""
    return {"1": True, "true": True, "0": False, "false": False}.get((sr.first(data.get("enable_support")) or "").lower())


def support_made(run):
    """Whether the slice made support, from the G-code as slice_report.py does; None when unknown.

    Bambu Studio's own support_used is true whenever support is turned on, made or not.
    """
    if run["support_used"] is False:
        return False
    if run["support_g"] is not None:
        return run["support_g"] > sr.SUPPORT_THRESHOLD_G
    return True if run["support_s"] else None


def support_text(plate):
    """The 支撐 row. A slice without support says nothing about whether the parts need it."""
    if plate["support_enabled"]:
        used = {True: "有切出支撐", False: "沒有切出支撐"}.get(plate["support_used"], "讀不到有沒有切出支撐")
        return f"專案已開啟支撐，這一盤{used}"
    state = "專案沒有開啟支撐" if plate["support_enabled"] is False else "無法判斷專案有沒有開啟支撐"
    return f"{state}；這支工具沒有檢查需不需要，請看切片報告（slice_report.py）的「需要支撐」"


def support_step(supports):
    """What to do when the slice report finds that a part of a project without support needs it."""
    if supports == "none":
        return "切片報告說需要支撐時：列印要求是不用支撐，照切片報告結束碼 4 的處置，不要直接開啟。"
    ask = "" if supports == "allowed" else "列印要求沒有記能不能用支撐，先問使用者；可以用就"
    return (f"切片報告說需要支撐時：{ask}在 `slicer_overrides` 加 `enable_support`（值為 1）後重新匯出，"
            f"或在畫面上勾「開啟支撐」。")


def format_text(doc):
    lines = [f"Project export for {doc['model']} ({APP}{' ' + doc['app_version'] if doc['app_version'] else ''})"]

    def row(label, text):
        lines.append("  " + sr.pad(label, 16) + text)

    if doc["presets"]:
        row("設定", " / ".join(f"{doc['presets'][k]} [{doc['presets']['sources'][k]}]" for k in slicer_presets.KINDS))
    if doc["overrides"]:
        row("覆寫", sr.overrides_text(doc["overrides"]))
    if doc["listed"]:
        saved = {k: [key for key in doc["listed"][k] if key not in {o["key"] for o in doc["overrides"]}] for k in KINDS}
        for kind in KINDS:
            if saved[kind]:
                row("自存設定的改動", f"{KIND_TEXT[kind]}：{'、'.join(saved[kind])}")
    for part in doc["parts"]:
        size = " x ".join(f"{v:.2f}" for v in part["mesh_checks"][0]["size_mm"])
        row("零件", f"{part['input']}  {part['count']} 件，{size} mm")
    if doc["plate"]:
        plate = doc["plate"]
        row("整盤時間", sr.format_duration(plate["time_s"]))
        row("整盤用料", sr.format_grams(plate["total_g"]))
        row("支撐", support_text(plate))
        for warning in plate["slicer_warnings"]:
            row("切片器警告", warning)
        turned = sorted({o["name"] for o in doc["objects"] if o["turned"]})
        row("排列", "自動排列會讓零件繞 Z 軸轉向，不會傾倒；"
                    + (f"這次轉了 {'、'.join(turned)}" if turned else "這次都沒有轉"))
    if doc["project"]:
        row("專案檔", doc["project"])
    if doc["reason"]:
        row("原因", doc["reason"])
    row("報告", doc["report_file"])
    lines.extend("提醒：" + w for w in doc["warnings"])
    if doc["exit_code"]:
        lines.append(NEXT_STEPS[doc["exit_code"]])
    else:
        lines.append("下一步：請使用者在 Bambu Studio 開啟專案檔，核對設定、排列與支撐後再列印。")
        if doc["plate"]["support_enabled"] is not True:
            lines.append(support_step(doc["print_requirements"].get("supports")))
        if doc["inherits"] and not doc["inherits"]["filament"]:
            lines.append("開啟時會提示「包含以下自定義的材料或印表機預設」並列出這個耗材，核對名稱後按「確認」。")
    lines.append(sr.exit_line(doc["exit_code"], EXIT_TEXT[doc["exit_code"]]))
    return "\n".join(lines)


def main(argv=None, root=ROOT, dirs=None, command=None, converter=sr.cad_convert):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model", help="model id (models/, then examples/), model folder, or model.json")
    parser.add_argument("--plate", nargs="+", action="extend", required=True, metavar="FILE=COUNT",
                        help="STEP or STL in print orientation and the number of copies; repeatable")
    parser.add_argument("--output", required=True, help="folder for the project, normally under work/")
    parser.add_argument("--filament", help="material to print with, e.g. PETG")
    parser.add_argument("--tolerance", type=float, help="mesh tolerance in mm for a STEP (default 0.01)")
    parser.add_argument("--timeout", type=float, default=sr.DEFAULT_TIMEOUT, help="seconds per run (default 300)")
    parser.add_argument("--slicer", help="Bambu Studio executable to use")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if args.tolerance is not None and not args.tolerance > 0:
        parser.error("--tolerance must be greater than 0")
    try:
        doc = export(args.model, [plate_item(text) for text in args.plate], args.output, root=root,
                     filament=args.filament, tolerance=args.tolerance, timeout=args.timeout, slicer=args.slicer,
                     dirs=dirs, command=command, converter=converter)
    except (SettingsError, OSError) as error:
        print(f"export_project: {error}", file=sys.stderr)
        print("處置：排除上面的原因再重跑；這次沒有匯出專案。", file=sys.stderr)
        print(sr.exit_line(FAILED, EXIT_TEXT[FAILED]), file=sys.stderr)
        return FAILED
    print(json.dumps(doc, ensure_ascii=False, indent=2, default=list) if args.json else format_text(doc))
    return doc["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
