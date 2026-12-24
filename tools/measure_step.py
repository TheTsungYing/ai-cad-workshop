"""Read back an exported STEP file and measure what is actually in it.

Imports the STEP itself (never the model script), so the numbers describe what is delivered.
Run inside the text-to-cad runtime, from any folder; a relative path is taken from that folder:
    cad run tools/measure_step.py releases/r001/desk-cable-clip_r001.step
    cad run tools/measure_step.py releases/r001/desk-cable-clip_r001.step --json

Reports solids, validity, bounding box and volume; cylindrical features of each solid (hole,
channel, boss, partial_boss or arc, with edge fillets and rounds listed apart as radii);
verified straight bores through touching solids; gaps between facing planes across empty space; and
walls between opposite parallel planes across material. All lengths in mm, rounded to 0.001.

The CAD kernel's box around a trimmed free-form surface can reach past the surface. Where a shape has
such faces, each side of its box that lies more than 0.05 mm from a 0.01 mm mesh is read from the
mesh instead, and the output names it (`mesh_bounds`).

Faces narrower than 0.05 mm (twice the area over the length of the edges) are listed per solid as a
reminder: such slivers often come from two cuts that almost meet, and meshers and slicers stumble
over them. Modelled threads and standard hardware have many that are harmless.
"""

import argparse
import json
import math
import sys
from pathlib import Path

import build123d as bd
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp_Face
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepTools import BRepTools
from OCP.gp import gp_Pnt, gp_Vec
from OCP.TopLoc import TopLoc_Location

sys.path.insert(0, str(Path(__file__).resolve().parent))  # cad run does not put the script's folder on the path
import file_record  # noqa: E402

TOL = 1e-4          # mm, for matching axes, radii and planes
ANG_TOL = 1e-3      # rad
TANGENT_DOT = 0.9998
HALF_TURN_MARGIN = 0.005  # a channel must wrap more than 181.8 deg; an exact half turn is an arc
# The kernel's box is exact on these; on any other surface it can lie outside the trimmed face.
ANALYTIC = (bd.GeomType.PLANE, bd.GeomType.CYLINDER, bd.GeomType.CONE, bd.GeomType.SPHERE, bd.GeomType.TORUS)
BOX_MESH_MM = 0.01       # chord height of the mesh the box is checked against
BOX_MESH_RAD = 0.1
BOX_DIFFERENCE_MM = 0.05  # a mesh lies inside round faces, so a smaller difference keeps the kernel's box
NARROW_FACE_MM = 0.05
NARROW_FACES_LISTED = 5  # per solid; the count is always complete
# The wall check sees only flat parallel faces, so its smallest value is not the part's minimum wall.
WALL_SCOPE_NOTE = "curved and sloped walls not measured; for minimum wall see cad model dfm"
NOT_MEASURED = [
    "walls that involve curved, sloped or draft faces (wall thickness is between parallel planes only)",
    "gaps where any material lies between the facing planes (such pairs are skipped, not guessed)",
    "cones, tori, spheres and free-form faces beyond a count (chamfers on round edges, countersinks, corner blends)",
    "threads, text, draft angles, and tolerances or fit against a mating part",
]


def r3(value):
    value = round(float(value), 3)
    return 0.0 if value == 0 else value


def vec3(v):
    return [r3(v.X), r3(v.Y), r3(v.Z)]


def canonical(direction):
    """Unit vector with its first clearly nonzero component positive, so +d and -d match."""
    d = direction.normalized()
    for c in (d.X, d.Y, d.Z):
        if abs(c) > 1e-9:
            return d if c > 0 else -d
    return d


def axis_name(d):
    for name, unit in (("X", bd.Vector(1, 0, 0)), ("Y", bd.Vector(0, 1, 0)), ("Z", bd.Vector(0, 0, 1))):
        if abs(abs(d.dot(unit)) - 1) < 1e-6:
            return name
    return "[{:.3f}, {:.3f}, {:.3f}]".format(d.X, d.Y, d.Z)


def perpendicular_frame(d):
    helper = min((bd.Vector(1, 0, 0), bd.Vector(0, 1, 0), bd.Vector(0, 0, 1)), key=lambda u: abs(u.dot(d)))
    e1 = (helper - d * helper.dot(d)).normalized()
    return e1, d.cross(e1)


def surface_point_normal(face, u, v):
    p, n = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face.wrapped).Normal(u, v, p, n)  # follows the face orientation: outward from material
    return bd.Vector(p.X(), p.Y(), p.Z()), bd.Vector(n.X(), n.Y(), n.Z()).normalized()


def bbox_dict(box):
    return {"min": vec3(box.min), "max": vec3(box.max), "size": vec3(box.size)}


# ---------------------------------------------------------------- outer box

def is_free_form(shape):
    return any(face.geom_type not in ANALYTIC for face in shape.faces())


def mesh_box(face):
    """[min xyz, max xyz] of a face's mesh nodes; None when the face could not be meshed."""
    location = TopLoc_Location()
    mesh = BRep_Tool.Triangulation_s(face.wrapped, location)
    if mesh is None or not mesh.NbNodes():
        return None
    placed = location.Transformation()
    points = [mesh.Node(i).Transformed(placed) for i in range(1, mesh.NbNodes() + 1)]
    axes = [[p.X() for p in points], [p.Y() for p in points], [p.Z() for p in points]]
    return [min(values) for values in axes] + [max(values) for values in axes]


def outer_boxes(shape, solids):
    """Boxes of the whole shape and of each solid, and what was read from a mesh (None for nothing).

    Only the sides that differ are replaced: a mesh cuts across round faces, so the kernel's value
    stays wherever it is confirmed.
    """
    parts = [(None, shape)] + list(enumerate(solids))
    boxes = [bbox_dict(part.bounding_box()) for _, part in parts]  # first: bounding_box() drops any mesh
    checked = [is_free_form(part) for _, part in parts]
    if not any(checked):
        return boxes[0], boxes[1:], None
    BRepMesh_IncrementalMesh(shape.wrapped, BOX_MESH_MM, False, BOX_MESH_RAD, True)
    cache, items, unmeshed = {}, [], 0
    for (index, part), box, check in zip(parts, boxes, checked):
        if not check:
            continue
        faces = part.faces()
        for face in faces:
            if face not in cache:
                cache[face] = mesh_box(face)
        found = [cache[face] for face in faces]
        if None in found:  # a missing face could be the outermost one
            unmeshed = max(unmeshed, found.count(None))
            continue
        sides = []
        for side in range(6):
            key, axis = ("min", "max")[side // 3], side % 3
            value = r3((min, max)[side // 3](b[side] for b in found))
            if abs(value - box[key][axis]) > BOX_DIFFERENCE_MM:
                sides.append({"side": f"{'XYZ'[axis]} {key}", "kernel": box[key][axis], "mesh": value})
                box[key][axis] = value
        if sides:
            box["size"] = [r3(high - low) for low, high in zip(box["min"], box["max"])]
            items.append({"solid_index": index, "sides": sides})
    if not items and not unmeshed:
        return boxes[0], boxes[1:], None
    return boxes[0], boxes[1:], {"mesh_mm": BOX_MESH_MM, "items": items, "unmeshed_faces": unmeshed}


def merge_intervals(intervals, gap=TOL):
    merged = []
    for lo, hi in sorted(intervals):
        if merged and lo <= merged[-1][1] + gap:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return merged


# ---------------------------------------------------------------- cylinders

def cylinder_patches(shape, solid_index):
    patches = []
    for face in shape.faces().filter_by(bd.GeomType.CYLINDER):
        cyl = BRepAdaptor_Surface(face.wrapped).Cylinder()
        loc, dirn = cyl.Axis().Location(), cyl.Axis().Direction()
        d = canonical(bd.Vector(dirn.X(), dirn.Y(), dirn.Z()))
        p = bd.Vector(loc.X(), loc.Y(), loc.Z())
        base = p - d * p.dot(d)  # point of the axis line closest to the origin
        u0, u1, v0, v1 = BRepTools.UVBounds_s(face.wrapped)
        um, vm = (u0 + u1) / 2, (v0 + v1) / 2
        mid, normal = surface_point_normal(face, um, vm)
        radial = mid - base - d * (mid - base).dot(d)
        patches.append({
            "solid_index": solid_index,
            "face": face, "radius": cyl.Radius(), "dir": d, "base": base,
            "u": (u0, u1), "v": (v0, v1),
            "concave": normal.dot(radial.normalized()) < 0,  # normal toward the axis: material outside
        })
    return patches


def angle_interval(patch, origin, e1, e2):
    """The patch's covered angle range [start, end] in a frame shared by its axis group."""
    face, (u0, u1), (v0, v1) = patch["face"], patch["u"], patch["v"]
    vm, span = (v0 + v1) / 2, u1 - u0

    def ang(u):
        q = surface_point_normal(face, u, vm)[0] - origin
        return math.atan2(q.dot(e2), q.dot(e1))

    a0, a1 = ang(u0), ang(u0 + min(span, 0.1) / 2)
    step = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
    start = a0 if step >= 0 else a0 - span
    return start % (2 * math.pi), span


def circular_coverage(intervals):
    pieces = []
    for start, span in intervals:
        if span >= 2 * math.pi - ANG_TOL:
            return 2 * math.pi
        end = start + span
        if end > 2 * math.pi:
            pieces += [(start, 2 * math.pi), (0.0, end - 2 * math.pi)]
        else:
            pieces.append((start, end))
    covered = sum(hi - lo for lo, hi in merge_intervals(pieces, ANG_TOL))
    return min(covered, 2 * math.pi)


def edge_face_map(shape):
    """Each edge (shared edges are the same shape) to the faces that use it."""
    mapping = {}
    for face in shape.faces():
        for edge in face.edges():
            mapping.setdefault(edge, []).append(face)
    return mapping


def blends_tangentially(group, mapping):
    """True when every straight edge along the axis meets a neighbouring face tangentially."""
    d, own = group[0]["dir"], [p["face"] for p in group]
    checked = 0
    for patch in group:
        for edge in patch["face"].edges():
            if edge.geom_type != bd.GeomType.LINE:
                continue
            if abs(abs((edge.end_point() - edge.start_point()).normalized().dot(d)) - 1) > 1e-6:
                continue
            point = edge.position_at(0.5)
            for neighbour in mapping.get(edge, []):
                if any(neighbour.is_same(f) for f in own):
                    continue
                if patch["face"].normal_at(point).dot(neighbour.normal_at(point)) < TANGENT_DOT:
                    return False
                checked += 1
    return checked > 0


def cylinder_sections(group):
    """Merge split faces of a cylinder only within the solid that owns them."""
    for solid_index, patches in grouped(group, lambda p: p["solid_index"]).items():
        for lo, hi in merge_intervals([p["t"] for p in patches]):
            members = [p for p in patches if p["t"][0] >= lo - TOL and p["t"][1] <= hi + TOL]
            yield solid_index, lo, hi, members


def through_bores(holes, base, direction, radius, solids, reach):
    """Join touching bores on this axis only if their full diameter clears the assembly."""
    if len(holes) < 2:
        return []
    passages = []
    for lo, hi in merge_intervals([(start, end) for start, end, _ in holes]):
        sections = sorted(h for h in holes if h[0] >= lo - TOL and h[1] <= hi + TOL)
        owners = list(dict.fromkeys(index for _, _, index in sections))
        if len(owners) < 2 or any(b[0] < a[1] - TOL for a, b in zip(sections, sections[1:])):
            continue
        # Extend beyond both sides of the assembly to catch blind ends, caps and pins.
        plane = bd.Plane(origin=base + direction * (lo - reach), z_dir=direction)
        probe = bd.Solid.make_cylinder(radius, hi - lo + 2 * reach, plane)
        # Intersect placed solids separately; a nested compound can have its own transform.
        for solid in solids:
            obstruction = solid & probe
            if obstruction is not None and obstruction.solids():
                break
        else:
            passages.append({"solid_indices": owners, "diameter": r3(radius * 2),
                             "axis": axis_name(direction), "direction": vec3(direction),
                             "center": vec3(base + direction * ((lo + hi) / 2)), "length": r3(hi - lo)})
    return passages


def cylindrical_features(shape, solids, bounds):
    patches = [p for i, solid in enumerate(solids) for p in cylinder_patches(solid, i)]
    axis_groups = []
    for patch in patches:
        for group in axis_groups:
            ref = group[0]
            if (abs(ref["radius"] - patch["radius"]) < TOL and ref["concave"] == patch["concave"]
                    and abs(ref["dir"].dot(patch["dir"]) - 1) < 1e-8
                    and (ref["base"] - patch["base"]).length < TOL):
                group.append(patch)
                break
        else:
            axis_groups.append([patch])

    mapping = edge_face_map(shape)
    features, fillets, passages = [], {}, []
    for group in axis_groups:
        d, base = group[0]["dir"], group[0]["base"]
        for patch in group:
            face, (u0, u1), (v0, v1) = patch["face"], patch["u"], patch["v"]
            ts = [(surface_point_normal(face, (u0 + u1) / 2, v)[0] - base).dot(d) for v in (v0, v1)]
            patch["t"] = (min(ts), max(ts))
        holes = []
        for solid_index, lo, hi, members in cylinder_sections(group):
            e1, e2 = perpendicular_frame(d)
            coverage = circular_coverage([angle_interval(p, base, e1, e2) for p in members])
            turn = coverage / (2 * math.pi)
            radius, concave = members[0]["radius"], members[0]["concave"]
            full = turn >= 1 - ANG_TOL / (2 * math.pi)
            if full:
                kind = "hole" if concave else "boss"
            elif turn > 0.5 + HALF_TURN_MARGIN:
                kind = "channel" if concave else "partial_boss"
            elif blends_tangentially(members, mapping):
                kind = "fillet"
            else:
                kind = "arc"
            sweep = 360.0 if full else round(turn * 360, 1)
            if kind == "fillet":
                key = (r3(radius), concave, sweep)
                fillets[key] = fillets.get(key, 0) + 1
                continue
            if kind == "hole":
                holes.append((lo, hi, solid_index))
            features.append({
                "kind": kind,
                "solid_index": solid_index,
                "diameter": r3(2 * radius),
                "axis": axis_name(d),
                "direction": vec3(d),
                "center": vec3(base + d * ((lo + hi) / 2)),
                "length": r3(hi - lo),
                "turn_fraction": round(1.0 if full else turn, 4),
                "sweep_deg": sweep,
                "concave": concave,
                "faces": len(members),
            })
        passages.extend(through_bores(holes, base, d, group[0]["radius"], solids, bounds.diagonal + TOL))
    features.sort(key=lambda f: (f["kind"], f["diameter"], f["axis"], f["center"]))
    fillet_list = [{"radius": r, "concave": c, "sweep_deg": s, "count": n}
                   for (r, c, s), n in sorted(fillets.items())]
    return features, fillet_list, passages


# ---------------------------------------------------------------- planes

def planar_faces(shape):
    planes = []
    for face in shape.faces().filter_by(bd.GeomType.PLANE):
        u0, u1, v0, v1 = BRepTools.UVBounds_s(face.wrapped)
        point, normal = surface_point_normal(face, (u0 + u1) / 2, (v0 + v1) / 2)
        planes.append({"face": face, "n": normal, "p": point, "box": face.bounding_box()})
    return planes


def boxes_overlap(a, b, tol=TOL):
    amin, amax, bmin, bmax = tuple(a.min), tuple(a.max), tuple(b.min), tuple(b.max)
    return all(amin[i] - tol <= bmax[i] and bmin[i] - tol <= amax[i] for i in range(3))


def plane_pairs(shape):
    """Gaps (outward normals face each other, nothing in between) and walls (solid between)."""
    planes = planar_faces(shape)
    gaps, walls = [], []
    for i, a in enumerate(planes):
        for b in planes[i + 1:]:
            if a["n"].dot(b["n"]) > -1 + 1e-8:
                continue
            dist = (b["p"] - a["p"]).dot(a["n"])  # > 0: b lies in front of a, so empty space between
            if abs(dist) < TOL:
                continue
            shift = a["n"] * (-dist)
            moved = b["face"].moved(bd.Location(shift))
            if not boxes_overlap(a["box"], moved.bounding_box()):
                continue
            projection = a["face"] & moved
            if projection is None:
                continue
            overlap = [f for f in projection.faces() if f.area > TOL]
            for region in overlap:
                direction = a["n"] if dist > 0 else -a["n"]
                prism = bd.extrude(region, amount=abs(dist), dir=direction)
                # A disjoint Solid returns None; a Compound may return an empty Compound.
                intersection = shape & prism
                inside = 0.0 if intersection is None else sum(s.volume for s in intersection.solids())
                full = prism.volume
                center = region.center() + direction * (abs(dist) / 2)
                item = {"width" if dist > 0 else "thickness": r3(abs(dist)),
                        "axis": axis_name(canonical(a["n"])), "direction": vec3(canonical(a["n"])),
                        "center": vec3(center), "area": r3(region.area)}
                if dist > 0 and inside <= 1e-6 * full + 1e-9:
                    gaps.append(item)
                elif dist < 0 and inside >= full * (1 - 1e-6):
                    walls.append(item)
    unique = lambda items, k: sorted({(x[k], x["axis"], tuple(x["center"])): x for x in items}.values(),
                                     key=lambda x: (x[k], x["axis"], x["center"]))
    return unique(gaps, "width"), unique(walls, "thickness")


# ---------------------------------------------------------------- narrow faces

def face_width(face):
    """Twice the area over the length of the edges: about the width of a long face, None without edges."""
    length = sum(edge.length for edge in face.edges() if not BRep_Tool.Degenerated_s(edge.wrapped))
    return 2 * face.area / length if length > TOL else None


def narrow_faces(solids):
    """Faces under NARROW_FACE_MM wide: every one counted, the narrowest few of each solid listed."""
    found = []
    for index, solid in enumerate(solids):
        items = []
        for face in solid.faces():
            width = face_width(face)
            if width is not None and width < NARROW_FACE_MM:
                items.append({"width": round(width, 4), "area": round(face.area, 4), "surface": face.geom_type.name,
                              "center": vec3(face.center())})
        if items:
            items.sort(key=lambda item: (item["width"], item["center"]))
            found.append({"solid_index": index, "count": len(items), "items": items[:NARROW_FACES_LISTED]})
    return {"limit_mm": NARROW_FACE_MM, "count": sum(entry["count"] for entry in found), "solids": found}


# ---------------------------------------------------------------- report

def measure(path):
    shape = bd.import_step(str(path))
    solids = shape.solids()
    if not solids:
        raise ValueError("no solid in the file (only surfaces, wires or an empty assembly)")
    features, fillets, passages = cylindrical_features(shape, solids, shape.bounding_box())
    gaps, walls = plane_pairs(shape)
    other = {}
    for face in shape.faces():
        if face.geom_type not in (bd.GeomType.PLANE, bd.GeomType.CYLINDER):
            other[face.geom_type.name] = other.get(face.geom_type.name, 0) + 1
    bounds, solid_bounds, mesh_bounds = outer_boxes(shape, solids)
    return {
        "file": str(path),
        "input_file": file_record.describe(path),
        "solid_count": len(solids),
        "valid": all(s.is_valid for s in solids),
        "bounds": bounds,
        "mesh_bounds": mesh_bounds,
        "volume_mm3": r3(sum(s.volume for s in solids)),
        "solids": [{"index": i, "valid": s.is_valid, "bounds": solid_bounds[i],
                    "volume_mm3": r3(s.volume)} for i, s in enumerate(solids)],
        "cylinders": features,
        "assembly_bores": passages,
        "fillets": fillets,
        "gaps": gaps,
        "walls": {"scope": "between opposite parallel planes with solid material all the way across; "
                           "min_thickness is not the part's minimum wall: " + WALL_SCOPE_NOTE,
                  "min_thickness": walls[0]["thickness"] if walls else None, "items": walls},
        "other_faces": dict(sorted(other.items())),
        "narrow_faces": narrow_faces(solids),
        "not_measured": NOT_MEASURED,
    }


def fmt(values):
    return "(" + ", ".join(f"{v:.3f}" for v in values) + ")"


def grouped(items, key):
    groups = {}
    for item in items:
        groups.setdefault(key(item), []).append(item)
    return groups


def positions(items, limit=6):
    text = " ".join(fmt(x["center"]) for x in items[:limit])
    return text + (f" ... +{len(items) - limit} more" if len(items) > limit else "")


def mesh_bounds_lines(data):
    found = data["mesh_bounds"]
    lines = []
    # A single solid's box is the whole shape's: once is enough.
    items = [item for item in found["items"]
             if item["solid_index"] is None or data["solid_count"] > 1 or len(found["items"]) == 1]
    if items:
        lines.append(f"Size read from a {found['mesh_mm']:g} mm mesh where free-form surfaces make the kernel's box too large:")
        for item in items:
            owner = "whole" if item["solid_index"] is None else f"solid {item['solid_index']}"
            lines.append(f"  {owner}: " + ", ".join(
                f"{side['side']} {side['mesh']:.3f} (kernel {side['kernel']:.3f})" for side in item["sides"]))
    if found["unmeshed_faces"]:
        lines.append(f"Size not checked against a mesh: {found['unmeshed_faces']} face(s) could not be meshed; "
                     "free-form surfaces can make the size above too large")
    return lines


def narrow_face_lines(data):
    narrow = data["narrow_faces"]
    if not narrow["count"]:
        return []
    lines = [f"Reminder: {narrow['count']} face(s) narrower than {narrow['limit_mm']:g} mm (possible slivers; "
             "normal on threads and standard hardware):"]
    for entry in narrow["solids"]:
        owner = f"solid {entry['solid_index']}: " if data["solid_count"] > 1 else ""
        rest = entry["count"] - len(entry["items"])
        lines.append(f"  {owner}{entry['count']}: " + "; ".join(
            f"{item['width']:.3f} wide {item['surface'].lower()}, {item['area']:.4f} mm2 at {fmt(item['center'])}"
            for item in entry["items"]) + (f"; ... +{rest} more" if rest else ""))
    return lines


def human(data):
    size = data["bounds"]["size"]
    lines = [data["file"],
             "{} solid{}, {}; size {:.3f} x {:.3f} x {:.3f} mm; volume {:.3f} mm3".format(
                 data["solid_count"], "" if data["solid_count"] == 1 else "s",
                 "valid" if data["valid"] else "INVALID", *size, data["volume_mm3"])]
    if data["solid_count"] > 1:
        for s in data["solids"]:
            lines.append("  solid {}: {} min {} size {} volume {:.3f} mm3".format(
                s["index"], "valid" if s["valid"] else "INVALID", fmt(s["bounds"]["min"]),
                fmt(s["bounds"]["size"]), s["volume_mm3"]))
    if data["mesh_bounds"]:
        lines += mesh_bounds_lines(data)
    lines.append("Cylindrical features (centers at mid-length):" if data["cylinders"] else "Cylindrical features: none")
    for (index, kind, dia, axis, length, sweep, concave), items in grouped(
            data["cylinders"], lambda f: (f["solid_index"], f["kind"], f["diameter"], f["axis"], f["length"], f["sweep_deg"],
                                          f["concave"])).items():
        shape = "" if kind != "arc" else (" concave" if concave else " convex")
        owner = f"solid {index}: " if data["solid_count"] > 1 else ""
        lines.append(f"  {owner}{len(items)} x {kind}{shape} ⌀{dia:.3f} along {axis}, length {length:.3f}, "
                     f"{sweep:g} deg at {positions(items)}")
    if data["solid_count"] > 1:
        lines.append("Assembly through bores:" if data["assembly_bores"] else "Assembly through bores: none found")
        for bore in data["assembly_bores"]:
            owners = ", ".join(map(str, bore["solid_indices"]))
            lines.append(f"  solids {owners}: ⌀{bore['diameter']:.3f} along {bore['axis']}, "
                         f"length {bore['length']:.3f} at {fmt(bore['center'])}")
    if data["fillets"]:
        lines.append("Fillets/rounds (edge blends, not holes): " + ", ".join(
            "{} x R{:.3f} {} {:g} deg".format(f["count"], f["radius"], "concave" if f["concave"] else "convex",
                                             f["sweep_deg"]) for f in data["fillets"]))
    lines.append("Gaps (facing parallel planes, clear between):" if data["gaps"] else "Gaps: none found")
    for (width, axis), items in grouped(data["gaps"], lambda g: (g["width"], g["axis"])).items():
        lines.append(f"  {len(items)} x {width:.3f} across {axis} at {positions(items)}")
    walls = data["walls"]
    if walls["items"]:
        thinnest = [w for w in walls["items"] if w["thickness"] == walls["min_thickness"]]
        lines.append("Thinnest material between flat parallel faces: {:.3f} across {} at {} ({})"
                     .format(walls["min_thickness"], thinnest[0]["axis"], positions(thinnest, 3), WALL_SCOPE_NOTE))
    else:
        lines.append(f"Thinnest material between flat parallel faces: none found ({WALL_SCOPE_NOTE})")
    if data["other_faces"]:
        lines.append("Other faces, counted only: " + ", ".join(f"{n} {k.lower()}" for k, n in data["other_faces"].items()))
    lines += narrow_face_lines(data)
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", help="STEP file to read back (.step or .stp)")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    parser.add_argument("--output-json", type=Path, help="save measurements to a new UTF-8 JSON file")
    args = parser.parse_args()
    path = Path(args.step).resolve()
    if not path.is_file():
        sys.exit(f"measure_step: file not found: {path}")
    problem = file_record.new_file_problem(args.output_json) if args.output_json else None
    if problem:
        sys.exit(f"measure_step: cannot save measurements: {problem}")
    try:
        data = measure(path)
    except Exception as error:  # the STEP reader raises assorted types for unreadable input
        sys.exit(f"measure_step: cannot measure {path}: {error}")
    sys.stdout.reconfigure(encoding="utf-8")
    if args.output_json:
        try:
            with args.output_json.open("x", encoding="utf-8") as output:
                json.dump(data, output, ensure_ascii=False, indent=2)
                output.write("\n")
        except OSError as error:
            sys.exit(f"measure_step: cannot save measurements: {error}")
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else human(data), flush=True)


if __name__ == "__main__":
    main()
