import os
import tempfile
import unittest

from so2_market.config import ConfigManager, Config


class TestConfig(unittest.TestCase):
    def test_roundtrip_and_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "cfg.json")
            cm = ConfigManager(Config(min_stickers=2, max_stickers=4, max_price=50.0,
                                      item_ids=[100, 101], auto_buy_enabled=False))
            cm.save(path)
            cm2 = ConfigManager()
            cfg = cm2.load(path)
            self.assertEqual(cfg.min_stickers, 2)
            self.assertEqual(cfg.item_ids, [100, 101])
            self.assertEqual(cfg.max_price, 50.0)

    def test_creates_default_when_missing(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "missing.json")
            cfg = ConfigManager().load(path)
            self.assertTrue(os.path.exists(path))
            self.assertEqual(cfg.min_stickers, 1)

    def test_normalize_clamps(self):
        cfg = Config(min_stickers=9, max_stickers=0).normalized()
        self.assertEqual(cfg.min_stickers, 4)
        self.assertEqual(cfg.max_stickers, 4)

    def test_validate_warns_autobuy_without_access(self):
        cm = ConfigManager(Config(auto_buy_enabled=True, max_price=10.0))
        notes = cm.validate()
        self.assertTrue(any("api_endpoint" in n for n in notes))

    def test_unknown_keys_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "cfg.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"min_stickers": 3, "bogus_field": 123}')
            cfg = ConfigManager().load(path)
            self.assertEqual(cfg.min_stickers, 3)
            self.assertFalse(hasattr(cfg, "bogus_field"))


if __name__ == "__main__":
    unittest.main()
