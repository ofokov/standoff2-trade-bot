"""MarketplaceClient — типизированные обёртки над ВСЕМИ методами
MarketplaceRemoteService из дампа (api_methods.json, methodId в скобках).

Реализованы все 12 методов сервиса. Каждый собирает корректный RpcRequest через
codec, отправляет его через Transport и разбирает типизированный ответ или
RpcError. Поля запросов/ответов соответствуют marketplace_message.proto
(проверяется тестом tests/test_field_parity.py).

Транспорт не входит в клиент — он внедряется (см. transport.Transport), поэтому
при появлении разрешённого доступа логика не меняется (требование 6).
"""
from __future__ import annotations

from typing import List, Optional

from .proto import marketplace_message_pb2 as mp
from .proto import common_message_pb2 as common  # noqa: F401 (используется в тестах/полях)
from . import codec
from .codec import Decompressor
from .transport import Transport, Session, ExternalTicketSession

SERVICE = "MarketplaceRemoteService"

# methodId строго из api_methods.json (поле rpc_code).
class MethodId:
    GET_PLAYER_PROCESSING_REQUESTS = 5
    GET_MARKETPLACE_SETTINGS = 6
    GET_PLAYER_OPEN_REQUESTS = 7
    GET_TRADE = 8
    GET_PLAYER_CLOSED_REQUESTS = 10
    CREATE_PURCHASE_REQUEST = 11
    CREATE_PURCHASE_REQUEST_BY_SALE = 12
    CANCEL_REQUEST = 13
    GET_FILTERED_TRADE_OPEN_SALE_REQUESTS = 15
    GET_TRADES = 16
    CREATE_MULTIPLE_SALES = 17
    GET_PRICE_HISTORY = 913274655


# Карта событий IMarketplaceRemoteEventListener: eventId -> payload-класс.
# eventId строго из event_listeners.json (поле event_code).
MARKET_EVENTS_BY_ID = {
    1: ("OnTradeUpdated", mp.OnTradeUpdatedEvent),
    2: ("OnTradeRequestClosed", mp.OnTradeRequestClosedEvent),
    3: ("OnTradeRequestOpened", mp.OnTradeRequestOpenedEvent),
    4: ("OnPlayerRequestClosed", mp.OnPlayerRequestClosedEvent),
    5: ("OnPlayerRequestOpened", mp.OnPlayerRequestOpenedEvent),
}
_MARKET_EVENTS_BY_NAME = {name: cls for name, cls in MARKET_EVENTS_BY_ID.values()}


# Методы, требующие авторизованной сессии (ticket). Публичные чтения рынка
# (GetTrades/GetTrade/GetPriceHistory/GetMarketplaceSettings/GetFiltered...) могут
# работать анонимно, но заявки и данные игрока — нет. Если формат авторизации
# уточнит Axlebolt, список корректируется.
_AUTH_REQUIRED = {
    "GetPlayerProcessingRequests", "GetPlayerOpenRequests", "GetPlayerClosedRequests",
    "CreatePurchaseRequest", "CreatePurchaseRequestBySale", "CreateMultipleSales",
    "CancelRequest",
}


class MarketplaceClient:
    def __init__(self, transport: Transport, session: Optional[Session] = None,
                 decompressor: Optional[Decompressor] = None, auth=None):
        self.transport = transport
        self.session = session or ExternalTicketSession(None)
        self.decompressor = decompressor
        self.auth = auth  # AuthAdapter | None. None -> запросы уходят анонимно (тесты).

    # -- внутренняя отправка одного метода --
    def _call(self, method_name: str, method_id: int, request_msg,
              response_cls, *, timeout: Optional[float] = None):
        req = codec.encode_request(SERVICE, method_name, method_id,
                                   params=[request_msg] if request_msg is not None else [None])
        if self.auth is not None:
            # метод, требующий авторизации, не отправляется без действительной сессии,
            # чтобы не имитировать авторизованное соединение
            if method_name in _AUTH_REQUIRED:
                self.auth.require_session()
            # ticket (если есть) реально встраивается в запрос через стратегию
            req = self.auth.attach_ticket(req)
        # timeout=None -> транспорт применит свой default (RpcConnection.default_timeout)
        raw = self.transport.send_rpc(req.SerializeToString(), timeout=timeout)
        return codec.decode_response(raw, response_cls, self.decompressor)

    # ---------------- Чтение рынка ----------------

    def get_marketplace_settings(self) -> mp.GetMarketplaceSettingsResponse:
        return self._call("GetMarketplaceSettings", MethodId.GET_MARKETPLACE_SETTINGS,
                          mp.GetMarketplaceSettingsRequest(), mp.GetMarketplaceSettingsResponse)

    def get_filtered_open_sale_requests(self, item_definition_id: int, page: int = 0,
                                        size: int = 50,
                                        trade_filters: Optional[mp.TradeFilters] = None
                                        ) -> List[mp.OpenRequest]:
        req = mp.GetTradeOpenSaleRequestsRequest(id=item_definition_id, page=page, size=size)
        if trade_filters is not None:
            req.tradeFilters.CopyFrom(trade_filters)
        resp = self._call("GetFilteredTradeOpenSaleRequests",
                          MethodId.GET_FILTERED_TRADE_OPEN_SALE_REQUESTS,
                          req, mp.GetTradeOpenSaleRequestsResponse)
        return list(resp.openRequests)

    def get_trades(self, item_definition_ids: List[int]) -> List[mp.Trade]:
        req = mp.GetTradesRequest(itemDefinitionIds=list(item_definition_ids))
        resp = self._call("GetTrades", MethodId.GET_TRADES, req, mp.GetTradesResponse)
        return list(resp.trades)

    def get_trade(self, item_definition_id: int) -> mp.Trade:
        req = mp.GetTradeRequest(id=item_definition_id)
        resp = self._call("GetTrade", MethodId.GET_TRADE, req, mp.GetTradeResponse)
        return resp.trade

    def get_price_history(self, item_definition_id: int, range_: int, granularity: int
                          ) -> mp.GetPriceHistoryResponse:
        req = mp.GetPriceHistoryRequest(itemDefinitionId=item_definition_id,
                                        range=range_, granularity=granularity)
        return self._call("GetPriceHistory", MethodId.GET_PRICE_HISTORY, req,
                          mp.GetPriceHistoryResponse)

    # ---------------- Заявки игрока ----------------

    def get_player_open_requests(self) -> List[mp.OpenRequest]:
        resp = self._call("GetPlayerOpenRequests", MethodId.GET_PLAYER_OPEN_REQUESTS,
                          mp.GetPlayerOpenRequestsRequest(), mp.GetPlayerOpenRequestsResponse)
        return list(resp.openRequests)

    def get_player_processing_requests(self) -> List[mp.ProcessingRequest]:
        resp = self._call("GetPlayerProcessingRequests",
                          MethodId.GET_PLAYER_PROCESSING_REQUESTS,
                          mp.GetPlayerProcessingRequestRequest(),
                          mp.GetPlayerProcessingRequestResponse)
        return list(resp.processingRequests)

    def get_player_closed_requests(self, type_: int = 0, reason: int = 0,
                                   page: int = 0, size: int = 50) -> List[mp.ClosedRequest]:
        req = mp.GetPlayerClosedRequestsRequest(type=type_, reason=reason, page=page, size=size)
        resp = self._call("GetPlayerClosedRequests", MethodId.GET_PLAYER_CLOSED_REQUESTS,
                          req, mp.GetPlayerClosedRequestsResponse)
        return list(resp.closedRequests)

    # ---------------- Покупка / продажа ----------------

    def create_purchase_request_by_sale(self, sale_id: str) -> str:
        """Купить конкретный выставленный лот по его saleId. Возвращает
        purchaseRequestId. Результат подтверждается через события/closed requests."""
        req = mp.CreatePurchaseRequestBySaleRequest(saleId=sale_id)
        resp = self._call("CreatePurchaseRequestBySale",
                          MethodId.CREATE_PURCHASE_REQUEST_BY_SALE, req,
                          mp.CreatePurchaseRequestBySaleResponse)
        return resp.purchaseRequestId

    def create_purchase_request(self, item_definition_id: int, price: float,
                                quantity: int = 1) -> str:
        req = mp.CreatePurchaseRequestRequest(itemDefinitionId=item_definition_id,
                                              price=price, quantity=quantity)
        resp = self._call("CreatePurchaseRequest", MethodId.CREATE_PURCHASE_REQUEST,
                          req, mp.CreatePurchaseRequestResponse)
        return resp.purchaseRequestId

    def create_multiple_sales(self, stacks: List[mp.InventoryStackAmount], price: float,
                              item_definition_id: int) -> List[str]:
        req = mp.CreateMultipleSalesRequest(stacks=list(stacks), price=price,
                                            itemDefinitionId=item_definition_id)
        resp = self._call("CreateMultipleSales", MethodId.CREATE_MULTIPLE_SALES,
                          req, mp.CreateMultipleSalesResponse)
        return list(resp.requestIds)

    def cancel_request(self, request_id: str) -> None:
        req = mp.CancelRequestRequest(requestId=request_id)
        self._call("CancelRequest", MethodId.CANCEL_REQUEST, req, mp.CancelRequestResponse)

    # ---------------- События ----------------

    def parse_event(self, response_bytes: bytes):
        """Разбирает серверное событие маркета. Возвращает (name, event_id, payload)
        или None, если это не событие маркета."""
        result = codec.decode_event(response_bytes, _MARKET_EVENTS_BY_NAME, self.decompressor)
        if result is None:
            return None
        listener, name, event_id, payload = result
        # Если имя события на проводе отличается (в дампе wire-имена не выведены),
        # пытаемся сопоставить по числовому eventId.
        if payload is None and event_id in MARKET_EVENTS_BY_ID:
            _, cls = MARKET_EVENTS_BY_ID[event_id]
            # payload уже None => без повторного парсинга его не восстановить;
            # возвращаем имя по id для вызывающего кода.
            name = name or MARKET_EVENTS_BY_ID[event_id][0]
        return (name, event_id, payload)
