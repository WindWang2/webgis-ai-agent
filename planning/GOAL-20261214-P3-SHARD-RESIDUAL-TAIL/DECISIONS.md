# DECISIONS — GOAL-20261214-P3-SHARD-RESIDUAL-TAIL

逐条追加；每条含背景、决定、理由、影响面。

## D1 环境与构建节流

- 背景：执行机主仓 `.venv` 与 requirements.lock 有 patch 级漂移（fastapi 0.167.0 vs lock 0.168.0）。
- 决定：`.venv` symlink 复用主仓 venv，不执行 pip install；理由：同机兄弟波次（wt-20261212-*、wt-20261214-p2/p5）同一模式且其定向结果与 CI 一致；本目标 8 个失败项无一依赖 fastapi patch 版；一次全量安装违反节流精神（虽被允许一次，但复用已满足一致性目的）。安装次数 = 0。
- 影响：定向验证结果按此环境如实记录。

## D2 WP1 复核结论

- 决定：#2438/#2439 触碰的 10 个测试文件在 8e78987a1 上单文件全绿（含 1 个既有环境型 skip），无需转入后续工作包；后续工作包只处理 8 个既有失败项。
- 证据：/tmp/p3-wp1/{1..10}.log（LEDGER R1 逐文件数字）。

## D3 WP2 根因与修复（fonts.py）

- 根因：①`FONT_RESOURCES` 硬编码 `/usr/share/fonts/noto-cjk`（Arch 布局）；CI 的 `fonts-noto-cjk`（production.yml:340）装在 `/usr/share/fonts/opentype/noto` → 变体解析 None → t08 落 embedded 回退（weight_applied='normal'）、t33 经 `DEFAULT_FONT_ID` 快路径度量、不借兜底 advance。②快路径（FontMetricsAuthority）对缺字簇按「一个兜底字形 1.0em」计，而 fontTools 路径逐码位估宽 → 两口径不一致。
- 修复：字体候选路径三分册（手工布局在前、发行版包布局在后，`_first_existing` 取首个存在者——本机行为不变）；`measure_text_pt` 快路径仅在子集完整覆盖文本时走；fontTools 路径改逐字素度量并与打包量测同口径（多码位缺字簇按一个兜底字形 1.0em）。
- 引入提交：ae5aea1d2（G34）。不改断言。

## D4 WP3 根因与修复

- codec probe：早退路径（ffmpeg 缺席/probe 失败）缺 `deployment_enabled` 合同键（引入提交 b4d649ffd，G35）→ 三条返回统一键集；ffmpeg 值域归一 None/'present'（断言口径）。
- ring 批量耗时：CI 的 `913.37/896.76` 是 perf_counter 时间戳（elapsed≈16.6s > 5.0s）。本机 3 次实测比值 7.23/10.14/10.17（理想 10）→ 无算法退化，属 runner 慢/负载 → 断言改 `max(5.0, 15×同进程 500 件参考)` 比值口径（任务书明示授权，不跳过、不删）；环数超帽退化仍由 `rings_skipped_over_cap == 0` 守卫。引入提交 ac4c512ba。

## D5 WP4 处置

- file 协议三斜杠绝对链接字面：12-05 PR_BODY:69 已由 #2417 波转述修复；本目标自家 planning 文档（BASELINE/PLAN/本文件）先后复写该字面触发守卫 → 全部转述修复（教训：引用禁词也要转述，决策文档也不例外）。
- 悬空第 6 条：已由 c36632b84（#2440 波）修复（创建 scripts/model_catalog_drift_check.py 并删基线条目），本目标复核即绿。
- preflight：`generated_staleness` 8 件在**纯 master 同样 stale**（stash 验证）——尾波合并后未再生的既有状态；P1（派生文件所有者）已合并且无 open PR → 本目标在自家输入面（fonts/capabilities/yearbook 三文件）定稿后统一再生，随后复核（任务书 WP4「派生文件刷新后复核」授权）。

## D6 WP5 类型化结构选型

- 决定：闭形状 → TypedDict（templates/build 结果、batch spec/记录/门判定）与嵌套 BaseModel（路由响应的 job/plan/approval/publications/publication 子结构）；开放边界（查询行、地区行、result_summary、mapspec 内部、外部服务返回）→ `Dict[str, object]`（未知形状的诚实类型，不在 dict_str_any 清除面内）。运行时行为不变（注解不求值；pydantic 对 object 值不校验）。
- 关键测试约束：`test_batch_status…` 对 draft 态断言 `approval == {"approval_status": "draft", "events": []}`（键集精确）→ 子模型字段恰为这两键；regions/query rows 保持 dict（测试钉 `r["name"]` 等动态键）。
- 8 个未注解函数：路由 `db: AsyncSession` + `_publication_for_owner` 返回 `YearbookPublication`（TYPE_CHECKING import）+ `_publication_view/_event_view/_panel` 参数与返回注解。
- batch.py:156 静默链：`except OSError: pass`（临时文件清理）→ 记 warning 后仍走外层 `raise`（原语义：清理失败不吞主异常，只是不再无声）。

## D7 WP4 派生文件刷新（授权面内的再生）

- 事实：generated_staleness 的 10 个产物在**纯 master 已 stale**（#2439 尾波改输入未再生）；本目标自身输入（fonts/capabilities/yearbook 三面 + API schema）进一步改变指纹。
- 处置：`python scripts/refresh_derived_artifacts.py`（工作流 derived-artifacts-refresh.yml 同款，只再生账本 stale 项，收敛后 `--update` 记账）；OpenAPI 快照按显式闸指示 `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py`（14 passed，diff 仅 yearbook 端点 schema：8 个新 Yearbook* 组件替换匿名 additionalProperties 对象）；`requirements.lock` 按 refresh 脚本落盘后已 `git checkout --` 还原（workflow 同款纪律）。api_contract_fields.json 差异仅 yearbook 字段类型投影。
- 占用面裁决：P1 占「派生文件」但无 open PR、无在途冲突面；任务书 WP4 明示「test_preflight_full_pass_on_master 在派生文件刷新后复核」= 本目标内完成刷新。刷新后 preflight/悬空/staleness 全绿。

## D8 WP7 归属口径

- 取数：run 49074182547（d018321bb，completed）= 最近一次六分片 job 全部跑完的 pipeline；8e78987a1 自己的 run 49187163706 仍 pending（不得等 CI——协议红线）；961eed57f / 029fc4c79 的 run 在分片阶段前已失败（无分片读数）。
- 归属验证：所有「已由 #2438/#2440 消除」的项都在本分支上单文件定向复跑实证（WP1 批 + attr 批），不凭合并说明断言；仍红的跨波项按域归属并如实登记红。
