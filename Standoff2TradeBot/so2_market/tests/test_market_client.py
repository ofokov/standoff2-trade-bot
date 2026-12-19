import unittest

from so2_market.proto import marketplace_message_pb2 as mp
from so2_market.market_client import MarketplaceClient, MethodId
from so2_market.errors import RpcError
from so2_market.tests.helpers import RoutingTransport, make_response, make_exception_response


class TestMarketClient(unittest.TestCase):
    def setUp(self):
        self.t = RoutingTransport()
        self.c = MarketplaceClient(self.t)

    def _last_method_id(self) -> int:
        return self.t.calls[-1].methodId

    def test_get_marketplace_settings(self):
        settings = mp.MarketplaceSettings(commissionPercent=5.0, currencyId=1, enabled=True)
        self.t.on("GetMarketplaceSettings",
                  lambda r: make_response(mp.GetMarketplaceSettingsResponse(marketplaceSettings=settings)))
        out = self.c.get_marketplace_settings()
        self.assertEqual(out.marketplaceSettings.commissionPercent, 5.0)
        self.assertEqual(self._last_method_id(), MethodId.GET_MARKETPLACE_SETTINGS)

    def test_get_filtered_open_sale_requests(self):
        resp = mp.GetTradeOpenSaleRequestsResponse(openRequests=[
            mp.OpenRequest(id="s1", itemDefinitionId=100, price=10.0, quantity=1),
            mp.OpenRequest(id="s2", itemDefinitionId=100, price=12.5, quantity=1),
        ])
        self.t.on("GetFilteredTradeOpenSaleRequests", lambda r: make_response(resp))
        lots = self.c.get_filtered_open_sale_requests(100, page=0, size=50)
        self.assertEqual([l.id for l in lots], ["s1", "s2"])
        # проверяем, что запрос нёс нужный itemDefinitionId
        sent = mp.GetTradeOpenSaleRequestsRequest()
        sent.ParseFromString(self.t.calls[-1].params[0].one)
        self.assertEqual(sent.id, 100)

    def test_get_trades(self):
        resp = mp.GetTradesResponse(trades=[mp.Trade(id=100, salesPrice=11.0, salesCount=3)])
        self.t.on("GetTrades", lambda r: make_response(resp))
        trades = self.c.get_trades([100])
        self.assertEqual(trades[0].salesPrice, 11.0)

    def test_get_trade(self):
        self.t.on("GetTrade", lambda r: make_response(mp.GetTradeResponse(trade=mp.Trade(id=5))))
        self.assertEqual(self.c.get_trade(5).id, 5)

    def test_get_price_history(self):
        resp = mp.GetPriceHistoryResponse(itemDefinitionId=100, buckets=[
            mp.PriceHistoryBucket(t=1, min=5, max=20, median=10)])
        self.t.on("GetPriceHistory", lambda r: make_response(resp))
        out = self.c.get_price_history(100, range_=1, granularity=2)
        self.assertEqual(out.buckets[0].median, 10)
        self.assertEqual(self._last_method_id(), MethodId.GET_PRICE_HISTORY)

    def test_get_player_open_requests(self):
        resp = mp.GetPlayerOpenRequestsResponse(openRequests=[mp.OpenRequest(id="o1")])
        self.t.on("GetPlayerOpenRequests", lambda r: make_response(resp))
        self.assertEqual(self.c.get_player_open_requests()[0].id, "o1")

    def test_get_player_processing_requests(self):
        resp = mp.GetPlayerProcessingRequestResponse(processingRequests=[
            mp.ProcessingRequest(id="p1")])
        self.t.on("GetPlayerProcessingRequests", lambda r: make_response(resp))
        self.assertEqual(self.c.get_player_processing_requests()[0].id, "p1")

    def test_get_player_closed_requests(self):
        resp = mp.GetPlayerClosedRequestsResponse(closedRequests=[
            mp.ClosedRequest(id="c1", reason=1)])
        self.t.on("GetPlayerClosedRequests", lambda r: make_response(resp))
        out = self.c.get_player_closed_requests()
        self.assertEqual(out[0].reason, 1)

    def test_create_purchase_request_by_sale(self):
        self.t.on("CreatePurchaseRequestBySale",
                  lambda r: make_response(mp.CreatePurchaseRequestBySaleResponse(purchaseRequestId="pr1")))
        self.assertEqual(self.c.create_purchase_request_by_sale("s1"), "pr1")
        self.assertEqual(self._last_method_id(), MethodId.CREATE_PURCHASE_REQUEST_BY_SALE)

    def test_create_purchase_request(self):
        self.t.on("CreatePurchaseRequest",
                  lambda r: make_response(mp.CreatePurchaseRequestResponse(purchaseRequestId="pr2")))
        self.assertEqual(self.c.create_purchase_request(100, 9.0, 1), "pr2")

    def test_create_multiple_sales(self):
        self.t.on("CreateMultipleSales",
                  lambda r: make_response(mp.CreateMultipleSalesResponse(requestIds=["a", "b"])))
        out = self.c.create_multiple_sales([mp.InventoryStackAmount(inventoryItemStackId=1, value=2)],
                                           price=5.0, item_definition_id=100)
        self.assertEqual(out, ["a", "b"])

    def test_cancel_request(self):
        self.t.on("CancelRequest", lambda r: make_response(mp.CancelRequestResponse()))
        self.c.cancel_request("req-1")  # не должно бросать
        sent = mp.CancelRequestRequest()
        sent.ParseFromString(self.t.calls[-1].params[0].one)
        self.assertEqual(sent.requestId, "req-1")

    def test_server_exception_propagates(self):
        self.t.on("CreatePurchaseRequestBySale",
                  lambda r: make_exception_response(code=4, params={"reason": "not_found"}))
        with self.assertRaises(RpcError) as ctx:
            self.c.create_purchase_request_by_sale("gone")
        self.assertEqual(ctx.exception.code, 4)


if __name__ == "__main__":
    unittest.main()
