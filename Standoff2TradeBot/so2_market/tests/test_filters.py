import unittest

from so2_market.proto import marketplace_message_pb2 as mp
from so2_market.proto import inventory_message_pb2 as inv
from so2_market.bot import ItemAnalyzer, StickerFilter, PriceFilter, AnalyzedLot


class TestItemAnalyzer(unittest.TestCase):
    def test_basic_fields(self):
        req = mp.OpenRequest(id="s1", itemDefinitionId=100, price=12.5, quantity=2)
        lot = ItemAnalyzer().analyze(req)
        self.assertEqual(lot.sale_id, "s1")
        self.assertEqual(lot.item_definition_id, 100)
        self.assertEqual(lot.price, 12.5)
        self.assertEqual(lot.quantity, 2)
        self.assertIsNone(lot.sticker_count)  # ключ наклеек не задан -> неизвестно

    def test_sticker_from_modifications(self):
        req = mp.OpenRequest(id="s1", itemDefinitionId=100, price=10.0)
        req.modifications["stickerCount"].intValue = 3
        lot = ItemAnalyzer(sticker_modification_key="stickerCount").analyze(req)
        self.assertEqual(lot.sticker_count, 3)


class TestStickerFilter(unittest.TestCase):
    def _lot(self, sc):
        return AnalyzedLot("s", 100, 10.0, 1, sc, None)

    def test_in_range(self):
        f = StickerFilter(1, 4)
        self.assertTrue(f.passes(self._lot(2)))
        self.assertFalse(f.passes(self._lot(0)))

    def test_unknown_not_rejected_by_default(self):
        self.assertTrue(StickerFilter(1, 4).passes(self._lot(None)))

    def test_unknown_rejected_when_strict(self):
        self.assertFalse(StickerFilter(1, 4, reject_unknown=True).passes(self._lot(None)))


class TestPriceFilter(unittest.TestCase):
    def _lot(self, price):
        return AnalyzedLot("s", 100, price, 1, None, None)

    def test_max_price(self):
        f = PriceFilter(max_price=10.0)
        self.assertTrue(f.passes(self._lot(9.0)))
        self.assertFalse(f.passes(self._lot(11.0)))

    def test_min_price(self):
        f = PriceFilter(max_price=0.0, min_price=5.0)
        self.assertFalse(f.passes(self._lot(4.0)))
        self.assertTrue(f.passes(self._lot(6.0)))

    def test_profit_margin_requires_market_price(self):
        f = PriceFilter(max_price=0.0, profit_margin_percent=20.0)
        # рыночная 100, порог = 80; лот 70 выгоден, 90 — нет
        self.assertTrue(f.passes(self._lot(70.0), market_price=100.0))
        self.assertFalse(f.passes(self._lot(90.0), market_price=100.0))
        # без рыночной цены выгодность подтвердить нельзя
        self.assertFalse(f.passes(self._lot(70.0), market_price=None))


if __name__ == "__main__":
    unittest.main()
