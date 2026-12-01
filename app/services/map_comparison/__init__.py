"""Map Comparison —— 情境化多地图对比的服务面（GOAL-20261201-06）。

职责边界（防重复施工）：

- **不是第二套候选/视图/渲染权威**：窗格绑定只持有对既有权威的**引用**
  （committed MapSpec、scenario 候选注册表、视图锚点注册表、MapSpec
  checkpoint），数据 payload 永不进入本包；
- **只读审阅投影**：候选预览在父会话授权内读取分支 MapSpec，零突变
  （不触 ``apply_gis_mutation``、不写父会话、不触发 adopt）；
- **有界**：场景记录 / 命名现场注册表 / 可比性证据全部有上限，超限 typed 拒绝；
- **同一服务函数**供 HTTP 路由与 Pi 工具调用（ADR-0303 D5 同款纪律）。

前端镜像：``frontend/lib/map-comparison/binding.ts``。
"""

from __future__ import annotations
