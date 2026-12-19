import unittest

from so2_market.proto import marketplace_message_pb2 as mp
from so2_market.market_client import MarketplaceClient
from so2_market.purchase_manager import PurchaseManager
from so2_market.tracker import TransactionTracker, PurchaseState
from so2_market.tests.helpers import RoutingTransport, make_response, make_exception_response


class _Clock:
    """Детерминированное время для тестов таймаута."""
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, dt):
        self.t += dt


class TestPurchaseManager(unittest.TestCase):
    def setUp(self):
        self.t = RoutingTransport()
        self.c = MarketplaceClient(self.t)
        self.tracker = TransactionTracker()

    def _pm(self, auto=True, verify_timeout=5.0):
        return PurchaseManager(self.c, self.tracker, auto_buy_enabled=auto,
                               verify_timeout_s=verify_timeout, poll_interval_s=0.5)

    def test_successful_purchase(self):
        self.t.on("CreatePurchaseRequestBySale",
                  lambda r: make_response(mp.CreatePurchaseRequestBySaleResponse(purchaseRequestId="pr1")))
        self.t.on("GetPlayerClosedRequests",
                  lambda r: make_response(mp.GetPlayerClosedRequestsResponse(
                      closedRequests=[mp.ClosedRequest(id="pr1", reason=1)])))  # SUCCESS_TRANSACTION
        clk = _Clock()
        tx = self._pm().buy("s1", 100, 10.0, now=clk.now, sleep=clk.sleep)
        self.assertEqual(tx.state, PurchaseState.SUCCESS)
        self.assertEqual(tx.closing_reason_name, "SUCCESS_TRANSACTION")

    def test_failed_not_enough_funds(self):
        self.t.on("CreatePurchaseRequestBySale",
                  lambda r: make_response(mp.CreatePurchaseRequestBySaleResponse(purchaseRequestId="pr1")))
        self.t.on("GetPlayerClosedRequests",
                  lambda r: make_response(mp.GetPlayerClosedRequestsResponse(
                      closedRequests=[mp.ClosedRequest(id="pr1", reason=2)])))  # NOT_ENOUGH_FUNDS
        clk = _Clock()
        tx = self._pm().buy("s1", 100, 10.0, now=clk.now, sleep=clk.sleep)
        self.assertEqual(tx.state, PurchaseState.FAILED)
        self.assertEqual(tx.closing_reason_name, "NOT_ENOUGH_FUNDS")

    def test_server_rejects_create(self):
        self.t.on("CreatePurchaseRequestBySale",
                  lambda r: make_exception_response(code=4, params={"e": "gone"}))
        tx = self._pm().buy("s1", 100, 10.0)
        self.assertEqual(tx.state, PurchaseState.ERROR)
        self.assertEqual(tx.error_code, 4)

    def test_unverified_on_timeout(self):
        self.t.on("CreatePurchaseRequestBySale",
                  lambda r: make_response(mp.CreatePurchaseRequestBySaleResponse(purchaseRequestId="pr1")))
        self.t.on("GetPlayerClosedRequests",
                  lambda r: make_response(mp.GetPlayerClosedRequestsResponse(closedRequests=[])))
        clk = _Clock()
        tx = self._pm(verify_timeout=2.0).buy("s1", 100, 10.0, now=clk.now, sleep=clk.sleep)
        self.assertEqual(tx.state, PurchaseState.UNVERIFIED)

    def test_dry_run_does_not_send(self):
        tx = self._pm(auto=False).buy("s1", 100, 10.0)
        self.assertEqual(tx.state, PurchaseState.UNVERIFIED)
        self.assertEqual(len(self.t.calls), 0)  # ничего не отправлено

    def test_event_closes_transaction(self):
        pm = self._pm()
        pm.tracker.open("s1", 100, 10.0)
        pm.tracker.attach_request_id("s1", "pr1")
        closed = mp.ClosedRequest(id="pr1", reason=1)
        tx = pm.on_player_request_closed(closed)
        self.assertIsNotNone(tx)
        self.assertEqual(tx.state, PurchaseState.SUCCESS)


if __name__ == "__main__":
    unittest.main()
