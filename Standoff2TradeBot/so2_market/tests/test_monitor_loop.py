"""Непрерывный мониторинг: остановка по событию и по лимиту покупок."""
import threading
import time
import unittest

from so2_market.proto import marketplace_message_pb2 as mp
from so2_market.market_client import MarketplaceClient
from so2_market.purchase_manager import PurchaseManager
from so2_market.tracker import TransactionTracker
from so2_market.config import Config
from so2_market.bot import MarketMonitor
from so2_market.tests.helpers import RoutingTransport, make_response


class TestMonitorLoop(unittest.TestCase):
    def _monitor(self, auto, max_purchases, check_delay_ms=10):
        t = RoutingTransport()
        t.on("GetFilteredTradeOpenSaleRequests", lambda r: make_response(
            mp.GetTradeOpenSaleRequestsResponse(openRequests=[
                mp.OpenRequest(id="s1", itemDefinitionId=100, price=5.0, quantity=1)])))
        t.on("CreatePurchaseRequestBySale", lambda r: make_response(
            mp.CreatePurchaseRequestBySaleResponse(purchaseRequestId="pr1")))
        t.on("GetPlayerClosedRequests", lambda r: make_response(
            mp.GetPlayerClosedRequestsResponse(closedRequests=[mp.ClosedRequest(id="pr1", reason=1)])))
        c = MarketplaceClient(t)
        tr = TransactionTracker()
        pm = PurchaseManager(c, tr, auto_buy_enabled=auto, verify_timeout_s=0.5, poll_interval_s=0.05)
        cfg = Config(item_ids=[100], max_price=10.0, auto_buy_enabled=auto,
                     max_purchases=max_purchases, check_delay_ms=check_delay_ms)
        return MarketMonitor(c, cfg, pm), tr

    def test_stops_on_event(self):
        mon, tr = self._monitor(auto=False, max_purchases=0)  # без покупок -> не остановится сам
        stop = threading.Event()
        th = threading.Thread(target=lambda: mon.run(stop), daemon=True)
        th.start()
        time.sleep(0.2)
        stop.set()
        th.join(timeout=2.0)
        self.assertFalse(th.is_alive(), "мониторинг не остановился по событию")

    def test_stops_on_purchase_limit(self):
        mon, tr = self._monitor(auto=True, max_purchases=1)
        stop = threading.Event()
        # лимит 1 -> после покупки s1 цикл завершается сам
        mon.run(stop, sleep=lambda s: None)
        self.assertEqual(mon.purchases_made, 1)
        self.assertTrue(mon.purchase_limit_reached)

    def test_scan_resilient_to_exception(self):
        # если проход бросает исключение, цикл не падает, а продолжает до stop
        mon, tr = self._monitor(auto=False, max_purchases=0)
        calls = {"n": 0}
        orig = mon.scan_once

        def boom():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("временный сбой")
            return orig()

        mon.scan_once = boom
        stop = threading.Event()
        th = threading.Thread(target=lambda: mon.run(stop), daemon=True)
        th.start()
        time.sleep(0.2)
        stop.set()
        th.join(timeout=2.0)
        self.assertGreaterEqual(calls["n"], 2, "цикл должен был продолжиться после сбоя")


if __name__ == "__main__":
    unittest.main()
