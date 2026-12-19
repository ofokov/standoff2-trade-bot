"""Проверка соответствия КАЖДОГО поля сгенерированных классов исходным
.proto-файлам (требование 3).

Парсим marketplace_message.proto, для каждого message собираем пары
(имя поля -> номер поля), включая поля внутри oneof и map-поля, исключая
значения enum и вложенные message/enum. Затем сверяем с DESCRIPTOR.fields
сгенерированного класса.
"""
import os
import re
import unittest

from so2_market.proto import marketplace_message_pb2 as mp

HERE = os.path.dirname(os.path.abspath(__file__))
# .../standoff2/Standoff2TradeBot/so2_market/tests -> .../standoff2
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
PROTO = os.path.join(REPO_ROOT, "so2-api-dump", "protos", "marketplace_message.proto")

_FIELD_RE = re.compile(
    r'^\s*(?:repeated\s+|optional\s+)?'
    r'(?:map\s*<[^>]+>|\.?[\w.]+)\s+'
    r'(\w+)\s*=\s*(\d+)\s*(?:\[[^\]]*\])?\s*;'
)


def parse_proto_messages(path):
    """Возвращает {message_name: {field_name: field_number}} для верхнеуровневых
    message. Вложенные enum/message и значения oneof-обёртки обрабатываются."""
    with open(path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    messages = {}
    stack = []            # стек (kind, name) для message; None для enum
    cur_fields = None

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        m_msg = re.match(r'^message\s+(\w+)\s*\{', stripped)
        m_enum = re.match(r'^enum\s+(\w+)\s*\{', stripped)
        m_oneof = re.match(r'^oneof\s+(\w+)\s*\{', stripped)

        if m_enum:
            stack.append(("enum", m_enum.group(1)))
        elif m_msg:
            name = m_msg.group(1)
            # учитываем только верхнеуровневые message (не вложенные)
            if not any(k == "message" for k, _ in stack):
                cur_fields = {}
                messages[name] = cur_fields
            stack.append(("message", name))
        elif m_oneof:
            stack.append(("oneof", m_oneof.group(1)))
        else:
            # поле считаем, только если мы внутри message (не enum) на его уровне
            inside_enum = any(k == "enum" for k, _ in stack)
            inside_msg = any(k == "message" for k, _ in stack)
            # не считать поля вложенного message как поля верхнего
            msg_depth = sum(1 for k, _ in stack if k == "message")
            if inside_msg and not inside_enum and msg_depth == 1:
                fm = _FIELD_RE.match(line)
                if fm and cur_fields is not None:
                    cur_fields[fm.group(1)] = int(fm.group(2))

        # обработка закрывающих скобок (может быть несколько на строке)
        closes = stripped.count("}")
        for _ in range(closes):
            if stack:
                stack.pop()
        i += 1

    return messages


class TestFieldParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proto_messages = parse_proto_messages(PROTO)

    def test_proto_file_exists(self):
        self.assertTrue(os.path.exists(PROTO), f"Не найден {PROTO}")

    def test_every_field_matches(self):
        checked = 0
        mismatches = []
        for name, fields in self.proto_messages.items():
            gen = getattr(mp, name, None)
            if gen is None or not hasattr(gen, "DESCRIPTOR"):
                continue
            desc_fields = {f.name: f.number for f in gen.DESCRIPTOR.fields}
            if fields != desc_fields:
                mismatches.append(f"{name}: proto={fields} generated={desc_fields}")
            else:
                checked += 1
        self.assertFalse(mismatches, "Несоответствия полей:\n" + "\n".join(mismatches))
        # убедимся, что реально что-то проверили
        self.assertGreaterEqual(checked, 15, f"Проверено слишком мало сообщений: {checked}")


if __name__ == "__main__":
    unittest.main()
