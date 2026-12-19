# Determinism Certification（自动生成）

> 由 `python scripts/gen_determinism_certification.py` 从
> AlgorithmRegistry 派生，请勿手改。行为认证（规划/算法/
> artifact 双跑一致）：tests/quality/
> test_determinism_certification.py。

## 分类汇总

| class | count | 语义 |
|---|---|---|
| deterministic | 237 | 确定性计算（同输入同输出） |
| seeded-stochastic | 35 | 种子化随机（可复现；种子来源已声明） |
| stochastic-unseeded | 4 | 无种子随机（声明型 nondeterministic） |
| INCONSISTENT | 0 | 自相矛盾声明（deterministic=True 且 unseeded）——禁止 |
| total | 276 | |

## INCONSISTENT / stochastic-unseeded 明细

- `admin.boundary_lookup`（stochastic-unseeded，status=EXPERIMENTAL）
- `poi.area_search`（stochastic-unseeded，status=EXPERIMENTAL）
- `public.observation.materialize`（stochastic-unseeded，status=EXPERIMENTAL）
- `raster.source.weather_radar`（stochastic-unseeded，status=EXPERIMENTAL）

- 内容指纹：`813645bd6176bf2e…`
