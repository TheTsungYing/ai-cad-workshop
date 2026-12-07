"""桌邊集線座 desk-cable-clip: a desk-top block with three press-in cable seats.

Printed flat side down (Z up, the underside on the bed), FDM, PLA or PETG, no supports.
Every dimension comes from ../model.json `parameters_mm`; the seat count from `counts`.

Check: cad model dfm "$ID" --process printing --technology fdm --nozzle 0.4 --build-volume 256x256x256 --material pla
"""

import json
import math
from pathlib import Path

import build123d as bd
from cad import model

MODEL_JSON = Path(__file__).resolve().parent.parent / "model.json"


def load_settings():
    return json.loads(MODEL_JSON.read_text(encoding="utf-8"))


def seat_x_positions(count, pitch):
    return [(i - (count - 1) / 2) * pitch for i in range(count)]


def clip_body(p, seat_count):
    length, depth, height = p["body_length"], p["body_depth"], p["body_height"]
    seat_d = p["cable_seat_diameter"]
    seat_r = seat_d / 2
    gap = p["entry_gap_width"]
    lead = p["entry_lead_in_depth"]
    seat_z = p["seat_floor_thickness"] + seat_r

    # Design rules the parameters must keep.
    assert seat_d > p["cable_max_diameter"], "seat must clear the largest cable"
    assert gap < seat_d, "entry gap must be narrower than the seat"
    gap_meets_seat_z = seat_z + math.sqrt(seat_r**2 - (gap / 2) ** 2)
    neck = (height - lead) - gap_meets_seat_z
    assert neck >= 1.5, f"entry neck {neck:.2f} mm is too short to hold a cable"
    xs = seat_x_positions(seat_count, p["cable_seat_pitch"])
    end_wall = length / 2 - (max(xs) + seat_r + lead)
    assert end_wall >= 3, f"end wall {end_wall:.2f} mm is too thin"

    # Outer block, flat underside on z = 0, hand-touched edges rounded.
    body = bd.Box(length, depth, height, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    body = bd.fillet(body.edges().filter_by(bd.Axis.Z), p["vertical_corner_radius"])
    body = bd.fillet(body.faces().sort_by(bd.Axis.Z)[-1].edges(), p["top_edge_fillet_radius"])
    body = bd.chamfer(body.faces().sort_by(bd.Axis.Z)[0].edges(), p["bottom_edge_chamfer"])

    through = depth + 2
    chamfer = p["seat_end_chamfer"]
    for x in xs:
        # Cable seat: a round channel running front to back (along Y).
        seat = bd.Cylinder(seat_r, through, rotation=(90, 0, 0)).moved(bd.Location((x, 0, seat_z)))
        # Entry gap from the seat up through the top, with a 45 degree lead-in funnel.
        profile = bd.Polygon(
            (x - gap / 2, seat_z),
            (x + gap / 2, seat_z),
            (x + gap / 2, height - lead),
            (x + gap / 2 + lead + 1, height + 1),
            (x - gap / 2 - lead - 1, height + 1),
            (x - gap / 2, height - lead),
            align=None,
        )
        slot = bd.extrude(bd.Plane.XZ * profile, amount=through / 2, both=True)
        body = body - seat - slot
        # Small chamfers where the cable leaves the seat at the front and back faces.
        for sign in (1, -1):
            cone = bd.Cone(
                seat_r + chamfer + 0.5, seat_r - 0.5, chamfer + 1.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
            )
            # Cone's wide end sits 0.5 mm outside the face, narrowing inward.
            rot = (-90, 0, 0) if sign > 0 else (90, 0, 0)
            cone = cone.moved(bd.Location((x, sign * (depth / 2 + 0.5), seat_z), rot))
            body = body - cone

    return body


@model
def clip():
    settings = load_settings()
    p = settings["parameters_mm"]
    seat_count = settings["counts"]["cable_seat_count"]
    body = clip_body(p, seat_count)
    body.label = "clip"
    body.color = "#4a6fa5"

    solids = body.solids()
    assert len(solids) == 1, f"expected one solid, got {len(solids)}"
    bb = body.bounding_box()
    for got, want, name in (
        (bb.size.X, p["body_length"], "length"),
        (bb.size.Y, p["body_depth"], "depth"),
        (bb.size.Z, p["body_height"], "height"),
    ):
        assert abs(got - want) < 1e-3, f"{name} {got:.3f} != {want}"
    assert bb.size.X <= 70 and bb.size.Y <= 25 and bb.size.Z <= 20, "outside the brief's envelope"
    return body


if __name__ == "__main__":
    clip()
