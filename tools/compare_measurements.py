"""Compare two measurement reports: the part before a change and the part after it.

Shows what a change did to a downloaded or an earlier model, and what it left alone:
    python tools/compare_measurements.py work/baseline/measurements.json work/r001/measurements.json
    python tools/compare_measurements.py baseline.json current.json --json

Each file comes from `cad run tools/measure_step.py <step> --output-json <file>` or, for a mesh,
from `python tools/measure_mesh.py <stl> --output-json <file>`. Compares solid count, size and
volume, and between two STEP reports also cylindrical features, assembly bores, fillets, gaps,
walls and the counts of other faces; a mesh holds none of those, so with a mesh report on either
side only the totals are compared and the output says so. A feature that kept its place is paired
with its counterpart, so an enlarged hole or a widened slot reads as one changed feature, not as
one removed and one added. Differences are reported, never judged: which of them were intended is
for the model's brief to say, so the exit code is 0 whether or not anything differs. Standard
library only; needs no cad.
"""

import argparse
import json
import math
import sys
from pathlib import Path

VALUE_TOL = 0.001  # mm: measure_step rounds lengths to 0.001, so one count apart is rounding
REQUIRED = ("solid_count", "bounds", "volume_mm3")
FEATURES = ("cylinders", "fillets", "gaps", "walls")  # what a STEP report holds and a mesh report does not
GROUPS = ("cylinders", "assembly_bores", "gaps", "walls")
NOT_COMPARED = [
    "each solid's own size and volume in a file with several solids",
    "the two parts' positions: a part moved as a whole reads as every feature removed and added again",
    "what measure_step does not measure, listed under not_measured in its JSON (curved or sloped walls, threads, text)",
]
MESH_NOTE = "a mesh's size and volume carry its triangles' chord error, so a mesh and a STEP of one shape differ slightly"
WALL_SCOPE_NOTE = "curved and sloped walls not measured; for minimum wall see cad model dfm"
WALL_NOTE = "a wall listed as removed may only have been cut through: measure_step counts a wall while it is solid all the way across"


def differs(a, b, tolerance=VALUE_TOL):
    """More than one count of measure_step's last digit apart; the float error of a subtraction is not."""
    return round(abs(a - b), 6) > tolerance


def sub(a, b):
    return [a[i] - b[i] for i in range(3)]


def dot(a, b):
    return sum(a[i] * b[i] for i in range(3))


def norm(a):
    return math.sqrt(dot(a, a))


def offsets(a, b):
    """How far b's centre is from a's: (across their shared direction, along it)."""
    delta = sub(b["center"], a["center"])
    along = dot(delta, a["direction"])
    across = norm([delta[i] - along * a["direction"][i] for i in range(3)])
    return across, abs(along)


def same_direction(a, b):
    return not any(differs(a["direction"][i], b["direction"][i], 2 * VALUE_TOL) for i in range(3))


def same_place(a, b, tol):
    distance = norm(sub(b["center"], a["center"]))
    return distance if distance <= tol else None


def same_line(a, b, tol):
    """Centres on one line along the shared direction: a hole on its axis, a slot's faces moved in or out."""
    across, along = offsets(a, b)
    return along if across <= tol else None


def same_planes(size):
    def rule(a, b, tol):
        """The same two planes with a different region between them, as after a hole is cut through."""
        across, along = offsets(a, b)
        return across if along <= tol and not differs(a[size], b[size]) else None
    return rule


def pair_up(baseline, current, same_class, rules, tol):
    """Pair features rule by rule, nearest first. Returns (pairs, removed, added)."""
    left, right, pairs = list(baseline), list(current), []
    for rule in rules:
        candidates = []
        for i, a in enumerate(left):
            for j, b in enumerate(right):
                if same_class(a, b):
                    cost = rule(a, b, tol)
                    if cost is not None:
                        candidates.append((cost, i, j))
        used_left, used_right = set(), set()
        for _, i, j in sorted(candidates):
            if i not in used_left and j not in used_right:
                used_left.add(i)
                used_right.add(j)
                pairs.append((left[i], right[j]))
        left = [a for i, a in enumerate(left) if i not in used_left]
        right = [b for j, b in enumerate(right) if j not in used_right]
    return pairs, left, right


def compare_features(baseline, current, same_class, rules, fields, tol):
    pairs, removed, added = pair_up(baseline, current, same_class, rules, tol)
    changed, unchanged = [], 0
    for a, b in pairs:
        differences = {f: [a[f], b[f]] for f in fields if differs(a[f], b[f])}
        moved = norm(sub(b["center"], a["center"]))
        if moved > tol:
            differences["center"] = [a["center"], b["center"]]
        if differences:
            changed.append({"baseline": a, "current": b, "differences": differences})
        else:
            unchanged += 1
    return {"unchanged": unchanged, "changed": changed, "removed": removed, "added": added}


def compare_counts(baseline, current, key, label):
    """Things only counted (fillets by radius, other face types): the keys whose count differs."""
    before = {key(item): item for item in baseline}
    after = {key(item): item for item in current}
    rows = []
    for k in sorted(set(before) | set(after), key=str):
        a = before.get(k, {}).get("count", 0)
        b = after.get(k, {}).get("count", 0)
        if a != b:
            rows.append({**label(before.get(k) or after[k]), "baseline": a, "current": b})
    return rows


def scalar(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        changed = differs(a, b)
    else:
        changed = a != b
    return {"baseline": a, "current": b, "changed": changed}


def kind_of(report):
    return "mesh" if report.get("source") == "mesh" else "step"


def compare_totals(baseline, current, tol):
    kinds = {"baseline": kind_of(baseline), "current": kind_of(current)}
    result = {
        "baseline_file": baseline.get("file"),
        "current_file": current.get("file"),
        "sources": kinds,
        "tolerance_mm": tol,
        "summary": {
            "solid_count": scalar(baseline["solid_count"], current["solid_count"]),
            "valid": scalar(baseline.get("valid"), current.get("valid")),
            "size": scalar(baseline["bounds"]["size"], current["bounds"]["size"]),
            "volume_mm3": scalar(baseline["volume_mm3"], current["volume_mm3"]),
        },
        "not_compared": NOT_COMPARED[:1],
    }
    size = result["summary"]["size"]
    size["changed"] = any(differs(a, b) for a, b in zip(size["baseline"], size["current"]))
    if kinds["baseline"] != kinds["current"]:
        result["not_compared"] = result["not_compared"] + [MESH_NOTE]
    return result


def compare(baseline, current, tol=0.01):
    def cylinder_class(a, b):
        return a["kind"] == b["kind"] and a["concave"] == b["concave"] and same_direction(a, b)

    result = compare_totals(baseline, current, tol)
    lacking = [side for side, report in (("baseline", baseline), ("current", current))
               if any(key not in report for key in FEATURES)]
    result["features_compared"] = not lacking
    if lacking:
        result["not_compared"] = result["not_compared"] + [
            "holes, slots, walls and fillets: the {} report{} of a mesh, which holds none of them".format(
                " and ".join(lacking), " is" if len(lacking) == 1 else "s are")]
        result["identical"] = not any(item["changed"] for item in result["summary"].values())
        return result

    walls_a, walls_b = baseline["walls"], current["walls"]
    result["summary"]["min_wall_thickness"] = scalar(walls_a.get("min_thickness"), walls_b.get("min_thickness"))
    result.update({
        "cylinders": compare_features(baseline["cylinders"], current["cylinders"], cylinder_class,
                                      (same_place, same_line), ("diameter", "length", "sweep_deg"), tol),
        "assembly_bores": compare_features(baseline.get("assembly_bores", []), current.get("assembly_bores", []),
                                           same_direction, (same_place, same_line), ("diameter", "length"), tol),
        "gaps": compare_features(baseline["gaps"], current["gaps"], same_direction,
                                 (same_place, same_planes("width"), same_line), ("width", "area"), tol),
        "walls": compare_features(walls_a["items"], walls_b["items"], same_direction,
                                  (same_place, same_planes("thickness"), same_line), ("thickness", "area"), tol),
        "fillets": compare_counts(
            baseline["fillets"], current["fillets"], lambda f: (f["radius"], f["concave"], f["sweep_deg"]),
            lambda f: {"radius": f["radius"], "concave": f["concave"], "sweep_deg": f["sweep_deg"]}),
        "other_faces": compare_counts(
            [{"type": t, "count": n} for t, n in baseline.get("other_faces", {}).items()],
            [{"type": t, "count": n} for t, n in current.get("other_faces", {}).items()],
            lambda f: f["type"], lambda f: {"type": f["type"]}),
        "not_compared": result["not_compared"] + NOT_COMPARED[1:],
    })
    groups = [result[name] for name in GROUPS]
    result["identical"] = not (
        any(item["changed"] for item in result["summary"].values())
        or any(group["changed"] or group["removed"] or group["added"] for group in groups)
        or result["fillets"] or result["other_faces"])
    return result


# ---------------------------------------------------------------- report

def point(values):
    return "(" + ", ".join(f"{v:.3f}" for v in values) + ")"


def number(value):
    return f"{value:.3f}" if isinstance(value, float) else str(value)


def owner(item, several):
    return f"solid {item['solid_index']}: " if several and "solid_index" in item else ""


def cylinder_text(item, several=False):
    shape = (" concave" if item["concave"] else " convex") if item["kind"] == "arc" else ""
    return (f"{owner(item, several)}{item['kind']}{shape} ⌀{item['diameter']:.3f} along {item['axis']}, "
            f"length {item['length']:.3f}, {item['sweep_deg']:g} deg at {point(item['center'])}")


def bore_text(item, several=False):
    owners = ", ".join(map(str, item["solid_indices"]))
    return (f"solids {owners}: ⌀{item['diameter']:.3f} along {item['axis']}, length {item['length']:.3f} "
            f"at {point(item['center'])}")


def plane_text(size):
    def text(item, several=False):
        return f"{item[size]:.3f} across {item['axis']}, area {item['area']:.3f} at {point(item['center'])}"
    return text


def difference_text(differences):
    parts = []
    for field, (a, b) in differences.items():
        if field == "center":
            parts.append(f"center {point(a)} -> {point(b)}")
        else:
            parts.append(f"{field} {number(a)} -> {number(b)} ({b - a:+.3f})")
    return "; ".join(parts)


def feature_lines(title, group, text, several):
    counts = ", ".join(f"{len(group[k]) if k != 'unchanged' else group[k]} {k}"
                       for k in ("unchanged", "changed", "removed", "added"))
    lines = [f"{title}: {counts}"]
    for entry in group["changed"]:
        lines.append(f"  changed  {text(entry['baseline'], several)}")
        lines.append(f"           {difference_text(entry['differences'])}")
    for key in ("removed", "added"):
        for item in group[key]:
            lines.append(f"  {key:<8} {text(item, several)}")
    return lines


def human(result):
    summary = result["summary"]
    several = max(summary["solid_count"]["baseline"], summary["solid_count"]["current"]) > 1
    tag = lambda side: " (mesh)" if result["sources"][side] == "mesh" else ""
    lines = [f"baseline: {result['baseline_file']}{tag('baseline')}",
             f"current:  {result['current_file']}{tag('current')}"]
    if result["identical"]:
        lines.append("No differences found.")

    def row(label, item, show):
        if item["changed"]:
            lines.append(f"{label}: {show(item['baseline'])} -> {show(item['current'])}")
        else:
            lines.append(f"{label}: {show(item['current'])} (unchanged)")

    size = lambda v: " x ".join(f"{x:.3f}" for x in v) + " mm"
    row("Solids", summary["solid_count"], str)
    if summary["valid"]["changed"] or summary["valid"]["current"] is not True:
        row("Valid", summary["valid"], str)
    row("Size", summary["size"], size)
    volume = summary["volume_mm3"]
    row("Volume", volume, lambda v: "not measured" if v is None else f"{v:.3f} mm3")
    if volume["changed"] and None not in (volume["baseline"], volume["current"]):
        lines[-1] += f" ({volume['current'] - volume['baseline']:+.3f})"
    if not result["features_compared"]:
        lines.append("Not compared:")
        lines += [f"  {text}" for text in result["not_compared"]]
        return "\n".join(lines)
    row(f"Thinnest material between flat parallel faces ({WALL_SCOPE_NOTE})", summary["min_wall_thickness"],
        lambda v: "none found" if v is None else f"{v:.3f}")
    lines += feature_lines("Cylindrical features", result["cylinders"], cylinder_text, several)
    if several:
        lines += feature_lines("Assembly through bores", result["assembly_bores"], bore_text, several)
    lines += feature_lines("Gaps", result["gaps"], plane_text("width"), several)
    lines += feature_lines("Walls", result["walls"], plane_text("thickness"), several)
    if result["walls"]["removed"]:
        lines.append(f"  note: {WALL_NOTE}")
    if result["fillets"]:
        lines.append("Fillets/rounds: " + ", ".join(
            "R{:.3f} {} {:g} deg {} -> {}".format(f["radius"], "concave" if f["concave"] else "convex",
                                                 f["sweep_deg"], f["baseline"], f["current"])
            for f in result["fillets"]))
    else:
        lines.append("Fillets/rounds: unchanged")
    if result["other_faces"]:
        lines.append("Other faces, counted only: " + ", ".join(
            f"{f['type'].lower()} {f['baseline']} -> {f['current']}" for f in result["other_faces"]))
    else:
        lines.append("Other faces, counted only: unchanged")
    lines.append("Not compared:")
    lines += [f"  {text}" for text in result["not_compared"]]
    return "\n".join(lines)


def load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as error:
        sys.exit(f"compare_measurements: cannot read {path}: {error.strerror or error}")
    except ValueError as error:
        sys.exit(f"compare_measurements: {path} is not JSON: {error}")
    missing = [key for key in REQUIRED if not isinstance(data, dict) or key not in data]
    if missing:
        sys.exit(f"compare_measurements: {path} is not a measurement report (missing: {', '.join(missing)}). "
                 "Make one with `cad run tools/measure_step.py <step> --output-json <file>`, "
                 "or for a mesh `python tools/measure_mesh.py <stl> --output-json <file>`.")
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("baseline", help="measure_step.py or measure_mesh.py report of the part before the change")
    parser.add_argument("current", help="the same kind of report of the part after the change")
    parser.add_argument("--tolerance", type=float, default=0.01, metavar="MM",
                        help="how far a feature's centre may sit from its counterpart's and still be "
                             "in the same place (default 0.01)")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    args = parser.parse_args(argv)
    if args.tolerance <= 0:
        parser.error("--tolerance must be greater than 0")
    result = compare(load(args.baseline), load(args.current), args.tolerance)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False) if args.json else human(result), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
