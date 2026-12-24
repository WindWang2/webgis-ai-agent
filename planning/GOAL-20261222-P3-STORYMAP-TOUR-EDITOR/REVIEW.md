# REVIEW — P3 StoryMap 导览编辑器（ADR-0360）

## 独立 review 结论

- Reviewer：独立只读对抗 review subagent（与实现者分离；权限/契约/React 正确性/级联/测试/越界六维）。
- 结论：**ACCEPT-AFTER-FIXES**；清偿后 **0 P0 / 0 未处理 P1**。
- 计数：P0 ×0 / P1 ×2 / P2 ×6 / P3 ×6。
- 清偿提交：`c49b842ce`（后续 `cec723950` 补齐 test 类型与截图证据）。

## P1 清偿

| 编号 | 发现 | 修复 | 回归证据 |
|---|---|---|---|
| P1-1 | 换章时未提交标题/正文/配图编辑被静默丢弃 | `selectChapter` 切换前把 pending 编辑折叠落栈（identity 变更才进栈） | `tour-editor.test.tsx`「换章前未提交文本折叠落栈，切回不丢」 |
| P1-2 | 脏草稿点 X 直接关闭，无确认 | dirty 时 `window.confirm`；zh/en 新增 `editorCloseDirtyConfirm` | 拒绝确认不关、确认后关闭两分支用例 |

## P2 清偿

| 编号 | 发现 | 修复 | 回归证据 |
|---|---|---|---|
| P2-1 | 存量非 http(s) 配图资产在 GET `response_model` 重校验时可能 500 | GET 在重校验前显式降级 typed 422 `story_asset_corrupt`；不放宽、不伪造、重新保存可恢复 | 后端 legacy ftp 资产 → 422 typed → 覆盖恢复 200 |
| P2-2 | 时长估算 JS UTF-16 码元 vs Python 码点导致回读误报 | `Array.from` 按码点计数 | 扩展 B 汉字估算用例 |
| P2-3 | 删章级联遗漏 `audio_narrative[].chapter_id` | 同删该章解说词条（章节是唯一锚点） | audio 级联用例 |
| P2-4 | 任意登录用户都能看到编辑入口（保存仍被后端 404 拦截） | 入口判定改为 owner 令牌，或登录态且当前凭证成功读取到已保存资产；compile 兜底不产生归属证据 | compile-only 登录用户无入口用例 |
| P2-5 | 撤销跨结构操作后 selectedId 可成为幽灵 id | 守卫 effect 回退第一章，并同步复位待提交文本 | 撤销新增后回退第一章用例 |
| P2-6 | 匿名 owner 通道测试两态皆收，等于空断言 | 种子写入 `owner_token`，严格断言 200 + 回读字段 | 后端匿名 owner roundtrip 用例 |

## P3 清偿 / 披露

| 编号 | 发现 | 处理 |
|---|---|---|
| P3-1 | `waitFor` 未 await | 已修并补 async |
| P3-2 | 422 断言绑定 pydantic 文本 | 加契约锚注释（loc 行是前端解析器的契约面，升级双侧同改） |
| P3-3 | 两个 i18n 死键 | 分别落为时长提示与问题条 aria-label |
| P3-4 | pydantic `[type=...]` 尾巴透出 | 解析时剥离 |
| P3-5 | NumberField 清空后视觉空、草稿仍持旧值 | 必填数值清空为待编辑中间态，失焦回显草稿值（不打断全选重输） |
| P3-6 | j96 依赖真实地图就绪窗口 | 接受并披露：30s 等待 + j4/j94 同缝；`pageErrors` 为仓内既有口径 |

## 剩余硬阻塞（非产品缺陷，未越界修改）

`bash scripts/ci-local.sh --fast` 在正确环境（Python 3.12.15 / uv 0.13.1 / ruff 0.16.8）下退出码 1，中止于债务棘轮。本分支与干净 `origin/master @ 5b4e8b45b` 的债务测量 JSON 逐字节一致，失败项全部是基线未登记的既有 P2/P4/P5 文件：

- `assertless_tests`：`tests/unit/python_exec/test_runs_queued_lease_renewer.py` +2（总量 57→59）
- `unannotated_defs`：`app/services/python_exec/replay.py` +2、`app/services/python_exec/run_compare.py` +5、`app/services/workflow_runtime/notification_delivery.py` +1（总量 1866→1874，占比 6.93→6.95）
- `dict_str_any`：9474→9477

`scripts/debt_ratchet_baseline.json` 属任务书划给 P1 的质量运行器/基线占用面，本分支未修改。P1 本地分支 `zcode/p1-local-ready-backend-lane-20261222-5b4e8b45` 当前与 master 同点，尚无修复。

### P1 所有者补丁草案（仅记录，未应用）

```json
{
  "assertless_tests": {
    "tests/unit/python_exec/test_runs_queued_lease_renewer.py": 2
  },
  "unannotated_defs": {
    "app/services/python_exec/replay.py": 2,
    "app/services/python_exec/run_compare.py": 5,
    "app/services/workflow_runtime/notification_delivery.py": 1
  },
  "unannotated_defs_pct": 6.95,
  "dict_str_any": 9477
}
```

P1 应用时应合并进现有路径映射（不是替换整个文件），并重跑 `python scripts/debt_ratchet.py check`。
