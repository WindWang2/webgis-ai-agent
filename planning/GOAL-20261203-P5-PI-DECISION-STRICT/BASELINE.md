# BASELINE — GOAL-20261203-P5-PI-DECISION-STRICT（2026-12-04 实测）

## 基线偏移记录

| 项 | 目标书陈述（bf00e4a10） | 实测（2026-12-04） | 处置 |
|---|---|---|---|
| origin/master | `bf00e4a10`（2026-12-03） | `ca20baee6`（merge-base 仍为 `bf00e4a10`，线性前移） | 分支基于 `ca20baee6` 创建，重新核对了事实 |
| vendor pin | v1.7.0（`fb0fe823`） | `git -C vendor/pi describe --tags` = `v1.7.0`，gitlink `fb0fe823539f6d04850f6e34748c01f01f212e1f` 不变 | 无偏移 |
| open PR 占用 | #2344/#2343/#2345 未合并 | **三者已全部合入 master**（9ec9c9991 / e53c687d7 / d7c16abef）；现 open 仅 #2347（P1）、#2348（P3） | #2347 占 CHANGELOG.md、ADR-0301/0305/0308-0311、journey 测试、XFAIL_LEDGER、workflows、依赖一致性脚本；#2348 占制图/atlas 链。与本文目标所有权（矩阵 C20、pi_doctor.py、pi_decision*、test_pi_native_surface.py、ADR-0318）**零交集**。原边界中 #2344/#2343 占用文件虽已合入，仍按边界保守不触碰 |
| surface 工具面 | 619 tools / native 7 / deferred 612 | **668 tools / native 7 / deferred 661** | WP2 的「529 个工具」「252/529 待注解」须在新基线重新实测，以实测为准 |
| 决策辅助注入点 | `pi_decision_wiring.py:43` | `set_decision_assist_transport` 存在（新 master 文件行号 ~44），生产默认 `transport=None` → no_provider 确定性回落 | 无偏移，接口未变 |

## pi_doctor 六域基线（vendor 构建：BUILD_EXIT=0，node v24.21.0）

```
✔ vendor     PASS  pin ok (v1.7.0-0-gfb0fe8235); floor v1.5.1; version 1.7.0 (entry_probe); manifest consistent; capabilities 16/16
✔ build      PASS  rpc entry ready (bundle); node v24.21.0; manifest consistent
✔ extension  PASS  loads clean; registers 2 tools
✔ surface    PASS  668 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=668; exposure direct=7 deferred=661
✔ rpc        PASS  handshake/turn/settled ok; events: agent_start,turn_start,message_start,message_end,message_update,tool_execution_start,tool_execution_end,turn_end,agent_end,agent_settled
✔ env        PASS  bridge secret resolvable; entry self-contained

runtime mode: native — vocabulary shared with /health.agent_runtime_mode
pi_doctor: no FAIL (WARN allowed) — vendored Pi runtime healthy
```

完整输出：`BASELINE_PIDOCTOR.txt`（同目录）。

## 环境备注

- worktree：`/home/kevin/projects/webgis/wt-p5`（分支 `zcode/p5-pi-decision-strict-20261203-bf00e4a1`）
- vendor 已构建（`.build-manifest.json` pin fb0fe8235，entry sha16 8dcf943a18701ec1）
- Python 环境：复用主 checkout `.venv`（`../webgis-ai-agent/.venv/bin/python`，py3.12，含 pydantic_settings）；worktree 内全部 pytest / pi_doctor / ruff 均用该解释器
- JWT_SECRET_KEY / LLM_API_KEY 警告为既有环境噪音，不影响诊断
