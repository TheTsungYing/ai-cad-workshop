"""CAD fixture used by check_setup.py --smoke. Run inside the text-to-cad runtime."""

import math
from pathlib import Path
import sys

import build123d as bd
from cad import model


@model
def setup_plate():
    return bd.Box(30, 20, 4) - bd.Cylinder(3, 6)


def verify(path):
    plate = bd.import_step(path)
    solids = plate.solids()
    bores = plate.faces().filter_by(bd.GeomType.CYLINDER)
    if len(solids) != 1 or not plate.is_valid or len(bores) != 1:
        raise ValueError("Expected one valid solid and one cylindrical bore")
    size = plate.bounding_box().size
    bore = bores[0]
    diameter = 2 * bore.radius
    expected_volume = (30 * 20 - math.pi * 3**2) * 4
    measured = (size.X, size.Y, size.Z, diameter, bore.bounding_box().size.Z, plate.volume)
    for value, expected in zip(measured, (30, 20, 4, 6, 4, expected_volume)):
        if not math.isclose(value, expected, abs_tol=0.001):
            raise ValueError(f"STEP measurement differs: got {value}, expected {expected}")
    print(f"STEP OK: {size.X:.3f} x {size.Y:.3f} x {size.Z:.3f} mm, "
          f"through bore {diameter:.3f} mm, {len(solids)} solid", flush=True)


if __name__ == "__main__":
    output = Path(sys.argv[1]).resolve()
    model.export(setup_plate(), output)
    verify(output)
