"""Проверка полного пути авторизации: ticket действительно проходит через RPC,
а не просто лежит в Config; без подтверждённого формата — честный отказ."""
import unittest

from so2_market.proto import marketplace_message_pb2 as mp
from so2_market.proto import rpc_message_pb2 as rpc
from so2_market.market_client import MarketplaceClient
from so2_market.auth import AuthAdapter, StaticTicketProvider
from so2_market.errors import NotAuthenticatedError, TicketAttachmentNotConfiguredError
from so2_market.tests.helpers import RoutingTransport, make_response


class TestAuthPath(unittest.TestCase):
    def _transport(self):
        t = RoutingTransport()
        t.on("GetPlayerOpenRequests", lambda r: make_response(
            mp.GetPlayerOpenRequestsResponse(openRequests=[mp.OpenRequest(id="o1")])))
        t.on("GetTrades", lambda r: make_response(
            mp.GetTradesResponse(trades=[mp.Trade(id=1, salesPrice=1.0)])))
        return t

    def test_auth_required_method_blocked_without_ticket(self):
        auth = AuthAdapter(StaticTicketProvider(None))
        c = MarketplaceClient(self._transport(), auth=auth)
        # приватный метод без ticket -> блок (не создаём ложной авторизации)
        with self.assertRaises(NotAuthenticatedError):
            c.get_player_open_requests()

    def test_ticket_without_strategy_is_refused(self):
        # ticket есть, но формат передачи не задан -> честный отказ, запрос не уходит
        auth = AuthAdapter(StaticTicketProvider("legal-ticket"))
        t = self._transport()
        c = MarketplaceClient(t, auth=auth)
        with self.assertRaises(TicketAttachmentNotConfiguredError):
            c.get_player_open_requests()
        self.assertEqual(len(t.calls), 0, "запрос не должен был уйти без корректного ticket")

    def test_ticket_flows_into_rpc_with_strategy(self):
        # задаём стратегию (как это сделает интеграция по докам Axlebolt) и
        # проверяем, что ticket РЕАЛЬНО попадает в запрос, а не остаётся в конфиге
        def strategy(req: rpc.RpcRequest, ticket: str) -> rpc.RpcRequest:
            # иллюстративная стратегия: кладём ticket первым параметром как String
            s = rpc.String(value=ticket)
            bv = rpc.BinaryValue(one=s.SerializeToString())
            req.params.insert(0, bv)
            return req

        captured = {}
        t = RoutingTransport()

        def handler(req):
            # сервер видит ticket в params[0]
            s = rpc.String(); s.ParseFromString(req.params[0].one)
            captured["ticket"] = s.value
            return make_response(mp.GetPlayerOpenRequestsResponse(), request_id=req.id)

        t.on("GetPlayerOpenRequests", handler)
        auth = AuthAdapter(StaticTicketProvider("legal-ticket"), attach_strategy=strategy)
        self.assertTrue(auth.can_authorize)
        c = MarketplaceClient(t, auth=auth)
        c.get_player_open_requests()
        self.assertEqual(captured["ticket"], "legal-ticket")

    def test_public_method_allowed_anonymously(self):
        auth = AuthAdapter(StaticTicketProvider(None))
        c = MarketplaceClient(self._transport(), auth=auth)
        trades = c.get_trades([1])  # публичное чтение не требует ticket
        self.assertEqual(trades[0].salesPrice, 1.0)


if __name__ == "__main__":
    unittest.main()
