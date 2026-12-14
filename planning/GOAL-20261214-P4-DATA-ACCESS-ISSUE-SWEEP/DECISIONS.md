# DECISIONS — P4 数据访问分页与缓存一致性

- D1 **未知总数 = None,0 只表示可证零**:沿用仓库既定表示(GeoPackage bbox、FlatGeobuf truncated、WFS/STAC 本地余项都在用 None);schema 默认值 0 是历史包袱,本波不改 schema 默认值(动 schema 会波及全部适配器与序列化 golden),只要求五个适配器在构造时显式赋值。`materialization_service._honest_truncation` 已把 None/0 都当 unknown,兼容。
- D2 **limit=0 统一为空页**(与 local_file 现行为一致,#2424 的方向);has_more 在总数可证时给真值,不可证时 GeoPackage 用 1 行探针(本地、近零成本),V2 路径(WFS/FlatGeobuf/STAC)limit=0 被 normalize 变 100,不可达 —— ADR 里如实记录。
- D3 **WFS truncated 口径**:「过滤前远端窗口」(remote_window)参与 numberMatched 比较,与 STAC 同;无本地过滤时 remote_window == returned,行为不变。
- D4 **FlatGeobuf bbox 分页修复选「扩展读窗口」而非全量扫描**:窗口按几何级前缀重读(每次读 [0, P_i) 包络命中前缀,精确过滤后计匹配),凑满 offset+limit+1 即停 —— 常见情况(全部几何命中)恰好一次读 offset+limit+1 行,与现状同成本;只有「盒相交但几何不相交」密集时才多读。扫描超 `execution.max_rows` 仍未凑满且未读完 → `QueryBudgetExceededError`(与谓词路径 L565-566 同口径)。不改变引擎/后过滤哪一层做精确判定的现有分工,对两种语义都稳健。
- D5 **publication_window 无 CRS = typed 拒绝**(MISSING_CRS,与瓦片服务 472-476 行同文案口径),不再有「假定 3857」路径;goal 里「notes 保留 no_crs_assumed_3857」在拒绝语义下落在错误 message 的说明里(拒绝本身即「带说明的拒绝」,验收口径以此为准)。
- D6 **FAISS 恢复**:成功路径 `_metadata_cache = None`(下次 load 重读),成功日志移入写盘成功分支;失败日志保留。pad 分支 `isinstance(meta, dict)` 外的原日志语义维持原位。
- D7 **manage.py 口令**:直接 try/except `PasswordPolicyError` → 打印策略原文 + sys.exit(2);不再保留独立的 `len < 8` 检查(策略已含 8–128)。
- D8 **scale 测试**:若基线复核仍超档,优先低风险降峰(`InterpretedRecord slots=True`、消 rows/records 二代共存、段间 gc/malloc_trim),不改档位、不改收据语义。若本机复核通过(不超档),如实记录并通过两遍验证;CI 上的 1840MB 是 xdist 分片环境的 arena 残留放大,本机结论按实测写。
- D9 **WP9 顺序**:cancelDrag() 先行、release 放 try/except(参照 issue 引用的 print-layout-overlay 与 comparison view 两个同类);`onSvgPointerUp` 不动(pointerup 时 capture 仍在,现状无失败用例)。
