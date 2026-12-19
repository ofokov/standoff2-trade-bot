"""Тесты устойчивости: обнаружение закрытия сокета, reconnect, провал pending,
отсутствие авто-переотправки покупок (UNVERIFIED)."""
import socket
import threading
import time
import unittest

from so2_market.proto import marketplace_message_pb2 as mp
from so2_market.proto import rpc_message_pb2 as rpc
from so2_market.framing import LengthPrefixFraming
from so2_market.net import TcpStreamTransport, StreamTransport
from so2_market.connection import RpcConnection
from so2_market.market_client import MarketplaceClient
from so2_market.purchase_manager import PurchaseManager
from so2_market.tracker import TransactionTracker, PurchaseState
from so2_market.errors import ConnectionLostError, So2MarketError
from so2_market.tests.helpers import RoutingTransport, make_response


# ---------- 3. SOCKET STATE: закрытие сервером завершает reader ----------

class TestSocketCloseDetection(unittest.TestCase):
    def test_server_close_ends_reader_no_busyloop(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def accept_then_close():
            conn, _ = srv.accept()
            conn.close()  # сразу закрываем -> клиент должен обнаружить EOF

        th = threading.Thread(target=accept_then_close, daemon=True)
        th.start()

        stream = TcpStreamTransport("127.0.0.1", port, timeout=2.0)
        conn = RpcConnection(stream, LengthPrefixFraming(), auto_reconnect=False)
        conn.connect()
        # ждём, пока reader обнаружит закрытие и завершится
        deadline = time.monotonic() + 3.0
        while conn._reader.is_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(conn._reader.is_alive(), "reader не завершился при закрытии сокета")
        self.assertFalse(stream.connected)
        conn.close()
        srv.close()


# ---------- управляемый поток для reconnect ----------

class ControllableStream(StreamTransport):
    """Поток с управляемым разрывом и встроенным «эхо-сервером» ответов."""
    def __init__(self, framing):
        self.framing = framing
        self._inbound = []
        self._cv = threading.Condition()
        self._closed = False
        self._drop_once = False
        self.reconnects = 0
        self.responder = None  # callable(RpcRequest) -> response_bytes | None

    def connect(self): self._closed = False

    def reconnect(self):
        self.reconnects += 1
        self._closed = False

    def drop(self):
        with self._cv:
            self._drop_once = True
            self._cv.notify_all()

    def send(self, data: bytes) -> None:
        if self._closed:
            raise ConnectionLostError("send на закрытом потоке")
        for frame in self.framing.extract(bytearray(data)):
            req = rpc.RpcRequest(); req.ParseFromString(frame)
            if self.responder:
                resp = self.responder(req)
                if resp is not None:
                    with self._cv:
                        self._inbound.append(self.framing.encode(resp))
                        self._cv.notify_all()

    def recv(self, max_bytes: int = 65536) -> bytes:
        with self._cv:
            if self._drop_once:
                self._drop_once = False
                raise ConnectionLostError("симуляция разрыва")
            if not self._inbound:
                self._cv.wait(timeout=0.2)
            if self._drop_once:
                self._drop_once = False
                raise ConnectionLostError("симуляция разрыва")
            if self._inbound:
                return self._inbound.pop(0)
            return b""

    def close(self):
        self._closed = True
        with self._cv:
            self._cv.notify_all()

    @property
    def connected(self): return not self._closed


class TestReconnect(unittest.TestCase):
    def setUp(self):
        self.framing = LengthPrefixFraming()

    def test_pending_fails_on_disconnect(self):
        stream = ControllableStream(self.framing)
        stream.responder = lambda req: None  # сервер не отвечает
        conn = RpcConnection(stream, self.framing, auto_reconnect=False, default_timeout=5.0)
        conn.connect()
        client = MarketplaceClient(conn)
        result = {}

        def do_call():
            try:
                client.get_trades([1])
            except So2MarketError as e:
                result["err"] = e

        th = threading.Thread(target=do_call, daemon=True)
        th.start()
        time.sleep(0.2)
        stream.drop()                 # обрыв во время ожидания ответа
        th.join(timeout=3.0)
        self.assertIn("err", result, "ожидающий запрос должен был провалиться при обрыве")

    def test_auto_reconnect_then_call_succeeds(self):
        stream = ControllableStream(self.framing)
        stream.responder = lambda req: make_response(
            mp.GetTradesResponse(trades=[mp.Trade(id=1, salesPrice=5.0)]), request_id=req.id)
        conn = RpcConnection(stream, self.framing, auto_reconnect=True, default_timeout=5.0)
        conn.connect()
        client = MarketplaceClient(conn)

        stream.drop()                 # провоцируем разрыв
        time.sleep(0.3)               # читатель должен восстановиться
        self.assertGreaterEqual(stream.reconnects, 1, "reconnect не произошёл")
        trades = client.get_trades([1])  # после восстановления вызов работает
        self.assertEqual(trades[0].salesPrice, 5.0)
        conn.close()


# ---------- 2. Покупка при обрыве: UNVERIFIED, без авто-переотправки ----------

class TestPurchaseOnConnectionLoss(unittest.TestCase):
    def test_connection_loss_marks_unverified_no_resend(self):
        t = RoutingTransport()
        calls = {"buy": 0}

        def on_buy(r):
            calls["buy"] += 1
            raise ConnectionLostError("обрыв при отправке заявки")

        t.on("CreatePurchaseRequestBySale", on_buy)
        t.on("GetPlayerClosedRequests", lambda r: make_response(
            mp.GetPlayerClosedRequestsResponse(closedRequests=[])))  # результат неизвестен
        c = MarketplaceClient(t)
        tr = TransactionTracker()
        pm = PurchaseManager(c, tr, auto_buy_enabled=True, verify_timeout_s=0.3, poll_interval_s=0.1)
        tx = pm.buy("s1", 100, 8.0)
        self.assertEqual(tx.state, PurchaseState.UNVERIFIED)
        self.assertEqual(calls["buy"], 1, "заявка на покупку НЕ должна переотправляться")

    def test_connection_loss_but_server_did_accept(self):
        # обрыв при отправке, но заявка на сервере прошла -> находим по sale_id
        t = RoutingTransport()

        def on_buy(r):
            raise ConnectionLostError("обрыв, но сервер мог принять")

        t.on("CreatePurchaseRequestBySale", on_buy)
        t.on("GetPlayerClosedRequests", lambda r: make_response(
            mp.GetPlayerClosedRequestsResponse(closedRequests=[
                mp.ClosedRequest(id="pr9", originId="s1", reason=1)])))  # SUCCESS по sale_id
        c = MarketplaceClient(t)
        tr = TransactionTracker()
        pm = PurchaseManager(c, tr, auto_buy_enabled=True, verify_timeout_s=1.0, poll_interval_s=0.1)
        tx = pm.buy("s1", 100, 8.0)
        self.assertEqual(tx.state, PurchaseState.SUCCESS)
        self.assertEqual(tx.closing_reason_name, "SUCCESS_TRANSACTION")


if __name__ == "__main__":
    unittest.main()
