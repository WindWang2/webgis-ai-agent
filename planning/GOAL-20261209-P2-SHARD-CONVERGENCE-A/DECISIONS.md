# DECISIONS — GOAL-20261209-P2-SHARD-CONVERGENCE-A

逐例分诊记录。分类 ∈ {测试过期, 产品回归, 环境假设, 基线需重钉}。

## D1. FIX-IMP-01：`tests/test_import_boundaries.py::test_real_tree_has_no_boundary_violations`（验收清单项）

- **分类**：产品回归（#2387 / commit 66d269271 引入 core→services 回潮边）。
- **证据**：`app/core/network.py:117`（懒 import `app.services.data_fabric.security.ssrf_safe_tcp_connector`）；门禁输出两条违规；该 commit 是 12-09 波安全修复，晚于上一轮 import 边界绿态。
- **契约**：ADR-0216（`scripts/check_import_boundaries.py` FORBIDDEN 表：app.core 禁 import app.services）；修复提示「共享形状下沉 kernel 或上层注入」。
- **处置**：新建 `app/core/ssrf_http.py`（原件平移，顶层仅标准库 + aiohttp 函数级懒加载，沿用 `app.core.egress` 纪律）；`security.py` 再导出保 face（services→core 合法方向，有 #2392 先例）；`network.py` 改引 kernel。**选下沉而非注入**：注入需 services 在 import 时注册工厂，若无人提前 import security 则静默失去 SSRF 钉扎（安全弱化，不可接受）。**选下沉而非 h01:allow**：`test_allow_escape_hatch_unused_in_repo` 锁定全仓 0 逃生口，开逃生口=弱化门禁。
- **行为面**：零改动（同名类对象、同清单、同语义再导出）；42→64 项回归两遍通过；ruff 全绿。
- **归属核对**：`app/core/network.py`、`app/services/data_fabric/security.py` 不在 P1/P3/P4/P5 占用面。
