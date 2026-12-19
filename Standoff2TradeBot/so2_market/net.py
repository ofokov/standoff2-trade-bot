"""Потоковый транспорт: реальные сокеты (TCP, опционально TLS) + loopback для тестов.

Это РЕАЛЬНЫЙ сетевой код (модуль socket/ssl), а не заглушка. Он открывает
соединение, шлёт и принимает байты, переподключается с backoff. Чего он НЕ знает
из дампа и что должно прийти из официальной документации Axlebolt:
  * адрес/порт сервера,
  * включён ли TLS и его параметры,
  * выбор фрейминга (см. framing.py).
Эти значения — параметры, а не выдуманный протокол.
"""
from __future__ import annotations

import abc
import socket
import ssl
import threading
import time
from typing import Optional

from .errors import TransportNotConfiguredError, So2MarketError, ConnectionLostError


class StreamTransport(abc.ABC):
    """Двунаправленный байтовый поток."""

    @abc.abstractmethod
    def connect(self) -> None: ...

    @abc.abstractmethod
    def send(self, data: bytes) -> None: ...

    @abc.abstractmethod
    def recv(self, max_bytes: int = 65536) -> bytes:
        """Возвращает полученные байты; b'' означает, что соединение закрыто."""
        ...

    @abc.abstractmethod
    def close(self) -> None: ...

    @property
    def connected(self) -> bool:
        return False


class TcpStreamTransport(StreamTransport):
    def __init__(self, host: str, port: int, *, use_tls: bool = False,
                 server_hostname: Optional[str] = None, timeout: float = 15.0,
                 tls_context: Optional[ssl.SSLContext] = None):
        if not host or not port:
            raise TransportNotConfiguredError(
                "Не задан адрес сервера маркета (host/port). Его нет в дампе — "
                "он должен прийти из официального доступа Axlebolt."
            )
        self.host = host
        self.port = int(port)
        self.use_tls = use_tls
        self.server_hostname = server_hostname or host
        self.timeout = timeout
        self._tls_context = tls_context
        self._sock: Optional[socket.socket] = None
        self._closed = False   # сервер/мы закрыли соединение (не путать с таймаутом)
        self._lock = threading.Lock()

    def connect(self) -> None:
        with self._lock:
            if self._sock is not None:
                return
            raw = socket.create_connection((self.host, self.port), timeout=self.timeout)
            if self.use_tls:
                ctx = self._tls_context or ssl.create_default_context()
                raw = ctx.wrap_socket(raw, server_hostname=self.server_hostname)
            raw.settimeout(self.timeout)
            self._sock = raw
            self._closed = False

    def send(self, data: bytes) -> None:
        if self._sock is None or self._closed:
            raise ConnectionLostError("send: сокет не подключён")
        try:
            self._sock.sendall(data)
        except OSError as e:
            self._closed = True
            raise ConnectionLostError(f"ошибка отправки: {e}")

    def recv(self, max_bytes: int = 65536) -> bytes:
        if self._sock is None or self._closed:
            raise ConnectionLostError("recv: сокет не подключён")
        try:
            data = self._sock.recv(max_bytes)
        except socket.timeout:
            # Таймаут чтения — данных пока нет, соединение ЖИВО. Возвращаем b''
            # (connected остаётся True), чтобы читатель не завершался.
            return b""
        except OSError as e:
            self._closed = True
            raise ConnectionLostError(f"ошибка чтения: {e}")
        if data == b"":
            # Пустой recv БЕЗ таймаута = сервер закрыл соединение. Помечаем закрытым,
            # чтобы connected -> False и reader корректно завершился.
            self._closed = True
        return data

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._sock is not None:
                try:
                    self._sock.close()
                finally:
                    self._sock = None

    @property
    def connected(self) -> bool:
        return self._sock is not None and not self._closed


class ReconnectingStreamTransport(StreamTransport):
    """Оборачивает фабрику StreamTransport и переподключается с экспоненциальным
    backoff. Применяется поверх TcpStreamTransport для устойчивого соединения."""

    def __init__(self, factory, *, max_retries: int = 5,
                 base_delay: float = 0.5, max_delay: float = 10.0,
                 sleep=time.sleep):
        self._factory = factory
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self._sleep = sleep
        self._inner: Optional[StreamTransport] = None

    def connect(self) -> None:
        last_exc = None
        for attempt in range(self.max_retries + 1):
            try:
                self._inner = self._factory()
                self._inner.connect()
                return
            except OSError as e:
                last_exc = e
                self._inner = None
                if attempt < self.max_retries:
                    self._sleep(min(self.max_delay, self.base_delay * (2 ** attempt)))
        raise So2MarketError(f"не удалось подключиться после {self.max_retries} попыток: {last_exc}")

    def reconnect(self) -> None:
        """Закрывает текущее соединение и устанавливает новое (с backoff)."""
        if self._inner is not None:
            try:
                self._inner.close()
            except OSError:
                pass
            self._inner = None
        self.connect()

    def send(self, data: bytes) -> None:
        if self._inner is None:
            raise ConnectionLostError("send: нет активного соединения")
        self._inner.send(data)

    def recv(self, max_bytes: int = 65536) -> bytes:
        if self._inner is None:
            raise ConnectionLostError("recv: нет активного соединения")
        return self._inner.recv(max_bytes)

    def close(self) -> None:
        if self._inner is not None:
            self._inner.close()
            self._inner = None

    @property
    def connected(self) -> bool:
        return self._inner is not None and self._inner.connected


class LoopbackStreamTransport(StreamTransport):
    """ТОЛЬКО ДЛЯ ТЕСТОВ. Пара in-memory очередей, имитирующая двусторонний поток.
    Не является сетью. Используется с локальным фейковым сервером в тестах."""

    is_test_transport = True

    def __init__(self):
        import collections
        self._in = collections.deque()
        self._peer: Optional["LoopbackStreamTransport"] = None
        self._open = False
        self._cv = threading.Condition()

    @staticmethod
    def pair():
        a, b = LoopbackStreamTransport(), LoopbackStreamTransport()
        a._peer, b._peer = b, a
        a._open = b._open = True
        return a, b

    def connect(self) -> None:
        self._open = True

    def send(self, data: bytes) -> None:
        peer = self._peer
        with peer._cv:
            peer._in.append(bytes(data))
            peer._cv.notify_all()

    def recv(self, max_bytes: int = 65536) -> bytes:
        with self._cv:
            if not self._in:
                self._cv.wait(timeout=1.0)
            if self._in:
                return self._in.popleft()
            return b""

    def close(self) -> None:
        self._open = False
        if self._peer:
            with self._peer._cv:
                self._peer._cv.notify_all()

    @property
    def connected(self) -> bool:
        return self._open
