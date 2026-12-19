# Standoff 2 — API Dump

![version](https://img.shields.io/badge/game-1.2.0-orange)
![protocol](https://img.shields.io/badge/protocol-protobuf-blue)

Дамп клиентского API Standoff 2 (Bolt API), версия игры **1.2.0**.

## Содержимое

| Файл | Описание |
|---|---|
| `api_methods.json` | RPC-методы удалённых сервисов: класс, метод, токены, типы запроса и ответа |
| `event_listeners.json` | Серверные события и интерфейсы-слушатели |
| `protos/` | `.proto`-схемы сообщений (+ стандартные `google/protobuf`) |
| `descriptors.pb` | Скомпилированный `FileDescriptorSet` со всеми схемами |
| `protobuf_manifest.json` | Манифест protobuf-типов |
| `skins_enum.py` | Python-enum всех скинов, медалей и предметов с их ID |
| `manifest.json` | Сводка дампа и SHA-256 исходников |

## Статистика

- **50** сервисов, **206** методов
- **23** слушателя, **91** событие
- **44** `.proto`-файла, **1 048** сообщений
- **3 621** ID скинов и предметов

## Как использовать

```bash
# сгенерировать классы из схем (пример для Python)
protoc -I protos --python_out=out protos/*.proto
```

```python
from skins_enum import Skin
print(Skin(100).name)  # MedalAssistanceBronze
```


*Только для образовательных и исследовательских целей. Все права на игру принадлежат Axlebolt.*
