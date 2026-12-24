"""Record which delivered releases are withdrawn, and file checks made after delivery.

    python tools/releases.py status desk-cable-clip
    python tools/releases.py check desk-cable-clip r002
    python tools/releases.py withdraw desk-cable-clip r001 --reason "裝不上相機" --superseded-by r002
    python tools/releases.py restore desk-cable-clip r001
    python tools/releases.py addendum desk-cable-clip r002 strength "強度初步估算"
    python tools/releases.py conclude desk-cable-clip r002 2026-12-13-strength "初步估算餘裕 3.1 倍"

A withdrawn release is recorded under "release_status" in the model's model.json, which is what the
other tools read; the same is shown in the first row of that release's release.md. `addendum` makes
releases/rNNN/addenda/<date>-<topic>/ with an addendum.md from templates/addendum.md and adds a row
to the release.md section "交付後補充"; `conclude` fills in that row's conclusion, once. A delivered
release.md is changed in those two places only.

`check` only reads. It looks at one release folder for what a delivery is to hold: delivered files,
release.md, source/, reports that were made on the very files delivered, no text left over from the
template, and no preview address with its token (the token itself is never printed). Exit codes:
0 nothing to correct, 4 something is, 1 the check could not be made.
"""

import argparse
from datetime import date
import json
from pathlib import Path
import re
import shutil
import sys
from tempfile import NamedTemporaryFile

if __package__:
    from . import file_record, printers
else:
    import file_record
    import printers

ROOT = Path(__file__).resolve().parents[1]
RELEASE = re.compile(r"r\d+")
TOPIC = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
KEYS = ("status", "reason", "date", "superseded_by")
WITHDRAWN = "withdrawn"
VALID_ROW = "| 狀態 | 有效 |"
MARK = "**作廢，請勿列印**"
STATUS_ROW = re.compile(r"\|\s*狀態\s*\|")
TABLE_RULE = re.compile(r"\|\s*:?-+")
ADDENDA_HEADING = "## 交付後補充"
ADDENDA_INTRO = "交付後才做的檢查或發現，一項一列，只追加。以上各節維持交付時的內容。"
ADDENDA_HEADER = ("| 日期 | 主題 | 結論 | 資料夾 |", "| --- | --- | --- | --- |")
PENDING = "待填"

NOTHING_TO_CORRECT, TO_CORRECT = 0, 4
EXIT_TEXT = {0: "沒有要補正的項目", 4: "有要補正的項目"}
DELIVERED_SUFFIXES = (".step", ".stp", ".stl", ".3mf", ".obj", ".glb", ".blend", ".brep", ".iges", ".igs", ".dxf", ".xbf")
REPORT_TOOLS = ("slice_report", "compare_orientations", "compare_shapes", "strength_check")
# The preview address cad prints: http://<host>:<port>/<document>?token=<secret>.
TOKEN_URL = re.compile(rb"https?://[^\s/\"'<>]+:\d+/[^\s\"'<>]*token=[A-Za-z0-9_~%+-]{8,}", re.I)
PACKED = (".3mf", ".zip", ".png", ".jpg", ".jpeg", ".webp")
# Text of templates/release.md that is always replaced when the record is filled in. Its explanations
# stay in a finished record, so a lone <id> or rNNN says nothing.
LEFT_OVER = (("# 交付紀錄 rNNN", re.compile(r"^#\s*交付紀錄\s+rNNN\s*$", re.M)),
             # Whole rows: commands in a finished record may say <id> too.
             ("| 模型 | `<id>` |", re.compile(r"^[ \t]*\|[ \t]*模型[ \t]*\|[ \t]*`<id>`[ \t]*\|[ \t]*$", re.M)),
             ("| `<id>_rNNN.step` | STEP | |",
              re.compile(r"^[ \t]*\|[ \t]*`<id>_rNNN\.step`[ \t]*\|[ \t]*STEP[ \t]*\|[ \t]*\|[ \t]*$", re.M)),
             ("| 版本 | rNNN |", re.compile(r"^\|\s*版本\s*\|\s*rNNN\s*\|", re.M)),
             ("YYYY-MM-DD", re.compile("YYYY-MM-DD")),
             ("<文件 ID>", re.compile("<文件 ID>")),
             ("<受驗檔>", re.compile("<受驗檔>")))

SettingsError = printers.SettingsError


# ---------------------------------------------------------------------------
# Reading the status (what the other tools import)


def valid_date(text):
    if not isinstance(text, str) or not DATE.fullmatch(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def one_line(text):
    # splitlines(), as the tables are read: it also breaks at characters such as U+2028.
    return isinstance(text, str) and bool(text.strip()) and len(text.splitlines()) == 1


def hide_tokens(text):
    """`text` with every preview address that carries its token left out."""
    hidden = "<帶 token 的預覽網址>".encode("utf-8")
    return TOKEN_URL.sub(hidden, text.encode("utf-8", "surrogatepass")).decode("utf-8", "surrogatepass")


def refuse_token(text, name):
    if text is not None and hide_tokens(text) != text:
        raise SettingsError(f"{name}裡有帶 token 的預覽網址：檔案只記文件 ID，請拿掉網址再執行")


def check_status(values, where):
    """Validate a model.json release_status value; {} when the model has none."""
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise SettingsError(f"{where}: release_status must be an object of release names, such as r001")
    for release, record in values.items():
        at = f"{where}: release_status.{release}"
        if not isinstance(release, str) or not RELEASE.fullmatch(release):
            raise SettingsError(f"{where}: release_status key {release!r} is not a release name such as r001")
        if not isinstance(record, dict):
            raise SettingsError(f"{at} must be an object with {', '.join(KEYS)}")
        for key in record:
            if key not in KEYS:
                raise SettingsError(f"{at} has unknown key {key!r} (allowed: {', '.join(KEYS)})")
        if record.get("status") != WITHDRAWN:
            raise SettingsError(f"{at}.status must be \"{WITHDRAWN}\", not {record.get('status')!r}")
        if not one_line(record.get("reason")):
            raise SettingsError(f"{at}.reason must be one line of text saying why the release cannot be used")
        if not valid_date(record.get("date")):
            raise SettingsError(f"{at}.date must be a date as YYYY-MM-DD, not {record.get('date')!r}")
        after = record.get("superseded_by")
        if after is not None and not (isinstance(after, str) and RELEASE.fullmatch(after)):
            raise SettingsError(f"{at}.superseded_by must be a release name such as r002 or null, not {after!r}")
        if after == release:
            raise SettingsError(f"{at}.superseded_by names the release itself")
    return dict(values)


def read_status(model_json, root=None):
    """{release: record} of the withdrawn releases recorded in this model.json."""
    model_json = Path(model_json)
    root = model_json.parent if root is None else root
    data = printers.read_json(model_json, root)
    return check_status(data.get("release_status"), printers.show_path(model_json, root))


def model_status(model_dir, root=None):
    """read_status() for a model folder; {} when it has no model.json."""
    model_json = Path(model_dir) / "model.json"
    return read_status(model_json, root) if model_json.is_file() else {}


def release_of(path, model_dir):
    """The release (`r001`) whose folder holds `path`, or None when it is outside releases/."""
    try:
        inside = Path(path).resolve().relative_to((Path(model_dir) / "releases").resolve())
    except ValueError:
        return None
    return inside.parts[0] if inside.parts and RELEASE.fullmatch(inside.parts[0]) else None


def describe(release, record):
    after = f"；取代版本 {record['superseded_by']}" if record.get("superseded_by") else ""
    return f"{release}（{record['date']} 作廢：{record['reason']}{after}）"


def missing_notes(model_dir, status):
    """A reminder for every recorded release that has no folder: a mistyped name withdraws nothing."""
    return [f"release_status 記了 {release}，但 releases/{release}/ 不存在。"
            for release in status if not (Path(model_dir) / "releases" / release).is_dir()]


def skipped_note(release, record, count, chosen):
    then = f"改用 {chosen} 的專案。" if chosen else "沒有其他版本存有專案。"
    return f"略過作廢版本 {describe(release, record)}的切片專案 {count} 個，{then}"


def project_note(release, record):
    return f"指定的切片專案屬於作廢版本 {describe(release, record)}，仍照指定使用。"


def input_note(path, model_dir, status):
    """The reminder for a file given by hand that lies in a withdrawn release's folder, else None."""
    release = release_of(path, model_dir) if status else None
    if release not in status:
        return None
    return f"輸入檔 {Path(path).name} 在作廢版本 {describe(release, status[release])}的資料夾內，仍照指定處理。"


def release_folders(model_dir):
    """[(number, folder)] of releases/rNNN, lowest first."""
    found = []
    for folder in (Path(model_dir) / "releases").glob("r*"):
        if RELEASE.fullmatch(folder.name) and folder.is_dir():
            found.append((int(folder.name[1:]), folder))
    return sorted(found)


# ---------------------------------------------------------------------------
# Editing release.md: the status row and the section at its end, nothing else


def newline_of(text):
    return "\r\n" if "\r\n" in text else "\n"


def cell(text):
    return text.replace("|", "\\|")


def status_text(record):
    reason = record["reason"].strip().rstrip("。.")
    after = f"取代版本：{record['superseded_by']}" if record.get("superseded_by") else "尚無取代版本"
    return f"{MARK}（{record['date']}）：{cell(reason)}。{after}"


def first_table(lines):
    """(index of the header rule, index after the last row) of the table before the first `## `."""
    for index, line in enumerate(lines):
        if line.startswith("## "):
            return None
        if line.startswith("|") and index + 1 < len(lines) and TABLE_RULE.match(lines[index + 1]):
            end = index + 2
            while end < len(lines) and lines[end].startswith("|"):
                end += 1
            return index + 1, end
    return None


def set_status(text, record):
    """release.md with its status row saying `record` (None: valid again). Only that row changes."""
    eol = newline_of(text)
    lines = text.splitlines(keepends=True)
    table = first_table(lines)
    if table:
        rule, end = table
        row = (f"| 狀態 | {status_text(record)} |" if record else VALID_ROW) + eol
        for index in range(rule + 1, end):
            if STATUS_ROW.match(lines[index]):
                lines[index] = row
                break
        else:
            lines.insert(rule + 1, row)
        return "".join(lines)
    # No table to hold the row: a quoted line under the title instead.
    quote = next((i for i, line in enumerate(lines) if line.startswith("> " + MARK)), None)
    if quote is not None:
        if record:
            lines[quote] = f"> {status_text(record)}{eol}"
        elif quote and not lines[quote - 1].strip():
            del lines[quote - 1:quote + 1]
        else:
            del lines[quote:quote + 2 if quote + 1 < len(lines) and not lines[quote + 1].strip() else quote + 1]
        return "".join(lines)
    if not record:
        return text
    title = next((i for i, line in enumerate(lines) if line.startswith("# ")), None)
    if title is None:
        return f"> {status_text(record)}{eol}{eol}" + text
    if not lines[title].endswith(("\n", "\r")):
        lines[title] += eol
    lines[title + 1:title + 1] = [eol, f"> {status_text(record)}{eol}"]
    return "".join(lines)


def cells(line):
    """The cells of a table row, without the spaces around them; `\\|` inside a cell is not a border."""
    return [part.strip() for part in re.split(r"(?<!\\)\|", line.strip())[1:-1]]


def addenda_section(lines):
    """(heading, end, table) of the section "交付後補充": the lines of its first table, or None for each
    part that is not there. A table with other columns is refused: a row would land in the wrong ones."""
    start = next((i for i, line in enumerate(lines) if line.rstrip() == ADDENDA_HEADING), None)
    if start is None:
        return None, None, None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    first = next((i for i in range(start + 1, end) if lines[i].startswith("|")), None)
    if first is None:
        return start, end, None
    last = first
    while last + 1 < end and lines[last + 1].startswith("|"):
        last += 1
    expected = cells(ADDENDA_HEADER[0])
    if cells(lines[first]) != expected or last == first or not TABLE_RULE.match(lines[first + 1]):
        raise SettingsError(f"release.md「交付後補充」的表頭要依序是「{'｜'.join(expected)}」，"
                            f"現在是「{'｜'.join(cells(lines[first]))}」。請先改正表格，再執行一次")
    return start, end, (first, last)


def addenda_rows(text):
    """[{date, topic, conclusion, folder}] of the section's table; folder is the name under addenda/."""
    lines = text.splitlines()
    _, _, table = addenda_section(lines)
    rows = []
    for line in lines[table[0] + 2:table[1] + 1] if table else ():
        values = cells(line)
        if len(values) != 4:
            raise SettingsError(f"release.md「交付後補充」有一列不是四欄：{line.strip()}")
        link = re.search(r"addenda/([^/\s)\]]+)", values[3])
        rows.append({"date": values[0], "topic": values[1].replace("\\|", "|"),
                     "conclusion": values[2].replace("\\|", "|"), "folder": link.group(1) if link else None})
    return rows


def set_conclusion(text, name, conclusion):
    """release.md with the conclusion of the addendum `name` filled in; only a row still 待填 is changed."""
    lines = text.splitlines(keepends=True)
    rows = addenda_rows(text)
    found = [i for i, row in enumerate(rows) if row["folder"] == name]
    if len(found) != 1:
        known = "、".join(row["folder"] for row in rows if row["folder"]) or "沒有任何一列"
        raise SettingsError(f"release.md「交付後補充」有 {len(found)} 列對應 {name}，需要剛好一列（現有：{known}）")
    if rows[found[0]]["conclusion"] != PENDING:
        raise SettingsError(f"{name} 已有結論「{rows[found[0]]['conclusion']}」，沒有更動。"
                            "結論要更正時另做一次補充（releases.py addendum）")
    at = addenda_section(lines)[2][0] + 2 + found[0]
    borders = [match.start() for match in re.finditer(r"(?<!\\)\|", lines[at])]
    lines[at] = f"{lines[at][:borders[2] + 1]} {cell(conclusion)} {lines[at][borders[3]:]}"
    return "".join(lines)


def add_addendum_row(text, row):
    """release.md with `row` added to the section "交付後補充"; the section is added when missing."""
    eol = newline_of(text)
    lines = text.splitlines(keepends=True)
    start, end, table = addenda_section(lines)
    if start is None:
        tail = "" if not text or text.endswith(("\n", "\r")) else eol
        block = [ADDENDA_HEADING, "", ADDENDA_INTRO, "", *ADDENDA_HEADER, row]
        return text + tail + (eol if text.strip() else "") + eol.join(block) + eol
    if table:
        last = table[1]
        if not lines[last].endswith(("\n", "\r")):
            lines[last] += eol
        lines.insert(last + 1, row + eol)
        return "".join(lines)
    # The heading is there without its table: put the table at the end of the section.
    at = end
    while at > start + 1 and not lines[at - 1].strip():
        at -= 1
    if not lines[at - 1].endswith(("\n", "\r")):
        lines[at - 1] += eol
    lines[at:at] = [eol, *(line + eol for line in (*ADDENDA_HEADER, row))]
    return "".join(lines)


def write_all(files):
    """Write every (path, text) through a temporary file; nothing is replaced unless all were written."""
    staged = []
    try:
        for path, text in files:
            with NamedTemporaryFile("wb", dir=path.parent, delete=False) as handle:
                staged.append((Path(handle.name), path))
                handle.write(text.encode("utf-8"))
        for tmp, path in staged:
            tmp.replace(path)
    finally:
        for tmp, _ in staged:
            tmp.unlink(missing_ok=True)


def read_text(path):
    # Bytes in, bytes out: newline="" keeps a file's own line endings.
    with open(path, encoding="utf-8", newline="") as handle:
        return handle.read()


def model_text(data, model_json):
    """model.json as the other tools write it, in the line endings the file already has."""
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    return text.replace("\n", newline_of(read_text(model_json)))


# ---------------------------------------------------------------------------
# Commands


def release_dir(model_dir, release):
    if not RELEASE.fullmatch(release):
        raise SettingsError(f"{release!r} 不是版本名稱，例如 r001")
    folder = model_dir / "releases" / release
    if not folder.is_dir():
        raise SettingsError(f"找不到版本資料夾 {printers.show_path(folder, model_dir)}")
    return folder


def overview(model_dir, status):
    rows = []
    for _, folder in release_folders(model_dir):
        record = status.get(folder.name)
        projects = sorted(f.name for f in (folder / "bambu").glob("*") if f.suffix.lower() == ".3mf" and f.is_file())
        addenda = sorted(f.name for f in (folder / "addenda").glob("*") if f.is_dir())
        try:
            recorded = addenda_rows(read_text(folder / "release.md"))
        except (SettingsError, OSError, UnicodeError):
            recorded = []  # the folder names above still say what there is
        rows.append({"release": folder.name, "status": WITHDRAWN if record else "valid", "record": record,
                     "projects": projects, "addenda": addenda, "addenda_rows": recorded})
    valid = [row["release"] for row in rows if row["status"] == "valid"]
    return {"model": model_dir.name, "releases": rows, "latest_valid": valid[-1] if valid else None,
            "warnings": missing_notes(model_dir, status)}


def format_overview(doc):
    lines = [f"Releases of {doc['model']}:"]
    if not doc["releases"]:
        lines.append("  （還沒有交付的版本）")
    for row in doc["releases"]:
        record = row["record"]
        if record:
            after = f"；取代版本 {record['superseded_by']}" if record.get("superseded_by") else "；尚無取代版本"
            text = f"作廢  {record['date']}：{record['reason']}{after}"
        else:
            text = "有效"
        extras = []
        if row["projects"]:
            extras.append(f"切片專案 {len(row['projects'])} 個")
        recorded = {item["folder"] for item in row["addenda_rows"]}
        unlisted = [name for name in row["addenda"] if name not in recorded]
        if unlisted:
            extras.append("交付後補充：" + "、".join(unlisted))
        lines.append(f"  {row['release']}  {text}" + ("  [" + "；".join(extras) + "]" if extras else ""))
        for item in row["addenda_rows"]:
            lines.append(f"        補充  {item['date']}  {item['topic']}：{item['conclusion'] or '（空白）'}")
    if doc["releases"]:
        latest = doc["latest_valid"]
        lines.append(f"最新有效版本：{latest}（只看有沒有作廢，不代表該印這一版）" if latest else "最新有效版本：無，全部已作廢")
    lines.extend("提醒：" + note for note in doc["warnings"])
    return "\n".join(lines)


def withdraw(model_json, release, reason=None, superseded_by=None, on=None, root=None):
    """Record `release` as withdrawn (or update its record); returns (record, notes)."""
    model_dir = model_json.parent
    folder = release_dir(model_dir, release)
    data = printers.read_json(model_json, root or model_dir)
    status = check_status(data.get("release_status"), printers.show_path(model_json, root or model_dir))
    old = status.get(release)
    if reason is None and old is None:
        raise SettingsError("第一次標示作廢需要 --reason，說明這一版為什麼不能用")
    if reason is not None and not one_line(reason):
        raise SettingsError("--reason 需要一行非空的文字")
    refuse_token(reason, "--reason ")
    if on is not None and not valid_date(on):
        raise SettingsError(f"--date 需要 YYYY-MM-DD 的日期，不是 {on!r}")
    notes = []
    if superseded_by is not None:
        if superseded_by == release:
            raise SettingsError("--superseded-by 不能是被作廢的版本自己")
        release_dir(model_dir, superseded_by)
        if superseded_by in status:
            notes.append(f"取代版本 {describe(superseded_by, status[superseded_by])}本身也已作廢。")
    record = {"status": WITHDRAWN,
              "reason": reason.strip() if reason is not None else old["reason"],
              # A second run updates the reason or the successor: the day it was withdrawn stays.
              "date": on or (old["date"] if old else date.today().isoformat())}
    after = superseded_by if superseded_by is not None else (old or {}).get("superseded_by")
    if after:
        record["superseded_by"] = after
    data["release_status"] = {**status, release: record}
    files = [(model_json, model_text(data, model_json))]
    notes_md = folder / "release.md"
    if notes_md.is_file():
        files.append((notes_md, set_status(read_text(notes_md), record)))
    else:
        notes.append(f"{printers.show_path(notes_md, model_dir)} 不存在，只記在 model.json。")
    write_all(files)
    return record, notes


def restore(model_json, release, root=None):
    """Take back a withdrawal made by mistake."""
    model_dir = model_json.parent
    data = printers.read_json(model_json, root or model_dir)
    status = check_status(data.get("release_status"), printers.show_path(model_json, root or model_dir))
    if not RELEASE.fullmatch(release):
        raise SettingsError(f"{release!r} 不是版本名稱，例如 r001")
    if release not in status:
        raise SettingsError(f"{release} 沒有作廢紀錄，不需要還原")
    del status[release]
    if status:
        data["release_status"] = status
    else:
        data.pop("release_status", None)
    files = [(model_json, model_text(data, model_json))]
    notes_md = model_dir / "releases" / release / "release.md"
    if notes_md.is_file():
        files.append((notes_md, set_status(read_text(notes_md), None)))
    write_all(files)


def addendum(model_json, release, topic, title, on=None, root=None, templates=None):
    """Make the addendum folder and add its row to release.md; returns (folder, notes)."""
    model_dir = model_json.parent
    folder = release_dir(model_dir, release)
    # A malformed release_status stops this too: the same model.json is about to be relied on.
    read_status(model_json, root or model_dir)
    if not TOPIC.fullmatch(topic):
        raise SettingsError(f"主題 {topic!r} 請用小寫英數與連字號，例如 strength 或 fit-check")
    if not one_line(title):
        raise SettingsError("標題需要一行非空的文字")
    refuse_token(title, "標題")
    on = on or date.today().isoformat()
    if not valid_date(on):
        raise SettingsError(f"--date 需要 YYYY-MM-DD 的日期，不是 {on!r}")
    name = f"{on}-{topic}"
    target = folder / "addenda" / name
    if target.exists():
        raise SettingsError(f"{printers.show_path(target, model_dir)} 已存在：沿用它，或換一個主題名稱")
    template = Path(templates or ROOT / "templates") / "addendum.md"
    try:
        text = template.read_text(encoding="utf-8")
    except OSError as error:
        raise SettingsError(f"讀不到範本 {template}：{error}") from None
    text = (text.replace("<標題>", title.strip()).replace("`<id>` rNNN", f"`{model_dir.name}` {release}")
            .replace("YYYY-MM-DD", on))
    row = f"| {on} | {cell(title.strip())} | {PENDING} | [addenda/{name}/](addenda/{name}/addendum.md) |"
    notes = []
    notes_md = folder / "release.md"
    files = []
    if notes_md.is_file():
        files.append((notes_md, add_addendum_row(read_text(notes_md), row)))
    else:
        notes.append(f"{printers.show_path(notes_md, model_dir)} 不存在，沒有登記這一項補充。")
    made_parent = not target.parent.exists()
    target.mkdir(parents=True)
    try:
        (target / "addendum.md").write_text(text, encoding="utf-8", newline="\n")
        write_all(files)
    except OSError:
        shutil.rmtree(target, ignore_errors=True)
        if made_parent:
            shutil.rmtree(target.parent, ignore_errors=True)
        raise
    return target, notes


def conclude(model_json, release, name, conclusion, root=None):
    """Fill in the conclusion of one addendum in release.md."""
    model_dir = model_json.parent
    folder = release_dir(model_dir, release)
    read_status(model_json, root or model_dir)
    if not one_line(conclusion):
        raise SettingsError("結論需要一行非空的文字")
    refuse_token(conclusion, "結論")
    if conclusion.strip() == PENDING:
        raise SettingsError(f"結論不能是「{PENDING}」")
    notes_md = folder / "release.md"
    if not notes_md.is_file():
        raise SettingsError(f"{printers.show_path(notes_md, model_dir)} 不存在，沒有可以填的列")
    write_all([(notes_md, set_conclusion(read_text(notes_md), name, conclusion.strip()))])


# ---------------------------------------------------------------------------
# check: read one release folder, change nothing


def report_inputs(doc):
    """The files of this release a report was made on, as [{name, sha256}]; None: not such a report.

    An orientation comparison is not one: it is made before the part is turned the chosen way and
    exported again, and is kept as the record of that choice. A shape comparison's `before` is the previous release, and a strength report on a simplified model
    names the delivered part separately.
    """
    if not isinstance(doc, dict):
        return None
    tool = doc.get("tool")
    if tool == "slice_report":
        records = [part.get("input_file") if isinstance(part, dict) else None for part in doc.get("parts") or []]
    elif tool == "strength_check":
        side = doc.get("delivered") or doc.get("analysed")
        side = side if isinstance(side, dict) else {}
        records = [{"name": Path(str(side.get("file") or "").replace("\\", "/")).name, "sha256": side.get("sha256")}]
    elif tool == "compare_shapes" or ("before" in doc and "after" in doc):
        records = [doc["after"].get("input_file") if isinstance(doc.get("after"), dict) else None]
    elif tool == "compare_orientations":
        return None
    elif "input_file" in doc or ("solid_count" in doc and "file" in doc):
        records = [doc.get("input_file")]
    else:
        return None
    return [record if isinstance(record, dict) else {} for record in records] or [{}]


def check_reports(folder, delivered):
    """(problems, notes, matched) of the reports kept with a release against the files it delivers."""
    problems, notes, matched, seen = [], [], [], 0
    hashes = {path.name: file_record.sha256(path) for path in delivered}
    for path in sorted(folder.rglob("*.json")):
        where = path.relative_to(folder).as_posix()
        if where.startswith("source/"):
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            notes.append(f"{where} 讀不出 JSON，無法核對（{type(error).__name__}）")
            continue
        for record in report_inputs(doc) or ():
            seen += 1
            name, digest = record.get("name"), record.get("sha256")
            if not isinstance(digest, str) or not digest:
                notes.append(f"{where} 沒有記下受驗檔的 sha256，無法核對它量的是不是交付檔")
            elif hashes.get(name) == digest or (name not in hashes and digest in hashes.values()):
                same = name if name in hashes else next(n for n, value in hashes.items() if value == digest)
                matched.append(f"{where} ↔ {same}")
            elif name in hashes:
                problems.append(f"{where} 量的 {name} 和這一版交付的不是同一個檔（sha256 不同）。只重新匯出也會不同，"
                                "不代表形狀變了：請對交付檔重跑這項檢查，或用 compare_shapes.py 確認兩個檔的形狀")
            else:
                notes.append(f"{where} 量的 {name or '（沒有檔名）'} 不在這一版的第一層，無法核對")
    if not seen:
        notes.append("這一版沒有附量測、切片等報告，沒有雜湊可以核對")
    return problems, notes, matched


def token_urls(folder):
    """[(file, count)] of the files holding a preview address with its token. The address is not returned."""
    found = []
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        if path.suffix.lower() in PACKED:
            continue
        data = path.read_bytes()
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            data = data.decode("utf-16", errors="replace").encode("utf-8")
        count = len(TOKEN_URL.findall(data))
        if count:
            found.append((path.relative_to(folder).as_posix(), count))
    return found


def check(model_dir, release, status):
    folder = release_dir(model_dir, release)
    problems, notes = [], []
    delivered = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in DELIVERED_SUFFIXES)
    if not delivered:
        problems.append("第一層沒有交付檔（STEP、STL、3MF 等）")
    src = folder / "source" / "src"
    if not (src.is_dir() and any(p.is_file() for p in src.rglob("*"))):
        problems.append("缺 source/src（可重建的程式）")
    if not (folder / "source" / "model.json").is_file():
        problems.append("缺 source/model.json")
    notes_md = folder / "release.md"
    if notes_md.is_file():
        text = notes_md.read_text(encoding="utf-8-sig", errors="replace")
        for shown, pattern in LEFT_OVER:
            count = len(pattern.findall(text))
            if count:
                problems.append(f"release.md 還有範本的「{shown}」沒有填（{count} 處）")
        pending = sum(cells(line).count(PENDING) for line in text.splitlines() if line.startswith("|"))
        if pending:
            notes.append(f"release.md 有 {pending} 格仍是「{PENDING}」")
    else:
        problems.append("缺 release.md")
    for name, count in token_urls(folder):
        problems.append(f"{name} 有 {count} 個帶 token 的預覽網址：網址只放在回覆裡，檔案只記文件 ID，請刪掉")
    for name in ("source/brief.md", "print-settings.json", "slice-report.json"):
        if not (folder / name).is_file():
            notes.append(f"沒有 {name}")
    wrong, unchecked, matched = check_reports(folder, delivered)
    if release in status:
        notes.append(f"這一版已作廢：{describe(release, status[release])}")
    return {"release": release, "delivered": [p.name for p in delivered], "matched": matched,
            "problems": problems + wrong, "notes": notes + unchecked,
            "exit_code": TO_CORRECT if problems or wrong else NOTHING_TO_CORRECT}


def format_check(doc, model):
    lines = [f"{model} {doc['release']} 的檢查（只讀取，沒有更動任何檔案）",
             "  交付檔：" + ("、".join(doc["delivered"]) or "無")]
    lines.extend(f"  同一個檔：{text}" for text in doc["matched"])
    lines.extend(f"  要補正：{text}" for text in doc["problems"])
    lines.extend(f"  提示：{text}" for text in doc["notes"])
    lines.append(f"結束碼 {doc['exit_code']}：{EXIT_TEXT[doc['exit_code']]}")
    return "\n".join(lines)


def main(argv=None, root=ROOT):
    # Imported here: print_settings imports this module at its top.
    if __package__:
        from . import print_settings
    else:
        import print_settings
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, text):
        sub = commands.add_parser(name, help=text, description=text)
        sub.add_argument("model", help="model id (models/, then examples/), model folder, or model.json")
        return sub

    sub = command("status", "list the model's releases: valid or withdrawn, saved projects, addenda")
    sub.add_argument("--json", action="store_true", help="print one JSON object")
    sub = command("withdraw", "record a release as withdrawn; run again to update the reason or the successor")
    sub.add_argument("release", help="the release, e.g. r001")
    sub.add_argument("--reason", help="one line: why this release cannot be used (needed the first time)")
    sub.add_argument("--superseded-by", metavar="rNNN", help="the release that replaces it")
    sub.add_argument("--date", help="the day it was withdrawn, YYYY-MM-DD (default today)")
    sub = command("restore", "take back a withdrawal made by mistake")
    sub.add_argument("release", help="the release, e.g. r001")
    sub = command("addendum", "file a check made after delivery under the release's addenda/")
    sub.add_argument("release", help="the release, e.g. r002")
    sub.add_argument("topic", help="folder topic in lowercase letters, digits and hyphens, e.g. strength")
    sub.add_argument("title", help="one line shown in release.md, e.g. 強度初步估算")
    sub.add_argument("--date", help="YYYY-MM-DD (default today)")
    sub = command("conclude", "fill in the conclusion of an addendum whose row still says " + PENDING)
    sub.add_argument("release", help="the release, e.g. r002")
    sub.add_argument("name", help="the addendum's folder name, e.g. 2026-12-13-strength")
    sub.add_argument("conclusion", help="one line shown in release.md")
    sub = command("check", "read one release folder and list what is missing or does not belong (exit 4)")
    sub.add_argument("release", help="the release, e.g. r002")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        model_json = print_settings.find_model(args.model, root)
        model_dir = model_json.parent
        if args.command == "status":
            doc = overview(model_dir, read_status(model_json, root))
            print(hide_tokens(json.dumps(doc, ensure_ascii=False, indent=2) if args.json else format_overview(doc)))
            return 0
        if args.command == "check":
            doc = check(model_dir, args.release, read_status(model_json, root))
            print(hide_tokens(format_check(doc, model_dir.name)))
            return doc["exit_code"]
        if args.command == "withdraw":
            record, notes = withdraw(model_json, args.release, args.reason, args.superseded_by, args.date, root)
            print(hide_tokens(f"已標示作廢：{describe(args.release, record)}"))
            print(f"  紀錄：{printers.show_path(model_json, root)} 的 release_status；"
                  f"releases/{args.release}/release.md 的「狀態」列")
        elif args.command == "restore":
            restore(model_json, args.release, root)
            notes = []
            print(f"已還原：{args.release} 恢復為有效")
        elif args.command == "conclude":
            conclude(model_json, args.release, args.name, args.conclusion, root)
            notes = []
            print(f"已填入結論：releases/{args.release}/release.md「交付後補充」的 {args.name}")
        else:
            target, notes = addendum(model_json, args.release, args.topic, args.title, args.date, root)
            print(f"已建立：{printers.show_path(target, root)}")
            print(f"  把檢查的輸入、腳本、結果摘要與圖放進去，填寫 addendum.md，再用 releases.py conclude "
                  f"{args.model} {args.release} {target.name} \"結論\" 填回 release.md（目前是「{PENDING}」）。")
        for note in notes:
            print(hide_tokens("提醒：" + note))
    except (SettingsError, OSError, UnicodeError) as error:
        print(hide_tokens(f"releases: error: {error}"), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
