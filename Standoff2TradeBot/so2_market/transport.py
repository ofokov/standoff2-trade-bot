"""Транспорт и сессия — ТОЧНАЯ ГРАНИЦА АВТОРИЗАЦИИ.

Это не «заглушка ради заглушки». Это чётко выделенный шов между:
  * полностью реализованной логикой (кодек, клиент методов, покупки, фильтры);
  * и теми уровнями протокола, которые НЕЛЬЗЯ получить из дампа, не обходя защиту:
      - адрес сервера, протокол соединения и фрейминг сообщений (в дампе отсутствуют);
      - шифрование (manifest: "Encryption is unknown (null)");
      - аутентификация: ticket выдаётся только EncryptedAuth2, а он требует
        AppVerification — аттестацию целостности клиента (apkHash, contentHash,
        appSnapshot, RSA). Подделать её = обойти анти-тампер. Мы этого не делаем.

Архитектура (требование 6): MarketplaceClient работает только через интерфейс
Transport. Когда появится РАЗРЕШЁННЫЙ доступ, достаточно реализовать Transport и
Session — логика покупок и фильтрации не меняется.
"""
from __future__ import annotations

import abc
from typing import Callable, Optional

from .errors import TransportNotConfiguredError, NotAuthenticatedError


class Session(abc.ABC):
    """Сессия игрока: несёт действительный ticket для авторизованных вызовов."""

    @property
    @abc.abstractmethod
    def ticket(self) -> str:
        ...

    @property
    @abc.abstractmethod
    def is_authenticated(self) -> bool:
        ...


class ExternalTicketSession(Session):
    """Сессия на основе ticket, предоставленного ИЗВНЕ через разрешённый канал
    (например, партнёрский доступ Axlebolt или собственные учётные данные игрока,
    полученные законным образом). Модуль сам ticket не добывает и не подделывает.
    """

    def __init__(self, ticket: Optional[str]):
        self._ticket = ticket or ""

    @property
    def ticket(self) -> str:
        if not self._ticket:
            raise NotAuthenticatedError(
                "ticket не задан. Его нельзя получить из дампа легально "
                "(EncryptedAuth2 требует аттестации клиента)."
            )
        return self._ticket

    @property
    def is_authenticated(self) -> bool:
        return bool(self._ticket)


class Transport(abc.ABC):
    """Низкоуровневый канал: отправить сериализованный RpcRequest, получить
    сериализованный ResponseMessage. Конкретная реализация знает адрес, фрейминг
    и шифрование — всё то, чего нет в дампе."""

    @abc.abstractmethod
    def send_rpc(self, request_bytes: bytes, *, timeout: float = 15.0) -> bytes:
        """Отправляет RpcRequest (bytes) и возвращает ResponseMessage (bytes)."""
        ...

    def connect(self) -> None:
        """Опционально: установить соединение/handshake (Hello)."""

    def close(self) -> None:
        """Опционально: закрыть соединение."""


class NullTransport(Transport):
    """Поведение по умолчанию: честно сообщает, что реального канала нет.

    Используется, чтобы весь остальной код существовал и тестировался, но НИКОГДА
    не выдавал отсутствие связи за успешную интеграцию.

    Реальные транспорты существуют и реализованы:
      * net.TcpStreamTransport (+ ReconnectingStreamTransport) — сокеты/TLS;
      * connection.RpcConnection — постоянное соединение с корреляцией ответов
        и push-событиями, реализует этот же интерфейс Transport.
    Им не хватает лишь параметров из официального доступа (адрес, TLS, фрейминг,
    ticket) — поэтому режимом по умолчанию остаётся честный NullTransport.
    """

    REASON = (
        "Транспорт к API маркета не настроен. Из дампа so2-api-dump невозможно "
        "получить: (1) адрес/протокол сервера, (2) схему шифрования/фрейминга, "
        "(3) ticket (EncryptedAuth2 требует AppVerification — аттестацию клиента). "
        "Код транспорта (net.py/connection.py) готов; нужны эти параметры из "
        "официального/разрешённого доступа Axlebolt."
    )

    def send_rpc(self, request_bytes: bytes, *, timeout: float = 15.0) -> bytes:
        raise TransportNotConfiguredError(self.REASON)


class InMemoryTransport(Transport):
    """ТОЛЬКО ДЛЯ ТЕСТОВ. Не является соединением с настоящим маркетом.

    Принимает функцию-обработчик handler(request_bytes) -> response_bytes, что
    позволяет проверять кодек, клиент и обработку ошибок без сети. Любой код,
    использующий этот транспорт, обязан помечать результат как тестовый.
    """

    is_test_transport = True

    def __init__(self, handler: Callable[[bytes], bytes]):
        self._handler = handler
        self.sent: list[bytes] = []

    def send_rpc(self, request_bytes: bytes, *, timeout: float = 15.0) -> bytes:
        self.sent.append(request_bytes)
        return self._handler(request_bytes)
