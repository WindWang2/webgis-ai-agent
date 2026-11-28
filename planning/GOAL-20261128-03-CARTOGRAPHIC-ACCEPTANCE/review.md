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
