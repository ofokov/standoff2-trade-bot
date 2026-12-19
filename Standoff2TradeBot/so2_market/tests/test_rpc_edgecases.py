"""Крайние случаи RpcConnection: дубли id, ошибка send, битые кадры, закрытие."""
import threading
import time
import unittest

from so2_market.proto import marketplace_message_pb2 as mp
from so2_market.proto import rpc_message_pb2 as rpc
from so2_market import codec
from so2_market.framing import LengthPrefixFraming
from so2_market.net import StreamTransport
from so2_market.connection import RpcConnection
from so2_market.errors import So2MarketError, ConnectionLostError
from so2_market.tests.helpers import make_response


class _SilentStream(StreamTransport):
    """Никогда не отвечает; send можно заставить падать."""
    def __init__(self, fail_send=False):
        self.fail_send = fail_send
        self._closed = False
        self.sent = []
        self._ev = threading.Event()

    def connect(self): self._closed = False
    def send(self, data):
        if self.fail_send:
            raise ConnectionLostError("send упал")
        self.sent.append(data)
    def recv(self, max_bytes=65536):
        self._ev.wait(timeout=0.1)
        return b""
    def close(self): self._closed = True; self._ev.set()
    @property
    def connected(self): return not self._closed


class TestRpcEdgeCases(unittest.TestCase):
    def setUp(self):
        self.framing = LengthPrefixFraming()

    def test_duplicate_request_id_rejected(self):
        stream = _SilentStream()
        conn = RpcConnection(stream, self.framing, default_timeout=0.3)
        conn.connect()
        req = codec.encode_request("MarketplaceRemoteService", "GetTrades", 16,
                                   [mp.GetTradesRequest(itemDefinitionIds=[1])],
                                   request_id="dup-id")
        raw = req.SerializeToString()

        errors = []

        def call():
            try:
                conn.send_rpc(raw, timeout=0.3)
            except So2MarketError as e:
                errors.append(e)

        t1 = threading.Thread(target=call, daemon=True); t1.start()
        time.sleep(0.05)
        with self.assertRaises(So2MarketError):
            conn.send_rpc(raw, timeout=0.3)  # тот же id ещё в pending -> отказ
        t1.join(timeout=2.0)
        conn.close()

    def test_send_error_cleans_pending(self):
        stream = _SilentStream(fail_send=True)
        conn = RpcConnection(stream, self.framing, default_timeout=0.3)
        conn.connect()
        req = codec.encode_request("MarketplaceRemoteService", "GetTrades", 16,
                                   [mp.GetTradesRequest(itemDefinitionIds=[1])])
        with self.assertRaises(ConnectionLostError):
            conn.send_rpc(req.SerializeToString(), timeout=0.3)
        # pending очищен -> тот же id можно использовать снова (нет утечки)
        with conn._pending_lock:
            self.assertEqual(len(conn._pending), 0)
        conn.close()

    def test_corrupted_frame_ignored(self):
        conn = RpcConnection(_SilentStream(), self.framing)
        # битые байты не должны ронять диспетчер
        conn._dispatch(b"\xff\xff\xff not-a-protobuf")
        conn._dispatch(b"")
        # валидное событие после мусора всё ещё разбирается
        seen = []
        conn.on_event = lambda frame: seen.append(frame)
        from so2_market.tests.helpers import make_event
        ev = mp.OnTradeUpdatedEvent(trade=mp.Trade(id=7))
        conn._dispatch(make_event(1, "OnTradeUpdated", ev))
        self.assertEqual(len(seen), 1)

    def test_close_fails_all_futures(self):
        stream = _SilentStream()
        conn = RpcConnection(stream, self.framing, default_timeout=5.0)
        conn.connect()
        req = codec.encode_request("MarketplaceRemoteService", "GetTrades", 16,
                                   [mp.GetTradesRequest(itemDefinitionIds=[1])])
        errors = []

        def call():
            try:
                conn.send_rpc(req.SerializeToString(), timeout=5.0)
            except So2MarketError as e:
                errors.append(e)

        t = threading.Thread(target=call, daemon=True); t.start()
        time.sleep(0.1)
        conn.close()                 # должно провалить ожидающий Future немедленно
        t.join(timeout=2.0)
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()
