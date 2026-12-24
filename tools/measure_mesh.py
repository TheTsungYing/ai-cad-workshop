"""Read an STL mesh and report what it holds, as measure_step.py does for STEP files.

Models downloaded from the web are usually STL meshes; this records an original as a baseline so a
changed mesh can be compared against it. Python standard library only; run with plain python from any
folder; a relative path is taken from that folder:
    python tools/measure_mesh.py references/vendor/hook.stl
    python tools/measure_mesh.py hook.stl --units in --json
    python tools/measure_mesh.py hook.stl --output-json work/baseline/mesh.json

Reads binary and ASCII STL (a binary file is recognised by its size, even when its header begins
with "solid"). Vertices with exactly equal coordinates are merged; triangles that repeat a vertex are
counted as degenerate and left out. Reports shells (connected triangles, listed as "solids" for tools
that read measure_step.py reports), whether each is watertight (no edge used an odd number of times:
an edge used once is a hole's rim; "open_edges_bounds" is the box around those edges, where to look for
the hole) and consistently wound (each edge traversed as often one way as the
other), bounding boxes, and, only for a closed and consistently wound mesh or shell, its volume. An
edge used by more than two triangles is counted apart: bodies that touch along an edge share it once
their equal vertices are merged, which is common in downloaded files and is not a hole. The volume
is the absolute value of the summed signed tetrahedron volumes, so a mesh whose normals all point
inward (negative sum) still gets its volume; "normals" says which way they point. Bodies that
overlap are counted twice in it. All lengths in mm, rounded to 0.001.
"""

import argparse
import json
import struct
import sys
from pathlib import Path

if __package__:
    from . import file_record
else:
    import file_record

UNIT_FACTORS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4}
HINT_MIN_MM, HINT_MAX_MM = 2.0, 2000.0
NOT_MEASURED = [
    "hole and pin diameters, slot widths and gaps (a mesh has facets, not cylinders or planes)",
    "wall thickness (cad stl dfm samples it on a mesh)",
    "self-intersections and overlapping shells",
    "whether the declared units are the file's real units",
]


class MeshError(ValueError):
    pass


def r3(value):
    value = round(float(value), 3)
    return 0.0 if value == 0 else value


def vec3(v):
    return [r3(c) for c in v]


# ---------------------------------------------------------------- reading

def read_binary(data):
    count = struct.unpack_from("<I", data, 80)[0]
    triangles = []
    for record in struct.iter_unpack("<12fH", memoryview(data)[84:84 + 50 * count]):
        triangles.append((record[3:6], record[6:9], record[9:12]))
    return triangles


def read_ascii(data):
    points = []
    for number, line in enumerate(data.decode("latin-1").splitlines(), 1):
        words = line.split()
        if not words or words[0].lower() != "vertex":
            continue
        if len(words) != 4:
            raise MeshError(f"line {number}: a vertex needs three numbers")
        try:
            points.append(tuple(float(w) for w in words[1:]))
        except ValueError:
            raise MeshError(f"line {number}: cannot read the numbers in {line.strip()!r}") from None
    if len(points) % 3:
        raise MeshError(f"{len(points)} vertices is not a whole number of triangles")
    return [tuple(points[i:i + 3]) for i in range(0, len(points), 3)]


def read_stl(path):
    data = path.read_bytes()
    if not data:
        raise MeshError("the file is empty")
    if len(data) >= 84 and len(data) == 84 + 50 * struct.unpack_from("<I", data, 80)[0]:
        fmt, triangles = "stl-binary", read_binary(data)
    else:
        fmt, triangles = "stl-ascii", read_ascii(data)
        if not triangles and not data.lstrip()[:5].lower() == b"solid":
            count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else None
            reason = (f"{len(data)} bytes does not fit a binary STL of {count} triangles "
                      f"({84 + 50 * count} bytes); truncated?" if count is not None
                      else f"{len(data)} bytes is shorter than a binary STL header")
            raise MeshError(reason + " It has no ASCII vertex lines either")
    if not triangles:
        raise MeshError("no triangles in the file")
    return fmt, triangles


# ---------------------------------------------------------------- measuring

def find(parent, i):
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def bounds_of(points):
    lo = [min(p[k] for p in points) for k in range(3)]
    hi = [max(p[k] for p in points) for k in range(3)]
    return lo, hi


def bbox_dict(lo, hi):
    return {"min": vec3(lo), "max": vec3(hi), "size": vec3(h - l for l, h in zip(lo, hi))}


def measure(path, units="mm"):
    fmt, raw = read_stl(path)
    factor = UNIT_FACTORS[units]
    index, vertices, faces, degenerate = {}, [], [], 0
    for triangle in raw:
        ids = []
        for point in triangle:
            i = index.get(point)
            if i is None:
                i = index[point] = len(vertices)
                vertices.append((point[0] * factor, point[1] * factor, point[2] * factor))
            ids.append(i)
        if ids[0] == ids[1] or ids[1] == ids[2] or ids[0] == ids[2]:
            degenerate += 1
        else:
            faces.append(tuple(ids))
    if not faces:
        raise MeshError("every triangle is degenerate (repeats a vertex)")

    # Each edge: how often it runs from its lower vertex to its higher one, how often back, a triangle on it.
    edges = {}
    parent = list(range(len(faces)))
    for t, (a, b, c) in enumerate(faces):
        for start, end in ((a, b), (b, c), (c, a)):
            forward = start < end
            key = (start, end) if forward else (end, start)
            entry = edges.get(key)
            if entry is None:
                edges[key] = [1, 0, t] if forward else [0, 1, t]
            else:
                entry[0 if forward else 1] += 1
                ra, rb = find(parent, entry[2]), find(parent, t)
                if ra != rb:
                    parent[rb] = ra

    roots = [find(parent, t) for t in range(len(faces))]
    open_edges, shared_edges, misrouted, open_points = {}, {}, {}, []
    for (start, end), (forward, backward, t) in edges.items():
        root, uses = roots[t], forward + backward
        if uses % 2:
            open_edges[root] = open_edges.get(root, 0) + 1
            open_points += [vertices[start], vertices[end]]
        elif forward != backward:
            misrouted[root] = misrouted.get(root, 0) + 1
        if uses > 2:
            shared_edges[root] = shared_edges.get(root, 0) + 1

    # Signed volumes about a point near the mesh, which keeps the sums accurate far from the origin.
    ox, oy, oz = vertices[faces[0][0]]
    shells = {}
    for t, (a, b, c) in enumerate(faces):
        shell = shells.setdefault(roots[t], {"faces": [], "signed": 0.0})
        shell["faces"].append(t)
        ax, ay, az = vertices[a][0] - ox, vertices[a][1] - oy, vertices[a][2] - oz
        bx, by, bz = vertices[b][0] - ox, vertices[b][1] - oy, vertices[b][2] - oz
        cx, cy, cz = vertices[c][0] - ox, vertices[c][1] - oy, vertices[c][2] - oz
        shell["signed"] += (ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx)) / 6

    solids, total_signed = [], 0.0
    for root, shell in shells.items():
        points = [vertices[i] for t in shell["faces"] for i in faces[t]]
        lo, hi = bounds_of(points)
        watertight, winding = root not in open_edges, root not in misrouted
        total_signed += shell["signed"]
        solids.append({"valid": watertight and winding, "watertight": watertight, "winding_consistent": winding,
                       "triangles": len(shell["faces"]), "open_edges": open_edges.get(root, 0),
                       "nonmanifold_edges": shared_edges.get(root, 0),
                       "bounds": bbox_dict(lo, hi),
                       "volume_mm3": r3(abs(shell["signed"])) if watertight and winding else None,
                       "_key": (lo, len(shell["faces"]))})
    solids.sort(key=lambda s: s["_key"])
    for i, solid in enumerate(solids):
        del solid["_key"]
        solids[i] = {"index": i, **solid}

    watertight, winding = not open_edges, not misrouted
    closed = watertight and winding
    lo, hi = bounds_of([vertices[i] for face in faces for i in face])
    bounds = bbox_dict(lo, hi)
    largest = max(bounds["size"])
    hint = None
    if largest < HINT_MIN_MM or largest > HINT_MAX_MM:
        hint = f"largest dimension {largest:.3f} mm: check the file's units (--units)"
    return {
        "file": str(path),
        "input_file": file_record.describe(path),
        "source": "mesh",
        "format": fmt,
        "units": units,
        "triangles": len(raw),
        "vertices": len(vertices),
        "degenerate_triangles": degenerate,
        "solid_count": len(solids),
        "valid": closed,
        "watertight": watertight,
        "winding_consistent": winding,
        "open_edges": sum(open_edges.values()),
        "open_edges_bounds": bbox_dict(*bounds_of(open_points)) if open_points else None,
        "nonmanifold_edges": sum(shared_edges.values()),
        "normals": (("outward" if total_signed > 0 else "inward") if closed else None),
        "bounds": bounds,
        "volume_mm3": r3(abs(total_signed)) if closed else None,
        "solids": solids,
        "unit_hint": hint,
        "not_measured": NOT_MEASURED,
    }


# ---------------------------------------------------------------- report

def fmt(values):
    return "(" + ", ".join(f"{v:.3f}" for v in values) + ")"


def condition(item):
    parts = ["watertight" if item["watertight"] else f"NOT watertight ({item['open_edges']} open edges)"]
    if not item["winding_consistent"]:
        parts.append("inconsistent winding")
    if item["nonmanifold_edges"]:
        parts.append(f"{item['nonmanifold_edges']} edges shared by more than two triangles (bodies that touch)")
    return ", ".join(parts)


def volume_text(item):
    if item["volume_mm3"] is not None:
        return "volume {:.3f} mm3".format(item["volume_mm3"])
    if not item["watertight"]:
        return "volume not measured (the mesh is not closed)"
    return "volume not measured (inconsistent winding)"


def human(data):
    size = data["bounds"]["size"]
    kind = "binary" if data["format"] == "stl-binary" else "ASCII"
    header = "STL ({}), units {}; {} triangles, {} vertices".format(
        kind, data["units"], data["triangles"], data["vertices"])
    if data["degenerate_triangles"]:
        header += "; {} degenerate triangles ignored".format(data["degenerate_triangles"])
    state = condition(data)
    if data["normals"] == "inward":
        state += ", normals inward"
    lines = [data["file"], header,
             "{} shell{}, {}; size {:.3f} x {:.3f} x {:.3f} mm; {}".format(
                 data["solid_count"], "" if data["solid_count"] == 1 else "s", state, *size, volume_text(data))]
    if data["solid_count"] > 1:
        for s in data["solids"]:
            lines.append("  shell {}: {}, {} triangles, min {} size {} {}".format(
                s["index"], condition(s), s["triangles"], fmt(s["bounds"]["min"]), fmt(s["bounds"]["size"]),
                volume_text(s)))
    if data["open_edges_bounds"]:
        box = data["open_edges_bounds"]
        lines.append("Open edges lie within min {} max {}".format(fmt(box["min"]), fmt(box["max"])))
    if data["unit_hint"]:
        lines.append(data["unit_hint"])
    lines.append("Not measured on a mesh: hole diameters, gaps and wall thickness (see cad stl dfm for sampled walls)")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mesh", help="STL file to read (binary or ASCII)")
    parser.add_argument("--units", choices=sorted(UNIT_FACTORS), default="mm",
                        help="units the file's numbers are in (default mm); reports are always in mm")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    parser.add_argument("--output-json", type=Path, help="save measurements to a new UTF-8 JSON file")
    args = parser.parse_args()
    path = Path(args.mesh).resolve()
    if not path.is_file():
        sys.exit(f"measure_mesh: file not found: {path}")
    suffix = path.suffix.lower()
    if suffix == ".3mf":
        stl = path.with_suffix(".stl").name
        sys.exit(f"measure_mesh: a 3MF is not read here: convert it first with "
                 f"`cad threemf export {path.name} {stl}`")
    if suffix != ".stl":
        sys.exit(f"measure_mesh: only STL files are read (got {path.suffix or 'no suffix'}): {path}")
    problem = file_record.new_file_problem(args.output_json) if args.output_json else None
    if problem:
        sys.exit(f"measure_mesh: cannot save measurements: {problem}")
    try:
        data = measure(path, args.units)
    except (MeshError, OSError, struct.error) as error:
        sys.exit(f"measure_mesh: cannot measure {path}: {error}")
    sys.stdout.reconfigure(encoding="utf-8")
    if args.output_json:
        try:
            with args.output_json.open("x", encoding="utf-8") as output:
                json.dump(data, output, ensure_ascii=False, indent=2)
                output.write("\n")
        except OSError as error:
            sys.exit(f"measure_mesh: cannot save measurements: {error}")
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else human(data), flush=True)


if __name__ == "__main__":
    main()
