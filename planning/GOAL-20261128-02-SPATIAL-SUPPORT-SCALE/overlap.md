# Overlap｜GOAL-20261128-02 与其它线边界

## 不越界声明

- #2291 survey_sampling（概率抽样/面积估计）：只读参考 `_largest_remainder` 模式；不改其任何文件。
- #2272 method_experiment：不进其五族卡；WP3 为独立域协议；不改其 runner/协议。
- #2286 task-data-supply / #2285 linked-exploration / #2287 diagram symbols / #2278 design specs / #2285 交互联动：WP4 仅经既有能力入口绑定，不改实现。
- 05 geocompute 分区（app/services/geocompute/）：内部不动。
- 01 Pi host / vendor/pi：pin 不动。
- #2273 data fusion、#2274 carto-multiscale：不重做其功能。

## 潜在共享文件（集成期注意）

- `app/tools/__init__.py`（工具注册表）：追加一行登记本线工具模块——合并冲突时保留双方行。
- `app/lib/gis/algorithm_registry.py`（算法 descriptor 种子）：追加本线 descriptor 条目。
- `app/lib/gis/artifacts.py`（SEED_ARTIFACT_TYPES）：如需新 artifact 类型则追加。
- `frontend/lib/api/`、`frontend/components/`：新目录为主，少改共享文件。
- migrations：本线尽量零 DB 迁移（状态走 session/artifact 体系）；若必须则单 head。

## 同机并行线

19 个 worktree 共享宿主；本线用独立端口/临时目录；重型 pytest worker ≤4；无跨线锁需求（测试本地文件级）。
