# DEDUP_MATRIX — 开放 PR 对照（2026-12-04 实测）

## 开放 PR 清单

| PR | 分支 | 文件数 | 与本单交集 | 处置 |
|---|---|---|---|---|
| #2354 support-transform | zcode/goal-spatial-support-scale-20261128 | 39 | `tests/quality/snapshots/api_contract_fields.json`（唯一交集） | 合并顺序 **#2354 → 本 PR**；rebase 后 `API_CONTRACT_FIELDS_UPDATE=1` 重刷快照吸收其端点 |

#2354 的其余 38 文件（app/api/routes/support_transform.py、app/services/support_transform/*、app/main.py、app/tools/__init__.py、frontend/app/page.tsx、i18n 等）与本单改动集**零交集**（本单未动 app/main.py、app/tools/__init__.py——只读了它们的 ADR 注释）。

## 与并行波次（P2–P5 prompt 占用面）的对照

| 波次 | 占用面 | 本单触碰 | 结论 |
|---|---|---|---|
| P2 | `app/services/atlas_batch/**` | **零改动**（manifest.py/qa.py 的 ADR-0317 注释按边界跳过，DECISIONS D6） | 干净 |
| P3 | `app/services/workflow_runtime/{compare,templates}.py`、新路由、`frontend/components/workflow/**`、`frontend/lib/workflow/**` | 零改动 | 干净 |
| P4 | `app/extensions/**`、`app/tools/**`、`scripts/pi_doctor.py`、矩阵 C20 | 零改动 | 干净 |
| P5 | `vendor/pi`、`scripts/build-vendor-pi.sh`、`docs/PI_UPSTREAM_SENTINEL.md`、矩阵 §3 | **唯一让步**：PI_UPSTREAM_SENTINEL.md 4 处 markdown 链接目标改仓库相对（DECISIONS D9，oracle 冲突裁决） | 披露给 P5 |
| — | 新 ADR 编号 0323 起归 P2–P5 | 本单仅用 0320/0321/0322 | 干净 |

## 已合并工作重叠核查

任务书五包对应的 master 侧既有工作：#2316（map-comparison 端点）、#2344（model-authoring 5 端点）、#2351（workflows 3 端点）——本单只登记其快照与 TS 镜像，不重复实现；#2346（journey registry drift 修复）与 #2349（`playwright/test` import 迁移）已修掉历史红灯根因，本单 WP2 的复现确认的是其后的 j9 几何碰撞 + 射线 miss 残留。
