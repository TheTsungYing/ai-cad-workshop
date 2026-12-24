"""Compare the shape of a part before and after a change: where its surface moved, and by how much.

Run inside the text-to-cad runtime, from any folder; a relative path is taken from that folder:
    cad run tools/compare_shapes.py releases/r001/clip_r001.step work/r002/clip_r002.step
    cad run tools/compare_shapes.py before.step after.step --output-json work/r002/shape-diff.json
    cad run tools/compare_shapes.py before.step after.step --expect -14 -3 0 -4 7 70
    cad run tools/compare_shapes.py before.stl after.stl --threshold 0.1 --move-after 0 0 -2

Each file is a STEP or an STL (mm). A STEP is meshed here at --tolerance, an absolute chord height
(build123d's own export_stl and tessellate take a relative one, whose error grows with the part);
an STL is taken as it is, so its own facet error counts as difference. Points on each surface (every
vertex, and one point on every piece of a triangle cut no longer than the sample spacing) are
measured to the other surface, both ways. Points farther than --threshold are grouped into regions; each
reports its box, its largest distance, its area, whether material was added or removed and an
estimate of that volume (distance times area: good for thin changes only). The distance is from
surface to surface, not the size of a feature: for a new hole it is how far the hole's wall lies
from the old surface, not the hole's diameter; compare_measurements.py reports feature sizes.

With --expect (a box where the change was meant to be, repeatable) the differences outside the
boxes are listed apart. The last line of the text names the exit code. Exit codes: 0 compared; 1 not compared (a file cannot be read, or the
tolerance is more than half the threshold), or compared and printed but --output-json could not be
written, which comes before 4; 2 bad arguments; 4 compared, and there are differences outside the
--expect boxes. Without --expect a difference is not a failure: a change is meant to differ. The two files must share one coordinate frame; a part moved or turned as a whole is
reported with a hint, never aligned here. When most of the surface lies far from the other shape
(a part moved as a whole, two different designs) the farthest points are not measured exactly: the
report says so, and their distances are upper bounds.
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree
import build123d as bd
from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location

sys.path.insert(0, str(Path(__file__).resolve().parent))  # cad run does not put the script's folder on the path
import file_record  # noqa: E402
import measure_mesh  # noqa: E402
import releases  # noqa: E402

THRESHOLD_MM = 0.05
TOLERANCE_MM = 0.01     # a 0.01 mm mesh of the grip lies within 0.026 mm of its surface (specs/shape-diff.md)
ANGLE_RAD = 0.3         # a finer angle did not lower that worst case
SPACING_FRACTION = 0.01  # sample spacing: this share of the larger part's longest side ...
SPACING_RANGE_MM = (0.25, 1.0)  # ... kept within these
BANDS_MM = (0.1, 0.2, 0.5, 1.0)
NEIGHBOURS = (8, 32, 128, 512)  # search points looked at, widened until the distance is certain
# Point-triangle pairs each widening may spend. Two versions of the grip need 0.6, 1.7 and 1.9 million; the cap
# only bites when most of the surface lies far from the other shape, where an exact distance says little.
STEP_PAIRS = {32: 6_000_000, 128: 6_000_000, 512: 6_000_000}
BATCH_PAIRS = 4_000_000   # pairs held in memory at once
# Points still uncertain after the last widening are finished one at a time, nearest first, within these.
FINISH_PAIRS = 5_000_000
FINISH_POINTS = 10_000
MOVED_SHARE = 50.0        # per cent of the surface over the threshold before a whole-part offset is suspected
TEXT_REGIONS = 12
SINGLE_SIDED = 4.0        # a region is "added" when it adds this many times what it removes, and the reverse
UNEXPECTED = 4
EXIT_TEXT = {
    0: "compared; the listed differences, if any, are not a failure",
    1: "not compared",
    UNEXPECTED: "compared; there are differences outside the --expect boxes: explain each, or fix the part and run again",
}
NOT_SAVED_TEXT = "compared, but the --output-json report was not saved"
SAME_MM = 1e-6            # a point measured to its own triangle comes out at rounding error (1e-9), not 0

NOT_COMPARED = [
    "differences of {threshold} mm or less",
    "colours, names and the assembly structure; which solid a difference belongs to",
    "the sizes of features (hole diameters, slot widths, walls): see compare_measurements.py",
]
MESH_NOTE = "A mesh is compared as given: its own facet error counts as difference."


class InputError(Exception):
    """A file that cannot be compared; the message says why."""


def r3(value):
    value = round(float(value), 3)
    return 0.0 if value == 0 else value


def vec(values, digits=3):
    return [0.0 if round(float(v), digits) == 0 else round(float(v), digits) for v in values]


def exit_line(code, text=None):
    return f"exit code {code}: {text or EXIT_TEXT[code]}"


def number(value):
    return f"{value:.10f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- reading

def areas_normals(tri):
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    twice = np.linalg.norm(cross, axis=1)
    return twice / 2, cross / np.where(twice > 0, twice, 1)[:, None]


def read_step(path, tolerance):
    shape = bd.import_step(str(path))
    BRepMesh_IncrementalMesh(shape.wrapped, tolerance, False, ANGLE_RAD, True)
    parts = []
    for face in shape.faces():
        location = TopLoc_Location()
        poly = BRep_Tool.Triangulation_s(face.wrapped, location)
        if poly is None or poly.NbTriangles() == 0:
            continue
        move = location.Transformation()
        nodes = np.array([poly.Node(i).Transformed(move).Coord() for i in range(1, poly.NbNodes() + 1)])
        index = np.array([[t.Value(1), t.Value(2), t.Value(3)]
                          for t in (poly.Triangle(i) for i in range(1, poly.NbTriangles() + 1))]) - 1
        if face.wrapped.Orientation() == TopAbs_REVERSED:
            index = index[:, [0, 2, 1]]
        parts.append(nodes[index])
    if not parts:
        raise InputError("it holds no faces")
    solids = shape.solids()
    return {"source": "step", "solid_count": len(solids), "tri": np.concatenate(parts), "closed": None,
            "open_edges": None, "winding_consistent": True, "inward": False,
            "volume_mm3": float(sum(s.volume for s in solids)) if solids else None}


def read_mesh(path):
    data = measure_mesh.measure(path)
    tri = np.array(measure_mesh.read_stl(path)[1], dtype=np.float64).reshape(-1, 3, 3)
    return {"source": "mesh", "solid_count": data["solid_count"], "tri": tri, "closed": data["watertight"],
            "open_edges": data["open_edges"], "winding_consistent": data["winding_consistent"],
            "inward": data["normals"] == "inward", "volume_mm3": data["volume_mm3"]}


def load(path, tolerance=TOLERANCE_MM):
    """One side of the comparison: its triangles (n, 3, 3) and what is known about the file."""
    path = Path(path)
    if not path.is_file():
        raise InputError(f"file not found: {path}")
    suffix = path.suffix.lower()
    if suffix == ".3mf":
        raise InputError(f"a 3MF is not read here: convert it first with `cad threemf export {path.name} "
                         f"{path.with_suffix('.stl').name}`, or take a Bambu Studio project apart with "
                         f"tools/unpack_3mf.py: {path}")
    if suffix not in (".step", ".stp", ".stl"):
        raise InputError(f"only STEP and STL files are compared (got {path.suffix or 'no suffix'}): {path}")
    try:
        side = read_mesh(path) if suffix == ".stl" else read_step(path, tolerance)
    except InputError as error:
        raise InputError(f"cannot read {path}: {error}") from None
    except Exception as error:  # the STEP reader and the STL reader raise assorted types for unreadable input
        raise InputError(f"cannot read {path}: {' '.join(str(error).split()) or type(error).__name__}") from None
    area, _ = areas_normals(side["tri"])
    side["tri"] = side["tri"][area > 1e-12]
    if not len(side["tri"]):
        raise InputError(f"cannot read {path}: it holds no surface")
    side["file"] = str(path)
    side["input_file"] = file_record.describe(path)
    return side


def bounds_of(tri):
    points = tri.reshape(-1, 3)
    return points.min(axis=0), points.max(axis=0)


# ---------------------------------------------------------------- distances

def slabs(a, b, c, length, height, spacing):
    """Cut thin triangles across their longest edge a-b into slabs no longer than `spacing`.

    Returns, slab by slab: the triangle it belongs to (a row of the input), a point on it (halfway
    along the slab, halfway up the triangle there), its area, and the farthest any point of it can
    lie from that point.
    """
    count = np.ceil(length / spacing).astype(np.int64)
    which = np.repeat(np.arange(len(a)), count)
    step = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count)
    along = (b - a) / length[:, None]
    foot = np.einsum("ij,ij->i", c - a, along)  # where the apex stands over the longest edge
    up = (c - a) - foot[:, None] * along        # from that edge to the apex
    long, high = length[which], height[which]
    foot = np.clip(foot, 0, length)[which]
    rest = long - foot
    width = long / count[which]
    x0, x1 = step * width, (step + 1) * width
    middle = (x0 + x1) / 2
    with np.errstate(divide="ignore"):  # the apex over an end of the edge: that side's slope is not there
        share = np.minimum(middle / foot, (long - middle) / rest)  # the triangle's height there, as a share of `high`

    def area_up_to(x):
        return np.where(x < foot, x * x / (2 * np.where(foot > 0, foot, 1)),
                        foot / 2 + (rest ** 2 - (long - x) ** 2) / (2 * np.where(rest > 0, rest, 1)))

    points = a[which] + middle[:, None] * along[which] + (share / 2)[:, None] * up[which]
    return which, points, high * (area_up_to(x1) - area_up_to(x0)), np.sqrt((width / 2) ** 2 + high ** 2)


def pieces(tri, spacing):
    """Cut triangles into pieces no longer than `spacing`, with one point on each.

    A triangle is halved at its longest edge until that edge is short enough. One that has become
    thin on the way (lower than a third of the spacing) is cut across into slabs instead: halving
    keeps a sliver's proportions, which gives a cloud of points where a row does. Returns the
    points, the triangle each lies on, the pieces' areas, and the farthest any point of a piece
    lies from the piece's point.
    """
    index = np.arange(len(tri))
    points, owners, areas, reach = [], [], [], 0.0
    while len(tri):
        edges = np.linalg.norm(tri - np.roll(tri, -1, axis=1), axis=2)  # edge k runs from corner k to k + 1
        k = edges.argmax(axis=1)
        row = np.arange(len(tri))
        longest = edges[row, k]
        area = areas_normals(tri)[0]
        short = longest <= spacing
        if short.any():
            centre = tri[short].mean(axis=1)
            points.append(centre)
            owners.append(index[short])
            areas.append(area[short])
            reach = max(reach, float(np.linalg.norm(tri[short] - centre[:, None, :], axis=2).max()))
        a, b, c = tri[row, k], tri[row, (k + 1) % 3], tri[row, (k + 2) % 3]
        height = 2 * area / longest
        thin = ~short & (height <= spacing / 3)
        if thin.any():
            which, centre, size, far = slabs(a[thin], b[thin], c[thin], longest[thin], height[thin], spacing)
            points.append(centre)
            owners.append(index[thin][which])
            areas.append(size)
            reach = max(reach, float(far.max()))
        halve = ~short & ~thin
        a, b, c, index = a[halve], b[halve], c[halve], index[halve]
        middle = (a + b) / 2
        tri = np.concatenate([np.stack([a, middle, c], axis=1), np.stack([middle, b, c], axis=1)])
        index = np.concatenate([index, index])
    return np.concatenate(points), np.concatenate(owners), np.concatenate(areas), reach


def closest_on_triangles(p, a, b, c):
    """Closest point on triangle (a, b, c) to p, row by row (Ericson, Real-Time Collision Detection 5.1.5)."""
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = np.einsum("ij,ij->i", ab, ap), np.einsum("ij,ij->i", ac, ap)
    bp = p - b
    d3, d4 = np.einsum("ij,ij->i", ab, bp), np.einsum("ij,ij->i", ac, bp)
    cp = p - c
    d5, d6 = np.einsum("ij,ij->i", ab, cp), np.einsum("ij,ij->i", ac, cp)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    total = va + vb + vc
    total = np.where(np.abs(total) < 1e-300, 1e-300, total)
    out = a + ab * (vb / total)[:, None] + ac * (vc / total)[:, None]  # inside the face

    def along(part, whole, mask):
        return np.where(mask, part / np.where(mask & (whole != 0), whole, 1), 0)[:, None]

    mask = (va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0)
    out = np.where(mask[:, None], b + (c - b) * along(d4 - d3, (d4 - d3) + (d5 - d6), mask), out)
    mask = (vb <= 0) & (d2 >= 0) & (d6 <= 0)
    out = np.where(mask[:, None], a + ac * along(d2, d2 - d6, mask), out)
    mask = (vc <= 0) & (d1 >= 0) & (d3 <= 0)
    out = np.where(mask[:, None], a + ab * along(d1, d1 - d3, mask), out)
    out = np.where(((d6 >= 0) & (d5 <= d6))[:, None], c, out)
    out = np.where(((d3 >= 0) & (d4 <= d3))[:, None], b, out)
    out = np.where(((d1 <= 0) & (d2 <= 0))[:, None], a, out)
    return out


class Surface:
    """A set of triangles that answers how far a point lies from them, and on which side."""

    def __init__(self, tri, spacing, inward=False):
        self.tri = tri
        self.normal = areas_normals(tri)[1] * (-1.0 if inward else 1.0)
        self.centres, owner, self.areas, self.reach = pieces(tri, spacing)
        self.vertices, first = np.unique(tri.reshape(-1, 3), axis=0, return_index=True)
        # Search points: the pieces' points and every vertex once, each with a triangle it lies on. The
        # vertices make a mesh measured against itself come out at 0.
        self.points = np.vstack([self.centres, self.vertices])
        self.owner = np.concatenate([owner, first // 3])
        self.tree = cKDTree(self.points)
        self.samples = self.points  # the same points are measured to the other surface
        self.weights = np.concatenate([self.areas, np.zeros(len(self.vertices))])

    def _look(self, P, rows, k, best, triangle, nearest):
        """Measure P[rows] to the triangles of their k nearest search points; True where that settles it."""
        k = min(k, len(self.points))
        distance, found = self.tree.query(P[rows], k=k)
        if k == 1:
            distance, found = distance[:, None], found[:, None]
        t = self.owner[found.ravel()]
        q = np.repeat(P[rows], k, axis=0)
        close = closest_on_triangles(q, self.tri[t, 0], self.tri[t, 1], self.tri[t, 2])
        gap = np.linalg.norm(q - close, axis=1).reshape(len(rows), k)
        pick = gap.argmin(axis=1)
        flat = np.arange(len(rows)) * k + pick
        better = gap[np.arange(len(rows)), pick] < best[rows]
        chosen = rows[better]
        best[chosen], triangle[chosen], nearest[chosen] = gap.ravel()[flat[better]], t[flat[better]], close[flat[better]]
        # Every triangle that could be nearer has a search point within best + reach: seen once the k-th is past that.
        return (distance[:, -1] >= best[rows] + self.reach) | (k == len(self.points))

    def distance(self, P, exact_above):
        """(distance, side, approximate) of each point of P.

        side is +1 outside along the nearest triangle's normal and -1 inside. A distance up to
        exact_above is left as an upper bound: it is under the threshold whatever its exact value.
        Above that it is exact unless flagged approximate, which says the true distance is not
        larger and at most `reach` smaller. Only the farthest points are left so, and only when
        there are too many to finish.
        """
        n = len(P)
        best = np.full(n, np.inf)
        triangle = np.zeros(n, dtype=np.int64)
        nearest = np.zeros((n, 3))
        todo, left = np.arange(n), []
        for k in NEIGHBOURS:
            if not len(todo):
                break
            if k in STEP_PAIRS:  # the nearest first: the threshold is where an exact distance matters
                todo = todo[np.argsort(best[todo], kind="stable")]
                afford = STEP_PAIRS[k] // k
                left.append(todo[afford:])
                todo = todo[:afford]
            open_rows = []
            rows_per_batch = max(1, BATCH_PAIRS // k)
            for start in range(0, len(todo), rows_per_batch):
                rows = todo[start:start + rows_per_batch]
                settled = self._look(P, rows, k, best, triangle, nearest)
                open_rows.append(rows[~settled & (best[rows] > exact_above)])
            todo = np.concatenate(open_rows) if open_rows else todo[:0]
        left = np.concatenate(left + [todo])
        left = left[np.argsort(best[left], kind="stable")]
        # Very dense spots, a thread for one: every search point in reach, one point at a time.
        spent = done = 0
        for i in left[:FINISH_POINTS]:
            if spent >= FINISH_PAIRS:
                break
            found = self.tree.query_ball_point(P[i], best[i] + self.reach)
            spent += len(found)
            t = np.unique(self.owner[found])
            q = np.broadcast_to(P[i], (len(t), 3))
            spot = closest_on_triangles(q, self.tri[t, 0], self.tri[t, 1], self.tri[t, 2])
            gap = np.linalg.norm(q - spot, axis=1)
            j = gap.argmin()
            if gap[j] < best[i]:
                best[i], triangle[i], nearest[i] = gap[j], t[j], spot[j]
            done += 1
        approximate = np.zeros(n, dtype=bool)
        approximate[left[done:]] = True
        side = np.where(np.einsum("ij,ij->i", P - nearest, self.normal[triangle]) >= 0, 1.0, -1.0)
        return best, side, approximate


# ---------------------------------------------------------------- regions

def cluster(points, cell):
    """A label per point: points in grid cells that touch, corners included, share one."""
    keys = np.floor(points / cell).astype(np.int64)
    cells, inverse = np.unique(keys, axis=0, return_inverse=True)
    inverse = inverse.ravel()
    lookup = {tuple(c): i for i, c in enumerate(cells.tolist())}
    parent = list(range(len(cells)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    steps = [(a, b, c) for a in (-1, 0, 1) for b in (-1, 0, 1) for c in (-1, 0, 1) if (a, b, c) > (0, 0, 0)]
    for i, (x, y, z) in enumerate(cells.tolist()):
        for a, b, c in steps:
            j = lookup.get((x + a, y + b, z + c))
            if j is not None:
                ra, rb = find(i), find(j)
                if ra != rb:
                    parent[rb] = ra
    return np.array([find(i) for i in range(len(cells))])[inverse]


def in_boxes(points, boxes):
    inside = np.zeros(len(points), dtype=bool)
    for box in boxes:
        low, high = np.minimum(box[:3], box[3:]), np.maximum(box[:3], box[3:])
        inside |= np.all((points >= low) & (points <= high), axis=1)
    return inside


def describe(points, distance, weight, added, after, approximate, sided):
    """One region from its sample points."""
    top = distance.argmax()
    before = ~after

    def estimate(mask):
        """Distance times area, on each surface that saw it, averaged over those surfaces."""
        seen = [float((weight[mask & s] * distance[mask & s]).sum()) for s in (before, after)]
        seen = [v for v in seen if v > 0]
        return sum(seen) / len(seen) if seen else 0.0

    gain, loss = estimate(added), estimate(~added)
    if not gain and not loss:  # only vertices, which carry no area: go by the distances themselves
        gain, loss = float(distance[added].sum()), float(distance[~added].sum())
        volumes = (0.0, 0.0)
    else:
        volumes = (gain, loss)
    if not sided:
        change = "unknown"
    elif gain > SINGLE_SIDED * loss:
        change = "added"
    elif loss > SINGLE_SIDED * gain:
        change = "removed"
    else:
        change = "both"
    rough = bool(approximate[top])
    return {"change": change, "max_mm": r3(distance[top]), "at": vec(points[top], 2),
            "bounds": {"min": vec(points.min(axis=0), 2), "max": vec(points.max(axis=0), 2)},
            "area_before_mm2": round(float(weight[before].sum()), 1),
            "area_after_mm2": round(float(weight[after].sum()), 1),
            "added_mm3_estimate": None if rough or not sided else round(volumes[0], 1),
            "removed_mm3_estimate": None if rough or not sided else round(volumes[1], 1),
            "approximate": rough}


def summary_of(regions):
    return {"regions": len(regions), "max_mm": max((g["max_mm"] for g in regions), default=0.0),
            "area_mm2": round(sum(g["area_after_mm2"] for g in regions), 1)}


def offset_hint(share, low_a, high_a, low_b, high_b, threshold):
    """What a part moved or turned as a whole looks like, when most of the surface differs."""
    if share <= MOVED_SHARE:
        return None
    size_a, size_b = high_a - low_a, high_b - low_b
    slack = 2 * threshold
    if np.all(np.abs(size_a - size_b) < slack) and np.any(np.abs(low_a - low_b) > threshold):
        return {"kind": "translation", "move_after_mm": vec(low_a - low_b)}
    if np.all(np.abs(np.sort(size_a) - np.sort(size_b)) < slack) and np.any(np.abs(size_a - size_b) >= slack):
        return {"kind": "rotation", "size_before_mm": vec(size_a), "size_after_mm": vec(size_b)}
    return {"kind": "different"}


def side_record(side):
    low, high = bounds_of(side["tri"])
    return {"file": side["file"], "input_file": side["input_file"], "source": side["source"], "solid_count": side["solid_count"],
            "triangles": int(len(side["tri"])), "closed": side["closed"], "open_edges": side["open_edges"],
            "bounds": {"min": vec(low), "max": vec(high), "size": vec(high - low)},
            "volume_mm3": None if side["volume_mm3"] is None else r3(side["volume_mm3"])}


def compare(before, after, threshold=THRESHOLD_MM, tolerance=TOLERANCE_MM, expect=(), move_after=(0.0, 0.0, 0.0),
            warnings=()):
    """Compare two sides made by load(); returns the report as a dict."""
    after = dict(after, tri=after["tri"] + np.asarray(move_after, dtype=np.float64))
    low_a, high_a = bounds_of(before["tri"])
    low_b, high_b = bounds_of(after["tri"])
    longest = max(float((high_a - low_a).max()), float((high_b - low_b).max()))
    spacing = min(max(SPACING_FRACTION * longest, SPACING_RANGE_MM[0]), SPACING_RANGE_MM[1])
    cell = 2 * spacing
    surface_a = Surface(before["tri"], spacing, before["inward"])
    surface_b = Surface(after["tri"], spacing, after["inward"])
    # Before-surface points measured to the after shape, and the reverse.
    d_a, side_a, rough_a = surface_b.distance(surface_a.samples, threshold / 2)
    d_b, side_b, rough_b = surface_a.distance(surface_b.samples, threshold / 2)
    points = np.vstack([surface_a.samples, surface_b.samples])
    distance = np.concatenate([d_a, d_b])
    weight = np.concatenate([surface_a.weights, surface_b.weights])
    from_after = np.concatenate([np.zeros(len(d_a), dtype=bool), np.ones(len(d_b), dtype=bool)])
    # Old surface now inside the new shape, or new surface outside the old shape: material was added.
    added = np.concatenate([side_a < 0, side_b > 0])
    rough = np.concatenate([rough_a, rough_b])
    over = distance > threshold + SAME_MM  # a face moved by exactly the threshold is not over it
    sided = before["winding_consistent"] and after["winding_consistent"]

    area_a, area_b = float(surface_a.weights.sum()), float(surface_b.weights.sum())
    changed_a = float(surface_a.weights[d_a > threshold + SAME_MM].sum())
    changed_b = float(surface_b.weights[d_b > threshold + SAME_MM].sum())
    share = max(100 * changed_a / area_a, 100 * changed_b / area_b)
    hint = offset_hint(share, low_a, high_a, low_b, high_b, threshold)

    boxes = [np.asarray(box, dtype=np.float64) for box in expect]
    regions = []
    if over.any():
        P, D, W, A, F, R = points[over], distance[over], weight[over], added[over], from_after[over], rough[over]
        expected = in_boxes(P, boxes) if boxes else np.zeros(len(P), dtype=bool)
        for flag in ((False, True) if boxes else (False,)):
            chosen = expected == flag
            if not chosen.any():
                continue
            label = cluster(P[chosen], cell)
            for name in np.unique(label):
                m = np.nonzero(chosen)[0][label == name]
                region = describe(P[m], D[m], W[m], A[m], F[m], R[m], sided)
                region["expected"] = flag if boxes else None
                regions.append(region)
    regions.sort(key=lambda g: (bool(g["expected"]), -g["max_mm"]))
    for i, region in enumerate(regions, 1):
        region["index"] = i
    regions = [{"index": g["index"], "expected": g["expected"],
                **{k: v for k, v in g.items() if k not in ("index", "expected")}} for g in regions]

    volume_a, volume_b = before["volume_mm3"], after["volume_mm3"]
    known = volume_a is not None and volume_b is not None
    change = volume_b - volume_a if known else None
    exact = before["source"] == "step" and after["source"] == "step"
    largest = float(distance.max())
    notes = list(warnings)
    for name, side in (("before", before), ("after", after)):
        if side["closed"] is False:
            notes.append(f"the {name} mesh is not closed ({side['open_edges']} open edges): its volume is not measured")
        if not side["winding_consistent"]:
            notes.append(f"the {name} mesh's triangles do not face one way: added and removed cannot be told apart")
    if rough.any():
        notes.append(f"{int(rough.sum())} sample points were not measured exactly, too much of the surface being "
                     f"over the threshold: distances from {r3(distance[rough].min())} mm up may be up to "
                     f"{r3(max(surface_a.reach, surface_b.reach))} mm too large, never too small")
    mesh = "mesh" in (before["source"], after["source"])
    doc = {
        "before": side_record(before),
        "after": side_record(after),
        "settings": {"threshold_mm": threshold, "tolerance_mm": tolerance, "sample_spacing_mm": r3(spacing),
                     "region_cell_mm": r3(cell), "move_after_mm": vec(move_after)},
        "identical": largest < SAME_MM and (not known or abs(change) < 1e-6),
        "within_threshold": not regions,
        "max_difference_mm": r3(largest),
        "largest_under_threshold_mm": r3(distance[~over].max()) if (~over).any() else 0.0,
        "volume_change_mm3": {"before": None if volume_a is None else r3(volume_a),
                              "after": None if volume_b is None else r3(volume_b),
                              "change": None if change is None else r3(change), "exact": bool(exact and known)},
        "changed_area_mm2": {"before": round(changed_a, 1), "after": round(changed_b, 1)},
        "changed_area_percent": {"before": round(100 * changed_a / area_a, 2), "after": round(100 * changed_b / area_b, 2)},
        "area_over_mm2": {number(band): round(float(weight[distance > band + SAME_MM].sum()) / 2, 1)
                          for band in (threshold,) + tuple(b for b in BANDS_MM if b > threshold)},
        "regions": regions,
        "expected": None,
        "offset_hint": hint,
        "warnings": notes,
        "not_compared": [text.format(threshold=number(threshold)) for text in NOT_COMPARED]
                        + (["a mesh's own facet error, which is counted as difference"] if mesh else []),
    }
    if boxes:
        doc["expected"] = {"boxes": [vec(box) for box in boxes],
                           "outside": summary_of([g for g in regions if not g["expected"]]),
                           "inside": summary_of([g for g in regions if g["expected"]])}
    doc["exit_code"] = UNEXPECTED if doc["expected"] and doc["expected"]["outside"]["regions"] else 0
    return doc


# ---------------------------------------------------------------- report

def point(values):
    return "(" + ", ".join(f"{v:.2f}" for v in values) + ")"


def area_text(value):
    return f"{value:.1f}" if value < 10 else f"{value:.0f}"


def side_line(name, side, shown=None):
    if side["source"] == "step":
        count = side["solid_count"]
        what = f"STEP, {count} solid{'' if count == 1 else 's'}"
    else:
        state = "closed" if side["closed"] else f"NOT closed: {side['open_edges']} open edges"
        what = f"mesh, {side['triangles']} triangles, {state}"
    return f"{name + ':':<7} {shown or side['file']} ({what})"


def volume_line(volume):
    if volume["change"] is None:
        show = lambda v: "not measured" if v is None else f"{v:.3f}"
        return f"Volume: {show(volume['before'])} -> {show(volume['after'])} mm3 (a mesh that is not closed has none)"
    origin = "" if volume["exact"] else ", from a mesh"
    return f"Volume: {volume['before']:.3f} -> {volume['after']:.3f} mm3 ({volume['change']:+.3f}{origin})"


def region_line(region, estimates):
    low, high = region["bounds"]["min"], region["bounds"]["max"]
    line = (f"  {region['index']:>2}  {region['change']:<8} max {region['max_mm']:.3f} at {point(region['at'])}  "
            + "  ".join(f"{axis} {low[i]:.2f}..{high[i]:.2f}" for i, axis in enumerate("xyz"))
            + f"  area {area_text(region['area_after_mm2'] or region['area_before_mm2'])} mm2")
    gain, loss = region["added_mm3_estimate"], region["removed_mm3_estimate"]
    if estimates and gain is not None:
        parts = ([f"+{gain:.1f}"] if gain >= 0.05 else []) + ([f"-{loss:.1f}"] if loss >= 0.05 else [])
        if parts:
            line += "  about " + " / ".join(parts) + " mm3"
    if region["approximate"]:
        line += "  (max is an upper bound)"
    return line


def hint_text(hint):
    if hint["kind"] == "translation":
        move = " ".join(number(v) for v in hint["move_after_mm"])
        return ("Most of the surface differs and the two parts have the same size: the part looks moved as a whole. "
                f"Try --move-after {move}")
    if hint["kind"] == "rotation":
        size = lambda values: " x ".join(f"{v:.3f}" for v in values)
        return ("Most of the surface differs and the sizes match in another order "
                f"({size(hint['size_before_mm'])} against {size(hint['size_after_mm'])}): the part looks turned. "
                "Export both in one orientation and compare again")
    return ("Most of the surface differs: these may be two different designs, or the files may not share "
            "one coordinate frame (see --move-after)")


def human(doc, shown=(None, None)):
    """The report as text; `shown` is how to name the two files, when not by their full paths."""
    settings = doc["settings"]
    threshold = number(settings["threshold_mm"])
    sources = (doc["before"]["source"], doc["after"]["source"])
    lines = [side_line("before", doc["before"], shown[0]), side_line("after", doc["after"], shown[1])]
    meshed = f"STEP meshed at {number(settings['tolerance_mm'])} mm." if "step" in sources else ""
    lines.append(f"Threshold {threshold} mm" + (f". {MESH_NOTE}" + (f" {meshed}" if meshed else "")
                                                 if "mesh" in sources else f"; {meshed}"))
    if any(settings["move_after_mm"]):
        lines.append("The after file was moved by " + point(settings["move_after_mm"]) + " before comparing.")
    lines += [f"Note: {text}" for text in doc["warnings"]]
    volume = doc["volume_change_mm3"]
    regions = doc["regions"]
    if doc["identical"]:
        lines += [volume_line(volume), "Identical."]
    elif not regions:
        lines.append(volume_line(volume))
        changed = volume["change"] is not None and abs(volume["change"]) >= 0.0005
        lines.append(f"No difference over {threshold} mm (largest {doc['largest_under_threshold_mm']:.3f} mm"
                     + (f"; volume {volume['change']:+.3f} mm3" if changed else "") + ").")
    else:
        lines.append(volume_line(volume))
        share = max(doc["changed_area_percent"].values())
        bands = list(doc["area_over_mm2"].items())
        lines.append(f"Differences over {threshold} mm: {len(regions)} region{'' if len(regions) == 1 else 's'}, "
                     f"largest {doc['max_difference_mm']:.3f} mm; {share:.1f}% of the surface "
                     f"({area_text(bands[0][1])} mm2)")
        further = [(band, area) for band, area in bands[1:] if area >= 0.05]
        if further:
            lines.append("  moved by more than " + "; ".join(f"{band} mm: {area_text(area)} mm2" for band, area in further))
        if doc["offset_hint"]:
            lines.append(hint_text(doc["offset_hint"]))
        estimates = doc["offset_hint"] is None

        def listing(group):
            shown = group[:TEXT_REGIONS]
            out = [region_line(g, estimates) for g in shown]
            rest = group[len(shown):]
            if rest:
                out.append(f"  ... {len(rest)} more, largest {max(g['max_mm'] for g in rest):.3f} mm "
                           "(all of them are in the JSON)")
            return out

        if doc["expected"]:
            outside = [g for g in regions if not g["expected"]]
            inside = [g for g in regions if g["expected"]]
            count = lambda n: f"{n} region{'' if n == 1 else 's'}"
            boxes = len(doc["expected"]["boxes"])
            if outside:
                o = doc["expected"]["outside"]
                lines.append(f"NOT expected: {count(o['regions'])}, largest {o['max_mm']:.3f} mm, "
                             f"{area_text(o['area_mm2'])} mm2")
                lines += listing(outside)
            else:
                lines.append("Nothing differs outside the expected " + ("box." if boxes == 1 else "boxes."))
            i = doc["expected"]["inside"]
            lines.append(f"Expected ({boxes} box{'' if boxes == 1 else 'es'}): {count(i['regions'])}"
                         + (f", largest {i['max_mm']:.3f} mm" if inside else ""))
            lines += listing(inside)
        else:
            lines += listing(regions)
        lines.append(f"Largest difference under the threshold: {doc['largest_under_threshold_mm']:.3f} mm")
    lines.append("Not compared:")
    lines += [f"  {text}" for text in doc["not_compared"]]
    return "\n".join(lines)


# ---------------------------------------------------------------- command line

def withdrawn_note(path):
    """releases.py's reminder when the file lies in a withdrawn release of a model, else None."""
    path = Path(path).resolve()
    for folder in path.parents:
        if folder.name == "releases" and (folder.parent / "model.json").is_file():
            try:
                return releases.input_note(path, folder.parent, releases.model_status(folder.parent))
            except Exception:  # an unreadable model.json is not this tool's to report
                return None
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("before", help="the part before the change: a STEP (.step, .stp) or an STL in mm")
    parser.add_argument("after", help="the part after the change, in the same coordinate frame")
    parser.add_argument("--threshold", type=float, default=THRESHOLD_MM, metavar="MM",
                        help=f"surfaces farther apart than this differ (default {THRESHOLD_MM})")
    parser.add_argument("--tolerance", type=float, default=TOLERANCE_MM, metavar="MM",
                        help=f"chord height a STEP is meshed at, an absolute length (default {TOLERANCE_MM}); "
                             "at most half the threshold")
    parser.add_argument("--expect", type=float, nargs=6, action="append", default=[],
                        metavar=("X0", "Y0", "Z0", "X1", "Y1", "Z1"),
                        help="a box, by two opposite corners, where the change was meant to be; repeatable. "
                             "Differences outside every box are listed apart and make the exit code 4")
    parser.add_argument("--move-after", type=float, nargs=3, default=[0.0, 0.0, 0.0], metavar=("DX", "DY", "DZ"),
                        help="move the after file by this much before comparing, when its origin differs")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    parser.add_argument("--output-json", type=Path, help="also save the report as UTF-8 JSON (replaces the file)")
    args = parser.parse_args(argv)
    if not args.threshold > 0:
        parser.error("--threshold must be greater than 0")
    if not args.tolerance > 0:
        parser.error("--tolerance must be greater than 0")
    if hasattr(sys.stdout, "reconfigure"):  # not when a caller captures the output
        sys.stdout.reconfigure(encoding="utf-8")
    paths = [Path(args.before).resolve(), Path(args.after).resolve()]
    steps = [p for p in paths if p.suffix.lower() in (".step", ".stp")]
    try:
        if steps and args.tolerance > args.threshold / 2 + 1e-12:
            raise InputError(f"--tolerance {number(args.tolerance)} is more than half of --threshold "
                             f"{number(args.threshold)}: the mesh's own error would be reported as difference. "
                             f"Use --tolerance {number(args.threshold / 2)} or less")
        before, after = load(paths[0], args.tolerance), load(paths[1], args.tolerance)
    except InputError as error:
        print(f"compare_shapes: {error}", file=sys.stderr)
        print(exit_line(1), file=sys.stderr)
        return 1
    notes = [note for note in map(withdrawn_note, paths) if note]
    doc = compare(before, after, args.threshold, args.tolerance, args.expect, args.move_after, notes)
    saved = True
    ending = None
    if args.output_json:
        try:
            args.output_json.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError as error:
            saved = False
            doc["exit_code"], ending = 1, NOT_SAVED_TEXT
            failure = f"compare_shapes: the comparison is printed, but its report was not saved: {error}"
    # The text names the files as they were given; the JSON holds their full paths.
    print(json.dumps(doc, indent=2, ensure_ascii=False) if args.json
          else human(doc, (args.before, args.after)) + "\n" + exit_line(doc["exit_code"], ending), flush=True)
    if not saved:  # after the report, which took the time; 1 even when 4 would apply: the caller has no file
        print(failure, file=sys.stderr)
    return doc["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
