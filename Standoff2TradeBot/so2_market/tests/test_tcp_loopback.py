"""Проверка РЕАЛЬНОГО сетевого кода на локальном сокете (127.0.0.1).

Это настоящие сокеты (modуль socket), а НЕ маркет Standoff 2. Тест доказывает, что
TcpStreamTransport + RpcConnection реально открывают соединение, кадрируют и
обмениваются protobuf-сообщениями по сети на loopback. Эндпоинт/TLS/фрейминг
настоящего сервера должны прийти из официального доступа.
"""
import socket
import threading
import unittest

from so2_market.proto import marketplace_message_pb2 as mp
from so2_market.proto import rpc_message_pb2 as rpc
from so2_market.framing import LengthPrefixFraming
from so2_market.net import TcpStreamTransport, ReconnectingStreamTransport
from so2_market.connection import RpcConnection
from so2_market.market_client import MarketplaceClient
from so2_market.tests.helpers import make_response


class _LocalTcpServer:
    def __init__(self, framing):
        self.framing = framing
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self._run = True
        self.t = threading.Thread(target=self._accept, daemon=True)

    def start(self):
        self.t.start()

    def stop(self):
        self._run = False
        try:
            self.srv.close()
        except OSError:
            pass

    def _accept(self):
        try:
            conn, _ = self.srv.accept()
        except OSError:
            return
        buffer = bytearray()
        with conn:
            while self._run:
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    return
                if not chunk:
                    return
                buffer.extend(chunk)
                for frame in self.framing.extract(buffer):
                    req = rpc.RpcRequest()
                    req.ParseFromString(frame)
                    if req.methodName == "GetTrades":
                        body = mp.GetTradesResponse(trades=[mp.Trade(id=100, salesPrice=33.0)])
                    else:
                        body = None
                    resp = make_response(body, request_id=req.id)
                    conn.sendall(self.framing.encode(resp))


class TestTcpLoopback(unittest.TestCase):
    def test_real_socket_roundtrip(self):
        framing = LengthPrefixFraming()
        server = _LocalTcpServer(framing)
        server.start()
        try:
            stream = ReconnectingStreamTransport(
                lambda: TcpStreamTransport("127.0.0.1", server.port, timeout=5.0))
            conn = RpcConnection(stream, framing, default_timeout=5.0)
            conn.connect()
            client = MarketplaceClient(conn)
            trades = client.get_trades([100])
            self.assertEqual(trades[0].salesPrice, 33.0)
            conn.close()
        finally:
            server.stop()

    def test_connect_refused_reports_clearly(self):
        from so2_market.errors import So2MarketError
        # закрытый порт -> ReconnectingStreamTransport выдаёт понятную ошибку
        stream = ReconnectingStreamTransport(
            lambda: TcpStreamTransport("127.0.0.1", 1, timeout=0.3),
            max_retries=1, base_delay=0.01, sleep=lambda s: None)
        with self.assertRaises(So2MarketError):
            stream.connect()


if __name__ == "__main__":
    unittest.main()
