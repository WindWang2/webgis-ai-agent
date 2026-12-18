# 视觉闭环与自动取景

当产品层远小于地图上仍可见的参照层时（例如 OD 流向只占全市中心一小块），
宿主会在产品结果中直接下发 `zoom_to_bbox`，地图自动对准产品范围；模型指引
`viewport_hint` 仍作为说明保留。自动取景只移动相机，不覆盖您手动选择的视角。

- 自动取景失败或拿不到有效范围时，产品照常落层，结果披露原因码：
  `auto_framing_error` / `bbox_unavailable`。
- 会话偏好 `_map_auto_framing={enabled:false}` 或宿主配置
  `PI_MAP_AUTO_FRAMING=0` 关闭时，不下发自动取景命令，披露
  `auto_framing_disabled`。前端本地偏好 `webgis.map.autoFraming=0` 同样会
  拒绝宿主相机命令并回报该原因；普通图层命令不受影响。
- 长回合的收尾窗口默认在预算 85% 后生效。产品已组装后仍允许一次
  `webgis_map_product` 落层修正（`PI_TURN_CLOSING_WINDOW_EXEMPT_MAX` 可调）；
  导出与 `finalize_display` 仍按原规则放行。
- 「供需 / 数量对比」且有数值字段时，产品默认声明比例圆。若实际落成填色，
  宿主会给出 `expression_proportional_declared_fill` 并尝试一次圆层修复；
  您明确指定的填色、热力等表达不会被强制改写。

## 查看回执

`GET /api/v1/chat/sessions/{id}/runtime` 的 `continuation.turn_closing` 包含：

- `auto_framing` / `auto_framing_executed`：命令是否下发、前端 ACK 终态；
- `closing_exempt_used`：本回合收尾豁免使用次数；
- `expression_repair_triggered`：是否触发表达修复。

没有 ACK 时不会冒充「已执行」，`executed` 保持 false。
