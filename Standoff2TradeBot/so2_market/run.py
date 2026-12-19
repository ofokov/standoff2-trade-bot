"""Точка входа трейд-бота на API маркета.

Режимы:
  python -m so2_market.run             — рабочий режим. Без настроенного транспорта
                                          честно сообщает, что соединение невозможно
                                          (см. причину), и НЕ имитирует торговлю.
  python -m so2_market.run --demo       — ДЕМО цепочки на тестовом транспорте
                                          (InMemoryTransport). Это НЕ настоящий маркет;
                                          данные синтетические и помечены [DEMO].
  python -m so2_market.run --config P   — путь к config.json (по умолчанию ./config.json).

Рабочий режим подключит настоящий транспорт автоматически, как только в проект
будет добавлена реализация so2_market.transport.Transport для РАЗРЕШЁННОГО доступа
(см. AXLEBOLT_ACCESS_REQUEST.md). Логику покупок менять не потребуется.
"""
from __future__ import annotations

import argparse
import signal
import sys
import threading

from .config import ConfigManager
from .log import Logger
from .market_client import MarketplaceClient
from .purchase_manager import PurchaseManager
from .tracker import TransactionTracker
from .bot import MarketMonitor
from .transport import NullTransport, Transport
from .errors import TransportNotConfiguredError


def build_real_transport(cfg) -> Transport:
    """Возвращает рабочий транспорт.

    Код транспорта реализован (net.TcpStreamTransport + connection.RpcConnection).
    Он включается, когда в конфиге задан адрес сервера. Значения endpoint/TLS/
    фрейминга должны прийти из официального/разрешённого доступа Axlebolt — их нет
    в дампе. Пока endpoint не задан — честный NullTransport (связи нет).
    """
    endpoint = (cfg.api_endpoint or "").strip()
    if not endpoint:
        return NullTransport()

    # Формат: host:port[?tls=1]. Разбор намеренно простой и прозрачный.
    from .net import TcpStreamTransport, ReconnectingStreamTransport
    from .connection import RpcConnection
    from .framing import LengthPrefixFraming

    use_tls = endpoint.endswith("?tls=1")
    hostport = endpoint.split("?", 1)[0]
    host, _, port = hostport.partition(":")
    stream = ReconnectingStreamTransport(
        lambda: TcpStreamTransport(host, int(port or 0), use_tls=use_tls))
    conn = RpcConnection(stream, LengthPrefixFraming())
    conn.connect()
    return conn


def _demo_transport():
    from .proto import marketplace_message_pb2 as mp
    from .tests.helpers import RoutingTransport, make_response
    t = RoutingTransport()
    t.on("GetMarketplaceSettings", lambda r: make_response(
        mp.GetMarketplaceSettingsResponse(
            marketplaceSettings=mp.MarketplaceSettings(commissionPercent=5.0, enabled=True))))
    t.on("GetFilteredTradeOpenSaleRequests", lambda r: make_response(
        mp.GetTradeOpenSaleRequestsResponse(openRequests=[
            mp.OpenRequest(id="DEMO-s1", itemDefinitionId=100, price=8.0, quantity=1),
            mp.OpenRequest(id="DEMO-s2", itemDefinitionId=100, price=99.0, quantity=1),
        ])))
    t.on("GetTrades", lambda r: make_response(
        mp.GetTradesResponse(trades=[mp.Trade(id=100, salesPrice=15.0, salesCount=42)])))
    t.on("CreatePurchaseRequestBySale", lambda r: make_response(
        mp.CreatePurchaseRequestBySaleResponse(purchaseRequestId="DEMO-pr1")))
    t.on("GetPlayerClosedRequests", lambda r: make_response(
        mp.GetPlayerClosedRequestsResponse(closedRequests=[
            mp.ClosedRequest(id="DEMO-pr1", reason=1)])))  # SUCCESS_TRANSACTION
    return t


def _build_auth(cfg):
    """Строит AuthAdapter из конфига. ticket берётся из config.api_ticket или
    переменной окружения SO2_TICKET. Стратегия прикрепления НЕ задаётся здесь —
    её формат должен прийти из документации Axlebolt (см. auth.py)."""
    from .auth import AuthAdapter, StaticTicketProvider, EnvTicketProvider
    provider = (StaticTicketProvider(cfg.api_ticket) if cfg.api_ticket
                else EnvTicketProvider("SO2_TICKET"))
    return AuthAdapter(provider, attach_strategy=None)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Standoff 2 API trade bot")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--demo", action="store_true",
                    help="демонстрация цепочки на синтетических данных (НЕ настоящий маркет)")
    ap.add_argument("--once", action="store_true",
                    help="один проход вместо непрерывного мониторинга")
    args = ap.parse_args(argv)

    cm = ConfigManager()
    cfg = cm.load(args.config)
    log = Logger(cfg.log_file)

    for note in cm.validate():
        log.warn(f"config: {note}")

    auth = None
    if args.demo:
        log.warn("=== ДЕМО-РЕЖИМ: синтетические данные, НЕ настоящий маркет ===")
        transport = _demo_transport()
        if not cfg.item_ids:
            cfg.item_ids = [100]
        cfg.auto_buy_enabled = True
        cfg.max_price = 10.0
        cfg.profit_margin_percent = 0.0
    else:
        transport = build_real_transport(cfg)
        auth = _build_auth(cfg)
        if auth.has_ticket and not auth.can_authorize:
            log.warn("ticket задан, но стратегия его передачи в RPC не настроена — "
                     "авторизованные вызовы будут отклонены (см. AXLEBOLT_ACCESS_REQUEST.md).")

    client = MarketplaceClient(transport, decompressor=None, auth=auth)
    tracker = TransactionTracker()
    pm = PurchaseManager(client, tracker, logger=log,
                         auto_buy_enabled=cfg.auto_buy_enabled)
    monitor = MarketMonitor(client, cfg, pm, logger=log)

    stop_event = threading.Event()

    def _handle_sigint(signum, frame):
        log.warn("Получен сигнал остановки — завершаю мониторинг...")
        stop_event.set()

    try:
        signal.signal(signal.SIGINT, _handle_sigint)
    except (ValueError, OSError):
        pass  # не в главном потоке — пропускаем

    try:
        if args.once:
            matched = monitor.scan_once()
            log.info(f"Проход завершён: отобрано {len(matched)} лот(ов), "
                     f"успешных покупок {tracker.success_count}")
        else:
            try:
                monitor.run(stop_event)
            except KeyboardInterrupt:
                stop_event.set()
        for tx in tracker.all():
            log.info(f"  TX sale={tx.sale_id} state={tx.state.value} "
                     f"reason={tx.closing_reason_name}")
    except TransportNotConfiguredError as e:
        log.error("Соединение с маркетом невозможно:")
        log.error(str(e))
        log.error("Это не ошибка кода: нужен разрешённый доступ. "
                  "См. AXLEBOLT_ACCESS_REQUEST.md")
        return 2
    finally:
        try:
            transport.close()
        except Exception:  # noqa: BLE001
            pass
        log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
