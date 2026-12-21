# LEDGER — GOAL-20261220-P3-PUBLIC-API-BATCH2-CLOSEOUT

格式：`第N轮 | 改动 | 验证 | 结果 | 下一步`

第0轮 | worktree 搭建 + 开局三读 + 2 只读审计 + WP7 weasyprint/pypdf 定位实验（exp1-exp4） | 基线 HEAD=345d3c4aa 与目标一致；open PR/issues=0；审计结论落 BASELINE.md；丢空格根因定位到 draw/text.py:90 逐字符框跳过 + pypdf 面相关 spacewidth；JP/KR-first 栈双环境通过 | 通过 | WP1 起步
第1轮 | WP1：categories +geodesy/storymap 归类、fetch output_semantic_type、geodesy data_mutations、storymap examples/anti_examples、strict 清单重生成（683→686）、护栏测试 ×7、预算三查询对照 | test_tool_registry_rationalization + test_strict_tool_manifest 13 过（改前各 1 失败）；budget --check OK；tier2 占用与 #2478 合并前逐位一致（network_turn 16910/1522 余量、multi_domain 23538/1038 余量） | 通过 | WP2
第2轮 | WP2：ssrf_http 公开白名单谓词公开面、provider_health max_bytes+redirect_gate（opt-in、默认字节不变）、public_api_cache 线程、fetch 工具缝接线（白名单门/重定向逐跳门/传输帽/typed 错误映射）、边界测试 ×27 | test_public_fetch_boundary 27/27；fetch 相关 93 过（含修复 public_source_status fake 兼容：boundary 参数仅非 None 时传） | 通过 | WP5
第3轮 | WP5：GET spec 端点 scope 标注（session:read + allow_anonymous_owner）、API 级测试 ×14（归属 404 统一面/scope 403/corrupt 422/roundtrip/站点校验夹取）、owner_isolation_matrix 补 python_exec publish 真实标注（master 存量漏标，实测 stash 后同红） | tour_read_api 14 过 + matrix/auth_required 65 过 | 通过 | WP7
第4轮 | WP7：定位丢空格根因（weasyprint draw/text.py:90 跳过纯空白框 + pypdf spacewidth 面相关）；注入文本统一 _HEADER_TEXT_FONT_FAMILY（JP→KR→SC→sans-serif，18 处）；双层回归 ×5（SVG 契约 + assemble_pages_pdf 真渲染提取 ×双 fontconfig） | 5/5 过（模拟 CI DejaVu-first 与本地默认双环境提取「图册 · 双流区」「第 2 / 13 页」逐字保真）；既有 atlas 测试同批过 | 通过 | WP3/WP4
第5轮 | WP3/WP4：剖面光标全链 vitest ×7（真实 ChartCore 翻译 + 越界复位 + 空剖面 ×3）；图例过滤 vitest ×4（多选/清到空集/spec 换层重置/LegendStack 绑定链）；storymap 读取通道 vitest ×5；j94 三段冒烟 | 17+16 过；j94 3 过、j4 mock 过 | 首轮失败归因：leave()() 少一层调用、LegendStack 默认只展开末位条目（测试数据顺序）、recharts v3 activeTooltipIndex 是 string（chart-core extractHoveredPoint 只认 number → #2478 剖面联动在真实 v3 下静默失效——真浏览器实证 tooltip 命中而 store 恒空）| 修复 chart-core（接受 number/数字字符串）+ v3 字符串索引回归 vitest；j94 3 过 | 收尾验证
