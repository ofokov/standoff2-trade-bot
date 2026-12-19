"""Загрузка protobuf-классов Standoff 2 из so2-api-dump/descriptors.pb.

Мы НЕ генерируем классы protoc и НЕ переписываем схемы вручную. Вместо этого
берём авторитетный FileDescriptorSet (descriptors.pb), собранный из тех же
.proto-файлов, и строим классы в рантайме через DescriptorPool.

Результат: модули-псевдонимы `<name>_pb2` (marketplace_message_pb2, rpc_message_pb2,
common_message_pb2, inventory_message_pb2, ...), у которых атрибуты — классы
сообщений и значения enum, как у обычных сгенерированных модулей. Так остальной
код (`from .proto import marketplace_message_pb2 as mp`) работает без изменений и
без зависимости от protoc.
"""
from __future__ import annotations

import os
import sys
import types
from typing import Dict, List

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory


def _find_descriptors_path() -> str:
    env = os.environ.get("SO2_DESCRIPTORS")
    if env and os.path.exists(env):
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    # .../Standoff2TradeBot/so2_market/proto -> repo root .../standoff2
    repo_root = os.path.abspath(os.path.join(here, "..", "..", ".."))
    candidates = [
        os.path.join(repo_root, "so2-api-dump", "descriptors.pb"),
        os.path.join(here, "descriptors.pb"),  # если положить рядом
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    raise FileNotFoundError(
        "Не найден descriptors.pb. Укажите путь через переменную окружения "
        "SO2_DESCRIPTORS или положите файл рядом с so2_market/proto/."
    )


def _topo_sort(files: List[descriptor_pb2.FileDescriptorProto]
               ) -> List[descriptor_pb2.FileDescriptorProto]:
    by_name = {f.name: f for f in files}
    ordered: List[descriptor_pb2.FileDescriptorProto] = []
    seen = set()

    def visit(f):
        if f.name in seen:
            return
        seen.add(f.name)
        for dep in f.dependency:
            if dep in by_name:
                visit(by_name[dep])
        ordered.append(f)

    for f in files:
        visit(f)
    return ordered


def _module_name_from_file(file_name: str) -> str:
    base = os.path.basename(file_name)
    if base.endswith(".proto"):
        base = base[:-6]
    return base + "_pb2"


def _build() -> Dict[str, types.ModuleType]:
    fds = descriptor_pb2.FileDescriptorSet()
    with open(_find_descriptors_path(), "rb") as fh:
        fds.ParseFromString(fh.read())

    pool = descriptor_pool.DescriptorPool()
    for f in _topo_sort(list(fds.file)):
        try:
            pool.Add(f)
        except TypeError:
            # файл уже добавлен (повтор зависимости) — пропускаем
            pass

    modules: Dict[str, types.ModuleType] = {}

    def module_for(file_name: str) -> types.ModuleType:
        mod_name = _module_name_from_file(file_name)
        full = f"{__name__}.{mod_name}"
        if full in modules:
            return modules[full]
        mod = types.ModuleType(full)
        modules[full] = mod
        sys.modules[full] = mod
        return mod

    # Проходим по всем файлам и наполняем их модули классами и enum-значениями.
    for f in fds.file:
        mod = module_for(f.name)
        fd = pool.FindFileByName(f.name)
        # Сообщения (включая получение классов фабрикой).
        for msg_name, msg_desc in fd.message_types_by_name.items():
            setattr(mod, msg_name, message_factory.GetMessageClass(msg_desc))
        # Enum: кладём и сам «контейнер», и отдельные значения как int.
        for enum_name, enum_desc in fd.enum_types_by_name.items():
            setattr(mod, enum_name, _EnumWrapper(enum_desc))
            for value in enum_desc.values:
                setattr(mod, value.name, value.number)

    return modules


class _EnumWrapper:
    """Простой доступ к значениям enum по имени: Range.DAY -> 1, плюс .Name(n)."""
    def __init__(self, enum_desc):
        self._by_name = {v.name: v.number for v in enum_desc.values}
        self._by_num = {v.number: v.name for v in enum_desc.values}
        for name, num in self._by_name.items():
            setattr(self, name, num)

    def Name(self, number: int) -> str:
        return self._by_num.get(number, str(number))

    def Value(self, name: str) -> int:
        return self._by_name[name]


# Строим один раз при импорте пакета и публикуем модули в sys.modules,
# чтобы работало `from so2_market.proto import marketplace_message_pb2`.
_MODULES = _build()
globals().update({name.rsplit(".", 1)[-1]: mod for name, mod in _MODULES.items()})

__all__ = [name.rsplit(".", 1)[-1] for name in _MODULES]
