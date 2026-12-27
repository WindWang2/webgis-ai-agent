"""R4 F166 补全回归：webhook 整次出站（含响应头阶段）硬墙钟预算。

修复前 ``requests`` 的 ``(connect, read)`` 超时只约束单次 socket recv 间隔：
端点慢速滴流响应头（或响应头无限期不发完）可让 ``session.post`` 永不返回，
长期占住 Celery worker。现在整段出站跑在有界并发的 daemon worker 中，调用线程
在预算到期即抛 ``ReadTimeout``（→ ``REASON_TIMEOUT``）并立即释放；并发许可
只由真正退出的 worker 归还，绝不因超时把许可提前代还而无限堆线程。
"""
from __future__ import annotations

import threading
import time

import pytest
import requests

from app.models.workflow_notification_outbound import REASON_TIMEOUT
from app.services.workflow_runtime import notification_delivery as ND


class _BlockingHeaderSession:
    """``session.post`` 模拟卡在响应头阶段：忽略 close，直到测试放行才结束。"""

    def __init__(self, gate: threading.Event, entered: threading.Event, finished: threading.Event):
        self._gate = gate
        self._entered = entered
        self._finished = finished
        self.closed = False

    def post(self, *args, **kwargs):
        self._entered.set()
        try:
            self._gate.wait(timeout=5.0)
            raise RuntimeError("late header completion must not be seen by the caller")
        finally:
            self._finished.set()

    def close(self):
        self.closed = True


def _install_session(monkeypatch, factory):
    import app.services.data_fabric.security as sec

    monkeypatch.setattr(sec, "make_safe_session", factory)


def test_f166_stuck_response_headers_hit_hard_wall_clock(monkeypatch):
    gate, entered, finished = threading.Event(), threading.Event(), threading.Event()
    sessions: list[_BlockingHeaderSession] = []

    def _factory(**kwargs):
        s = _BlockingHeaderSession(gate, entered, finished)
        sessions.append(s)
        return s

    _install_session(monkeypatch, _factory)
    try:
        started = time.monotonic()
        with pytest.raises(requests.exceptions.ReadTimeout):
            ND.http_post_signed(
                "https://hooks.example.io/wh", body="{}", secret_digest="ab" * 32,
                timeout_s=5.0, wall_clock_s=0.25,
            )
        elapsed = time.monotonic() - started

        assert entered.is_set()  # 确实卡在 session.post（响应头）阶段
        assert elapsed < 2.0     # 调用线程在硬墙钟附近立即释放，未等 gate
        assert sessions and all(s.closed for s in sessions)
        assert ND._reason_from_exception(requests.exceptions.ReadTimeout("x")) == REASON_TIMEOUT
    finally:
        gate.set()
        finished.wait(timeout=2.0)


def test_f226_timeout_returns_slot_so_new_request_can_proceed(monkeypatch):
    """R5 F226(a)：超时后槽位归还，不再被卡住的 worker 永久占用；
    同时 worker 退出时的幂等归还不会重复释放许可。"""
    monkeypatch.setattr(ND, "_INFLIGHT_HTTP_SLOTS", threading.BoundedSemaphore(1))
    gate, entered, finished = threading.Event(), threading.Event(), threading.Event()
    started_workers: list[int] = []

    class _Session:
        calls = 0

        def post(self, *args, **kwargs):
            type(self).calls += 1
            if type(self).calls == 1:
                started_workers.append(1)
                entered.set()
                try:
                    gate.wait(timeout=5.0)
                finally:
                    finished.set()
            return type("R", (), {
                "status_code": 204,
                "headers": {},
                "raw": type("Raw", (), {"stream": lambda self, *args, **k: iter(()), "connection": None})(),
                "close": lambda self: None,
            })()

        def close(self):
            pass

    _install_session(monkeypatch, lambda **kw: _Session())

    with pytest.raises(requests.exceptions.ReadTimeout):
        ND.http_post_signed(
            "https://hooks.example.io/a", body="{}", secret_digest="ab" * 32,
            timeout_s=5.0, wall_clock_s=0.2,
        )
    assert len(started_workers) == 1

    # 第一个 worker 仍卡着（gate 未放行），但超时已归还槽位 → 新请求立即成功
    status, _ = ND.http_post_signed(
        "https://hooks.example.io/b", body="{}", secret_digest="ab" * 32,
        timeout_s=5.0, wall_clock_s=0.5,
    )
    assert status == 204

    gate.set()  # 放行第一个 worker；其退出时不得二次归还许可
    assert finished.wait(timeout=2.0)
    time.sleep(0.05)
    # 槽位仍可用（未因双归还把 BoundedSemaphore 撑破/计数错乱）
    status, _ = ND.http_post_signed(
        "https://hooks.example.io/c", body="{}", secret_digest="ab" * 32,
        timeout_s=5.0, wall_clock_s=0.5,
    )
    assert status == 204
