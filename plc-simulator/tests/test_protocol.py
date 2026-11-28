# -*- coding: utf-8 -*-
"""协议层单测：模板渲染、帧尾、回复分类。"""

import unittest

from plc_simulator.core.protocol import (FrameTail, ProtocolFormat, ReplyKind,
                                         RenderContext, classify_reply,
                                         frame_tail_bytes, render_payload,
                                         render_template)


class RenderTest(unittest.TestCase):
    def test_seq_and_unknown_variable(self):
        ctx = RenderContext(conn_label="PLC-A#0", seq=3)
        self.assertEqual(render_template("T1,{seq},{unknown}", ctx), "T1,3,{unknown}")

    def test_conn_variable(self):
        ctx = RenderContext(conn_label="PLC-T2#5", seq=1)
        self.assertEqual(render_template("{conn}", ctx), "PLC-T2#5")

    def test_barcode_is_four_hex(self):
        ctx = RenderContext()
        out = render_template("{barcode}", ctx)
        self.assertEqual(len(out), 4)
        int(out, 16)  # 不是合法十六进制就会抛错


class PayloadTest(unittest.TestCase):
    @staticmethod
    def _ctx(seq=1):
        return RenderContext(conn_label="C#0", seq=seq)

    def test_text_without_tail(self):
        data = render_payload("T2.1,{seq}", ProtocolFormat.TEXT,
                              FrameTail.NONE, "", self._ctx(7))
        self.assertEqual(data, b"T2.1,7")

    def test_text_with_lf_and_crlf(self):
        for tail, expect in ((FrameTail.LF, b"T2.1,1\n"),
                             (FrameTail.CRLF, b"T2.1,1\r\n")):
            data = render_payload("T2.1,{seq}", ProtocolFormat.TEXT, tail, "",
                                  self._ctx())
            self.assertEqual(data, expect)

    def test_custom_tail_escapes(self):
        self.assertEqual(frame_tail_bytes(FrameTail.CUSTOM, "\\r\\n"), b"\r\n")
        self.assertEqual(frame_tail_bytes(FrameTail.CUSTOM, "\\t"), b"\t")
        self.assertEqual(frame_tail_bytes(FrameTail.CUSTOM, "\\\\"), b"\\")

    def test_json_payload_is_compact_object(self):
        data = render_payload('{ "busy": 0, "seq": {seq} }', ProtocolFormat.JSON,
                              FrameTail.NONE, "", self._ctx(9))
        self.assertEqual(data, b'{"busy":0,"seq":9}')

    def test_json_non_object_rejected(self):
        with self.assertRaises(ValueError):
            render_payload("T2.1,{seq}", ProtocolFormat.JSON, FrameTail.NONE, "",
                           self._ctx())

    def test_hex_payload(self):
        # {seq} 按十进制展开，10 -> "10" 正好是合法两字符十六进制
        data = render_payload("00 AA {seq}", ProtocolFormat.HEX,
                              FrameTail.NONE, "", self._ctx(10))
        self.assertEqual(data, b"\x00\xaa\x10")

    def test_hex_invalid_rejected(self):
        with self.assertRaises(ValueError):
            render_payload("ZZ", ProtocolFormat.HEX, FrameTail.NONE, "", self._ctx())


class ClassifyTest(unittest.TestCase):
    def _kind(self, raw: bytes) -> ReplyKind:
        return classify_reply(raw, ProtocolFormat.TEXT)[0]

    def test_busy(self):
        self.assertIs(self._kind(b'{"busy":1}'), ReplyKind.BUSY)
        self.assertIs(self._kind(b'{"busy":1,"message":"BUSY"}'), ReplyKind.BUSY)

    def test_frame_queue_full(self):
        self.assertIs(self._kind(b'{"busy":1,"message":"FRAME_QUEUE_FULL"}'),
                      ReplyKind.FRAME_QUEUE_FULL)
        self.assertIs(self._kind(b"WARN FRAME_QUEUE_FULL now"),
                      ReplyKind.FRAME_QUEUE_FULL)

    def test_ready_sync(self):
        self.assertIs(self._kind(b'{"busy":0}'), ReplyKind.READY_SYNC)

    def test_text_result(self):
        self.assertIs(self._kind(b"2,00AA,OK"), ReplyKind.RESULT)

    def test_unknown_and_empty(self):
        self.assertIs(self._kind(b"OK"), ReplyKind.UNKNOWN)
        self.assertIs(self._kind(b"   "), ReplyKind.UNKNOWN)

    def test_json_result(self):
        self.assertIs(self._kind(b'{"code":0,"barcode":"00AA"}'), ReplyKind.RESULT)


if __name__ == "__main__":
    unittest.main()
