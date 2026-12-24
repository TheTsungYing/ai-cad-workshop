"""Turn the JSON of cad's printability check into the summary release.md asks for.

    cad step dfm work/r002/clip_r002.step --process printing --technology fdm ... --json > work/r002/dfm.json
    python tools/dfm_summary.py work/r002/dfm.json
    python tools/dfm_summary.py work/r002/dfm_body.json work/r002/dfm_lid.json

Reads only what cad says about the part: the top-level `status`, `reason` and `findings`. The long list
under measurements.rules.outcomes holds every rule that was looked at, passed ones included, and is not
a list of problems. Prints Markdown, one section per file. The files themselves are never changed.

cad takes the lowest point of its own mesh as the plate. A curved or threaded face whose mesh dips a
few hundredths of a millimetre below the flat bottom makes it say `no_bed_contact` for a part that
stands flat. When that finding comes with horizontal planes facing down within 0.1 mm of the plate it
is marked 疑似誤判, with the area of those planes and how to confirm it; the finding stays in the list.

Exit codes: 0 summarised, whatever the check found; 1 a file is missing, is not JSON or lacks a field
(nothing is printed for the other files either).
"""

import argparse
import json
from pathlib import Path
import sys

STATUS_TEXT = {"ok": "通過（OK）", "failed": "不通過（FAILED）", "not_checked": "未完整檢查（NOT CHECKED）"}
SEVERITY_TEXT = {"error": "錯誤", "warning": "警告", "info": "資訊"}
# The findings by which cad says something was not judged (cad 0.11.30, manufacturing.py). The status
# and reason come first; these name what was left out, also when a later cad reports more of them.
NOT_CHECKED_CODES = ("measurement_failed", "rays_unintersected", "rule_partly_judged", "rules_none_evaluated")
NO_BED_CONTACT = "no_bed_contact"
NEAR_PLATE_MM = 0.1
PLACES_LISTED = 3
THE_REST = "measurements.rules"  # location of the finding that stands for "N more of the same", one item each


class SummaryError(Exception):
    """A file that is not the JSON of a cad check; the message names the file and the field."""


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def number(value, digits=3):
    text = f"{value:.{digits}f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def cell(text):
    return " ".join(str(text if text is not None else "").split()).replace("|", "\\|")


def read(path):
    """The check's JSON object, with the fields this tool relies on validated."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as error:
        raise SummaryError(f"{path}：無法讀取（{error}）") from None
    # Windows PowerShell 5.1 writes `>` as UTF-16.
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    try:
        doc = json.loads(data.decode(encoding))
    except (UnicodeError, ValueError) as error:
        raise SummaryError(f"{path}：不是 JSON（{error}）。執行 dfm 時要加 --json") from None
    if not isinstance(doc, dict):
        raise SummaryError(f"{path}：不是 cad dfm 的結果（最外層不是物件）")
    if "findings" not in doc and isinstance(doc.get("error"), str):
        reason = f"（{doc['reason']}）" if isinstance(doc.get("reason"), str) else ""
        raise SummaryError(f"{path}：cad 沒有完成檢查：{doc['error']}{reason}")
    for key in ("status", "findings"):
        if key not in doc:
            raise SummaryError(f"{path}：缺欄位 {key}，不是 cad dfm --json 的結果")
    if not isinstance(doc["status"], str) or doc["status"] not in STATUS_TEXT:
        raise SummaryError(f"{path}：不認得的 status {doc['status']!r}（認得：{', '.join(STATUS_TEXT)}）")
    if not isinstance(doc["findings"], list):
        raise SummaryError(f"{path}：findings 不是清單")
    for index, finding in enumerate(doc["findings"]):
        for key in ("severity", "code", "message"):
            if not isinstance(finding, dict) or not isinstance(finding.get(key), str):
                raise SummaryError(f"{path}：findings[{index}] 缺欄位 {key}")
    return doc


# A turned face's normal can be off by its last digit, which cad reports as some 0.000001 degrees.
FLAT_WITHIN_DEG = 0.001


def planes_at_plate(doc):
    """Horizontal planes facing down within NEAR_PLATE_MM of cad's plate; None when not recorded."""
    measured = doc.get("measurements")
    overhangs = measured.get("overhangs") if isinstance(measured, dict) else None
    items = overhangs.get("items") if isinstance(overhangs, dict) else None
    if not isinstance(items, list):
        return None
    return [item for item in items if isinstance(item, dict) and item.get("surface") == "plane"
            and is_number(item.get("angle_deg")) and abs(item["angle_deg"]) <= FLAT_WITHIN_DEG
            and is_number(item.get("height_mm")) and item["height_mm"] <= NEAR_PLATE_MM]


def bed_contact(doc):
    """What to say about a no_bed_contact finding; None when there is none."""
    if not any(finding["code"] == NO_BED_CONTACT for finding in doc["findings"]):
        return None
    planes = planes_at_plate(doc)
    result = {"suspected_false": bool(planes), "planes": 0, "area_mm2": None, "max_height_mm": None, "locations": [],
              "recorded": planes is not None}
    if planes:
        areas = [item["area_mm2"] for item in planes if is_number(item.get("area_mm2"))]
        result.update(planes=len(planes), area_mm2=round(sum(areas), 3) if areas else None,
                      max_height_mm=max(item["height_mm"] for item in planes),
                      locations=[item["location"] for item in planes if isinstance(item.get("location"), str)])
    return result


def amount(items):
    """How many features a group of findings is about: cad counts the ones past its first few in one finding."""
    return sum(len(f["items"]) if f.get("location") == THE_REST and isinstance(f.get("items"), list) and f["items"]
               else 1 for f in items)


def grouped(findings):
    """[(severity, code, [findings])], errors first, in the order cad gives them."""
    groups = {}
    for finding in findings:
        groups.setdefault((finding["severity"], finding["code"]), []).append(finding)
    order = {name: i for i, name in enumerate(SEVERITY_TEXT)}
    return sorted(((severity, code, items) for (severity, code), items in groups.items()),
                  key=lambda group: order.get(group[0], len(order)))


def worst(items):
    """The finding furthest past its limit, else the first: its message stands for the group."""
    measured = [f for f in items if is_number(f.get("value")) and is_number(f.get("limit"))]
    return max(measured, key=lambda f: abs(f["value"] - f["limit"])) if measured else items[0]


def places(items):
    names = list(dict.fromkeys(f["location"] for f in items if isinstance(f.get("location"), str)
                               and f["location"] not in ("", THE_REST)))
    total = max(len(names), amount(items))
    return "、".join(names[:PLACES_LISTED]) + (f" 等 {total} 處" if total > PLACES_LISTED else "")


def bed_contact_lines(contact):
    if contact["suspected_false"]:
        area = "面積未記錄" if contact["area_mm2"] is None else f"合計 {number(contact['area_mm2'], 2)} mm²"
        names = contact["locations"]
        where = f"（{'、'.join(names[:PLACES_LISTED])}{' 等' if len(names) > PLACES_LISTED else ''}）" if names else ""
        return [
            f"- `{NO_BED_CONTACT}`：**疑似誤判**。",
            f"  - 依據：有 {contact['planes']} 個朝下的水平面離平台不超過 {number(contact['max_height_mm'])} mm，"
            f"{area}{where}。cad 以網格最低點當平台，曲面的網格略低於底面時，平的底面會被當成懸空；"
            f"這些面也會列為 0° 的懸空。",
            "  - 確認方法：在切片預覽看第一層是不是整片接觸，並以 `measure_step.py` 核對底面高度。確認前維持「疑似」。",
        ]
    reason = ("沒有找到貼近平台的水平面，不像誤判" if contact["recorded"]
              else "結果沒有 measurements.overhangs，無法判斷是不是誤判")
    return [f"- `{NO_BED_CONTACT}`：{reason}。檢查擺向，或加一個平的底面。"]


def summary(path, doc):
    counts = {name: amount([f for f in doc["findings"] if f["severity"] == name]) for name in SEVERITY_TEXT}
    left_out = [f for f in doc["findings"] if f["code"] in NOT_CHECKED_CODES]
    contact = bed_contact(doc)
    lines = [f"### {Path(path).name}", "",
             f"結果：{STATUS_TEXT[doc['status']]}；" + "、".join(
                 f"{text} {counts[name]} 項" for name, text in SEVERITY_TEXT.items()) + "。"]
    if doc.get("summary"):
        lines += ["", f"cad 的總結：{cell(doc['summary'])}"]
    lines += ["", "未檢查的項目："]
    if doc["status"] == "not_checked" or left_out:
        if doc.get("reason"):
            lines.append(f"- 原因代號 `{cell(doc['reason'])}`")
        lines += [f"- `{f['code']}`：{cell(f['message'])}" for f in left_out]
        if not doc.get("reason") and not left_out:
            lines.append("- cad 沒有說明是哪一項，看它的文字輸出。")
    else:
        lines[-1] += "無。"
    if contact:
        lines += ["", "平台接觸：", *bed_contact_lines(contact)]
    if doc["findings"]:
        lines += ["", "| 嚴重度 | 代號 | 數量 | 說明（差最多的一項） | 位置 |", "| --- | --- | --- | --- | --- |"]
        for severity, code, items in grouped(doc["findings"]):
            mark = "（疑似誤判）" if code == NO_BED_CONTACT and contact["suspected_false"] else ""
            lines.append(f"| {SEVERITY_TEXT.get(severity, cell(severity))} | `{cell(code)}`{mark} | {amount(items)} | "
                         f"{cell(worst(items)['message'])} | {cell(places(items))} |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="+", help="the saved output of `cad step dfm ... --json`, one per printed part")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        texts = [summary(path, read(path)) for path in args.files]
    except SummaryError as error:
        print(f"dfm_summary: {error}", file=sys.stderr)
        return 1
    print("\n".join(texts), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
