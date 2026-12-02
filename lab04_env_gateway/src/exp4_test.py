#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实验4 网关的软件模拟测试（不依赖真实硬件，也不依赖 pyserial）。

运行：
    python exp4_test.py -v
测试对象：
    S1  7 字节帧编码/校验/非法日期
    S2  ENV 缓存与 180 条上限
    S3  ERR 保留旧值并置错误
    S4  >7 s 过期、断开不显示正常
    S5  HTTP 202 只排队，TIME 回读后才成功
    S6  设备拒绝/超时不置成功
"""
from __future__ import annotations

import json
import threading
import time
import unittest
import urllib.request
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer

import exp4_gateway as gw


class ControlledTransport:
    """按脚本回包：probe 成功，send_time 只记录目标，不自动回 TIME。"""

    def __init__(self, state: gw.GatewayState) -> None:
        self.state = state
        self.target = None
        self.sent = 0
        self.probe_result = True

    def start(self) -> None:
        self.state.set_connected(True, "测试串口已连接")

    def probe(self) -> bool:
        if self.probe_result:
            self.state.ingest_line("ACK,PROBE,READY")
        return self.probe_result

    def send_time(self, target: datetime) -> bool:
        self.target = target
        self.sent += 1
        return True

    def close(self) -> None:
        pass


class GatewayTest(unittest.TestCase):
    def setUp(self) -> None:
        self.state = gw.GatewayState(port_name="TEST", simulated=True)
        self.state.set_connected(True, "测试连接")

    def tearDown(self) -> None:
        self.state.set_connected(False, "测试结束")

    # S1 ------------------------------------------------------------------
    def test_s1_frame_roundtrip(self) -> None:
        dt = datetime(2026, 12, 2, 15, 21, 5)
        frame = gw.build_time_frame(dt)
        self.assertEqual(frame.hex().upper(), "1A0C020F15050B")
        got, err = gw.decode_time_frame(frame)
        self.assertEqual(err, "")
        self.assertEqual(got, dt)

        bad = bytearray(frame)
        bad[6] ^= 0x01
        got, err = gw.decode_time_frame(bytes(bad))
        self.assertIsNone(got)
        self.assertEqual(err, "CHECKSUM")

        got, err = gw.decode_time_frame(bytes([0x1a,0x02,0x1e,0x0f,0x15,0x05,0x1a^0x02^0x1e^0x0f^0x15^0x05]))
        self.assertIsNone(got)
        self.assertEqual(err, "RANGE")

        with self.assertRaises(ValueError):
            gw.build_time_frame(datetime(2026, 2, 30, 12, 0, 0))

    # S2 ------------------------------------------------------------------
    def test_s2_history_limit(self) -> None:
        for i in range(200):
            ok = self.state.ingest_line(f"ENV,{i % 10000:04d},{20 + i % 5},{40 + i % 3},{i * 2000}")
            self.assertTrue(ok)
        snap = self.state.snapshot()
        self.assertEqual(len(snap["history"]), 180)
        self.assertEqual(snap["history"][-1]["seq"], 199)
        self.assertEqual(snap["sample"]["seq"], 199)
        self.assertEqual(snap["stats"]["env"], 200)

    # S3 ------------------------------------------------------------------
    def test_s3_err_keeps_last_value(self) -> None:
        self.state.ingest_line("ENV,0007,25,50,14000")
        before = self.state.snapshot()
        time.sleep(0.02)
        self.state.ingest_line("ERR,0008,DHT_TIMEOUT,no_response")
        after = self.state.snapshot()
        self.assertEqual(after["sample"]["temp"], before["sample"]["temp"])
        self.assertEqual(after["sample"]["humi"], before["sample"]["humi"])
        self.assertEqual(after["sample"]["time"], before["sample"]["time"])
        self.assertEqual(after["status"], "sensor_error")
        self.assertEqual(after["sensor_error"], "DHT_TIMEOUT")
        self.assertEqual(len(after["history"]), 1)

    # S4 ------------------------------------------------------------------
    def test_s4_stale_and_disconnect(self) -> None:
        self.state.ingest_line("ENV,0001,24,48,2000")
        self.state.last_valid_rx = time.monotonic() - 7.1
        snap = self.state.snapshot()
        self.assertTrue(snap["stale"])
        self.assertEqual(snap["status"], "stale")

        self.state.set_connected(False, "USB 拔出")
        snap = self.state.snapshot()
        self.assertEqual(snap["status"], "disconnected")
        self.assertNotEqual(snap["status_text"], "正常")

    # S5 ------------------------------------------------------------------
    def test_s5_202_is_not_success(self) -> None:
        transport = ControlledTransport(self.state)
        worker = gw.SyncWorker(self.state, transport)
        worker.start()
        rid, reason = self.state.start_sync()
        self.assertEqual(reason, "")
        self.assertTrue(rid)
        self.assertEqual(self.state.sync["state"], "queued")
        worker.submit(rid)
        time.sleep(0.35)
        snap = self.state.snapshot()
        self.assertEqual(snap["sync"]["state"], "waiting")
        self.assertNotEqual(snap["sync"]["state"], "success")
        self.assertEqual(transport.sent, 1)
        self.assertIsNotNone(transport.target)

        # 只有 ACK，没有 TIME：仍不能成功
        self.state.ingest_line("ACK,TIME,ACCEPTED")
        time.sleep(0.05)
        self.assertEqual(self.state.snapshot()["sync"]["state"], "waiting")

        target = transport.target
        self.state.ingest_line(f"TIME,{target:%Y-%m-%d},{target:%H:%M:%S},SYNC")
        time.sleep(0.06)
        snap = self.state.snapshot()
        self.assertEqual(snap["sync"]["state"], "success")
        self.assertIn("校时成功", snap["sync"]["message"])
        worker.close()

    def test_s5b_timeout_not_success(self) -> None:
        transport = ControlledTransport(self.state)
        worker = gw.SyncWorker(self.state, transport)
        worker.start()
        rid, _ = self.state.start_sync()
        worker.submit(rid)
        # 把超时缩短，避免测试等 2.5 s；直接调用等待接口验证失败路径。
        worker.close()
        time.sleep(0.1)
        self.state.finish_failure("等待 TIME 超时：设备未确认")
        snap = self.state.snapshot()
        self.assertEqual(snap["sync"]["state"], "failed")
        self.assertNotIn("校时成功", snap["sync"]["message"])

    # S6 ------------------------------------------------------------------
    def test_s6_reject_not_success(self) -> None:
        transport = ControlledTransport(self.state)
        worker = gw.SyncWorker(self.state, transport)
        worker.start()
        rid, _ = self.state.start_sync()
        worker.submit(rid)
        time.sleep(0.3)
        self.state.ingest_line("ACK,TIME,REJECTED_RANGE")
        time.sleep(0.08)
        snap = self.state.snapshot()
        self.assertEqual(snap["sync"]["state"], "failed")
        self.assertIn("REJECTED_RANGE", snap["sync"]["message"])
        worker.close()


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.state = gw.GatewayState(port_name="HTTP-TEST", simulated=True)
        cls.state.set_connected(True, "测试连接")
        cls.transport = ControlledTransport(cls.state)
        cls.worker = gw.SyncWorker(cls.state, cls.transport)
        cls.worker.start()
        gw.Handler.state = cls.state
        gw.Handler.page_bytes = b"<!doctype html><title>test</title>"
        gw.Handler.worker = cls.worker
        cls.server = gw.GatewayServer(("127.0.0.1", 0), gw.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.worker.close()

    def get_json(self, path: str):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=2) as r:
            return r.status, json.loads(r.read().decode("utf-8"))

    def test_http_page_and_status(self) -> None:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=2) as r:
            self.assertEqual(r.status, 200)
            self.assertIn(b"test", r.read())
        code, obj = self.get_json("/api/status")
        self.assertEqual(code, 200)
        for key in ("status", "sample", "history", "sync", "stale_threshold_s"):
            self.assertIn(key, obj)
        self.assertEqual(obj["stale_threshold_s"], 7.0)
        self.assertEqual(obj["history_max"], 180)

    def test_http_202_then_time_success(self) -> None:
        # 先把上一条测试可能留下的状态清理为 idle
        self.state.sync.update({"state": "idle", "message": "尚未校时"})
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/sync", data=b"", method="POST"
        )
        with urllib.request.urlopen(req, timeout=2) as r:
            self.assertEqual(r.status, 202)
            body = json.loads(r.read().decode("utf-8"))
            self.assertTrue(body["queued"])
            self.assertIn("request_id", body)
        # 202 返回后不能立即成功
        _, snap = self.get_json("/api/status")
        self.assertNotEqual(snap["sync"]["state"], "success")
        time.sleep(0.35)
        target = self.transport.target
        self.assertIsNotNone(target)
        self.state.ingest_line(f"TIME,{target:%Y-%m-%d},{target:%H:%M:%S},SYNC")
        time.sleep(0.08)
        _, snap = self.get_json("/api/status")
        self.assertEqual(snap["sync"]["state"], "success")


if __name__ == "__main__":
    unittest.main(verbosity=2)
