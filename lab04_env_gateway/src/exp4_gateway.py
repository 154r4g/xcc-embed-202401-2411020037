#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实验4 串口上报与手机网页监测 —— 电脑端串口/HTTP 网关。

用法：
    python exp4_gateway.py --simulate            # 无硬件演示，标准库即可
    python exp4_gateway.py --port COM5           # 真实串口，需要 pyserial
    python exp4_gateway.py --port COM5 --host 0.0.0.0 --http-port 8765

设计要点：
  * 网页请求只读内存快照，不打开串口、不触发采样；
  * 只缓存最新有效 ENV，ERR 保留旧值并置错误标志；
  * 超过 7.0 s 无有效样本标记过期，断开时绝不显示“正常”；
  * 历史最多 180 条，仅存内存；
  * POST /api/sync 立即返回 202，只有收到匹配的 TIME ... SYNC 才置成功。
"""
from __future__ import annotations

import argparse
import json
import math
import queue
import socket
import sys
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

APP_DIR = Path(__file__).resolve().parent
PAGE_PATH = APP_DIR / "exp4_page.html"

STALE_SECONDS = 7.0
HISTORY_MAX = 180
PROBE_TIMEOUT = 0.6
TIME_TIMEOUT = 2.5
RECONNECT_SECONDS = 2.0


# ---------------------------------------------------------------------------
# 协议编解码（7 字节下行 + ASCII 上行解析）
# ---------------------------------------------------------------------------
def build_time_frame(dt: datetime) -> bytes:
    """7 字节下行帧：年-2000, 月, 日, 时, 分, 秒, XOR。"""
    if not (2000 <= dt.year <= 2099):
        raise ValueError("year outside 2000..2099")
    body = bytes([
        dt.year - 2000, dt.month, dt.day,
        dt.hour, dt.minute, dt.second,
    ])
    checksum = 0
    for b in body:
        checksum ^= b
    return body + bytes([checksum])


def decode_time_frame(frame: bytes) -> Tuple[Optional[datetime], str]:
    """校验并解析 7 字节帧；返回 (datetime, error)。"""
    if len(frame) != 7:
        return None, "LEN"
    body, checksum = frame[:6], frame[6]
    x = 0
    for b in body:
        x ^= b
    if x != checksum:
        return None, "CHECKSUM"
    year = 2000 + body[0]
    month, day, hour, minute, second = body[1], body[2], body[3], body[4], body[5]
    if not (1 <= month <= 12 and 1 <= day <= 31 and hour <= 23 and minute <= 59 and second <= 59):
        return None, "RANGE"
    try:
        dt = datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None, "RANGE"
    return dt, ""


def parse_line(line: str) -> Tuple[str, List[str]]:
    """按英文逗号切分，返回 (type, fields)。"""
    text = line.strip("\r\n\x00 \t")
    if not text:
        return "", []
    parts = [p.strip() for p in text.split(",")]
    return parts[0].upper(), parts[1:]


# ---------------------------------------------------------------------------
# 状态与缓存
# ---------------------------------------------------------------------------
@dataclass
class Sample:
    seq: int
    temp: int
    humi: int
    uptime_ms: int
    wall_time: datetime
    mono_time: float

    def as_dict(self) -> Dict[str, Any]:
        return {
            "seq": self.seq,
            "temp": self.temp,
            "humi": self.humi,
            "uptime_ms": self.uptime_ms,
            "time": self.wall_time.strftime("%Y-%m-%d %H:%M:%S"),
        }


class GatewayState:
    """线程安全的状态容器：串口线程写，HTTP 线程读。"""

    def __init__(self, port_name: str = "SIM", simulated: bool = False) -> None:
        self.lock = threading.RLock()
        self.port_name = port_name
        self.simulated = simulated
        self.connected = False
        self.connection_detail = "正在打开串口…" if not simulated else "模拟设备已连接"
        self.last_sample: Optional[Sample] = None
        self.last_valid_rx: Optional[float] = None
        self.sensor_error: Optional[str] = None
        self.sensor_error_detail = ""
        self.sensor_error_time: Optional[datetime] = None
        self.history: deque = deque(maxlen=HISTORY_MAX)
        self.device_time: Optional[str] = None
        self.device_time_source: Optional[str] = None
        self.device_time_rx: Optional[datetime] = None
        self.stats = {"env": 0, "err": 0, "ack": 0, "time": 0, "bad": 0, "unknown": 0}
        self.started = datetime.now()
        self._probe_event = threading.Event()
        self._time_event = threading.Event()
        self._time_payload: Optional[Dict[str, Any]] = None
        self._sync_reject: Optional[str] = None
        self.sync: Dict[str, Any] = {
            "state": "idle",
            "request_id": None,
            "target": None,
            "message": "尚未校时",
            "updated": None,
        }

    # -- 串口连接状态 ------------------------------------------------------
    def set_connected(self, connected: bool, detail: str = "") -> None:
        with self.lock:
            self.connected = connected
            if detail:
                self.connection_detail = detail
            if not connected:
                self._probe_event.set()
                self._time_event.set()
                if self.sync["state"] in ("queued", "probing", "sending", "waiting"):
                    self._finish_failure_locked("串口断开，校时未完成")

    # -- 业务消息 ----------------------------------------------------------
    def ingest_line(self, line: str) -> bool:
        kind, f = parse_line(line)
        if not kind:
            return False
        now = datetime.now()
        mono = time.monotonic()
        if kind == "ENV":
            return self._on_env(f, now, mono)
        if kind == "ERR":
            return self._on_err(f, now)
        if kind == "ACK":
            return self._on_ack(f)
        if kind == "TIME":
            return self._on_time(f, now)
        with self.lock:
            self.stats["unknown"] += 1
        return False

    def _on_env(self, f: List[str], now: datetime, mono: float) -> bool:
        if len(f) != 4:
            with self.lock:
                self.stats["bad"] += 1
            return False
        try:
            seq, temp, humi, uptime = int(f[0]), int(f[1]), int(f[2]), int(f[3])
        except ValueError:
            with self.lock:
                self.stats["bad"] += 1
            return False
        if not (0 <= seq <= 9999 and -40 <= temp <= 80 and 0 <= humi <= 100 and uptime >= 0):
            with self.lock:
                self.stats["bad"] += 1
            return False
        sample = Sample(seq, temp, humi, uptime, now, mono)
        with self.lock:
            self.last_sample = sample
            self.last_valid_rx = mono
            self.sensor_error = None
            self.sensor_error_detail = ""
            self.sensor_error_time = None
            self.stats["env"] += 1
            self.history.append(sample.as_dict())
        return True

    def _on_err(self, f: List[str], now: datetime) -> bool:
        if len(f) < 2:
            with self.lock:
                self.stats["bad"] += 1
            return False
        code = f[1].upper() or "UNKNOWN"
        detail = ",".join(f[2:]) if len(f) > 2 else ""
        with self.lock:
            self.sensor_error = code
            self.sensor_error_detail = detail
            self.sensor_error_time = now
            self.stats["err"] += 1
        return True

    def _on_ack(self, f: List[str]) -> bool:
        if len(f) < 2:
            with self.lock:
                self.stats["bad"] += 1
            return False
        cmd, result = f[0].upper(), f[1].upper()
        with self.lock:
            self.stats["ack"] += 1
            if cmd == "PROBE" and result == "READY":
                self._probe_event.set()
            elif cmd == "TIME":
                if result == "ACCEPTED":
                    self.sync["message"] = "设备已接受帧，等待 TIME 回读确认"
                elif result.startswith("REJECTED"):
                    self._sync_reject = result
                    self._time_payload = {"error": result}
                    self._time_event.set()
        return True

    def _on_time(self, f: List[str], now: datetime) -> bool:
        if len(f) < 3:
            with self.lock:
                self.stats["bad"] += 1
            return False
        date_s, time_s, source = f[0], f[1], f[2].upper()
        try:
            dt = datetime.strptime(f"{date_s} {time_s}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            with self.lock:
                self.stats["bad"] += 1
            return False
        with self.lock:
            self.device_time = dt.strftime("%Y-%m-%d %H:%M:%S")
            self.device_time_source = source
            self.device_time_rx = now
            self.stats["time"] += 1
            if source == "SYNC":
                self._time_payload = {"datetime": dt, "raw": f"{date_s} {time_s}"}
                self._time_event.set()
        return True

    # -- 快照 --------------------------------------------------------------
    def snapshot(self) -> Dict[str, Any]:
        now_mono = time.monotonic()
        now = datetime.now()
        with self.lock:
            age = None if self.last_valid_rx is None else max(0.0, now_mono - self.last_valid_rx)
            stale = age is not None and age > STALE_SECONDS
            if not self.connected:
                status, status_text = "disconnected", "设备断开"
            elif self.last_sample is None and self.sensor_error:
                status, status_text = "sensor_error", "传感器异常（无有效值）"
            elif self.last_sample is None:
                status, status_text = "waiting", "等待有效数据"
            elif stale:
                status, status_text = "stale", "数据过期"
            elif self.sensor_error:
                status, status_text = "sensor_error", "传感器异常"
            else:
                status, status_text = "ok", "正常"

            sample = self.last_sample.as_dict() if self.last_sample else None
            history = list(self.history)
            return {
                "app": "exp4-gateway",
                "version": "1.0",
                "simulated": self.simulated,
                "now": now.strftime("%Y-%m-%d %H:%M:%S"),
                "started": self.started.strftime("%Y-%m-%d %H:%M:%S"),
                "connected": self.connected,
                "connection_detail": self.connection_detail,
                "port": self.port_name,
                "status": status,
                "status_text": status_text,
                "stale": stale,
                "stale_threshold_s": STALE_SECONDS,
                "sample": sample,
                "sample_age_s": None if age is None else round(age, 2),
                "history": history,
                "history_max": HISTORY_MAX,
                "sensor_error": self.sensor_error,
                "sensor_error_detail": self.sensor_error_detail,
                "device_time": self.device_time,
                "device_time_source": self.device_time_source,
                "sync": dict(self.sync),
                "stats": dict(self.stats),
            }

    # -- 校时 --------------------------------------------------------------
    def start_sync(self) -> Tuple[Optional[str], str]:
        with self.lock:
            if not self.connected:
                return None, "not_connected"
            if self.sync["state"] in ("queued", "probing", "sending", "waiting"):
                return None, "busy"
            rid = uuid.uuid4().hex[:8]
            self.sync.update({
                "state": "queued",
                "request_id": rid,
                "target": None,
                "message": "已排队（HTTP 202），等待串口发送",
                "updated": datetime.now().strftime("%H:%M:%S"),
            })
            self._sync_reject = None
            self._time_payload = None
            self._probe_event.clear()
            self._time_event.clear()
            return rid, ""

    def sync_begin_probe(self) -> Optional[datetime]:
        with self.lock:
            if self.sync["state"] != "queued":
                return None
            target = datetime.now().replace(microsecond=0)
            self.sync.update({
                "state": "probing",
                "target": target.strftime("%Y-%m-%d %H:%M:%S"),
                "message": "已发送 0xFF 探测，等待 ACK,PROBE,READY",
                "updated": datetime.now().strftime("%H:%M:%S"),
            })
            return target

    def sync_set_state(self, state: str, message: str) -> None:
        with self.lock:
            if self.sync["state"] in ("success", "failed") and state in ("probing", "sending", "waiting"):
                return
            self.sync.update({
                "state": state,
                "message": message,
                "updated": datetime.now().strftime("%H:%M:%S"),
            })

    def wait_probe(self, timeout: float = PROBE_TIMEOUT) -> bool:
        return self._probe_event.wait(timeout)

    def wait_time(self, timeout: float = TIME_TIMEOUT) -> Optional[Dict[str, Any]]:
        self._time_event.wait(timeout)
        with self.lock:
            payload = self._time_payload
            self._time_payload = None
            return payload

    def finish_success(self, device_dt: datetime, target: datetime) -> bool:
        delta = (device_dt - target).total_seconds()
        if delta < 0 or delta > 1:
            self._finish_failure_locked(f"设备回读 {device_dt:%H:%M:%S} 与请求 {target:%H:%M:%S} 不一致")
            return False
        with self.lock:
            self.sync.update({
                "state": "success",
                "message": f"校时成功：设备回读 {device_dt:%H:%M:%S}",
                "updated": datetime.now().strftime("%H:%M:%S"),
            })
        return True

    def finish_failure(self, reason: str) -> None:
        self._finish_failure_locked(reason)

    def _finish_failure_locked(self, reason: str) -> None:
        with self.lock:
            self.sync.update({
                "state": "failed",
                "message": reason,
                "updated": datetime.now().strftime("%H:%M:%S"),
            })

    # -- 仅供模拟模式：填充趋势初值 ---------------------------------------
    def seed_history(self, count: int = 60, step_s: int = 2) -> None:
        now = datetime.now()
        base_temp, base_humi = 24, 48
        with self.lock:
            for i in range(count, 0, -1):
                temp = round(base_temp + 1.4 * math.sin(i / 16.0))
                humi = round(base_humi + 2.2 * math.sin(i / 19.0 + 0.7))
                t = now - timedelta(seconds=i * step_s)
                self.history.append({
                    "seq": (1000 - i) % 10000,
                    "temp": temp,
                    "humi": humi,
                    "uptime_ms": 0,
                    "time": t.strftime("%Y-%m-%d %H:%M:%S"),
                })
            self.last_sample = Sample(9999, base_temp, base_humi, 0, now, time.monotonic())
            self.last_valid_rx = time.monotonic()
            self.stats["env"] = count


# ---------------------------------------------------------------------------
# 传输层
# ---------------------------------------------------------------------------
class SimulatedTransport:
    """无硬件演示：按真实设备的行为回 ACK/TIME。"""

    def __init__(self, state: GatewayState, tick_s: float = 2.0) -> None:
        self.state = state
        self.tick_s = tick_s
        self.stop_event = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self.seq = 0
        self.device_dt = datetime.now().replace(microsecond=0)
        self.temp = 24
        self.humi = 48

    def start(self) -> None:
        self.state.set_connected(True, "模拟设备已连接（无硬件）")
        self.state.ingest_line(f"TIME,{self.device_dt:%Y-%m-%d},{self.device_dt:%H:%M:%S},BOOT")
        self.thread = threading.Thread(target=self._run, name="sim-device", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        next_sample = time.monotonic()
        next_time = time.monotonic() + 10
        while not self.stop_event.is_set():
            now = time.monotonic()
            if now >= next_sample:
                self.seq = (self.seq + 1) % 10000
                self.temp = round(24 + 1.4 * math.sin(self.seq / 16.0))
                self.humi = round(48 + 2.2 * math.sin(self.seq / 19.0 + 0.7))
                # 模拟设备时钟随运行缓慢前进（仅用于显示，不假装 RTC）
                self.device_dt = datetime.now().replace(microsecond=0)
                self.state.ingest_line(
                    f"ENV,{self.seq:04d},{self.temp},{self.humi},{int(now * 1000) % 1000000}"
                )
                next_sample += self.tick_s
            if now >= next_time:
                self.state.ingest_line(f"TIME,{self.device_dt:%Y-%m-%d},{self.device_dt:%H:%M:%S},PERIODIC")
                next_time += 10
            time.sleep(0.05)

    def probe(self) -> bool:
        self.state.ingest_line("ACK,PROBE,READY")
        return True

    def send_time(self, target: datetime) -> bool:
        # 模拟设备先校验帧，再应用；回读目标时间，故意延迟 150 ms 便于观察 202→success。
        try:
            frame = build_time_frame(target)
            dt, err = decode_time_frame(frame)
            if err:
                self.state.ingest_line(f"ACK,TIME,REJECTED_{err}")
                return False
        except ValueError:
            self.state.ingest_line("ACK,TIME,REJECTED_RANGE")
            return False
        time.sleep(0.15)
        self.state.ingest_line("ACK,TIME,ACCEPTED")
        self.device_dt = dt
        time.sleep(0.05)
        self.state.ingest_line(f"TIME,{dt:%Y-%m-%d},{dt:%H:%M:%S},SYNC")
        return True

    def close(self) -> None:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=1.0)


class SerialTransport:
    """真实串口：读线程负责组包，写操作加锁；断开后每 2 s 重试同一端口。"""

    def __init__(self, state: GatewayState, port: str, baud: int = 115200) -> None:
        self.state = state
        self.port = port
        self.baud = baud
        self.stop_event = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self.ser = None
        self.write_lock = threading.Lock()
        self._serial = None
        self._rx_buf = b""
        self._last_rx = 0.0
        self._was_connected = False
        self._last_open_error = ""

    def _load_pyserial(self):
        if self._serial is not None:
            return self._serial
        try:
            import serial  # type: ignore
        except ImportError:
            raise RuntimeError("真实串口模式需要 pyserial：pip install pyserial") from None
        self._serial = serial
        return serial

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name="serial-reader", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        try:
            serial = self._load_pyserial()
        except RuntimeError as exc:
            self.state.set_connected(False, str(exc))
            return
        while not self.stop_event.is_set():
            try:
                ser = serial.Serial(self.port, self.baud, timeout=0.1, write_timeout=0.5)
                self.ser = ser
                self._was_connected = True
                self.state.set_connected(True, f"{self.port} 已打开，{self.baud} 8N1")
                self._rx_buf = b""
                self._last_rx = time.monotonic()
                while not self.stop_event.is_set():
                    chunk = ser.read(64)
                    if chunk:
                        self._rx_buf += chunk
                        self._last_rx = time.monotonic()
                        self._consume_lines()
                    elif self._rx_buf and time.monotonic() - self._last_rx > 0.5:
                        # 半行超过 0.5 s 未补齐，丢弃，避免错误拼接下一条消息。
                        self._rx_buf = b""
            except Exception as exc:  # serial.SerialException / OSError
                self._last_open_error = str(exc)
                if self._was_connected:
                    self.state.set_connected(False, f"串口断开：{exc}；每 {RECONNECT_SECONDS:g} s 重试 {self.port}")
                else:
                    self.state.set_connected(False, f"无法打开 {self.port}：{exc}")
                self._was_connected = False
            finally:
                if self.ser is not None:
                    try:
                        self.ser.close()
                    except Exception:
                        pass
                    self.ser = None
            if self.stop_event.wait(RECONNECT_SECONDS):
                break
        self.state.set_connected(False, "串口线程已停止")

    def _consume_lines(self) -> None:
        while b"\n" in self._rx_buf:
            raw, self._rx_buf = self._rx_buf.split(b"\n", 1)
            line = raw.decode("ascii", errors="replace").strip("\r\x00 ")
            if line:
                self.state.ingest_line(line)

    def probe(self) -> bool:
        with self.write_lock:
            if self.ser is None:
                return False
            try:
                self.ser.write(b"\xff" * 8)
                self.ser.flush()
            except Exception:
                return False
        return self.state.wait_probe(PROBE_TIMEOUT)

    def send_time(self, target: datetime) -> bool:
        try:
            frame = build_time_frame(target)
        except ValueError:
            return False
        with self.write_lock:
            if self.ser is None:
                return False
            try:
                self.ser.write(frame)
                self.ser.flush()
            except Exception:
                return False
        return True

    def close(self) -> None:
        self.stop_event.set()
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
        if self.thread:
            self.thread.join(timeout=1.0)


# ---------------------------------------------------------------------------
# 校时工作线程
# ---------------------------------------------------------------------------
class SyncWorker(threading.Thread):
    def __init__(self, state: GatewayState, transport) -> None:
        super().__init__(name="sync-worker", daemon=True)
        self.state = state
        self.transport = transport
        self.jobs: "queue.Queue[str]" = queue.Queue()
        self.stop_event = threading.Event()

    def submit(self, request_id: str) -> None:
        self.jobs.put(request_id)

    def run(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            target = self.state.sync_begin_probe()
            if target is None:
                continue
            try:
                if not self.transport.probe():
                    self.state.finish_failure("0xFF 探测未收到 ACK,PROBE,READY，未发送校时帧")
                    continue
                self.state.sync_set_state("sending", "探测成功，发送 7 字节日期时间帧")
                if not self.transport.send_time(target):
                    self.state.finish_failure("串口写入失败，校时帧未发出")
                    continue
                self.state.sync_set_state("waiting", "已发送，等待 ACK,TIME 与 TIME 回读")
                payload = self.state.wait_time(TIME_TIMEOUT)
                if payload is None:
                    self.state.finish_failure("等待 TIME 超时：设备未确认，不能显示成功")
                elif payload.get("error"):
                    self.state.finish_failure(f"设备拒绝：{payload['error']}")
                else:
                    self.state.finish_success(payload["datetime"], target)
            except Exception as exc:
                self.state.finish_failure(f"校时异常：{exc}")

    def close(self) -> None:
        self.stop_event.set()


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "Exp4Gateway/1.0"
    protocol_version = "HTTP/1.1"
    state: GatewayState = None  # type: ignore
    page_bytes: bytes = b""
    worker: SyncWorker = None  # type: ignore

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, obj: Dict[str, Any]) -> None:
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, self.page_bytes, "text/html; charset=utf-8")
        elif path == "/api/status":
            self._json(200, self.state.snapshot())
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        else:
            self._json(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path != "/api/sync":
            self._json(404, {"error": "not_found"})
            return
        # 页面 POST 空体；如有 body 也读取并丢弃，避免 keep-alive 连接错位。
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length:
            self.rfile.read(length)
        rid, reason = self.state.start_sync()
        if reason == "not_connected":
            self._json(503, {"ok": False, "error": "not_connected",
                             "message": "串口未连接，未排队；请检查 USB 与端口"})
            return
        if reason == "busy":
            self._json(409, {"ok": False, "error": "busy",
                             "message": "上一次校时仍在进行，请等待 TIME 确认后再试"})
            return
        self.worker.submit(rid)
        self._json(202, {"ok": True, "queued": True, "request_id": rid,
                         "message": "HTTP 202 已排队；只有收到匹配的 TIME 才算成功"})

    def log_message(self, fmt: str, *args) -> None:
        # 保持控制台简洁；错误仍然打印。
        if args and str(args[0]).startswith(("4", "5")):
            sys.stderr.write("[http] " + (fmt % args) + "\n")


class GatewayServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


# ---------------------------------------------------------------------------
# 启动
# ---------------------------------------------------------------------------
def local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def load_page() -> bytes:
    if PAGE_PATH.exists():
        return PAGE_PATH.read_bytes()
    return ("<!doctype html><meta charset='utf-8'><h1>缺少 exp4_page.html</h1>"
            "<p>请把 exp4_page.html 与 exp4_gateway.py 放在同一目录。</p>").encode("utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="实验4 串口上报与手机网页监测网关")
    ap.add_argument("--port", default="SIM", help="串口名，如 COM5；--simulate 时忽略")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--simulate", action="store_true", help="无硬件模拟模式（标准库即可）")
    ap.add_argument("--seed-history", action="store_true", help="模拟模式预填趋势历史")
    ap.add_argument("--host", default="0.0.0.0", help="HTTP 绑定地址；手机访问用 0.0.0.0")
    ap.add_argument("--http-port", type=int, default=8765)
    args = ap.parse_args(argv)

    state = GatewayState(port_name="SIM" if args.simulate else args.port, simulated=args.simulate)
    if args.simulate:
        transport = SimulatedTransport(state)
        if args.seed_history:
            state.seed_history(180, 2)
    else:
        transport = SerialTransport(state, args.port, args.baud)

    Handler.state = state
    Handler.page_bytes = load_page()
    worker = SyncWorker(state, transport)
    Handler.worker = worker
    worker.start()
    transport.start()

    server = GatewayServer((args.host, args.http_port), Handler)
    ip = local_ip()
    print("=" * 64)
    print("实验4 串口上报与手机网页监测 —— 电脑端网关")
    print(f"模式      : {'模拟（无硬件）' if args.simulate else '真实串口 ' + args.port}")
    print(f"本机访问  : http://127.0.0.1:{args.http_port}")
    print(f"手机访问  : http://{ip}:{args.http_port}   （手机与电脑同一热点）")
    print("提示      : 网页每秒读缓存；POST /api/sync 返回 202 仅表示排队")
    print("=" * 64)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，正在退出…")
    finally:
        server.shutdown()
        server.server_close()
        worker.close()
        transport.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
