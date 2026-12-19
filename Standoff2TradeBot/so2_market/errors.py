"""Иерархия ошибок so2_market и разбор серверного Exception маркета.

Коды в Exception.code НЕ расшифрованы в дампе — мы не выдумываем их значения,
а пробрасываем как есть вместе с params (map<string,string>).
"""
from __future__ import annotations

from typing import Dict, Optional


class So2MarketError(Exception):
    """Базовый класс всех ошибок модуля."""


class TransportNotConfiguredError(So2MarketError):
    """Транспорт не подключён. Это не баг, а точная граница: реальный транспорт
    требует разрешённого доступа (эндпоинт + способ авторизации), которого нет
    в дампе. См. transport.NullTransport."""


class NotAuthenticatedError(So2MarketError):
    """Нет действительного ticket. Получить его легально невозможно из дампа —
    EncryptedAuth2 требует AppVerification (аттестация целостности клиента)."""


class ConnectionLostError(So2MarketError):
    """Соединение разорвано (TCP-разрыв, закрытие сервером, таймаут, ошибка
    чтения/отправки). Для незавершённого запроса это значит, что НЕИЗВЕСТНО,
    получил ли сервер запрос. Запросы на покупку в этом случае НЕ отправляются
    повторно автоматически — результат проверяется отдельно (UNVERIFIED)."""


class TicketAttachmentNotConfiguredError(So2MarketError):
    """ticket есть, но формат его передачи в RPC не подтверждён. Мы не выдумываем
    формат: задайте стратегию прикрепления по документации Axlebolt (см. auth.py).
    Отправлять запрос без корректного ticket нельзя — это создаст ложное
    впечатление авторизованного соединения."""


class UnknownCompressionError(So2MarketError):
    """Ответ пришёл сжатым (CompressedInstance), а алгоритм сжатия в дампе не задан.
    Мы не угадываем алгоритм. Подключите декомпрессор явно, если он известен из
    разрешённого источника."""


class RpcError(So2MarketError):
    """Сервер вернул Exception внутри RpcResponse.

    Поля повторяют standoff.rpc.support.Exception:
      id     — int64, идентификатор ошибки (назначение в дампе не описано);
      code   — int32, код ошибки (расшифровка в дампе отсутствует);
      params — map<string,string>, доп. параметры ошибки.
    """

    def __init__(self, code: int, exc_id: int = 0, params: Optional[Dict[str, str]] = None):
        self.code = int(code)
        self.exc_id = int(exc_id)
        self.params = dict(params or {})
        super().__init__(f"RPC Exception code={self.code} id={self.exc_id} params={self.params}")


class PurchaseError(So2MarketError):
    """Покупка завершилась отказом или её результат не удалось подтвердить."""
