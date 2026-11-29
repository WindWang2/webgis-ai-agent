# REVIEW — GOAL-20261129-04（独立身份 C，未参与实现）

## R1（进行中，2026-11-30T03:1xZ 启动）

范围：`git diff origin/master...HEAD`（7 commits，35 文件，+5470/-41）；评审优先级：科学口径/状态权威 → 权限/隔离 → 诚实性 → 正确性细节 → 前端 → 并行 ownership → 测试真实性（C 自行实跑关键测试集，不信任台账）。

### R1 判决：**需修复后合并**

| # | 级别 | 发现 | 处置 |
|---|---|---|---|
| 1 | P1 | 持久产物实测跨 revision 被消费为 verified（C 本地 repro 实证：rev N 字节“验”到 rev N+1 回执） | CLOSED（e1fa8caa8）：同代门（带 revision 必须匹配；无 revision 旧形状保持 #2295 语义）+ 导出面显式冻结 revision 贯穿 verify→persist（TOCTOU）+ 跨代红测×2 |
| 2 | P2 | 用户否决被同 id 重 plan 静默清除；auto-safe 候选随后零交互应用 | CLOSED：apply 查决策账本，否决过的 finding 重应用必须显式 approved=true（REJECTED_FINDING_APPROVAL_REQUIRED 403）；approved=true=合法改主意路径；红测 |
| 3 | P2 | 工具描述引用幽灵工具族 webgis_visual_repair_plan/apply | CLOSED：改指 REST /visual-repairs 面（grep=0） |
| 4 | P2 | j20 把计划请求失败漂洗成 skip | CLOSED：先断言 plan 落定（重新生成计划按钮）+ 无错误告示，才允许诚实空态 skip |
| 5 | P3 | 导出产物读取无路径包容 + 盖章竞态（同 #1） | CLOSED：realpath 包容断言；盖章随 #1 修复 |
| 6 | P3 | 台账不符（4280 计数口径；messages.ts 主张有误） | CLOSED：勘误（4239 口径 + messages.ts 对 master 零 diff 承认） |
| 7 | P3 | kind↔catalog 对应只半兜住 | CLOSED：real-translator 测试新增 7 kind 双 locale 封闭断言 |
| 8 | P3 | revizing 笔误 | CLOSED |

C 独立实跑核验（不采信台账）：后端全量 4239/5（=master 基线）+ 关键套件 59 passed；前端 45+19 全过；35 文件全落 ownership；对 #2300 零冲突；科学口径/权威通道/权限隔离/诚实性（除 #1）确认干净。

## R2（进行中）

R1 修复 commit `e1fa8caa8`；C 复审同代门 refined 语义（无 revision 旧形状豁免的取舍）、否决门实现与回归测试。
