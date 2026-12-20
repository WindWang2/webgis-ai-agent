# BASELINE — GOAL-20261219-P6-PI-DECISION-COST-EGRESS-INDEX

日期：2026-12-19 夜

## 基线事实

- origin/master：`d8cd41025fc5e4ec4190a6988c8a46a980ddf82f`（任务书基线；启动实测一致）。
- 分支：`zcode/p6-pi-decision-cost-egress-index-20261219-d8cd4102`。
- vendor/pi gitlink：`23b38e60d3506a7fefc2b31db65e680f4d7a8350`；`git -C vendor/pi describe --tags` = `v1.10.0`。
- 下限：`PI_MIN_VENDOR_TAG` 仍为 v1.5.1（本波不改）。
- open PR：0；open issue：0（启动实测）。
- 任务书约束：不改 `index.mjs`、`agent_pi_bridge.py`、`pi_event_mapper.py`、`pi_turn_*`、python_exec、工作流通知、P4 出站策略文件、工作流文件、`CHANGELOG.md`。

## pi_doctor 基线

首次 `python scripts/pi_doctor.py` 用系统解释器执行：vendor/build/surface/rpc/env 因缺 `pydantic_settings` SKIP，exit 0（环境探针，非有效基线）。

改用主仓锁定 venv 后首次有效执行：build FAIL（rpc-entry 未构建）；按任务书允许运行一次 `bash scripts/build-vendor-pi.sh`，exit 0，生成 dist/bundle 与 `.build-manifest.json`（model-data cache miss → online 生成并收获 key `843110b7616ae3bb`）。

构建后基线 ` .venv/bin/python scripts/pi_doctor.py`：**exit 0，no FAIL**；vendor PASS（pin `v1.10.0-0-g23b38e60d`、floor v1.5.1、entry_probe 1.10.0、manifest consistent、capabilities 17/17）；build PASS；extension PASS；surface PASS（683 tools、native 7/7、strict_ratio 639/683=93.6%、tier2 headroom 1522、surface headroom 1372）；rpc PASS（握手/turn/settled ok）；env PASS；continuation PASS；runtime mode: native。完整输出存 `/tmp/p6-pi-doctor-baseline-built.txt`（收尾时摘要进 PR_BODY）。

## 决策辅助离线对照（改动前）

改动前用 `run_evaluation()` 实跑并落盘 `baseline_decision_assist_eval.json`：real 15 / asked 4 / synthetic_tie 3 / injected 4；规则回归 `[]`；naive_task_identity 1.0；healthy fallback 0.0；injected fallback 1.0；latency p50 30.4ms / p95 34.51ms / max 34.51ms。上一波仓库快照同为 asked=4、回归=[]、一致率=1.0、injected=1.0。
