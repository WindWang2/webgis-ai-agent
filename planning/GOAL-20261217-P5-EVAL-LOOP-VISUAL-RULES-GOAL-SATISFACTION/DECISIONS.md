# DECISIONS — P5

## D-001 visual_evaluator package migration（待验证）

任务要求路径 `app/lib/harness/visual_evaluator/rules.py`，但 master 已存在 `app/lib/harness/visual_evaluator.py`。为满足显式路径且保持所有既有 import 不变，计划把该文件迁移为 `app/lib/harness/visual_evaluator/__init__.py`（git rename），公开函数/常量原样 re-export/保留。风险：import 顺序或编辑器工具链差异；用现有 visual tests + compile/import smoke 验证。

## D-002 python_exec DTZ001 基线债

待复测。若 `ruff check app/ tests/ main.py manage.py` 在干净 master 即红且唯一失败仍属 P3 文件，本波不修改该文件；需在 PR 如实披露，除非存在仓库已接受的边界内豁免机制且不会违反 ratchet。

## D-003 L5 verdict 映射（初定）

ADR-0183 五态到 harness L5 三态：
- satisfied → pass
- failed → fail
- partial/blocked → fail（目标未满足；detail 保留原 verdict）
- not_evaluated/缺失 → not_evaluated

`missing_summary` 映射进 L5 `missing`/`detail`，不扩展 L1–L4，也不把 visual/rule 证据当作 fulfilled 背书。

### D-002 复核结果（2026-12-17）

ruff 0.17.6 原样命令 exit 1，唯一失败为上述 python_exec DTZ001。该失败不由本波引入；按边界不修改 P3 文件，也不新增 ratchet 豁免。最终 PR 将披露该 Oracle 缺口，并以本波触达文件的单文件 ruff 结果证明零新增 lint。
