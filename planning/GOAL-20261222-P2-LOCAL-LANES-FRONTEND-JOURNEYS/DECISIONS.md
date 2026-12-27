# DECISIONS — P2 本地车道与旅程全档实测（2026-12-22）

## D1 frontend 车道第 1 次提前到 WP2 之前
理由：venv 安装期间 vitest 是唯一可推进的重任务；先跑先暴露失败面，给 WP6/WP7 留修复窗口；第 2 次放在加固后作为「修复后读数」，第 3 次（ci-local --fast）收尾。三次帽不超。

## D2 负载窗口全程记录
同机 5 波并行，开局 load 18→25。每次全量/车道读数附 `uptime` loadavg；负载敏感失败按「隔离重跑→两态归因」处理，与 12-20 波 P5 的对照实验口径一致。

## D3 WP7 加固安排在 WP5 大读数之前
让冒烟 3 次/全档 1 次反映修复后状态，避免烧预算验证修复前状态。旅程修复用定向单跑验证（不计入冒烟/全档帽）。

## D4 单测固定延时 76 处不全量翻动
原则：只动（a）三条旅程的 waitForTimeout（明确要求清零）；（b）本次实测失败过的负载敏感测试；（c）守卫棘轮基线锁存量数字（只降不升）。无失败证据的大规模翻动风险>收益，不动。

## D5 守卫棘轮基线形态
守卫测试扫描 frontend/e2e 的 `waitForTimeout(`（基线=0，任何新增即红）与前端单测真实固定延时计数（基线=WP7 取证时的存量数，只降不升）。基线文件入库 frontend 仓库内（tests 目录旁），非 planning 目录。

## D6 README 只动「旅程车道」节（L147-202）
「CI 队列分诊」之前各节属 P1；本波仅更新「当前已知未运行项与边界」为 12-22 口径，并在该节内补充本波实测读数。

## D7 real 档 not_run
docker 不存在（`docker info` = command not found，2026-12-22 实测）；real 档本就不在目标范围，BASELINE 按 not_run 披露。

## D8 perf 三时间点
时间点 A=WP2 前后、B=WP5 中段、C=收尾前；每次记录 loadavg；三次分类（全过/全败/时过时败）写 BASELINE；时过时败只记录不改预算线与阈值。

## D9 ci-local --fast 的 debt ratchet 处置（本波唯一未全绿闸）
- 现象：`debt ratchet FAILED`（assertless +2 python_exec 测试、unannotated +8 python_exec×2/notification_delivery、dict_str_any +3），后续 9 步被 set -e 短路。
- 证明：`git stash` 后（= 干净 master 5b4e8b45b）同口径重跑，失败输出**逐字节一致**——master 既有，非本波引入（本波 10 个触碰文件零出现在违规清单）。
- 归属：`app/services/workflow_runtime/notification_delivery.py` → **P4**（12-20 通知投递波，目标书归属清单明示「通知面板归 P4」）；`app/services/python_exec/**`（replay/run_compare/lease_renewer 测试）→ P5 12-19 python-workbench-v3 波已合并面（master log 345d3c4a）。
- 不修的理由：三个文件均在其他波占用面（越界即不合格）；基线上调违背「只减不增」且 `debt_ratchet_baseline.json` 属 gate-tail/P1 治理线（ed6e7907c 先例=专门波次收紧）。
- 处置：按脚本逐字环境**串跑剩余 9 步**取绿（bounds/eslint/typecheck/vitest/契约层/import boundaries/skills lock）；PR body 如实披露本闸与归属；vitest 步即第 3 次全量 vitest（run2 的 4 未处理错误在此得到全文决定性读数）。
