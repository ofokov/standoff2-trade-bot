"""codec — упаковка вызова метода в RpcRequest и разбор ResponseMessage.

Строго по rpc_message.proto (package standoff.rpc.support):

  RpcRequest { id, serviceName, methodName, params[](BinaryValue), methodId, compressedInstance }
  BinaryValue { isNull, array[](bytes), one(bytes) }
  ResponseMessage { rpcResponse(RpcResponse), eventResponse(EventResponse), compressedInstance }
  RpcResponse { id, exception(Exception), return(BinaryValue) }
  Exception { id(int64), code(int32), params(map<string,string>) }
  EventResponse { listenerName, eventName, params[](BinaryValue), eventId(uint32) }

Каждый аргумент метода сериализуется в protobuf-байты и кладётся в BinaryValue.one.
Возврат метода лежит в RpcResponse.return.one. Если сервер прислал Exception —
поднимается RpcError. Сжатый ответ (CompressedInstance) не декодируется наугад:
алгоритм в дампе не задан — поднимается UnknownCompressionError (можно задать
декомпрессор извне, если он известен из разрешённого источника).
"""
from __future__ import annotations

import uuid
from typing import Callable, List, Optional

from google.protobuf.message import Message

from .errors import RpcError, UnknownCompressionError
from .proto import rpc_message_pb2 as rpc

# Декомпрессор CompressedInstance: callable(payload: bytes, uncompressed_len: int) -> bytes.
Decompressor = Callable[[bytes, int], bytes]


def _wrap_param(msg: Optional[Message]) -> rpc.BinaryValue:
    bv = rpc.BinaryValue()
    if msg is None:
        bv.isNull = True
    else:
        bv.one = msg.SerializeToString()
    return bv


def encode_request(service_name: str, method_name: str, method_id: int,
                   params: Optional[List[Optional[Message]]] = None,
                   request_id: Optional[str] = None) -> rpc.RpcRequest:
    """Собирает RpcRequest. params — список protobuf-сообщений-аргументов
    (обычно один). Методы без аргументов получают один пустой параметр."""
    req = rpc.RpcRequest()
    req.id = request_id or uuid.uuid4().hex
    req.serviceName = service_name
    req.methodName = method_name
    req.methodId = method_id & 0xFFFFFFFF
    for p in (params if params is not None else []):
        req.params.append(_wrap_param(p))
    return req


def _maybe_decompress(compressed: rpc.CompressedInstance,
                      decompressor: Optional[Decompressor]) -> bytes:
    if decompressor is None:
        raise UnknownCompressionError(
            "Ответ сжат (CompressedInstance), алгоритм в дампе не задан. "
            "Передайте decompressor, если он известен из разрешённого источника."
        )
    return decompressor(compressed.payload, compressed.uncompressedLength)


def decode_response(response_bytes: bytes, response_cls: Optional[type],
                    decompressor: Optional[Decompressor] = None) -> Optional[Message]:
    """Разбирает ResponseMessage. Возвращает экземпляр response_cls (или None,
    если ответ пустой/метод void). Поднимает RpcError при серверном Exception."""
    rm = rpc.ResponseMessage()
    rm.ParseFromString(response_bytes)

    if rm.HasField("compressedInstance") and rm.compressedInstance.payload:
        inner = _maybe_decompress(rm.compressedInstance, decompressor)
        rm = rpc.ResponseMessage()
        rm.ParseFromString(inner)

    if not rm.HasField("rpcResponse"):
        # Это не ответ на запрос (возможно, событие) — разбирается decode_event.
        return None

    resp = rm.rpcResponse
    if resp.HasField("exception") and (resp.exception.code != 0 or resp.exception.id != 0
                                       or resp.exception.params):
        raise RpcError(code=resp.exception.code, exc_id=resp.exception.id,
                       params=dict(resp.exception.params))

    if response_cls is None:
        return None

    ret = resp.__getattribute__("return")  # 'return' — зарезервированное слово
    payload = ret.one if not ret.isNull else b""
    out = response_cls()
    if payload:
        out.ParseFromString(payload)
    return out


def decode_event(response_bytes: bytes, payload_cls_by_name: dict,
                 decompressor: Optional[Decompressor] = None):
    """Разбирает серверное событие (EventResponse) в кортеж
    (listenerName, eventName, eventId, payload_message | None)."""
    rm = rpc.ResponseMessage()
    rm.ParseFromString(response_bytes)
    if rm.HasField("compressedInstance") and rm.compressedInstance.payload:
        inner = _maybe_decompress(rm.compressedInstance, decompressor)
        rm = rpc.ResponseMessage()
        rm.ParseFromString(inner)
    if not rm.HasField("eventResponse"):
        return None
    ev = rm.eventResponse
    cls = payload_cls_by_name.get(ev.eventName)
    payload = None
    if cls is not None and len(ev.params) > 0 and not ev.params[0].isNull:
        payload = cls()
        payload.ParseFromString(ev.params[0].one)
    return (ev.listenerName, ev.eventName, ev.eventId, payload)
