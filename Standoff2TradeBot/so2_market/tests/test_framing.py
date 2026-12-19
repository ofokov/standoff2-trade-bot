import unittest

from so2_market.framing import LengthPrefixFraming, VarintPrefixFraming


class _FramingContract:
    make = None  # переопределяется

    def test_roundtrip_single(self):
        f = self.make()
        payload = b"hello-protobuf-bytes"
        buf = bytearray(f.encode(payload))
        self.assertEqual(f.extract(buf), [payload])
        self.assertEqual(len(buf), 0)

    def test_multiple_frames_in_one_buffer(self):
        f = self.make()
        a, b, c = b"a", b"bb", b"ccc"
        buf = bytearray(f.encode(a) + f.encode(b) + f.encode(c))
        self.assertEqual(f.extract(buf), [a, b, c])

    def test_partial_frame_waits(self):
        f = self.make()
        payload = b"0123456789"
        full = f.encode(payload)
        buf = bytearray(full[:-3])          # не хватает хвоста
        self.assertEqual(f.extract(buf), [])  # кадр не готов
        buf.extend(full[-3:])                # дослали хвост
        self.assertEqual(f.extract(buf), [payload])

    def test_byte_by_byte(self):
        f = self.make()
        payload = b"stream"
        full = f.encode(payload)
        buf = bytearray()
        out = []
        for i in range(len(full)):
            buf.append(full[i])
            out.extend(f.extract(buf))
        self.assertEqual(out, [payload])

    def test_empty_payload(self):
        f = self.make()
        buf = bytearray(f.encode(b""))
        self.assertEqual(f.extract(buf), [b""])


class TestLengthPrefix(_FramingContract, unittest.TestCase):
    make = staticmethod(lambda: LengthPrefixFraming(prefix_bytes=4, byteorder="big"))


class TestLengthPrefixLE2(_FramingContract, unittest.TestCase):
    make = staticmethod(lambda: LengthPrefixFraming(prefix_bytes=2, byteorder="little"))


class TestVarintPrefix(_FramingContract, unittest.TestCase):
    make = staticmethod(lambda: VarintPrefixFraming())

    def test_large_varint_length(self):
        f = VarintPrefixFraming()
        payload = b"x" * 200  # длина >127 => многобайтовый varint
        buf = bytearray(f.encode(payload))
        self.assertEqual(f.extract(buf), [payload])


if __name__ == "__main__":
    unittest.main()
