"""Logger — журнал бота: консоль + файл, с метками времени.

Логируются найденные лоты, решения фильтров, попытки покупок и их результаты.
Это настоящие события работы бота, а не имитация торговли.
"""
from __future__ import annotations

import datetime as _dt
import sys
from typing import Optional, TextIO


class Logger:
    LEVELS = {"DEBUG": 10, "INFO": 20, "WARN": 30, "ERROR": 40}

    def __init__(self, file_path: Optional[str] = None, level: str = "INFO",
                 stream: Optional[TextIO] = None):
        self.level = self.LEVELS.get(level.upper(), 20)
        self.stream = stream if stream is not None else sys.stdout
        self._fh: Optional[TextIO] = None
        if file_path:
            self._fh = open(file_path, "a", encoding="utf-8")

    def _emit(self, level: str, msg: str) -> None:
        if self.LEVELS[level] < self.level:
            return
        ts = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        line = f"[{ts}] {level:<5} {msg}"
        print(line, file=self.stream, flush=True)
        if self._fh:
            self._fh.write(line + "\n")
            self._fh.flush()

    def debug(self, msg: str) -> None: self._emit("DEBUG", msg)
    def info(self, msg: str) -> None:  self._emit("INFO", msg)
    def warn(self, msg: str) -> None:  self._emit("WARN", msg)
    def error(self, msg: str) -> None: self._emit("ERROR", msg)

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> "Logger":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
