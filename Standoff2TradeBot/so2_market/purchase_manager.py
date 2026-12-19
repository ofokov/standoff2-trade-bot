"""PurchaseManager — полная логика состояний покупки лота.

Последовательность (строго по требованию):
  1. create_purchase_request_by_sale(saleId)         -> PROCESSING
  2. подтверждение результата одним из двух способов:
       а) событие OnPlayerRequestClosed (push);
       б) опрос GetPlayerClosedRequests (pull).
     По ClosingReason: SUCCESS_TRANSACTION -> SUCCESS, иначе -> FAILED.
  3. RpcError -> ERROR; истёк таймаут подтверждения -> UNVERIFIED.

Никаких имитаций успеха: SUCCESS ставится ТОЛЬКО при реальном
ClosingReason.SUCCESS_TRANSACTION, пришедшем от сервера. Если автопокупка
выключена в конфиге — заявка не отправляется, состояние SKIPPED (сухой прогон).
"""
from __future__ import annotations

import time
from typing import Optional

from .market_client import MarketplaceClient
from .tracker import TransactionTracker, Transaction, PurchaseState, SUCCESS_REASON
from .errors import RpcError, So2MarketError, ConnectionLostError
from .log import Logger


class PurchaseManager:
    def __init__(self, client: MarketplaceClient, tracker: TransactionTracker,
                 logger: Optional[Logger] = None, *, auto_buy_enabled: bool = False,
                 verify_timeout_s: float = 10.0, poll_interval_s: float = 0.5):
        self.client = client
        self.tracker = tracker
        self.log = logger
        self.auto_buy_enabled = auto_buy_enabled
        self.verify_timeout_s = verify_timeout_s
        self.poll_interval_s = poll_interval_s

    def _log(self, level: str, msg: str) -> None:
        if self.log:
            getattr(self.log, level)(msg)

    def buy(self, sale_id: str, item_definition_id: int = 0, price: float = 0.0,
            *, now=time.monotonic, sleep=time.sleep) -> Transaction:
        """Выполняет покупку лота и доводит транзакцию до финального состояния.
        `now`/`sleep` вынесены параметрами для детерминированных тестов."""
        tx = self.tracker.open(sale_id, item_definition_id, price)

        if not self.auto_buy_enabled:
            # Сухой прогон: заявка НЕ отправляется. Состояние UNVERIFIED (не SUCCESS
            # и не FAILED) — мы не выдаём невыполненную покупку за результат.
            tx.state = PurchaseState.UNVERIFIED
            self._log("info", f"[DRY-RUN] автопокупка выключена, лот {sale_id} не куплен")
            return tx

        # Шаг 1: отправить заявку.
        request_id = ""
        try:
            request_id = self.client.create_purchase_request_by_sale(sale_id)
            self.tracker.attach_request_id(sale_id, request_id)
            self._log("info", f"Заявка на покупку создана: sale={sale_id} request={request_id}")
        except ConnectionLostError as e:
            # Соединение разорвано ДО получения ответа: НЕИЗВЕСТНО, принял ли сервер
            # заявку. НЕ переотправляем автоматически — помечаем UNVERIFIED и ниже
            # пытаемся проверить результат по закрытым заявкам (сверка по sale_id).
            self.tracker.set_unverified(sale_id)
            self._log("warn", f"Покупка lot={sale_id}: связь потеряна при отправке "
                              f"(UNVERIFIED, переотправки НЕ будет): {e}")
        except RpcError as e:
            self.tracker.set_error(sale_id, e.code, e.params)
            self._log("error", f"Покупка lot={sale_id} отклонена сервером: {e}")
            return tx
        except So2MarketError as e:
            self.tracker.set_error(sale_id, -1, {"detail": str(e)})
            self._log("error", f"Покупка lot={sale_id} не выполнена (транспорт/сессия): {e}")
            return tx

        # Шаг 2: подтвердить результат опросом closed requests (по request_id и sale_id).
        deadline = now() + self.verify_timeout_s
        while now() < deadline:
            reason = self._find_closing_reason(request_id, sale_id)
            if reason is not None:
                self.tracker.close(sale_id, reason)
                lvl = "info" if reason == SUCCESS_REASON else "warn"
                self._log(lvl, f"Покупка lot={sale_id} закрыта: "
                               f"{tx.closing_reason_name}")
                return tx
            sleep(self.poll_interval_s)

        self.tracker.set_unverified(sale_id)
        self._log("warn", f"Покупка lot={sale_id}: результат не подтверждён за "
                          f"{self.verify_timeout_s}s (UNVERIFIED)")
        return tx

    def _find_closing_reason(self, request_id: str, sale_id: str) -> Optional[int]:
        """Опрашивает GetPlayerClosedRequests и ищет нашу заявку по id."""
        try:
            closed = self.client.get_player_closed_requests()
        except So2MarketError as e:
            self._log("debug", f"Опрос closed requests не удался: {e}")
            return None
        for cr in closed:
            # Сопоставляем по id заявки покупки и по sale_id (в т.ч. originId),
            # чтобы находить результат даже когда request_id неизвестен (разрыв связи).
            ids = {cr.id, cr.originId, cr.partnerRequestId}
            if (request_id and request_id in ids) or sale_id in ids:
                return int(cr.reason)
        return None

    def on_player_request_closed(self, closed_request) -> Optional[Transaction]:
        """Обработчик push-события OnPlayerRequestClosed: закрывает транзакцию,
        если она отслеживается. Позволяет подтверждать результат без опроса.

        Транзакции хранятся по sale_id, но событие ссылается на id заявки покупки
        (purchase_request_id) или originId (saleId), поэтому ищем по обоим.
        """
        ids = {closed_request.id, closed_request.originId, closed_request.partnerRequestId}
        ids.discard("")
        for tx in self.tracker.all():
            if tx.sale_id in ids or (tx.purchase_request_id and tx.purchase_request_id in ids):
                self.tracker.close(tx.sale_id, int(closed_request.reason))
                return tx
        return None
