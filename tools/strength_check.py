"""Run a first strength estimate with `cad step solve` and read it away from the held faces' edges.

Run from the model folder:
    python ../../tools/strength_check.py desk-cable-clip work/r002-build/desk-cable-clip_r002.step --output work/r002-build/strength --faces-only
    python ../../tools/strength_check.py desk-cable-clip work/r002-build/desk-cable-clip_r002.step --output work/r002-build/strength
    python ../../tools/strength_check.py zv1-camera-grip work/r003/zv1-camera-grip_r003_analysis.step --output work/r003/strength --delivered work/r003/zv1-camera-grip_r003.step

The load cases come from the model's src/strength.json (templates/strength.json): faces are picked by
geometry (surface, normal, centre, area), material values from config/print-materials.json. The tool
first reads `cad doctor --json`; when the `calculix` integration is not installed it does not call
`cad step solve` at all (that would download it) unless --allow-download says the user agreed.

A rigidly held face makes a stress peak at its edges that is not real and grows as the mesh gets
finer. The edges of the held faces are found in result.glb, every node of result.vtu gets its
distance to them, and the stress is read beyond an exclusion distance (1.5 x the mesh size unless
--exclude-mm). Both files are read with the standard library only.

Files to keep go to --output (strength-report.json, strength-summary.md, faces.json, a copy of the
scenario, and per case study.json, result.json and the pictures); result.vtu and result.glb go to
--large (default work/strength-recompute/<output path joined with '-'>/). Exit codes: 0 ok, 1 input error or a
failed solve, 3 not run (no solver installed, or no cad), 4 solved but a case is below its margin
(by the adopted reading, or by the highest reading 1 to 2 mesh sizes from the held faces) or moves
more than its limit, 5 a face condition matches no face or more than one, 6 the STEP cannot be meshed for analysis.
When several apply: 3, then 5, 6, 1, and 4 last. The last line printed names the exit code.

--summarize-only reads results solved before. A case is read only when the study recorded in its
result.json is the one the scenario gives now and the STEP is the one that was solved.
"""

import argparse
import base64
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import time
import unicodedata

if __package__:
    from . import print_settings, printers
    from .file_record import sha256
else:
    from file_record import sha256
    import print_settings
    import printers

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TIMEOUT = 1800
DEFAULT_SCENARIO = "src/strength.json"
DEFAULT_MARGIN = 2
DEFAULT_POISSON = 0.35
POISSON_WHY = "原廠資料表沒有蒲松比；0.35 是工具內建的假設值（常見 PLA、PETG 文獻值約 0.33 到 0.38）"
NORMAL_TOLERANCE_DEG = 5
CENTER_TOLERANCE_MM = 0.05
EXCLUDE_FACTOR = 1.5
DISTANCE_FACTORS = (0.5, 1, 1.5, 2, 3)
# The reading is called sensitive to the exclusion distance when its readings between 1 and 2 mesh
# sizes span more than this share of the adopted stress.
SENSITIVE_SHARE = 0.1
BASELINE_AREA_SHARE = 0.05
BASELINE_MOVE_MM = 1.0
# What a stress depends on besides the shape, compared with the earlier release's: a mesh size or a
# loaded area within this share of the earlier one is the same; the exclusion distance is rounded to
# 0.1 mm, so it differs only when it is off by more than both limits.
CONDITION_SHARE = 0.05
EXCLUDE_SHARE, EXCLUDE_STEP_MM = 0.1, 0.1
# Forces add up to one force when their resultant is this share of the sum of their sizes.
SAME_DIRECTION_SHARE = 0.999
WELD_MM = 0.001
REPORT_NAME = "strength-report.json"
SUMMARY_NAME = "strength-summary.md"
FACES_NAME = "faces.json"
SOLVE_RECORD = "solve-record.json"  # not result.*: beside the large files, what the results came from
SETUP_PNG = "setup.png"
AWAY_PNG = "stress-away-from-fixture.png"
# Texture coordinates for the pictures stay inside the ramp: at its very ends the sampler shows a
# wrong colour (purple was seen at u = 0).
RAMP_LOW, RAMP_HIGH = 0.01, 0.99
SETUP_U = {"fixture": 0.03, "load": 0.97, "other": 0.5}
MESH_FAILURES = ("geometric matches in the mesher's faces", "Meshing failed", "the mesher sees ",
                 "the mesher produced no volume elements")
MESH_HINT = ("訊息點名的面不一定是受力面，也不一定是要改的面：先看它自己的面積，再檢查和它共邊的碎面、小倒角或自由曲面")
# Loads whose resultant is this share of the sum of their sizes or less are a couple: what they do is
# their moment. A scenario's expected moment may differ from the computed one by the second share.
COUPLE_SHARE = 0.01
MOMENT_SHARE = 0.03
EXIT_PRIORITY = (3, 5, 6, 1, 4)

OK, INPUT_ERROR, NOT_RUN, LOW_MARGIN, FACES_NOT_MATCHED, NO_MESH = 0, 1, 3, 4, 5, 6
EXIT_TEXT = {
    OK: "求解完成，各情境的餘裕都到門檻",
    INPUT_ERROR: "輸入有誤，或有情境求解失敗",
    NOT_RUN: "沒有執行",
    LOW_MARGIN: "求解完成，但有情境的餘裕（含讀數範圍上限的餘裕）低於門檻，或位移超過上限",
    FACES_NOT_MATCHED: "挑面條件不符，沒有求解",
    NO_MESH: "這個 STEP 產生不了分析網格",
}
FACES_ONLY_TEXT = "只列面與材料，沒有求解"
STATUS = {OK: "ok", INPUT_ERROR: "failed", NOT_RUN: "skipped", LOW_MARGIN: "low_margin",
          FACES_NOT_MATCHED: "faces_not_matched", NO_MESH: "no_analysis_mesh"}

AXES = {"+X": (1.0, 0.0, 0.0), "-X": (-1.0, 0.0, 0.0), "+Y": (0.0, 1.0, 0.0), "-Y": (0.0, -1.0, 0.0),
        "+Z": (0.0, 0.0, 1.0), "-Z": (0.0, 0.0, -1.0)}
TOP_KEYS = ("format", "analysis_model", "material", "layers", "margin", "mesh", "faces", "cases", "regions")
ANALYSIS_KEYS = ("source", "differences", "covers", "not_covered")
MATERIAL_KEYS = ("name", "product", "poisson_ratio", "assumed")
ASSUMED_KEYS = ("E_MPa", "strength_in_layer_MPa", "strength_across_layers_MPa", "density_g_cm3", "why")
FACE_KEYS = ("label", "surface", "normal", "normal_tolerance_deg", "center", "tolerance_mm", "area_mm2",
             "pick", "ref")
CASE_KEYS = ("label", "meaning", "fixtures", "loads", "judged_by", "why", "checks", "expected_moment_N_mm")
PICKS = ("only", "largest", "all")
FIXTURE_TYPES = ("fixed", "roller")
LOAD_TYPES = ("force", "pressure", "gravity", "acceleration")
BODY_LOADS = ("gravity", "acceleration")
# What cad 0.11.30 takes for each type and refuses anything beside. Checked here because cad reads the
# study only when it solves, after --faces-only has said all is well.
LOAD_VALUE = {"force": "vector_N", "pressure": "pressure_MPa", "gravity": "vector_g", "acceleration": "vector_g"}
LOAD_VALUE_TEXT = {"vector_N": "[Fx, Fy, Fz]，單位 N", "pressure_MPa": "一個數，單位 MPa，正值往零件內壓",
                   "vector_g": "[x, y, z]，單位 g，例如往下的重力是 [0, 0, -1]"}
CHECK_KEYS = {"stress": ("kind", "label"), "displacement": ("kind", "label", "limit_mm", "faces")}
JUDGED = ("in_layer", "across_layers")
JUDGED_TEXT = {"in_layer": "層內", "across_layers": "層間"}
VERDICT_TEXT = {"ok": "餘裕足夠", "low_margin": "餘裕低於門檻", "below_strength": "低於強度",
                "range_below_margin": "讀數範圍上限的餘裕低於門檻",
                "inconclusive": "沒有可用的結論", "displacement_over_limit": "位移超過上限"}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")

LIMITS = [
    "初步估算：線性靜力、剛性固定，不涵蓋疲勞、衝擊、潛變、溫度與鎖付預力。是否足夠以試印與實際使用為準。",
    "排除區內的應力沒有讀。零件最窄處就在固定面邊緣時會低估，要在分析用的模型把固定面移遠再算。",
    "結果只有 von Mises 應力，層內或層間是依受力方式判斷的，不是逐點驗證。",
    "分析把零件當成實心的等向材料，沒有計入填充率、壁數與列印缺陷。",
    "原廠試片的列印條件與使用者的設定不同。",
]


class CheckError(Exception):
    """Bad input: the scenario, model.json, the materials table or the command line."""


class CadMissing(Exception):
    """No `cad` command to run."""


# ---------------------------------------------------------------------------
# Small helpers


def is_number(value):
    return printers.is_number(value)


def exit_line(code, text=None):
    return f"結束碼 {code}：{text or EXIT_TEXT[code]}"


def fmt(value, digits=1):
    """A number with at most `digits` decimals and no trailing zeros; '?' for None."""
    if value is None:
        return "?"
    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def fmt_point(point, digits=1):
    return "(" + ", ".join(f"{v:.{digits}f}" for v in point) + ")" if point else "?"


def fmt_mpa(value):
    return "?" if value is None else f"{value:.1f}"


def fmt_factor(value):
    if value is None:
        return "?"
    return fmt(value, 2) if value < 10 else fmt(value, 1)


def fmt_force(value):
    if value is None:
        return "?"
    return fmt(value, 0) if abs(value) >= 10 else fmt(value, 1)


def rounded(value, digits=3):
    return None if value is None else round(float(value), digits)


def rounded_point(point, digits=3):
    return None if point is None else [round(float(v), digits) for v in point]


def norm(vector):
    return math.sqrt(sum(v * v for v in vector))


def direction_text(vector):
    """'+Z' for a vector along an axis, else the unit vector."""
    length = norm(vector)
    if not length:
        return "0"
    unit = [v / length for v in vector]
    for name, axis in AXES.items():
        if sum(a * b for a, b in zip(unit, axis)) > 0.9999:
            return name.replace("-", "−")
    return "(" + ", ".join(fmt(v, 2) for v in unit) + ")"


def width(text):
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in text)


def pad(text, columns):
    return text + " " * max(2, columns - width(text))


def rel(path, base):
    """`path` relative to `base` with forward slashes, else absolute."""
    try:
        return Path(path).resolve().relative_to(Path(base).resolve()).as_posix()
    except ValueError:
        return str(Path(path).resolve())


def parse_json_output(text):
    """The JSON object a `cad ... --json` command printed; None when there is none."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                return data
    return None


def one_line(text, limit=400):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


# ---------------------------------------------------------------------------
# Running cad


def cad_runner(args, timeout=None):
    """Run `cad <args>`; returns (exit code, stdout, stderr). Raises CadMissing without cad."""
    cad = shutil.which("cad")
    if not cad:
        raise CadMissing("找不到 cad 命令（不在 PATH 上）")
    result = subprocess.run([cad, *map(str, args)], capture_output=True, encoding="utf-8", errors="replace",
                            timeout=timeout, stdin=subprocess.DEVNULL)
    return result.returncode, result.stdout or "", result.stderr or ""


def check_solver(runner):
    """(state, detail, version): state is 'ok', 'missing' (made on first need) or 'unknown'."""
    try:
        code, out, err = runner(["doctor", "--json"], timeout=300)
    except CadMissing as error:
        return "no_cad", str(error), None
    except (OSError, subprocess.SubprocessError) as error:
        return "unknown", f"cad doctor 無法執行：{error}", None
    data = parse_json_output(out)
    if data is None or not isinstance(data.get("checks"), list):
        detail = one_line(err or out) or f"結束碼 {code}"
        return "unknown", f"cad doctor 的輸出讀不懂（結束碼 {code}）：{detail}", None
    version = data.get("version") if isinstance(data.get("version"), str) else None
    for check in data["checks"]:
        if isinstance(check, dict) and check.get("name") == "calculix":
            detail = str(check.get("detail") or "")
            if check.get("status") == "ok":
                return "ok", detail, version
            if "made on first need" in detail:
                return "missing", detail, version
            return "unknown", f"calculix 的狀態是 {check.get('status')!r}：{detail}", version
    return "unknown", "cad doctor 沒有列出 calculix", version


def not_run_text(state, detail):
    if state == "missing":
        return "\n".join([
            "沒有執行：求解器還沒安裝。",
            f"  cad doctor：{detail}",
            "  第一次求解會下載求解器 CalculiX、網格產生器 Netgen 與它們用的 CAD 核心到上面的資料夾，",
            "  大小見 docs/setup.md「強度估算」。",
            "  先向使用者說明並取得同意，再加 --allow-download 重跑。",
        ])
    if state == "no_cad":
        return f"沒有執行：{detail}。先確認 cad 已安裝（見 docs/setup.md），本工具不會安裝它。"
    return "\n".join([
        "沒有執行：無法確認求解器是否已安裝，不猜測。",
        f"  {detail}",
        "  先執行 `cad doctor` 看 calculix 一行；已安裝時再重跑，沒安裝時先向使用者說明並取得同意，再加 --allow-download。",
    ])


# ---------------------------------------------------------------------------
# The scenario file


def check_keys(value, allowed, where):
    if not isinstance(value, dict):
        raise CheckError(f"{where} 必須是 JSON 物件")
    unknown = [key for key in value if key not in allowed]
    if unknown:
        raise CheckError(f"{where} 有不認得的欄位 {', '.join(map(repr, unknown))}（可用：{', '.join(allowed)}）")


def check_range(value, where, allow_number=False):
    if allow_number and is_number(value):
        return
    if (isinstance(value, list) and len(value) == 2 and all(v is None or is_number(v) for v in value)
            and value != [None, None] and (None in value or value[0] <= value[1])):
        return
    shape = "一個數或 [下限, 上限]" if allow_number else "[下限, 上限]"
    raise CheckError(f"{where} 必須是 {shape}（null 表示不限，下限不大於上限），不是 {value!r}")


def check_vector(value, where, axes_only=False):
    if isinstance(value, str):
        if value in AXES:
            return
        raise CheckError(f"{where} 必須是 \"+X\" 到 \"-Z\" 之一{'' if axes_only else '或三個數的向量'}，不是 {value!r}")
    if not axes_only and isinstance(value, list) and len(value) == 3 and all(map(is_number, value)) and norm(value):
        return
    raise CheckError(f"{where} 必須是 \"+X\" 到 \"-Z\" 之一{'' if axes_only else '或三個數的向量'}，不是 {value!r}")


def check_text(value, where, required=False):
    if value is None and not required:
        return
    if not isinstance(value, str) or not value.strip():
        raise CheckError(f"{where} 必須是文字")


def check_scenario(data, where="strength.json"):
    """Validate a scenario; raises CheckError naming the field."""
    check_keys(data, TOP_KEYS, where)
    if data.get("format") != 1:
        raise CheckError(f"{where}: format 必須是 1")
    if "analysis_model" in data:
        model = data["analysis_model"]
        check_keys(model, ANALYSIS_KEYS, f"{where}: analysis_model")
        check_text(model.get("source"), f"{where}: analysis_model.source", required=True)
        differences = model.get("differences")
        if not isinstance(differences, list) or not differences:
            raise CheckError(f"{where}: analysis_model.differences 必須逐項寫出改了什麼、為什麼（至少一項）")
        for i, item in enumerate(differences):
            check_keys(item, ("change", "why"), f"{where}: analysis_model.differences[{i}]")
            check_text(item.get("change"), f"{where}: analysis_model.differences[{i}].change", required=True)
            check_text(item.get("why"), f"{where}: analysis_model.differences[{i}].why", required=True)
        check_text(model.get("covers"), f"{where}: analysis_model.covers", required=True)
        check_text(model.get("not_covered"), f"{where}: analysis_model.not_covered")
    if "material" in data:
        material = data["material"]
        check_keys(material, MATERIAL_KEYS, f"{where}: material")
        check_text(material.get("name"), f"{where}: material.name")
        check_text(material.get("product"), f"{where}: material.product")
        if "poisson_ratio" in material:
            poisson = material["poisson_ratio"]
            check_keys(poisson, ("value", "why"), f"{where}: material.poisson_ratio")
            if not (is_number(poisson.get("value")) and 0 < poisson["value"] < 0.5):
                raise CheckError(f"{where}: material.poisson_ratio.value 必須是 0 到 0.5 之間的數")
            check_text(poisson.get("why"), f"{where}: material.poisson_ratio.why", required=True)
        if "assumed" in material:
            assumed = material["assumed"]
            check_keys(assumed, ASSUMED_KEYS, f"{where}: material.assumed")
            for key in ASSUMED_KEYS[:3]:
                if not (is_number(assumed.get(key)) and assumed[key] > 0):
                    raise CheckError(f"{where}: material.assumed.{key} 必須是正數")
            if "density_g_cm3" in assumed and not (is_number(assumed["density_g_cm3"]) and assumed["density_g_cm3"] > 0):
                raise CheckError(f"{where}: material.assumed.density_g_cm3 必須是正數")
            check_text(assumed.get("why"), f"{where}: material.assumed.why", required=True)
    if "layers" in data:
        check_keys(data["layers"], ("normal",), f"{where}: layers")
        if "normal" in data["layers"]:
            check_vector(data["layers"]["normal"], f"{where}: layers.normal")
    if "margin" in data and not (is_number(data["margin"]) and data["margin"] > 0):
        raise CheckError(f"{where}: margin 必須是正數")
    if "mesh" in data and not isinstance(data["mesh"], dict):
        raise CheckError(f"{where}: mesh 必須是 JSON 物件（原樣交給 cad step solve）")
    faces = data.get("faces")
    if not isinstance(faces, dict) or not faces:
        raise CheckError(f"{where}: faces 必須是具名挑面條件的物件（至少一個）")
    for name, cond in faces.items():
        check_face(name, cond, f"{where}: faces.{name}")
    cases = data.get("cases")
    if not isinstance(cases, dict) or not cases:
        raise CheckError(f"{where}: cases 必須是受力情境的物件（至少一個）")
    for name, case in cases.items():
        check_case(name, case, faces, f"{where}: cases.{name}")
    if "regions" in data:
        regions = data["regions"]
        if not isinstance(regions, dict):
            raise CheckError(f"{where}: regions 必須是 JSON 物件")
        for name, region in regions.items():
            check_keys(region, ("label", "x", "y", "z"), f"{where}: regions.{name}")
            check_text(region.get("label"), f"{where}: regions.{name}.label")
            if not any(axis in region for axis in "xyz"):
                raise CheckError(f"{where}: regions.{name} 至少要有 x、y、z 其中一軸的範圍")
            for axis in "xyz":
                if axis in region:
                    check_range(region[axis], f"{where}: regions.{name}.{axis}")


def check_face(name, cond, where):
    if not NAME.fullmatch(str(name)):
        raise CheckError(f"{where}: 名稱只能用英文字母、數字、底線與連字號")
    check_keys(cond, FACE_KEYS, where)
    check_text(cond.get("label"), f"{where}.label")
    if "surface" in cond:
        check_text(cond["surface"], f"{where}.surface", required=True)
    if "normal" in cond:
        check_vector(cond["normal"], f"{where}.normal")
    for key in ("normal_tolerance_deg", "tolerance_mm"):
        if key in cond and not (is_number(cond[key]) and cond[key] >= 0):
            raise CheckError(f"{where}.{key} 必須是不小於 0 的數")
    if "center" in cond:
        center = cond["center"]
        check_keys(center, ("x", "y", "z"), f"{where}.center")
        for axis, value in center.items():
            check_range(value, f"{where}.center.{axis}", allow_number=True)
    if "area_mm2" in cond:
        check_range(cond["area_mm2"], f"{where}.area_mm2")
    if "pick" in cond and cond["pick"] not in PICKS:
        raise CheckError(f"{where}.pick 必須是 {', '.join(map(repr, PICKS))} 之一，不是 {cond['pick']!r}")
    if "ref" in cond and not (isinstance(cond["ref"], str) and cond["ref"].strip()
                              or isinstance(cond["ref"], int) and not isinstance(cond["ref"], bool) and cond["ref"] > 0):
        raise CheckError(f"{where}.ref 必須是面的名稱（文字）或編號（從 1 起的整數）")
    if not any(key in cond for key in ("surface", "normal", "center", "area_mm2", "ref")):
        raise CheckError(f"{where} 沒有任何挑面條件（surface、normal、center、area_mm2 或 ref）")


def check_case(name, case, faces, where):
    if not NAME.fullmatch(str(name)):
        raise CheckError(f"{where}: 情境名稱只能用英文字母、數字、底線與連字號（它也是資料夾名稱）")
    check_keys(case, CASE_KEYS, where)
    for key in ("label", "meaning", "why"):
        check_text(case.get(key), f"{where}.{key}")
    if "judged_by" in case and case["judged_by"] not in JUDGED:
        raise CheckError(f"{where}.judged_by 必須是 \"in_layer\" 或 \"across_layers\"，不是 {case['judged_by']!r}")
    used = {}
    for kind, types in (("fixtures", FIXTURE_TYPES), ("loads", LOAD_TYPES)):
        entries = case.get(kind)
        if not isinstance(entries, list) or not entries:
            raise CheckError(f"{where}.{kind} 必須是至少一項的清單")
        for i, entry in enumerate(entries):
            spot = f"{where}.{kind}[{i}]"
            if not isinstance(entry, dict):
                raise CheckError(f"{spot} 必須是 JSON 物件")
            if entry.get("type") not in types:
                raise CheckError(f"{spot}.type 必須是 {', '.join(map(repr, types))} 之一，不是 {entry.get('type')!r}")
            if entry["type"] in BODY_LOADS:
                check_keys(entry, ("type", "vector_g"), f"{spot}（{entry['type']} 作用在整個零件，不填 faces）")
            else:
                check_keys(entry, ("faces", "type") + ((LOAD_VALUE[entry["type"]],) if kind == "loads" else ()), spot)
                for face in face_names(entry, faces, spot):
                    used.setdefault(face, set()).add(kind)
            if kind == "loads":
                check_load_value(entry, spot)
    both = [face for face, kinds in used.items() if len(kinds) > 1]
    if both:
        raise CheckError(f"{where}: {', '.join(map(repr, both))} 同時用在 fixtures 與 loads；同一個面不能既固定又受力")
    if "checks" in case:
        check_checks(case["checks"], faces, f"{where}.checks")
    if "expected_moment_N_mm" in case and not is_vector(case["expected_moment_N_mm"]):
        raise CheckError(f"{where}.expected_moment_N_mm 必須是對零件原點的力矩 [Mx, My, Mz]（N·mm），不能全為 0")


def is_vector(value):
    return isinstance(value, list) and len(value) == 3 and all(map(is_number, value)) and norm(value) > 0


def face_names(entry, faces, spot):
    names = entry.get("faces")
    if "faces" not in entry:
        raise CheckError(f"{spot} 缺 faces（填 faces 的名稱）")
    if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
        raise CheckError(f"{spot}.faces 必須是 faces 名稱的清單")
    for face in names:
        if face not in faces:
            raise CheckError(f"{spot}.faces 引用了不存在的面名稱 {face!r}（faces 有：{', '.join(faces)}）")
    return names


def check_load_value(entry, spot):
    key = LOAD_VALUE[entry["type"]]
    value = entry.get(key)
    if not (is_number(value) and value != 0 if key == "pressure_MPa" else is_vector(value)):
        raise CheckError(f"{spot}.{key} 必須是{LOAD_VALUE_TEXT[key]}，不能是 0；現在是 {value!r}")


def check_checks(checks, faces, where):
    if not isinstance(checks, list) or not checks:
        raise CheckError(f"{where} 必須是至少一項的清單；只要應力檢查時不用寫")
    for i, entry in enumerate(checks):
        spot = f"{where}[{i}]"
        kind = entry.get("kind") if isinstance(entry, dict) else None
        if not isinstance(kind, str) or kind not in CHECK_KEYS:
            raise CheckError(f"{spot}.kind 必須是 {', '.join(map(repr, CHECK_KEYS))} 之一，不是 {kind!r}")
        check_keys(entry, CHECK_KEYS[kind], spot)
        check_text(entry.get("label"), f"{spot}.label", required="label" in entry)
        if kind == "displacement":
            if not (is_number(entry.get("limit_mm")) and entry["limit_mm"] > 0):
                raise CheckError(f"{spot}.limit_mm 必須是正數（最多能移動幾 mm）")
            if "faces" in entry:
                face_names(entry, faces, spot)
    if sum(entry["kind"] == "stress" for entry in checks) > 1:
        raise CheckError(f"{where} 只能有一個 stress 檢查")


# ---------------------------------------------------------------------------
# Picking faces


def axis_vector(value):
    vector = AXES[value] if isinstance(value, str) else value
    length = norm(vector)
    return [v / length for v in vector]


def bounds_of(value, tolerance):
    if isinstance(value, list):
        return (-math.inf if value[0] is None else value[0], math.inf if value[1] is None else value[1])
    return (value - tolerance, value + tolerance)


def face_failures(face, cond, ordinal):
    """The items of `cond` that `face` does not meet, in words; empty when it matches."""
    failed = []
    if "ref" in cond:
        ref = cond["ref"]
        if isinstance(ref, int):
            if ordinal != ref:
                failed.append(f"編號不是 {ref}")
        elif face.get("ref") != ref and not str(face.get("ref", "")).endswith("/" + ref):
            failed.append("名稱不同")
    if "surface" in cond and face.get("surface") != cond["surface"]:
        failed.append(f"種類是 {face.get('surface')}，不是 {cond['surface']}")
    if "normal" in cond:
        normal = face.get("normal")
        if not normal or not norm(normal):
            failed.append("沒有法向（不是平面）")
        else:
            want = axis_vector(cond["normal"])
            cos = sum(a * b for a, b in zip(want, normal)) / norm(normal)
            angle = math.degrees(math.acos(max(-1.0, min(1.0, cos))))
            limit = cond.get("normal_tolerance_deg", NORMAL_TOLERANCE_DEG)
            if angle > limit + 1e-9:
                failed.append(f"法向差 {fmt(angle, 1)}°（容許 {fmt(limit, 1)}°）")
    center = face.get("center_mm") or [math.nan] * 3
    for i, axis in enumerate("xyz"):
        if axis in cond.get("center", {}):
            low, high = bounds_of(cond["center"][axis], cond.get("tolerance_mm", CENTER_TOLERANCE_MM))
            if not low <= center[i] <= high:
                failed.append(f"中心 {axis} = {fmt(center[i], 3)}，不在 {range_text(low, high)}")
    if "area_mm2" in cond:
        low, high = bounds_of(cond["area_mm2"], 0)
        area = face.get("area_mm2")
        if area is None or not low <= area <= high:
            failed.append(f"面積 {fmt(area, 2)} mm²，不在 {range_text(low, high)}")
    return failed


def range_text(low, high):
    return f"[{'不限' if low == -math.inf else fmt(low, 3)}, {'不限' if high == math.inf else fmt(high, 3)}]"


def face_entry(face, ordinal):
    return {"ref": face.get("ref"), "ordinal": ordinal, "area_mm2": rounded(face.get("area_mm2"), 2),
            "center_mm": rounded_point(face.get("center_mm"), 3), "surface": face.get("surface"),
            "normal": rounded_point(face.get("normal"), 4) if face.get("normal") else None}


def face_text(entry):
    normal = f"，法向 {direction_text(entry['normal'])}" if entry.get("normal") else ""
    return (f"#{entry['ordinal']} {entry['ref']}：{entry.get('surface')}，面積 {fmt(entry.get('area_mm2'), 2)} mm²，"
            f"中心 {fmt_point(entry.get('center_mm'), 2)}{normal}")


def pick_faces(listing, conditions):
    """{name: {"faces": [...], "problem": text or None, "candidates": [...]}} for every condition."""
    picked = {}
    for name, cond in conditions.items():
        results = [(i + 1, face, face_failures(face, cond, i + 1)) for i, face in enumerate(listing)]
        hits = [(ordinal, face) for ordinal, face, failed in results if not failed]
        pick = cond.get("pick", "only")
        entry = {"label": cond.get("label"), "pick": pick, "by_ref": "ref" in cond, "faces": [],
                 "problem": None, "candidates": []}
        if not hits:
            entry["problem"] = "沒有符合的面"
            near = sorted(results, key=lambda item: (len(item[2]), -(item[1].get("area_mm2") or 0)))[:5]
            entry["candidates"] = [{**face_entry(face, ordinal), "failed": failed} for ordinal, face, failed in near]
        elif pick == "only" and len(hits) > 1:
            entry["problem"] = f"有 {len(hits)} 個面符合，條件要求剛好一個"
            entry["candidates"] = [face_entry(face, ordinal) for ordinal, face in hits]
        elif pick == "largest":
            ordinal, face = max(hits, key=lambda item: item[1].get("area_mm2") or 0)
            entry["faces"] = [face_entry(face, ordinal)]
            entry["matched"] = len(hits)
        else:
            entry["faces"] = [face_entry(face, ordinal) for ordinal, face in hits]
            entry["matched"] = len(hits)
        picked[name] = entry
    return picked


def face_conflicts(scenario, picked, cases):
    """Problems where one face is both held and loaded in a case through two names."""
    problems = []
    for case_name in cases:
        case = scenario["cases"][case_name]
        held = {}
        for fixture in case["fixtures"]:
            for name in fixture.get("faces", []):
                for face in picked[name]["faces"]:
                    held.setdefault(face["ref"], name)
        for load in case["loads"]:
            for name in load.get("faces", []):
                for face in picked[name]["faces"]:
                    if face["ref"] in held:
                        problems.append(f"情境 {case_name}：面 #{face['ordinal']} {face['ref']} 同時被 "
                                        f"{held[face['ref']]}（固定）與 {name}（受力）挑到；同一個面不能既固定又受力")
    return problems


# ---------------------------------------------------------------------------
# Material values


def material_key(name, table):
    for key in table:
        if key.casefold() == name.strip().casefold():
            return key
    alias = print_settings.cad_material(name)
    if alias:
        for key in table:
            if key.casefold() == alias.casefold():
                return key
    return None


def group_values(source, section, prefix):
    """[(direction, value list)] of one source's modulus or strength entries starting with `prefix`."""
    values = source.get(section) or {}
    return [(key, value) for key, value in values.items()
            if key.startswith(prefix) and isinstance(value, list) and len(value) == 2 and is_number(value[0])]


def lowest_modulus(sources, own):
    """The lowest modulus over all directions; a product's missing direction falls back to all sources."""
    chosen = None
    for prefix in ("in_layer", "across_layers"):
        candidates, fallback = [], False
        pool = [own] if own is not None else sources
        for source in pool:
            candidates += [(value[0], source["product"], key) for key, value in group_values(source, "modulus", prefix)]
        if not candidates and own is not None:
            fallback = True
            for source in sources:
                candidates += [(value[0], source["product"], key) for key, value in group_values(source, "modulus", prefix)]
        if candidates:
            value, product, key = min(candidates, key=lambda item: item[0])
            if chosen is None or value < chosen["value"]:
                chosen = {"value": value, "from": product, "direction": key, "fallback": fallback}
    return chosen


def lowest_strength(sources, own, prefix):
    candidates, fallback = [], False
    for source in ([own] if own is not None else sources):
        kind = (source.get("strength") or {}).get("kind")
        candidates += [(value[0] - (value[1] or 0), value, source["product"], key, kind)
                       for key, value in group_values(source, "strength", prefix)]
    if not candidates and own is not None:
        fallback = True
        for source in sources:
            kind = (source.get("strength") or {}).get("kind")
            candidates += [(value[0] - (value[1] or 0), value, source["product"], key, kind)
                           for key, value in group_values(source, "strength", prefix)]
    if not candidates:
        return None
    value, pair, product, key, kind = min(candidates, key=lambda item: item[0])
    return {"value": round(value, 3), "nominal": pair[0], "tolerance": pair[1], "from": product,
            "direction": key, "kind": kind, "fallback": fallback}


def resolve_material(spec, table_path, root, default_name):
    """Material values per the strength rule; raises CheckError for a material the table lacks."""
    table = printers.read_json(table_path, root)
    materials = table.get("materials") or {}
    name = spec.get("name") or default_name
    if not name:
        raise CheckError("沒有材料名稱：在 strength.json 寫 material.name，或在 model.json 設定 print_overrides.filament")
    result = {"name": name, "file": printers.show_path(table_path, root), "product": spec.get("product"),
              "assumptions": [], "fallbacks": []}
    poisson = spec.get("poisson_ratio")
    if spec.get("assumed"):
        assumed = spec["assumed"]
        why = assumed["why"]
        result.update(
            E_MPa={"value": assumed["E_MPa"], "from": "假設", "assumed": True, "why": why},
            strength_in_layer_MPa={"value": assumed["strength_in_layer_MPa"], "from": "假設", "assumed": True,
                                   "why": why, "kind": None},
            strength_across_layers_MPa={"value": assumed["strength_across_layers_MPa"], "from": "假設",
                                        "assumed": True, "why": why, "kind": None},
            density_g_cm3=assumed.get("density_g_cm3"))
        result["assumptions"] += ["彈性模數", "層內強度", "層間強度"] + (["密度"] if "density_g_cm3" in assumed else [])
        table_poisson = None
    else:
        key = material_key(name, materials)
        if key is None:
            raise CheckError(
                f"config/print-materials.json 沒有 {name} 的數值（有：{', '.join(materials) or '無'}）。"
                "請把讀過原廠文件的數值補進 config/print-materials.json，或在 strength.json 的 material.assumed "
                "寫明 E_MPa、strength_in_layer_MPa、strength_across_layers_MPa 與 why（報告會全部標示「假設」）。"
                "工具不替沒有資料的材料編數字。")
        entry = materials[key]
        sources = [s for s in entry.get("sources") or [] if isinstance(s, dict) and s.get("product")]
        own = None
        if spec.get("product"):
            own = next((s for s in sources if s["product"].casefold() == spec["product"].casefold()), None)
            if own is None:
                raise CheckError(f"config/print-materials.json 的 {key} 沒有 product {spec['product']!r}"
                                 f"（有：{', '.join(s['product'] for s in sources)}）")
            result["product"] = own["product"]
        result["name"] = key
        modulus = lowest_modulus(sources, own)
        in_layer = lowest_strength(sources, own, "in_layer")
        across = lowest_strength(sources, own, "across_layers")
        if modulus is None or in_layer is None or across is None:
            raise CheckError(f"config/print-materials.json 的 {key} 缺彈性模數或強度，無法估算")
        densities = [s["density"] for s in ([own] if own and is_number(own.get("density")) else sources)
                     if is_number(s.get("density"))]
        density_fallback = bool(own) and not is_number(own.get("density"))
        if density_fallback:
            densities = [s["density"] for s in sources if is_number(s.get("density"))]
        result.update(E_MPa=modulus, strength_in_layer_MPa=in_layer, strength_across_layers_MPa=across,
                      density_g_cm3=min(densities) if densities else None)
        for label, item in (("彈性模數", modulus), ("層內強度", in_layer), ("層間強度", across)):
            if item.get("fallback"):
                result["fallbacks"].append(f"{label}：{own['product']} 沒有這一項，退回各來源的最低值（{item['from']}）")
        if density_fallback and densities:
            result["fallbacks"].append(f"密度：{own['product']} 沒有這一項，退回各來源的最低值")
        table_poisson = entry.get("poisson_ratio") if is_number(entry.get("poisson_ratio")) else None
    if poisson:
        result["poisson_ratio"] = {"value": poisson["value"], "assumed": True, "why": poisson["why"]}
        result["assumptions"].append("蒲松比")
    elif table_poisson is not None:
        result["poisson_ratio"] = {"value": table_poisson, "assumed": False, "why": None}
    else:
        result["poisson_ratio"] = {"value": DEFAULT_POISSON, "assumed": True, "why": POISSON_WHY}
        result["assumptions"].append("蒲松比")
    return result


def material_text(material, markdown=False):
    bold = (lambda t: f"**{t}**") if markdown else (lambda t: t)
    e = material["E_MPa"]
    parts = []
    if e.get("assumed"):
        parts.append(f"E {fmt(e['value'])} MPa（{bold('假設')}）")
    else:
        parts.append(f"E {fmt(e['value'])} MPa（{e['from']}，{DIRECTION_TEXT.get(e['direction'], e['direction'])}方向，"
                     f"{'退回各來源最低' if e.get('fallback') else ('該來源最低' if material.get('product') else '各來源最低')}）")
    for label, key in (("層內強度", "strength_in_layer_MPa"), ("層間強度", "strength_across_layers_MPa")):
        item = material[key]
        if item.get("assumed"):
            parts.append(f"{label} {fmt(item['value'])} MPa（{bold('假設')}）")
        else:
            parts.append(f"{label} {fmt(item['value'])} MPa（{item['from']} {fmt(item['nominal'])} − "
                         f"{fmt(item['tolerance'])}，{STRENGTH_KIND.get(item['kind'], item['kind'])}）")
    poisson = material["poisson_ratio"]
    parts.append(f"蒲松比 {fmt(poisson['value'], 3)}" + (f" 是{bold('假設')}" if poisson["assumed"] else ""))
    if material.get("density_g_cm3") is not None:
        parts.append(f"密度 {fmt(material['density_g_cm3'], 3)} g/cm³")
    return "；".join(parts)


DIRECTION_TEXT = {"in_layer": "層內", "in_layer_vertical_xz": "層內（側立）", "across_layers": "層間"}
STRENGTH_KIND = {"tensile strength": "抗拉強度", "tensile yield strength": "降伏強度"}


def study_material(material):
    across = material["strength_across_layers_MPa"]["value"]
    in_layer = material["strength_in_layer_MPa"]["value"]
    label = material.get("product") or material["name"]
    result = {"name": f"{label} printed (workshop table, lowest values)", "E_MPa": material["E_MPa"]["value"],
              "nu": material["poisson_ratio"]["value"], "yield_MPa": min(across, in_layer)}
    if material.get("density_g_cm3") is not None:
        result["density_t_per_mm3"] = material["density_g_cm3"] * 1e-9
    return result


# ---------------------------------------------------------------------------
# Reading result.vtu and result.glb


VTK_TYPES = {"Float64": "d", "Float32": "f", "Int64": "q", "Int32": "i", "Int16": "h", "Int8": "b",
             "UInt64": "Q", "UInt32": "I", "UInt16": "H", "UInt8": "B"}


def read_vtu(path, names=("Points", "von_mises")):
    """{name: list of values or tuples} of an uncompressed base64 VTU written by cad solve.

    The points array has no Name; it is returned as "Points".
    """
    text = Path(path).read_text(encoding="ascii", errors="replace")
    head = re.search(r"<VTKFile\b[^>]*>", text)
    if not head:
        raise ValueError(f"{Path(path).name} 不是 VTK XML 檔")
    header = head.group(0)
    if "compressor" in header:
        raise ValueError(f"{Path(path).name} 是壓縮的 VTU，工具只讀未壓縮的")
    header_type = re.search(r'header_type="(\w+)"', header)
    size_code = VTK_TYPES.get(header_type.group(1) if header_type else "UInt32", "I")
    points = re.search(r"<Points>(.*?)</Points>", text, re.S)
    found = {}
    for match in re.finditer(r"<DataArray\b([^>]*)>(.*?)</DataArray>", text, re.S):
        attrs = dict(re.findall(r'(\w+)="([^"]*)"', match.group(1)))
        name = attrs.get("Name")
        if name is None and points and points.start(1) <= match.start() < points.end(1):
            name = "Points"
        if name not in names:
            continue
        if attrs.get("format") != "binary":
            raise ValueError(f"{Path(path).name} 的 {name} 不是 binary 格式")
        code = VTK_TYPES[attrs["type"]]
        found[name] = unpack_array(match.group(2), size_code, code, int(attrs.get("NumberOfComponents", 1)))
    missing = [name for name in names if name not in found]
    if missing:
        raise ValueError(f"{Path(path).name} 缺 {', '.join(missing)}")
    return found


def unpack_array(body, size_code, code, components):
    body = "".join(body.split())
    raw = base64.b64decode(body)
    size_bytes = struct.calcsize("<" + size_code)
    length = struct.unpack_from("<" + size_code, raw, 0)[0]
    payload = raw[size_bytes:size_bytes + length]
    if len(payload) < length:
        # Header and data encoded as two base64 blocks.
        head_chars = 4 * math.ceil(size_bytes / 3)
        length = struct.unpack_from("<" + size_code, base64.b64decode(body[:head_chars]), 0)[0]
        payload = base64.b64decode(body[head_chars:])[:length]
    count = length // struct.calcsize("<" + code)
    values = struct.unpack_from(f"<{count}{code}", payload, 0)
    if components == 1:
        return list(values)
    return [values[i:i + components] for i in range(0, count, components)]


GLTF_COMPONENTS = {5126: "f", 5125: "I", 5123: "H", 5121: "B", 5122: "h", 5120: "b"}
GLTF_WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def split_glb(data):
    magic, _, _ = struct.unpack_from("<III", data, 0)
    if magic != 0x46546C67:
        raise ValueError("不是 glb 檔")
    json_length, json_type = struct.unpack_from("<II", data, 12)
    doc = json.loads(data[20:20 + json_length].decode("utf-8"))
    start = 20 + json_length
    bin_length, _ = struct.unpack_from("<II", data, start)
    return doc, bytearray(data[start + 8:start + 8 + bin_length])


def join_glb(doc, binary):
    text = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    binary = bytes(binary) + b"\0" * (-len(binary) % 4)
    total = 12 + 8 + len(text) + 8 + len(binary)
    return (struct.pack("<III", 0x46546C67, 2, total) + struct.pack("<II", len(text), 0x4E4F534A) + text
            + struct.pack("<II", len(binary), 0x004E4942) + binary)


def accessor_layout(doc, index):
    accessor = doc["accessors"][index]
    view = doc["bufferViews"][accessor["bufferView"]]
    code = GLTF_COMPONENTS[accessor["componentType"]]
    components = GLTF_WIDTH[accessor["type"]]
    item = struct.calcsize("<" + code)
    stride = view.get("byteStride") or item * components
    offset = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    return offset, stride, code, components, accessor["count"]


def read_accessor(doc, binary, index):
    offset, stride, code, components, count = accessor_layout(doc, index)
    fmt_ = f"<{components}{code}"
    if stride == struct.calcsize(fmt_):
        values = struct.unpack_from(f"<{count * components}{code}", binary, offset)
        return list(values) if components == 1 else [values[i:i + components] for i in range(0, len(values), components)]
    out = [struct.unpack_from(fmt_, binary, offset + i * stride) for i in range(count)]
    return [v[0] for v in out] if components == 1 else out


def write_accessor(doc, binary, index, values):
    offset, stride, code, components, count = accessor_layout(doc, index)
    fmt_ = f"<{components}{code}"
    for i, value in enumerate(values):
        struct.pack_into(fmt_, binary, offset + i * stride, *(value if components > 1 else (value,)))


def to_model_mm(point):
    """glTF (metres, Y up) -> the part's millimetres, Z up: (x, y, z)_gltf -> (x, -z, y) * 1000."""
    return (point[0] * 1000.0, -point[2] * 1000.0, point[1] * 1000.0)


def read_glb(path):
    """The surface cad solve wrote: undeformed points (mm, part axes), triangles, faces and study."""
    doc, binary = split_glb(Path(path).read_bytes())
    mesh = doc["meshes"][0]
    extras = mesh.get("extras") or {}
    primitive = mesh["primitives"][0]
    attributes = primitive["attributes"]
    scale = float(extras.get("deformation_scale") or 0.0)
    positions = read_accessor(doc, binary, attributes["POSITION"])
    displacement = read_accessor(doc, binary, attributes["_DISPLACEMENT"]) if "_DISPLACEMENT" in attributes else None
    if displacement is not None and scale:
        positions = [(p[0] - scale * d[0], p[1] - scale * d[1], p[2] - scale * d[2])
                     for p, d in zip(positions, displacement)]
    faces = [int(round(f)) for f in read_accessor(doc, binary, attributes["_FACE"])]
    indices = read_accessor(doc, binary, primitive["indices"])
    triangles = [tuple(indices[i:i + 3]) for i in range(0, len(indices), 3)]
    stress = read_accessor(doc, binary, attributes["_VON_MISES"]) if "_VON_MISES" in attributes else None
    return {"doc": doc, "binary": binary, "extras": extras, "scale": scale,
            "points_gltf": positions, "points": [to_model_mm(p) for p in positions],
            "faces": faces, "triangles": triangles, "stress": stress,
            "face_refs": list(extras.get("faces") or []), "study": extras.get("study") or {}}


def study_refs(study, kind):
    refs = []
    for entry in study.get(kind) or []:
        for ref in entry.get("faces") or []:
            if ref not in refs:
                refs.append(ref)
    return refs


def fixture_edges(glb):
    """Segments (pairs of mm points) on the boundary of the held faces, fixed and roller alike.

    A held triangle's edge is on that boundary when no other held triangle shares it; the per-face
    copies of a vertex are welded on a micron grid first, so an edge two held faces share is inside.
    """
    held_refs = set(study_refs(glb["study"], "fixtures"))
    held = {i for i, ref in enumerate(glb["face_refs"]) if ref in held_refs}
    points = glb["points"]
    keys = [tuple(int(round(c / WELD_MM)) for c in p) for p in points]
    count = {}
    for triangle in glb["triangles"]:
        if glb["faces"][triangle[0]] not in held:
            continue
        for a, b in ((0, 1), (1, 2), (2, 0)):
            ka, kb = keys[triangle[a]], keys[triangle[b]]
            if ka == kb:
                continue
            edge = (ka, kb) if ka < kb else (kb, ka)
            if edge in count:
                count[edge][0] += 1
            else:
                count[edge] = [1, triangle[a], triangle[b]]
    return [(points[a], points[b]) for n, a, b in count.values() if n == 1]


def segment_distance(point, segment):
    (ax, ay, az), (bx, by, bz) = segment
    dx, dy, dz = bx - ax, by - ay, bz - az
    length2 = dx * dx + dy * dy + dz * dz
    px, py, pz = point[0] - ax, point[1] - ay, point[2] - az
    t = 0.0 if not length2 else max(0.0, min(1.0, (px * dx + py * dy + pz * dz) / length2))
    ex, ey, ez = px - t * dx, py - t * dy, pz - t * dz
    return math.sqrt(ex * ex + ey * ey + ez * ez)


def distances_to_edges(points, segments, reach):
    """Each point's distance to the nearest segment, or math.inf when it is farther than `reach`.

    Segments are put in a grid of `reach`-sized cells, each in every cell its box grown by `reach`
    touches, so a point only measures the segments in its own cell.
    """
    if not segments:
        return [math.inf] * len(points)
    cell = max(reach, 1e-6)
    grid = {}
    prepared = []
    for index, ((ax, ay, az), (bx, by, bz)) in enumerate(segments):
        dx, dy, dz = bx - ax, by - ay, bz - az
        prepared.append((ax, ay, az, dx, dy, dz, dx * dx + dy * dy + dz * dz))
        low = [math.floor((min(a, b) - reach) / cell) for a, b in ((ax, bx), (ay, by), (az, bz))]
        high = [math.floor((max(a, b) + reach) / cell) for a, b in ((ax, bx), (ay, by), (az, bz))]
        for i in range(low[0], high[0] + 1):
            for j in range(low[1], high[1] + 1):
                for k in range(low[2], high[2] + 1):
                    grid.setdefault((i, j, k), []).append(index)
    reach2 = reach * reach
    out = []
    sqrt = math.sqrt
    for x, y, z in points:
        near = grid.get((math.floor(x / cell), math.floor(y / cell), math.floor(z / cell)))
        best = math.inf
        if near:
            for index in near:
                ax, ay, az, dx, dy, dz, length2 = prepared[index]
                px, py, pz = x - ax, y - ay, z - az
                if length2:
                    t = (px * dx + py * dy + pz * dz) / length2
                    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
                    px, py, pz = px - t * dx, py - t * dy, pz - t * dz
                d2 = px * px + py * py + pz * pz
                if d2 < best:
                    best = d2
        out.append(sqrt(best) if best <= reach2 else math.inf)
    return out


def max_beyond(points, stress, distances, limit, inside=None):
    """(stress, point, nodes) of the highest stress among points farther than `limit` from the edges."""
    best, where, nodes = None, None, 0
    for i, d in enumerate(distances):
        if d > limit and (inside is None or inside(points[i])):
            nodes += 1
            if best is None or stress[i] > best:
                best, where = stress[i], points[i]
    return best, where, nodes


def region_test(region):
    ranges = [(i, bounds_of(region[axis], 0)) for i, axis in enumerate("xyz") if axis in region]
    return lambda p: all(low <= p[i] <= high for i, (low, high) in ranges)


# ---------------------------------------------------------------------------
# Pictures


def picture_glb(glb, u_values, undeformed):
    """A copy of result.glb with new ramp coordinates (u), optionally on the undeformed shape."""
    doc = json.loads(json.dumps(glb["doc"]))
    binary = bytearray(glb["binary"])
    attributes = doc["meshes"][0]["primitives"][0]["attributes"]
    uv = read_accessor(doc, binary, attributes["TEXCOORD_0"])
    clipped = [min(RAMP_HIGH, max(RAMP_LOW, u)) for u in u_values]
    write_accessor(doc, binary, attributes["TEXCOORD_0"], [(u, old[1]) for u, old in zip(clipped, uv)])
    if undeformed:
        points = glb["points_gltf"]
        write_accessor(doc, binary, attributes["POSITION"], points)
        accessor = doc["accessors"][attributes["POSITION"]]
        accessor["min"] = [min(p[i] for p in points) for i in range(3)]
        accessor["max"] = [max(p[i] for p in points) for i in range(3)]
    return join_glb(doc, binary)


def draw(runner, glb_bytes, glb_path, png_path):
    """Write the glb and draw it with `cad glb snapshot`; returns a warning or None."""
    try:
        Path(glb_path).write_bytes(glb_bytes)
        if Path(png_path).exists():
            Path(png_path).unlink()
        code, out, err = runner(["glb", "snapshot", str(glb_path), str(png_path), "--camera", "iso"], timeout=300)
    except (CadMissing, OSError, subprocess.SubprocessError) as error:
        return f"{Path(png_path).name} 沒有畫出：{error}"
    if code != 0 or not Path(png_path).is_file():
        detail = parse_json_output(out) or {}
        message = detail.get("error") or one_line(err or out) or f"結束碼 {code}"
        return f"{Path(png_path).name} 沒有畫出（cad glb snapshot 結束碼 {code}）：{one_line(message, 200)}"
    return None


# ---------------------------------------------------------------------------
# One case


def load_text(load):
    kind = load.get("type")
    if kind == "force" and isinstance(load.get("vector_N"), list):
        return f"{fmt_force(norm(load['vector_N']))} N，{direction_text(load['vector_N'])}"
    if kind == "pressure":
        value = load.get("pressure_MPa")
        return f"壓力 {fmt(value, 3) if is_number(value) else '?'} MPa"
    if kind == "gravity":
        return "重力"
    if kind == "acceleration":
        return "加速度"
    return str(kind)


def study_for(scenario, case_name, picked, material):
    case = scenario["cases"][case_name]

    def swap(entries):
        out = []
        for entry in entries:
            entry = dict(entry)
            if "faces" in entry:
                refs = []
                for name in entry["faces"]:
                    refs += [face["ref"] for face in picked[name]["faces"] if face["ref"] not in refs]
                entry["faces"] = refs
            out.append(entry)
        return out

    study = {"material": study_material(material), "fixtures": swap(case["fixtures"]), "loads": swap(case["loads"]),
             "margin": scenario.get("margin", DEFAULT_MARGIN)}
    if "mesh" in scenario:
        study["mesh"] = scenario["mesh"]
    if "checks" in case:
        study["checks"] = swap(case["checks"])
        if not any(check["kind"] == "stress" for check in study["checks"]):
            # cad adds the stress check only when no checks are given; its result says which face the peak is on.
            study["checks"].append({"kind": "stress"})
    return study


def load_moment(loads, listing):
    """What a study's loads add up to: {resultant_N, moment_N_mm about the part's origin, couple, not_counted}.

    cad spreads a force evenly over the area of its faces, so it acts at their area centroid; a pressure
    on a flat face acts at that face's centroid, against its normal. A pressure on a curved face and the
    loads on the whole part are not worked out here: they are listed in not_counted.
    """
    known = {face.get("ref"): face for face in listing}
    pushes, missed = [], []
    for load in loads:
        faces = [known.get(ref) or {} for ref in load.get("faces") or []]
        areas = [face.get("area_mm2") for face in faces]
        centres = [face.get("center_mm") for face in faces]
        flat = all(face.get("surface") == "plane" and is_vector(face.get("normal")) for face in faces)
        located = bool(faces) and all(is_number(a) and a > 0 for a in areas) and all(
            isinstance(c, list) and len(c) == 3 and all(map(is_number, c)) for c in centres)
        if load["type"] == "force" and located:
            total = sum(areas)
            pushes.append((load["vector_N"], [sum(a * c[i] for a, c in zip(areas, centres)) / total for i in range(3)]))
        elif load["type"] == "pressure" and located and flat:
            for face, area, centre in zip(faces, areas, centres):
                size = load["pressure_MPa"] * area / norm(face["normal"])
                pushes.append(([-size * n for n in face["normal"]], centre))
        else:
            missed.append({"gravity": "重力", "acceleration": "加速度", "pressure": "曲面上的壓力"}.get(load["type"], load["type"]))
    resultant = [sum(force[i] for force, _ in pushes) for i in range(3)]
    moment = [sum(at[(i + 1) % 3] * force[(i + 2) % 3] - at[(i + 2) % 3] * force[(i + 1) % 3] for force, at in pushes)
              for i in range(3)]
    sizes = sum(norm(force) for force, _ in pushes)
    return {"resultant_N": rounded_point(resultant), "moment_N_mm": rounded_point(moment),
            "couple": len(pushes) > 1 and norm(resultant) <= COUPLE_SHARE * sizes, "not_counted": missed}


def moment_problem(name, moment, expected):
    """Why the case must not be solved: its loads do not make the moment the scenario expects. None when they do."""
    if expected is None or moment["not_counted"]:
        return None
    off = norm([a - b for a, b in zip(moment["moment_N_mm"], expected)]) / norm(expected)
    if off <= MOMENT_SHARE:
        return None
    return (f"情境 {name}：負載對原點的力矩是 {fmt_point(moment['moment_N_mm'])} N·mm，expected_moment_N_mm 是 "
            f"{fmt_point(expected)}，相差 {fmt(100 * off)}%，超過 {fmt(100 * MOMENT_SHARE)}%。"
            "請核對力的大小、方向與受力面的位置（沒有求解）")


def moment_text(moment):
    """One line about a couple, an expected moment or a load that is not worked out; None when there is none."""
    parts = []
    if moment["couple"] or moment["expected_N_mm"]:
        parts.append(("力偶，" if moment["couple"] else "") + f"對原點的力矩 {fmt_point(moment['moment_N_mm'])} N·mm，"
                     f"大小 {fmt(norm(moment['moment_N_mm']))}")
        if moment["expected_N_mm"]:
            parts.append(f"預期 {fmt_point(moment['expected_N_mm'])}"
                         + ("，有未計入的負載，沒有比對" if moment["not_counted"] else ""))
    if moment["not_counted"]:
        parts.append(f"未計入：{'、'.join(moment['not_counted'])}")
    return "；".join(parts) or None


STUDY_TEXT = {"material": "材料數值", "fixtures": "固定", "loads": "負載", "mesh": "網格", "checks": "檢查"}


def same_value(a, b):
    """Equal JSON values, numbers to a relative 1e-6."""
    if is_number(a) and is_number(b):
        return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-9)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same_value, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_value(a[key], b[key]) for key in a)
    return a == b


def json_text(value):
    return json.dumps(value, ensure_ascii=False)


def study_differences(solved, wanted):
    """Where two studies differ in what is solved, in words; `margin` and the material's name do not count."""
    def comparable(study):
        study = json.loads(json.dumps(study))
        study.pop("margin", None)
        if isinstance(study.get("material"), dict):
            study["material"].pop("name", None)
        return study

    found = []

    def walk(a, b, path):
        if same_value(a, b):
            return
        if isinstance(a, dict) and isinstance(b, dict):
            for key in list(a) + [key for key in b if key not in a]:
                walk(a.get(key), b.get(key), f"{path}.{key}" if path else key)
        elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b) and all(isinstance(v, dict) for v in a + b):
            for i, pair in enumerate(zip(a, b)):
                walk(*pair, f"{path}[{i}]")
        else:
            label = STUDY_TEXT.get(re.split(r"[.\[]", path)[0], "")
            found.append(f"{label} {path}：{json_text(a)} → {json_text(b)}".strip())

    walk(comparable(solved), comparable(wanted), "")
    return found


def load_items(loads, faces):
    """Each load of a study with the total area of the faces it acts on (None when there is none or it is unknown)."""
    areas = {face.get("ref"): face.get("area_mm2") for entries in faces.values() for face in entries}
    items = []
    for load in loads:
        found = [areas.get(ref) for ref in load.get("faces") or []]
        items.append({"load": load, "area_mm2": round(sum(found), 2) if found and all(map(is_number, found)) else None})
    return items


def one_direction_force(loads):
    """True when every load is a force and they all point the same way, so newtons describe the whole load."""
    vectors = [load.get("vector_N") for load in loads if load.get("type") == "force"]
    if len(vectors) != len(loads) or not all(isinstance(v, list) and len(v) == 3 and all(map(is_number, v)) for v in vectors):
        return False
    total = sum(norm(v) for v in vectors)
    return total > 0 and norm([sum(v[i] for v in vectors) for i in range(3)]) >= SAME_DIRECTION_SHARE * total


def new_case(scenario, name):
    case = scenario["cases"][name]
    return {"label": case.get("label"), "meaning": case.get("meaning"), "status": None, "reason": None,
            "loads": [load_text(load) for load in case["loads"]], "load_items": None, "load_N": None, "reaction_N": None,
            "mesh": None, "solver": None, "fixture_edges": None, "exclude_mm": None, "adopted": None,
            "judged_by": case.get("judged_by", "across_layers"), "judged_by_given": "judged_by" in case,
            "why": case.get("why"), "factor": None, "load_to_reach_strength_N": None, "load_scale_to_strength": None,
            "max_displacement_mm": None, "max_displacement_at_mm": None, "displacement_checks": [], "regions": {}, "verdict": None,
            "findings": [], "notes": [], "warnings": [], "pictures": {}, "files": {"keep": [], "large": []},
            "elapsed_s": None}


def range_top_text(reading, margin):
    return (f"讀數範圍上限 {fmt_mpa(reading['range_top_MPa'])} MPa 的餘裕 {fmt(reading['range_top_factor'], 3)} "
            f"低於門檻 {fmt(margin, 2)}")


def displacement_text(check):
    where = f"{'、'.join(check['faces'])} " if check["faces"] else ""
    return f"{where}最大 {fmt(check['value_mm'], 3)} mm，上限 {fmt(check['limit_mm'], 3)} mm"


def solve_case(runner, step, study_path, large_case, timeout):
    """Run one study. Returns (state, message): state 'ok', 'no_mesh' or 'failed'."""
    large_case.mkdir(parents=True, exist_ok=True)
    for old in large_case.glob("result.*"):
        old.unlink()
    for old in ("stress.png", "displacement.png", SOLVE_RECORD):
        if (large_case / old).exists():
            (large_case / old).unlink()
    try:
        code, out, err = runner(["step", "solve", str(step), "--study", str(study_path), "--out", str(large_case),
                                 "--json"], timeout=timeout)
    except subprocess.TimeoutExpired:
        return "failed", f"求解超過 {fmt(timeout, 0)} 秒，已停止（--timeout 可調整）"
    except (CadMissing, OSError, subprocess.SubprocessError) as error:
        return "failed", f"cad step solve 無法執行：{error}"
    data = parse_json_output(out)
    if (large_case / "result.json").is_file():
        # Exit code 1 with results written is a study with error findings (yields...), not a failure.
        return "ok", None
    message = ""
    if data:
        message = data.get("error") or data.get("summary") or ""
        if not isinstance(message, str):
            message = json.dumps(message, ensure_ascii=False)
    message = message or one_line(err or out) or f"結束碼 {code}"
    if any(text in message for text in MESH_FAILURES) or any(text in (err or "") for text in MESH_FAILURES):
        return "no_mesh", message
    return "failed", f"cad step solve 拒絕或失敗（結束碼 {code}）：{one_line(message, 600)}"


def solve_record(large_case):
    """What was noted when the results in `large_case` were solved; {} for results without a note."""
    try:
        record = json.loads((large_case / SOLVE_RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def check_solved(case, study, study_path, large_case, step_sha256):
    """Why results solved before cannot be read as this case's, or None. Restores study.json from them."""
    solved = json.loads((large_case / "result.json").read_text(encoding="utf-8"))
    recorded = (solved.get("measurements") or {}).get("study")
    problems = []
    if isinstance(recorded, dict):
        study_path.write_text(json.dumps(recorded, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        differences = study_differences(recorded, study)
        if differences:
            problems.append("求解條件和現在的情境檔不同（求解時 → 現在）：" + "；".join(differences))
    else:
        case["warnings"].append("result.json 沒有記錄求解條件，無法確認和現在的情境檔相同")
    record = solve_record(large_case)
    if is_number(record.get("elapsed_s")):
        case["elapsed_s"] = record["elapsed_s"]
    if not isinstance(record.get("step_sha256"), str):
        case["warnings"].append("無法確認是同一個 STEP：這份結果沒有記錄求解時的檔案雜湊")
    elif record["step_sha256"] != step_sha256:
        problems.append("STEP 不是求解時的那一個（檔案雜湊不同；重新匯出也會改變雜湊）")
    return "上次的結果不能沿用，要重新求解。" + "；".join(problems) if problems else None


def read_case(case, scenario, case_name, picked, large_case, keep_case, material, exclude_mm, runner, pictures=True):
    """Read the results of one solved case into `case`; adds pictures."""
    result = json.loads((large_case / "result.json").read_text(encoding="utf-8"))
    measurements = result.get("measurements") or {}
    mesh = measurements.get("mesh") or {}
    refined = measurements.get("refined") or {}
    size = mesh.get("size_mm")
    case["mesh"] = {"size_mm": size, "elements": mesh.get("elements"), "nodes": mesh.get("nodes"),
                    "refined_from_mm": refined.get("from_size_mm"), "solver": mesh.get("solver"),
                    "mesher": mesh.get("mesher")}
    case["load_N"] = measurements.get("applied_force_N")
    case["reaction_N"] = measurements.get("reaction_force_N")
    case["max_displacement_mm"] = rounded(measurements.get("max_displacement_mm"), 4)
    case["max_displacement_at_mm"] = rounded_point(measurements.get("max_displacement_at_mm"))
    case["findings"] = [{"code": f.get("code"), "severity": f.get("severity"), "message": f.get("message")}
                        for f in result.get("findings") or [] if isinstance(f, dict)]
    checks = measurements.get("checks") or []
    # Checks come in the study's order: a displacement check says where the part moves most, not where the peak is.
    judged_stress = next((c for c in checks if isinstance(c, dict) and c.get("kind") == "stress"), None)
    peak_ref = ((judged_stress or {}).get("where") or {}).get("ref")
    if judged_stress is None:
        case["warnings"].append("result.json 沒有應力檢查，不知道峰值在哪個面；只依它離固定面邊緣的距離判斷")
    for check in checks:
        if isinstance(check, dict) and check.get("kind") == "displacement":
            value, limit = check.get("value"), check.get("limit")
            over = check.get("status") == "fails" or (is_number(value) and is_number(limit) and value > limit)
            case["displacement_checks"].append({"label": check.get("label"), "value_mm": rounded(value, 4), "limit_mm": limit,
                                                "faces": check.get("faces") or [], "over": over})
    peak = measurements.get("max_von_mises_MPa")
    if not is_number(peak):
        raise ValueError("result.json 沒有最大應力（measurements.max_von_mises_MPa）")
    peak_at = measurements.get("max_von_mises_at_mm")
    solver = {"peak_MPa": rounded(peak, 4), "peak_at_mm": rounded_point(peak_at), "peak_face_ref": peak_ref,
              "peak_face": None, "peak_distance_to_fixture_edge_mm": None,
              "first_solve_peak_MPa": rounded(refined.get("from_max_von_mises_MPa"), 4),
              "safety_factor": measurements.get("safety_factor"),
              "findings": [f["code"] for f in case["findings"]]}
    case["solver"] = solver

    if not is_number(size) or size <= 0:
        raise ValueError("result.json 沒有網格尺寸（measurements.mesh.size_mm）")
    exclude = exclude_mm if exclude_mm is not None else round(EXCLUDE_FACTOR * size + 1e-9, 1)
    case["exclude_mm"] = exclude
    distances_at = sorted({round(f * size + 1e-9, 1) for f in DISTANCE_FACTORS} | {exclude})

    glb = read_glb(large_case / "result.glb")
    vtu = read_vtu(large_case / "result.vtu")
    points, stress = vtu["Points"], vtu["von_mises"]
    held_refs = study_refs(glb["study"], "fixtures")
    load_refs = study_refs(glb["study"], "loads")
    names = {}
    for name, entry in picked.items():
        for face in entry["faces"]:
            names.setdefault(face["ref"], name)
    solver["peak_face"] = names.get(peak_ref, peak_ref)
    segments = fixture_edges(glb)
    case["fixture_edges"] = {"segments": len(segments),
                             "length_mm": round(sum(norm([b[i] - a[i] for i in range(3)]) for a, b in segments), 2)}
    reach = max(distances_at) + 1e-6
    distances = distances_to_edges(points, segments, reach)
    peak_distance = min((segment_distance(peak_at, s) for s in segments), default=None) if peak_at else None
    solver["peak_distance_to_fixture_edge_mm"] = rounded(peak_distance, 3)
    on_held = peak_ref is not None and peak_ref in held_refs
    solver["peak_on_fixture"] = on_held
    near_edge = peak_distance is not None and peak_distance < exclude

    def readings(inside=None):
        rows = []
        for mm in distances_at:
            value, where, nodes = max_beyond(points, stress, distances, mm, inside)
            rows.append({"mm": mm, "stress_MPa": rounded(value, 2), "at_mm": rounded_point(where, 2), "nodes": nodes})
        return rows

    by_distance = readings()
    if on_held or near_edge:
        value, where, nodes = max_beyond(points, stress, distances, exclude)
        if value is None:
            raise ValueError(f"離固定面邊緣 {fmt(exclude)} mm 以外沒有任何節點；排除距離太大")
        adopted = {"stress_MPa": rounded(value, 2), "at_mm": rounded_point(where, 2), "source": "away_from_fixture_edges",
                   "nodes": nodes}
        why = "在固定面上" if on_held else f"離固定面邊緣 {fmt(peak_distance, 2)} mm，不到排除距離 {fmt(exclude)} mm"
        case["notes"].append(f"求解器峰值 {fmt_mpa(peak)} MPa {why}，不採用")
    else:
        adopted = {"stress_MPa": rounded(peak, 2), "at_mm": rounded_point(peak_at, 2), "source": "solver_peak",
                   "nodes": None}
    strengths = {"in_layer": material["strength_in_layer_MPa"]["value"],
                 "across_layers": material["strength_across_layers_MPa"]["value"]}
    strength = strengths[case["judged_by"]]
    margin = scenario.get("margin", DEFAULT_MARGIN)
    one, two = round(size + 1e-9, 1), round(2 * size + 1e-9, 1)

    def judge_spread(reading, rows, label):
        """Add what the readings between 1 and 2 mesh sizes say about `reading`, and the stress its margin uses."""
        within = [e["stress_MPa"] for e in rows if one <= e["mm"] <= two and e["stress_MPa"] is not None]
        value = reading["stress_MPa"]
        low, high = (min(within), max(within)) if within else (None, None)
        sensitive = bool(value and within) and high - low > SENSITIVE_SHARE * value
        # With --exclude-mm the reading itself can lie outside that range: it counts as one of its ends.
        crosses = bool(value and within) and min(low, value) < strength <= max(high, value)
        reading.update(by_distance=rows, range_MPa=[low, high] if within else None, sensitive_to_distance=sensitive,
                       inconclusive=crosses, margin_stress_MPa=max(value, high) if crosses else value)
        # The reading reaches the margin and the top of the range does not: the reading and its margin stay
        # as they are, and the top is given beside them.
        top = max(high, value) if value and within else None
        top_factor = round(strength / top, 3) if top else None
        below = bool(top) and not crosses and top_factor < margin <= round(strength / value, 3)
        reading.update(range_top_MPa=top, range_top_factor=top_factor, range_below_margin=below)
        between = f"網格尺寸 1 到 2 倍（{fmt(one)} 到 {fmt(two)} mm）之間是 {fmt_mpa(low)} 到 {fmt_mpa(high)} MPa"
        if sensitive:
            case["notes"].append(f"{label}讀數隨排除距離變化：{between}")
        if crosses:
            outside = "" if low <= value <= high else f"（含採用的 {fmt_mpa(value)} MPa）"
            case["notes"].append(f"{label}沒有可用的結論：{'' if sensitive else between + '，'}讀數的範圍{outside}跨過"
                                 f"{JUDGED_TEXT[case['judged_by']]}強度 {fmt(strength)} MPa，餘裕以範圍上限 "
                                 f"{fmt_mpa(reading['margin_stress_MPa'])} MPa 計。加密網格，或在分析用的模型把固定面移遠再算")
        if below:
            case["notes"].append(f"{label}{'' if sensitive else between + '，'}{range_top_text(reading, margin)}；"
                                 f"採用的 {fmt_mpa(value)} MPa 餘裕 {fmt(strength / value, 3)}，達到門檻")

    judge_spread(adopted, by_distance, "")
    case["adopted"] = adopted

    for name, region in (scenario.get("regions") or {}).items():
        rows = readings(region_test(region))
        at = next(e for e in rows if e["mm"] == exclude)
        entry = {"label": region.get("label"), "stress_MPa": at["stress_MPa"], "at_mm": at["at_mm"], "nodes": at["nodes"]}
        case["regions"][name] = entry
        judge_spread(entry, rows, f"範圍 {region.get('label') or name}：")
        entry["factor"] = round(strength / entry["margin_stress_MPa"], 3) if entry["margin_stress_MPa"] else None
        if not at["nodes"]:
            case["warnings"].append(f"範圍 {name} 裡沒有排除區外的節點")

    stress_value = adopted["stress_MPa"]
    if stress_value and stress_value > 0:
        factor = {key: round(value / adopted["margin_stress_MPa"], 3) for key, value in strengths.items()}
    else:
        factor = {key: None for key in strengths}
    factor["judged"] = factor[case["judged_by"]]
    case["factor"] = factor
    case_loads = scenario["cases"][case_name]["loads"]
    body = any(load.get("type") in BODY_LOADS for load in case_loads)
    case["load_scale_to_strength"] = {key: factor[key] for key in strengths}
    applied = case["load_N"] if isinstance(case["load_N"], list) and len(case["load_N"]) == 3 else None
    if applied is None:
        forces = [load["vector_N"] for load in case_loads if load.get("type") == "force" and isinstance(load.get("vector_N"), list)]
        if forces:
            applied = [sum(f[i] for f in forces) for i in range(3)]
    if body:
        case["notes"].append("含重力或加速度的情境不算「到達強度的力」；改看負載要放大幾倍（load_scale_to_strength）")
    elif not one_direction_force(case_loads):
        case["notes"].append("負載不是同一個方向的力（力偶、不同方向的力或壓力），合力不代表負載的大小，"
                             "不算「到達強度的力」；改看負載要放大幾倍（load_scale_to_strength）")
    elif applied is not None and factor["in_layer"] is not None:
        magnitude = norm(applied)
        case["load_to_reach_strength_N"] = {key: round(magnitude * factor[key], 1) for key in strengths}
    if not case["judged_by_given"]:
        case["notes"].append("judged_by 未指定，以層間強度判讀")
    judged = factor["judged"]
    if judged is None:
        case["verdict"] = "ok"
    elif adopted["inconclusive"]:
        case["verdict"] = "inconclusive"
    elif judged < 1:
        case["verdict"] = "below_strength"
    elif judged < margin:
        case["verdict"] = "low_margin"
    elif adopted["range_below_margin"]:
        case["verdict"] = "range_below_margin"
    else:
        case["verdict"] = "ok"
    for check in case["displacement_checks"]:
        if check["over"]:
            case["notes"].append(f"位移超過上限：{displacement_text(check)}")
            if case["verdict"] == "ok":
                case["verdict"] = "displacement_over_limit"
    if adopted["source"] != "solver_peak":
        for finding in case["findings"]:
            if finding["code"] in ("yields", "low_margin"):
                finding["note"] = "依求解器峰值判定，該峰值不採用"

    if pictures:
        held = {i for i, ref in enumerate(glb["face_refs"]) if ref in set(held_refs)}
        loaded = {i for i, ref in enumerate(glb["face_refs"]) if ref in set(load_refs)}
        setup_u = [SETUP_U["fixture"] if f in held else (SETUP_U["load"] if f in loaded else SETUP_U["other"])
                   for f in glb["faces"]]
        warning = draw(runner, picture_glb(glb, setup_u, undeformed=True), large_case / "setup.glb",
                       keep_case / SETUP_PNG)
        if warning:
            case["warnings"].append(warning)
        else:
            case["pictures"]["setup"] = SETUP_PNG
        if glb["stress"] is not None and stress_value:
            away_u = [RAMP_LOW + (RAMP_HIGH - RAMP_LOW) * min(1.0, max(0.0, s / stress_value)) for s in glb["stress"]]
            warning = draw(runner, picture_glb(glb, away_u, undeformed=False), large_case / "stress-away.glb",
                           keep_case / AWAY_PNG)
            if warning:
                case["warnings"].append(warning)
            else:
                case["pictures"]["stress_away"] = AWAY_PNG
        case["pictures"]["deformation_scale"] = glb["scale"]
    return case


# ---------------------------------------------------------------------------
# The whole run


def default_material_name(model_data, model_json, root):
    filament = (model_data.get("print_overrides") or {}).get("filament")
    if isinstance(filament, str):
        filament = [filament]
    if isinstance(filament, list) and filament and isinstance(filament[0], str):
        return filament[0], "model.json print_overrides.filament"
    try:
        names = print_settings.resolve(Path(root) / "config", model_json, root, no_project=True)["effective"]["filament"]
    except (printers.SettingsError, OSError):
        names = None
    if names:
        return names[0], "print_settings.py 的有效耗材"
    return None, None


def default_large(model_dir, output):
    """work/strength-recompute/<the output folder's path inside the model, joined with '-'>.

    The whole path and not only its name: work/r002/strength and work/r003/strength must not share
    a folder, or one run's results replace the other's.
    """
    try:
        parts = list(output.resolve().relative_to(Path(model_dir).resolve()).parts)
    except ValueError:
        parts = [output.name, hashlib.sha256(str(output.resolve()).encode("utf-8")).hexdigest()[:8]]
    if len(parts) > 1 and parts[0] == "work":
        parts = parts[1:]
    return Path(model_dir) / "work" / "strength-recompute" / ("-".join(parts) or "strength")


def released_output(path):
    """True when `path` is inside releases/rNNN/ but not inside an addenda/ folder there."""
    parts = Path(path).resolve().parts
    for i, part in enumerate(parts[:-1]):
        if part == "releases" and re.fullmatch(r"r\d+", parts[i + 1]):
            return "addenda" not in parts[i + 2:]
    return False


def inspect_step(runner, path):
    """(bounds size, volume) from `cad step inspect --json`; raises RuntimeError."""
    try:
        code, out, err = runner(["step", "inspect", str(path), "--json"], timeout=600)
    except (CadMissing, OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(str(error)) from None
    data = parse_json_output(out) or {}
    summary = data.get("summary") or {}
    size = (summary.get("bounds") or {}).get("size")
    if code != 0 or not size:
        raise RuntimeError(one_line(data.get("error") or err or out) or f"結束碼 {code}")
    return [round(v, 3) for v in size], rounded(summary.get("volume"), 1)


def combine(codes):
    for code in EXIT_PRIORITY:
        if code in codes:
            return code
    return OK


def run(args, root=ROOT, runner=None, cwd=None):
    """Do one check; returns (exit code, report or None, message for a run that wrote nothing)."""
    runner = runner or cad_runner
    root = Path(root)
    cwd = Path(cwd) if cwd is not None else Path.cwd()
    model_json = print_settings.find_model(args.model, root)
    model_json = Path(model_json).resolve()
    model_dir = model_json.parent
    model_data = printers.read_json(model_json, root)
    step = (cwd / args.step).resolve()
    if not step.is_file():
        raise CheckError(f"找不到要分析的 STEP：{step}")
    if step.suffix.lower() not in (".step", ".stp"):
        raise CheckError(f"要分析的檔案必須是 STEP，不是 {step.suffix or '沒有副檔名'}")
    delivered = (cwd / args.delivered).resolve() if args.delivered else None
    if delivered is not None and not delivered.is_file():
        raise CheckError(f"找不到交付的 STEP：{delivered}")
    scenario_path = (cwd / args.scenario).resolve() if args.scenario else model_dir / DEFAULT_SCENARIO
    if not scenario_path.is_file():
        raise CheckError(f"找不到情境檔 {scenario_path}（從 templates/strength.json 起草，放在模型的 src/strength.json）")
    scenario = printers.read_json(scenario_path, root)
    check_scenario(scenario, printers.show_path(scenario_path, root))
    is_analysis = delivered is not None or "_analysis" in step.stem
    if is_analysis and "analysis_model" not in scenario:
        raise CheckError("分析對象是簡化模型（檔名帶 _analysis 或給了 --delivered），strength.json 必須有 analysis_model："
                         "逐項寫改了什麼、為什麼不影響受力路徑，以及結論適用與不適用的部位")
    cases = list(scenario["cases"])
    if args.case:
        unknown = [name for name in args.case if name not in scenario["cases"]]
        if unknown:
            raise CheckError(f"--case {', '.join(unknown)} 不在情境檔裡（有：{', '.join(cases)}）")
        cases = [name for name in cases if name in args.case]
    if args.exclude_mm is not None and not args.exclude_mm > 0:
        raise CheckError("--exclude-mm 必須大於 0")
    output = (cwd / args.output).resolve()
    if released_output(output):
        raise CheckError(f"--output {output} 在已交付的版本資料夾裡；已交付的版本不能改。交付後的估算先執行 "
                         "`python tools/releases.py addendum <id> rNNN strength \"強度初步估算\"`，再把 --output 指向它建立的 addenda/ 資料夾")
    large = (cwd / args.large).resolve() if args.large else default_large(model_dir, output)
    material_spec = dict(scenario.get("material") or {})
    if args.material:
        material_spec = {"name": args.material}
    default_name, default_source = default_material_name(model_data, model_json, root)
    material = resolve_material(material_spec, root / "config" / "print-materials.json", root, default_name)
    material["name_source"] = ("命令列 --material" if args.material else
                               "strength.json material.name" if material_spec.get("name") else default_source)
    if material.get("density_g_cm3") is None:
        heavy = [name for name in cases if any(load["type"] in BODY_LOADS for load in scenario["cases"][name]["loads"])]
        if heavy:
            raise CheckError(f"情境 {', '.join(heavy)} 有重力或加速度，需要密度：在 strength.json 的 "
                             "material.assumed.density_g_cm3 寫明，或補進 config/print-materials.json")
    baseline = None
    if args.baseline:
        baseline_path = (cwd / args.baseline).resolve()
        baseline = printers.read_json(baseline_path, root)
        baseline["_path"] = rel(baseline_path, model_dir)
        baseline["_folder"] = str(baseline_path.parent)

    # The solver.
    state, detail, version = check_solver(runner)
    if args.summarize_only:
        pass
    elif state != "ok" and not (args.allow_download and state == "missing"):
        return NOT_RUN, None, not_run_text(state, detail)

    requirements = model_data.get("print_requirements") or {}
    doc = {
        "format": 1, "tool": "strength_check", "status": None, "exit_code": None,
        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
        "model": model_dir.name, "model_json": printers.show_path(model_json, root),
        "scenario": rel(scenario_path, model_dir),
        "mode": "summarize_only" if args.summarize_only else ("faces_only" if args.faces_only else "solve"),
        "analysed": {"file": rel(step, model_dir), "sha256": sha256(step),
                     "kind": "analysis_model" if is_analysis else "delivered", "bounds_mm": None, "volume_mm3": None},
        "delivered": None, "analysis_model": scenario.get("analysis_model"),
        "cad": {"version": version, "solver": None, "mesher": None, "calculix": state,
                "allow_download": bool(args.allow_download)},
        "material": material,
        "layers": {"normal": (scenario.get("layers") or {}).get("normal", "+Z"),
                   "orientation": requirements.get("orientation") if isinstance(requirements, dict) else None},
        "faces": {}, "face_picks": {}, "face_changes": [], "margin": scenario.get("margin", DEFAULT_MARGIN),
        "mesh_settings": scenario.get("mesh"), "output": rel(output, model_dir), "large": rel(large, model_dir),
        "exclude_given": args.exclude_mm is not None, "cases": {}, "baseline": None, "limits": list(LIMITS), "warnings": [], "problems": [],
    }
    if is_analysis:
        doc["limits"].append("分析對象是簡化模型：結論只適用於 analysis_model.covers 列的部位。")
    if state == "missing" and args.allow_download and not args.summarize_only:
        doc["warnings"].append("求解器還沒安裝；已加 --allow-download，第一次求解時 cad 會下載它")
    if args.material:
        doc["warnings"].append(f"以 --material {args.material} 試算，不是情境檔或 model.json 的材料")
    for note in material["fallbacks"]:
        doc["warnings"].append(note)
    try:
        doc["analysed"]["bounds_mm"], doc["analysed"]["volume_mm3"] = inspect_step(runner, step)
    except RuntimeError as error:
        doc["warnings"].append(f"沒有讀到分析對象的外尺寸與體積：{error}")
    if delivered is not None:
        doc["delivered"] = {"file": rel(delivered, model_dir), "sha256": sha256(delivered), "bounds_mm": None,
                            "volume_mm3": None}
        try:
            doc["delivered"]["bounds_mm"], doc["delivered"]["volume_mm3"] = inspect_step(runner, delivered)
        except RuntimeError as error:
            doc["warnings"].append(f"沒有讀到交付件的外尺寸與體積：{error}")

    output.mkdir(parents=True, exist_ok=True)
    # The faces.
    faces_file = output / FACES_NAME
    if args.summarize_only:
        if not faces_file.is_file():
            raise CheckError(f"--summarize-only 需要上次執行留下的 {faces_file}")
        listing = json.loads(faces_file.read_text(encoding="utf-8")).get("listing") or []
    else:
        try:
            code, out, err = runner(["step", "solve", str(step), "--json"], timeout=args.timeout)
        except subprocess.TimeoutExpired:
            raise CheckError("列出面（cad step solve 不給 study）逾時") from None
        except (CadMissing, OSError, subprocess.SubprocessError) as error:
            raise CheckError(f"cad step solve 無法執行：{error}") from None
        data = parse_json_output(out)
        if not data or not isinstance(data.get("faces"), list) or (data.get("ok") is False and not data.get("faces")):
            message = (data or {}).get("error") or one_line(err or out) or f"結束碼 {code}"
            if any(text in str(message) for text in MESH_FAILURES):
                return finish_early(doc, output, NO_MESH, f"這個 STEP 產生不了分析網格：{message}")
            raise CheckError(f"cad step solve 列不出面（結束碼 {code}）：{one_line(message, 600)}")
        listing = data["faces"]
        if data.get("occurrence"):
            doc["occurrence"] = data["occurrence"]
    picked = pick_faces(listing, scenario["faces"])
    doc["face_picks"] = {name: {k: v for k, v in entry.items() if k != "faces"} for name, entry in picked.items()}
    doc["faces"] = {name: entry["faces"] for name, entry in picked.items()}
    for name, entry in picked.items():
        if entry["by_ref"]:
            doc["warnings"].append(f"面 {name} 以編號或名稱指定，零件修改後可能指到別的面")
        if entry["problem"]:
            doc["problems"].append(f"面 {name}（{entry['label'] or ''}）：{entry['problem']}")
    faces_file.write_text(json.dumps({"step": rel(step, model_dir), "listing": listing, "picked": picked},
                                     ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if scenario_path.resolve() != (output / "strength.json").resolve():
        shutil.copyfile(scenario_path, output / "strength.json")
    if baseline is not None:
        doc["face_changes"] = face_changes(baseline, doc["faces"])
    if doc["problems"]:
        return finish(doc, output, FACES_NOT_MATCHED)
    conflicts = face_conflicts(scenario, picked, cases)
    if conflicts:
        doc["problems"] += conflicts
        return finish(doc, output, FACES_NOT_MATCHED)
    doc["load_moments"] = {}
    for name in cases:
        moment = load_moment(study_for(scenario, name, picked, material)["loads"], listing)
        expected = scenario["cases"][name].get("expected_moment_N_mm")
        doc["load_moments"][name] = {**moment, "expected_N_mm": expected}
        problem = moment_problem(name, moment, expected)
        if problem:
            doc["problems"].append(problem)
        elif expected and moment["not_counted"]:
            doc["warnings"].append(f"情境 {name} 的 expected_moment_N_mm 沒有比對：{'、'.join(moment['not_counted'])}未計入力矩")
    if doc["problems"]:
        return finish(doc, output, INPUT_ERROR)
    if args.faces_only:
        return finish(doc, output, OK)

    codes = []
    started = time.monotonic()
    stop_reason = None
    for number, name in enumerate(cases, 1):
        case = new_case(scenario, name)
        doc["cases"][name] = case
        keep_case, large_case = output / name, large / name
        keep_case.mkdir(parents=True, exist_ok=True)
        large_case.mkdir(parents=True, exist_ok=True)
        if stop_reason:
            case.update(status="skipped", reason=stop_reason)
            continue
        study = study_for(scenario, name, picked, material)
        study_path = keep_case / "study.json"
        if not args.summarize_only:
            study_path.write_text(json.dumps(study, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            progress(f"[{number}/{len(cases)}] {name}：求解中（開始後已過 {fmt(time.monotonic() - started, 0)} 秒）")
            began = time.monotonic()
            outcome, message = solve_case(runner, step, study_path, large_case, args.timeout)
            case["elapsed_s"] = round(time.monotonic() - began, 1)
            progress(f"[{number}/{len(cases)}] {name}：{'完成' if outcome == 'ok' else '失敗'}，用時 {fmt(case['elapsed_s'], 0)} 秒")
            if outcome == "no_mesh":
                case.update(status="no_mesh", reason=f"這個 STEP 產生不了分析網格：{message}")
                codes.append(NO_MESH)
                stop_reason = "同一個 STEP 產生不了分析網格，沒有再算"
                continue
            if outcome != "ok":
                case.update(status="failed", reason=message)
                codes.append(INPUT_ERROR)
                continue
            (large_case / SOLVE_RECORD).write_text(json.dumps(
                {"step": doc["analysed"]["file"], "step_sha256": doc["analysed"]["sha256"],
                 "elapsed_s": case["elapsed_s"]}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        elif not (large_case / "result.json").is_file():
            case.update(status="failed", reason=f"--summarize-only 找不到 {rel(large_case / 'result.json', model_dir)}")
            codes.append(INPUT_ERROR)
            continue
        case["load_items"] = load_items(study["loads"], doc["faces"])
        try:
            problem = check_solved(case, study, study_path, large_case, doc["analysed"]["sha256"]) if args.summarize_only else None
            if problem:
                case.update(status="failed", reason=problem)
                codes.append(INPUT_ERROR)
                continue
            read_case(case, scenario, name, picked, large_case, keep_case, material, args.exclude_mm, runner)
        except (OSError, ValueError, KeyError, IndexError, struct.error) as error:
            case.update(status="failed", reason=f"讀不了結果檔：{error}")
            codes.append(INPUT_ERROR)
            continue
        case["status"] = "ok"
        for kept in ("result.json", "stress.png", "displacement.png"):
            source = large_case / kept
            if source.is_file():
                shutil.copyfile(source, keep_case / kept)
        case["files"]["keep"] = [f"{name}/{f}" for f in ("study.json", "result.json", "stress.png", "displacement.png",
                                                         SETUP_PNG, AWAY_PNG) if (keep_case / f).is_file()]
        case["files"]["large"] = [rel(large_case / f, model_dir) for f in ("result.vtu", "result.glb")
                                  if (large_case / f).is_file()]
        doc["cad"]["solver"] = doc["cad"]["solver"] or case["mesh"]["solver"]
        doc["cad"]["mesher"] = doc["cad"]["mesher"] or case["mesh"]["mesher"]
        if case["verdict"] != "ok":
            codes.append(LOW_MARGIN)
    if baseline is not None:
        doc["baseline"] = baseline_table(baseline, doc)
    return finish(doc, output, combine(codes))


def progress(text):
    print(text, file=sys.stderr, flush=True)


def finish_early(doc, output, code, problem):
    doc["problems"].append(problem)
    return finish(doc, output, code)


def finish(doc, output, code):
    doc["exit_code"] = code
    doc["status"] = "faces_only" if (code == OK and doc["mode"] == "faces_only") else STATUS[code]
    report = output / REPORT_NAME
    report.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = output / SUMMARY_NAME
    stopped_early = code == FACES_NOT_MATCHED or (code == INPUT_ERROR and not doc["cases"])
    if summary.is_file() and (doc["mode"] == "faces_only" or stopped_early):
        doc["warnings"].append(f"{SUMMARY_NAME} 是先前執行留下的，不屬於這一次")
        report.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if doc["mode"] != "faces_only" and not stopped_early:
        summary.write_text(summary_markdown(doc), encoding="utf-8")
        doc["summary_file"] = str(summary)
    doc["report_file"] = str(report)
    return code, doc, None


# ---------------------------------------------------------------------------
# Baseline


def face_changes(baseline, faces):
    changes = []
    before_faces = baseline.get("faces") or {}
    for name, after in faces.items():
        before = before_faces.get(name)
        if not before or not after:
            continue
        a, b = before[0], after[0]
        if a.get("area_mm2") is None or b.get("area_mm2") is None:
            continue
        share = abs(b["area_mm2"] - a["area_mm2"]) / a["area_mm2"] if a["area_mm2"] else math.inf
        move = norm([b["center_mm"][i] - a["center_mm"][i] for i in range(3)]) if a.get("center_mm") and b.get("center_mm") else 0
        if share > BASELINE_AREA_SHARE or move > BASELINE_MOVE_MM:
            changes.append({"face": name, "before": {"ref": a.get("ref"), "area_mm2": a["area_mm2"], "center_mm": a.get("center_mm")},
                            "after": {"ref": b.get("ref"), "area_mm2": b["area_mm2"], "center_mm": b.get("center_mm")},
                            "area_change_pct": round(100 * share, 1) if math.isfinite(share) else None,
                            "center_move_mm": round(move, 2)})
    return changes


def dig(data, *keys):
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data


READING_TEXT = {"solver_peak": "求解器峰值", "away_from_fixture_edges": "排除距離外的最大值"}
LOAD_CONDITIONS = ("loads", "load_area_mm2")


def baseline_loads(baseline, name):
    """The earlier case's load_items; an older report has none, but the result.json beside it has the loads."""
    items = dig(baseline, "cases", name, "load_items")
    if items is None:
        try:
            result = json.loads((Path(baseline["_folder"]) / name / "result.json").read_text(encoding="utf-8"))
            items = load_items(dig(result, "measurements", "study", "loads"), baseline.get("faces") or {})
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            return None
    if not (isinstance(items, list) and items and all(isinstance(dig(item, "load"), dict) for item in items)):
        return None
    return items


def baseline_conditions(baseline, doc, name):
    """What the two stresses were computed with and does not match: [{item, label, state, before, after}].

    `state` is "different", or "unknown" when the earlier report does not say. Faces are never
    compared by name: the names change with the shape.
    """
    old, new = dig(baseline, "cases", name), doc["cases"][name]
    found = []

    def check(item, label, before, after, same, show, known=True):
        if not known or before is None:
            found.append({"item": item, "label": label, "state": "unknown", "before": None, "after": show(after)})
        elif not same(before, after):
            found.append({"item": item, "label": label, "state": "different", "before": show(before), "after": show(after)})

    def near(a, b):
        return abs(b - a) <= CONDITION_SHARE * abs(a) + 1e-9

    def mm(value):
        return f"{fmt(value, 3)} mm"

    def number(value):
        return value if is_number(value) else None

    check("mesh_size_mm", "最終網格尺寸", number(dig(old, "mesh", "size_mm")), new["mesh"]["size_mm"], near, mm)
    # None is a value here: no mesh settings were given.
    check("mesh_settings", "網格設定", {"mesh": baseline.get("mesh_settings")}, {"mesh": doc["mesh_settings"]}, same_value,
          lambda value: json_text(value["mesh"]) if value["mesh"] else "未指定", known="mesh_settings" in baseline)
    check("exclude_mm", "排除距離", number(dig(old, "exclude_mm")), new["exclude_mm"],
          lambda a, b: not (abs(a - b) > EXCLUDE_STEP_MM + 1e-9 and abs(a - b) > EXCLUDE_SHARE * a), mm)
    check("reading", "讀數來源", dig(old, "adopted", "source"), new["adopted"]["source"], same_value,
          lambda value: READING_TEXT.get(value, str(value)))
    material = {"name": dig(baseline, "material", "name"), "E_MPa": number(dig(baseline, "material", "E_MPa", "value"))}
    check("material", "材料", material, {"name": doc["material"]["name"], "E_MPa": doc["material"]["E_MPa"]["value"]},
          same_value, lambda value: f"{value['name']}，E {fmt(value['E_MPa'])} MPa", known=None not in material.values())

    before, after = baseline_loads(baseline, name), new["load_items"]
    plain = lambda items: [{k: v for k, v in item["load"].items() if k != "faces"} for item in items]
    short = lambda items: "；".join(load_text(item["load"]) for item in items)
    # Two loads can read the same once rounded: then show them in full.
    rounded_alike = before is not None and short(before) == short(after)
    check("loads", "負載", before, after, lambda a, b: same_value(plain(a), plain(b)),
          lambda items: json_text(plain(items)) if rounded_alike else short(items))
    areas = lambda items: [item.get("area_mm2") for item in items if item["load"].get("faces")]
    if before is None or areas(before) or areas(after):
        check("load_area_mm2", "受力面積", None if before is None else areas(before), areas(after),
              lambda a, b: len(a) == len(b) and all(map(near, a, b)),
              lambda values: "、".join(f"{fmt(v, 2)} mm²" for v in values) or "沒有受力面",
              known=before is not None and all(map(is_number, areas(before) + areas(after))))
    return found


def beyond_exclusion(case):
    """The reading beyond the case's own exclusion distance, whichever reading was adopted."""
    rows = dig(case, "adopted", "by_distance")
    for row in rows if isinstance(rows, list) else []:
        if dig(row, "mm") is not None and dig(row, "mm") == dig(case, "exclude_mm"):
            return dig(row, "stress_MPa")
    return None


def baseline_table(baseline, doc):
    rows = []
    for name, case in doc["cases"].items():
        before = dig(baseline, "cases", name)
        if not before or case.get("status") != "ok":
            continue

        def side(source):
            return {"stress_MPa": dig(source, "adopted", "stress_MPa"),
                    "stress_beyond_exclusion_MPa": beyond_exclusion(source),
                    "max_displacement_mm": dig(source, "max_displacement_mm"),
                    "inconclusive": bool(dig(source, "adopted", "inconclusive")),
                    "load_to_reach_strength_N": dig(source, "load_to_reach_strength_N"),
                    "load_scale_to_strength": dig(source, "load_scale_to_strength"),
                    "mesh_size_mm": dig(source, "mesh", "size_mm")}

        rows.append({"case": name, "label": case.get("label"), "before": side(before), "after": side(case),
                     "conditions": baseline_conditions(baseline, doc, name)})
    return {"file": baseline.get("_path"), "analysed": dig(baseline, "analysed", "file"), "cases": rows}


def baseline_notes(row):
    """What to say about one row of the comparison: conditions that differ, and those nobody can tell."""
    different = [c for c in row["conditions"] if c["state"] == "different"]
    unknown = [c["label"] for c in row["conditions"] if c["state"] == "unknown"]
    listed = lambda items: "；".join(f"{c['label']} {c['before']} → {c['after']}" for c in items)
    notes = []
    if different:
        others = [c for c in different if c["item"] not in LOAD_CONDITIONS]
        loads = [c for c in different if c["item"] in LOAD_CONDITIONS]
        notes.append("計算條件不同，應力不能直接比較" + (f"：{listed(others)}" if others else ""))
        if loads:
            notes.append(f"受力不同：{listed(loads)}")
        if any(c["item"] == "reading" for c in different):
            before, after = (row[side]["stress_beyond_exclusion_MPa"] for side in ("before", "after"))
            notes.append(f"改用同一種讀法（排除距離外的最大值）是 {fmt_mpa(before)} → {fmt_mpa(after)} MPa"
                         if is_number(before) and is_number(after) else "無法判斷同一種讀法的前後差異：缺排除距離那一列的讀數")
    if row["before"]["inconclusive"] != row["after"]["inconclusive"]:
        notes.append("到達強度的力算法不同：讀數範圍跨過強度的那一版以範圍上限計，另一版以採用的應力計，不能直接比較")
    if unknown:
        notes.append(f"無法判斷是否相同（前一版的報告沒有記錄）：{'、'.join(unknown)}")
    return notes


def baseline_reach(row):
    """Newtons when both releases have them, else how many times the load on both sides."""
    before, after = row["before"], row["after"]
    if not (before["load_to_reach_strength_N"] and after["load_to_reach_strength_N"]):
        before, after = ({"load_scale_to_strength": side["load_scale_to_strength"]} for side in (before, after))
    return " → ".join("無法判斷" if text == "?" else text for text in (reach_text(before), reach_text(after)))


# ---------------------------------------------------------------------------
# strength-summary.md


def md(text):
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ")


def size_text(bounds):
    return " × ".join(f"{v:.3f}" for v in bounds) if bounds else "?"


def reach_text(case):
    reach = case.get("load_to_reach_strength_N")
    if reach:
        return f"{fmt_force(reach['in_layer'])} N／{fmt_force(reach['across_layers'])} N"
    scale = case.get("load_scale_to_strength") or {}
    if scale.get("in_layer") is not None:
        return f"負載的 {fmt_factor(scale['in_layer'])} 倍／{fmt_factor(scale['across_layers'])} 倍"
    return "?"


def region_text(region, margin):
    text = f"{fmt_mpa(region['stress_MPa'])} MPa，在 {fmt_point(region['at_mm'])}，餘裕 {fmt_factor(region.get('factor'))}"
    if region.get("sensitive_to_distance"):
        text += f"；隨排除距離 {fmt_mpa(region['range_MPa'][0])} 到 {fmt_mpa(region['range_MPa'][1])} MPa"
    if region.get("range_below_margin"):
        text += f"；{range_top_text(region, margin)}"
    return text + ("；沒有可用的結論，餘裕以範圍上限計" if region.get("inconclusive") else "")


def case_reminders(case, margin):
    notes = []
    if case.get("verdict") == "inconclusive":
        notes.append("沒有可用的結論：讀數範圍跨過強度，餘裕以範圍上限計")
    elif case.get("verdict") == "below_strength":
        notes.append("低於強度")
    elif case.get("verdict") == "low_margin":
        notes.append(f"餘裕低於 {fmt(margin, 2)}")
    elif case.get("verdict") == "range_below_margin":
        notes.append(range_top_text(case["adopted"], margin))
    if not case.get("judged_by_given"):
        notes.append("judged_by 未指定，以層間判讀")
    if (case.get("adopted") or {}).get("sensitive_to_distance"):
        notes.append("讀數隨排除距離變化")
    notes += [f"位移超過上限：{displacement_text(check)}" for check in case.get("displacement_checks") or [] if check["over"]]
    return "；".join(notes)


def summary_markdown(doc):
    cad = doc["cad"]
    tools = f"cad {cad['version'] or '?'}" + (f"，{cad['solver']}" if cad.get("solver") else "")
    lines = ["## 強度估算", "",
             f"線性靜力的初步估算，是否足夠以試印與實際使用為準。由 `tools/strength_check.py` 產生（{tools}）。", ""]
    analysed = doc["analysed"]
    analysed_name = Path(analysed["file"]).name
    if analysed["kind"] == "analysis_model":
        source = (doc.get("analysis_model") or {}).get("source")
        target = f"分析用簡化模型 `{analysed_name}`" + (f"（`{source}`）" if source else "")
        target += f"。外尺寸 {size_text(analysed['bounds_mm'])}"
        if analysed.get("volume_mm3") is not None:
            target += f"，體積 {fmt(analysed['volume_mm3'], 0)} mm³"
        if doc.get("delivered"):
            delivered = doc["delivered"]
            target += f"；交付件 `{Path(delivered['file']).name}` {size_text(delivered['bounds_mm'])}"
            if delivered.get("volume_mm3") is not None:
                target += f"，體積 {fmt(delivered['volume_mm3'], 0)} mm³"
        target += "。改動見下表"
    else:
        target = f"交付檔 `{analysed_name}`，外尺寸 {size_text(analysed['bounds_mm'])}"
    material = doc["material"]
    material_cell = f"`{material['file']}` 的 {material['name']}"
    if material.get("product"):
        material_cell += f"（只用 {material['product']} 的數值）"
    material_cell += "：" + material_text(material, markdown=True)
    if material.get("fallbacks"):
        material_cell += "。" + "；".join(material["fallbacks"])
    layers = doc["layers"]
    layer_cell = f"層的法向 {layers['normal']}"
    if layers.get("orientation"):
        layer_cell += f"（`print_requirements.orientation`：{layers['orientation']}）"
    layer_cell += "。各情境用層內或層間判讀與理由見下表。零件當成實心的等向材料，沒有計入填充率、壁數與列印缺陷"
    solved = {name: case for name, case in doc["cases"].items() if case.get("status") == "ok"}
    meshes = []
    for case in solved.values():
        mesh = case["mesh"]
        text = f"{fmt(mesh['size_mm'], 2)} mm（{mesh['elements']} 個元素"
        text += f"，由 {fmt(mesh['refined_from_mm'], 2)} mm 自動加密）" if mesh.get("refined_from_mm") else "）"
        if text not in meshes:
            meshes.append(text)
    result_cell = "見下表。" + (f"網格 {'、'.join(meshes)}" if meshes else "沒有算完的情境")
    excludes = sorted({case["exclude_mm"] for case in solved.values()})
    dropped = [f"{fmt_mpa(case['solver']['peak_MPa'])}" for case in solved.values() if case["adopted"]["source"] != "solver_peak"]
    exclude_cell = (f"離固定面邊緣 {'、'.join(fmt(v) for v in excludes)} mm 以內的節點"
                    + ("（網格尺寸的 1.5 倍）" if doc.get("exclude_given") is not True else "（命令列指定）")) if excludes else "?"
    if dropped:
        exclude_cell += f"。求解器的峰值 {'、'.join(dropped)} MPa 在固定面上或離固定面邊緣不到排除距離，不採用"
    elif solved:
        exclude_cell += "。求解器的峰值不在排除區內，直接採用"
    lines += ["| 項目 | 內容 |", "| --- | --- |",
              f"| 分析對象 | {md(target)} |",
              f"| 材料數值與來源 | {md(material_cell)} |",
              f"| 層間假設 | {md(layer_cell)} |",
              "| 固定與受力 | 見「挑到的面」與各情境 |",
              f"| 結果 | {md(result_cell)} |",
              f"| 排除的區域 | {md(exclude_cell)} |",
              f"| 結論 | 待填 |", ""]
    margin = doc["margin"]
    lines += ["| 情境 | 力 | 採用的應力 (MPa) 與位置 | 判讀 | 餘裕 | 到達層內／層間強度的力 | 最大位移 (mm) | 提醒 |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, case in doc["cases"].items():
        label = case.get("label") or name
        if case.get("status") != "ok":
            lines.append(f"| {md(label)} | {md('；'.join(case['loads']))} | 沒有結果：{md(case.get('reason'))} | | | | | |")
            continue
        adopted = case["adopted"]
        stress = f"{fmt_mpa(adopted['stress_MPa'])}，在 {fmt_point(adopted['at_mm'])}"
        if adopted.get("sensitive_to_distance") and adopted.get("range_MPa"):
            stress += f"；隨排除距離 {fmt_mpa(adopted['range_MPa'][0])} 到 {fmt_mpa(adopted['range_MPa'][1])}"
        judged = case["judged_by"]
        strength = material["strength_in_layer_MPa" if judged == "in_layer" else "strength_across_layers_MPa"]["value"]
        judge_text = f"{JUDGED_TEXT[judged]} {fmt(strength)} MPa"
        lines.append(f"| {md(label)} | {md('；'.join(case['loads']))} | {md(stress)} | {judge_text} | "
                     f"{fmt_factor(case['factor']['judged'])} | {reach_text(case)} | {fmt(case['max_displacement_mm'], 2)} | "
                     f"{md(case_reminders(case, margin))} |")
    lines.append("")

    lines += ["### 各情境的說明與判讀理由", "", "| 情境 | 代表的動作 | 判讀 | 理由 | 層內餘裕 | 層間餘裕 |", "| --- | --- | --- | --- | --- | --- |"]
    for name, case in doc["cases"].items():
        factor = case.get("factor") or {}
        why = case.get("why") or ("未指定，以層間強度判讀" if not case.get("judged_by_given") else "")
        lines.append(f"| {md(case.get('label') or name)} | {md(case.get('meaning'))} | {JUDGED_TEXT[case['judged_by']]}"
                     f"{'' if case.get('judged_by_given') else '（未指定）'} | {md(why)} | "
                     f"{fmt_factor(factor.get('in_layer'))} | {fmt_factor(factor.get('across_layers'))} |")
    lines.append("")

    lines += ["### 排除距離與讀數", "",
              "離固定面邊緣超過該距離的節點裡，最大的 von Mises 應力（MPa）。", ""]
    for name, case in solved.items():
        adopted = case["adopted"]
        solver = case["solver"]
        where = "在固定面上" if solver.get("peak_on_fixture") else ""
        lines.append(f"- {md(case.get('label') or name)}：求解器峰值 {fmt_mpa(solver['peak_MPa'])} MPa，在 {fmt_point(solver['peak_at_mm'])}"
                     f"（面 {md(solver.get('peak_face'))}，離固定面邊緣 {fmt(solver.get('peak_distance_to_fixture_edge_mm'), 2)} mm{where and '，' + where}）。"
                     f"固定面邊緣 {case['fixture_edges']['segments']} 段，共 {fmt(case['fixture_edges']['length_mm'])} mm。"
                     + "；".join(f"{fmt(e['mm'])} mm：{fmt_mpa(e['stress_MPa'])}" for e in adopted["by_distance"])
                     + f"。採用 {fmt(case['exclude_mm'])} mm 的 {fmt_mpa(adopted['stress_MPa'])} MPa"
                     + ("，" + "；".join(case["notes"]) if case["notes"] else ""))
        for region_name, region in case["regions"].items():
            lines.append(f"  - 範圍 {md(region.get('label') or region_name)}：{region_text(region, doc['margin'])}（{region['nodes']} 個節點）")
    lines.append("")

    lines += ["### 挑到的面", "", "| 名稱 | 用途 | 編號 | 面積 (mm²) | 中心 (mm) | 法向 |", "| --- | --- | --- | --- | --- | --- |"]
    for name, faces in doc["faces"].items():
        label = doc["face_picks"][name].get("label") or ""
        if doc["face_picks"][name].get("by_ref"):
            label += "（以編號指定）"
        for face in faces:
            normal = direction_text(face["normal"]) if face.get("normal") else face.get("surface") or ""
            lines.append(f"| {name} | {md(label)} | #{face['ordinal']} `{md(face['ref'])}` | {fmt(face['area_mm2'], 2)} | "
                         f"{fmt_point(face['center_mm'], 2)} | {normal} |")
    lines.append("")
    moments = {name: moment_text(moment) for name, moment in (doc.get("load_moments") or {}).items()}
    if any(moments.values()):
        lines += [f"- {md(name)} 的負載：{md(text)}" for name, text in moments.items() if text] + [""]
    if doc.get("face_changes"):
        lines += ["和前一版比，下列面的面積或位置變了，請確認仍然是同一個面：", ""]
        for change in doc["face_changes"]:
            lines.append(f"- {change['face']}：面積 {fmt(change['before']['area_mm2'], 2)} → {fmt(change['after']['area_mm2'], 2)} mm²"
                         f"（{fmt(change['area_change_pct'])}%），中心移動 {fmt(change['center_move_mm'], 2)} mm")
        lines.append("")

    model = doc.get("analysis_model")
    if model:
        lines += ["### 簡化模型與交付件的差異", "", "| 改了什麼 | 為什麼不影響這次研究的受力路徑 |", "| --- | --- |"]
        lines += [f"| {md(item['change'])} | {md(item['why'])} |" for item in model["differences"]]
        lines += ["", f"結論適用的部位：{model['covers']}。"]
        if model.get("not_covered"):
            lines.append(f"不適用的部位：{model['not_covered']}。")
        lines.append("")

    baseline = doc.get("baseline")
    if baseline:
        lines += [f"### 和前一版對照", "", f"前一版的報告：`{baseline['file']}`（分析對象 `{baseline.get('analysed')}`）。", "",
                  "| 情境 | 採用的應力 (MPa) 前 → 後 | 最大位移 (mm) 前 → 後 | 到達層內／層間強度的力 前 → 後 | 網格 (mm) 前 → 後 |",
                  "| --- | --- | --- | --- | --- |"]
        for row in baseline["cases"]:
            b, a = row["before"], row["after"]
            lines.append(f"| {md(row['label'] or row['case'])} | {fmt_mpa(b['stress_MPa'])} → {fmt_mpa(a['stress_MPa'])} | "
                         f"{fmt(b['max_displacement_mm'], 2)} → {fmt(a['max_displacement_mm'], 2)} | "
                         f"{baseline_reach(row)} | "
                         f"{fmt(b['mesh_size_mm'], 2)} → {fmt(a['mesh_size_mm'], 2)} |")
        notes = [f"- {md(row['label'] or row['case'])}：{md(note)}" for row in baseline["cases"] for note in baseline_notes(row)]
        lines += [""] + notes + ([""] if notes else [])

    lines += ["### findings", ""]
    for name, case in solved.items():
        items = [f"`{f['code']}`" + (f"（{f['note']}）" if f.get("note") else "") for f in case["findings"]]
        lines.append(f"- {md(case.get('label') or name)}：{'、'.join(items) or '無'}")
    lines.append("")

    lines += ["### 限制", ""] + [f"- {text}" for text in doc["limits"]] + [""]

    lines += ["### 圖", ""]
    for name, case in solved.items():
        pictures = case.get("pictures") or {}
        label = md(case.get("label") or name)
        if pictures.get("setup"):
            lines.append(f"- `{name}/{SETUP_PNG}`：{label}的固定與受力。藍色是固定面，紅色是受力面，綠色是其他面；畫的是未變形的形狀。")
        if pictures.get("stress_away"):
            lines.append(f"- `{name}/{AWAY_PNG}`：{label}的應力分佈，色階 0 到 {fmt_mpa(case['adopted']['stress_MPa'])} MPa"
                         f"（藍到紅），超過的都是紅色；變形放大 {fmt(pictures.get('deformation_scale'), 2)} 倍。")
        lines.append(f"- `{name}/stress.png`、`{name}/displacement.png`：求解器畫的應力與位移圖，色階 0 到求解器峰值。")
        for warning in case.get("warnings", []):
            if "沒有畫出" in warning:
                lines.append(f"  - {md(warning)}")
    lines.append("")

    lines += ["### 檔案", "", "| 檔案 | 內容 |", "| --- | --- |",
              f"| `{REPORT_NAME}` | 完整結果：材料數值與來源、挑到的面、各情境的讀數 |",
              f"| `{SUMMARY_NAME}` | 本摘要 |",
              "| `strength.json` | 這次用的情境檔的副本 |",
              f"| `{FACES_NAME}` | 列出的每個面與挑面結果 |"]
    for name, case in solved.items():
        lines.append(f"| `{name}/` | {', '.join('`' + Path(f).name + '`' for f in case['files']['keep'])} |")
    large = sorted({f for case in solved.values() for f in case["files"]["large"]})
    if large:
        lines.append(f"| 可以重算，不保存 | {', '.join('`' + f + '`' for f in large)} |")
    if analysed["kind"] == "analysis_model":
        lines.append(f"| 由建模者放入 | 簡化模型的 STEP `{analysed_name}` 放在同一個 `strength/` 資料夾；"
                     f"原始碼 `{(doc.get('analysis_model') or {}).get('source', 'src/<零件>_analysis.py')}` 隨 `source/` 快照保存 |")
    lines.append("")
    warnings = doc["warnings"] + [w for case in doc["cases"].values() for w in case.get("warnings", []) if "沒有畫出" not in w]
    if warnings:
        lines += ["### 提醒", ""] + [f"- {md(w)}" for w in warnings] + [""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Text output


def format_text(doc):
    cad = doc["cad"]
    lines = [f"Strength check for {doc['model']} (cad {cad['version'] or '?'}"
             + (f", {cad['solver']}" if cad.get("solver") else "") + ")"]

    def row(label, text, indent=2):
        lines.append(" " * indent + pad(label, 14) + text)

    analysed = doc["analysed"]
    kind = "分析用簡化模型" if analysed["kind"] == "analysis_model" else "交付檔"
    text = f"{analysed['file']}（{kind}），外尺寸 {size_text(analysed['bounds_mm'])}"
    if doc.get("delivered"):
        text += f"；交付件 {size_text(doc['delivered']['bounds_mm'])}"
    row("分析對象", text)
    row("材料", f"{doc['material']['name']}：" + material_text(doc["material"]))
    row("層的法向", doc["layers"]["normal"] + (f"（{doc['layers']['orientation']}）" if doc["layers"].get("orientation") else ""))
    lines.append("  挑到的面")
    for name, entry in doc["face_picks"].items():
        faces = doc["faces"][name]
        if faces:
            for face in faces:
                lines.append(f"    {pad(name, 18)}{face_text(face)}")
        else:
            lines.append(f"    {pad(name, 18)}{entry['problem']}")
            for candidate in entry["candidates"]:
                failed = candidate.get("failed")
                lines.append(f"      候選 {face_text(candidate)}" + (f"；不符合：{'、'.join(failed)}" if failed else ""))
    for name, moment in (doc.get("load_moments") or {}).items():
        text = moment_text(moment)
        if text:
            row("負載的力矩", f"{name}：{text}")
    for change in doc.get("face_changes", []):
        lines.append(f"  提醒：面 {change['face']} 和前一版比面積變動 {fmt(change['area_change_pct'])}%、"
                     f"中心移動 {fmt(change['center_move_mm'], 2)} mm，請確認仍然是同一個面")
    for row_ in (doc.get("baseline") or {}).get("cases", []):
        lines.extend(f"  提醒：{row_['case']} 和前一版比，{note}" for note in baseline_notes(row_))
    for name, case in doc["cases"].items():
        status = case["verdict"] if case["status"] == "ok" else case["status"]
        lines.append(f"  {name}  {case.get('label') or ''}  [{status}]")
        if case["status"] != "ok":
            row("原因", case.get("reason") or "", 4)
            continue
        adopted, solver = case["adopted"], case["solver"]
        row("採用的應力", f"{fmt_mpa(adopted['stress_MPa'])} MPa，在 {fmt_point(adopted['at_mm'])}"
            + ("（排除固定面邊緣 " + fmt(case["exclude_mm"]) + " mm 以內）" if adopted["source"] != "solver_peak" else "（求解器峰值）"), 4)
        row("求解器峰值", f"{fmt_mpa(solver['peak_MPa'])} MPa，在 {fmt_point(solver['peak_at_mm'])}，"
            f"離固定面邊緣 {fmt(solver['peak_distance_to_fixture_edge_mm'], 2)} mm"
            + ("，不採用" if adopted["source"] != "solver_peak" else ""), 4)
        row("各距離讀數", "｜".join(f"{fmt(e['mm'])} mm {fmt_mpa(e['stress_MPa'])}" for e in adopted["by_distance"]), 4)
        factor = case["factor"]
        m = doc["material"]
        row("餘裕", f"層內 {fmt(m['strength_in_layer_MPa']['value'])} MPa：{fmt_factor(factor['in_layer'])}；"
            f"層間 {fmt(m['strength_across_layers_MPa']['value'])} MPa：{fmt_factor(factor['across_layers'])}；"
            f"判讀用{JUDGED_TEXT[case['judged_by']]}", 4)
        row("到達強度的力", f"層內／層間 {reach_text(case)}", 4)
        row("最大位移", f"{fmt(case['max_displacement_mm'], 3)} mm", 4)
        for check in case["displacement_checks"]:
            row("位移上限", displacement_text(check) + ("，超過" if check["over"] else "，符合"), 4)
        mesh = case["mesh"]
        row("網格", f"{fmt(mesh['size_mm'], 2)} mm，{mesh['elements']} 個元素"
            + (f"（由 {fmt(mesh['refined_from_mm'], 2)} mm 自動加密）" if mesh.get("refined_from_mm") else ""), 4)
        row("findings", "、".join(f["code"] + (f"（{f['note']}）" if f.get("note") else "") for f in case["findings"]) or "無", 4)
        for name_, region in case["regions"].items():
            row("範圍", f"{region.get('label') or name_}：{region_text(region, doc['margin'])}", 4)
        for note in case["notes"]:
            lines.append(f"    註：{note}")
        for warning in case["warnings"]:
            lines.append(f"    提醒：{warning}")
    for problem in doc["problems"]:
        lines.append(f"問題：{problem}")
    lines.extend("提醒：" + warning for warning in doc["warnings"])
    code = doc["exit_code"]
    if code == FACES_NOT_MATCHED:
        lines.append("挑面條件要修正：依上面列的候選面改 strength.json 的 faces，再重跑（沒有求解）。")
    elif code == NO_MESH:
        lines.append(MESH_HINT + "。")
        lines.append("這個 STEP 產生不了分析網格：依「強度檢查」的規則另建分析用簡化模型（檔名帶 _analysis），"
                     "在 strength.json 的 analysis_model 寫明改動，以 --delivered 帶入交付件再算。")
    elif code == LOW_MARGIN:
        lines.append(f"有情境的餘裕（含讀數範圍上限的餘裕）低於門檻 {fmt(doc['margin'], 2)}，或位移超過上限：把結果與限制告訴使用者，由使用者決定。這不是零件不能用的證明。")
    elif doc["mode"] == "faces_only" and code == OK:
        lines.append("只列面與材料，沒有求解。確認挑到的面後拿掉 --faces-only 再跑。")
    lines.append(f"報告：{doc.get('report_file')}")
    if doc.get("summary_file"):
        lines.append(f"摘要：{doc['summary_file']}")
    lines.append(exit_line(code, FACES_ONLY_TEXT if code == OK and doc["mode"] == "faces_only" else None))
    return "\n".join(lines)


def main(argv=None, root=ROOT, runner=None, cwd=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model", help="model id (models/, then examples/), model folder, or model.json")
    parser.add_argument("step", help="the STEP to analyse: the delivered file or an analysis model (_analysis)")
    parser.add_argument("--output", required=True, help="folder for the files to keep")
    parser.add_argument("--large", help="folder for result.vtu and result.glb (default work/strength-recompute/<output path joined with '-'>)")
    parser.add_argument("--scenario", help="scenario file (default src/strength.json of the model)")
    parser.add_argument("--case", action="append", help="solve this case only; repeat for more")
    parser.add_argument("--faces-only", action="store_true", help="list and pick faces, check the material; no solve")
    parser.add_argument("--delivered", help="the delivered STEP, when the analysed file is an analysis model")
    parser.add_argument("--material", help="try another material from config/print-materials.json")
    parser.add_argument("--exclude-mm", type=float, help="distance from the held faces' edges to leave out (default 1.5 x mesh size)")
    parser.add_argument("--baseline", help="the previous release's strength-report.json")
    parser.add_argument("--summarize-only", action="store_true", help="no solve: summarise the results already in --large")
    parser.add_argument("--allow-download", action="store_true", help="the user agreed that cad downloads the solver")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds per case (default 1800)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    if args.faces_only and args.summarize_only:
        parser.error("--faces-only 與 --summarize-only 不能同時用")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        code, doc, message = run(args, root=root, runner=runner, cwd=cwd)
    except (CheckError, printers.SettingsError) as error:
        print(f"strength_check: {error}", file=sys.stderr)
        print(exit_line(INPUT_ERROR), file=sys.stderr)
        if args.json:
            print(json.dumps({"status": "failed", "exit_code": INPUT_ERROR, "error": str(error)}, ensure_ascii=False))
        return INPUT_ERROR
    except OSError as error:
        print(f"strength_check: 無法讀寫檔案：{error}", file=sys.stderr)
        print(exit_line(INPUT_ERROR), file=sys.stderr)
        return INPUT_ERROR
    if doc is None:
        if args.json:
            print(json.dumps({"status": STATUS[code], "exit_code": code, "message": message}, ensure_ascii=False))
        else:
            print(message)
            print(exit_line(code))
        return code
    if args.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
    else:
        print(format_text(doc))
    return code


if __name__ == "__main__":
    sys.exit(main())
