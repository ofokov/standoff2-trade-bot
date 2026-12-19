"""Фрейминг потока сообщений.

В дампе формат кадрирования НЕ задан (manifest: wire-имена не выведены). Поэтому
фрейминг вынесен в отдельный настраиваемый контракт: это НЕ выдумка протокола, а
явная точка, которую нужно привести в соответствие официальной документации
Axlebolt. Реализация реальная и покрыта тестами; меняется только параметр
(размер/порядок префикса длины).

LengthPrefixFraming — самый распространённый вариант для protobuf-over-TCP:
каждому сериализованному ResponseMessage/RpcRequest предшествует длина полезной
нагрузки целым числом фиксированного размера.
"""
from __future__ import annotations

import abc
from typing import List


class Framing(abc.ABC):
    """Кодирует одно сообщение в кадр и выделяет готовые кадры из буфера потока."""

    @abc.abstractmethod
    def encode(self, payload: bytes) -> bytes:
        ...

    @abc.abstractmethod
    def extract(self, buffer: bytearray) -> List[bytes]:
        """Удаляет из buffer все полные кадры и возвращает их полезные нагрузки.
        Неполный хвост остаётся в buffer до следующего чтения."""
        ...


class LengthPrefixFraming(Framing):
    def __init__(self, prefix_bytes: int = 4, byteorder: str = "big",
                 max_frame: int = 64 * 1024 * 1024):
        if prefix_bytes not in (1, 2, 4, 8):
            raise ValueError("prefix_bytes должен быть 1, 2, 4 или 8")
        if byteorder not in ("big", "little"):
            raise ValueError("byteorder должен быть 'big' или 'little'")
        self.prefix_bytes = prefix_bytes
        self.byteorder = byteorder
        self.max_frame = max_frame

    def encode(self, payload: bytes) -> bytes:
        n = len(payload)
        if n > self.max_frame:
            raise ValueError(f"кадр {n} превышает max_frame {self.max_frame}")
        return n.to_bytes(self.prefix_bytes, self.byteorder) + payload

    def extract(self, buffer: bytearray) -> List[bytes]:
        frames: List[bytes] = []
        while len(buffer) >= self.prefix_bytes:
            n = int.from_bytes(buffer[:self.prefix_bytes], self.byteorder)
            if n > self.max_frame:
                raise ValueError(f"объявленная длина кадра {n} превышает max_frame")
            total = self.prefix_bytes + n
            if len(buffer) < total:
                break  # кадр ещё не дочитан
            frames.append(bytes(buffer[self.prefix_bytes:total]))
            del buffer[:total]
        return frames


class VarintPrefixFraming(Framing):
    """Альтернатива: префикс длины protobuf-varint (как delimited-формат protobuf)."""

    def __init__(self, max_frame: int = 64 * 1024 * 1024):
        self.max_frame = max_frame

    def encode(self, payload: bytes) -> bytes:
        n = len(payload)
        if n > self.max_frame:
            raise ValueError(f"кадр {n} превышает max_frame {self.max_frame}")
        out = bytearray()
        v = n
        while True:
            b = v & 0x7F
            v >>= 7
            out.append(b | (0x80 if v else 0))
            if not v:
                break
        return bytes(out) + payload

    def extract(self, buffer: bytearray) -> List[bytes]:
        frames: List[bytes] = []
        while True:
            n = 0
            shift = 0
            header = 0
            done = False
            for i in range(len(buffer)):
                b = buffer[i]
                n |= (b & 0x7F) << shift
                shift += 7
                header = i + 1
                if not (b & 0x80):
                    done = True
                    break
                if shift > 63:
                    raise ValueError("повреждённый varint-префикс")
            if not done:
                break  # префикс не дочитан
            if n > self.max_frame:
                raise ValueError(f"объявленная длина кадра {n} превышает max_frame")
            total = header + n
            if len(buffer) < total:
                break
            frames.append(bytes(buffer[header:total]))
            del buffer[:total]
        return frames
