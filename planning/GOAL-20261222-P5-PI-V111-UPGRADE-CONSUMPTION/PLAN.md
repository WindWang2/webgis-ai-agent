# PLAN — GOAL-20261222-P5-PI-V111-UPGRADE-CONSUMPTION

> 依赖约束：v1.11.0 git 对象需 github 恢复（后台连通环）；其余均可离线推进。

## 阶段 0（已完成）环境与基线
- worktree/venv/开局三读 ✓；vendor/pi 本地克隆检出 v1.10.0 ✓
- 基线构建 #1 EXIT=0（npmmirror + 种子缓存）✓
- doctor 基线全 PASS ✓；预算 CLI 基线 ✓（`pi_doctor.baseline.txt` / `budget.baseline.txt`）

## 阶段 1（网络恢复后）WP1 哨兵复跑
1. `git -C vendor/pi fetch origin --tags --force`（补 v1.11.0 + main）
2. `python scripts/pi_upstream_sentinel.py --from v1.10.0 --to v1.11.0 --output <planning>/sentinel-v1.10.0-to-v1.11.0-20261223.md`
3. `python scripts/pi_upstream_sentinel.py --from v1.10.0 --to main --output <planning>/sentinel-v1.10.0-to-main-20261223.md`
4. 结果写 `docs/PI_UPSTREAM_SENTINEL.md` 新 §15/§16；发布说明四段逐条甄别表进哨兵节

## 阶段 2 WP2 六步升级（构建 #2）
1. gitlink → `968e93846beaa5c881d32ed95dd8b7be072e323f`（mode 160000）+ checkout 哨兵测试推进
2. v1.11.0 模型数据：优先在线（models.dev 恢复）→ 否则 pi-ai@1.11.0 tarball（npmmirror）提取
   `dist/providers/data/*.json + .manifest.json` 收割进 `vendor-build-cache/models/<新键>/`（build 脚本头注
   明示的官方离线通道）→ `build --reinstall`
3. doctor 无 FAIL + 预算字段与基线逐字节比对（tier2 headroom=1522 / surface headroom=1360）
4. 两份契约测试 + golden 比对；5. `PI_JOURNEY_E2E=1` stub 旅程
6. C1–C36 逐项复核（哨兵四文档/modes/rpc/constrained-sampling 零 diff 自证）+ 增量记账 C37+
7. 发布守卫：正式 tag（release 正文 + npmmirror 时间戳 + API 恢复后补 prerelease/draft 核验）

## 阶段 3 WP3+WP4 消费评估与落地
- subagent×2 只读：宿主消费面梳理 + 决策辅助↔Pi 决策模型对接可行性
- a–f 六项四栏表（上游事实=release 正文+v1.11.0 源码实读；宿主影响=检索证据；实验；裁决）
- 落地 ≤2 项「消费」；其余写触发条件；strict 清单按命令重生成

## 阶段 4 WP5 模型数据键核对
- `.build-manifest.json` 的 `model_data_cache_key` = sha256(models.generated.ts)[:16]（v1.11.0 聚合器）
  vs `model_catalog_drift_check.py` 本地等价命令；三新模型存在性核对（只记录）

## 阶段 5 WP6 回归 + WP7 文档
- Pi 对话链/决策辅助/分叉合并/预算 CLI（--json 可 json.loads）/结构门禁/工具说明护栏
- ADR-0362、矩阵差异裁决节（§4.17）、运行时契约 §26

## 阶段 6 收尾
- review subagent → 处置 P0/P1 → preflight → derived --check（只记录）→ simulate_merge（P1/P2）
- ci-local --fast → PR 创建（不合并，body 声明未用 CI）
