"""Помощники для тестов: сборка фейковых ResponseMessage и роутинг InMemoryTransport.

ВАЖНО: это тестовая инфраструктура. Она проверяет корректность кодека, клиента и
логики покупок на уровне сериализации. Она НЕ является соединением с настоящим
маркетом и не выдаётся за него (см. transport.InMemoryTransport.is_test_transport).
"""
from __future__ import annotations

from typing import Callable, Dict, Optional

from so2_market.proto import rpc_message_pb2 as rpc
from so2_market.proto import marketplace_message_pb2 as mp  # noqa: F401
from so2_market.transport import InMemoryTransport


def make_response(return_msg=None, request_id: str = "") -> bytes:
    """Собирает ResponseMessage с успешным RpcResponse, возвращающим return_msg."""
    rm = rpc.ResponseMessage()
    rm.rpcResponse.id = request_id
    bv = getattr(rm.rpcResponse, "return")
    if return_msg is None:
        bv.isNull = True
    else:
        bv.one = return_msg.SerializeToString()
    return rm.SerializeToString()


def make_exception_response(code: int, exc_id: int = 0,
                            params: Optional[Dict[str, str]] = None,
                            request_id: str = "") -> bytes:
    rm = rpc.ResponseMessage()
    rm.rpcResponse.id = request_id
    rm.rpcResponse.exception.code = code
    rm.rpcResponse.exception.id = exc_id
    for k, v in (params or {}).items():
        rm.rpcResponse.exception.params[k] = v
    return rm.SerializeToString()


def make_event(event_id: int, event_name: str, payload_msg,
               listener_name: str = "IMarketplaceRemoteEventListener") -> bytes:
    rm = rpc.ResponseMessage()
    rm.eventResponse.listenerName = listener_name
    rm.eventResponse.eventName = event_name
    rm.eventResponse.eventId = event_id
    bv = rpc.BinaryValue()
    bv.one = payload_msg.SerializeToString()
    rm.eventResponse.params.append(bv)
    return rm.SerializeToString()


class RoutingTransport(InMemoryTransport):
    """InMemoryTransport, который разбирает входящий RpcRequest и вызывает
    зарегистрированный обработчик по имени метода. Позволяет писать тесты,
    проверяющие и исходящий запрос, и формируемый ответ."""

    def __init__(self):
        self.routes: Dict[str, Callable[[rpc.RpcRequest], bytes]] = {}
        self.calls: list = []
        super().__init__(self._dispatch)

    def on(self, method_name: str, handler: Callable[[rpc.RpcRequest], bytes]) -> None:
        self.routes[method_name] = handler

    def _dispatch(self, request_bytes: bytes) -> bytes:
        req = rpc.RpcRequest()
        req.ParseFromString(request_bytes)
        self.calls.append(req)
        handler = self.routes.get(req.methodName)
        if handler is None:
            return make_response(None, req.id)
        return handler(req)
