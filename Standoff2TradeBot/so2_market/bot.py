"""Бот-цепочка: MarketMonitor -> ItemAnalyzer -> StickerFilter/PriceFilter ->
PurchaseManager -> TransactionTracker.

Цепочка (строго по требованию):
  получить лоты -> проверить каждый -> проверить наклейки -> проверить цену ->
  сравнить с условиями -> если подходит, купить -> проверить результат ->
  записать в журнал -> продолжить поиск.

Важное ограничение по наклейкам: количество наклеек лежит в
OpenRequest.modifications (map<string,ItemModificationValue>), но КЛЮЧ этой карты
в дампе не задан. Мы не угадываем ключ. Если ключ наклеек не передан в конфиг
(sticker_modification_key), фильтр по наклейкам помечает лот как "неизвестно" и
по умолчанию НЕ отбраковывает его по этому признаку (но и не считает совпавшим).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Set

from .market_client import MarketplaceClient
from .purchase_manager import PurchaseManager
from .tracker import TransactionTracker
from .config import Config
from .log import Logger


@dataclass
class AnalyzedLot:
    sale_id: str
    item_definition_id: int
    price: float
    quantity: int
    sticker_count: Optional[int]   # None = неизвестно (ключ map не задан)
    raw: object                    # исходный OpenRequest


class ItemAnalyzer:
    """Извлекает характеристики лота из OpenRequest строго по полям схемы."""

    def __init__(self, sticker_modification_key: str = ""):
        # Ключ в map modifications, под которым лежит число наклеек. Пусто = неизвестно.
        self.sticker_modification_key = sticker_modification_key

    def analyze(self, open_request) -> AnalyzedLot:
        sticker_count: Optional[int] = None
        if self.sticker_modification_key:
            mv = open_request.modifications.get(self.sticker_modification_key)
            if mv is not None:
                # ItemModificationValue: int/float/string/bool/long по PropertyType.
                sticker_count = int(mv.intValue or mv.longValue or 0)
        return AnalyzedLot(
            sale_id=open_request.id,
            item_definition_id=open_request.itemDefinitionId,
            price=float(open_request.price),
            quantity=int(open_request.quantity),
            sticker_count=sticker_count,
            raw=open_request,
        )


class StickerFilter:
    def __init__(self, min_stickers: int, max_stickers: int,
                 reject_unknown: bool = False):
        self.min = min_stickers
        self.max = max_stickers
        # reject_unknown=False: если наклейки неизвестны, НЕ отбраковываем по ним.
        self.reject_unknown = reject_unknown

    def passes(self, lot: AnalyzedLot) -> bool:
        if lot.sticker_count is None:
            return not self.reject_unknown
        return self.min <= lot.sticker_count <= self.max


class PriceFilter:
    """Фильтр по цене и выгодности.

    max_price/min_price — абсолютные границы. profit_margin_percent>0 включает
    проверку выгодности: цена лота должна быть хотя бы на N% ниже рыночной
    (median продажи из GetTrades) — тогда покупка выгодна.
    """

    def __init__(self, max_price: float, min_price: float = 0.0,
                 profit_margin_percent: float = 0.0):
        self.max_price = max_price
        self.min_price = min_price
        self.profit_margin_percent = profit_margin_percent

    def passes(self, lot: AnalyzedLot, market_price: Optional[float] = None) -> bool:
        if self.min_price > 0 and lot.price < self.min_price:
            return False
        if self.max_price > 0 and lot.price > self.max_price:
            return False
        if self.profit_margin_percent > 0:
            if market_price is None or market_price <= 0:
                return False  # нет рыночной цены — выгодность подтвердить нельзя
            threshold = market_price * (1.0 - self.profit_margin_percent / 100.0)
            if lot.price > threshold:
                return False
        return True


class MarketMonitor:
    def __init__(self, client: MarketplaceClient, cfg: Config,
                 purchase_manager: PurchaseManager, logger: Optional[Logger] = None,
                 *, sticker_modification_key: str = ""):
        self.client = client
        self.cfg = cfg
        self.pm = purchase_manager
        self.log = logger
        self.analyzer = ItemAnalyzer(sticker_modification_key)
        self.sticker_filter = StickerFilter(cfg.min_stickers, cfg.max_stickers)
        self.price_filter = PriceFilter(cfg.max_price, cfg.min_price,
                                        cfg.profit_margin_percent)
        self._seen: Set[str] = set()
        self._market_price_cache: Dict[int, float] = {}
        self.purchases_made = 0
        # Защита от повторной покупки: лот, по которому уже начата заявка, не
        # берётся второй раз даже при конкурентных проходах/событиях.
        self._bought_lock = threading.Lock()
        self._bought_or_inflight: Set[str] = set()

    def _claim_for_purchase(self, sale_id: str) -> bool:
        """Атомарно помечает лот как «в обработке». Возвращает False, если лот уже
        куплен или покупается (защита от двойной покупки и гонок)."""
        with self._bought_lock:
            if sale_id in self._bought_or_inflight:
                return False
            self._bought_or_inflight.add(sale_id)
            return True

    def _log(self, level: str, msg: str) -> None:
        if self.log:
            getattr(self.log, level)(msg)

    def _market_price(self, item_definition_id: int) -> Optional[float]:
        if self.cfg.profit_margin_percent <= 0:
            return None
        if item_definition_id in self._market_price_cache:
            return self._market_price_cache[item_definition_id]
        try:
            trades = self.client.get_trades([item_definition_id])
        except Exception as e:  # noqa: BLE001 — опрос рынка не должен ронять цикл
            self._log("debug", f"GetTrades({item_definition_id}) не удался: {e}")
            return None
        price = float(trades[0].salesPrice) if trades else 0.0
        self._market_price_cache[item_definition_id] = price
        return price

    def scan_item(self, item_definition_id: int) -> List[AnalyzedLot]:
        """Один проход по лотам одного предмета: отбор + покупка подходящих.
        Возвращает список новых отобранных лотов."""
        try:
            open_requests = self.client.get_filtered_open_sale_requests(
                item_definition_id, page=0, size=50)
        except Exception as e:  # noqa: BLE001
            self._log("error", f"Не удалось получить лоты item={item_definition_id}: {e}")
            return []

        matched: List[AnalyzedLot] = []
        for req in open_requests:
            lot = self.analyzer.analyze(req)
            if lot.sale_id in self._seen:
                continue
            self._seen.add(lot.sale_id)

            if not self.sticker_filter.passes(lot):
                continue
            if not self.price_filter.passes(lot, self._market_price(lot.item_definition_id)):
                continue

            sc = "?" if lot.sticker_count is None else lot.sticker_count
            self._log("info", f"Подходящий лот: sale={lot.sale_id} "
                              f"item={lot.item_definition_id} price={lot.price} stickers={sc}")
            matched.append(lot)

            if self.cfg.max_purchases and self.purchases_made >= self.cfg.max_purchases:
                self._log("info", "Достигнут лимит покупок за запуск — пропускаю покупку.")
                continue

            # защита от повторной покупки одного и того же лота
            if not self._claim_for_purchase(lot.sale_id):
                self._log("debug", f"Лот {lot.sale_id} уже в обработке — пропуск.")
                continue

            tx = self.pm.buy(lot.sale_id, lot.item_definition_id, lot.price)
            from .tracker import PurchaseState
            if tx.state == PurchaseState.SUCCESS:
                self.purchases_made += 1
            elif tx.state in (PurchaseState.FAILED, PurchaseState.ERROR):
                # неуспех — снимаем бронь, лот можно будет попробовать при изменении
                with self._bought_lock:
                    self._bought_or_inflight.discard(lot.sale_id)
        return matched

    def scan_once(self) -> List[AnalyzedLot]:
        """Один полный проход по всем предметам из конфига."""
        items = self.cfg.item_ids or []
        if not items:
            self._log("warn", "В конфиге не задан ни один item_id — сканировать нечего.")
            return []
        result: List[AnalyzedLot] = []
        for item_id in items:
            result.extend(self.scan_item(item_id))
        return result

    @property
    def purchase_limit_reached(self) -> bool:
        return bool(self.cfg.max_purchases) and self.purchases_made >= self.cfg.max_purchases

    def run(self, stop_event: Optional[threading.Event] = None,
            *, sleep=time.sleep) -> None:
        """Непрерывный мониторинг рынка с учётом check_delay_ms.

        Останавливается при установке stop_event или по достижении лимита покупок.
        Ошибки одного прохода (в т.ч. разрыв связи) не роняют цикл: транспорт
        восстанавливается сам (auto_reconnect), проход повторяется после паузы.
        Защита от двойной покупки обеспечивается claim по sale_id внутри scan_item.
        """
        stop_event = stop_event or threading.Event()
        delay = max(0.0, self.cfg.check_delay_ms / 1000.0)
        self._log("info", f"Мониторинг запущен: предметы={self.cfg.item_ids} "
                          f"интервал={self.cfg.check_delay_ms}ms autobuy={self.cfg.auto_buy_enabled}")
        while not stop_event.is_set():
            try:
                self.scan_once()
            except Exception as e:  # noqa: BLE001 — один сбой не должен останавливать бота
                self._log("error", f"Сбой прохода мониторинга: {e}")
            if self.purchase_limit_reached:
                self._log("info", "Достигнут лимит покупок — мониторинг остановлен.")
                break
            stop_event.wait(delay)
        self._log("info", "Мониторинг остановлен.")
