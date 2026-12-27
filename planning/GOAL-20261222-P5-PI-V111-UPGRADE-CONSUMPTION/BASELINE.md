# BASELINE — GOAL-20261222-P5（vendor Pi v1.10.0 → v1.11.0）

- 基线 commit：`origin/master 5b4e8b45b6aa0af691489960a773ca5c00026180`（2026-12-22；开局 fetch 实测与任务书快照一致，无漂移）
- worktree：`/home/kevin/projects/webgis/wt-20261222-p5`（分支 `zcode/p5-pi-v111-upgrade-consumption-20261222-5b4e8b45`）
- vendor/pi gitlink（升级前）：`23b38e60d3506a7fefc2b31db65e680f4d7a8350`（v1.10.0，mode 160000）
- floor：`PI_MIN_VENDOR_TAG = "v1.5.1"`（`app/services/chat/pi_compat.py`，本波不动）
- ADR 最大编号（master）：0359（本波预分配 0362）

## 升级前基线读数（host = 5b4e8b45b + vendor v1.10.0，2026-12-23 实测）

- 构建基线：`npm_config_registry=https://registry.npmmirror.com bash scripts/build-vendor-pi.sh --reinstall`
  EXIT=0（模型数据缓存 `843110b7616ae3bb` 种子命中 → build:offline；npm ci 走 npmmirror；
  entry sha16 `e0d6af89df69904c`——机器本地值，与上一波 `4b1b16518f3704fe` 不同属构建非确定性的正常现象，
  doctor 只比对 manifest 与实际产物一致性，无固定常量要求）
- `python scripts/pi_doctor.py`：EXIT=0，无 FAIL，七域 PASS
  （完整输出 `pi_doctor.baseline.txt`）。预算字段基线（逐字节比对锚点）：
  - `tier2_budget=16910/18432 (headroom=1522, evicted=11)`
  - `surface_budget=31408/32768 (headroom=1360, dropped=8)`
  - `strict_ratio=640/686 (93.3%)`；`constrained_sampling_ratio=640/640 (100.0%)`；`surface 686 tools`
- `python scripts/pi_tool_description_budget.py --report`：三 case 输出见 `budget.baseline.txt`

## 环境事实（本波特殊约束）

- 本机 github.com / api.github.com / models.dev 在本波执行期内 TLS 中断
  （TUN 代理 fake-IP `198.18.0.0/15`，出口节点对 github 不通；开局 fetch 成功过，属节点抖动）。
  缓解：①后台连通环轮询；②git 对象取自本地既有克隆（含 v1.10.0 全量对象）+ 等恢复后增量 fetch；
  ③npm 走 `registry.npmmirror.com`（可达，pi-ai@1.11.0 tarball 在架）；
  ④release 正文与上游事实经 web_reader（服务器侧网络）取得。
- 上游 v1.11.0（任务书已核对事实 + 本波 web_reader 实读 release 正文双重确认）：
  发布 2026-12-21，标签提交 `968e93846beaa5c881d32ed95dd8b7be072e323f`；
  npm `@earendil-works/pi-coding-agent@1.11.0` 发布时间 2026-12-21T22:22:18Z（npmmirror 元数据）。
