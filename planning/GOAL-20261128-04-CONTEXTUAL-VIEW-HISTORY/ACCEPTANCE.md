# Acceptance — 验收对账表（逐项勾选+证据回填）

## 关键验收（任务书）

- [ ] A1 序列 oracle property test：乱序/重复/掉线/超预算 → 端到端一致
      （replay 语料 + property test；以 server_seq 为 oracle）。
- [ ] A2 无无限增长（ledger 环 + 锚点 ≤12 + 代 ≤8 有界）；无导航环
      （restore 不产生新代、previous 跳过 restore 代）；无静默扩大分析域
      （历史 extent 只进显式验证过的 scope）。
- [ ] A3 只视图恢复零业务突变：MapSpec 仅 camera 字段权威变化，layers/
      artifacts/DAG 逐项不变（测试断言 spec diff 仅 view）。
- [ ] A4 安全负例：篡改 handle/跨租户/权限撤销/旧 revision/恶意字符串/
      假 ref → typed 拒绝；服务端权限不信任 UI/模型。
- [ ] A5 自动历史保留与锚点删除/失效政策成文（本文件 + 工具描述 +
      帮助文档）。
- [ ] A6 ≥2 条真实 Pi/dispatcher 对话+UI E2E（含手动地图操作后指令），
      ≥1 条并发/reconnect 负例；断言实际工具输入 bbox/ref/ids 而非助手
      文字。
- [ ] A7 既有 interaction/situation/selection/turn-context/MapSpec CAS
      tests 全绿 + 新增历史 projection/resolver tests + Vitest/Playwright。
- [ ] A8 性能：高频 pan/zoom 合并后事件率、有界历史字节、turn context
      长度、恢复延迟 vs 基线（同环境 ≥3 次记录 median）。
- [ ] A9 双语 i18n + a11y（键盘/触屏/aria）。

## 真实链路证据（回填）

- [x] 真实 Pi/dispatcher ×2：`PI_JOURNEY_E2E=1 pytest tests/integration/
      test_pi_view_history_journey.py` → passed（vendor pi ef4a1cfcc 真实
      bridge + stub LLM + 真实 dispatch；step_result 携带实际 verified
      scope bbox/epoch/origin；restore 命令 + 游标 + MapSpec 零突变）。
- [x] 浏览器 E2E ×1：`npx playwright test journeys/j27-view-history.journey.ts`
      → 1 passed（真实手势/相机命令 provenance 上行 + 面板 + restore 命令
      链 + 锚点保存）。
- [x] 工具输入对 oracle：后端 J1 用 count_matching（G24 同链）对历史 bbox
      实际命中数手算对账（武侯 8 / 全市 12）。

## J1–J8 旅程（后端回放层：tests/acceptance/gis_agent/
test_view_history_journeys.py，10 passed）

- [ ] J1 成都学校：缩放武侯→框选→切专题→“回到刚才那张图，按那个范围算
      密度”——历史范围 ID/数据版本/实际工具输入对 oracle。
- [ ] J2 只回上一视图不改图层——数据/样式/锁不变。
- [ ] J3 显式恢复历史内容——preview 无写；CAS+确认后才变。
- [ ] J4 同名/近似历史视图——不随机挑（最小澄清/候选）。
- [ ] J5 旧 ref 撤销/源更新/选择超限淘汰/跨会话伪造——真实错误+替代。
- [ ] J6 refresh/reconnect/多标签/在飞 Agent——revision 与 anchor 不混。
- [ ] J7 恢复时误 ack/旧请求到达——拒收。
- [ ] J8 多 frame/旋转/跨日期线/3D 不可靠 footprint——合法披露。

## 纪律验收

- [ ] 预算记录（已用/可观察额度）；不虚构计数。
- [ ] 分段 commit（语义独立）；PR 标题
      `feat(gis-situation): grounded view history and contextual reference restoration (GOAL-20261128-04)`。
- [ ] 不等线上 CI；失败分基线/引入。
