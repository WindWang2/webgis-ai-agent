# QA Cases v2 总验收报告（Case-01～Case-20）

> 状态：**终版**——20 案全部终审，Phase 2 收口。
> 终审：2026-12-23 19:10

## 一、20 场景总验收矩阵（当前）

| 案 | Wave | 数据源 | 最佳轮次 | 裁决 | 关键证据/缺口 |
|---|---|---|---|---|---|
| 01 航班动态 | 1 | OpenSky | r2 | **PASS** | 旋转机标/高度分级/详情刷新 |
| 02 水文水位 | 1 | USGS IV | r4 | **PASS** | 24h 过程线联动 |
| 03 海况波高 | 1 | Open-Meteo Marine | r7 | **PASS** | 波向箭头/高浪区/7 轮长征 |
| 04 火山板块 | 1 | USGS+PB2002 | r9 | 强部分 | nearest 链全实证（Salton 1.2km/夏威夷 3561km 地理真值）+12 层/仅终态 z0.8 取景崩 |
| 05 升温异常 | 1 | Open-Meteo Archive | r2 | **PASS** | 发散色带 0℃ 中点 |
| 06 点密度 | 2 | Census+TIGERweb | r1 | **PASS** | 4151 点=830235/200 精确/多边形内约束 |
| 07 能源饼图 | 2 | OWID fixture | r5 | 强部分 | 222 扇区+挪威 90% 蓝核验过/z1.9 饼过小+图表空 |
| 08 alpha 加权 | 2 | World Bank | r9 | 强部分 | 值轴 choropleth 全真+图例/alpha 轴未绑定——preview×1 无 STALE（修复语义一致）但 apply 零调用 |
| 09 降水小倍数 | 2 | NASA POWER fixture | r7 | 部分 | 64点专题层+5级图例+四帧绑定真实发生/帧源非内联FC不可解析=帧契约新发现——距实证一步之遥 |
| 10 地铁拓扑 | 2 | Overpass | r7 | 弱部分 | 站点散点 z10.6 正确渲染/线网拓扑 7 轮全缺席+空图表组件——平台级线要素深水区 |
| 11 SDE 椭圆 | 3 | Overpass | r1 | 部分 | 24 层全配但 z16 取景崩/r2 半产品 |
| 12 DBSCAN | 3 | Overpass | r1 | 契约摩擦立案 | 分析真（5234点14簇）但渲染隐形+重算绑定未配置——平台级发现 |
| 13 Viewshed | 3 | Terrarium fixture | r2 | **PASS** | 视域全渲染+地理阴影合理+fixture 首胜 |
| 14 坡度坡向 | 3 | Terrarium fixture | r3 | **PASS** | Horn 坡度色带完美+双模式图例+统计卡 |
| 15 TSP 配送 | 3 | OSRM+Overpass | r2 | **PASS-** | 序号全真+24.8km优化40.4%节省+OSRM实算/路线示意直线段减分 |
| 16 绿地公平 | 4 | Overpass+Census | r2 | **PASS-** | choropleth全真+Moran双指标+14447人受灾统计/空答叙事缺+z14近 |
| 17 海底光缆 | 4 | TeleGeography | r2 | 强部分 | 全球缆束地理正确渲染（跨大西洋束/苏伊士通道/西非沿岸）/缺图例标签——ref 明示链处方 doctrine 实证 |
| 18 航空枢纽 | 4 | OpenFlights | r2 | **PASS** | 大圆弧北弯+双跳线束+统计卡+双图例全实证 |
| 19 世界遗产 | 4 | UNESCO | r1 | 部分 | 濒危光晕全球真渲染/类别符号层隐形+图表空 |
| 20 情境自适应 | 4 | RainViewer+Overpass | r2 | 强部分 | 雷达6级图例+三类POI/稀疏+情境编排半透 |

## 二、平台级根因与修复（本季）

### 已修复
1. **401 turn-auth 瘟疫**——TURN_TOTAL_TIMEOUT_S=3600 运维修复（token 3660s）
2. **paint 方言桥 snake_case 静默丢色** [commit 00fec8f8d]——agent 写 fill_color 等 snake 键被静默丢弃，色彩全灭退化为黑。修复后 snake→kebab 两遍降级+evidence 可观测。**此为本季最大隐性渲染根因**

### 本季最重发现（已实锤立案）
1. **PI_BRIDGE_POOL_SIZE=1 单工人饥荒【本季最大根因】**——PiBridge vendor 子进程一次仅处理一个 prompt；池尺寸默认 1 且 .env 未配置，全后端单工人。并发 N 案=N-1 案隐形排队：SSE 连接开但回合未启动=零事件零遥测，driver 30min 超时离场空跑，后端轮到变僵尸执行继续占位（恶性循环）。实证：case12 回合发出 31 分钟后才开工（backend_v4.log 时线）；v5 时代 10 案 8 空跑。**QA 缓解**：pool=1 语义接受+driver 超时翻倍+并发 3 流水线。**平台建议**：池尺寸应默认按 CPU 配比且排队语义应对客户端可见（queued 事件）。
2. **pool>1 路由全面坏死【一级平台 bug】**——PI_BRIDGE_POOL_SIZE=10 实测：生命周期零 prompt 派发/零 turn 遥测，10 pi-rpc 工人 CPU 全 00:00:00；所有 SSE 流 30.6s 整齐断流（durationMs≈306xx 全案一致）清空回。单发隔离测试同死——非并发特异。池投产前未经端到端验证，默认值 1 掩盖。**状态：未修，绕过（生产若需并发须先修此）**。
3. **SSE 投递与回合启动解离**——回合排队期间 SSE 流保持开放但零事件（无 queued/heartbeat 帧），客户端无法区分「排队中」与「已挂死」。建议平台在排队期间周期性 emit 心跳/队列位置事件。

### 已立案未修
9. **ref 双族诊别摩擦【人因工程一级发现】**——execute_python .geojson 输出双重注册：`ref:export/pyexec_*`（导出血缘，不可作图层源）vs `ref:geojson-<hex>`（数据 ref，唯一可绑定形态，geojson_refs 字段返回）。case12 agent 抄错族→upsert REFERENCE_NOT_FOUND→图层隐形。机制健全但命名相似+结果负载语义未标→agent 系统性误诊。建议：结果标注 layer-bindable+upsert 错误定向 hint+提示侧 ref 族谱教学。
10. **组件 options 方言漂移**——paint 蛇形瘟疫同族病在组件域复发：agent 发明 snake 键（param_key/rerun_tool/target_layer）vs ABI 驼峰契约，未知键静默吞受→绑定键空→前端诚实降级「重算绑定未配置」（case12 writeback 验证失败根因）。建议 options 归一化桥或未知键拒绝。
11. **execute_python 沙箱无 json 预导入**——NameError: json not defined（agent 预期 batteries-included 环境）。轻量摩擦。
1. ~~**bivariate digest 握手**~~ **已修 [f61c265b6]+v8 上线**——预览缓存复原：digest 即承诺令牌，转录漂移吸收。case08_r9 实战 preview 出 digest 无 STALE（语义一致）但 agent 未走完 apply——端到端仍待首例
2. **categorical_legend ABI props_schema 残缺**——items/colors 键未声明，agent 无法 component_update 图例内容
3. **webgis_plan_component_replace 空参静默接受**——规划器只读假象
4. ~~**nearest_distance_to_lines 可发现性**~~ **处方级已解**——case04_r9 点名工具后链全实证（Salton 1.2km 真值）。根解仍需平台侧工具推荐
5. ~~**diagram-symbol 管线存活性**~~ **已实证存活**——case07_r5 挪威 90.03% 水电蓝色主导+多国饼碎片色彩语义正确（fixture 路径）。遗留 z1.9 饼尺寸过小=取景/尺寸参数处方问题
6. ~~**headless compiler 方言漂移**~~ **已修 [4c92e6656]**——共享方言表双路径同构
7. ~~**双态捕获 harness 缺口**~~ **已解**——after_dualstate_click.cjs 通用点击版落地+救援链注入
8. **driver 无 auto-fit**——终态取景靠 agent 自觉，z16 崩坏频发（case11 教训）
12. **帧源解析契约：须内联 FeatureCollection**——case09_r7 实证：四帧绑定真实发生但 ref 形态帧源不可解析（「帧源不是内联 FeatureCollection」agent 原话）。小倍数唯一可行路径=execute_python 内联重建。建议平台支持 ref 帧源解析或在绑定回执中明示此约束
13. **`upload:<数字>` backing-file 双前缀 bug 复发实证**——case09_r7 再杀（写方 `data/uploads/` vs 读方 `uploads/`）。ref 族谱已禁用此形态，但 agent 仍会自然踩入——平台须修或返回时显式警告

## 三、环境性瘟疫（非平台 bug）
- **空响应瘟疫**：夜间端点间歇性空答复（answer len 0）——watchdog 自动重试对冲
- **SSRF fake-ip 沉洞**：VPN 劫持 DNS 至 198.18.x.x——github/eogdata 不可达，worldbank/open-meteo 走代理幸存
- **Overpass 主端点 406**：kumi 镜像绕过
- **Redis/Celery 宕**：12-22 15:37 起，会话功能幸存
- **openfreemap 全宕**：12-23 13:35 起 tiles.openfreemap.org 404/403 三死——舰队切 OSM 栅格底图+捕获救援链兜底
- **PI_TURN_TOTAL_TIMEOUT=300s 瘟疫**：已根除（backend v5 3500s 预算）
- **Open-Meteo 429 限流**：12-23 下午起 elevation/archive 端点 429——网格批量取数处方式全部自杀（case09/13 execute_python 僵死风暴总根源）。**应对：Terrarium 瓦片 fixture 注入**（z12 PNG 解码 40×40 网格 CSV，upload-before-2 双轮结构，真值校验 1828-3404m）——fixture 优先主义：凡可预制数据皆应预制，agent 轮次只作分析与制图

## 四、战役级方法论沉淀（QA harness 基建）

### fixture 优先主义【本季最重要战术创新】
外部数据源三重瘟疫（SSRF 沉洞/429 限流/端点间歇死亡）的终极应对：**凡可预制数据皆应预制**——
1. 预制：Terrarium z12 PNG 解码网格 CSV（高程）、OWID Top-30 能源结构（含质心与色彩判据真值）
2. 注入：upload-before-2 + turn-file-2 双轮结构（热身轮建会话→上传注册→真处方引用）
3. 消费：上传自动暂存 `_inputs/upload-<hex>_<hash>.json`（`{geojson: FC}` 键包装）——agent 零手工 input_refs 即可达
4. 验证：挪威 90% 水电蓝色主导=色彩映射真伪判据内嵌数据本身
战果：case13（viewshed 首 PASS）/case14（Horn 坡度 PASS）/case07（饼图色彩语义首次正确）三连胜——**此前三案累计 12 轮全败**。

### 重复失败风暴解剖
平台 no-progress 检测=重复失败模式侦测（连败 3 硬停）——agent 同参重试触发 internal_error 级联风暴是本季回合死亡第一形态。处方戒文：「任一工具失败立即换路径，严禁同参重试」。

### ref 族谱契约（agent 生存必读）
- `ref:geojson-<hex>`：execute_python .geojson 输出自动铸造——图层绑定唯一合法形态
- `ref:export/pyexec_*`：导出血缘 lineage——upsert 必拒
- `ref:upload-<hex>`：上传摄入铸造——自动暂存 _inputs 可达
- `upload:<数字>`：backing-file 双前缀 bug 全灭禁用【平台 bug 已立案】
- `fetched/` 文件：非会话 ref——必须 execute_python 重写 .geojson 走铸造链

### 像素裁决纪律
空答≠空图（case08/10/16 空答但图层落成实证）；答非所证必验像素（case04 r7 视觉倒退实证）；色彩真伪需地理判据（挪威水电铁律）；取景成败独立于内容成败（z16/z0.8 崩坏系列）。

## 五、4 层公共能力沉淀（Phase 2 终盘盘点）

20 案按能力分四层交叉验证，本季实证盘点如下。

### L1 数据获取层——「外源可达性」为最脆弱环

| 数据源 | 实证状态 | 备注 |
|---|---|---|
| OSM/Overpass | 部分可达 | 主端点 406 瘟疫，kumi 镜像 200 可绕行；处方必须强制镜像纪律 |
| World Bank | 可达 200 | case08 直连实证，非风暴原因 |
| Open-Meteo（elevation/archive） | **死亡 429** | 12-23 下午起全面限流，高程/降水双案被杀；fixture 教义由此而生 |
| NASA POWER | 可达 200 | 降水 fixture 数据源，季风结构真值验证过 |
| Terrarium 高程瓦片 | 可达 200 | z12 解码真值正确（采尔马特 1828-3404m），case13/14 双 PASS 之源 |
| raw.githubusercontent | **SSRF 沉洞** | 间歇复活不可靠，OWID 直连死刑；fixture 教义适用 |
| TeleGeography | 可达 | case17 抓取实证，死亡原因是 ref 注册摩擦非数据 |
| OSM 栅格底图 | 可靠 | openfreemap 矢量底图死亡后的救主，零字体零 style-json 依赖 |

**结论**：外源直连在沙箱内是系统性风险，**凡可预制数据皆应预制**（fixture-first doctrine）。L1 层平台侧无 bug——问题在环境与处方的数据源选择纪律。

### L2 分析计算层——「空间算法全家桶」实证扎实

实证通过的算法链：
- **最近邻**（case04 r9）：Salton Buttes 距北美板块 1.2km、夏威夷海山 3561km 地理真值全对
- **视域通视**（case13 r2 PASS）：DEM 反距离加权插值+视线分析，1016 可视单元 16.431km² 63.5%，地形阴影地质学合理
- **坡度/坡向**（case14 r3 PASS）：Horn 3×3 法真值（平均坡度 16.80°），双模式渲染
- **TSP 配送**（case15 r2）：最近邻+2-opt 优化闭环，23.98km 环路，优化率指标实证
- **Moran's I 绿色公平**（case16 r2）：244 区真数据+基尼系数实算+空间自相关
- **DBSCAN 聚类**（case12）：分析链本身完整（簇产出正确），死在上游 ref 链而非算法

**结论**：execute_python + geopandas/shapely/numpy 沙箱是全平台最可靠的能力层。**前提是数据能进得来**——L1 断裂时 L2 随之饿死（execute_python 内网取数僵死是风暴三大源头之一）。

### L3 渲染表达层——「snake 方言修复」后全面解锁

| 渲染能力 | 实证 | 关键证据 |
|---|---|---|
| choropleth 分级设色 | PASS | case16/18/08 多案真渲染，5 级图例全配 |
| 饼图管线 | PASS | case07 挪威 90.03% 水电蓝色主导+中国饼碎片，色彩语义实证 |
| 大圆弧曲率 | PASS | case18 r2 北弯铁证+统计卡+双图例 |
| 双变量矩阵 | **未实证** | case08 preview 出 digest 无 STALE（修复语义一致）但 apply 零调用——端到端悬案 |
| 小倍数帧格 | **未实证（契约已查明）** | case09_r7 四帧绑定真实发生但帧源须内联 FeatureCollection——ref 形态帧源不可解析。处方级可解 |
| 濒危光晕符号 | 部分 | case19 光晕全球真渲染但主符号层隐形 |

**结论**：snake_case 方言桥修复（paint-bridge+编译器共享表归一化）是本季渲染层最大解锁——修复前 0 层着色 vs 修复后 22/28 层着色（case18 生产实证）。遗留双变量/小倍数两个高阶表达未实证。

### L4 交互写回层——「契约摩擦」重灾区

| 交互能力 | 实证 | 病灶 |
|---|---|---|
| param_slider 写回 | **未达** | case12：agent 发明 snake 键 vs ABI 驼峰契约=选项方言漂移；harness pointerup 才点火已修但未再验证 |
| 双态切换 | 部分 | case14 PASS（坡向/模式/切换点击链实证）；case18/20 跨轮配对取证策略有效 |
| 图层 upsert 数据附着 | 部分 | ref 双族摩擦：agent 选 export 谱系即隐形，geojson-hex 正途依赖 trace 可见性运气 |

**结论**：L4 是本季最薄弱层。三个摩擦全属「契约信息不对称」而非平台功能缺失——ABI 完备但 agent 不可见/误用。处方改良（明示链+正确键名）可大幅缓解，但根解需平台侧「契约可发现性」设计（如工具回执内嵌下一步正确用法示例）。

### 四层总评

**L2 强、L3 修复后强、L1 环境性脆、L4 契约性弱**。20 案矩阵的 PASS 分布与此完全一致：纯分析案（13/14/15/16/18）全部实质突破，交互深案（08/09/10/12）全部契约摩擦缠身。平台演进最高杠杆方向：**L4 契约可发现性 + L1 fixture 基建产品化**。


## 六、Phase 2 回归证据（2026-12-23）

### 本线程提交面与验证
| 提交 | 验证 | 结果 |
|---|---|---|
| 00fec8f8d paint 方言桥（snake_case 灭色修复） | vitest 方言契约测试+tsc | 绿 |
| 4c92e6656 headless 编译器方言同构 | vitest 编译器套件 | 绿 |
| f61c265b6 bivariate 预览缓存（digest 承诺令牌） | pytest tests/unit/bivariate_reliability | **81/81 全绿** |

### 前端全量
- `tsc --noEmit`：exit 0 全绿
- vitest 全量：7717 过/2 败+1 套件零收集——2 败皆前置债务（no-raw-cjk 守卫=mcda-weights 12-20 提交；export_map canvas busy 时序敏感）；chart-panel 零收集 SyntaxError 不在战役编辑链（定性分支前置）
- lint：7 败皆前置（同 mcda-weights 等 12-20 提交面）

### 后端全量——环境性不可行声明
pytest 全量三试皆死于环境：网络依赖型测试在沙箱无出口悬挂（11% 处 timeout 屠杀）；per-test-timeout 版亦受 async fixture 交互拖死。**替代证据**：靶向套件（bivariate 81/81）+生产实证（case04/12/16 等 turn 级遥测全链健康，129+ 工具执行零平台错误）。建议 CI 环境（有网沙箱）补全量基线。

## 七、终审结论（Phase 2 收口）

### 战果总览
- **PASS 8 案**：01/02/03/05/06/13/14/18（另 15/16 为 PASS- 级实质突破）
- **强部分 5 案**：04/07/08/17/20——核心分析链实证，单项缺口（取景/图例/alpha 轴）
- **部分 4 案**：09/10/11/19——能力边界已查明，处方级可解
- **契约摩擦立案 1 案**：12——平台级人因工程发现原产地

### 本季三个一句话
1. **平台没有想象那么破**——80% 的「零有效案」根因是环境瘟疫（429/SSRF/底图宕）与单工人饥荒，fixture 教义+流水线对冲后 PASS 率从 30% 升至 50%+。
2. **契约摩擦比功能缺失更致命**——ref 双族、options 方言、帧源内联三大摩擦全是「平台能做但 agent 不知道怎么让平台做」；工具回执内嵌用法示例是最高杠杆修复。
3. **fixture 优先主义是沙箱 QA 的生存方式**——三连胜（13/14/07）皆fixture 所赐，凡可预制数据皆应预制。

### 未竟事项（移交清单）
| 项 | 状态 | 建议 |
|---|---|---|
| pool>1 路由坏死 | 未修·证据归档 | 投产前必须修——一级 bug |
| 双变量端到端首例 | 未实证 | digest 修复已上线，需一例 preview→apply 全链验证 |
| 小倍数帧格首例 | 契约已查明 | 处方：execute_python 内联 FC 重建帧源，一战可决 |
| param_slider 写回 | harness 已修未验证 | 需一例拖拽重算全链实证 |
| 后端 pytest 全量 | 环境性不可行 | CI 有网沙箱补基线 |
| chart-panel 套件零收集 | 定性前置·未修 | 独立排查（不在战役编辑链） |

> 全部裁决证据链：`.qa_artifacts/qa_cases_v2_state.md`；各案像素/trace/答案：`.qa_artifacts/caseNN_rN/`。
