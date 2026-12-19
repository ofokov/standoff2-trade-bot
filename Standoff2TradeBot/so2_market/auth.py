"""Авторизационный адаптер — отделён от транспорта и логики покупок.

Что здесь РЕАЛИЗОВАНО (не требует обхода защиты):
  * HelloClient — рукопожатие HelloRequestV2 -> HelloResponseV2. По схеме требует
    ТОЛЬКО sdkVersion и возвращает uniqueValue. Аттестация клиента не нужна.
  * TicketProvider — поставка ticket из разрешённого источника (конфиг/окружение).
    Модуль ticket НЕ добывает и НЕ подделывает; он лишь переносит уже легально
    полученный ticket в сессию.

Что НЕ реализовано и почему (точная граница):
  * EncryptedAuth2 (выдача ticket по логину) требует AppVerification — аттестацию
    целостности клиента (apkHash, contentHash, appSnapshot, RSA). Сформировать её
    сторонней программой = обойти анти-тампер. Поэтому выдача ticket оставлена
    внешнему разрешённому механизму (см. AXLEBOLT_ACCESS_REQUEST.md).

Как ticket прикрепляется к торговым RPC (заголовок? отдельное сообщение?) в дампе
не задано — это документируемая точка расширения attach_ticket().
"""
from __future__ import annotations

import abc
import os
from typing import Optional

from typing import Callable

from .proto import hello_message_pb2 as hello
from .proto import rpc_message_pb2 as rpc
from .transport import Transport, Session, ExternalTicketSession
from .errors import (NotAuthenticatedError, So2MarketError,
                     TicketAttachmentNotConfiguredError)

# Стратегия прикрепления ticket к запросу: (RpcRequest, ticket) -> RpcRequest.
# Конкретную реализацию задают ПО ДОКУМЕНТАЦИИ Axlebolt (формат в дампе не задан).
TicketAttachStrategy = Callable[["rpc.RpcRequest", str], "rpc.RpcRequest"]


class TicketProvider(abc.ABC):
    @abc.abstractmethod
    def get_ticket(self) -> Optional[str]:
        ...

    def session(self) -> Session:
        return ExternalTicketSession(self.get_ticket())


class StaticTicketProvider(TicketProvider):
    """ticket задан явно (из конфига), полученный легальным путём."""
    def __init__(self, ticket: Optional[str]):
        self._ticket = ticket

    def get_ticket(self) -> Optional[str]:
        return self._ticket


class EnvTicketProvider(TicketProvider):
    """ticket берётся из переменной окружения (не хранится в репозитории)."""
    def __init__(self, var: str = "SO2_TICKET"):
        self.var = var

    def get_ticket(self) -> Optional[str]:
        return os.environ.get(self.var)


class HelloClient:
    """Выполняет рукопожатие HelloRequestV2/HelloResponseV2 поверх транспорта.

    ВАЖНО: Hello использует СВОЙ формат сообщений (hello_message.proto), а не
    RpcRequest. Как именно сервер ожидает Hello в потоке (до RPC, с каким
    фреймингом) в дампе не зафиксировано — поэтому метод работает через переданный
    низкоуровневый обмен. Это реализуемая часть, не требующая аттестации.
    """

    def __init__(self, sdk_version: str = ""):
        self.sdk_version = sdk_version

    def build_request(self) -> hello.HelloRequestV2:
        req = hello.HelloRequestV2()
        if self.sdk_version:
            req.sdkVersion = self.sdk_version
        return req

    def parse_response(self, payload: bytes) -> str:
        resp = hello.HelloResponseV2()
        resp.ParseFromString(payload)
        return resp.uniqueValue


class AuthAdapter:
    """Связывает TicketProvider, стратегию прикрепления и (опц.) Hello с клиентом.

    Поведение attach_ticket (честное, без выдумывания формата):
      * нет ticket  -> запрос уходит как анонимный (без изменений). Вызов методов,
        требующих авторизации, при этом блокируется раньше (require_session),
        чтобы не создавать ложного впечатления авторизованного соединения.
      * ticket есть, стратегия НЕ задана -> ошибка TicketAttachmentNotConfigured:
        мы не знаем формат передачи и НЕ отправляем запрос с «болтающимся» ticket.
      * ticket есть и стратегия задана -> стратегия реально вставляет ticket в RPC.
        Так подтверждается, что ticket проходит весь путь, а не лежит в Config.
    """

    def __init__(self, ticket_provider: TicketProvider,
                 hello_client: Optional[HelloClient] = None,
                 attach_strategy: Optional[TicketAttachStrategy] = None):
        self.ticket_provider = ticket_provider
        self.hello_client = hello_client
        self.attach_strategy = attach_strategy
        self.unique_value: Optional[str] = None

    @property
    def has_ticket(self) -> bool:
        return bool(self.ticket_provider.get_ticket())

    @property
    def can_authorize(self) -> bool:
        """Истинно, только если ticket ЕСТЬ и известен способ его передачи."""
        return self.has_ticket and self.attach_strategy is not None

    def session(self) -> Session:
        return self.ticket_provider.session()

    def require_session(self) -> Session:
        s = self.session()
        if not s.is_authenticated:
            raise NotAuthenticatedError(
                "Нет ticket. Задайте его из разрешённого источника "
                "(config.api_ticket или переменная окружения). EncryptedAuth2 "
                "здесь не выполняется: он требует аттестации клиента."
            )
        return s

    def attach_ticket(self, request: rpc.RpcRequest) -> rpc.RpcRequest:
        ticket = self.ticket_provider.get_ticket()
        if not ticket:
            return request  # анонимный запрос
        if self.attach_strategy is None:
            raise TicketAttachmentNotConfiguredError(
                "ticket задан, но стратегия прикрепления к RPC не настроена. "
                "Задайте AuthAdapter.attach_strategy по документации Axlebolt "
                "(как именно ticket попадает в запрос: заголовок/поле/отдельное "
                "сообщение). Отправка без корректного ticket запрещена."
            )
        return self.attach_strategy(request, ticket)
