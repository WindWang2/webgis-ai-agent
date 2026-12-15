# BASELINE — GOAL-20261214-P1-GATE-TAIL-DERIVED-CHANGELOG

- 基线：`origin/master @ 8e78987a183a73c279abd8dd0260b9665908a36f`（2026-12-14，实测 `git rev-parse origin/master` 一致；与任务书快照比对：无漂移）
- worktree：`/home/kevin/projects/webgis/wt-20261214-p1`（分支 `zcode/p1-gate-tail-derived-changelog-20261214-8e78987a`，自 origin/master 创建）
- Python：主 checkout 复用 `.venv`（`/home/kevin/projects/webgis/webgis-ai-agent/.venv`，Python 3.12.15；抽查 `filelock 4.5.1` / `soupsieve 4.1.4` 与 `requirements.lock:111/515` 一致；`schemathesis 4.36.0` + `httpx 0.29.0` 按 contract.yml:60 同款约束 `uv pip install -c requirements.lock schemathesis httpx` 补装）
- 开局三读实测：
  - `git log origin/master --first-parent --oneline -25`：顶端 8e78987a1（#2438）、f0236fa21（#2439）、961eed57f（#2440）、029fc4c79（#2437）…
  - `gh pr list --state open`：0 个；`gh issue list --state open`：13 个（#2422–#2434）——与任务书「已核对事实」一致
  - 关键文件已读：`tests/unit/api_contract/test_schemathesis.py`（全文）、`app/main.py:1030-1168`（RateLimitMiddleware + :1138 add_middleware(240/60s)）、`app/core/rate_limiter.py`（全文，:256 get_rate_limiter 单例入口、:259 非 Memory 早退）、`.github/workflows/contract.yml`、`.github/workflows/derived-artifacts-refresh.yml`、`scripts/refresh_derived_artifacts.py`（409 行）、`CHANGELOG.md` 0.1.13 节、`.goal-loop-ledger.md` 尾部格式
- 红灯证据（基线状态实测，2026-12-14）：
  - 本地复现：`pytest tests/unit/api_contract/test_schemathesis.py -q` → `FAILED ...test_contract_fuzz_no_5xx_and_conformance[GET /api/v1/version]`，`1 failed, 5 passed`（191.76s）——与 CI run 49187139691（提交 a851f4f87，代码树同 master）双腿同型
  - 根因链：模糊面 5 操作 × 30 例连续请求共享同一 client IP 的 240/60s 全局桶（`app/main.py:1138`）→ 越预算 → 429（RATE_LIMITED 信封，OpenAPI 只声明 200）
  - 次生发现：失败登录渐进延迟（ADR-0139 P6，`app/api/routes/auth.py:286-288` → `app/core/password_policy.py:104-121`，第 4 次失败起 8s 封顶指数延迟）在限流旁路后把 login fuzz 顶到 186s，贴爆 `pytest.ini` 的 `timeout = 180`
- WP2：`gh workflow run derived-artifacts-refresh.yml --ref master` → run **49317149607**（2026-12-14T15:05:50Z dispatch，账号执行器并发 ~1，排队中）
