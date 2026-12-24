"""Slice each printed part in the background with Bambu Studio and read the result back.

Run from the model folder, one file per printed part, axes in the intended print orientation:
    python ../../tools/slice_report.py desk-cable-clip work/r002-build/desk-cable-clip_r002.step --output work/r002-build/slice
    python ../../tools/slice_report.py pen-box work/r001-build/body.step work/r001-build/lid.step --output work/r001-build/slice
    python ../../tools/slice_report.py desk-cable-clip <file> --output <folder> --filament PETG
    python ../../tools/slice_report.py desk-cable-clip <file> --output <folder> --project "releases/r001/bambu/A1 fit test.3mf"

STEP files are converted with `cad step export` (the cad server must be running); STL and 3MF are
sliced as they are. Before any slicing, and also without Bambu Studio, each mesh is checked for holes:
the one that is sliced and, for a STEP, a second one converted at 0.01 mm. A mesh with open edges
usually means a zero-thickness sliver in the geometry; it is still sliced, and the exit code is 5.
The settings come from the model's saved Bambu Studio project when there is one, otherwise from
slicer_presets.py. When the settings have supports off, a second slice with supports on answers
whether the part needs them. A slicer process that dies without a result is run once more; one that
refuses the settings is not: the overrides are then added one at a time on a small cube to name the
refused ones. Every override is read back from the G-code, with a reminder when the value differs. When
model.json has print_requirements (supports, max_time_min, max_filament_g, orientation), each sliced
part is judged against them; otherwise only numbers are reported. It writes slice-report.json and
prints a summary, what to do about every result that is not ok, and a last line with the exit code.
Exit codes: 0 ok, 1 failed or untrusted, 3 skipped (not sliced, or several saved projects and none
chosen), 4 sliced but the print requirements are not met, 5 a mesh is not closed (fix the geometry
before delivery; it comes before the other codes).
"""

import argparse
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

if __package__:
    from . import file_record, measure_mesh, print_checks, print_settings, printers, releases, slicer_presets
else:
    import file_record
    import measure_mesh
    import print_checks
    import print_settings
    import printers
    import releases
    import slicer_presets

ROOT = Path(__file__).resolve().parents[1]
APP = slicer_presets.APP
DEFAULT_TIMEOUT = 300
REPORT_NAME = "slice-report.json"
SEVERITY = {"ok": 0, "skipped": 1, "untrusted": 2, "failed": 3}
EXIT_CODES = {"ok": 0, "failed": 1, "untrusted": 1, "skipped": 3}
REQUIREMENTS_NOT_MET = 4
MESH_NOT_CLOSED = 5
EXIT_TEXT = {
    0: "切片完成，沒有需要處理的結果（標示「未檢查」「未判定」的項目除外）",
    1: "有零件切片失敗，或切出來的結果不採計",
    3: "沒有切片",
    REQUIREMENTS_NOT_MET: "切片完成，但不符合列印要求",
    MESH_NOT_CLOSED: "網格不封閉，優先於其他結束碼",
}
NO_REPORT_TEXT = "沒有產生報告"
# A STEP is also meshed this fine for the closed-mesh check: nearer to what a slicer makes of the
# STEP itself than cad's default (a quarter per cent of the part).
FINE_CHECK_TOLERANCE_MM = 0.01
MESH_OPEN_WARNING = "網格不封閉，切片數字僅供參考"
MESH_NOT_CHECKED = "沒有檢查網格是否封閉"
CLEAR_TRIES, CLEAR_WAIT_S = 3, 0.3
# Bambu Studio ends with -2 and writes no result.json when a setting or a combination of settings is
# not valid; Linux and macOS report the same code as 254. A missing mesh or preset file is -3.
REFUSED_CODES = (-2, 254)
BAD_PARAMETERS = -51  # "incorrect slicing parameters", reported in result.json
PROBE_SIZE_MM = 10
SUPPORT_CHECK = "檢查支撐"
SOLID_INFILL_HINT = ("100% 填充要同時指定可用的圖樣：在 slicer_overrides 加 \"sparse_infill_pattern\": \"zig-zag\"")
SEVERAL_PARTS_TIME = "各件時間是單獨印的估計，不能相加；整盤時間要排盤後另切。"
REQUIREMENT_KEYS = ("supports", "max_time_min", "max_filament_g", "orientation")
SUPPORT_CHOICES = ("none", "allowed")
REQUIREMENT_LABELS = {"supports": "支撐", "max_time_min": "時間上限", "max_filament_g": "用料上限"}
RESULT_TEXT = {"pass": "符合", "fail": "不符合", "not_checked": "未判定"}
RUN_TEXT = {"configured": "照設定那次", "supported": "開支撐那次"}
SUPPORT_THRESHOLD_G = 0.005
HEIGHT_TOLERANCE_MM = 0.05
PROJECT = "專案檔"
MODEL_OVERRIDE = "模型覆寫"
COMMAND_LINE = "命令列"
UNTAGGED = "(untagged)"
# slice_info.config warnings about the printer's mode rather than the part; kept in each run's
# slicer_warnings, left out of the summary. Bambu Studio 2.9.1 adds this one to every A1 slice.
IGNORED_WARNINGS = {"not_support_traditional_timelapse"}
READ_BACK_KEYS = (
    "printer_model", "printer_settings_id", "nozzle_diameter", "printable_area", "printable_height",
    "print_settings_id", "layer_height", "sparse_infill_density", "sparse_infill_pattern", "wall_loops",
    "enable_support", "support_type", "support_threshold_angle", "curr_bed_type",
    "filament_settings_id", "filament_type", "filament_density", "filament_diameter", "nozzle_temperature",
)
PRESET_KIND = {"printer_settings_id": "machine", "print_settings_id": "process", "filament_settings_id": "filament"}

SettingsError = printers.SettingsError


class ConversionError(Exception):
    """A STEP file could not be turned into a mesh."""


class OutputBusy(SettingsError):
    """A file or folder of an earlier run could not be removed."""


# ---------------------------------------------------------------------------
# Small helpers


def number(value):
    try:
        result = float(str(value).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def first(value):
    """First item of a preset list value or a G-code `a;b` / `a,b` value, without quotes."""
    if isinstance(value, list):
        value = value[0] if value else None
    if value is None:
        return None
    text = str(value).split(";")[0].strip()
    if not (text.startswith('"') and text.endswith('"')):
        text = text.split(",")[0].strip()
    return text.strip('"').strip()


def area_points(value):
    """printable_area as a tuple of (x, y) floats, from a preset list or a G-code string."""
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        return None
    try:
        return tuple(tuple(round(float(c), 3) for c in str(point).lower().split("x")) for point in value)
    except ValueError:
        return None


def rounded(value, digits=3):
    return None if value is None else round(value, digits)


def format_value(value):
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return print_settings.format_number(value)
    return value


def signed(code):
    # Windows reports exit codes as unsigned 32-bit numbers; Bambu Studio returns negative ones.
    return code - 2 ** 32 if code is not None and code >= 2 ** 31 else code


def duration_seconds(text):
    """'1d 2h 19m 42s' -> seconds."""
    total, found = 0, False
    for amount, unit in re.findall(r"(\d+(?:\.\d+)?)\s*([dhms])", text or ""):
        total += float(amount) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
        found = True
    return total if found else None


def format_duration(seconds):
    if seconds is None:
        return "?"
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} 小時 {minutes} 分 {secs} 秒"
    return f"{minutes} 分 {secs} 秒"


def format_grams(grams):
    if grams is None:
        return "?"
    return f"{grams:.2f}".rstrip("0").rstrip(".") + " g" if grams else "0 g"


# ---------------------------------------------------------------------------
# Model overrides


def slicer_overrides(model, where):
    """Validate model.json slicer_overrides and return them as command-line overrides."""
    values = model.get("slicer_overrides")
    if values is None:
        return []
    if not isinstance(values, dict):
        raise SettingsError(f"{where}: slicer_overrides must be an object of Bambu Studio setting names")
    result = []
    for key, value in values.items():
        if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9_]+", key):
            raise SettingsError(f"{where}: slicer_overrides key {key!r} is not a Bambu Studio setting name "
                                f"(lowercase letters, digits and underscores)")
        valid = isinstance(value, (str, bool)) or printers.is_number(value)
        if not valid or (isinstance(value, str) and (not value.strip() or "\n" in value)):
            raise SettingsError(f"{where}: slicer_overrides.{key} must be a text, number or true/false, "
                                f"not {value!r}")
        result.append(override(key, value, MODEL_OVERRIDE))
    return result


def override(key, value, source):
    text = format_value(value)
    return {"key": key, "value": text, "arg": f"--{key.replace('_', '-')}={text}", "source": source}


def print_requirements(model, where):
    """Validate model.json print_requirements; None when the model has none."""
    values = model.get("print_requirements")
    if values is None:
        return None
    if not isinstance(values, dict):
        raise SettingsError(f"{where}: print_requirements must be an object with "
                            f"{', '.join(REQUIREMENT_KEYS)}")
    for key, value in values.items():
        if key not in REQUIREMENT_KEYS:
            raise SettingsError(f"{where}: print_requirements has unknown key {key!r} "
                                f"(allowed: {', '.join(REQUIREMENT_KEYS)})")
        if value is None:
            continue
        if key == "supports" and value not in SUPPORT_CHOICES:
            raise SettingsError(f"{where}: print_requirements.supports must be \"none\", \"allowed\" or null, "
                                f"not {value!r}")
        if key in ("max_time_min", "max_filament_g") and not (printers.is_number(value) and value > 0):
            raise SettingsError(f"{where}: print_requirements.{key} must be a positive number or null, "
                                f"not {value!r}")
        if key == "orientation" and not isinstance(value, str):
            raise SettingsError(f"{where}: print_requirements.orientation must be a text or null, "
                                f"not {value!r}")
    return dict(values)


def default_bed_type(printer_model, dirs):
    """The machine model's default_bed_type (the plate a new project starts with in the GUI).

    Without it the command line slices for Cool Plate, which presets such as Generic PETG refuse
    (return code -61, "Filaments are not compatible with the plate type").
    """
    if not printer_model:
        return None
    for folder in slicer_presets.search_folders("machine", dirs, include_user=False):
        path = folder / f"{printer_model}.json"
        if path.is_file():
            try:
                value = printers.read_json(path, path.parent).get("default_bed_type")
            except SettingsError:
                continue
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def overrides_text(overrides):
    return "、".join(f"{o['key']}={o['value']}［{o['source']}］" for o in overrides)


def same_setting(wanted, have):
    """Whether a G-code value is the one asked for: first value only, as numbers when both are."""
    wanted, have = first(wanted), first(have)
    a, b = number(wanted), number(have)
    if a is not None and b is not None:
        return abs(a - b) < 1e-6
    switch = {"true": "1", "false": "0"}
    a, b = ((text or "").casefold() for text in (wanted, have))
    return switch.get(a, a) == switch.get(b, b)


def override_warnings(settings, overrides):
    """What the G-code says about each override: a reminder when it differs or is not there."""
    notes = []
    for o in overrides:
        have = settings.get(o["key"])
        if have is None:
            notes.append(f"覆寫 {o['key']}={o['value']} 未回讀：G-code 沒有這個設定，無法確認是否生效")
        elif not same_setting(o["value"], have):
            shown = have if len(have) <= 60 else have[:59] + "…"
            notes.append(f"覆寫 {o['key']}={o['value']} 沒有照設定生效：G-code 裡是 {shown or '空的'}")
    return notes


def layer_height_override(settings, model_json, root, current, overrides):
    """The workshop's layer_height_mm, when set and different from the preset or project value."""
    wanted = settings["effective"].get("layer_height_mm")
    if wanted is None or any(o["key"] == "layer_height" for o in overrides):
        return None
    have = number(first(current))
    if have is not None and abs(have - float(wanted)) < 1e-9:
        return None
    from_model = settings["sources"].get("layer_height_mm") == printers.show_path(model_json, root)
    return override("layer_height", wanted, "模型設定" if from_model else "工作室設定")


# ---------------------------------------------------------------------------
# Reading the slicer's output


def parse_gcode(text):
    """Settings block, header figures and the signed extrusion per `; FEATURE:` section."""
    settings, header = {}, {}
    sums, feature = {}, UNTAGGED
    absolute = False
    in_config = False
    seen_config = False
    for line in text.splitlines():
        if line.startswith(";"):
            if line.startswith("; CONFIG_BLOCK_START"):
                in_config = seen_config = True
                continue
            if line.startswith("; CONFIG_BLOCK_END"):
                in_config = False
                continue
            if line.startswith("; FEATURE:"):
                feature = line.split(":", 1)[1].strip() or UNTAGGED
                continue
            if in_config:
                match = re.match(r"; ([a-z0-9_]+) = ?(.*)$", line)
                if match:
                    settings[match.group(1)] = match.group(2).strip()
                continue
            match = re.match(r"; model printing time: (.*?); total estimated time: (.*)$", line)
            if match:
                header["model_time_s"] = duration_seconds(match.group(1))
                header["total_time_s"] = duration_seconds(match.group(2))
                continue
            match = re.match(r"; BambuStudio (\S+)", line)
            if match:
                header["version"] = match.group(1)
            continue
        code = line.split(";", 1)[0].split()
        if not code:
            continue
        word = code[0].upper()
        if word == "M82":
            absolute = True
        elif word in ("G0", "G1", "G2", "G3"):
            for token in code[1:]:
                if token[:1] in ("E", "e") and len(token) > 1:
                    try:
                        sums[feature] = sums.get(feature, 0.0) + float(token[1:])
                    except ValueError:
                        pass
    if not seen_config:
        # Older versions put the settings in a trailer without block markers.
        for line in text.splitlines():
            match = re.match(r"; ([a-z0-9_]+) = (.*)$", line)
            if match:
                settings[match.group(1)] = match.group(2).strip()
    return {"settings": settings, "header": header, "absolute_e": absolute,
            "extrusion_mm": None if absolute else sums}


def grams_of(length_mm, diameter_mm, density):
    return length_mm * math.pi * (diameter_mm / 2) ** 2 * density / 1000


def parse_slice_info(data):
    """Metadata/slice_info.config of a sliced 3MF."""
    root = ET.fromstring(data)
    info = {"version": None, "prediction_s": None, "weight_g": None, "support_used": None,
            "filaments": [], "warnings": [], "objects": [], "plates": len(root.findall("plate"))}
    for item in root.iter("header_item"):
        if item.get("key") == "X-BBL-Client-Version":
            info["version"] = item.get("value")
    plate = root.find("plate")
    if plate is None:
        return info
    meta = {m.get("key"): m.get("value") for m in plate.findall("metadata")}
    info["prediction_s"] = number(meta.get("prediction"))
    info["weight_g"] = number(meta.get("weight"))
    if meta.get("support_used") is not None:
        info["support_used"] = meta["support_used"].strip().lower() == "true"
    for filament in plate.findall("filament"):
        info["filaments"].append({"id": filament.get("id"), "type": filament.get("type"),
                                  "used_m": number(filament.get("used_m")),
                                  "used_g": number(filament.get("used_g"))})
    for warning in plate.findall("warning"):
        info["warnings"].append({"msg": warning.get("msg"), "level": warning.get("level"),
                                 "error_code": warning.get("error_code")})
    for obj in plate.findall("object"):
        info["objects"].append({"identify_id": obj.get("identify_id"), "name": obj.get("name"),
                                "skipped": (obj.get("skipped") or "").lower() == "true"})
    return info


def parse_result(data):
    """result.json that Bambu Studio leaves in its working folder."""
    plates = data.get("sliced_plates") or [{}]
    plate = plates[0] if isinstance(plates[0], dict) else {}
    message = plate.get("warning_message")
    return {"return_code": data.get("return_code"), "error_string": data.get("error_string"),
            "warning_message": message if isinstance(message, str) and message.strip() else None,
            "plates": len(plates),
            "feature_times_s": plate.get("feature_type_times") or {},
            "objects": plate.get("objects") or [],
            "main_prediction_s": number(plate.get("main_predication")),
            "total_prediction_s": number(plate.get("total_predication")),
            "filaments": plate.get("filaments") or []}


def project_identify_ids(path):
    """identify_id of every object instance placed in a project 3MF; None when it holds no objects."""
    try:
        with ZipFile(path) as project:
            names = set(project.namelist())
            if "Metadata/model_settings.config" not in names:
                return None
            root = ET.fromstring(project.read("Metadata/model_settings.config"))
    except (OSError, BadZipFile, ET.ParseError) as error:
        raise SettingsError(f"無法讀取專案檔的物件清單：{error}") from None
    ids = [m.get("value") for m in root.iter("metadata") if m.get("key") == "identify_id" and m.get("value")]
    if not ids and root.find("object") is not None:
        raise SettingsError("專案檔有物件但找不到 identify_id，無法略過專案原有的物件")
    return list(dict.fromkeys(ids))


def project_settings(path):
    try:
        with ZipFile(path) as project:
            data = json.loads(project.read("Metadata/project_settings.config").decode("utf-8-sig"))
    except (OSError, KeyError, BadZipFile, ValueError) as error:
        raise SettingsError(f"無法讀取專案檔的切片設定：{error}") from None
    if not isinstance(data, dict):
        raise SettingsError("專案檔的切片設定格式錯誤")
    return data


# ---------------------------------------------------------------------------
# Running the slicer


def clear_path(path):
    """Remove a file or folder left by an earlier run.

    Antivirus, indexing or a process that has only just ended can hold it for a moment: tried
    CLEAR_TRIES times, then OutputBusy with what to do about it.
    """
    path = Path(path)
    for attempt in range(CLEAR_TRIES):
        try:
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
            return
        except OSError as error:
            problem = error
            if attempt < CLEAR_TRIES - 1:
                time.sleep(CLEAR_WAIT_S)
    raise OutputBusy(f"無法清除上一次的輸出 {path}：{problem}。有程式正在使用這個資料夾（例如開著其中檔案的 "
                     f"{APP}，或工作目錄在裡面的終端機）。關閉後重跑，或用 --output 指定另一個資料夾。")


def hidden_window():
    if os.name != "nt":
        return {}
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0  # SW_HIDE: the executable is a GUI program
    return {"startupinfo": info}


def run_slicer(prefix, args, folder, timeout):
    """Run the slicer with its working folder in `folder`; return what happened."""
    folder = Path(folder)
    argv = [str(a) for a in (*prefix, *args)]
    errors = folder / "stderr.txt"
    outcome = {"argv": argv, "folder": str(folder), "exit_code": None, "timed_out": False, "error": None}
    try:
        clear_path(folder)
        folder.mkdir(parents=True)
    except OutputBusy as error:
        outcome["error"] = str(error)
        return outcome
    except OSError as error:
        outcome["error"] = f"無法建立切片的資料夾 {folder}：{error}"
        return outcome
    try:
        with errors.open("wb") as stderr:
            process = subprocess.Popen(argv, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=stderr, **hidden_window())
            try:
                outcome["exit_code"] = signed(process.wait(timeout=timeout))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                outcome["timed_out"] = True
    except OSError as error:
        outcome["error"] = f"無法啟動 {APP}：{error}"
    if errors.is_file() and errors.stat().st_size == 0:
        errors.unlink()
    return outcome


def read_run(outcome, export_name):
    """Read result.json, the sliced 3MF and its G-code from one run folder."""
    folder = Path(outcome["folder"])
    run = {"argv": outcome["argv"], "folder": outcome["folder"], "exit_code": outcome["exit_code"],
           "ok": False, "error": None, "return_code": None, "error_string": None, "app_version": None,
           "time_s": None, "model_time_s": None, "total_g": None, "total_m": None, "support_used": None,
           "support_g": None, "support_s": None, "features": {}, "extrusion_note": None,
           "slicer_warnings": [], "part_warnings": [], "objects": [], "settings": {}, "sliced_3mf": None,
           "attempts": 1, "first_failure": None, "refused": False, "plates": None}
    if outcome["error"]:
        run["error"] = outcome["error"]
        return run
    if outcome["timed_out"]:
        run["error"] = "切片逾時，已結束本次啟動的程序"
        return run
    result_path = folder / "result.json"
    result = None
    if result_path.is_file():
        try:
            result = parse_result(json.loads(result_path.read_text(encoding="utf-8-sig")))
        except (OSError, UnicodeError, ValueError, AttributeError) as error:
            run["error"] = f"result.json 無法讀取：{error}"
            return run
        run.update(return_code=result["return_code"], error_string=result["error_string"],
                   objects=result["objects"])
        if result["warning_message"]:
            run["slicer_warnings"].append(result["warning_message"])
            run["part_warnings"].append(result["warning_message"])
    code = run["return_code"] if run["return_code"] is not None else outcome["exit_code"]
    if code in REFUSED_CODES:
        run.update(refused=True, error=f"{APP} 不接受這次的設定（結束碼 {REFUSED_CODES[0]}）")
        return run
    if code not in (0, None):
        detail = f"：{run['error_string']}" if run["error_string"] else ""
        run["error"] = f"{APP} 回報錯誤碼 {code}{detail}"
        return run
    sliced = folder / export_name
    gcode_text = None
    info = None
    try:
        if sliced.is_file():
            run["sliced_3mf"] = str(sliced)
            with ZipFile(sliced) as archive:
                names = set(archive.namelist())
                if "Metadata/slice_info.config" in names:
                    info = parse_slice_info(archive.read("Metadata/slice_info.config"))
                if not (folder / "plate_1.gcode").is_file() and "Metadata/plate_1.gcode" in names:
                    gcode_text = archive.read("Metadata/plate_1.gcode").decode("utf-8", "replace")
        if (folder / "plate_1.gcode").is_file():
            gcode_text = (folder / "plate_1.gcode").read_text(encoding="utf-8", errors="replace")
    except (OSError, BadZipFile, ET.ParseError) as error:
        run["error"] = f"切好的檔案無法讀取：{error}"
        return run
    if gcode_text is None or info is None:
        missing = "、".join(n for n, v in (("G-code", gcode_text), ("切好的 3MF", info)) if v is None)
        run["error"] = f"{APP} 結束碼 {outcome['exit_code']}，但沒有寫出{missing}"
        return run

    gcode = parse_gcode(gcode_text)
    settings = gcode["settings"]
    run["settings"] = settings
    run["app_version"] = info["version"] or gcode["header"].get("version")
    run["support_used"] = info["support_used"]
    run["plates"] = max(info["plates"], (result or {}).get("plates") or 0)
    run["time_s"] = info["prediction_s"] or (result or {}).get("total_prediction_s") or gcode["header"].get("total_time_s")
    run["model_time_s"] = gcode["header"].get("model_time_s") or (result or {}).get("main_prediction_s")
    run["total_g"] = info["weight_g"]
    if run["total_g"] is None and result and result["filaments"]:
        run["total_g"] = sum(number(f.get("total_used_g")) or 0 for f in result["filaments"])
    lengths = [f["used_m"] for f in info["filaments"] if f["used_m"] is not None]
    run["total_m"] = round(sum(lengths), 3) if lengths else None
    for warning in info["warnings"]:
        text = f"{warning['msg']}（level {warning['level']}，code {warning['error_code']}）"
        run["slicer_warnings"].append(text)
        if warning["msg"] not in IGNORED_WARNINGS and warning["msg"] not in run["part_warnings"]:
            run["part_warnings"].append(warning["msg"])
    run["slice_info_objects"] = info["objects"]

    times = (result or {}).get("feature_times_s") or {}
    diameter, density = number(first(settings.get("filament_diameter"))), number(first(settings.get("filament_density")))
    features = {}
    if gcode["absolute_e"]:
        run["extrusion_note"] = "G-code 使用絕對 E 值（M82），不計算各區段用料"
    elif not diameter or density is None:
        run["extrusion_note"] = "G-code 沒有 filament_diameter 或 filament_density，無法換算克數"
    for name in sorted(set(gcode["extrusion_mm"] or {}) | set(times)):
        grams = None
        if run["extrusion_note"] is None and name in gcode["extrusion_mm"]:
            grams = rounded(grams_of(gcode["extrusion_mm"][name], diameter, density), 4)
        features[name] = {"g": grams, "s": rounded(number(times.get(name)), 2)}
    run["features"] = features
    support = [f for name, f in features.items() if name.startswith("Support")]
    if run["extrusion_note"] is None:
        run["support_g"] = round(sum(f["g"] or 0 for f in support), 4)
    run["support_s"] = round(sum(f["s"] or 0 for f in support), 2)
    run["ok"] = True
    return run


def crashed(outcome):
    """The slicer process died without a verdict: a nonzero exit code and no result.json.

    An error the slicer reports itself (result.json with a return_code, such as -100) repeats on
    every run, and so do refused settings and a timeout: none of these counts.
    """
    return (outcome["error"] is None and not outcome["timed_out"]
            and outcome["exit_code"] not in (0, None, *REFUSED_CODES)
            and not (Path(outcome["folder"]) / "result.json").is_file())


def slice_run(command, args, folder, timeout, export_name):
    """One slice, read back; run once more when the slicer process crashed."""
    outcome = run_slicer(command, args, folder, timeout)
    first = None
    if crashed(outcome):
        errors = Path(outcome["folder"]) / "stderr.txt"
        try:
            text = errors.read_text(encoding="utf-8", errors="replace")[-2000:] if errors.is_file() else None
        except OSError:
            text = None
        first = {"exit_code": outcome["exit_code"], "stderr": text}
        outcome = run_slicer(command, args, folder, timeout)
    run = read_run(outcome, export_name)
    if first:
        run.update(attempts=2, first_failure=first)
        if crashed(outcome):
            run["error"] = (f"{APP} 異常結束（結束碼 {outcome['exit_code']}，沒有寫出 result.json），"
                            f"重試一次後仍然失敗")
        elif not run["ok"]:
            run["error"] = f"{run['error']}（第一次執行時 {APP} 異常結束，結束碼 {first['exit_code']}）"
    return run


def probe_mesh(path):
    """A small cube to try settings on: whether they are valid does not depend on the part."""
    s = PROBE_SIZE_MM
    corners = [(x, y, z) for x in (0, s) for y in (0, s) for z in (0, s)]
    faces = ((0, 3, 2), (0, 1, 3), (4, 7, 5), (4, 6, 7), (0, 5, 1), (0, 4, 5),
             (2, 7, 6), (2, 3, 7), (0, 6, 4), (0, 2, 6), (1, 7, 3), (1, 5, 7))
    lines = ["solid probe"]
    for face in faces:
        lines += ["facet normal 0 0 0", "outer loop", *("vertex %d %d %d" % corners[i] for i in face),
                  "endloop", "endfacet"]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([*lines, "endsolid probe"]) + "\n", encoding="ascii")
    return path


def find_refused(overrides, attempt):
    """Which overrides the slicer refuses: {"presets": bool, "overrides": [...]}, or None when unknown.

    `attempt(overrides)` is True when the slicer takes them, False when it refuses them and None when
    it could not be run. An override is kept as soon as it is taken together with those kept so far,
    and a refused one is tried again after each round that kept something: 100% infill is refused
    alone but valid with the zig-zag pattern, so trying each on its own would blame it wrongly.
    """
    bare = attempt([])
    if bare is None:
        return None
    if not bare:
        return {"presets": True, "overrides": []}
    kept, left, progress = [], list(overrides), True
    while left and progress:
        progress = False
        for o in list(left):
            taken = attempt([*kept, o])
            if taken is None:
                return None
            if taken:
                kept.append(o)
                left.remove(o)
                progress = True
    return {"presets": False, "overrides": left}


def explain_refusal(run, overrides, diagnose):
    """Add what was asked for, and which of it was refused, to the error of a run; returns the refused keys."""
    if run["return_code"] == BAD_PARAMETERS:
        run["error"] = run["error"].rstrip(" .。") + (
            "。本次的覆寫：" + overrides_text(overrides) if overrides else "。本次沒有覆寫：是設定檔本身的參數不合")
        return []
    if not run["refused"]:
        return []
    if not overrides:
        run["error"] += "。本次沒有覆寫：是設定檔本身被拒絕"
        return []
    run["error"] += f"。本次的覆寫：{overrides_text(overrides)}"
    found = diagnose(overrides)
    if found is None:
        run["error"] += "。無法逐項診斷是哪一項"
        return []
    if found["presets"]:
        run["error"] += "。不加任何覆寫也被拒絕：是設定檔本身的問題，和覆寫無關"
        return []
    refused = found["overrides"]
    if not refused:
        run["error"] += "。逐項加入時都被接受，找不出是哪一項"
        return []
    run["error"] += ("。逐項加入後，被拒絕的是 " + "、".join(f"{o['key']}={o['value']}" for o in refused)
                     + "（值不合法，或不能和其他設定併用）")
    solid = any(o["key"] == "sparse_infill_density" and (number(o["value"]) or 0) >= 100 for o in refused)
    if solid and not any(o["key"] == "sparse_infill_pattern" for o in overrides):
        run["error"] += "。" + SOLID_INFILL_HINT
    return [o["key"] for o in refused]


def retry_note(kind, run):
    """A part warning for a run that only succeeded on its second attempt."""
    if run and run["ok"] and run["first_failure"]:
        return (f"{RUN_TEXT[kind]}第一次執行時 {APP} 異常結束（結束碼 {run['first_failure']['exit_code']}），"
                f"重試後成功")
    return None


# ---------------------------------------------------------------------------
# Checks


def trust_issues(run, expected, book):
    """Reasons the read-back settings show the intended presets were not applied."""
    settings, issues = run["settings"], []
    model = first(settings.get("printer_model"))
    if expected.get("printer_model") and not (model and print_checks.same_machine(book, model, expected["printer_model"])):
        issues.append(f"G-code 的機型是 {model or '未記錄'}，預期 {expected['printer_model']}")
    nozzle, want = number(first(settings.get("nozzle_diameter"))), expected.get("nozzle_mm")
    if want is not None and (nozzle is None or abs(nozzle - want) > 1e-6):
        issues.append(f"G-code 的噴嘴是 {first(settings.get('nozzle_diameter')) or '未記錄'} mm，"
                      f"預期 {print_settings.format_number(want)} mm")
    area = area_points(settings.get("printable_area"))
    if expected.get("printable_area") and area != expected["printable_area"]:
        issues.append(f"G-code 的成型範圍是 {settings.get('printable_area') or '未記錄'}，與"
                      f"{expected['area_source']}不同")
    density = number(first(settings.get("filament_density")))
    if not density:
        issues.append("G-code 的耗材密度為 0 或未記錄，重量不可信")
    if not run["total_g"]:
        issues.append("切片器回報的重量為 0")
    material = expected.get("material")
    kind = first(settings.get("filament_type"))
    if material and not slicer_presets.same_material(kind, material):
        issues.append(f"G-code 的耗材類型是 {kind or '未記錄'}，預期 {material}")
    if expected.get("project_ids"):
        sliced = [o for o in run.get("slice_info_objects", []) if o["identify_id"] in expected["project_ids"]
                  and not o["skipped"]]
        if sliced:
            issues.append("專案原有的物件也被切進來了：" + "、".join(o["name"] or o["identify_id"] for o in sliced))
    return issues


def object_height(run, mesh_name):
    objects = [o for o in run["objects"] if isinstance(o, dict)]
    named = [o for o in objects if o.get("name") == mesh_name]
    pick = named[0] if named else (objects[0] if len(objects) == 1 else None)
    return number((pick or {}).get("bbox", {}).get("height")) if pick else None


# ---------------------------------------------------------------------------
# Converting STEP


def cad_convert(step, stl, tolerance=None):
    """Convert a STEP into an STL with `cad step export`; never starts the cad server."""
    cad = shutil.which("cad")
    if not cad:
        raise ConversionError("找不到 cad 命令，無法把 STEP 轉成網格；請改給 STL 或 3MF")
    argv = [cad, "step", "export"]
    if tolerance is not None:
        argv += ["--tolerance", print_settings.format_number(tolerance)]
    argv += [str(step), str(stl)]
    try:
        result = subprocess.run(argv, cwd=Path(stl).parent, capture_output=True, encoding="utf-8",
                                errors="replace", timeout=600, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ConversionError(f"cad step export 無法執行：{error}") from None
    output = " ".join((result.stderr + " " + result.stdout).split())
    if "not running" in output:
        raise ConversionError("cad 服務沒有在執行，STEP 無法轉成網格。請先執行 `cad server start` 再切片")
    if result.returncode != 0 or not Path(stl).is_file():
        raise ConversionError(f"cad step export 失敗（結束碼 {result.returncode}）：{output or '沒有訊息'}")


# ---------------------------------------------------------------------------
# Closed meshes


def mesh_label(check):
    if check["role"] == "sliced":
        return "切片用的網格"
    return f"{print_settings.format_number(check['tolerance_mm'])} mm 的網格"


def mesh_check(mesh, role, tolerance):
    """measure_mesh's findings on one STL that matter for printing; closed means no open edges."""
    data = measure_mesh.measure(Path(mesh))
    return {"role": role, "tolerance_mm": tolerance, "file": str(mesh), "triangles": data["triangles"],
            "shells": data["solid_count"], "size_mm": data["bounds"]["size"],
            "open_edges": data["open_edges"], "open_edges_bounds": data["open_edges_bounds"],
            "degenerate_triangles": data["degenerate_triangles"],
            "nonmanifold_edges": data["nonmanifold_edges"],
            "winding_consistent": data["winding_consistent"], "closed": data["watertight"]}


def check_meshes(mesh, step, tolerance, converter, fine_folder, stem):
    """Check the STL that will be sliced and, for a STEP source, one meshed at 0.01 mm.

    `step` is the STEP `mesh` was converted from with `tolerance`, or None for an STL given as is.
    Returns (checks, closed, warnings): closed is None when no mesh could be read. Only open edges
    make a mesh not closed; inconsistent winding and degenerate triangles are warnings.
    """
    checks, warnings = [], []
    try:
        checks.append(mesh_check(mesh, "sliced", tolerance if step is not None else None))
    except (measure_mesh.MeshError, OSError, ValueError) as error:
        warnings.append(f"{MESH_NOT_CHECKED}：無法讀取網格（{error}）")
    if step is not None and (tolerance is None or tolerance > FINE_CHECK_TOLERANCE_MM + 1e-12):
        fine = Path(fine_folder) / f"{stem}_{print_settings.format_number(FINE_CHECK_TOLERANCE_MM)}.stl"
        try:
            fine.parent.mkdir(parents=True, exist_ok=True)
            clear_path(fine)
            converter(step, fine, FINE_CHECK_TOLERANCE_MM)
            checks.append(mesh_check(fine, "fine", FINE_CHECK_TOLERANCE_MM))
        except (ConversionError, OutputBusy, measure_mesh.MeshError, OSError, ValueError) as error:
            warnings.append(f"{print_settings.format_number(FINE_CHECK_TOLERANCE_MM)} mm 的細網格未檢查：{error}")
    for check in checks:
        if not check["winding_consistent"]:
            warnings.append(f"{mesh_label(check)}的三角形繞向不一致")
        if check["degenerate_triangles"]:
            warnings.append(f"{mesh_label(check)}有 {check['degenerate_triangles']} 個退化三角形")
    closed = all(check["closed"] for check in checks) if checks else None
    return checks, closed, warnings


def span(low, high):
    return f"{low:.1f}".rstrip("0").rstrip(".") + "–" + f"{high:.1f}".rstrip("0").rstrip(".")


def mesh_text(checks, closed):
    """One line on the closed-mesh check, e.g. for the summary's 網格 row."""
    if not checks:
        return "未檢查"
    if closed:
        labels = [mesh_label(c) for c in checks]
        # A space before a label that starts with a number: 切片用的網格與 0.01 mm 的網格.
        return "封閉（" + labels[0] + "".join("與" + (" " if l[0].isascii() else "") + l for l in labels[1:]) + "）"
    parts, located = [], False
    for check in checks:
        if check["closed"]:
            parts.append(f"{mesh_label(check)}封閉")
            continue
        text = f"{mesh_label(check)} {check['open_edges']} 條破邊"
        box = check["open_edges_bounds"]
        if box and not located:
            located = True
            text += "，位於 " + "、".join(f"{axis} {span(box['min'][i], box['max'][i])}" for i, axis in enumerate("xyz"))
        parts.append(text)
    return "不封閉：" + "；".join(parts)


def prepare_mesh(part, output, tolerance, converter):
    """Find the part's input, convert a STEP and check the meshes; needs no slicer."""
    path = Path(part["input_path"])
    suffix = path.suffix.lower()

    def no_mesh(reason):
        part["mesh_error"] = reason
        part["warnings"].append(f"{MESH_NOT_CHECKED}：{reason}")

    if not path.is_file():
        return no_mesh(f"找不到輸入檔 {path}")
    try:
        part["input_file"] = file_record.describe(path)
    except OSError as error:
        return no_mesh(f"無法讀取輸入檔：{error}")
    if suffix not in (".step", ".stp", ".stl", ".3mf"):
        return no_mesh(f"只接受 STEP、STL 或 3MF，不是 {path.suffix or '沒有副檔名'}")
    mesh, step = path, None
    if suffix in (".step", ".stp"):
        mesh, step = output / f"{part['stem']}.stl", path
        try:
            clear_path(mesh)
            converter(path, mesh, tolerance)
        except (ConversionError, OutputBusy) as error:
            return no_mesh(str(error))
    part["mesh"] = str(mesh)
    if mesh.suffix.lower() != ".stl":
        part["warnings"].append(f"{MESH_NOT_CHECKED}：3MF 輸入不檢查")
        return
    checks, closed, warnings = check_meshes(mesh, step, tolerance, converter, output / "mesh-check", part["stem"])
    part.update(mesh_checks=checks, mesh_closed=closed)
    part["warnings"].extend(warnings)
    if closed is False:
        part["warnings"].append(MESH_OPEN_WARNING)


# ---------------------------------------------------------------------------
# One report


def install_of(executable):
    exe = Path(executable).resolve()
    for folder in (exe.parent, exe.parent.parent, exe.parent.parent / "share" / "BambuStudio",
                   exe.parent.parent / "share" / "bambu-studio"):
        if (folder / "resources" / "profiles").is_dir():
            return folder
    return None


def worst(statuses):
    return max(statuses, key=lambda s: SEVERITY[s]) if statuses else "skipped"


def unique_stem(path, used):
    stem, n = Path(path).stem, 2
    name = stem
    while name.casefold() in used:
        name, n = f"{stem}-{n}", n + 1
    used.add(name.casefold())
    return name


def new_part(given, path):
    return {"input": given, "input_path": str(path), "input_file": None, "mesh": None, "status": None, "reason": None,
            "summary": None, "runs": {"configured": None, "supported": None}, "settings_read_back": [],
            "trust_issues": [], "refused_overrides": [], "plates": None, "warnings": [], "slice_check_3mf": None,
            "mesh_error": None, "mesh_checks": [], "mesh_closed": None}


def locate_slicer(command, slicer, dirs, cwd):
    """The slicer to run: (command prefix, preset folders, None), or (None, dirs, why there is none).

    A given `command` prefix is used as it is; `slicer` names another executable to use.
    """
    dirs = slicer_presets.studio_dirs() if dirs is None else dict(dirs)
    if command is not None:
        return command, dirs, None
    if slicer:
        exe = (Path(cwd) / slicer).resolve()
        if not exe.is_file():
            return None, dirs, f"找不到 {APP}：{exe} 不存在"
        dirs["executable"] = str(exe)
        dirs["install"] = install_of(exe) or dirs.get("install")
    if not dirs.get("executable") or not Path(dirs["executable"]).is_file():
        return None, dirs, f"找不到 {APP}（未安裝或不在標準位置）"
    return [dirs["executable"]], dirs, None


def preset_settings(config, model_json, root, settings, overrides, folder, *, filament=None, dirs=None,
                    remember=True):
    """The settings of a slice from the workshop's presets, written into `folder` as complete files.

    `settings` is print_settings.resolve() for this model and `overrides` its slicer_overrides; the
    result's overrides add the machine's default plate and the workshop's layer height. `error` says
    why there are no usable settings; `choice` is then None unless only writing the files failed.
    """
    got = {"error": None, "warnings": [], "material": None, "material_source": None, "choice": None,
           "presets": None, "sources": {}, "flats": {}, "expected": {}, "base_args": [], "overrides": overrides}
    try:
        choice = slicer_presets.choose(config, model_json, root, filament=filament, dirs=dirs, remember=remember)
    except SettingsError as error:
        got["error"] = f"無法決定切片設定：{error}"
        return got
    got.update(warnings=choice.get("warnings", []), material=choice["material"],
               material_source=choice["material_source"])
    if choice["status"] != "ok":
        got["error"] = choice["reason"]
        return got
    got["choice"] = choice
    try:
        paths = slicer_presets.write_presets(choice, folder, dirs)
        flats = {kind: json.loads(paths[kind].read_text(encoding="utf-8")) for kind in slicer_presets.KINDS}
    except (SettingsError, OSError, ValueError) as error:
        got["error"] = f"無法寫出完整設定檔：{error}"
        return got
    sources = dict(choice["sources"])
    presets = {kind: choice[kind] for kind in slicer_presets.KINDS}
    presets.update(sources=sources, files={k: str(p) for k, p in paths.items()})
    machine = flats["machine"]
    expected = {"printer_model": first(machine.get("printer_model")),
                "nozzle_mm": number(first(machine.get("nozzle_diameter"))),
                "printable_area": area_points(machine.get("printable_area")),
                "area_source": "機型設定檔", "material": choice["material"], "project_ids": set()}
    layer = layer_height_override(settings, model_json, root, flats["process"].get("layer_height"), overrides)
    bed = default_bed_type(expected["printer_model"], dirs)
    if bed and not any(o["key"] == "curr_bed_type" for o in overrides):
        overrides = overrides + [override("curr_bed_type", bed, slicer_presets.FACTORY)]
    if layer:
        overrides = overrides + [layer]
    got.update(presets=presets, sources=sources, flats=flats, expected=expected, overrides=overrides,
               base_args=preset_args(paths))
    return got


def preset_args(paths):
    return ["--load-settings", f"{paths['machine']};{paths['process']}", "--load-filaments", str(paths["filament"])]


def report(model, files, output, *, root=ROOT, cwd=None, filament=None, project=None, no_project=False,
           timeout=DEFAULT_TIMEOUT, slicer=None, tolerance=None, dirs=None, command=None,
           converter=cad_convert, remember=True):
    """Slice every file and return the report; slice-report.json is written into `output`.

    `command` replaces the slicer executable with a command prefix (tests pass a fake slicer).
    """
    root = Path(root)
    cwd = Path(cwd) if cwd is not None else Path.cwd()
    config = root / "config"
    model_json = print_settings.find_model(model, root)
    model_dir = model_json.parent
    where = printers.show_path(model_json, root)
    model_data = printers.read_json(model_json, root)
    overrides = slicer_overrides(model_data, where)
    requirements = print_requirements(model_data, where)
    withdrawn = releases.check_status(model_data.get("release_status"), where)
    settings = print_settings.resolve(config, model_json, root, no_project=True)
    output = (cwd / output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    book = printers.catalog(config) if (config / "printer-catalog.json").is_file() else {"models": {}}

    doc = {"format": 1, "tool": "slice_report", "model": model_dir.name, "model_json": where,
           "status": None, "exit_code": None,
           "created": datetime.now().astimezone().isoformat(timespec="seconds"),
           "app": APP, "app_version": None, "executable": None, "output": str(output),
           "settings_route": None, "project": None, "presets": None, "material": None,
           "material_source": None, "overrides": [], "print_requirements": requirements,
           "requirements_met": None, "mesh_closed": None, "project_choices": [], "next_steps": [],
           "warnings": releases.missing_notes(model_dir, withdrawn), "parts": []}
    parts, used = [], set()
    for given in files:
        path = (cwd / given).resolve()
        part = new_part(given, path)
        part["stem"] = unique_stem(path, used)
        # A file of a withdrawn release is sliced as asked, with a reminder on that part.
        note = releases.input_note(path, model_dir, withdrawn)
        if note:
            part["warnings"].append(note)
        parts.append(part)
    doc["parts"] = parts
    # Meshes first: whether they are closed is a question about the geometry, not the slicer.
    for part in parts:
        prepare_mesh(part, output, tolerance, converter)

    def skip_all(reason):
        for part in parts:
            if part["mesh_error"]:
                # Its input could not be read or converted: that is so with or without a slicer,
                # and "skipped" would hide that its mesh was never checked.
                part.update(status="failed", reason=part["mesh_error"])
            else:
                part.update(status="skipped", reason=reason)
        return finish(doc, output)

    command, dirs, missing = locate_slicer(command, slicer, dirs, cwd)
    if missing:
        return skip_all(f"{missing}；切片進度維持待確認" if not slicer else missing)
    doc["executable"] = " ".join(map(str, command))

    # Which settings.
    # A withdrawn release's saved project is passed over; one named with --project is used.
    candidates, reminders = print_settings.saved_projects(model_dir, project, root, skip=no_project)
    print_settings.add_notes(doc["warnings"], reminders)
    if len(candidates) > 1:
        doc["project_choices"] = candidates
        return skip_all("有多個 Bambu Studio 專案檔，請用 --project 指定本次要用的，或用 --no-project 改用"
                        "工作室的切片設定：" + "、".join(candidates))
    expected, base_args, sources, lead_files = {}, [], {}, []
    requested = filament or (settings["effective"]["filament"] or [None])[0]
    if candidates:
        project_path = (model_dir / candidates[0]).resolve()
        doc["settings_route"] = "project"
        doc["project"] = candidates[0]
        try:
            project_data = project_settings(project_path)
            ids = project_identify_ids(project_path)
        except SettingsError as error:
            return skip_all(f"專案檔 {candidates[0]} 無法使用：{error}")
        inspected = print_checks.inspect_project(project_path, book)
        kinds = inspected.get("filament_types") or []
        doc["material"] = kinds[0] if kinds else None
        doc["material_source"] = PROJECT
        if requested and kinds and not slicer_presets.same_material(requested, kinds[0]):
            doc["warnings"].append(f"指定的材料是 {requested}，專案檔用的是 {kinds[0]}；本次以專案檔計算。")
        nozzles = inspected.get("nozzles_mm") or []
        expected = {"printer_model": inspected.get("printer"), "nozzle_mm": nozzles[0] if nozzles else None,
                    "printable_area": area_points(project_data.get("printable_area")),
                    "area_source": "專案檔", "material": None, "project_ids": set(ids or [])}
        layer = layer_height_override(settings, model_json, root, project_data.get("layer_height"), overrides)
        base_args = (["--skip-objects", ",".join(ids)] if ids else [])
        lead_files = [str(project_path)]
        doc["warnings"].extend(print_checks.project_warnings(
            inspected, {**settings["effective"], "filament": [requested] if requested else None}, book))
        doc["warnings"].append("專案檔路線在 Bambu Studio 2.9.1 只以命令列產生的專案驗證過。")
        flats = {"project": project_data}
    else:
        got = preset_settings(config, model_json, root, settings, overrides, output / "presets",
                              filament=filament, dirs=dirs, remember=remember)
        # The workshop's settings are resolved again for the presets and repeat the reminders above.
        print_settings.add_notes(doc["warnings"], got["warnings"])
        doc["material"], doc["material_source"] = got["material"], got["material_source"]
        if got["choice"]:
            doc["settings_route"] = "presets"
        if got["error"]:
            return skip_all(got["error"])
        doc["presets"], sources, flats = got["presets"], got["sources"], got["flats"]
        expected, base_args, overrides, layer = got["expected"], got["base_args"], got["overrides"], None
    if layer:
        overrides = overrides + [layer]
    doc["overrides"] = overrides

    diagnosed = {}

    def diagnose(tried):
        """find_refused() for this report's presets, once per set of overrides."""
        key = tuple(o["arg"] for o in tried)
        if key not in diagnosed:
            # Beside runs/, not in it: runs/ has a folder per part, named after the part's file.
            folder, mesh = output / "settings-probe" / "run", output / "settings-probe" / "settings-probe.stl"

            def attempt(some):
                args = slice_args(base_args, some, folder, "probe.gcode.3mf", [*lead_files, str(mesh)])
                outcome = run_slicer(command, args, folder, timeout)
                if crashed(outcome):
                    outcome = run_slicer(command, args, folder, timeout)
                if outcome["error"] or outcome["timed_out"] or crashed(outcome):
                    return None  # no verdict on these settings: neither taken nor refused
                return not read_run(outcome, "probe.gcode.3mf")["refused"]

            try:
                probe_mesh(mesh)
                diagnosed[key] = find_refused(tried, attempt)
            except OSError:
                diagnosed[key] = None
        return diagnosed[key]

    for part in parts:
        slice_part(part, doc, command, base_args, lead_files, overrides, expected, flats, sources, book,
                   output, timeout, diagnose)
    return finish(doc, output)


def slice_args(base_args, overrides, folder, export_name, files):
    return [*base_args, *(o["arg"] for o in overrides), "--arrange", "1", "--slice", "0",
            "--outputdir", str(folder), "--export-3mf", export_name, *files]


def slice_part(part, doc, command, base_args, lead_files, overrides, expected, flats, sources, book,
               output, timeout, diagnose):
    part.update(material=doc["material"], material_source=doc["material_source"], overrides=doc["overrides"])
    if part["mesh_error"]:
        part.update(status="failed", reason=part["mesh_error"])
        return
    mesh = Path(part["mesh"])
    sliced_mesh = next((c for c in part["mesh_checks"] if c["role"] == "sliced"), None)
    mesh_height = sliced_mesh["size_mm"][2] if sliced_mesh else None

    export_name = f"{part['stem']}.gcode.3mf"
    # Project route: the project first, the new mesh second (the reverse order returns -4).
    files = [*lead_files, str(mesh)]

    def sliced_with(kind, used):
        folder = output / "runs" / part["stem"] / kind
        run = slice_run(command, slice_args(base_args, used, folder, export_name, files), folder, timeout, export_name)
        part["refused_overrides"] += explain_refusal(run, used, diagnose)
        part["runs"][kind] = run
        return run

    configured = sliced_with("configured", overrides)
    if not configured["ok"]:
        part.update(status="failed", reason=configured["error"])
        return
    if retry_note("configured", configured):
        part["warnings"].append(retry_note("configured", configured))
    check = output / f"{part['stem']}_slice-check.gcode.3mf"
    try:
        clear_path(check)
        shutil.copyfile(configured["sliced_3mf"], check)
        part["slice_check_3mf"] = str(check)
    except (OutputBusy, OSError) as error:
        # The slice itself is fine: keep its figures and point at the file in the run folder.
        part["slice_check_3mf"] = configured["sliced_3mf"]
        part["warnings"].append(f"無法寫入 {check.name}（{error}）；這次的切片檔在 {configured['sliced_3mf']}")

    supported = None
    if first(configured["settings"].get("enable_support")) not in ("1", "true"):
        supported = sliced_with("supported", [*overrides, override("enable_support", 1, SUPPORT_CHECK)])
        if retry_note("supported", supported):
            part["warnings"].append(retry_note("supported", supported))

    issues = trust_issues(configured, expected, book)
    if supported and supported["ok"]:
        issues += [f"開支撐那次：{i}" for i in trust_issues(supported, expected, book)]
    part["plates"] = max(run["plates"] or 0 for run in (configured, supported) if run)
    several = ([f"切成 {part['plates']} 盤，只讀了第一盤：時間與用料少報，不採計"] if part["plates"] > 1 else [])
    part["trust_issues"] = issues + several
    part["warnings"].extend(override_warnings(configured["settings"], overrides))

    if mesh_height is not None:
        height = object_height(configured, mesh.name)
        if height is not None and abs(height - mesh_height) > HEIGHT_TOLERANCE_MM:
            part["warnings"].append(f"切片物件高 {height:.2f} mm，輸入網格 Z 向 {mesh_height:.2f} mm："
                                    f"擺向可能被改動")

    part["settings_read_back"] = read_back(configured["settings"], doc, flats, sources, overrides)
    part["app_version"] = configured["app_version"]
    part["summary"] = summarize(configured, supported, doc)
    if supported is not None and not supported["ok"]:
        part.update(status="failed", reason=f"開支撐的切片失敗：{supported['error']}")
    elif issues or several:
        reasons = several + (["回讀的設定與預期不同：" + "；".join(issues)] if issues else [])
        part.update(status="untrusted", reason="切片完成，但" + "；".join(reasons))
    else:
        part.update(status="ok")


def read_back(settings, doc, flats, sources, overrides):
    overridden = {o["key"]: o["source"] for o in overrides}
    rows = []
    for key in dict.fromkeys((*READ_BACK_KEYS, *overridden)):
        if key not in settings and key not in overridden:
            continue
        if key in overridden:
            source = overridden[key]
        elif doc["settings_route"] == "project":
            source = PROJECT
        else:
            kind = PRESET_KIND.get(key) or next(
                (k for k in ("filament", "process", "machine") if key in flats.get(k, {})), None)
            source = sources.get(kind) if kind else None
        # None: an override the G-code does not mention, so nothing was read back.
        rows.append({"key": key, "value": settings.get(key), "source": source})
    return rows


def summarize(configured, supported, doc):
    basis = supported if supported is not None else configured
    needs, note = None, None
    if basis and basis["ok"]:
        if basis["support_g"] is not None:
            needs = basis["support_g"] > SUPPORT_THRESHOLD_G
        elif basis["support_used"] is not None:
            needs = basis["support_used"]
            note = basis["extrusion_note"]
    if doc["settings_route"] == "presets":
        p = doc["presets"]
        srcs = [p["sources"][k] for k in slicer_presets.KINDS]
        if len(set(srcs)) == 1:
            label = f"{p['machine']} / {p['process']} / {p['filament']} [{srcs[0]}]"
        else:
            label = " / ".join(f"{p[k]} [{p['sources'][k]}]" for k in slicer_presets.KINDS)
    else:
        s = configured["settings"]
        label = (f"{first(s.get('printer_settings_id')) or '?'} / {first(s.get('print_settings_id')) or '?'} / "
                 f"{first(s.get('filament_settings_id')) or '?'} [{PROJECT} {doc['project']}]")
    return {"needs_support": needs, "support_run": "supported" if supported is not None else "configured",
            "support_g": basis["support_g"] if basis and basis["ok"] else None, "support_note": note,
            "support_enabled_in_settings": supported is None,
            "total_g": configured["total_g"], "total_m": configured["total_m"],
            "time_s": configured["time_s"], "model_time_s": configured["model_time_s"],
            "supported_total_g": supported["total_g"] if supported and supported["ok"] else None,
            "supported_time_s": supported["time_s"] if supported and supported["ok"] else None,
            "slicer_warnings": configured["part_warnings"], "settings": label}


# ---------------------------------------------------------------------------
# Print requirements


def requirement(key, required, measured=None, result="not_set", detail=None, run=None):
    return {"key": key, "required": required, "measured": measured, "result": result,
            "detail": detail, "run": run}


def printed_run(summary, supports):
    """The run that matches how the part would really be printed: "supported" when it needs
    supports, they are not forbidden (`supports` is the print_requirements value) and that run
    reported a time; otherwise "configured"."""
    summary = summary or {}
    if supports != "none" and summary.get("needs_support") is True and summary.get("supported_time_s") is not None:
        return "supported"
    return "configured"


def judge(part, requirements):
    """Judge one part against the model's print_requirements; a list in a fixed key order."""
    requirements = requirements or {}
    summary = part.get("summary") or {}
    sliced = part["status"] == "ok"
    supports = requirements.get("supports")
    needs = summary.get("needs_support")
    grams = summary.get("support_g")
    entries = []

    # Supports.
    if supports is None:
        entries.append(requirement("supports", None, detail="未設定"))
    else:
        wanted = "不可" if supports == "none" else "可以"
        if not sliced:
            measured, seen = None, f"未判定（切片狀態 {part['status']}）"
        elif needs is None:
            measured, seen = None, "無法得知是否需要支撐" + (f"（{summary['support_note']}）"
                                                             if summary.get("support_note") else "")
        elif needs:
            measured, seen = True, "實測需要支撐" + (f"（約 {format_grams(grams)}）" if grams is not None else "")
        else:
            measured, seen = False, "實測不需要支撐"
        detail = f"{wanted} → {seen}"
        if not sliced:
            result = "not_checked"
        elif supports == "allowed":
            # Supports are allowed: listed, never judged.
            result = "not_set"
        elif needs is None:
            result = "not_checked"
        else:
            result = "fail" if needs else "pass"
        entries.append(requirement("supports", supports, measured, result, detail,
                                   summary.get("support_run") if sliced else None))

    # Time and filament come from the slice that matches how the part would really be printed.
    run = printed_run(summary, supports)
    use_supported = run == "supported"
    figures = {
        "max_time_min": (summary.get("supported_time_s") if use_supported else summary.get("time_s"), 60),
        "max_filament_g": (summary.get("supported_total_g") if use_supported else summary.get("total_g"), 1),
    }
    for key in ("max_time_min", "max_filament_g"):
        limit = requirements.get(key)
        value, scale = figures[key]
        if limit is None:
            entries.append(requirement(key, None, detail="未設定"))
            continue
        wanted = (f"{print_settings.format_number(limit)} 分" if key == "max_time_min"
                  else f"{print_settings.format_number(limit)} g")
        if not sliced:
            entries.append(requirement(key, limit, None, "not_checked",
                                       f"{wanted} → 未判定（切片狀態 {part['status']}）"))
            continue
        if value is None:
            entries.append(requirement(key, limit, None, "not_checked", f"{wanted} → 切片器沒有回報", run))
            continue
        measured = round(value / scale, 2)
        seen = format_duration(value) if key == "max_time_min" else format_grams(value)
        result = "pass" if value <= limit * scale + 1e-9 else "fail"
        entries.append(requirement(key, limit, measured, result, f"{wanted} → 實測 {seen}（{RUN_TEXT[run]}）", run))
    return entries


def requirements_met(parts):
    results = [entry["result"] for part in parts for entry in part.get("requirements", [])]
    if "fail" in results:
        return False
    if "not_checked" in results:
        # A requirement that could not be judged on some part: not known to be met.
        return None
    return True if "pass" in results else None


def next_steps(doc):
    """What to do about each result that is not ok, in the order of the exit codes' precedence.

    A run can have several: exit code 5 also covers parts that failed or were not sliced. The
    wording for those says the part may be delivered only when nothing else holds the delivery.
    """
    def named(status):
        return "、".join(Path(p["input"]).name for p in doc["parts"] if p["status"] == status)

    unmet = doc["requirements_met"] is False
    held = doc["mesh_closed"] is False or unmet or bool(doc["project_choices"])
    pending = ("" if held else "可以照常交付，") + "release.md 的切片進度維持待確認並寫明原因"
    steps = []
    if doc["mesh_closed"] is False:
        steps.append("網格不封閉：通常是零厚度的薄邊或相切的面造成。依破邊位置修正幾何、重新匯出並重跑，封閉後才交付。"
                     "例外：改造的原件本來就有的破洞，記入基線並由使用者決定。")
    if unmet:
        steps.append("不符合列印要求：告訴使用者哪一項不符與實測值，並提出改法（修改形狀、改擺向或放寬要求），由使用者決定。"
                     "放寬時更新 model.json 的 print_requirements 與 brief.md 的「列印方式」，再切一次。")
    if doc["project_choices"]:
        steps.append("有多個專案檔待選：用 --project 指定這次要用的，或用 --no-project 改用工作室的切片設定，然後重跑。"
                     "這不是可以照常交付的略過；重跑之前切片進度維持待確認。")
    unread = [p for p in doc["parts"] if p["status"] == "failed" and p["mesh_error"]]
    if unread:
        steps.append(f"輸入檔無法使用（{'、'.join(Path(p['input']).name for p in unread)}），網格也沒有檢查："
                     f"先排除上面列的原因再重跑。仍然無法排除時，{pending}。")
    refused = [p for p in doc["parts"] if p["status"] == "failed" and any(
        run and (run["refused"] or run["return_code"] == BAD_PARAMETERS) for run in p["runs"].values())]
    if refused:
        steps.append(f"{APP} 不接受切片設定（{'、'.join(Path(p['input']).name for p in refused)}）："
                     f"依上面列的項目修正 model.json 的 slicer_overrides 或設定檔再重跑，原樣重跑結果相同。仍然無法排除時，{pending}。")
    if any(p["status"] == "failed" and not p["mesh_error"] and p not in refused for p in doc["parts"]):
        steps.append(f"切片失敗：能排除的原因（例如檔案或資料夾被占用）先排除再重跑。仍然失敗時，{pending}。")
    plates = [p for p in doc["parts"] if p["status"] == "untrusted" and (p["plates"] or 0) > 1]
    if plates:
        steps.append(f"切成不只一盤（{'、'.join(Path(p['input']).name for p in plates)}）：數字只含第一盤，不採計。"
                     f"一個列印件給一個檔案、放得進一盤再重跑；仍然如此時，{pending}。")
    others = "、".join(Path(p["input"]).name for p in doc["parts"] if p["status"] == "untrusted" and p not in plates)
    if others:
        steps.append(f"切出來的設定與預期不同（{others}）：這些零件的支撐、用料與時間數字不採計；{pending}。")
    if named("skipped") and not doc["project_choices"]:
        steps.append(f"沒有切片：{pending}。")
    return steps


def exit_line(code, text=None):
    return f"結束碼 {code}：{text or EXIT_TEXT[code]}"


def finish(doc, output):
    statuses = [part["status"] for part in doc["parts"]]
    for part in doc["parts"]:
        part["requirements"] = judge(part, doc.get("print_requirements"))
        part["orientation"] = (doc.get("print_requirements") or {}).get("orientation")
    doc["requirements_met"] = requirements_met(doc["parts"])
    doc["status"] = worst(statuses)
    doc["exit_code"] = EXIT_CODES[doc["status"]]
    if doc["status"] == "ok" and doc["requirements_met"] is False:
        doc["exit_code"] = REQUIREMENTS_NOT_MET
    checked = [part["mesh_closed"] for part in doc["parts"]]
    doc["mesh_closed"] = False if False in checked else (True if True in checked else None)
    if doc["mesh_closed"] is False:
        # The one result that means "do not deliver this as it is": it comes before the others.
        doc["exit_code"] = MESH_NOT_CLOSED
    doc["next_steps"] = next_steps(doc)
    doc["app_version"] = next((p.get("app_version") for p in doc["parts"] if p.get("app_version")), None)
    path = Path(output) / REPORT_NAME
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2, default=list) + "\n", encoding="utf-8")
    doc["report_file"] = str(path)
    return doc


# ---------------------------------------------------------------------------
# Text output


def width(text):
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in text)


def pad(text, columns):
    """Pad to `columns` display columns (full-width characters count two), at least two spaces."""
    return text + " " * max(2, columns - width(text))


def format_text(doc, other_material=None):
    version = f" ({APP} {doc['app_version']})" if doc["app_version"] else f" ({APP})"
    lines = [f"Slice report for {doc['model']}{version}"]

    def row(label, text):
        # The labels are full-width characters: two columns each, values start at column 16.
        lines.append(f"    {label}{' ' * max(2, 16 - 2 * len(label))}{text}")

    for part in doc["parts"]:
        lines.append(f"  {Path(part['input']).name}  [{part['status']}]")
        if part["reason"]:
            row("原因", part["reason"])
        row("網格", mesh_text(part["mesh_checks"], part["mesh_closed"]))
        summary = part.get("summary")
        if summary:
            needs = summary["needs_support"]
            if summary["support_enabled_in_settings"]:
                detail = "設定已開支撐，" + ("產生了支撐料" if needs else "未產生支撐料")
            else:
                detail = "開支撐後" + ("產生了支撐料" if needs else "未產生支撐料")
            answer = "?" if needs is None else ("是" if needs else "否")
            row("需要支撐", f"{answer}（{detail}）")
            grams = summary["support_g"]
            support = "?" if grams is None else ("約 " + format_grams(grams) if grams > SUPPORT_THRESHOLD_G else "0 g")
            if summary["support_note"]:
                support += f"（{summary['support_note']}）"
            row("支撐用料", support)
            total = format_grams(summary["total_g"])
            if summary["total_m"] is not None:
                total += f"（{summary['total_m']:g} m）"
            if summary["supported_total_g"] is not None:
                total += f"；開支撐 {format_grams(summary['supported_total_g'])}"
            row("總用料", total)
            time = f"{format_duration(summary['time_s'])}（列印 {format_duration(summary['model_time_s'])}）"
            if summary["supported_time_s"] is not None:
                time += f"；開支撐 {format_duration(summary['supported_time_s'])}"
            row("預估時間", time)
            row("切片器警告", "；".join(summary["slicer_warnings"]) or "無")
            row("設定", summary["settings"])
            if doc["overrides"]:
                row("覆寫", overrides_text(doc["overrides"]))
            if doc["material"]:
                other = f"改用 {other_material} " if other_material else "改用其他材料時，"
                lines.append(f"    以 {doc['material']} 計算。{other}時間與用料會略有不同。")
        if doc.get("print_requirements") is not None:
            lines.append("    列印要求")
            for entry in part.get("requirements", []):
                label = REQUIREMENT_LABELS[entry["key"]]
                text = pad(label, 14) + entry["detail"]
                if entry["result"] in RESULT_TEXT:
                    text = pad(text, 56) + RESULT_TEXT[entry["result"]]
                elif entry["required"] is not None:
                    text = pad(text, 56) + "不判定"
                lines.append("      " + text.rstrip())
            if part.get("orientation"):
                lines.append("      " + pad("擺向", 14) + part["orientation"])
        for message in part["warnings"]:
            lines.append(f"    提醒：{message}")
    if sum(1 for part in doc["parts"] if part.get("summary")) > 1:
        lines.append(SEVERAL_PARTS_TIME)
    if doc.get("print_requirements") is None:
        lines.append("列印要求：未設定，只列數字。")
    lines.extend("提醒：" + message for message in doc["warnings"])
    lines.append(f"報告：{doc.get('report_file')}")
    lines.extend("處置：" + step for step in doc["next_steps"])
    lines.append(exit_line(doc["exit_code"]))
    return "\n".join(lines)


def other_material(doc, root, model_json):
    try:
        names = print_settings.resolve(Path(root) / "config", model_json, root, no_project=True)["effective"]["filament"] or []
    except SettingsError:
        return None
    return next((n for n in names if not slicer_presets.same_material(n, doc["material"] or "")), None)


def main(argv=None, root=ROOT, dirs=None, command=None, converter=cad_convert):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model", help="model id (models/, then examples/), model folder, or model.json")
    parser.add_argument("files", nargs="+", help="one STEP, STL or 3MF per printed part, in print orientation")
    parser.add_argument("--output", required=True, help="folder for slice-report.json and the check slices")
    parser.add_argument("--filament", help="material to slice with, e.g. PETG")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--project", metavar="PROJECT.3mf",
                       help="Bambu Studio project to take the settings from (absolute or relative to the model folder)")
    group.add_argument("--no-project", action="store_true", help="ignore saved projects; use the workshop's presets")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds per slice (default 300)")
    parser.add_argument("--slicer", help="Bambu Studio executable to use")
    parser.add_argument("--tolerance", type=float, help="mesh tolerance in mm for converting STEP (cad step export)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    def no_report(message):
        print(f"slice_report: {message}", file=sys.stderr)
        print("處置：排除上面的原因再重跑；這次沒有任何切片或網格檢查的結果可用。", file=sys.stderr)
        print(exit_line(1, NO_REPORT_TEXT), file=sys.stderr)
        return 1

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        doc = report(args.model, args.files, args.output, root=root, filament=args.filament, project=args.project,
                     no_project=args.no_project, timeout=args.timeout, slicer=args.slicer,
                     tolerance=args.tolerance, dirs=dirs, command=command, converter=converter)
    except SettingsError as error:
        return no_report(error)
    except OSError as error:
        return no_report(f"無法寫入輸出資料夾或報告：{error}")
    if args.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2, default=list))
    else:
        model_json = print_settings.find_model(args.model, root)
        print(format_text(doc, other_material(doc, root, model_json)))
    return doc["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
