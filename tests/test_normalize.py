import unittest

from app import normalize as nz


class NormalizeTest(unittest.TestCase):
    def test_money(self):
        self.assertEqual(nz.parse_money("12 999 675₽"), 12999675)
        self.assertEqual(nz.parse_money("149\u00a0250₽"), 149250)
        self.assertEqual(nz.parse_money("0₽"), 0)
        self.assertIsNone(nz.parse_money(""))
        self.assertIsNone(nz.parse_money("нет"))

    def test_decimal(self):
        self.assertEqual(nz.parse_decimal("87,1"), 87.1)
        self.assertEqual(nz.parse_decimal("3,3"), 3.3)

    def test_int(self):
        self.assertEqual(nz.parse_int("12"), 12)
        self.assertIsNone(nz.parse_int("Терраса"))

    def test_flag(self):
        self.assertTrue(nz.parse_flag("Да "))
        self.assertTrue(nz.parse_flag("да"))
        self.assertFalse(nz.parse_flag("Нет"))
        self.assertIsNone(nz.parse_flag(""))

    def test_clean_text(self):
        self.assertEqual(nz.clean_text("  Во двор \u00a0"), "Во двор")
        self.assertIsNone(nz.clean_text("   "))

    def test_mapped(self):
        mapping = {"В продаже": "free", "2 очередь": "second_phase"}
        self.assertEqual(nz.mapped("в продаже", mapping), "free")
        self.assertEqual(nz.mapped("2 очередь", mapping), "second_phase")
        self.assertEqual(nz.mapped("Неизвестно", mapping), "Неизвестно")

    def test_split_multi(self):
        self.assertEqual(nz.split_multi("a,Описание;b,Ещё"), ["a", "b"])


if __name__ == "__main__":
    unittest.main()
