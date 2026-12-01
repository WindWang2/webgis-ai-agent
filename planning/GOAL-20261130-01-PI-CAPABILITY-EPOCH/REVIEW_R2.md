# REVIEW_R2 — 独立复审与反例攻击

复审人：全新独立 Agent（未参与实现/R1）；review-only，所有反例/合并/生成器
验证在 `/tmp/r2_attacks`，任务工作树 tracked 文件未被评审修改。

## 最终 diff 与 R1 修复核验

- 最终 diff（不含误纳入后已清理的环境 symlink）：50 文件；核心代码约
  20 文件，其余为测试/前端/规划文档/3 个生成文件。
- R1 修复逐项复核 PASS：F1 三处 `to_thread`；F2 双开关 blocked；F3
  局部快照 + None 回退；F4/P3-6 ring 跳过；F5 真实 worker_count +
  truncated；F7 registry 回读 + service canonical version；C1 确定性
  blocked 测试；C2 nightly 车道；C3 bridge=None 断言；C5 真无锁快路径。
- 只读投影不变式、锁纪律、resolve 调用方、deprecate owner 隔离、
  skills-lock、可见性白名单均无新发现。

## 反例攻击（12/12 PASS）

1. `PI_CAPABILITY_EPOCH_REFRESH=0 + PI_SURFACE_HOT_RECYCLE=0` → blocked，
   `generation_changed=False`，requires 指向 respawn，note 同时说明两开关。
2. `invalidate → immediately get` 返回非 None；并发 invalidate/get/refresh
   混跑 2 秒无异常/None/死锁。
3. draft 直调 deprecate → None，行保持 draft；错误 owner/不存在 → None。
4. service 并发弃用两次均成功并返回 deprecated；顺序重复弃用返回
   `already_deprecated=True`；弃用 draft → typed `MODEL_NOT_PUBLISHED`。
5. pool 20 workers → `worker_count=20`、渲染 16、`truncated=True`。
6. `_native_layer_mode` 与 `refresh_evidence` 11 组网格完全一致。
7. epoch 状态边界/死亡 bridge 降级正确；ring 零变化不记、真实变化记 1、
   容量 32。

## 独立运行证据

| 项目 | 结果 |
|---|---|
| 核心单测（epoch/workers/lifecycle/cancellation/workflow_runtime/model_authoring） | **584 passed**，exit 0 |
| epoch 真实进程 journey | **1 passed**，exit 0 |
| G30 真实技能作业旅程 | **1 passed**（26.81s），exit 0 |
| 成都小学/地图 stub-LLM 旅程 | **1 passed**（30.03s），exit 0 |
| G39 真实栅格采样旅程（Redis+Celery+GeoParquet） | **1 passed**（61.26s），exit 0 |
| user model 真实旅程（修复后） | **1 passed**（8.32s），exit 0 |
| 前端 card + system-health vitest | **13 passed**，exit 0（主 Agent 后续新增权限态后 16 passed） |
| j51 mock 档 | **1 skipped**（real-only 诚实 skip），exit 0 |
| 跨线合并（vs 02 线 #2311） | 仅 3 个生成文件内容冲突；临时合并树重跑三个生成器后 drift 闸 **2 passed**，冲突文件 0 |
| CI 车道 diff | 纯加性（nightly 命令追加 epoch journey），PASS |

## R2 发现与主 Agent 修复

**Medium — model builder fixture 工具数 8→9 回归**

- 位置：`tests/integration/test_pi_model_builder_journey.py:144`
- 根因：本线新增 `webgis_model_builder_deprecate` 后，真实旅程 fixture 仍
  断言精确 8 工具，setup 直接失败。
- 修复（commit `583217e25`）：改为必需 9 工具集合（未来加性工具不阻断）；
  同一真实旅程追加 publish→run→deprecate→显式版本 instantiate typed
  `MODEL_NOT_PUBLISHED`→catalog deprecated。
- 主 Agent / R2 独立复跑均 **1 passed**（8.20s / 8.32s）。R2 补丁复核 PASS。

## 待回填的本地真实验收

- cube window 真实旅程：**baseline FAIL（非本线回归）**。R2 首次受外层
  600s 预算截断；主 Agent 补 CI 依赖 zarr 后发现 driver 实际快速失败于
  `ZarrUnavailable`，且 verdict 后 uvicorn/Pi 残留导致外层挂住。已补最小
  共享测试清理修复（commit `ca83250af`）。补 zarr 后旅程在 warmup 通过、
  cube describe 及后续失败；在 master 基线代码上运行同一 driver 得到
  完全相同 verdict（warmup=true，其余=false，ok=false）——不冒充 PASS，
  不阻塞本线（第二栅格域由 G39 真实旅程满足）。
- j51 真实浏览器旅程：**1 passed（48.4s），exit 0**。真实隔离 FastAPI +
  真实 Pi worker 池 + Chromium；覆盖 digest 对账、键盘导航、暗色主题、
  390px 窄屏、指纹不渲染。首跑顺序问题已修复（先暗色再进入设置）。

## 当前裁决

**ready**：R2 唯一发现的 model fixture 阻塞已修复并独立
通过；cube 与真实浏览器两项结果回填后，若无新增 P0/P1/P2 即最终 ready。


## 最终补丁复核（R2 独立）

- `ca83250af` cube driver 清理：PASS（仅测试进程卫生；server/thread/stub
  均在 try 前初始化；清理异常不覆盖 verdict）。
- J51 最终顺序：PASS（先暗色再开设置；真实浏览器 1 passed / 48.4s）。
- G39 覆盖第二栅格域；cube 在 master 基线同 verdict 失败，非本线回归。
- `git diff --check 316d8d159...HEAD` exit 0。
- **未发现新 P0/P1/P2；R2 最终裁决：ready。**
