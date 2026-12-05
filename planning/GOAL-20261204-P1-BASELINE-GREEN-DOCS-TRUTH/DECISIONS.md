# DECISIONS — P1 master 门禁回绿与文档真相收口

## D1 基线零漂移，venv 换 3.12
基线 `d73b0d47d` 与任务书一致，无需重验「已核对事实」。系统默认 python3.14 违反 `requires-python <3.14` → `uv venv --python 3.12`（3.12.15），与 contract 车道矩阵下界同版；ruff 复用主仓 venv（0.17.6）。

## D2 ADR 三组裁决（引用数实测）
±110 字符上下文逐处消歧后：0313 组 batch 11 vs generated-files 9 → batch 保留；0314 组 revisions 13 vs situated 2 → revisions 保留；0317 组 orchestrator 29 vs publication 19 → orchestrator 保留（组内源码侧引用 0317 组 7:12 偏向 publication，但规则只比总数）。败者按「组号升序 + 文件名升序」= 0320(generated-files) / 0321(situated) / 0322(publication)。全部 27 处指向败者的散文/路径引用改写；历史性陈述（撞号实录、分配时点快照）按 RENUMBERING_MAP「已知残留 #3」先例保留，指向败者的指针改写时注记「分配时为 03NN」。

## D3 batch ADR 标题格式统一为可解析形态
`0313-batch-production-parent.md` 首行原为 `# ADR 0313 —`（空格分隔，仓库唯一一处）。验收 oracle `rg "^# ADR-03(13|14|17)" 每编号恰 1 命中` 要求连字符形态 → 只改编号行：`# ADR-0313 —`（em-dash 保留）。属「只改编号」范畴，正文零改动。

## D4 标题棘轮采用显式豁免清单（108 篇存量）
305 篇编号 ADR 中 108 篇首行无标准 `# ADR-NNNN`（早期句式标题 / 三位 `ADR-001` 世代 / 后期多篇）。按仓库纪律「不改既有 ADR 正文」， strict 断言不可行 → `tests/test_adr_numbering.py` 以 `LEGACY_TITLE_EXEMPT` frozenset 冻结豁免清单：**只减不增**，新 ADR 不在清单即必须标题编号一致。

## D5 棘轮首运行即抓到一处存量不一致
`0316-spatial-prediction-workbench.md` 首行写 `# ADR-0315：`（#2318 顺延取号时未同步标题）→ 改回 `# ADR-0316：`（属「改编号」）。已记入 RENUMBERING_MAP 增补节。

## D6 atlas_batch 两处 ADR-0317 注释不改（P2 所有权）
`app/services/atlas_batch/manifest.py:24`、`qa.py:20` 注释语义指向本批改号后的 ADR-0322，但该目录归并行 P2（边界「越界即不合格」）→ 零改动，残留显式记入 RENUMBERING_MAP 增补节 + PR body，待 P2 或后续 PR 顺带改写。ADR 标题 oracle 不受影响（不涉 docs/adr 首行）。

## D7 RELEASE_READINESS 手改等价于再生
`scripts/gen_release_readiness.py` 依赖 `.agent-work/quality-v2/runner-report.json`（本地不在场）→ 不可再生。`adr-duplicate-313` 条目是 `adr.scan().duplicates()` 的动态投影，重编号后该撞号物理消亡 → 手改两份生成物移除该条目（JSON 保持 `indent=1` 原格式，diff 仅 4 行），等价于再生器产出。

## D8 file 协议绝对链接（三斜线形态）清理的三类处置
① 22 处 markdown 链接：`file:` 协议 + `/home/kevin/projects/webgis/{wt-p6,webgis-worktrees/g34-print-layout-authoring-20261112T213200Z}/` 前缀剥除为仓库相对并按所在深度补 `../`（逐链接可点击复核通过；原始前缀录本条）；② 4 处 `planning/**/evidence/pi_build*.log` Node 栈帧：绝对前缀同样剥除（栈帧指向仓内 `vendor/pi/node_modules/...`，语义不变）——证据文件按验收 oracle（0 命中）一并处理，原始形态由 git 历史与本条留档；③ `planning/GOAL-20261127-04/REVIEW_R1.md:20` 的三斜线形态为**字面量散文**（描述安全正则覆盖面）非链接 → 改写为 `file://` 简写（scheme 名语义不变）。

## D9 PI_UPSTREAM_SENTINEL.md 的 4 条链接修复是唯一边界让步（裁决记录）
该文件归并行 P5（「零改动」），但其 3 行 4 处 file 协议死链使 WP4 双 oracle（grep 0 命中 + 守卫测试通过，守卫覆盖 `docs/**/*.md`）物理不可达成——任务书自相矛盾。裁决：**服从显式验收 oracle**，改动仅 4 处 markdown 链接目标（零语义），与快照文件同一「rebase 解决」纪律；PR body 合并顺序一节向 P5 显著披露（若 P5 先合，本单 rebase 时该 4 行为平凡冲突）。

## D10 WP5 覆盖 lakehouse_schema.py 全文件 30 处（非仅日志中的 5 行）
contract 日志只显示了去重后的 5 处位置；同文件同类 `min_items/max_items` 共 30 处（11 min + 19 max）。WP5 边界以「文件」为单位 → 全量替换 + 6 条等价测试（空/超限拒绝、合法放行、非列表字段抽查、静态面无残留）。换名后 contract 车道弃用告警 45→13，残留全在 `cube_window_schema.py`（边界外，不动）。

## D11 e2e 修复分层：journey 层确定性缺陷修复 + 产品层零改动
准星中心点 `pointer-events:auto` 是产品刻意取舍（169–172 行审计注释：纯门控会死锁「复制中心坐标」）→ 不改产品；journey 偏移点击 + 失败取证输出（`__scene3dPick`/`__scene3dAssets`/`__mapErrors` 注入错误消息，不改断言）。残留射线 miss（mounted+renderFrame 下 hit:null、fly_to pitch/bearing 未应用）判环境型，修复单三步写入 BASELINE。

## D12 CHANGELOG 主题分组（沿用 D4 规则）
14 条合并：Pi 原生运行时 #2350/#2352；制图与出版 #2348；GIS 数据与语义 #2314/#2343；场景与时空 #2316/#2318；模型与技能演化 #2344；工作流编排 #2351；基线与质量 #2345/#2346/#2347/#2349（CI 基线修复、journey 注册表修复、基线门禁收口、前端质量棘轮——同属基线/质量车道）；文档 #2353。节首统计行与 0.1.5 同款。

## D13 合并顺序：#2354 → 本 PR → 其余并行波次
#2354 改 `api_contract_fields.json`/`openapi.json` 快照与本单重叠 → 其合并后本单 rebase 并 `API_CONTRACT_FIELDS_UPDATE=1` 重刷（收尾协议已含该步骤）。P2–P5 的 ADR 从 0323 起取号，本单不占。
