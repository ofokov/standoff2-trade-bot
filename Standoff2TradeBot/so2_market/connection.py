"""RpcConnection — постоянное соединение с корреляцией ответов и push-событиями.

Архитектура под требование производительности:
  * одно постоянное соединение (без переустановки на каждый вызов);
  * параллельные запросы: ответы сопоставляются с запросами по RpcRequest.id;
  * push-события (EventResponse / QueuedMessage) приходят без опроса и
    отдаются зарегистрированному обработчику — минимальная задержка между
    появлением лота и реакцией;
  * потокобезопасная отправка.

RpcConnection реализует интерфейс transport.Transport (метод send_rpc), поэтому
MarketplaceClient работает поверх него БЕЗ изменений. Внизу — любой StreamTransport
(реальный TCP/TLS из net.py или loopback в тестах) и любой Framing.
"""
from __future__ import annotations

import threading
from concurrent.futures import Future, TimeoutError as FutureTimeoutError
from typing import Callable, Dict, Optional

from .proto import rpc_message_pb2 as rpc
from .framing import Framing, LengthPrefixFraming
from .net import StreamTransport
from .transport import Transport
from .errors import So2MarketError, ConnectionLostError

EventHandler = Callable[[bytes], None]  # получает сырые байты ResponseMessage события


class RpcConnection(Transport):
    def __init__(self, stream: StreamTransport, framing: Optional[Framing] = None,
                 *, on_event: Optional[EventHandler] = None,
                 default_timeout: float = 15.0, auto_reconnect: bool = False,
                 on_reconnect: Optional[Callable[[], None]] = None):
        self.stream = stream
        self.framing = framing or LengthPrefixFraming()
        self.on_event = on_event
        self.default_timeout = default_timeout
        self.auto_reconnect = auto_reconnect
        self.on_reconnect = on_reconnect

        self._buffer = bytearray()
        self._pending: Dict[str, Future] = {}
        self._pending_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._reader: Optional[threading.Thread] = None
        self._running = False
        self._closed_by_user = False

    # ---- жизненный цикл ----

    def connect(self) -> None:
        if not self.stream.connected:
            self.stream.connect()
        if self._reader is None:
            self._running = True
            self._reader = threading.Thread(target=self._read_loop, daemon=True,
                                            name="so2-rpc-reader")
            self._reader.start()

    def close(self) -> None:
        self._closed_by_user = True
        self._running = False
        try:
            self.stream.close()
        finally:
            self._fail_all(So2MarketError("соединение закрыто"))

    # ---- приём ----

    def _read_loop(self) -> None:
        while self._running:
            try:
                chunk = self.stream.recv()
            except ConnectionLostError as e:
                if not self._on_disconnect(e):
                    return
                continue
            except Exception as e:  # noqa: BLE001
                if not self._on_disconnect(ConnectionLostError(str(e))):
                    return
                continue
            if not chunk:
                if not self.stream.connected:
                    # сервер закрыл соединение
                    if not self._on_disconnect(ConnectionLostError("поток закрыт сервером")):
                        return
                    continue
                continue  # таймаут чтения, соединение живо
            self._buffer.extend(chunk)
            try:
                frames = self.framing.extract(self._buffer)
            except ValueError as e:
                # повреждённый фрейминг: рвём соединение, пробуем переподключиться
                self._buffer.clear()
                if not self._on_disconnect(So2MarketError(f"ошибка фрейминга: {e}")):
                    return
                continue
            for frame in frames:
                self._dispatch(frame)

    def _on_disconnect(self, exc: Exception) -> bool:
        """Обрабатывает разрыв: проваливает все pending-Future (их запросы НЕ
        переотправляются автоматически — вызывающий сам решает про UNVERIFIED),
        и, если включён auto_reconnect, восстанавливает соединение.
        Возвращает True, если reader должен продолжать работу."""
        self._fail_pending(exc)
        if self._closed_by_user or not self._running:
            return False
        if not self.auto_reconnect:
            self._running = False
            return False
        reconnect = getattr(self.stream, "reconnect", None)
        if reconnect is None:
            self._running = False
            return False
        try:
            self._buffer.clear()
            reconnect()
        except Exception:  # noqa: BLE001 — не смогли восстановиться
            self._running = False
            return False
        if self.on_reconnect:
            try:
                self.on_reconnect()
            except Exception:  # noqa: BLE001
                pass
        return True

    def _dispatch(self, frame: bytes) -> None:
        rm = rpc.ResponseMessage()
        try:
            rm.ParseFromString(frame)
        except Exception:  # noqa: BLE001
            return  # битый кадр игнорируем, поток не рушим
        if rm.HasField("rpcResponse") and rm.rpcResponse.id:
            fut = self._pop_pending(rm.rpcResponse.id)
            if fut is not None and not fut.done():
                fut.set_result(frame)
            return
        if rm.HasField("eventResponse"):
            if self.on_event:
                self.on_event(frame)
            return
        # Возможно сжатый конверт: без декомпрессора id не извлечь — отдаём как событие.
        if rm.HasField("compressedInstance") and self.on_event:
            self.on_event(frame)

    def _pop_pending(self, request_id: str) -> Optional[Future]:
        with self._pending_lock:
            return self._pending.pop(request_id, None)

    def _fail_pending(self, exc: Exception) -> None:
        """Проваливает все ожидающие ответа Future (их запросы НЕ переотправляются)."""
        with self._pending_lock:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(exc)
            self._pending.clear()

    def _fail_all(self, exc: Exception) -> None:
        self._fail_pending(exc)

    # ---- отправка (интерфейс Transport) ----

    def send_rpc(self, request_bytes: bytes, *, timeout: float = 15.0) -> bytes:
        req = rpc.RpcRequest()
        req.ParseFromString(request_bytes)
        if not req.id:
            raise So2MarketError("RpcRequest без id — корреляция ответа невозможна")

        fut: Future = Future()
        with self._pending_lock:
            if req.id in self._pending:
                # дублирующийся request id сломал бы корреляцию — отклоняем явно
                raise So2MarketError(f"повторный request id: {req.id}")
            self._pending[req.id] = fut

        frame = self.framing.encode(request_bytes)
        try:
            with self._send_lock:
                self.stream.send(frame)
        except ConnectionLostError:
            self._pop_pending(req.id)
            raise
        except OSError as e:
            self._pop_pending(req.id)
            raise ConnectionLostError(f"ошибка отправки: {e}")

        effective = timeout or self.default_timeout
        try:
            return fut.result(timeout=effective)
        except FutureTimeoutError:
            self._pop_pending(req.id)
            raise So2MarketError(
                f"таймаут ответа на запрос {req.methodName} ({effective}s)")
