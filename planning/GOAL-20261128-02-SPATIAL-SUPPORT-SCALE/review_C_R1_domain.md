# Review C · R1 —— 领域层独立审查（WP1 合同 + WP2 内核 + WP3 compare）

- 审查对象：commit `90ca489c3`（基于 origin/master `c8d27ebb2`），只新增 13 个文件、+4197 行，零既有文件改动（`git show 90ca489c3 --stat` 核实）。
- 审查人：子 Agent C（只读 + 跑测试/脚本复核；未修改任何待审文件；本文件为唯一新建文件）。
- 复核脚本：`/tmp/c-review/oracle_check.py`（oracle 独立复算）、`/tmp/c-review/probe_boundaries.py`、`/tmp/c-review/probe2.py`（边界/政策/性能探测），全部用 worktree `.venv/bin/python -I` 运行。
- 结论先行：**数值内核本体扎实（oracle 全对、守恒精确、确定性成立），但服务层资格预检绕过 5M 候选对硬上限（P1）、两个披露/词表红线缺口（P1/P2）须修后方可放行。**

---

## Findings

### F1 · P1 —— 资格预检绕过 5M sindex 候选对硬上限（「先拒绝不 OOM」红线在 plan 阶段失效）

- 位置：`app/services/support_transform/eligibility.py:171-199`（`_precheck_target_overlap`），关键行 182：`pairs = tgt.sindex.query(list(geoms))` —— **不分块、无上限、一次性物化全部 C(n,2) 候选对并对其全部求交**。
- 矛盾证据：
  - 本文件 docstring（eligibility.py:13-15）声称「清洗/稳定 id/指纹/**分块候选**全部复用内核实现」——预检实际内联重写且未复用 `kernel._bbox_candidate_pairs`；
  - 内核红线（support_transform.py:26-28）「sindex 候选对硬上限 5,000,000——分块计数，超限立即拒绝（先拒绝不 OOM）」——内核 `_check_target_partition` 确实走有界版本，但 plan→execute 流程中 eligibility 预检**先于**一切 cap 检查运行（plan.py:79 先 `evaluate_contract`，后 `_estimate_candidate_rows`）。
- 复现：`/tmp/c-review/probe2.py` Probe C（2500/3500 个共享顶点的扇形三角形目标 = 合法真分区、bbox 全重叠）：
  - n=2500（3.12M 对，未到 5M）：eligibility 通过耗时 **36.95s**、tracemalloc 峰值 **406MB**；
  - n=3500（**6.12M 对 > 5M cap**）：eligibility **仍通过**（refusals=[]），耗时 **82.50s**、峰值 **796MB** —— cap 被整体绕过；同一输入内核直调立即 `cap_exceeded` 拒绝；
  - 外推 n=20000：C(20k,2)=200M 对 ≈ 3.2GB 数组 → plan 阶段 OOM。内核 cap 的存在意义就是兜住这类输入，服务层把兜底拆了。
- 影响：恶意/退化（不规则凹多边形、大规模共享 bbox 的合法分区）目标层在 `build_plan`/`inspect_supports` 阶段即可造成二次方延迟与内存膨胀直至 OOM；execute 阶段的 cap 保护永远轮不到。
- 修复建议：`_precheck_target_overlap` 改用 `kernel._bbox_candidate_pairs`（分块计数、超限 typed `cap_exceeded` refusal），与 plan 的 `_estimate_candidate_rows` 同一实现；这是几行改动。

### F2 · P1 —— 内核 typed 拒绝码 `degenerate_source` 越过服务层封闭词表与异常类型合同

- 位置：`app/services/support_transform/execute.py:76-77, 95-108`（内核调用无 try/except 包装）；`contracts.py:55-76`（`REFUSAL_CODES` 不含 `degenerate_source`，也不含内核码 `overlap_target`/`unknown_semantics`）；contracts.py docstring 自称「拒绝码（封闭集；contracts/eligibility/plan/execute 只从这里取）」。
- 复现：`/tmp/c-review/probe_boundaries.py` Probe D2 —— 零面积源（sliver 1e-7 m²）走服务路径：eligibility **通过**（资格裁决没有零面积源检查）、plan **executable=True**、execute 抛 `SupportTransformError(code="degenerate_source")`，实测 `in_REFUSAL_CODES: False`。
- 影响：以 `SupportServiceError`/`REFUSAL_CODES` 为合同编程的 B 线调用方对这条拒绝**无法 typed 捕获**（异常类型与码都不在合同内）——「typed 拒绝码封闭词表」红线在运行时被打破。内核本身拒绝正确诚实，故非数据安全问题，但属拒绝政策缺口。
- 修复建议（二选一，均可执行）：(a) 把 `degenerate_source`（及 `overlap_target`、`unknown_semantics`）补进 `REFUSAL_CODES`；(b) `execute_plan` 把 `kernel.SupportTransformError` 统一包装为 `SupportServiceError(exc.code, ...)`（对在册码）。附带效果：eligibility 增加零面积源预检可让拒绝提前到 plan。

### F3 · P2 —— `_count_dropped_with_value` 计数错误：清洗重编号导致「携值被丢」误报为 0

- 位置：`app/lib/geo_analysis/support_transform.py:286`（`_clean_areal_layer` 末尾 `out.index = range(len(out))` —— positional id 回退层被重编号）+ `support_transform.py:1067-1087`（用 raw 层 id 集合减 clean 层 id 集合推「被丢的 id」，两层 id 语义已不一致）。
- 复现：`/tmp/c-review/probe2.py` Probe B2 —— 3 个 feature（无 id/name/code 属性 → positional id），中间是携带 pop=500 的 Point（被 `_clean_areal_layer` 丢弃）：
  ```
  dropped_invalid_source: 1（对）
  dropped_with_value_count: 0   ← 真值 = 1（被丢的 feature 带非零值）
  source_total: 100.0（分配本身正确）
  ```
- 影响：只坏披露不坏数值（分配/守恒均正确），但「携值丢失的诚实披露」是该 commit 的卖点语义，实测为假。positional-id 输入（无属性 id 的 FC）是常见形态。
- 修复建议：在 `_clean_areal_layer` 里保留原始位置映射（返回 kept_positions 或以原 index 为 id），`_count_dropped_with_value` 按位置差集计数；或在 raw/clean 两层用同一 `stable_layer_ids` 策略再比对。

### F4 · P2 —— compare 的 `conservation_abs_error` 把诚实残差误标为「守恒误差」

- 位置：`app/services/support_transform/compare.py:228-230`（`abs_err = abs(target_total - source_total)` → `VariantSummary.conservation_abs_error/rel_error`，compare.py:53-56 字段名）。
- 复现：`/tmp/c-review/probe2.py` Probe F —— oracle fixture 全域 vs 部分域（T1+T2）两变体：
  ```
  partial: target_total=1799.97  conservation_abs_error=300.03
           conservation_rel_error=0.1429   residual_total=300.03
  ```
  数值守恒真实误差（ledger `conservation_max_abs_error`）≈ 0；摘要把 **14.3% 「守恒误差」** 呈现给 MAUP 消费者，实为域不覆盖的诚实残差。且 `VariantSummary` 根本没有透出 ledger 的真实数值守恒误差。
- 影响：描述性协议给出系统性误导指标——部分域变体会被误读为「数值不守恒/结果可疑」。
- 修复建议：字段改名 `domain_capture_error`/`unallocated_total`（或直接引用 ledger 的 conservation_*），并把 ledger `conservation_max_abs_error` 加进 VariantSummary。

### F5 · P2 —— 目标全覆盖但值源全缺失的目标被呈现为 `0.0 + method=area_weighted`（未知在目标级暗推为 0）

- 位置：`app/lib/geo_analysis/support_transform.py:798-809`（`target_values = fsum(...)`；`method = area_weighted if covered > 0`）——method 语义是**几何**覆盖，与「值在场」无关。
- 复现（本审查探测，2026-11-29 实跑）：
  ```
  T2 value: 0.0 | T2 method: area_weighted | T2 coverage: 1.0
  missing_value_sources: ['S2']
  ```
  T2 被唯一覆盖源 S2 几何全覆盖、S2 值缺失 → 目标级输出 `pop=0.0, pop_method=area_weighted`。源级 missing 披露在场（好），但 per-target 无任何「此值由缺失源造成」标注，下游制图会把 unknown 渲染成真 0 —— 触碰「未知不可暗推」红线（源级披露无法替代目标级标签）。`execute._apply_additive` 同样只透传该 method。
- 修复建议：目标覆盖全部来自 missing 源时，per-target method 记 `missing_value_coverage`（新增封闭标签）并在 metadata 计数；或目标值置 None + no_value 语义。注意 `tests/.../test_kernel_crosswalk.py::test_missing_keys_disclosed_not_fabricated` 目前钉住的是 T3=0.0（其覆盖源 S3 有真实 0 值，正确）；本 finding 指向「覆盖源全 missing」情形，补测试钉住。

### F6 · P2 —— `stable_id_property` 合同字段从不生效（静默忽略）

- 位置：`app/services/support_transform/contracts.py:108`；`grep -rn stable_id_property app/` 仅命中定义行，全仓库无消费。
- 影响：调用方声明 `stable_id_property="GEOID"` 后，内核仍按 id/name/code→行序取 id —— 合同承诺的能力静默不生效（plan/execute 内部自洽、数值不坏，但指纹/披露的 id 语义与调用方认知可能分叉）。
- 修复建议：接入 `stable_layer_ids`（显式属性优先），或构造期/政策期 `not_implemented` 拒绝该非空值——不许静默忽略。

### F7 · P3 —— 内核 docstring「守恒恒等式浮点内严格成立」 overstated

- 位置：`support_transform.py:709`。实测（Probe M：v=0.3/3.0/1e16/0.1 各种权重）均严格成立；理论分析（Sterbenz 区内减法精确）表明一般情形误差 ≤1 ulp，由 `max(1e-6, rtol·|v|)` 容差兜底。建议措辞改为「≤1 ulp、容差内成立」。不影响正确性。

### F8 · P3 —— `_check_extent_supported` 仅转 bbox 四角（存疑）

- 位置：`support_transform.py:322-325`。投影矩形边界映回经纬度是曲线，极值不必在角点；对 6°/84° 门槛的边缘 case 可能差角秒级。**存疑**：未构造出实际误判样本。验证方法：构造经度跨度恰在 6°±ε 的 32648 帧 region，对 bbox 边密集采样转 4326 后与四角结果对比。门槛本身是数量级防线，角秒级误差不构成科学错误。

### F9 · P3 —— 杂项（不阻塞，逐条可执行）

1. `inspect_supports` 传 17~64 个字段名 → 裸 pydantic `ValidationError` 崩溃（service.py:69 `[:64]` 与 contracts.py:29 `MAX_FIELDS_PER_SUPPORT_CONTRACT=16` 不一致）。实测复现（Probe H）。修复：切片对齐 16 或 typed 拒绝。
2. 内核 `ERROR_CODES` 的 `unknown_semantics` 从未被 raise（support_transform.py:83，grep 全仓库仅定义）——死词目，删除或接线。
3. 零面积**目标**静默放行（与零面积源拒绝不对称）：实测 coverage 0.0/method=no_source_coverage/value 0.0；无害但属数据质量伪影静默吸收，建议与源侧同政策或计数披露。
4. `extract_source_values`（gdf 路径）把 bool 值静默转成 1.0，而 `apply_crosswalk`（dict 路径）显式拒绝 bool —— 同一语义两套政策（实测复现）。建议 gdf 路径同样拒绝。
5. compare 时间口径检查：`compare.py:138` 要求双侧均非 None 才比对 → 合同基准 `time_basis=None` + 变体 FC 声明 `time_basis="x"` 时静默放行。建议 None 也视为一类口径（absent）参与一致性裁决。
6. 率字段分子源缺失时，per-target rate 仍以部分分子计算，method 恒为 `ratio_of_transformed`（execute.py:254-269）；ledger 有 `missing_value_count` 但目标级无标注。建议同 F5 的 per-target 标注策略。
7. `shapely.is_empty(None)==False` 且 `area(None)==nan`（实测），故 `support_transform.py:538-545` 的 `empty[k]` 守卫在「intersection 返回 None」的假想情形下会放行 NaN 行；实测 GEOS 对合法非空输入返回空几何而非 None（Probe P），当前不可达 —— 防御性 P3，可在守卫中加 `inter is None` 分支。
8. `apply_crosswalk` 多余键抛裸 `KeyError`（docstring 已声明）；对 B 线建议改 typed。
9. `_apply_rate` 相对误差/迁移矩阵口径：`unit_rel_error` 以粗值 (ys) 为分母、迁移矩阵类别边界各按自身分布分位数取 —— 均合理但未在披露字符串中写明口径，建议 disclosure 注明。

### 数值与权威一致性核对（无 finding，记录核对结论）

- **面积权威**：`build_area_crosswalk` 先过 `projected_local_metric` 门 + 范围门（≤6°/≤84°）才调 `_metric_zone_area_m2`（aggregation.py:301-370）；该函数对 local-metric 帧**立即返回平面面积**，geodesic 回退分支不可达 → 不存在平面交面积 ÷ 大地测源面积的混搭。✅
- **CRS 门**：`classify_crs`（crs_safety.py:115-154）3857→`projected`（拒绝）、326xx/327xx→local metric、pyproj 兜底带 #1720 尺度失真闸 —— 与内核声明一致；4326/3857/异帧拒绝均有测试钉住。✅
- **id 策略**：`stable_layer_ids` 与 `dasymetric._source_id`（dasymetric.py:365-371）同为 id/name/code→行序。✅
- **真分区预检去重**（`left < right` 剔自对与重复）与「边界接触面积≈0 不算重叠」语义正确，有测试钉住。✅
- **fsum 贯穿性**：逐目标收集后单次 fsum（内核 798）、逐源 allocated fsum（783）、covered fsum（765/805）、ledger 全部 fsum（execute.py:224-227）——未发现用 builtin sum 累加浮点值的主路径（`_largest_remainder_rows` 的 `sum(floors)` 是纯整数和，精确）。✅
- **compare 红线**：`descriptive_only=True` 恒在；payload 无 confidence/significance 词汇（测试用 json 全文断言）；Spearman 手写平均秩并列校正正确；嵌套验证（逐细面恰落一粗面 + 面积铺满双向校验，rtol 1e-6）正确且失败一律 `not_comparable_units` 不强行 join。✅

---

## 边界探测汇总（全部实跑）

| 输入 | 行为 | 判定 |
|---|---|---|
| bowtie 自相交源 | make_valid→双子三角，权重 0.5/0.5，守恒 ✅ | 修复政策正确 |
| 源=目标同层 | weight=1.0、残差 0 ✅ | 恒等转换正确 |
| 单源单目标 | weight=1、LR 正常 ✅ | — |
| tolerance 0/负 | ValueError（构造期）✅ | — |
| tolerance 1e18 | 所有源 degenerate_source typed 拒绝 ✅ | 可接受（消息清楚） |
| 带洞目标（洞盖住源） | 残差诚实 25/100、coverage 按公式 1.0 ✅ | — |
| 目标带洞/空洞层 | 洞计入 target_area（coverage 0.9998 断言点）✅ | — |
| NaN/inf/负值/缺键/多键 | 全 typed 政策正确（测试钉住 + 抽查）✅ | — |
| 负值 + largest_remainder | Σ=-5 严格保号 ✅（语义怪异但确定性/守恒成立） | P3 备忘 |
| GC 含面/仅线 | 取面并集 / 丢弃计数 ✅ | — |
| 重排不变/跨进程指纹 | 逐位一致、sha256 跨进程一致 ✅；positional id 依赖 index 标签（文档化条件「保持 IDs」）✅ | — |
| shapely.intersection 离散对 | 返回空 Polygon 非 None ✅ | F9.7 防御性备忘 |

---

## 复跑测试（--no-cov，2026-11-29）

```
$ .venv/bin/python -m pytest tests/unit/support_transform/ --no-cov -q
78 passed, 2 warnings in 34.84s     （退出码 0）
```
- 78 = test_kernel_crosswalk(37) + test_contracts_eligibility(31) + test_compare(8) + test_property_invariance(2)，与 commit 信息一致。
- 无 skip/xfail/恒真断言（grep 核查）；断言均为具体数值/码级绑定，未见空壳。
- 20k×20k 规模用例独立复测（同 fixture，`/usr/bin/time` 不可用，改用 perf_counter + rusage）：**elapsed 4.33s、peak RSS 196MB（含解释器+geopandas 基线约 90MB）、mass_conserving=True** —— 测试内断言（<8s、tracemalloc<500MB）成立。A 报「~2.1s/41MB」在本机未复现（口径差异：41MB 疑为 tracemalloc 口径而非 RSS；时间差异或为机器/缓存）。**存疑项，不影响测试 bound 的诚实性。**

## 复算 oracle（独立实现：纯 shapely 手算，不 import 内核；再与内核输出对照）

| 量 | 任务书绑定值 | 独立复算 | 内核输出 |
|---|---|---|---|
| T1 pop | 1200.0300030003 | 1200.0300030003（差 0） | 1200.0300030003（逐位同） |
| T2 pop | 599.9399939994 | 599.9399939993999（−1.1e-13） | 同独立值（逐位同） |
| T3 pop | 300.0300030003 | 300.03000300030004（+5.7e-14） | 300.0300030003（差 1 ULP，求和序） |
| Σ pop | 2100 | 2100.0（精确） | 2100.0（精确） |
| households LR | 400/200/100，Σ=700 | 手算 floors {100,199,100}→补 T2 | {T1:400, T2:200, T3:100}，Σ=700 ✅ |
| T3 coverage | 0.875 | 0.875（精确） | 0.875（精确） |
| T2 coverage | 0.9998 | 0.9998（精确） | 0.9998（精确） |
| 部分域 S2 residual | 300.0300030003 | 300.0300030003001（+1.1e-13） | 同独立值（逐位同） |
| 守恒恒等式 Σtarget+Σresidual | =Σsource | 2100.0 精确 | mass_conserving=True，max_abs_err=0.0 |

fixture 洞坐标差异（任务书原文 (1500,400)-(1600,600)=20,000m² 与绑定面积 1,999,800 矛盾）已在被审文件 docstring（test_kernel_crosswalk.py:19-26）中如实披露并取 200m² 变体保住全部绑定值 —— 处理诚实，与我收到的基准一致。

## 总体结论：**须修后放行**

- 可放行部分：数值内核（oracle 全对、守恒精确、残差账本/覆盖公式/确定性/指纹全部实测成立）、合同词表与语义政策矩阵、compare 的嵌套验证与描述性红线 —— 质量高，测试真实非空壳。
- 放行前置（按序）：F1（eligibility 预检接 cap，几行改动）、F2（词表补齐或 execute 包装）、F3/F4/F5（披露正确性）、F6（合同字段生效或显式拒绝）。P3 项不阻塞，建议随手修。
- 诚实纪律说明：F8 为存疑项（附验证方法）；性能数字与 A 报差异如实记录为口径/机器差异；所有「实际输出摘要」均为本机实跑结果，脚本在 /tmp/c-review/ 可复查。
