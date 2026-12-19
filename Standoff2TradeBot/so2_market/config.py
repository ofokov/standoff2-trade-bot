"""ConfigManager — настройки бота в JSON-файле.

Содержит критерии отбора лотов, управление автопокупкой и параметры доступа.
Параметры транспорта/ticket здесь лишь объявлены — модуль их не добывает.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import List, Optional


@dataclass
class Config:
    # --- Критерии отбора (требование интерфейса управления) ---
    min_stickers: int = 1          # 1..4
    max_stickers: int = 4          # 1..4
    max_price: float = 0.0         # 0 = без ограничения
    min_price: float = 0.0
    item_ids: List[int] = field(default_factory=list)  # пусто = любые предметы

    # --- Управление покупкой ---
    auto_buy_enabled: bool = False
    max_purchases: int = 1
    check_delay_ms: int = 500

    # --- Выгодность: покупать, если цена ниже рыночной (по GetTrades) на N% ---
    profit_margin_percent: float = 0.0  # 0 = не учитывать выгодность

    # --- Логирование ---
    log_file: str = "trade_bot.log"

    # --- Доступ к API (заполняется ТОЛЬКО при разрешённом доступе) ---
    # Модуль не добывает эти значения из дампа и не подделывает их.
    api_endpoint: str = ""         # адрес сервера — требует официального доступа
    api_ticket: str = ""           # ticket — требует легальной авторизации

    def normalized(self) -> "Config":
        """Чинит очевидно неверные значения, возвращает тот же объект."""
        self.min_stickers = max(0, min(4, self.min_stickers))
        self.max_stickers = max(self.min_stickers, min(4, self.max_stickers))
        if self.max_price < 0:
            self.max_price = 0.0
        if self.min_price < 0:
            self.min_price = 0.0
        self.max_purchases = max(0, self.max_purchases)
        self.check_delay_ms = max(0, self.check_delay_ms)
        return self


class ConfigManager:
    def __init__(self, cfg: Optional[Config] = None):
        self.cfg = cfg or Config()

    def load(self, path: str) -> Config:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            self.save(path)  # создаём дефолтный
            return self.cfg
        known = {f for f in Config.__dataclass_fields__}  # type: ignore[attr-defined]
        clean = {k: v for k, v in data.items() if k in known}
        self.cfg = Config(**clean).normalized()
        return self.cfg

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self.cfg), f, ensure_ascii=False, indent=2)

    def validate(self) -> List[str]:
        notes: List[str] = []
        c = self.cfg
        if c.auto_buy_enabled and not (c.api_endpoint and c.api_ticket):
            notes.append(
                "auto_buy_enabled=true, но api_endpoint/api_ticket не заданы — "
                "реальная покупка невозможна без разрешённого доступа."
            )
        if c.max_price == 0.0 and c.profit_margin_percent == 0.0:
            notes.append("Ни max_price, ни profit_margin_percent не заданы — "
                         "фильтр цены пропустит все лоты.")
        if c.min_stickers > c.max_stickers:
            notes.append("min_stickers > max_stickers — отбор по наклейкам ничего не вернёт.")
        return notes
