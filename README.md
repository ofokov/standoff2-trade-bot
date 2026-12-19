# Standoff2TradeBot — API-ориентированный трейд-бот для Standoff 2

Репозиторий содержит:

- **`Standoff2TradeBot/so2_market/`** — API-модуль маркета (Python): protobuf/RPC-клиент
  всех 12 методов `MarketplaceRemoteService`, реальный транспорт (TCP/TLS, постоянное
  соединение, reconnect, корреляция, push-события), авторизационный адаптер,
  PurchaseManager, фильтры, непрерывный мониторинг и 79 тестов. Старт: см.
  [`so2_market/README.md`](Standoff2TradeBot/so2_market/README.md).
- **`Standoff2TradeBot/`** — исходный C++-проект (кликер через эмулятор, не изменён).
- **`so2-api-dump/`** — дамп protobuf-схем и RPC-методов API (образовательные цели).
- **`so2_market_dist.zip`** — самодостаточный архив модуля с тестами и дампом.

## Запуск модуля
```bash
cd Standoff2TradeBot
pip install -r so2_market/requirements.txt
python -m unittest discover -s so2_market/tests -v    # 79 тестов
python -m so2_market.run --demo                       # демо (синтетика, НЕ рынок)
```

## Границы
Реальная покупка через маркет требует официальных параметров доступа Axlebolt
(адрес сервера, фрейминг/TLS, легальный ticket и формат его передачи). Код
транспорта/логики готов; эти параметры из дампа получить нельзя без обхода защиты.
Подробности: [`AXLEBOLT_ACCESS_REQUEST.md`](Standoff2TradeBot/so2_market/AXLEBOLT_ACCESS_REQUEST.md).
