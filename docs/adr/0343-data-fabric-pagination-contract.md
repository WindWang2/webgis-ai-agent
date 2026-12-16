# ADR-0343：数据访问分页契约——returned_count / total_matching / has_more / truncated 在五适配器上的取值规则

**Date:** 2026-12-14（基线 2026-12-14）
**Status:** 已实现
**Branch:** `zcode/p4-data-access-issue-sweep-20261214-8e78987a`
**Baselines:** ADR-0094（QueryResult V2 additive 字段）· ISSUE-D04/D09（truncation 诚实语义）· origin/master `8e78987a1`

## Context

2026-12-13 清扫开出的分页诚实性缺口（#2423–#2427）：

1. `local_file` GeoJSON/sqlite 查询不填 `returned_count` / `total_matching`
   / `has_more`，落到 schema 默认 `0 / 0 / False` —— 调用方把仍有后续页
   的结果当成已结束（静默截断；真实总数只藏在 `metadata.total_matched`）；
2. `GeoPackage` 把 `limit=0` 当「不限页大小」读出整层（受 50k 预算帽），
   与 `local_file` 的空页语义相反；
3. `WFS` 在本地余项/temporal 过滤后用**过滤后**行数与远端 `numberMatched`
   比较，末页误报 `has_more=True`，客户端多翻一个空页；
4. `FlatGeobuf` 的 bbox 精确过滤在定长读窗口之后、offset 切片之前（#1788
   残留的窗口序问题）；远程下载获 `dl_lock` 后不重查缓存，并发等待者
   重复下载（#2427）。

`QueryResult` 四个分页字段在仓库内已有一个事实标准：**未知总数的既定
表示是 `None`**（GeoPackage bbox 路径、FlatGeobuf 截断路径、WFS/STAC
本地余项路径都在用），schema 默认值 `0` 是历史包袱；消费方
`materialization_service._honest_truncation`（ISSUE-D09）把
`None or ==0` 都按 unknown 处理，翻页泵按 `has_more or truncated` 判续页。

## Decision

### 1. 字段语义（五适配器统一）

- **`returned_count`**：本页 `features` 数，恒精确，绝不 0 占位。
- **`total_matching`**：查询（含全部谓词）命中的**总**行数。可证 →
  `int`；不可证 → **`None`（唯一未知表示）**；`0` 只表示可证零。
  绝不冒充：本地余项过滤在场时，远端 `numberMatched` 只是下推半的
  命中数 → 置 `None`（STAC 的 `metadata.remote_scoped_matched` 披露
  先例继续沿用）。
- **`has_more`**：以当前 offset/limit 继续翻页还能取到行。总数已知 →
  `offset + returned_count < total_matching`；未知 → 哨兵（+1 行探针 /
  **本地过滤前**的远端窗口 / `links.next` 权威）。
- **`truncated`**：本结果窗口在扫描预算/页窗口内未覆盖全部命中。在本
  五适配器上 `truncated == has_more`（STAC 聚合模式的「截断即拒绝」
  不在此列）。

### 2. 各适配器取值规则表

| 情形 | 字段 | local_file（GeoJSON/sqlite） | GeoPackage | WFS | FlatGeobuf | STAC |
|---|---|---|---|---|---|---|
| 任意页 | returned_count | 本页行数 | 本页行数 | 过滤后 returned | len(out) | 过滤后 returned |
| 总数可证 | total_matching | 过滤后精确计数（sqlite=COUNT(*)） | 非 bbox=read_info 整层计数；bbox=None | numberMatched；本地余项在场=None | 未截断=精确命中数；截断=None | numberMatched；本地过滤在场=None（+remote_scoped_matched） |
| 首页（limit=2/5 行） | has_more | offset+returned < total | +1 行哨兵 / 计数 | 过滤前 remote_window≥limit 或 matched>offset+remote_window | len(features)>offset+limit | returned≥limit 或 matched>offset+returned 或 next_link |
| 中间页 | 同上 | 同上 | 同上 | 同上（STARTINDEX 下推） | 同上（offset 切片） | 同上（cursor 链，next_link 权威） |
| 末页 | has_more | False | False | **过滤前窗口**判定（#2425：本地过滤丢行不得误报） | False | next_link 缺席 → False |
| limit=0 | — | **空页**；has_more=可证总数>offset | **空页**（#2424）；非 bbox=read_info 计数、bbox=1 行探针 | **不可达**（normalize `or 100`） | **不可达**（同左） | **不可达**（同左） |

- **limit=0**：legacy 本地适配器（local_file、GeoPackage）不经过
  `normalize_query_spec`，limit=0 语义统一为**空页**（与 sqlite
  `LIMIT 0` 一致），`has_more` 在可证时给真值（ GeoPackage bbox 路径
  用 `skip_features=offset, max_features=1` 的 1 行探针，近零成本）。
  V2 路径（WFS/FlatGeobuf/STAC）limit=0 被
  `normalize_query_spec`（`raw_limit or 100`）规范化为默认页，契约的
  limit=0 情形仅由 legacy 适配器体现；一致性测试对 V2 适配器验证
  「直发 limit=0 按规范化页返回」而不是空页。
- **过滤后窗口**（#2425）：WFS 的 `numberMatched` 比较用**本地过滤前**
  定格的 `remote_window`（与 STAC 先截断后过滤的口径一致）；无本地
  过滤时 `remote_window == returned`，行为不变。
- **bbox 分页窗口**（#2426）：FlatGeobuf 读前缀按**过滤后**的匹配行计
  —— 凑满 `offset+limit+1`（哨兵）或包络命中读完才停（前缀倍增，
  封顶 `execution.max_rows+1`，超限 typed 拒绝）。实测注记：pyogrio
  0.13.0 自带 GDAL 的引擎级 bbox 过滤已是精确相交并回填定长窗口，
  旧代码在本栈上不漏行；且本地兜底 `_filter_features_by_bbox` 与引擎
  同为包络级——包络级引擎 + 包络级本地过滤语义一致、不产生差异信号。
  该扩展循环把「窗口按过滤后匹配行计」固化为不变量，实际防御的是
  「本地过滤升级为精确几何 + 引擎为包络级」的组合（review F-2 措辞
  对齐），回归用例钉契约而非复现历史缺陷。
- **FlatGeobuf 远程下载**（#2427）：获 `dl_lock` 后重查 `_FGB_CACHE`
  （锁外检查发生在前一个下载者完成之前），命中直接返回。

### 3. 一致性测试落点

`tests/unit/test_data_fabric_pagination_contract.py`：五适配器用同一组
夹具（5 要素）跑**首页 / 中间页 / 末页 / limit=0** 四种情形，按本 ADR
第 2 节的表断言四字段取值。本地适配器用真实文件（GeoJSON / GeoPackage /
FlatGeobuf），WFS/STAC 用会话级 fake（`numberMatched` 按页披露；
STAC 用 `links.next` 游标链）。

## Consequences

- `total_matching=0` 与 `None` 语义分离后，`materialization` 泵的
  「未知即 truncated」保守口径（D09）不变；`local_file` 不再对多页
  数据谎报 `has_more=False`。
- GeoPackage 的 limit=0 由「整层」改「空页」是一次**行为变更**：全仓
  无调用方依赖「不限」语义（grep 核对）；旧语义用例
  （#2233 波次的 `test_geopackage_unbounded_scan_budget_unchanged`）
  按新契约改写。
- FlatGeobuf 的扩展读循环在引擎已精确回填的栈上首轮即止，无性能损失；
  封顶 `max_rows+1` 保证最坏情况有界且 typed 披露。
