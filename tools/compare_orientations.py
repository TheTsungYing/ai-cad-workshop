"""Compare print orientations of one printed part by slicing each in the background.

Run from the model folder, one printed part per run:
    python ../../tools/compare_orientations.py desk-cable-clip work/r002/desk-cable-clip_r002.step --output work/r002/orientations
    python ../../tools/compare_orientations.py desk-cable-clip work/r002/desk-cable-clip_r002.step --output work/r002/orientations --count 6

The candidates come from cad's geometric ranking (`cad step dfm` or `cad stl dfm` with --candidates;
the cad server must be running, it is never started here). The current orientation is always
compared, then cad's best ranked others until --count (default 4), leaving out those that do not fit
the build volume and mirror twins. The part's mesh (a STEP is converted once with `cad step export`)
is turned into each orientation and every turned mesh is sliced with slice_report.py. The part's mesh
is checked for holes as slice_report.py does (for a STEP also at 0.01 mm): a mesh that is not closed
is still compared, with exit code 5. Rows are ranked: print requirement failures last, then no
support needed first, less support filament, shorter time as it would really be printed, cad's rank.
It writes orientation-report.json and prints a table with a recommendation. Exit codes: 0 compared,
1 candidates, conversion or every slice failed, or the output folder is in use, 3 no Bambu Studio or
settings undecided (cad's geometric ranking is still listed), 5 the part's mesh is not closed (fix
the geometry; it comes before the other codes). The last line printed names the exit code.
"""

import argparse
from datetime import datetime
import json
import math
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

if __package__:
    from . import file_record, measure_mesh, print_settings, printers, releases, slice_report as sr
else:
    import file_record
    import measure_mesh
    import print_settings
    import printers
    import releases
    import slice_report as sr

ROOT = Path(__file__).resolve().parents[1]
REPORT_NAME = "orientation-report.json"
DEFAULT_COUNT = 4
CURRENT = "current_plus_z"
IDENTITY = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
CURRENT_LABEL = "目前"
SWITCH_TIME_RATIO = 0.9  # switch when the real time is at least 10% shorter
# "Almost the same" for mirror twins: (relative tolerance, absolute floor) per figure. cad's support
# volume is a sampled estimate, so twins differ more there than in height or bed contact: 1.23 vs
# 1.28 mm3 and 1982 vs 2035 mm3 (2.6%) on the cable clip.
TWIN_TOLERANCES = {"build_height_mm": (0.01, 0.1), "bed_contact_mm2": (0.01, 1.0),
                   "support_volume_mm3": (0.05, 1.0)}
BBOX_TOLERANCE_MM = 0.1
BBOX_RELATIVE = 0.01
CAD_TIMEOUT = 600
EXIT_DONE, EXIT_FAILED, EXIT_SKIPPED = 0, 1, 3
EXIT_MESH = sr.MESH_NOT_CLOSED
EXIT_TEXT = {
    EXIT_DONE: "比較完成",
    EXIT_FAILED: "沒有比較結果，原因見上面的「失敗」",
    EXIT_SKIPPED: "沒有切片，只有 cad 的幾何估算",
    EXIT_MESH: "來源網格不封閉，優先於其他結束碼；修正幾何後重新比較",
}

SettingsError = printers.SettingsError


class CandidateError(Exception):
    """cad could not list candidate orientations."""


# ---------------------------------------------------------------------------
# Getting candidates from cad


def cad_flags(effective, layer_mm=None):
    """cad dfm flags for the workshop's effective nozzle and build volume and the layer height the
    slice will use (`layer_mm`, else the explicit setting), when known."""
    flags = []
    if effective.get("nozzle_mm") is not None:
        flags += ["--nozzle", print_settings.format_number(effective["nozzle_mm"])]
    if layer_mm is None:
        layer_mm = effective.get("layer_height_mm")
    if layer_mm is not None:
        flags += ["--layer-height", print_settings.format_number(layer_mm)]
    volume = effective.get("build_volume_mm")
    if isinstance(volume, list) and len(volume) == 3 and None not in volume:
        flags += ["--build-volume", "x".join(print_settings.format_number(v) for v in volume)]
    return flags


def cad_candidates(path, kind, flags, folder):
    """Run `cad <step|stl> dfm ... --candidates --json` and return its parsed JSON; never starts cad."""
    cad = shutil.which("cad")
    if not cad:
        raise CandidateError("找不到 cad 命令，無法取得候選擺向")
    argv = [cad, kind, "dfm", str(path), "--process", "printing", "--technology", "fdm", *flags,
            "--candidates", "--json"]
    try:
        result = subprocess.run(argv, cwd=folder, capture_output=True, encoding="utf-8", errors="replace",
                                timeout=CAD_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CandidateError(f"cad {kind} dfm 無法執行：{error}") from None
    output = " ".join((result.stderr + " " + result.stdout).split())
    if "not running" in output:
        raise CandidateError("cad 服務沒有在執行，無法取得候選擺向。請先執行 `cad server start` 再比較")
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise CandidateError(f"cad {kind} dfm 沒有回傳 JSON（結束碼 {result.returncode}）："
                             f"{output[:500] or '沒有訊息'}") from None


def candidate_list(data):
    """The candidates in cad's answer (or a list given as is), validated."""
    if isinstance(data, dict):
        found = (((data.get("measurements") or {}).get("orientations") or {}).get("candidates"))
        if found is None:
            reason = data.get("reason") or data.get("status")
            raise CandidateError("cad 的回答沒有候選擺向（measurements.orientations.candidates）"
                                 + (f"：{reason}" if reason else ""))
        data = found
    if not isinstance(data, list) or not data:
        raise CandidateError("cad 沒有列出任何候選擺向")
    result = []
    for item in data:
        matrix = item.get("rotation") if isinstance(item, dict) else None
        if not (isinstance(matrix, list) and len(matrix) == 3
                and all(isinstance(row, list) and len(row) == 3 and all(printers.is_number(v) for v in row)
                        for row in matrix)):
            raise CandidateError(f"cad 的候選擺向格式不符（缺少 3×3 rotation）：{json.dumps(item, ensure_ascii=False)[:200]}")
        result.append(item)
    return result


# ---------------------------------------------------------------------------
# Choosing


def is_identity(matrix):
    return all(abs(matrix[r][c] - (1.0 if r == c else 0.0)) < 1e-6 for r in range(3) for c in range(3))


def close(a, b, relative, floor):
    if a is None or b is None:
        return False
    return abs(a - b) <= max(floor, relative * max(abs(a), abs(b)))


def twin_of(candidate, chosen):
    """The chosen candidate whose height, bed contact and support estimate all match, or None."""
    for other in chosen:
        if all(close(candidate.get(key), other.get(key), relative, floor)
               for key, (relative, floor) in TWIN_TOLERANCES.items()):
            return other
    return None


def rank_key(candidate):
    rank = candidate.get("rank")
    return (rank if printers.is_number(rank) else math.inf,)


def choose(candidates, count):
    """Pick the orientations to slice: the current one first, then cad's rank order.

    Returns (chosen, considered); considered lists every candidate with whether it was chosen and why
    not.
    """
    current = next((c for c in candidates if c.get("orientation") == CURRENT), None)
    if current is None:
        current = {"orientation": CURRENT, "rotation": [list(r) for r in IDENTITY], "rotate": "bd.Rot(0, 0, 0)",
                   "synthesized": True}
    chosen = [current]
    considered = [{"orientation": CURRENT, "rotate": current.get("rotate"), "rank": current.get("rank"),
                   "fits": current.get("fits"), "chosen": True,
                   "note": "cad 沒有列出目前的擺法，以單位矩陣補上" if current.get("synthesized") else None}]
    for candidate in sorted((c for c in candidates if c is not current), key=rank_key):
        entry = {"orientation": candidate.get("orientation"), "rotate": candidate.get("rotate"),
                 "rank": candidate.get("rank"), "fits": candidate.get("fits"), "chosen": False, "skipped": None}
        considered.append(entry)
        if is_identity(candidate["rotation"]):
            entry["skipped"] = "與目前的擺法相同（單位矩陣）"
        elif candidate.get("fits") is False:
            entry["skipped"] = "放不進成型範圍"
        elif len(chosen) >= count:
            entry["skipped"] = f"超過 --count {count}"
        else:
            twin = twin_of(candidate, chosen)
            if twin is not None:
                entry["skipped"] = f"與 {twin.get('orientation')} 幾乎相同（高度、貼床面積、估計支撐體積），視為鏡像雙胞胎"
            else:
                entry["chosen"] = True
                chosen.append(candidate)
    return chosen, considered


# ---------------------------------------------------------------------------
# Turning the mesh


def rotate(triangles, matrix):
    """Apply p' = R·p to every vertex and rest the result on z = 0 (x and y start at 0 too).

    Returns (triangles, size).
    """
    turned = [tuple(tuple(sum(matrix[r][c] * p[c] for c in range(3)) for r in range(3)) for p in triangle)
              for triangle in triangles]
    low = [min(p[k] for t in turned for p in t) for k in range(3)]
    high = [max(p[k] for t in turned for p in t) for k in range(3)]
    moved = [tuple(tuple(p[k] - low[k] for k in range(3)) for p in t) for t in turned]
    return moved, [high[k] - low[k] for k in range(3)]


def normal(triangle):
    a, b, c = triangle
    u = [b[k] - a[k] for k in range(3)]
    v = [c[k] - a[k] for k in range(3)]
    n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
    length = math.sqrt(sum(x * x for x in n))
    return [x / length for x in n] if length else [0.0, 0.0, 0.0]


def write_binary_stl(path, triangles, name="turned"):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = f"compare_orientations {name}".encode("ascii", "replace")[:80].ljust(80, b" ")
    with path.open("wb") as stream:
        stream.write(header)
        stream.write(struct.pack("<I", len(triangles)))
        for triangle in triangles:
            stream.write(struct.pack("<12fH", *normal(triangle), *(c for p in triangle for c in p), 0))
    return path


def size_mismatch(size, bbox):
    """None when the turned mesh's size matches cad's bbox_mm axis by axis, else a short reason."""
    if not (isinstance(bbox, list) and len(bbox) == 3 and all(printers.is_number(v) for v in bbox)):
        return None
    if all(abs(s - b) <= max(BBOX_TOLERANCE_MM, BBOX_RELATIVE * b) for s, b in zip(size, bbox)):
        return None
    same_set = all(abs(s - b) <= max(BBOX_TOLERANCE_MM, BBOX_RELATIVE * b)
                   for s, b in zip(sorted(size), sorted(bbox)))
    detail = "各軸對調" if same_set else "尺寸不同"
    return (f"轉向後網格 {dims(size)} mm，cad 估算 {dims(bbox)} mm（{detail}）："
            f"旋轉矩陣的套用方式可能與 cad 不同")


def dims(values):
    return " × ".join(f"{v:.2f}".rstrip("0").rstrip(".") for v in values)


def slug(name):
    text = re.sub(r"[^A-Za-z0-9_+-]+", "-", name or "orientation").strip("-")
    return text[:60] or "orientation"


# ---------------------------------------------------------------------------
# Ranking and recommendation


def requirement_state(entries, requirements):
    if requirements is None:
        return "not_set", []
    failed = [e["key"] for e in entries if e["result"] == "fail"]
    if failed:
        return "fail", failed
    results = {e["result"] for e in entries}
    if "not_checked" in results:
        return "not_checked", []
    if "pass" in results:
        return "pass", []
    return "not_set", []


def sliced_figures(part, requirements):
    """The figures of one slice_report part, with the ones it would really be printed with."""
    summary = part.get("summary") or {}
    supports = (requirements or {}).get("supports")
    run = sr.printed_run(summary, supports)
    supported = run == "supported"
    needs = summary.get("needs_support")
    return {
        "status": part.get("status"), "reason": part.get("reason"),
        "needs_support": needs,
        "support_g": summary.get("support_g"),
        "total_g": summary.get("total_g"), "time_s": summary.get("time_s"),
        "supported_total_g": summary.get("supported_total_g"),
        "supported_time_s": summary.get("supported_time_s"),
        "printed_run": run if part.get("status") == "ok" else None,
        "printed_time_s": summary.get("supported_time_s") if supported else summary.get("time_s"),
        "printed_total_g": summary.get("supported_total_g") if supported else summary.get("total_g"),
        "slicer_warnings": summary.get("slicer_warnings") or [],
    }


def sort_key(row):
    s = row["slice"]
    needs = s["needs_support"]
    support = 0.0 if needs is False else (s["support_g"] if s["support_g"] is not None else math.inf)
    time = s["printed_time_s"] if s["printed_time_s"] is not None else math.inf
    rank = row["cad"]["rank"] if printers.is_number(row["cad"]["rank"]) else math.inf
    return (row["requirements_state"] == "fail", {False: 0, True: 1}.get(needs, 2), support, time, rank,
            row["index"])


def rank_rows(rows):
    """(ranked indices, excluded indices): rows not sliced ok are excluded."""
    eligible = [r for r in rows if r["slice"]["status"] == "ok"]
    ranked = sorted(eligible, key=sort_key)
    excluded = [r["index"] for r in rows if r["slice"]["status"] != "ok"]
    return [r["index"] for r in ranked], excluded


def percent_shorter(before, after):
    if not before or after is None:
        return None
    return (before - after) / before


def differences(current, best):
    """Support, time and filament of `best` against the current orientation."""
    a, b = current["slice"], best["slice"]
    if a["status"] != "ok":
        return None
    return {
        "needs_support": [a["needs_support"], b["needs_support"]],
        "support_g": [support_value(a), support_value(b)],
        "printed_time_s": [a["printed_time_s"], b["printed_time_s"]],
        "time_shorter_ratio": rounded(percent_shorter(a["printed_time_s"], b["printed_time_s"]), 4),
        "printed_total_g": [a["printed_total_g"], b["printed_total_g"]],
    }


def support_value(s):
    if s["needs_support"] is False:
        return 0.0
    return s["support_g"]


def rounded(value, digits):
    return None if value is None else round(value, digits)


def recommend(rows, ranked):
    """Recommendation dict: action keep, switch or undecided, the orientation and the reasons."""
    by_index = {r["index"]: r for r in rows}
    current = rows[0]
    if not ranked:
        return {"action": "undecided", "index": None, "rotate": None, "orientation": None,
                "reasons": ["沒有任何擺法切片成功"], "differences": None}
    best = by_index[ranked[0]]
    result = {"action": None, "index": best["index"], "rotate": best["rotate"], "orientation": best["orientation"],
              "reasons": [], "differences": None}
    if best is current:
        result.update(action="keep", reasons=["目前的擺法在比較中排第一"])
        return result
    result["differences"] = differences(current, best)
    cur, top = current["slice"], best["slice"]
    best_passes = best["requirements_state"] != "fail"
    reasons = []
    if cur["status"] != "ok":
        if best_passes:
            reasons.append(f"目前的擺法無法切片（{cur['reason'] or cur['status']}），這個擺法可以")
        else:
            result.update(action="undecided", index=None, rotate=None, orientation=None,
                          reasons=[f"目前的擺法無法切片（{cur['reason'] or cur['status']}），"
                                   f"其他擺法也都不符合列印要求"])
            return result
    else:
        if cur["needs_support"] is True and top["needs_support"] is False:
            reasons.append("可以免除支撐")
        ratio = percent_shorter(cur["printed_time_s"], top["printed_time_s"])
        if ratio is not None and ratio >= 1 - SWITCH_TIME_RATIO - 1e-9:
            reasons.append(f"時間少 {ratio:.0%}")
        if current["requirements_state"] == "fail" and best_passes:
            reasons.append("目前的擺法不符合列印要求（" + requirement_names(current["failed_requirements"])
                           + "），這個擺法符合")
    if reasons:
        result.update(action="switch", reasons=reasons)
    else:
        result.update(action="keep", index=current["index"], rotate=current["rotate"],
                      orientation=current["orientation"],
                      reasons=["排第一的擺法與目前差距不大：沒有免除支撐，時間也少不到 10%"],
                      best={"index": best["index"], "rotate": best["rotate"], "orientation": best["orientation"]})
    return result


def requirement_names(keys):
    return "、".join(sr.REQUIREMENT_LABELS.get(k, k) for k in keys)


# ---------------------------------------------------------------------------
# One comparison


def new_doc(model_dir, model_json, given, path, output, count):
    return {"format": 1, "tool": "compare_orientations", "model": model_dir.name, "model_json": model_json,
            "status": None, "exit_code": None, "reason": None,
            "created": datetime.now().astimezone().isoformat(timespec="seconds"),
            "input": given, "input_path": str(path), "input_file": None, "output": str(output), "count": count,
            "app": sr.APP, "app_version": None, "material": None, "material_source": None,
            "print_requirements": None, "candidates_source": None, "cad_flags": [],
            "check_layer_height": None, "source_mesh": None, "source_mesh_checks": [], "mesh_closed": None,
            "candidates_considered": [], "orientations": [], "ranking": [], "excluded": [],
            "recommendation": None, "warnings": [], "slice_report": None}


def compare(model, file, output, *, root=ROOT, cwd=None, count=DEFAULT_COUNT, filament=None, project=None,
            no_project=False, timeout=sr.DEFAULT_TIMEOUT, slicer=None, tolerance=None, dirs=None, command=None,
            converter=sr.cad_convert, candidates=cad_candidates, remember=True):
    """Compare orientations of one part; orientation-report.json is written into `output`.

    `candidates(path, kind, flags, folder)` returns cad's dfm JSON (or a list of candidates);
    `converter(step, stl, tolerance)` turns a STEP into an STL; `command` replaces the slicer.
    """
    if count < 1:
        raise SettingsError("--count 至少要 1")
    root = Path(root)
    cwd = Path(cwd) if cwd is not None else Path.cwd()
    model_json = print_settings.find_model(model, root)
    where = printers.show_path(model_json, root)
    model_data = printers.read_json(model_json, root)
    requirements = sr.print_requirements(model_data, where)
    settings = print_settings.resolve(root / "config", model_json, root, no_project=True)
    path = (cwd / file).resolve()
    output = (cwd / output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    doc = new_doc(model_json.parent, where, file, path, output, count)
    doc["print_requirements"] = requirements
    # The slices get turned copies from the output folder, so the file given here is the one to
    # check against the withdrawn releases.
    note = releases.input_note(path, model_json.parent,
                               releases.check_status(model_data.get("release_status"), where))
    if note:
        doc["warnings"].append(note)

    def fail(reason, status="failed", code=EXIT_FAILED):
        doc.update(status=status, exit_code=code, reason=reason)
        return finish(doc, output)

    suffix = path.suffix.lower()
    if not path.is_file():
        return fail(f"找不到輸入檔 {path}")
    if suffix not in (".step", ".stp", ".stl"):
        return fail(f"只接受 STEP 或 STL，不是 {path.suffix or '沒有副檔名'}")
    try:
        doc["input_file"] = file_record.describe(path)
    except OSError as error:
        return fail(f"無法讀取輸入檔：{error}")
    kind = "stl" if suffix == ".stl" else "step"

    # Candidates, judged at the layer height the slices will use.
    layer = sr.slicer_presets.check_layer_height(root / "config", model_json, root, dirs=dirs, project=project,
                                                 no_project=no_project)
    doc["check_layer_height"] = {key: layer.get(key) for key in ("mm", "origin", "source", "note")}
    flags = cad_flags(settings["effective"], layer.get("mm"))
    doc["cad_flags"] = flags
    doc["candidates_source"] = f"cad {kind} dfm --candidates"
    try:
        listed = candidate_list(candidates(path, kind, flags, output))
    except CandidateError as error:
        return fail(str(error))
    chosen, considered = choose(listed, count)
    doc["candidates_considered"] = considered
    if chosen[0].get("fits") is False:
        doc["warnings"].append("cad 估算目前的擺法放不進成型範圍。")

    # The mesh.
    meshes = output / "meshes"
    try:
        sr.clear_path(meshes)
    except sr.OutputBusy as error:
        return fail(str(error))
    meshes.mkdir(parents=True)
    source = path
    if kind == "step":
        source = meshes / f"{slug(path.stem)}_source.stl"
        try:
            converter(path, source, tolerance)
        except sr.ConversionError as error:
            return fail(str(error))
    doc["source_mesh"] = str(source)
    try:
        _, triangles = measure_mesh.read_stl(source)
    except (measure_mesh.MeshError, OSError, struct.error) as error:
        return fail(f"無法讀取網格 {source}：{error}")
    # Closed or not is the same in every orientation: checked once, on the mesh before turning.
    checks, closed, notes = sr.check_meshes(source, path if kind == "step" else None, tolerance, converter,
                                            output / "mesh-check", slug(path.stem))
    doc.update(source_mesh_checks=checks, mesh_closed=closed)
    doc["warnings"].extend(notes)

    rows = []
    for index, candidate in enumerate(chosen, 1):
        turned, size = rotate(triangles, candidate["rotation"])
        mesh = write_binary_stl(meshes / f"{index:02d}-{slug(candidate.get('orientation'))}.stl", turned,
                                candidate.get("orientation") or "")
        row = {"index": index, "orientation": candidate.get("orientation"), "rotate": candidate.get("rotate"),
               "rotation": candidate["rotation"], "is_current": index == 1,
               "cad": {key: candidate.get(key) for key in ("rank", "score", "support_volume_mm3", "build_height_mm",
                                                           "bed_contact_mm2", "bbox_mm", "fits")},
               "cad_synthesized": bool(candidate.get("synthesized")),
               "mesh": str(mesh), "mesh_size_mm": [round(v, 3) for v in size],
               "slice": None, "requirements": [], "requirements_state": None, "failed_requirements": [],
               "warnings": []}
        mismatch = None if candidate.get("synthesized") else size_mismatch(size, candidate.get("bbox_mm"))
        if mismatch:
            row["warnings"].append(mismatch)
        rows.append(row)
    doc["orientations"] = rows

    # Slicing.
    sliced = sr.report(model, [r["mesh"] for r in rows], str(output / "slices"), root=root, cwd=cwd,
                       filament=filament, project=project, no_project=no_project, timeout=timeout, slicer=slicer,
                       tolerance=None, dirs=dirs, command=command, converter=converter, remember=remember)
    doc["slice_report"] = sliced.get("report_file")
    doc.update(app_version=sliced.get("app_version"), material=sliced.get("material"),
               material_source=sliced.get("material_source"))
    print_settings.add_notes(doc["warnings"], sliced.get("warnings", []))
    for row, part in zip(rows, sliced["parts"]):
        row["slice"] = sliced_figures(part, requirements)
        row["requirements"] = part.get("requirements", [])
        state, failed = requirement_state(row["requirements"], requirements)
        row["requirements_state"], row["failed_requirements"] = state, failed
        # What the mesh check found is the same in every orientation: said once for the source mesh.
        row["warnings"].extend(w for w in part.get("warnings", []) if w != sr.MESH_OPEN_WARNING and w not in notes)

    if sliced["status"] == "skipped":
        reason = next((p["reason"] for p in sliced["parts"] if p.get("reason")), "沒有切片")
        return fail(reason, "skipped", EXIT_SKIPPED)
    ranked, excluded = rank_rows(rows)
    doc["ranking"], doc["excluded"] = ranked, excluded
    if not ranked:
        return fail("所有擺法都沒有切片成功：" + "；".join(
            f"#{r['index']} {r['slice']['reason'] or r['slice']['status']}" for r in rows))
    doc["recommendation"] = recommend(rows, ranked)
    doc.update(status="done", exit_code=EXIT_DONE)
    return finish(doc, output)


def finish(doc, output):
    if doc.get("mesh_closed") is False:
        # As in slice_report: "do not deliver this as it is" comes before the other codes.
        doc["exit_code"] = EXIT_MESH
    path = Path(output) / REPORT_NAME
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    doc["report_file"] = str(path)
    return doc


# ---------------------------------------------------------------------------
# Text output


def millimetres(value):
    return "?" if value is None else f"{value:.1f}".rstrip("0").rstrip(".") + " mm"


def label(row):
    rotate = row["rotate"] or row["orientation"] or "?"
    return f"{CURRENT_LABEL}  {rotate}" if row["is_current"] else rotate


def table(header, rows):
    widths = [max(sr.width(cells[i]) for cells in [header, *rows]) + 2 for i in range(len(header))]
    lines = []
    for cells in [header, *rows]:
        lines.append(("  " + "".join(sr.pad(c, w) for c, w in zip(cells, widths))).rstrip())
    return lines


def requirement_text(row):
    state = row["requirements_state"]
    if state == "fail":
        return f"不符合（{requirement_names(row['failed_requirements'])}）"
    return {"pass": "符合", "not_checked": "未判定", "not_set": "未設定"}.get(state, "-")


def slice_cells(row):
    s = row["slice"]
    needs = s["needs_support"]
    support = "0 g" if needs is False else ("?" if s["support_g"] is None else "約 " + sr.format_grams(s["support_g"]))
    return ["?" if needs is None else ("是" if needs else "否"), support, sr.format_grams(s["printed_total_g"]),
            sr.format_duration(s["printed_time_s"]), requirement_text(row)]


def rank_text(row):
    rank = row["cad"]["rank"]
    return "-" if rank is None else str(rank)


def describe_difference(diff):
    if not diff:
        return None
    parts = []
    before, after = diff["support_g"]
    parts.append(f"支撐 {grams_text(before)} → {grams_text(after)}")
    before, after = diff["printed_time_s"]
    text = f"時間 {sr.format_duration(before)} → {sr.format_duration(after)}"
    ratio = diff["time_shorter_ratio"]
    if ratio is not None:
        text += f"（{'少' if ratio >= 0 else '多'} {abs(ratio):.0%}）"
    parts.append(text)
    before, after = diff["printed_total_g"]
    parts.append(f"總用料 {sr.format_grams(before)} → {sr.format_grams(after)}")
    return "；".join(parts)


def grams_text(value):
    if value is None:
        return "?"
    return "0 g" if value == 0 else "約 " + sr.format_grams(value)


def format_text(doc):
    version = f" ({sr.APP} {doc['app_version']})" if doc.get("app_version") else ""
    lines = [f"Orientation comparison for {doc['model']}{version}"]
    rows = {r["index"]: r for r in doc["orientations"]}
    if doc.get("mesh_closed") is False:
        lines.append(f"  來源網格{sr.mesh_text(doc['source_mesh_checks'], False)}。比較結果僅供參考，"
                     f"請修正幾何後重新匯出再比較。")
    if doc["status"] == "skipped":
        lines.append(f"  沒有實際切片：{doc['reason']}")
        lines.append("  以下是 cad 的幾何估算（不是切片結果）：")
        header = ["#", "擺法", "高度", "估計支撐體積", "貼床面積", "幾何名次", "cad 名稱"]
        body = []
        for row in doc["orientations"]:
            cad = row["cad"]
            volume = "?" if cad["support_volume_mm3"] is None else f"{cad['support_volume_mm3']:g} mm3"
            contact = "?" if cad["bed_contact_mm2"] is None else f"{cad['bed_contact_mm2']:g} mm2"
            body.append([str(row["index"]), label(row), millimetres(row["mesh_size_mm"][2]), volume, contact,
                         rank_text(row), row["orientation"] or ""])
        lines += table(header, body)
    elif doc["status"] == "failed" and not doc["ranking"]:
        lines.append(f"  失敗：{doc['reason']}")
    if doc["ranking"]:
        header = ["#", "擺法", "高度", "需要支撐", "支撐", "總用料", "時間", "列印要求", "幾何名次", "cad 名稱"]
        body = []
        for place, index in enumerate(doc["ranking"], 1):
            row = rows[index]
            body.append([str(place), label(row), millimetres(row["mesh_size_mm"][2]), *slice_cells(row),
                         rank_text(row), row["orientation"] or ""])
        for index in doc["excluded"]:
            row = rows[index]
            body.append(["-", label(row), millimetres(row["mesh_size_mm"][2]), "-", "-", "-", "-",
                         f"未切片（{row['slice']['status']}）", rank_text(row), row["orientation"] or ""])
        lines += table(header, body)
        for index in doc["excluded"]:
            row = rows[index]
            lines.append(f"  {label(row)} 不參與排序：{row['slice']['reason'] or row['slice']['status']}")
    for row in doc["orientations"]:
        for message in row["warnings"]:
            lines.append(f"  提醒（{label(row)}）：{message}")
    advice = doc.get("recommendation")
    if advice:
        if advice["action"] == "switch":
            lines.append(f"  建議：改用 {advice['rotate']}（{advice['orientation']}），" + "、".join(advice["reasons"]) + "。")
        elif advice["action"] == "keep":
            lines.append("  建議：維持目前的擺法。" + "；".join(advice["reasons"]) + "。")
        else:
            lines.append("  建議：無法判定。" + "；".join(advice["reasons"]) + "。")
        diff = describe_difference(advice.get("differences"))
        if diff:
            target = advice.get("best") or advice
            lines.append(f"  {target['rotate']} 與目前相比：{diff}")
        if advice["action"] == "switch":
            lines.append(f"  在模型腳本以 {advice['rotate']} 轉向後重新匯出、量測並切片。")
    if doc["ranking"]:
        lines.append("  支撐、總用料與時間取實際會那樣印的那次切片；高度是轉向後的網格；幾何名次是 cad 的估算。")
    if doc.get("material"):
        lines.append(f"  以 {doc['material']} 計算。")
    if doc["status"] != "failed" and doc.get("print_requirements") is None:
        lines.append("  列印要求：未設定。")
    lines.extend("  提醒：" + message for message in doc["warnings"])
    lines.append(f"報告：{doc.get('report_file')}")
    lines.append(sr.exit_line(doc["exit_code"], EXIT_TEXT[doc["exit_code"]]))
    return "\n".join(lines)


def main(argv=None, root=ROOT, dirs=None, command=None, converter=sr.cad_convert, candidates=cad_candidates):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model", help="model id (models/, then examples/), model folder, or model.json")
    parser.add_argument("file", help="the printed part: a STEP or STL in its current print orientation")
    parser.add_argument("--output", required=True, help="folder for orientation-report.json, meshes and slices")
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT,
                        help="orientations to compare, the current one included (default 4)")
    parser.add_argument("--filament", help="material to slice with, e.g. PETG")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--project", metavar="PROJECT.3mf",
                       help="Bambu Studio project to take the settings from (absolute or relative to the model folder)")
    group.add_argument("--no-project", action="store_true", help="ignore saved projects; use the workshop's presets")
    parser.add_argument("--timeout", type=float, default=sr.DEFAULT_TIMEOUT, help="seconds per slice (default 300)")
    parser.add_argument("--slicer", help="Bambu Studio executable to use")
    parser.add_argument("--tolerance", type=float, help="mesh tolerance in mm for converting STEP (cad step export)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        doc = compare(args.model, args.file, args.output, root=root, count=args.count, filament=args.filament,
                      project=args.project, no_project=args.no_project, timeout=args.timeout, slicer=args.slicer,
                      tolerance=args.tolerance, dirs=dirs, command=command, converter=converter,
                      candidates=candidates)
    except SettingsError as error:
        print(f"compare_orientations: {error}", file=sys.stderr)
        print(sr.exit_line(EXIT_FAILED, sr.NO_REPORT_TEXT), file=sys.stderr)
        return EXIT_FAILED
    except OSError as error:
        print(f"compare_orientations: 無法寫入輸出資料夾或報告：{error}", file=sys.stderr)
        print(sr.exit_line(EXIT_FAILED, sr.NO_REPORT_TEXT), file=sys.stderr)
        return EXIT_FAILED
    if args.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
    else:
        print(format_text(doc))
    return doc["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
