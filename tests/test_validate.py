import csv
import json
import os
import unittest
from pathlib import Path

from app.validate import build_record
from app.sql_emitter import lit, emit_unit

ROOT = Path(__file__).resolve().parent.parent
CSV = Path(os.environ.get("PRICE_CSV", ROOT / "tests" / "fixtures" / "price.csv"))
MAPPING = json.loads((ROOT / "app" / "mapping.example.json").read_text(encoding="utf-8"))


@unittest.skipUnless(CSV.exists(), "нет исходного CSV")
class ValidateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(CSV, encoding="utf-8-sig", newline="") as fh:
            cls.rows = list(csv.DictReader(fh))

    def test_first_row(self):
        record, errors = build_record(self.rows[0], MAPPING, {})
        self.assertEqual(errors, [])
        self.assertEqual(record.apartment_number, "1")
        self.assertEqual(record.rooms, 2)
        self.assertAlmostEqual(record.area_total, 87.1)
        self.assertEqual(record.status, "sold")
        self.assertEqual(record.decoration, "none")
        self.assertEqual(len(record.prices), 2)
        cash = next(p for p in record.prices if p.code == "cash")
        self.assertTrue(cash.is_base)
        self.assertGreater(cash.discount_percent, 0)

    def test_legacy_external_id(self):
        record, _ = build_record(self.rows[0], MAPPING, {"1": "LEGACY-1"})
        self.assertEqual(record.external_id, "LEGACY-1")

    def test_generated_external_id(self):
        record, _ = build_record(self.rows[0], MAPPING, {})
        self.assertEqual(record.external_id, "UNIT-0001")

    def test_bad_description_and_area(self):
        row = dict(self.rows[102])  # кв. 103: описание 3244 и жилая+кухня > общей
        record, errors = build_record(row, MAPPING, {})
        self.assertEqual(errors, [])
        joined = " ".join(record.warnings)
        self.assertIn("обрезано", joined)
        self.assertIn("жилая", joined)


class EmitterTest(unittest.TestCase):
    def test_lit(self):
        self.assertEqual(lit(None), "NULL")
        self.assertEqual(lit("О'кей"), "'О''кей'")
        self.assertEqual(lit(True), "true")

    def test_emit_unit_has_upsert(self):
        class Dummy:
            external_id = "X-1"
            apartment_number = "1"
            section = "1"
            floor = 3
            rooms = 2
            area_total = 80.0
            area_living = 20.0
            area_kitchen = 10.0
            area_rooms_raw = None
            area_balcony = None
            area_without_balcony = None
            decoration = "none"
            wc_separate = 0
            wc_combined = 1
            balconies = 0
            loggias = 1
            windows_view = "Во двор"
            is_penthouse = False
            is_free_layout = False
            is_corner = False
            has_guest_wc = False
            is_opposite_lift = False
            redevelopment = None
            layout_type = None
            status = "free"
            description = "Нормальное описание квартиры"
            gift = None
            sale_type = None
            prices = []

        sql = emit_unit(Dummy(), MAPPING, None)
        self.assertIn("ON CONFLICT (external_id)", sql)
        self.assertIn("IS DISTINCT FROM", sql)


if __name__ == "__main__":
    unittest.main()
