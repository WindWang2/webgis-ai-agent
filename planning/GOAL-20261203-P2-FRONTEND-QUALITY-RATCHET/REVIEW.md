# REVIEW — P2 前端质量棘轮（独立 review 记录）

Reviewer：独立只读 subagent（对抗性 review，不参与实现；实跑了 typecheck/lint/棘轮测试/test:a11y 并双向复核基线数值 108/37 → 78/34 与禁改清单）。
结论：**ACCEPT-AFTER-FIXES**。计数：P0 ×0 / P1 ×2 / P2 ×3 / P3 ×3。

## 逐条清偿

| 编号 | 发现 | 处置 | 复验 |
|---|---|---|---|
| P1-1 | template-gallery 卡片 `onKeyDown` 未做 target 守卫：焦点在嵌套 Apply 按钮上按 Enter/Space 被卡片 `preventDefault` 吞掉且误触卡片选择 → Apply 键盘不可达（修复引入可达性回归） | 卡片 onKeyDown 增加 `if (e.target !== e.currentTarget) return;`——子按钮键盘事件走原生激活路径 | template-gallery-v2.test.tsx 17/17 ✓ |
| P1-2 | query-pane 的「Escape 真修」是死代码：内层内容面板 `onKeyDown={stopPropagation}` 把播放器控件冒泡的 Escape 全部拦截，外层 handler 任何焦点位都收不到；LEDGER 声称的键盘关闭路径不存在 | 内层 handler 改为 `Escape → onClose()` 转发、其余键保持 stopPropagation（真实键盘路径 = 焦点在播放器控件内经冒泡触发）；外层 handler 保留兜底；注释同步改写 | typecheck ✓；语义复核：焦点在弹层内 → Escape 命中内层 → 关闭 ✓ |
| P2-1 | axe 棘轮未接入任何 CI lane——基线只靠开发者自觉，PR 上不会咬合 | quality-e2e.yml nightly full-mock job 增加独立 step `pnpm run test:a11y`（mock 档，实测 15s）。注意：这是新增独立 step，不是把 a11y 并入 smoke/full 两个 playwright project lane（后者仍由 `--project=journeys` 严格保持） | workflow 语法 ✓（yaml 结构对齐相邻 step） |
| P2-2 | `moderatedBucket(perRule)` 恒等返回全部 impact 计数，绿/红路径侥幸闭合（靠断言顺序而非函数契约）；复用时 serious 会被静默计入基线 | 改为按 `violations` 的 impact 契约过滤（critical/serious 显式跳过），调用点传 `results.violations` | test:a11y 四路由 0/0/0/0 exit 0 ✓ |
| P2-3 | role=button 内嵌真 Apply 按钮属 ARIA nested-interactive 反模式（axe best-practice 档，lane 不扫抽屉态所以不可见） | 保留 role=button（P1-1 target 守卫后键盘语义正确），卡片注释补「已知豁免依据 + 更优解（容器非交互 + 覆盖按钮）留待后续」 | 注释成文 ✓ |
| P3-1 | role 窄化注释「与旧行为等价」不准确（旧 any 直通下域外 role 渲染在 assistant 侧，新代码在 user 侧）；但服务端查询层已过滤（chat.py `role.in_(("user","assistant"))`），实际风险为零 | 注释改为准确表述（防御窄化 + 服务端过滤证据） | 注释成文 ✓ |
| P3-2 | 基线测试 `isExcluded` 对绝对路径做段匹配，检出路径恰含 scripts/__mocks__ 段会整目录误排除 | `collectTargetFiles` 先 `path.relative(FRONTEND_ROOT, full)` 再判定 | any 棘轮测试 ✓（计数不变 78/34） |
| P3-3 | `/p` stub 的 glob 对 query 全串锚定，reader-api 未来加 query 即失配（fail-closed 但难排查） | doc/map 端点补 `${base}?*` 变体路由（features/summary 本就以 `*` 结尾）；handler 改用 Playwright `Route` 类型 | typecheck ✓ + test:a11y ✓ |
| P3-4 | eslint 恢复条件注释粒度泛化（挂在 5 条 off 规则块内） | 接受现状：恢复条件以「对应规则」泛指 + CI step 已落地（P2-1），语义完整。不改。 | — |

## Review 修正采纳的其他措辞

- command-palette 豁免注释：键盘处理在**输入框（combobox）的 onKeyDown**，不是「容器 L279」——注释已改准确。
- embodied-hud 按钮行 onKeyDown stop 属 lint 对称性死代码（无害）——保留（机械对称类处置的定义如此，LEDGER 已注明）。

## 未清偿项

无 P0/P1。P2 全清偿；P3-4 有意接受（理由如上）。
