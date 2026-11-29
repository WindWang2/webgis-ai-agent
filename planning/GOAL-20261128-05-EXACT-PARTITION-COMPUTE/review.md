# GOAL-20261128-05 · review（独立审查台账）

## Round 0 · 专家审查（A=领域正确性，B=执行/缓存/E2E；均为只读审查 + 主 Agent 修复）
- **A（全文审计，全部经代码复现）**：
  - F1 P0 overlay `how=union/symmetric_difference` 输出仅第二输入侧要素 → 每 owner tile 重复（6 vs 4 行实测）→ 修：GLOBAL 拒绝（partition_contract）。
  - F2 P0 `windowed_band_index` 显式 `out_path` 使全部 tile 覆盖同一文件（NDVI oracle max diff 0.713 实测）→ 修：tile 参数剥离 out_path。
  - F3 P1 双输入栅格对齐硬门漏 CRS（同 transform 异 CRS：全量成功/分区失败的语义分叉实测）→ 修：门含 CRS 等值。
  - F4 P1 merged 文件仅节点指纹命名 → 跨 run 输出被偷换（实测）→ 修：文件名含 run 身份。
  - F6 P2 durable ref 往返剥掉业务 metadata/声明 CRS（dropped_nonowner 死证据/CRS 丢失）→ 修：合并侧从主输入载荷回填非分区键。
  - F7 P2 零面积代表点域在 fallback_full 下仍硬失败 → 修：typed PARTITION_INPUT_DEGENERATE + 政策覆盖。
  - F8 P2 预算只在单 tile 内检查（合并可达 N×max_rows）→ 修：合并后总量复核 typed 失败。
  - F5 P2 顺序/逐字节 overclaim → 修：multiset 等价口径措辞。
  - F9 info：缓存 TOCTOU（无实际 stale 路径；checksum 复核已覆盖）。
  - 类别裁决：ELEMENTWISE 一致性（500 要素随机交叉验证 coordinator/worker 切片零丢失零重复）；契约表完备；静态门无unsafe 放行。
- **B（执行/缓存/资源审计，全部经运行验证）**：
  - #1 P1 不可 canonical 化输入（NaN/bytes）使 tile 指纹崩溃节点（绕过 fallback_full）→ 修：safe fingerprint，不可得 = 诚实全派发；禁止空串键。
  - #2 P2 非有限代表点使 coordinator 分桶与 worker 切片分叉（静默丢失）→ 修：representative_point 非有限 = None（两侧一致）。
  - #3 P2 跨会话 raster tile 命中在合并期以裸安全异常打挂 → 修：同会话前置约束。
  - #7 P3 大栅格 sha256 每 run 整读 → 修：(path, mtime_ns, size) 有界 memo（mtime/size 仅缓存键，不参与身份声明）。
  - #8 P3 死 tile 条目不清理 → 修：不可解析命中即 forget（索引卫生）。
  - #4 P3 dispatch 错误共享（模块 dict）→ 已在主 Agent 自审中先期修复（entry 局部，commit 6302e2abb）。
  - #5/#6/#9/#10 P3/info：空 tile 不缓存（诚实重派，有界）、broker 模式切片证据丢失（与 F6 同源，合并回填覆盖业务 metadata/CRS；dropped_nonowner 在 broker 模式恒 0 —— 已知边界）、raster 合并产物不进跨进程节点索引（诚实不对称）、durable 复活 TTL（既有 runtime 边界，非本线）——记录不动。
  - 干净裁决：复用索引命名空间剪枝 SQL（70/300 → 64/256 实测）、键截断一致、tile 路径唯一、空 tile 无缓存污染、fallback×可证明算子无误回退、governor 单次记账、REST 422 映射（pydantic ValidationError ⊂ ValueError）、指纹每 run 一次、J4 复用 E2E 正确。
- 两轮 journey：46 passed ×2（无 flake）+ perf 4 passed ×2。修复后全量 54 unit + 4 perf 绿（commit af904aaae）。
- 环境事故记录：审查期间 B 曾观察到 data_fabric/security.py 瞬时未解析合并标记 —— 系主 Agent 同窗编辑窗口（共机单写者纪律内），最终 `git diff HEAD` 为空、套件复跑全绿。

## Round 1 · C 独立全量审查（已完成，verdict: **mergeable**，0 P0/P1）
- C 自跑：54 unit + 4 perf + ruff 全绿（exit 0）；基线失败清单与本线 triage 完全一致；基准数字与 ADR/PR 文档逐项核对诚实。
- 对抗面 a-i 全部「verified clean」：tile 指纹域（parameters ∈ node_fp 验证）、重派×缓存并发、secondary-too-large 执行面正确（缺测试 = F2）、门序/证据卫生、复用合并的 metadata 回填、证据无载荷泄漏、死代码（F5）、安全（PartitionSpec 全有界/键服务端派生/匿名拒绝/跨会话前置）、文档诚实（LRU 256 与常量一致；eager caveat 已标注）。
- 9 项发现（1 P2 + 1 P2 + 7 P3）→ 全部在 39cfeb286 关闭：
  - F1 partition×非 durable 策略 = 静默丢弃面 → typed 校验拒绝（+测试）。
  - F2 SECONDARY_TOO_LARGE 零测试覆盖 → strict/fallback 双路测试 + 回执机器码。
  - F3 形状错误 typed codes 浮出（DEGENERATE/EMPTY/UNRESOLVABLE）+断言钉住。
  - F4 fallback 集纳入 UNRESOLVABLE；MISALIGNED 排除理由成文。
  - F5 死代码 owner/halo 切片孪生删除。
  - F6 dropped_nonowner 标量诚实投影。
  - F7 J2 钉 partition_tiles；J4 升级为 multiset oracle。
  - F8 陈旧 docstring/PR_BODY 计数刷新 + 空白修整。
  - F9 elementwise 第二 features 载荷 typed 拒绝（原 fail-open 落邻域分支）。

## Round 2 · C 复审修复 diff（已完成，verdict: **mergeable**）
- 闭环矩阵 F1–F9 全部 closed/verified（逐项 file:line 复核）；F5 既有死代码删除安全性由 C 独立确认（零引用/非导出/in_bbox 存活）。
- 修复 diff 逐行审阅：仅 additive 门/码/投影与测试，无 fan-out/合并/指纹/缓存语义变化；无新缺陷。
- C 自跑：56 unit + 4 perf + ruff 全绿（exit 0）。
- 残留 cosmetic crumb（不阻塞）：两处行内空白（已在本线收尾 commit 修整）、两处防御性 raise 的 code 仅在 details（不可达路径）、一个 8 行 guard 无专测（可接受）。
- **Phase 4 终态：R0（A/B 专家）+ R1（C 全量）+ R2（C 复审）三轮独立审查，P0/P1 清零，可行动 P2 清零，P3 关闭或裁决记录在案。**
