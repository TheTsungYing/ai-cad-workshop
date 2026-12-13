"""config/print-materials.json holds sourced numbers only: check its shape, not its values."""

from datetime import date
import json
from pathlib import Path
import unittest

PATH = Path(__file__).resolve().parents[1] / "config" / "print-materials.json"
KINDS = ("tensile yield strength", "tensile strength")
DIRECTIONS = ("in_layer", "in_layer_vertical_xz", "across_layers")


class PrintMaterialsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(PATH.read_text(encoding="utf-8"))

    def sources(self):
        for name, material in self.data["materials"].items():
            for source in material["sources"]:
                yield f"{name}: {source.get('product')}", source

    def check_value(self, value, where):
        if value is None:
            return
        self.assertIsInstance(value, list, where)
        self.assertEqual(len(value), 2, where)
        nominal, tolerance = value
        for number in value:
            self.assertIsInstance(number, (int, float), where)
            self.assertNotIsInstance(number, bool, where)
        self.assertGreater(nominal, 0, where)
        self.assertGreaterEqual(tolerance, 0, where)
        self.assertLess(tolerance, nominal, where)

    def test_layout(self):
        self.assertEqual(self.data["format"], 1)
        self.assertEqual(self.data["units"], {"modulus": "MPa", "strength": "MPa", "density": "g/cm3"})
        self.assertTrue({"PLA", "PETG"} <= set(self.data["materials"]))
        for name, material in self.data["materials"].items():
            self.assertTrue(material["sources"], name)
            ratio = material["poisson_ratio"]
            self.assertTrue(ratio is None or 0 < ratio < 0.5, name)

    def test_every_source_says_where_it_was_read_and_when(self):
        for where, source in self.sources():
            with self.subTest(where):
                for key in ("product", "document", "url", "found_via", "checked_on", "method", "specimens"):
                    self.assertTrue(isinstance(source.get(key), str) and source[key].strip(), key)
                self.assertTrue(source["url"].startswith("https://"))
                date.fromisoformat(source["checked_on"])

    def test_values_are_a_nominal_and_a_tolerance_or_null(self):
        for where, source in self.sources():
            with self.subTest(where):
                self.assertGreater(source["density"], 0.5)
                self.assertLess(source["density"], 3)
                self.assertIn(source["strength"]["kind"], KINDS)
                for group in ("modulus", "strength"):
                    self.assertIsNotNone(source[group]["in_layer"], group)
                    self.assertIn("across_layers", source[group])
                    for direction in DIRECTIONS:
                        self.check_value(source[group].get(direction), f"{where} {group}.{direction}")
                # A modulus in GPa, or a strength in the modulus's place, would be far outside these.
                self.assertGreater(source["modulus"]["in_layer"][0], 500)
                self.assertLess(source["strength"]["in_layer"][0], 200)

    def test_what_is_not_known_is_listed(self):
        self.assertTrue(self.data["pending"])
        for entry in self.data["pending"]:
            self.assertTrue(entry["what"].strip() and entry["why"].strip())
            date.fromisoformat(entry["checked_on"])
        unknown = [name for name, material in self.data["materials"].items() if material["poisson_ratio"] is None]
        if unknown:
            self.assertTrue(any("蒲松比" in entry["what"] for entry in self.data["pending"]))


if __name__ == "__main__":
    unittest.main()
