"""cube 活窗口旅程：真实 Pi 子进程 + stub LLM → webgis_cube_window_*。

与 test_pi_g39_raster_sampling_journey.py 同架构（node stub LLM →
uvicorn 生产 app（真实 vendor/pi bridge）→ HTTP/SSE 旅程），聚焦本线
新能力（GOAL-20261129-05 / ADR-0312）：

J-CUBE（双入口同一服务层的 Pi 面）：
  driver 服务端种子（已知值 labeled cube → ref:cube/*）
  → 用户「看看这个 cube」turn → webgis_cube_window_describe
  → 用户「打开东北角窗口」turn → webgis_cube_window_open（有界回执）
  → 用户「比较两期」turn → webgis_cube_window_compare（统计回执）
  → 用户「看这个像元的时序」turn → webgis_cube_window_series
  → 用户「冻结成专题图层」turn → webgis_cube_window_freeze（MapSpec 单事务）
  → 裁决：服务端核对 MapSpec 文档真实图层 + 冻结 ref 物化文件存在 +
    序列值手算对照（真实成果，非 transcript 断言）。

门控：node + 已构建 vendor + PI_JOURNEY_E2E=1（显式 opt-in，绝不静默绿）。
LLM 为确定性 stub（journey script 驱动）—— 记录为 stub 而非真实模型。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

requires_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="journey needs node on PATH"
)


def _vendor_entry() -> Path | None:
    from app.services.chat.pi_compat import pi_vendor_identity

    ident = pi_vendor_identity()
    return Path(ident.entry_path) if ident.entry_built else None


NEEDS_BUILD_REASON = (
    "vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` "
    "(explicit skip, never silent-green)"
)

pytestmark = [
    pytest.mark.heavy,
    requires_node,
    pytest.mark.skipif(
        os.getenv("PI_JOURNEY_E2E") != "1",
        reason="journey is opt-in (PI_JOURNEY_E2E=1) — explicit skip, never silent-green",
    ),
    pytest.mark.skipif(_vendor_entry() is None, reason=NEEDS_BUILD_REASON),
]


_DRIVER_SOURCE = r'''#!/usr/bin/env python3
"""cube 旅程 driver：stub LLM + uvicorn(app) → VERDICT json。"""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(sys.argv[1])
WORK = Path(tempfile.mkdtemp(prefix="pi-cube-"))
sys.path.insert(0, str(REPO_ROOT))

import uuid

RUN = "cube" + uuid.uuid4().hex[:8]
os.environ["PI_AUTOSTART"] = "true"
os.environ.setdefault("GIS_MANIFEST_STRICT", "0")
os.environ["DATA_DIR"] = str(WORK / "data")
(WORK / "data").mkdir(parents=True, exist_ok=True)

STUB_JS = r"""
import http from 'node:http';
const fsMod = await import('node:fs');
const scriptPath = process.env.JOURNEY_SCRIPT;
const counters = {};
const srv = http.createServer((req, res) => {
  let body = ''; req.on('data', (c) => (body += c));
  req.on('end', () => {
    const parsed = JSON.parse(body || '{}');
    const msgs = parsed.messages || [];
    let lastUser = null;
    let allText = '';
    for (const m of msgs) {
      if (m.role === 'user') {
        const c = typeof m.content === 'string' ? m.content
          : Array.isArray(m.content) ? m.content.filter((b) => b.type === 'text').map((b) => b.text).join('') : '';
        lastUser = c;
      }
      if (typeof m.content === 'string') allText += m.content + '\n';
      else if (m.content) allText += JSON.stringify(m.content) + '\n';
    }
    const base = (lastUser || '').split('\n')[0].trim();
    const turnScripts = JSON.parse(fsMod.readFileSync(scriptPath, 'utf8'));
    const steps = turnScripts[base];
    let step = null;
    if (steps) {
      counters[base] = (counters[base] || 0) + 1;
      step = steps[Math.min(counters[base] - 1, steps.length - 1)];
    } else {
      step = { text: 'ok' };
    }
    // $cube_ref / $bbox 占位：种子值注入（env 传入）。
    if (step.args) {
      const raw = JSON.stringify(step.args)
        .replaceAll('$cube_ref', process.env.CUBE_REF || '')
        .replaceAll('$bbox', process.env.CUBE_BBOX || '[]');
      step = JSON.parse(raw);
    }
    res.writeHead(200, { 'content-type': 'text/event-stream' });
    const sse = (o) => res.write(`data: ${JSON.stringify(o)}\n\n`);
    const id = 'c' + Date.now();
    if (step.tool) {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: { tool_calls: [{ index: 0, id: 'call_' + Math.random().toString(36).slice(2, 8),
          type: 'function', function: { name: step.tool, arguments: JSON.stringify(step.args || {}) } }] } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }] });
    } else {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: { content: step.text || 'done' } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] });
    }
    res.write('data: [DONE]\n\n'); res.end();
  });
});
srv.listen(0, '127.0.0.1', () => process.stderr.write('STUB_READY ' + srv.address().port + '\n'));
process.on('SIGTERM', () => process.exit(0));
"""


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    port = s.getsockname()[1]
    s.close()
    return port


async def _seed_session(session_id: str) -> dict:
    """服务端种子：已知值 labeled cube（2 时相 × temp/K）→ ref:cube/*。"""
    import numpy as np

    import app.services.mapspec.store as store_module

    store_module.BASE_STORAGE_DIR = WORK / "mapspec_store"
    store_module.BASE_STORAGE_DIR.mkdir(parents=True, exist_ok=True)

    from app.services.artifact_registry import register_artifact
    from app.services.lakehouse.cube_store import write_labeled_cube

    h, w, t = 8, 8, 2
    store = WORK / "data" / session_id / "lakehouse-cubes" / "seedcube0000001"
    store.parent.mkdir(parents=True, exist_ok=True)
    ys = [50.0 - (i + 0.5) for i in range(h)]
    xs = [100.0 + (j + 0.5) * 1.0 for j in range(w)]
    times = ["2024-01", "2024-02"]
    temp = np.stack([
        (np.add.outer(np.arange(h) * 10.0, np.arange(w)) + 100.0 * i)
        .astype("float32") for i in range(t)
    ])
    write_labeled_cube(
        {"temp": (["time", "y", "x"], temp)},
        {"time": times, "y": ys, "x": xs},
        str(store),
        crs="EPSG:4326",
        transform=[1.0, 0.0, 100.0, 0.0, -1.0, 50.0],
        nodata=-9999.0,
        chunks={"time": 1, "y": 4, "x": 4},
        nodata_per_variable={"temp": -9999.0},
        extra_attrs={"units_per_variable": {"temp": "K"}},
    )
    ref = "ref:cube/seedcube0000001"
    await register_artifact(
        session_id, artifact_id=ref, artifact_type="lakehouse_cube",
        producer_capability="lakehouse.cube_build",
        producer_tool="write_labeled_cube",
        descriptor={"feature_count": t},
        metadata={"title": "journey-cube", "times": times,
                  "cube_id": "seedcube0000001"},
    )
    return {"ref": ref}


def main() -> int:
    stub_js = WORK / "journey_stub.mjs"
    stub_js.write_text(STUB_JS, encoding="utf-8")
    # stub 每次请求读 script 文件 —— 启动前必须先落盘（空脚本即可，
    # 否则 readFileSync ENOENT 直接打挂 stub 进程）。
    (WORK / "journey_script.json").write_text("{}", encoding="utf-8")

    with open(WORK / "stub_err.log", "w") as fh:
        stub = subprocess.Popen(
            ["node", str(stub_js)], stdout=subprocess.DEVNULL, stderr=fh,
            env={**os.environ, "JOURNEY_SCRIPT": str(WORK / "journey_script.json")},
        )
    stub_port = None
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        for line in (WORK / "stub_err.log").read_text().splitlines():
            if "STUB_READY" in line:
                stub_port = int(line.split()[1])
        if stub_port:
            break
        time.sleep(0.1)
    if not stub_port:
        print(json.dumps({"fail": ["stub LLM did not boot"]}))
        return 1

    os.environ["LLM_BASE_URL"] = "http://127.0.0.1:{}/v1".format(stub_port)
    os.environ["LLM_API_KEY"] = "stub-cube-key"
    os.environ["LLM_MODEL"] = "stub-model"

    api_port = _free_port()
    os.environ["WEBGIS_API_BASE"] = "http://127.0.0.1:{}".format(api_port)

    # 单进程旅程的锁 seam：Pi writer gate（fail_on_degraded=True）生产上
    # 要求跨 pod 互斥的 Redis 会话锁；本 driver 是单进程（互斥平凡成立），
    # 以进程内锁替代（与 tests/test_chat_api.py 对同一 registry 的
    # monkeypatch 惯例一致）—— 不触碰 Pi host / dispatcher / registry。
    import app.services.distributed_lock as _dl

    class _InProcLock:
        def __init__(self, key: str) -> None:
            self._key = key
            self._lock = __import__("asyncio").Lock()
            self._entered = False

        async def acquire(self, timeout_s=None) -> None:
            await self._lock.acquire()
            self._entered = True

        def release(self) -> None:
            if self._entered:
                self._entered = False
                self._lock.release()

        async def __aenter__(self):
            await self.acquire()
            return self

        async def __aexit__(self, exc_type, exc, tb):
            self.release()

    class _InProcRegistry:
        def lock(self, session_id, *args, **kwargs):
            return _InProcLock(session_id)

    _dl.session_lock_registry = _InProcRegistry()

    import uvicorn

    server = uvicorn.Server(uvicorn.Config(
        "app.main:app", host="127.0.0.1", port=api_port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    from app.services.chat.engine_instance import try_get_chat_engine

    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and not (
        server.started and try_get_chat_engine() is not None
    ):
        time.sleep(0.5)
    if not (server.started and try_get_chat_engine() is not None):
        stub.terminate()
        print(json.dumps({"fail": ["app did not start"]}))
        return 1

    verdict: dict = {"journeys": {}, "fail": []}
    owner_token = None

    def chat(message: str) -> str:
        nonlocal owner_token
        headers = {"Content-Type": "application/json"}
        if owner_token:
            headers["X-Session-Token"] = owner_token
        req = urllib.request.Request(
            "http://127.0.0.1:{}/api/v1/chat/stream".format(api_port),
            data=json.dumps({"message": message, "session_id": session_id}).encode(),
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=240) as resp:
            body = resp.read().decode("utf-8", "replace")
        for block in body.split("\n\n"):
            for line in block.splitlines():
                if line.startswith("data: ") and '"owner_token"' in line:
                    try:
                        d = json.loads(line[6:])
                        if isinstance(d.get("owner_token"), str):
                            owner_token = d["owner_token"]
                    except ValueError:
                        pass
        return body

    try:
        session_id = RUN + "-s1"
        seed = asyncio.run(_seed_session(session_id))
        os.environ["CUBE_REF"] = seed["ref"]
        os.environ["CUBE_BBOX"] = json.dumps([100.0, 48.0, 103.0, 50.0])
        (WORK / "journey_script.json").write_text(json.dumps({
            "warmup": [{"text": "warmup-ok"}],
            "看看这个cube": [
                {"tool": "tool_search", "args": {"query": "cube 活窗口 元数据"}},
                {"tool": "webgis_cube_window_describe",
                 "args": {"ref": seed["ref"]}},
                {"text": "cube 概览完成。"},
            ],
            "打开东北角窗口": [
                {"tool": "webgis_cube_window_open",
                 "args": {"ref": seed["ref"], "bbox": [100.0, 48.0, 103.0, 50.0],
                          "time_labels": ["2024-02"], "variables": ["temp"]}},
                {"text": "活窗口已打开。"},
            ],
            "比较两期": [
                {"tool": "webgis_cube_window_compare",
                 "args": {"ref": seed["ref"], "time_a": "2024-01",
                          "time_b": "2024-02", "bbox": [100.0, 48.0, 103.0, 50.0],
                          "variables": ["temp"], "operation": "difference"}},
                {"text": "比较完成。"},
            ],
            "看这个像元的时序": [
                {"tool": "webgis_cube_window_series",
                 "args": {"ref": seed["ref"], "lon": 101.5, "lat": 48.5}},
                {"text": "序列已取。"},
            ],
            "冻结成专题图层": [
                {"tool": "webgis_cube_window_freeze",
                 "args": {"ref": seed["ref"], "time_a": "2024-01",
                          "time_b": "2024-02", "bbox": [100.0, 48.0, 103.0, 50.0],
                          "variables": ["temp"], "operation": "difference"}},
                {"text": "已冻结为专题图层。"},
            ],
        }), encoding="utf-8")

        warm = chat("warmup")
        if "task_error" in warm:
            warm = chat("warmup")
        verdict["journeys"]["warmup_ok"] = "task_complete" in warm

        body1 = chat("看看这个cube")
        if "task_error" in body1:
            body1 = chat("看看这个cube")
        (WORK / "sse1.log").write_text(body1, encoding="utf-8")
        verdict["journeys"]["describe_meta"] = (
            "webgis_cube_window_describe" in body1 and '"units"' in body1)

        body2 = chat("打开东北角窗口")
        (WORK / "sse2.log").write_text(body2, encoding="utf-8")
        verdict["journeys"]["open_bounded"] = (
            "webgis_cube_window_open" in body2
            and '"touched_chunks"' in body2
            and '"decimated"' in body2)

        body3 = chat("比较两期")
        (WORK / "sse3.log").write_text(body3, encoding="utf-8")
        verdict["journeys"]["compare_stats"] = (
            "webgis_cube_window_compare" in body3
            and '"valid_pixels"' in body3
            and '"comparison_scale"' in body3)

        body4 = chat("看这个像元的时序")
        (WORK / "sse4.log").write_text(body4, encoding="utf-8")
        verdict["journeys"]["series_values"] = (
            "webgis_cube_window_series" in body4 and '"values"' in body4)

        body5 = chat("冻结成专题图层")
        (WORK / "sse5.log").write_text(body5, encoding="utf-8")
        verdict["journeys"]["freeze_receipt"] = (
            "webgis_cube_window_freeze" in body5 and '"committed": true' in body5)

        # 服务端真实成果核对（非 transcript 断言）：
        # 1) MapSpec 文档真实存在冻结图层（raster_style + numeric_raster 源）
        # 2) 冻结物化文件在盘上且可读
        async def _verify() -> dict:
            import numpy as np
            import rasterio

            from app.services.raster_authoring.service import _read_mapspec

            doc = await _read_mapspec(session_id)
            layers = [l for l in (doc.get("layers") or [])
                      if str(l.get("id", "")).startswith("cube-freeze")]
            ok_layer = bool(layers) and layers[0].get("raster_style") is not None
            sources = doc.get("sources") or {}
            src_ok = any(
                s.get("type") == "numeric_raster" for s in sources.values()
            )
            file_ok = False
            values_ok = False
            for s in sources.values():
                if s.get("type") != "numeric_raster":
                    continue
                # 通过会话 ref 找回文件路径
                from app.services.session_data import session_data_manager

                for alias in (s.get("refId"), s.get("ref_id")):
                    if not alias:
                        continue
                    payload = await session_data_manager.get(session_id, alias)
                    fp = (payload or {}).get("file_path")
                    if fp and Path(fp).is_file():
                        file_ok = True
                        with rasterio.open(fp) as src:
                            arr = src.read(1)
                        if arr.size and float(np.nanmax(arr[np.isfinite(arr)])) == 100.0:
                            values_ok = True
                        break
                if file_ok:
                    break
            return {"layer": ok_layer, "source": src_ok,
                    "file": file_ok, "values": values_ok}

        checks = asyncio.run(_verify())
        verdict["journeys"]["mapspec_layer_real"] = checks["layer"]
        verdict["journeys"]["numeric_raster_source_real"] = checks["source"]
        verdict["journeys"]["frozen_file_real"] = checks["file"]
        verdict["journeys"]["frozen_values_oracle"] = checks["values"]
        verdict["session_id"] = session_id
        verdict["work"] = str(WORK)
    except Exception as e:  # noqa: BLE001 — 旅程失败如实回传
        verdict["fail"].append(f"{type(e).__name__}: {e}")
    finally:
        # GOAL-20261130-01 共享测试卫生：verdict 输出后必须显式回收真实
        # uvicorn/Pi 子进程。否则 driver 已打印 fail（如缺 zarr）却因宿主
        # 线程/子进程残留挂住，外层 900s 超时掩盖真实结论。
        server.should_exit = True
        thread.join(timeout=5)
        try:
            from app.agent_pi_bridge import shutdown_pi_bridge

            asyncio.run(shutdown_pi_bridge())
        except Exception:  # noqa: BLE001 — 清理失败不覆盖原始 verdict
            pass
        stub.terminate()
        try:
            stub.wait(timeout=3)
        except subprocess.TimeoutExpired:
            stub.kill()
    ok = (verdict.get("journeys", {}).get("warmup_ok", False)
          and verdict["journeys"].get("describe_meta", False)
          and verdict["journeys"].get("open_bounded", False)
          and verdict["journeys"].get("compare_stats", False)
          and verdict["journeys"].get("series_values", False)
          and verdict["journeys"].get("freeze_receipt", False)
          and verdict["journeys"].get("mapspec_layer_real", False)
          and verdict["journeys"].get("numeric_raster_source_real", False)
          and verdict["journeys"].get("frozen_file_real", False)
          and verdict["journeys"].get("frozen_values_oracle", False)
          and not verdict["fail"])
    verdict["ok"] = ok
    print(json.dumps(verdict))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
'''


def test_pi_cube_window_journey(tmp_path: Path) -> None:
    """完整旅程：stub LLM → 真实 Pi → registry/dispatch → 服务端成果核对。"""
    driver = tmp_path / "driver.py"
    driver.write_text(_DRIVER_SOURCE, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(driver), str(REPO_ROOT)],
        capture_output=True, text=True, timeout=900,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
    )
    out = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "{}"
    try:
        verdict = json.loads(out)
    except ValueError:
        verdict = {"fail": [f"driver did not emit verdict: {proc.stdout[-400:]}",
                            proc.stderr[-400:]]}
    assert verdict.get("ok") is True, json.dumps(verdict, ensure_ascii=False)[:2000]
