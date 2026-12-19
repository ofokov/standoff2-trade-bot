import threading
import time
import unittest

from so2_market.proto import marketplace_message_pb2 as mp
from so2_market.proto import rpc_message_pb2 as rpc
from so2_market.framing import LengthPrefixFraming
from so2_market.net import LoopbackStreamTransport
from so2_market.connection import RpcConnection
from so2_market.market_client import MarketplaceClient
from so2_market.tests.helpers import make_response, make_event


class FakeServer:
    """Фейковый сервер поверх loopback-потока: читает RpcRequest, отвечает
    ResponseMessage с тем же id. Это НЕ настоящий маркет — проверка механики
    постоянного соединения и корреляции."""

    def __init__(self, stream, framing, responder):
        self.stream = stream
        self.framing = framing
        self.responder = responder
        self.buffer = bytearray()
        self._run = True
        self.t = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self.t.start()

    def stop(self):
        self._run = False
        self.stream.close()

    def push_event(self, frame_bytes):
        self.stream.send(self.framing.encode(frame_bytes))

    def _loop(self):
        while self._run:
            chunk = self.stream.recv()
            if not chunk:
                if not self.stream.connected:
                    return
                continue
            self.buffer.extend(chunk)
            for frame in self.framing.extract(self.buffer):
                req = rpc.RpcRequest()
                req.ParseFromString(frame)
                resp_frame = self.responder(req)
                if resp_frame is not None:
                    self.stream.send(self.framing.encode(resp_frame))


class TestRpcConnection(unittest.TestCase):
    def setUp(self):
        self.framing = LengthPrefixFraming()
        self.cli_stream, self.srv_stream = LoopbackStreamTransport.pair()

    def _make_server(self, responder):
        srv = FakeServer(self.srv_stream, self.framing, responder)
        srv.start()
        return srv

    def test_request_response_correlation(self):
        def responder(req):
            # отвечаем по methodName, сохраняя req.id для корреляции
            if req.methodName == "GetTrades":
                body = mp.GetTradesResponse(trades=[mp.Trade(id=100, salesPrice=12.0)])
                return make_response(body, request_id=req.id)
            if req.methodName == "GetMarketplaceSettings":
                body = mp.GetMarketplaceSettingsResponse(
                    marketplaceSettings=mp.MarketplaceSettings(commissionPercent=7.0))
                return make_response(body, request_id=req.id)
            return make_response(None, request_id=req.id)

        srv = self._make_server(responder)
        conn = RpcConnection(self.cli_stream, self.framing)
        conn.connect()
        client = MarketplaceClient(conn)
        try:
            trades = client.get_trades([100])
            self.assertEqual(trades[0].salesPrice, 12.0)
            settings = client.get_marketplace_settings()
            self.assertEqual(settings.marketplaceSettings.commissionPercent, 7.0)
        finally:
            conn.close()
            srv.stop()

    def test_event_dispatch(self):
        received = []
        ev = threading.Event()

        def responder(req):
            return make_response(None, request_id=req.id)

        srv = self._make_server(responder)

        def on_event(frame):
            client = MarketplaceClient(conn)
            parsed = client.parse_event(frame)
            received.append(parsed)
            ev.set()

        conn = RpcConnection(self.cli_stream, self.framing, on_event=on_event)
        conn.connect()
        try:
            # сервер шлёт push-событие OnPlayerRequestClosed (eventId=4)
            closed = mp.OnPlayerRequestClosedEvent(
                request=mp.ClosedRequest(id="pr1", reason=1))
            srv.push_event(make_event(4, "OnPlayerRequestClosed", closed))
            self.assertTrue(ev.wait(timeout=3.0), "событие не получено")
            name, event_id, payload = received[0]
            self.assertEqual(event_id, 4)
            self.assertEqual(payload.request.id, "pr1")
            self.assertEqual(payload.request.reason, 1)
        finally:
            conn.close()
            srv.stop()

    def test_timeout_when_no_response(self):
        def responder(req):
            return None  # сервер молчит

        srv = self._make_server(responder)
        conn = RpcConnection(self.cli_stream, self.framing, default_timeout=1.0)
        conn.connect()
        client = MarketplaceClient(conn)
        try:
            from so2_market.errors import So2MarketError
            with self.assertRaises(So2MarketError):
                client.get_trades([1])  # уйдёт в таймаут
        finally:
            conn.close()
            srv.stop()


if __name__ == "__main__":
    unittest.main()
