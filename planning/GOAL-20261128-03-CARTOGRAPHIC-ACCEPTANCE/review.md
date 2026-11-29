# Review 轮次记录

## R1（独立审查身份 C，2026-11-29）

范围：git diff origin/master...HEAD（4 commits，+4581 行）；87 例本地实跑全绿。
结论：**需修复后合并**（P0 指纹语义分裂 + P1×3 必修）。

### 发现与处置（commit 54eb08eac）

| # | 级别 | 发现 | 处置 |
|---|---|---|---|
| 1 | P0 | 验收聚合用裸 sha256 ≠ 权威 cartographic_fingerprint → 生产观察恒 stale | CLOSED：改用 cartographic_fingerprint；删 store.py 别名；REST 贯通红测锁定 |
| 2 | P1 | frame 通道三重断裂（fingerprint 键名/mode 词表被无视/主观察被替换） | CLOSED：真实 DTO 词表 + live_observed 门 + source_error 门 + 不替换主观察；4 负例 |
| 3 | P1 | verify-artifact 同步解析阻塞事件循环 | CLOSED：asyncio.to_thread + Semaphore(2) |
| 4 | P1 | ACK applied 无视同代观察层缺席 | CLOSED：runtime_entry_missing 降级（对齐 F_RENDER_LAYER_MISSING）+ 测试 |
| 5 | P2 | raster 支持矩阵三处与真实链不符（background 虚假省略/数值栅格无条件 FULL） | CLOSED：background 移除；数值栅格矢量链 partial；mixed 无 raster_style → partial；4 测试 |
| 6 | P2 | canvas 位图 PDF 冒充 vector_pdf 证据 | CLOSED：receipt 加 vector 链身份键（加性）；映射按链身份 |
| 7 | P2 | SVG 漏检 CSS 外链 | CLOSED：@import/url()/style 属性扫描 + 测试 |
| 8 | P2 | 端点测试永真断言掩盖 P0 | CLOSED：精确断言 == unknown + 指纹贯通测试 |
| 9 | P2 | verify 内存放大在限流前 | PARTIAL：Semaphore(2) 并发闸 + pydantic max_length；ASGI 层 Content-Length 早拒未做（超出最小面，披露） |
| 10 | P3 | 分类器子串过宽误报 | CLOSED：词边界锚定 |
| 11 | P3 | 聚合无锁；artifacts 无生产供给方 | PARTIAL→披露性设计：投影 fail-closed（身份对账），artifacts 供给方 = 导出后调用者经 verify-artifact 拿回执（R2 裁决请求） |
| 12 | P3 | diff 端点松绑定 | CLOSED：session 绑定 403 |
| 13 | P3 | mixed 条目无 receipt 词恒 unknown | PARTIAL→披露性设计（R2 裁决请求：receipt 词表无 mixed，诚实 unknown） |
| 14 | P3 | 死代码/名实不符 | CLOSED |
| 15 | P3 | 测试卫生（笔误/null-geometry 文案） | CLOSED（笔误）；null-geometry 注明数组长度语义（docstring） |

### 无发现项（C 确认）

- 权限/注入：REST 四端点 owner 门全覆盖；Pi 工具 session_id 强制重注；defusedxml 防实体攻击 ✓
- UI 真接线：面板挂既有 quality tab，无演示页；zh/en 键对齐；API 契约逐字段一致 ✓
- 跨线冲突：75 诊断码零重名；EMITTER_REGISTRY 稳定 ✓
- 性能：投影 2.5ms/153KB 测量合理 ✓
- 测试真实性：J1/J4 真实编译链实跑；j19 诚实 skip ✓

### 回归证据

- 本线 271 passed；后端大面 3985 passed / 5 failed（component_variants×3 +
  label_authoring + scale_portrayal corpus —— 临时 origin/master worktree
  逐一对照，**全部基线既有**）。

## R2（复审进行中）

## R2（复审，2026-11-29）

结论：**需小修后合并**（R1 修复自身引入/暴露 3×P2）。

### R1 处置判定
P0-1 CLOSED（动态红测锁定实锤：patch 回裸 sha256 → 贯通测试 4 断言全红）；
P1-2 PARTIAL（投影侧三分之二修毕；残余=G25 live 帧行 fingerprint null ——
生产侧前端补报，另开跟进）；P1-3/P1-4/P2-5/6/8/9/P3-10/12/14/15 CLOSED；
P3-11/P3-13 裁决接受为披露性设计。

### R2 新发现与处置（commit 7f1109f76）
- R2-P2-A vector_svg kind 过滤与服务归一矛盾 → CLOSED（链身份免过滤 + 测试）
- R2-P2-B runtime_entry_missing 词表外造码（红线 6）→ CLOSED（注册+发射器；死码门 165 绿）
- R2-P2-C CSS @import 字符串型漏检（共享游标）→ CLOSED（独立游标 + 测试）
- R2-P3-D mixed svg vector=False 欠升 → CLOSED
- R2-P3-E 组件对称洞 → CLOSED + 测试
- R2-P3-F 空层豁免注释 → CLOSED
- R2-P3-G diff 403 无测试 → CLOSED + 测试
- P2-5 nit raster-dem 码 → CLOSED（hillshade_not_vectorizable）

### 已知跟进项（非阻塞，披露）
1. G25 live 帧行 fingerprint=null（frontend/lib/cartography/frame-observation.ts:62）
   —— 帧级验收生产接线需前端补报 spec 指纹（他线模块）。
2. verify-artifact 结果落 session lineage（导出格式 verified 的 REST 面可达性）。
3. ASGI 层 Content-Length 早拒（当前 pydantic max_length + Semaphore 承担）。

## R3（终验进行中）

## R3（终验，2026-11-29）—— **可合并**

- R2 三处 P2 全部 CLOSED（实跑验证：死码门 165 绿、CSS 独立游标双 token
  提取、链身份 receipt degraded 且 canvas 负例仍 unknown）。
- 顺带项（mixed svg vector / 组件对称洞 / hillshade 码 / diff 403 测试 /
  空层豁免注释）全部 CLOSED。
- 验收线 7 文件 113 passed + 死码门 165 passed（合计 278 例全绿）。
- 13/15 R1 发现 CLOSED；2 条（P3-11/P3-13）裁决接受为披露性设计。
- 遗留非阻塞跟进项 3 条（ledger 在案）。
