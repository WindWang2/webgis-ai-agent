# GOAL-20261128-05 · acceptance（验收对账）

## 门禁
- [ ] 每个声明支持算子：分区/非分区 oracle + 多布局/并发/边界测试；不可证明 fail-closed。
- [ ] 重复要素不丢（J1）；tile 完成顺序无关；增量结果 == 全量 oracle（J4）。
- [ ] 必跑：test_geocompute_v8_partition.py、test_driver_recompute_service.py、geocompute/refresh/job/security 相关、新增 oracle/chaos。
- [ ] ≥1 条真实 Pi/dispatch journey（J9）+ 1 条 REST/UI job evidence journey。
- [ ] 性能对照记录真实壁钟/CPU/内存（不伪造提升%）。
