"""TransactionTracker — учёт попыток покупок и их результатов.

Хранит журнал каждой операции с её итоговым состоянием и причиной закрытия
(ClosingReason из marketplace_message.proto). Никаких имитаций успеха: состояние
ставится только по реальному ответу сервера или по явной ошибке.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional


class PurchaseState(Enum):
    """Жизненный цикл заявки на покупку."""
    PENDING = "PENDING"        # заявка создаётся (CreatePurchaseRequestBySale отправлен)
    PROCESSING = "PROCESSING"  # сервер подтвердил создание (ProcessingRequest)
    SUCCESS = "SUCCESS"        # закрыта с ClosingReason.SUCCESS_TRANSACTION
    FAILED = "FAILED"          # закрыта с иной причиной (нет средств, лот не найден, ...)
    ERROR = "ERROR"            # RPC-ошибка или транспорт недоступен
    UNVERIFIED = "UNVERIFIED"  # отправлено, но результат не подтверждён


# Значения ClosingReason строго из marketplace_message.proto (enum ClosingReason).
CLOSING_REASON_NAMES: Dict[int, str] = {
    0: "NONE_REASON",
    1: "SUCCESS_TRANSACTION",
    2: "NOT_ENOUGH_FUNDS",
    3: "CANCELLED",
    4: "SALE_REQUEST_NOT_FOUND",
    5: "EXPIRED",
    6: "INVENTORY_SIZE_EXCEEDED",
}
SUCCESS_REASON = 1


@dataclass
class Transaction:
    sale_id: str
    item_definition_id: int = 0
    price: float = 0.0
    state: PurchaseState = PurchaseState.PENDING
    purchase_request_id: str = ""
    closing_reason: Optional[int] = None
    error_code: Optional[int] = None
    error_params: Dict[str, str] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: _dt.datetime.now().isoformat())
    closed_at: str = ""

    @property
    def closing_reason_name(self) -> str:
        if self.closing_reason is None:
            return ""
        return CLOSING_REASON_NAMES.get(self.closing_reason, f"UNKNOWN_{self.closing_reason}")


class TransactionTracker:
    def __init__(self):
        self._by_request: Dict[str, Transaction] = {}
        self._order: List[str] = []

    def open(self, sale_id: str, item_definition_id: int = 0, price: float = 0.0) -> Transaction:
        tx = Transaction(sale_id=sale_id, item_definition_id=item_definition_id, price=price)
        key = sale_id
        self._by_request[key] = tx
        self._order.append(key)
        return tx

    def attach_request_id(self, sale_id: str, purchase_request_id: str) -> None:
        tx = self._by_request.get(sale_id)
        if tx:
            tx.purchase_request_id = purchase_request_id
            if tx.state == PurchaseState.PENDING:
                tx.state = PurchaseState.PROCESSING

    def close(self, sale_id: str, reason: int) -> Transaction:
        tx = self._by_request[sale_id]
        tx.closing_reason = reason
        tx.closed_at = _dt.datetime.now().isoformat()
        tx.state = PurchaseState.SUCCESS if reason == SUCCESS_REASON else PurchaseState.FAILED
        return tx

    def set_error(self, sale_id: str, code: int, params: Optional[Dict[str, str]] = None) -> Transaction:
        tx = self._by_request[sale_id]
        tx.state = PurchaseState.ERROR
        tx.error_code = code
        tx.error_params = dict(params or {})
        tx.closed_at = _dt.datetime.now().isoformat()
        return tx

    def set_unverified(self, sale_id: str) -> Transaction:
        tx = self._by_request[sale_id]
        tx.state = PurchaseState.UNVERIFIED
        return tx

    def get(self, sale_id: str) -> Optional[Transaction]:
        return self._by_request.get(sale_id)

    def all(self) -> List[Transaction]:
        return [self._by_request[k] for k in self._order]

    @property
    def success_count(self) -> int:
        return sum(1 for t in self._by_request.values() if t.state == PurchaseState.SUCCESS)
