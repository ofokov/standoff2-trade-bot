"""Защита от повторной покупки и корректность при повторных проходах."""
import unittest

from so2_market.proto import marketplace_message_pb2 as mp
from so2_market.market_client import MarketplaceClient
from so2_market.purchase_manager import PurchaseManager
from so2_market.tracker import TransactionTracker
from so2_market.config import Config
from so2_market.bot import MarketMonitor
from so2_market.tests.helpers import RoutingTransport, make_response


class TestAntiDoubleBuy(unittest.TestCase):
    def _env(self, auto=True, max_purchases=5):
        t = RoutingTransport()
        buy_calls = {"n": 0}

        def on_buy(r):
            buy_calls["n"] += 1
            return make_response(mp.CreatePurchaseRequestBySaleResponse(purchaseRequestId="pr1"))

        t.on("GetFilteredTradeOpenSaleRequests", lambda r: make_response(
            mp.GetTradeOpenSaleRequestsResponse(openRequests=[
                mp.OpenRequest(id="s1", itemDefinitionId=100, price=5.0, quantity=1)])))
        t.on("CreatePurchaseRequestBySale", on_buy)
        t.on("GetPlayerClosedRequests", lambda r: make_response(
            mp.GetPlayerClosedRequestsResponse(closedRequests=[mp.ClosedRequest(id="pr1", reason=1)])))
        c = MarketplaceClient(t)
        tr = TransactionTracker()
        pm = PurchaseManager(c, tr, auto_buy_enabled=auto, verify_timeout_s=1, poll_interval_s=0.05)
        cfg = Config(item_ids=[100], max_price=10.0, auto_buy_enabled=auto, max_purchases=max_purchases)
        mon = MarketMonitor(c, cfg, pm)
        return mon, tr, buy_calls

    def test_same_lot_bought_once_across_scans(self):
        mon, tr, buy_calls = self._env()
        mon.scan_once()
        mon.scan_once()   # второй проход: лот уже куплен
        mon.scan_once()
        self.assertEqual(buy_calls["n"], 1, "лот куплен более одного раза")
        self.assertEqual(tr.success_count, 1)

    def test_seen_prevents_reanalysis(self):
        mon, tr, _ = self._env()
        first = mon.scan_item(100)
        second = mon.scan_item(100)
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 0, "лот не должен повторно попадать в выдачу")

    def test_max_purchases_limit(self):
        # два разных лота, лимит 1 -> только одна покупка
        t = RoutingTransport()
        t.on("GetFilteredTradeOpenSaleRequests", lambda r: make_response(
            mp.GetTradeOpenSaleRequestsResponse(openRequests=[
                mp.OpenRequest(id="s1", itemDefinitionId=100, price=5.0, quantity=1),
                mp.OpenRequest(id="s2", itemDefinitionId=100, price=6.0, quantity=1)])))
        t.on("CreatePurchaseRequestBySale", lambda r: make_response(
            mp.CreatePurchaseRequestBySaleResponse(purchaseRequestId="pr1")))
        t.on("GetPlayerClosedRequests", lambda r: make_response(
            mp.GetPlayerClosedRequestsResponse(closedRequests=[mp.ClosedRequest(id="pr1", reason=1)])))
        c = MarketplaceClient(t)
        tr = TransactionTracker()
        pm = PurchaseManager(c, tr, auto_buy_enabled=True, verify_timeout_s=1, poll_interval_s=0.05)
        cfg = Config(item_ids=[100], max_price=10.0, auto_buy_enabled=True, max_purchases=1)
        mon = MarketMonitor(c, cfg, pm)
        mon.scan_once()
        self.assertEqual(mon.purchases_made, 1)


if __name__ == "__main__":
    unittest.main()
