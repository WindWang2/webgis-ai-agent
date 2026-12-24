# REVIEW — 独立对抗 review（2026-12-23，只读 subagent）

**总体判定：可合并 —— 无 P0 / 无 P1；P2 ×5 全部当场清偿（提交 `6ebab60bb`）。**

## 发现与处置

| # | 发现 | 级别 | 处置 |
|---|---|---|---|
| 1 | 升级正确性四查（gitlink diff/mode 160000、快照测试改名零残留、floor 未动、提交切分） | 通过 | 无发现；`test_pi_upstream_sentinel.py` 内 `23b38e60d` 为哨兵工具自身单测 fixture 输入，非 pin 引用 |
| 2 | 消费语义与 vendor v1.11.0 契约逐条对照（types.ts:693 / agent-session.ts:743-771 / agent-loop.ts:729 / declared 让位 / 零外溢 / direct-only 挂点） | 通过 | 无发现 |
| 3 | strict 回落重注册字段保真（directCallError 在 `base = {...registration}` 之前挂点 → 三条重注册路径 :678/:724/TTL :809-812 均保留） | 通过 | 无发现（主 agent 提交前自查 + reviewer 双确认） |
| P2-a | 活体探针 mkdtemp 不清理 + DCE_RESULT 死断言通道 | P2 | **已修**（`6ebab60bb`）：rmSync 清理 + 删死通道（断言只走 DCE_TEXT） |
| P2-b | 单元 fixture dump 把 `webgis_execute` 摆成 deferred 条目（生产 dump 从不含该条目，`execute_proxy` 是独立键） | P2 | **已修**：替身名 `fixture_only_tail` + 注释说明生产面形状 |
| P2-c | release notes 原文未归档 planning/（§15.3 甄别表无法离线复核） | P2 | **已修**：`release-notes-v1.11.0.md` 逐字归档（web_reader 服务器侧取数 + no_cache 二次复核 + GitHub API 元数据） |
| P2-d | dispose() 行号引用差一行（676-679 → 实际 675-678） | P2（微） | **已修**：ADR-0362 + 矩阵 H58 同步校准 |
| P2-e | `webgis_execute`（第 8 个常驻 active direct 面）未挂 directCallError（死槽）+ 契约 §26.2 措辞未提 | P2（低） | **已修**：补挂 `directCallErrorForRegistry` + §26.2 措辞更新；单元 4 + 活体 2 复跑全绿（7.59s），doctor surface/extension 零漂移 |
| 信息 | vendor/pi 工作树内 `.build-manifest.json` 未跟踪致 git status 显示 ` M vendor/pi` | 信息 | ADR-0301 既有设计（manifest 位于子模块工作树、超项目索引不可见），非本波回归，不动 |
| 信息 | `refresh_derived_artifacts.py --check` 的 `lockfile-freshness` FAIL（venv 缺 `uv` 模块；装 uv==0.13.1 后该项仍 FAIL，见 PR body 漂移清单——只记录不重生成，任务书口径） | 信息 | 如实记录进 PR body |

## 复核证据

- 单元 harness：`tests/unit/chat/test_pi_v1110_direct_call_error.py` 4 passed
- 活体 journey：`tests/integration/test_pi_v1110_direct_call_journey.py` 2 passed
- doctor 复跑：无 FAIL；extension `loads clean; registers 2 tools`；surface `686 tools; native 7/7; exposure direct=7 deferred=679`
