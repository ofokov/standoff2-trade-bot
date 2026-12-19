import unittest

from so2_market.proto import marketplace_message_pb2 as mp
from so2_market import codec
from so2_market.errors import RpcError, UnknownCompressionError
from so2_market.proto import rpc_message_pb2 as rpc
from so2_market.tests.helpers import make_response, make_exception_response


class TestCodec(unittest.TestCase):
    def test_encode_request_fields(self):
        req_msg = mp.CreatePurchaseRequestBySaleRequest(saleId="abc")
        r = codec.encode_request("MarketplaceRemoteService",
                                 "CreatePurchaseRequestBySale", 12, [req_msg])
        self.assertEqual(r.serviceName, "MarketplaceRemoteService")
        self.assertEqual(r.methodName, "CreatePurchaseRequestBySale")
        self.assertEqual(r.methodId, 12)
        self.assertEqual(len(r.params), 1)
        # param.one должен десериализоваться обратно в тот же запрос
        back = mp.CreatePurchaseRequestBySaleRequest()
        back.ParseFromString(r.params[0].one)
        self.assertEqual(back.saleId, "abc")

    def test_decode_response_roundtrip(self):
        resp = mp.CreatePurchaseRequestBySaleResponse(purchaseRequestId="req-1")
        raw = make_response(resp)
        out = codec.decode_response(raw, mp.CreatePurchaseRequestBySaleResponse)
        self.assertEqual(out.purchaseRequestId, "req-1")

    def test_decode_response_exception(self):
        raw = make_exception_response(code=2, exc_id=99, params={"x": "y"})
        with self.assertRaises(RpcError) as ctx:
            codec.decode_response(raw, mp.CreatePurchaseRequestBySaleResponse)
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(ctx.exception.params, {"x": "y"})

    def test_decode_void_response(self):
        raw = make_response(None)
        out = codec.decode_response(raw, mp.CancelRequestResponse)
        self.assertIsNotNone(out)  # пустой, но валидный объект

    def test_compression_without_decompressor_raises(self):
        rm = rpc.ResponseMessage()
        rm.compressedInstance.uncompressedLength = 10
        rm.compressedInstance.payload = b"\x01\x02\x03"
        with self.assertRaises(UnknownCompressionError):
            codec.decode_response(rm.SerializeToString(),
                                  mp.GetMarketplaceSettingsResponse)


if __name__ == "__main__":
    unittest.main()
