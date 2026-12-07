"""Measure an exported desk-cable-clip STEP against brief.md's acceptance criteria.

Reads the file itself, not the model, so the numbers describe what is delivered:
    cad run src/measure_step.py releases/r001/desk-cable-clip_r001.step
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

import build123d as bd

MODEL_JSON = Path(__file__).resolve().parent.parent / "model.json"


def measure(step_path):
    shape = bd.import_step(step_path)
    solids = shape.solids()
    bb = shape.bounding_box()
    result = {
        "file": str(step_path),
        "solids": len(solids),
        "bounds_mm": [round(bb.size.X, 3), round(bb.size.Y, 3), round(bb.size.Z, 3)],
        "volume_mm3": round(sum(s.volume for s in solids), 1),
    }

    # Cable seats: cylindrical faces along Y (front to back) that wrap more than half a turn.
    # Edge fillets are also Y cylinders but cover only a quarter turn.
    seats = defaultdict(list)
    for face in shape.faces():
        if face.geom_type != bd.GeomType.CYLINDER:
            continue
        axis = face.axis_of_rotation
        if abs(abs(axis.direction.Y) - 1) > 1e-6:
            continue
        length = face.bounding_box().size.Y
        wrap_deg = face.area / (face.radius * length) * 180 / 3.141592653589793
        if wrap_deg <= 180:
            continue
        key = (round(axis.position.X, 3), round(axis.position.Z, 3))
        seats[key].append(round(face.radius * 2, 3))
    result["seats"] = [
        {"center_x": x, "center_z": z, "diameters": sorted(set(d))}
        for (x, z), d in sorted(seats.items())
    ]
    result["seat_count"] = len(result["seats"])

    # Entry gaps: pairs of planar faces facing each other across X, inside each seat's column.
    walls = []
    for face in shape.faces():
        if face.geom_type != bd.GeomType.PLANE:
            continue
        n = face.normal_at()
        if abs(abs(n.X) - 1) > 1e-6:
            continue
        fb = face.bounding_box()
        walls.append((round(face.center().X, 4), round(n.X), round(fb.min.Z, 3), round(fb.max.Z, 3)))
    gaps = []
    for seat in result["seats"]:
        x = seat["center_x"]
        left = [w for w in walls if w[0] < x and w[0] > x - 5 and w[1] > 0]
        right = [w for w in walls if w[0] > x and w[0] < x + 5 and w[1] < 0]
        if left and right:
            l, r = max(left), min(right)
            gaps.append({"center_x": x, "width": round(r[0] - l[0], 3), "z_from": l[2], "z_to": l[3]})
    result["entry_gaps"] = gaps
    return result


if __name__ == "__main__":
    step = Path(sys.argv[1]).resolve()
    data = measure(step)
    p = json.loads(MODEL_JSON.read_text(encoding="utf-8"))["parameters_mm"]
    data["model_json"] = {k: p[k] for k in ("cable_seat_diameter", "entry_gap_width")}
    print(json.dumps(data, indent=2, ensure_ascii=False))
