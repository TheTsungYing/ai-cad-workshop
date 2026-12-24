"""Compare the intended device, actual slicer profile, oriented geometry and release evidence."""

import json
import math
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

if __package__:
    from . import printers
else:
    import printers


def same_machine(book, left, right):
    left_id, _ = printers.lookup(book, left)
    right_id, _ = printers.lookup(book, right)
    return bool(left_id and left_id == right_id) or printers.normalized(left) == printers.normalized(right)


def positive(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if not isinstance(value, bool) and math.isfinite(number) and number > 0 else None


def rectangular_volume(settings):
    area = settings.get("printable_area")
    height = positive(settings.get("printable_height"))
    if not height or not isinstance(area, list) or len(area) != 4:
        return None
    try:
        points = [tuple(map(float, point.lower().split("x"))) for point in area]
        xs, ys = zip(*points, strict=True)
    except (AttributeError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (*xs, *ys)) or len(set(xs)) != 2 or len(set(ys)) != 2:
        return None
    if len(set(points)) != 4:
        return None
    return [max(xs) - min(xs), max(ys) - min(ys), height]


def inspect_project(path, book):
    try:
        with ZipFile(path) as project:
            entry = project.getinfo("Metadata/project_settings.config")
            if entry.file_size > 8 * 1024 * 1024:
                raise ValueError("切片設定過大")
            settings = json.loads(project.read(entry).decode("utf-8-sig"))
            if not isinstance(settings, dict):
                raise ValueError("切片設定格式錯誤")
    except (OSError, KeyError, RuntimeError, ValueError, BadZipFile) as error:
        return {"error": f"無法讀取切片專案的設備設定（{error}）"}
    model = settings.get("printer_model")
    if not isinstance(model, str) or not model.strip():
        preset = settings.get("printer_settings_id")
        model = re.sub(r"\s+\d+(?:\.\d+)?\s*(?:mm\s*)?nozzle\s*$", "", preset,
                       flags=re.I).strip() if isinstance(preset, str) else None
    nozzles = settings.get("nozzle_diameter")
    nozzles = nozzles if isinstance(nozzles, list) else [nozzles]
    diameters = [positive(v) for v in nozzles]
    _, spec = printers.lookup(book, model) if model else (None, None)
    filaments = settings.get("filament_type")
    materials = [v for v in filaments if isinstance(v, str) and v.strip()] if isinstance(filaments, list) else []
    layer = settings.get("layer_height")
    if isinstance(layer, list):
        layer = layer[0] if layer else None
    return {"printer": model, "nozzles_mm": diameters if all(diameters) else [], "filament_types": materials,
            "build_volume_mm": rectangular_volume(settings),
            "catalog_volume_mm": spec.get("build_volume_mm") if spec else None,
            "layer_height_mm": positive(layer)}


def project_mode_limits(project, spec, mode, profile, book):
    """A multi-nozzle project can describe the whole platform instead of one nozzle's reach."""
    if not project.get("printer"):
        return None
    model_id, machine = printers.lookup(book, project["printer"])
    if not machine or not machine.get("volumes_by_mode_mm"):
        return None
    modes = machine["volumes_by_mode_mm"]
    selected = mode if spec and spec.get("id") == model_id else None
    limit = None
    if selected and project["build_volume_mm"]:
        reach = profile.get("mode_volumes_mm", {}).get(selected, modes[selected])
        limit = [min(frame, axis) for frame, axis in zip(project["build_volume_mm"], reach)]
    return {"mode": selected, "modes_mm": modes, "limit_mm": limit}


def project_warnings(project, expected, book, mode_limits=None):
    if "error" in project:
        return [project["error"]]
    warnings = []
    if not project["printer"] or not expected["printer"]:
        warnings.append("機型比對待確認，工作室或切片專案缺少機型。")
    elif not same_machine(book, project["printer"], expected["printer"]):
        warnings.append(f"模型指定 {expected['printer']}，切片專案選了 {project['printer']}。請確認本次用哪台。")
    nozzle = expected["nozzle_mm"]
    if not project["nozzles_mm"]:
        warnings.append("切片專案噴嘴待確認。")
    elif nozzle and any(d != nozzle for d in project["nozzles_mm"]):
        warnings.append(f"模型設定噴嘴 {nozzle} mm，切片專案為 {project['nozzles_mm']} mm。")
    volume = project["build_volume_mm"]
    if not volume:
        warnings.append("切片專案的可用矩形尺寸待確認，請在切片軟體檢查擺放。")
    if mode_limits:
        if not mode_limits["mode"]:
            warnings.append(f"{project['printer']} 切片專案記錄的是整個平台，請確認本次噴嘴模式。"
                            f"各模式原廠範圍（mm）：{mode_limits['modes_mm']}")
        volume = mode_limits["limit_mm"]
    if volume and expected["build_volume_mm"] and volume != expected["build_volume_mm"]:
        warnings.append(f"模型設定範圍 {expected['build_volume_mm']} mm，切片專案本次可用範圍為 {volume} mm。")
    if expected["filament"] and project["filament_types"]:
        available = {s.casefold() for s in project["filament_types"]}
        if all(s.casefold() not in available for s in expected["filament"]):
            warnings.append(f"模型材料 {expected['filament']} 與切片專案的材料清單 {project['filament_types']} 不同。")
    return warnings


def fit(label, size, volume, device):
    if not isinstance(size, list) or len(size) != 3 or not all(printers.is_number(n) and n > 0 for n in size):
        raise printers.SettingsError(f"{label}: 需要三個正數 X Y Z (mm)")
    excess = {axis: round(n - limit, 6) for axis, n, limit in zip("XYZ", size, volume or [])
              if limit is not None and n > limit + 0.000001}
    unknown = [axis for axis, limit in zip("XYZ", volume or [None] * 3) if limit is None]
    return {"part": label, "device": device, "size_mm": size, "limit_mm": volume,
            "status": "exceeds" if excess else ("unknown" if unknown else "within"),
            "excess_mm": excess, "unknown_axes": unknown}


def measured_parts(path, separate, root):
    report = printers.read_json(path, root)
    try:
        solids = report["solids"]
        if (report["valid"] is not True or not isinstance(solids, list) or not solids
                or len(solids) != report["solid_count"] or not report["file"]):
            raise ValueError()
        if separate:
            return [(f"{report['file']} #{s['index']}", s["bounds"]["size"]) for s in solids]
        return [(report["file"], report["bounds"]["size"])]
    except (KeyError, TypeError, ValueError):
        raise printers.SettingsError(f"{path}: 需要有效零件的 measure_step.py JSON 回讀結果") from None


def snapshot(result):
    fields = ("model", "printer_profile", "print_mode", "effective", "sources", "unresolved", "specifications",
              "printer_file", "printer_projects", "slicer_settings", "slicer_mode_limits", "check_layer_height",
              "size_checks", "warnings")
    return {"format": 1, **{k: result[k] for k in fields if k in result}}


def check_snapshot_target(target, model_json):
    """Refuse a --snapshot that cannot be written, before the settings are looked up."""
    if not model_json or not target.resolve().is_relative_to((Path(model_json).parent / "work").resolve()):
        raise printers.SettingsError("--snapshot 請指定模型 work/ 下的新檔，再隨交付移入版本目錄。")
    if target.exists():
        raise printers.SettingsError(f"--snapshot 的 {target} 已存在，檔案仍是上次的內容。請換一個檔名。")
    if not target.parent.is_dir():
        raise printers.SettingsError(f"--snapshot 的資料夾 {target.parent} 不存在。請先建立，或換一個位置。")


def save_snapshot(target, model_json, result):
    check_snapshot_target(target, model_json)
    if len(result["printer_projects"]) > 1 and not result["printer_file"]:
        raise printers.SettingsError("請先用 --printer 選定本次要用的切片專案。")
    payload = json.dumps(snapshot(result), ensure_ascii=False, indent=2, allow_nan=False)
    with target.open("x", encoding="utf-8") as f:
        f.write(payload + "\n")


RECHECK = {"printer_profile": "核對實機、成型尺寸與擺放方向", "printer": "核對機型與可用範圍",
           "nozzle_mm": "複驗薄壁、卡扣與細節", "filament": "核對材料適用性與配合試印",
           "build_volume_mm": "重新核對各零件的預定擺放方向", "layer_height_mm": "重新核對層高與細節",
           "slicer_settings": "核對切片機型、噴嘴、材料清單與可用範圍", "print_mode": "核對本次噴嘴模式的可用範圍"}


def compare(path, result, root):
    old = printers.read_json(path, root)
    if (old.get("format") != 1 or not result["model"] or old.get("model") != result["model"]
            or not isinstance(old.get("effective"), dict)):
        raise printers.SettingsError(f"{path}: 需要同一個模型的交付設備紀錄")
    changes = []
    for key, hint in RECHECK.items():
        is_setting = key not in ("printer_profile", "slicer_settings", "print_mode")
        before = (old["effective"] if is_setting else old).get(key)
        after = (result["effective"] if is_setting else result).get(key)
        if key == "slicer_settings" and isinstance(before, dict) and isinstance(after, dict) \
                and "layer_height_mm" not in before:
            # Snapshots older than the project's layer height: compare what they recorded.
            after = {k: v for k, v in after.items() if k != "layer_height_mm"}
        if before != after:
            changes.append({"field": key, "then": before, "now": after, "recheck": hint})
    # The layer height the check derived; older snapshots without it are not compared, and a change
    # of the explicit layer_height_mm is already listed above.
    then, now = old.get("check_layer_height"), result.get("check_layer_height")
    listed = any(change["field"] == "layer_height_mm" for change in changes)
    if not listed and isinstance(then, dict) and isinstance(now, dict) and then.get("mm") != now.get("mm"):
        changes.append({"field": "check_layer_height", "then": then.get("mm"), "now": now.get("mm"),
                        "recheck": RECHECK["layer_height_mm"]})
    return changes


def assess(result, args, model_json, root):
    if args.separate and not args.measurements:
        raise printers.SettingsError("--separate 需要 --measurements")
    parts = []
    if args.measurements:
        for path in args.measurements:
            parts.extend(measured_parts(path, args.separate, root))
    elif args.size:
        parts = [("預計尺寸", args.size)]
    if parts:
        effective = result["effective"]
        limits = [(effective["printer"] or "工作室設備", effective["build_volume_mm"])]
        if result.get("unconfirmed_factory_limit_mm"):
            limits.append(("原廠規格", result["unconfirmed_factory_limit_mm"]))
        checks = []
        project = result.get("slicer_settings")
        modes = result.get("slicer_mode_limits")
        for part, size in parts:
            checks.extend(fit(part, size, volume, device) for device, volume in limits)
            if not project:
                continue
            volume = modes["limit_mm"] if modes and modes["mode"] else project.get("build_volume_mm")
            check = fit(part, size, volume, "切片專案")
            if modes and not modes["mode"]:
                check["device"] = "切片專案平台外框"
                if check["status"] == "within":
                    check.update(status="unknown", pending_mode=True)
            checks.append(check)
            if not project.get("build_volume_mm") and project.get("catalog_volume_mm"):
                checks.append(fit(part, size, project["catalog_volume_mm"], f"{project['printer']} 原廠"))
        result["size_checks"] = checks
    if args.compare:
        result["reprint_changes"] = compare(args.compare, result, root)
    if args.snapshot:
        save_snapshot(args.snapshot, model_json, result)
        result["snapshot_file"] = str(args.snapshot)


def describe(result):
    lines = []
    for check in result.get("size_checks", []):
        status = {"within": "此方向外尺寸在範圍內", "exceeds": "此方向超限", "unknown": "成型尺寸待確認"}[check["status"]]
        if check.get("pending_mode"):
            status = "噴嘴模式與可用範圍待確認"
        diff = "，".join(f"{axis} 多 {n:g} mm" for axis, n in check["excess_mm"].items())
        if check["unknown_axes"]:
            diff += " 待確認軸 " + "/".join(check["unknown_axes"])
        lines.append(f"{check['part']} · {check['device']} · {check['size_mm']} mm · {status} {diff}".rstrip())
    if "reprint_changes" in result and not result["reprint_changes"]:
        lines.append("重印設備設定與當版相同。")
    for change in result.get("reprint_changes", []):
        lines.append(f"{change['field']}：{change['then']} → {change['now']}，{change['recheck']}。")
    if result.get("snapshot_file"):
        lines.append(f"設備紀錄已存到 {result['snapshot_file']}。")
    return lines
