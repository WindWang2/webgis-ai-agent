"""分层工具目录 (Tool Catalog) — 用户消息驱动的动态工具子集选择。

设计动机：当 ToolRegistry 累积到 80+ 工具时，每轮把完整 schema 推给 LLM 会
(a) 浪费 token、(b) 降低工具选择准确率（同义/相邻工具互相干扰）。
本目录把工具按"频率/相关性"分三层：

    Tier 1 — always-on：基础空间分析、图层管理、地理编码兜底等
             高频工具，每轮都进 catalog。
    Tier 2 — domain-scoped：按主题（raster/osm/chinese/network/...）分组，
             仅当用户当前消息或最近 N 轮命中相应关键词时才纳入。
    Tier 3 — rare/heavy：罕见或破坏性工具（如 what_if_simulate、skill_creator），
             仅 LLM 显式调用 list_available_tools(domain=...) 后才看到。

未在 ToolRegistry 中标注 tier/domains 的工具默认 tier=1，保证向后兼容。
"""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy

import json
import logging
import os
import re
import time
from typing import Any, Optional, Protocol

from app.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


class ToolSurfaceLike(Protocol):
    """Runtime V4 tool_surface.ToolSurface 的结构契约（避免循环 import）。"""

    preferred_tools: frozenset
    allowed_domains: frozenset
    hidden_tools: frozenset


# ─── 主题关键词库（双语，大小写不敏感） ────────────────────────────────────
# 关键：宁严勿宽。误激活只是多发了几个工具 schema (轻量 token 损失)，
# 漏激活会导致 LLM 在该领域无可用工具直接放弃。
DOMAIN_KEYWORDS: dict[str, list[str]] = {
    # ADR-0339 WP4（L4）：POI 查询域 —— query_local_poi tier1→2 后的激活
    # 通道（紧词表：邻域词，不用「医院/学校」这类常见分析主语，避免把
    # 统计/分析轮误拉进 POI 面）。
    "poi": [
        "POI", "兴趣点", "附近", "周边", "餐厅", "酒店", "景点", "地标",
        "poi search", "nearby", "points of interest",
    ],
    # ADR-0339 WP4（L4）：基础空间操作域 —— spatial_aggregate/join/stats、
    # buffer/overlay demote 后的激活通道（与分析域强词表分离：不共用
    # 「工作流/analysis」等词，避免把 23KB analysis tier2 面拉进普通轮）。
    "spatial_ops": [
        "叠加分析", "缓冲区", "裁剪", "相交", "融合", "空间连接",
        "聚合统计", "汇总统计", "分组统计",
        "overlay", "buffer", "clip", "intersect", "union", "dissolve",
        "spatial join", "spatial aggregate", "group by",
    ],
    # GOAL-20261127-03：概率抽样调查与精度核查（survey_sampling 域）
    "survey_sampling": [
        "概率抽样", "抽样调查", "抽样框", "精度核查", "精度评估",
        "误差矩阵", "面积估计", "总体精度", "user's accuracy",
        "producer's accuracy", "核查点", "参考标签", "盲标",
        "survey_sampling", "stratified sampling", "error matrix",
        "area estimate", "accuracy assessment",
    ],
    # 中国本地 GIS 数据源（高德/百度/天地图，15 工具：含 11 chinese_maps + 本地行政/POI）
    "chinese": [
        "高德", "百度", "天地图", "腾讯地图", "amap", "baidu", "tianditu",
        "省", "市", "区县", "县城", "街道", "行政区", "全国",
        "中文地址", "POI 中文", "中国",
        # 典型中文城市/地名：不含“市”也能激活 chinese 域（如“成都的小学”）
        "北京", "上海", "广州", "深圳", "成都", "重庆", "杭州", "南京", "武汉", "西安",
        "苏州", "天津", "长沙", "郑州", "青岛", "宁波", "无锡", "合肥", "昆明", "济南",
        "福州", "厦门", "大连", "沈阳", "哈尔滨", "长春", "太原", "石家庄", "南昌", "南宁",
        "贵阳", "兰州", "海口", "呼和浩特", "银川", "西宁", "乌鲁木齐", "拉萨",
        "河北", "山西", "辽宁", "吉林", "黑龙江", "江苏", "浙江", "安徽", "福建", "江西",
        "山东", "河南", "湖北", "湖南", "广东", "海南", "四川", "贵州", "云南", "陕西",
        "甘肃", "青海", "台湾", "内蒙古", "广西", "西藏", "宁夏", "新疆", "香港", "澳门",
    ],
    # OSM/Overpass 数据查询
    "osm": [
        "OSM", "OpenStreetMap", "Overpass", "开源地图", "全球",
        "POI", "小学", "中学", "大学", "学校", "医院", "餐厅", "设施",
    ],
    # 遥感 / 栅格 / 地形
    "raster": [
        "遥感", "卫星", "影像", "栅格", "TIFF", "tif",
        "高程", "海拔", "DEM", "坡度", "坡向", "山体阴影", "地形",
        "NDVI", "NDWI", "EVI", "NBR", "植被指数", "植被", "植被覆盖",
        "Sentinel", "Landsat", "湿地", "燃烧比", "火灾", "干旱",
        "云覆盖", "波段",
        # 实时气象雷达 / 站点天气复用栅格与遥感数据面，不新增全局 domain 键。
        "天气", "气象", "降雨", "雷达", "风向", "风速", "气温", "风场",
        "weather", "rain", "rainfall", "wind", "temperature", "meteo",
        "模型", "推理", "GeoAI", "modelops", "分割", "目标检测",
    ],
    # G48 控制点影像配准
    "georeferencing": [
        "配准", "控制点", "GCP", "几何校正", "地理配准", "仿射",
        "georeference", "georeferencing", "ground control point",
        "affine", "RMSE", "GeoTIFF", "扫描图", "航拍图",
    ],
    # 路网 / 路径 / 可达性 / 选址优化 / 巡航
    "network": [
        "路径", "路线", "导航", "可达", "通勤", "时圈", "等时圈", "等时线",
        "服务区", "驾驶", "步行", "骑行", "公交", "地铁", "沿路网",
        "OD", "起终点", "距离矩阵", "路况", "拥堵", "最近设施", "选址优化",
        "巡航", "VRP", "route", "isochrone", "accessibility", "shortest_path",
    ],
    # 时间维度 / 时空分析 / 动态演变
    "temporal": [
        "时间", "时空", "时刻", "时间轴", "演变", "趋势", "变化", "对比",
        "动态", "播放", "时间序列", "重采样", "时空热点", "temporal", "time",
        "spatiotemporal", "timeline",
    ],
    # 空间统计 / 聚类 / 密度
    "statistics": [
        "热点", "热力", "聚类", "聚集", "分布", "密度", "插值",
        "莫兰", "Moran", "LISA", "热点分析", "Getis",
        "Voronoi", "泰森", "凸包", "标准差椭圆", "中心要素",
        "kde", "核密度", "IDW", "反距离",
        # #715: the administrative-count family (『各区…数量』) is the
        # canonical webgis_map_intent/webgis_map_product use case — without
        # these keywords the product layer was invisible exactly there.
        "统计", "数量", "多少", "排名", "各区", "个数", "计数",
        # 物种观测聚合复用统计域，不新增全局 domain 键。
        "生物多样性", "生态观测", "物种", "鸟类", "野外观测", "观测记录",
        "GBIF", "biodiversity", "species", "occurrence", "Aves",
    ],
    # MapSpec 意图域（#713）：图层增删改/版面调整的 desired-state 工具。
    # 之前挂在 report 域，『把这个图层删掉』这类纯编辑追问一个关键词都
    # 命不中，模型只能用 runtime-only 的 remove_layer，desired MapSpec 与
    # runtime 永久分叉。
    "mapspec": [
        "图层", "删掉", "删除", "移除", "去掉", "清掉", "隐藏", "显示",
        "版面", "布局", "制图组件", "图例位置",
    ],
    # 制图与多尺度表达
    "cartography": ["制图", "图集", "瓦片服务", "多尺度", "缩放", "比例尺",
                    "atlas", "cartography", "tile service", "scale representation"],
    # 多步分析工作流与空间语义检查
    # 2026-12-06 结构门收敛（GOAL-20261206-P1 WP6）：去掉裸词「分析」。
    # 裸词在 9faa0a7a3（PR #1955，2026-11-04）随回归修复顺手加入，当时
    # analysis 域只有 4 件 tier1 工具；此后 30+ 件规划/实验类工具声明
    # domains 含 analysis，「帮我分析一下…」这类近乎必现的弱信号首轮会把
    # 整个 analysis tier2 面（23KB+）拉进默认投影，把 no_domain_first_turn
    # 结构基线打红（57625/76 > 37057/49+3）。强词（工作流/坐标系/空间语义/
    # analysis/workflow/CRS/spatial semantics）保留：显式意图仍激活本域，
    # tier1 恒可见的 list_available_tools 自救通道不变，规划器
    # declared_domains / sticky 语义不变。副作用如实披露：唯一以「分析」
    # 二字激活本域的首轮查询不再自动看到 webgis_analysis_workflow_* 等
    # tier2 工具（基线记录点 54d2995e4 时代它们是 tier1 必发；现状为
    # tier=2+domains 声明，恢复 tier1 需改 app/tools/** —— 并行波次占用）。
    "analysis": ["工作流", "坐标系", "空间语义", "analysis",
                 "workflow", "CRS", "spatial semantics"],
    # 报告 / 导出
    "report": [
        "报告", "导出", "PDF", "下载", "图件", "制图",
    ],
    # 数据接入 / 编目 / 上传（#678：dataset 域工具从 tier-1 降级后必须有激活词，
    # 否则永远不可见。裸"数据"过宽不加——几乎所有 GIS 查询都含它）
    "dataset": [
        "数据集", "数据源", "上传", "编目", "物化", "属性表", "要素详情", "分页",
        "dataset", "data source", "materialize",
        # GOAL-20261129-02：可复用空间查询视图
        "查询视图", "保存为视图", "空间筛选", "query view", "query views",
    ],
    # What-if 情景模拟与空间决策
    "what_if": [
        "假设", "情景", "模拟", "推演", "what if", "what-if",
        "如果", "假如", "决策", "方案", "选址", "对比", "评估",
        "Pareto", "帕累托", "空间决策",
    ],
    # 技能元工具
    "meta": [
        "创建技能", "新建工具", "自定义脚本", "create skill", "new tool",
        # audit #831: spawn_subagent 的文档激活词（subagent.py docstring 承诺
        # 「批量/子任务/委派」触发载入）此前不在词表 —— 按文档触发永远无法激活。
        "批量", "子任务", "委派", "子代理", "spawn subagent",
        "方法", "方法论", "方法推荐", "组件目录", "methodology",
    ],
    # ── audit4 不可达域标注收录（2026-12-06 WP1）：tier-2 工具的 domains
    # 必须 ⊆ 本词表键集（test_tier2_domains_keyword_reachable 不变量）。
    # 以下键为既有工具域标注补齐可达性（不改变任何工具的 domains 标注），
    # 关键词沿用「宁严勿宽」纪律。
    "workflow": [
        "批处理", "批量执行", "批量生产", "批量出图", "批量任务",
        "任务批", "重试子任务", "workflow", "batch plan", "batch submit",
    ],
    "brief": [
        "简报", "简报草稿", "简报导出", "简报发布", "证据卡",
        "brief", "briefing", "brief draft", "brief export",
    ],
    "storymap": [
        "故事地图", "叙事导览", "导览站点", "章节配图", "漫游路线",
        "storymap", "story map", "tour station", "guided tour",
    ],
    "map": [
        # trajectory_apply 等「结果落图」面；刻意不含裸词「地图」（避免
        # 几乎所有查询都激活本域）——落图/贴图语义已足够定向。
        "落图", "贴图", "应用到地图", "轨迹落图", "trajectory apply",
    ],
    "context": [
        "上下文", "延续", "续聊", "继续任务", "context", "continuation",
    ],
    "workbench": [
        "工作台", "工具台", "workbench", "workbench inspect",
    ],
    "project": [
        "工程数据", "项目数据", "数据刷新", "工程刷新",
        "project", "project refresh", "discard refresh",
    ],
    "runtime": [
        "运行时", "模型目录", "会话预算", "预算状态", "模型状态",
        "runtime", "budget status", "model catalog",
    ],
    # 会话隔离 Python 编程、脚本运行与统计/表格数据处理
    "python": [
        "python", "py脚本", "python脚本", "代码执行", "运行代码", "运行脚本", "执行脚本",
        "写一段python", "编写脚本", "编程", "pandas", "numpy", "scipy", "geopandas",
        "matplotlib", "scikit-learn", "sklearn", "数据分析", "数据处理", "数据清洗",
        "数据透视", "统计建模", "回归分析", "相关性分析", "特征工程", "脚本计算",
        "dataframe", "csv分析", "json处理",
    ],
}

# 命中后保持载入的轮次（衰减式 sticky，避免每轮重复探测）
_DEFAULT_STICKY_TTL = 3

# audit4 #981: 粘性域总量上限 —— sticky 命中即重置 TTL 且只增不减，多主题
# 探索会话 3-4 个用户轮即可累积激活全部 11 个域（≈147 schema，逼近全目录）。
# 超限时按最近命中时间保留最新 N 个域。
_MAX_ACTIVE_STICKY_DOMAINS = 4

# audit4 #981: tier-2 schema 增量硬预算（字节）。tier-1 是必发基线不参与截断；
# 超预算时 tier-2 按「本轮关键词域 → 计划声明域 → 粘性域」的优先级依次纳入，
# 截断后 LLM 仍可通过 list_available_tools 自救。典型中文多域请求此前可达
# 57KB/81 工具；该闸把它钉在有界水平。
# 2026-12-06 结构门收敛（GOAL-20261206-P1 WP6）：默认 24→22KB。11-29 落地
# 的时空路网族（GOAL-20261129-03，+5.6KB）让 network 轮 tier2 从 20.1KB 增至
# 24.0KB 顶格，canonical 结构基线（network_turn 57223）被 +1.5KB 打红。收
# 2KB 让饱和轮按既有优先级（显式标识符 → 域 → webgis_ 前门 → 名字）挤掉
# 排名最低的尾部 2-3 件 tier2，自救通道与未饱和轮行为不变；显式 env 覆盖
# （TOOL_SCHEMA_TIER2_BUDGET_KB）语义不变。
# ADR-0339 WP4（L3）：默认 22KB → 18KB —— L1 剥注解键后 tier2 单件更小，
# 同预算会多收 1-3 件（count 回涨）；下调默认预算让瘦身真实落到饱和轮
# count 上，而不是被预算回填吃掉。
_TIER2_SCHEMA_BUDGET_BYTES = int(
    os.getenv("TOOL_SCHEMA_TIER2_BUDGET_KB") or 18
) * 1024

# ── ADR-0347 WP2：装入保留带（把临界余量变成可维护预算） ──────────────────
# 两道 schema 预算自 #2446 起贴边运行（tier-2 余量 11 字符、动态面 24 字符
# 的历史口径）：按序贪心装入会把预算填到「最小未装入候选 schema」以内 ——
# 单纯压缩工具说明释放的空间立刻被贪心回填吃掉（变短也会放进新的，#2446
# 已知行为），临界状态不可通过压缩本身解除。
# 保留带 = 预算内显式预留的装入禁区：贪心在 ``预算 − reserve`` 收口，
# 装入结果按构造满足 ``预算 − 实际占用 ≥ reserve`` —— 任何单件说明变长
# ≤ reserve 不会挤掉任何已装入工具（「变长挤掉后面的工具」的保护语义），
# 后续说明漂移在保留带内被吸收，不再需要逐波重锚基线。
# 代价如实披露：密集候选面的装入天花板下移 reserve，尾部 1-2 件 tier-2
# 不再进首轮投影（list_available_tools 自救通道与 tool_search 发现通道
# 不变）；ADR-0339 WP4 的「预算下调落到 face」为同方向先例。
# 回滚：``TOOL_SCHEMA_TIER2_HEADROOM_RESERVE_KB=0`` → 精确既有行为。
_TIER2_HEADROOM_RESERVE_ENV = "TOOL_SCHEMA_TIER2_HEADROOM_RESERVE_KB"


def _tier2_headroom_reserve_chars() -> int:
    try:
        return max(0, int(os.getenv(_TIER2_HEADROOM_RESERVE_ENV, "1"))) * 1024
    except ValueError:
        return 1024

# ── ADR-0342 WP5：tier2 饱和轮按域相关性自适应（12-10 P5 残余清偿）─────────
# 12-10 P5 记录「饱和轮默认少 2-3 件 tier2（设计意图，线上路由质量如回退
# 先查此项）」。本波把**固定预算**改为按相关域数量伸缩的自适应预算：
# ``base + (n_relevant-1) × step``（封顶 +6KB）。相关域（本轮 fresh ∪
# declared）越多，饱和轮给相关域工具的装入空间越大（低相关粘性域经既有
# 确定性 rank 自然让位）；单相关域轮（canonical network_turn 等）预算与
# 12-10 逐字节一致（零漂移）。回滚开关：``TOOL_SCHEMA_TIER2_ADAPTIVE=0``
# → 固定预算（等价 12-10 行为）；显式 ``TOOL_SCHEMA_TIER2_BUDGET_KB``
# 覆盖语义不变（显式值即固定预算，不叠加自适应分量）。
_TIER2_ADAPTIVE_ENV = "TOOL_SCHEMA_TIER2_ADAPTIVE"
_TIER2_BUDGET_ENV_KB = "TOOL_SCHEMA_TIER2_BUDGET_KB"
#: 每多一个相关域扩出的字节步长（≈1-2 件 tier2 尾部工具）。
_TIER2_ADAPTIVE_STEP_BYTES = 2 * 1024
#: 自适应分量封顶（预算上界 = base + 6KB = 24KB）。
_TIER2_ADAPTIVE_MAX_BONUS_BYTES = 6 * 1024
#: base 是否来自显式 env（显式覆盖 = 固定预算，语义与 12-10 一致）。
_TIER2_BUDGET_ENV_EXPLICIT = bool(os.getenv(_TIER2_BUDGET_ENV_KB))


def _tier2_schema_budget_bytes(relevant_domain_count: int) -> int:
    """tier2 装入预算（纯函数，确定性；ADR-0342 WP5）。

    - 显式 ``TOOL_SCHEMA_TIER2_BUDGET_KB`` 或 ``TOOL_SCHEMA_TIER2_ADAPTIVE=0``
      → 固定 ``_TIER2_SCHEMA_BUDGET_BYTES``（既有语义，零行为变化）；
    - 否则 ``base + min(max(n_relevant-1, 0) × step, cap)``：单相关域轮
      恒等于 base（canonical 零漂移），多相关域饱和轮按需扩容。
    """
    base = _TIER2_SCHEMA_BUDGET_BYTES
    if _TIER2_BUDGET_ENV_EXPLICIT or os.getenv(_TIER2_ADAPTIVE_ENV, "1") == "0":
        return base
    bonus = min(
        max(int(relevant_domain_count) - 1, 0) * _TIER2_ADAPTIVE_STEP_BYTES,
        _TIER2_ADAPTIVE_MAX_BONUS_BYTES,
    )
    return base + bonus

# 本地 OSM GPKG 可用时，不要再把高德/百度 POI 工具塞给模型。
_SUPPRESS_WHEN_LOCAL_OSM = frozenset({
    "search_poi",
    "search_poi_polygon",
    "search_poi_around",
    "search_and_extract_poi",
})

# ADR-0339 WP4（L1）：投影层剥离的 pydantic 注解键。``title``/``default``
# 在 JSON Schema 里都是 annotation（非 assertion）——剥离不改变任何校验
# 语义：pydantic 服务端校验读 args_model，不读 wire 展示形态（ADR-0237
# minimal 档在 V2/V3 投影先例；本处把同一纪律应用到默认 tier 投影出口）。
_STRIP_ANNOTATION_KEYS = frozenset({"title", "default"})


def _strip_annotation_keys(node: Any) -> Any:
    """递归剥离 schema 注解键（title/default），返回同构新结构。"""
    if isinstance(node, dict):
        return {
            k: _strip_annotation_keys(v)
            for k, v in node.items()
            if k not in _STRIP_ANNOTATION_KEYS
        }
    if isinstance(node, list):
        return [_strip_annotation_keys(v) for v in node]
    return node


class ToolCatalog:
    """分层 + 关键词 + 会话粘性的工具目录。

    无状态查询用法：
        catalog = ToolCatalog(registry)
        schemas = catalog.select_schemas("成都的医院 NDVI 分布", session_id="abc")

    会话粘性：命中的 domain 在 sticky_ttl 个**用户轮**内保持载入（#684：按用户轮衰减，
    同一用户轮内的多次 LLM 轮不衰减），避免用户多轮追问时上一轮意图丢失
    （例：第 1 轮"获取 NDVI"，第 2 轮"再算下均值"虽不再含 NDVI 关键词，但 raster
    域仍然 active）。内部通过 ``turn_id`` 区分用户轮边界，未传 ``turn_id`` 时
    回退为按调用衰减以保持向后兼容。
    """

    def __init__(self, registry: ToolRegistry, sticky_ttl: int = _DEFAULT_STICKY_TTL) -> None:
        self.registry = registry
        self.sticky_ttl = max(0, sticky_ttl)
        # session_id -> {domain -> 剩余轮次}
        self._sticky: OrderedDict[str, dict[str, int]] = OrderedDict()
        # #684：按用户轮衰减 — 记录 session 上次看到的 turn_id，用于判断是否跨用户轮
        self._sticky_turn: dict[str, Optional[str]] = {}
        self._MAX_STICKY_SESSIONS = 500
        self._last_selection_disclosure: dict[str, Any] = {}

    # ─── 公共接口 ──────────────────────────────────────────────

    def select_schemas(
        self,
        user_message: str,
        session_id: Optional[str] = None,
        declared_domains: Optional[set[str]] = None,
        turn_id: Optional[str] = None,
        surface: Optional["ToolSurfaceLike"] = None,
        activation_disclosure: Optional[dict] = None,
    ) -> list[dict]:
        """根据用户消息 + 会话粘性 + 计划声明的 domain，返回本轮 schema 子集。

        declared_domains 来自规划阶段产出的 Plan.domains；与关键词检测、
        sticky 取并集——关键词检测保留作安全网，不被替换。

        turn_id：#684 按用户轮衰减的边界信号。同一用户轮内的多次 LLM 轮应传
        相同 turn_id，此时不重复衰减；跨用户轮传不同 turn_id 时衰减 1。未传
        时回退为按调用衰减（向后兼容）。

        surface（Runtime V4 §28）：compile_tool_surface 的派生偏好 —— 阶段
        激活域并入（并集语义）+ preferred 前门工具预算豁免。None → 行为与
        既有完全一致（additive 集成）。
        """
        # #1062: detect_domains 每 select 只跑一次（此前 _activate_domains 与
        # _enforce_schema_budget 各跑一遍）。
        fresh_domains = self.detect_domains(user_message or "")
        active_domains = self._activate_domains(
            user_message, session_id, turn_id=turn_id, _fresh=fresh_domains
        )
        if declared_domains:
            active_domains = active_domains | set(declared_domains)
        if surface is not None and getattr(surface, "allowed_domains", None):
            # 阶段域是**并入**不是替换 —— 关键词安全网语义保持。
            active_domains = active_domains | set(surface.allowed_domains)
        names: set[str] = set()
        for name, meta in self.registry.all_metadata().items():
            tier = int(meta.get("tier", 1))
            if tier == 1:
                names.add(name)
                continue
            if tier == 2:
                tool_domains = set(meta.get("domains", []))
                if tool_domains & active_domains:
                    names.add(name)
                # Runtime V4：阶段 preferred 前门无条件纳入 tier-2 面（预算
                # 豁免由 _enforce_schema_budget 执行）。
                elif surface is not None and name in getattr(surface, "preferred_tools", frozenset()):
                    names.add(name)
                continue
            # tier 3 永远不自动纳入；由 list_available_tools 显式查询
        if _local_osm_available():
            names.difference_update(_SUPPRESS_WHEN_LOCAL_OSM)
        # surface preferred 若被本地抑制集命中则服从抑制（数据源事实优先）。
        schemas = self.registry.get_schemas_subset(names)
        budget_disclosure: dict[str, Any] = {}
        schemas = self._enforce_schema_budget(
            schemas, user_message, declared_domains, active_domains,
            fresh_domains=fresh_domains,
            surface=surface,
            activation_disclosure=budget_disclosure,
        )
        self._last_selection_disclosure = deepcopy(budget_disclosure)
        if activation_disclosure is not None:
            activation_disclosure.update(deepcopy(budget_disclosure))
        logger.debug(
            "[ToolCatalog] session=%s domains=%s selected=%d/%d",
            session_id, sorted(active_domains), len(schemas), len(self.registry.get_schemas()),
        )
        return _strip_annotation_keys(schemas)

    def _enforce_schema_budget(
        self,
        schemas: list[dict],
        user_message: Optional[str],
        declared_domains: Optional[set[str]],
        active_domains: set[str],
        fresh_domains: Optional[set[str]] = None,
        surface: Optional["ToolSurfaceLike"] = None,
        activation_disclosure: Optional[dict] = None,
    ) -> list[dict]:
        """audit4 #981: tier-2 增量字节硬预算。

        超预算时按域优先级（本轮关键词命中域 → 计划声明域 → 其余粘性域，
        明确技术标识符优先，再按域/前门/工具名保持确定性）装入 tier-2；
        放不下的 schema 跳过而非终止后续候选；tier-1 必发不截。LLM 的
        自救通道（list_available_tools，tier-1 恒可见）不受影响。

        Runtime V4：surface.preferred_tools（阶段前门）与 tier-1 同列必发
        —— assembly 阶段的 webgis_map_product 不再被同域字母序挤出预算。

        ADR-0342 WP5：tier-2 预算按域相关性自适应（``_tier2_schema_budget_
        bytes``）—— 相关域（本轮 fresh ∪ declared）越多，饱和轮装入空间
        越大；sticky-only 域经既有确定性 rank 自然让位。显式 env 覆盖或
        ``TOOL_SCHEMA_TIER2_ADAPTIVE=0`` → 固定预算（既有语义）。

        ADR-0347 WP2：装入保留带（``_tier2_headroom_reserve_chars``）——
        贪心在 ``预算 − reserve`` 收口，装入结果按构造满足
        ``预算 − 占用 ≥ reserve``：任何单件说明变长 ≤ reserve 不挤掉已
        装入工具。``...RESERVE_KB=0`` → 精确既有行为。
        """
        if not schemas:
            if activation_disclosure is not None:
                activation_disclosure["on_demand_activation"] = {
                    "activated": [], "not_activated": [],
                    "budget_chars": 0, "pack_ceiling_chars": 0, "reserve_chars": 0,
                }
            return schemas
        fresh = fresh_domains if fresh_domains is not None else self.detect_domains(user_message or "")
        relevant_priority = sorted(fresh | set(declared_domains or ()))
        budget = _tier2_schema_budget_bytes(len(relevant_priority))
        reserve_chars = _tier2_headroom_reserve_chars()
        # ADR-0347 WP2：装入保留带 —— 贪心在 budget − reserve 收口（装入
        # 结果按构造满足 预算 − 占用 ≥ reserve）；reserve=0 → 精确既有行为。
        pack_ceiling = max(
            budget - reserve_chars, 0)
        activation_info: dict[str, Any] = {
            "activated": [],
            "not_activated": [],
            "budget_chars": budget,
            "pack_ceiling_chars": pack_ceiling,
            "reserve_chars": reserve_chars,
        }
        priority_domains: list[str] = list(relevant_priority)
        priority_domains += [d for d in sorted(active_domains) if d not in priority_domains]
        domain_rank = {d: i for i, d in enumerate(priority_domains)}
        all_meta = self.registry.all_metadata()
        preferred: frozenset = (
            frozenset(getattr(surface, "preferred_tools", frozenset()) or ())
            if surface is not None else frozenset()
        )

        tier1: list[tuple[str, dict]] = []
        tier2: list[tuple[str, dict]] = []
        for s in schemas:
            name = s.get("function", {}).get("name", "")
            if int(all_meta.get(name, {}).get("tier", 1)) == 1 or name in preferred:
                tier1.append((name, s))
            else:
                tier2.append((name, s))

        # Explicit technical identifiers (CRS codes, formats, method names)
        # are stronger evidence than a shared domain or a webgis_ prefix.
        query_terms = set(re.findall(r"[a-z][a-z0-9_:-]{2,}", (user_message or "").lower()))
        query_terms -= {"the", "and", "for", "with", "this", "that", "from", "into"}

        def _explicit_match_count(item: tuple[str, dict]) -> int:
            name, schema = item
            description = schema.get("function", {}).get("description", "").lower()
            identifiers = set(re.findall(r"[a-z][a-z0-9_:-]{2,}", description + " " + name.lower()))
            return len(query_terms & identifiers)

        def _explicit_tool_identifier_hit(item: tuple[str, dict]) -> bool:
            """按需激活的显式工具标识命中（严格口径）。

            ``_explicit_match_count`` 同时服务既有 rank：描述中的技术词
            （CRS/格式/方法名）可以提高候选排序，但它们是**弱相关证据**，
            不能授权消耗保留带。否则英文泛用词（data/list/compute 等）
            会绕过 D3 的强信号裁决，在密集面重新确定性吃光 reserve。
            激活侧因此只接受 query token 精确命中工具名本身。
            """
            name, _schema = item
            return name.lower() in query_terms

        def _rank(item: tuple[str, dict]) -> tuple:
            name, schema = item
            explicit_matches = _explicit_match_count(item)
            ranks = [
                domain_rank[d]
                for d in all_meta.get(name, {}).get("domains", [])
                if d in domain_rank
            ]
            # #715/#979: harness 前门工具（webgis_*）是确定性意图/产品入口，
            # 预算截断时绝不能被同域的字母序挤掉——否则"各区…数量"这类
            # canonical 场景又回到intent不可达。
            # #978: finalize_display 是 SYSTEM_PROMPT 强制的每轮收尾钩子，
            # 同为「必须可达」面 —— #981 预算扩容（tier-2 池 79KB > 24KB）
            # 曾把它确定性挤到第 90 位丢弃，钩子失联；与前门同级豁免。
            front_door = 0 if (name.startswith("webgis_") or name == "finalize_display") else 1
            return (-explicit_matches, min(ranks) if ranks else len(domain_rank), front_door, name)

        sizes: dict[str, int] = {}
        for s in schemas:
            name = s.get("function", {}).get("name", "")
            # #1062: 优先走 registry 的注册期缓存；非 registry 来源（测试
            # 自构 schema）回退直接 dumps。
            cached_size = self.registry.schema_size(name)
            sizes[name] = cached_size if cached_size is not None else len(
                json.dumps(s, ensure_ascii=False)
            )
        tier2.sort(key=_rank)

        kept_names = [name for name, _ in tier1]
        used = 0
        for item in tier2:
            name, _ = item
            size = sizes[name]
            required = used + size
            if required <= pack_ceiling:
                kept_names.append(name)
                used = required
                continue

            # ADR-0351 WP2：保留带尾部候选的按需激活。触发必须是**强当期
            # 需求信号**：计划声明域命中候选所属域，或 query token 精确命中
            # 该工具名。裸 fresh 关键词只说明候选属于密集面；若它
            # 也能单独激活，canonical 密集面会确定性吃光保留带，保留带
            # 治理与结构门立即失效（WP2 的预算硬约束优先）。sticky/surface
            # 是连续性/阶段上下文，同样不单独构成当期需求。激活仍受同一
            # 硬预算约束：按 rank 顺序走到该候选时装得下才进首轮，装不下
            # 如实记入 not_activated；未激活候选不消费保留带。
            tool_domains = sorted(str(d) for d in all_meta.get(name, {}).get("domains", []))
            declared_hits = sorted(set(tool_domains) & set(declared_domains or ()))
            explicit_intent = _explicit_tool_identifier_hit(item)
            if reserve_chars > 0 and (declared_hits or explicit_intent):
                entry = {
                    "tool": name,
                    "domains": tool_domains,
                }
                if required <= budget:
                    before = used
                    kept_names.append(name)
                    used = required
                    activation_info["activated"].append({
                        **entry,
                        "reason": (
                            f"declared_domain_hit:{declared_hits[0]}"
                            if declared_hits else "explicit_tool_intent"
                        ),
                        "bytes": size,
                        "reserve_consumed_chars": max(
                            used - max(pack_ceiling, before), 0),
                    })
                else:
                    activation_info["not_activated"].append({
                        **entry,
                        "reason": "byte_budget",
                        "bytes": size,
                        "required_bytes": required,
                        "budget_chars": budget,
                        "missing_chars": required - budget,
                    })

        dropped = len(tier2) - (len(kept_names) - len(tier1))
        if activation_disclosure is not None:
            activation_disclosure["on_demand_activation"] = deepcopy(activation_info)
        if activation_info["activated"] or activation_info["not_activated"]:
            logger.info(
                "[ToolCatalog] on-demand tier-2 activation: activated=%d blocked=%d "
                "(budget=%d ceiling=%d reserve=%d)",
                len(activation_info["activated"]),
                len(activation_info["not_activated"]),
                budget, pack_ceiling, reserve_chars,
            )
            for item in activation_info["activated"]:
                logger.info(
                    "[ToolCatalog] activated tail tool %s reason=%s bytes=%d",
                    item["tool"], item["reason"], item["bytes"],
                )
            for item in activation_info["not_activated"]:
                logger.info(
                    "[ToolCatalog] tail tool %s not activated reason=%s "
                    "required=%d budget=%d",
                    item["tool"], item["reason"], item["required_bytes"],
                    item["budget_chars"],
                )
        if dropped > 0:
            logger.info(
                "[ToolCatalog] schema budget: dropped %d/%d tier-2 tools "
                "(tier2=%dKB > ceiling=%dKB budget=%dKB reserve=%dKB; "
                "relevant_domains=%d); "
                "list_available_tools remains the fallback",
                dropped, len(tier2),
                sum(sizes[name] for name, _ in tier2) // 1024,
                pack_ceiling // 1024, budget // 1024,
                reserve_chars // 1024,
                len(relevant_priority),
            )
            keep = set(kept_names)
            return [s for s in schemas if s.get("function", {}).get("name", "") in keep]
        return schemas

    def last_selection_disclosure(self) -> dict[str, Any]:
        """最近一次 select_schemas 的预算/按需激活披露（只读拷贝）。"""
        return deepcopy(self._last_selection_disclosure)

    def active_domains(self, session_id: Optional[str]) -> set[str]:
        """诊断用：返回会话当前的 sticky domain 集（不触发新激活）。"""
        if not session_id:
            return set()
        return {d for d, ttl in self._sticky.get(session_id, {}).items() if ttl > 0}

    def reset_session(self, session_id: str) -> None:
        """清掉会话粘性（清理会话时调用）。"""
        self._sticky.pop(session_id, None)
        self._sticky_turn.pop(session_id, None)

    def reset_sticky(self, session_id: str) -> None:
        """design-v3 §5：明确换目标（followup 分类 new_goal）时清空会话粘性。

        用户换了一个全新目标时，旧目标领域的 sticky domain 不应继续污染
        本轮工具 schema 选择。由 execution_engine 在 new_goal 时调用。
        """
        self._sticky.pop(session_id, None)
        self._sticky_turn.pop(session_id, None)

    def decay_sticky_domain(self, session_id: str) -> None:
        """手动衰减一轮会话 sticky domain TTL。

        保留（public API 兼容）。design-v3 §5 / R8：plan_orchestrator 的调用点
        已移除——该分支在生产路径从不触发（引擎从未传过 tool_catalog），TTL
        衰减由 ``_activate_domains`` 按用户轮进行（#684：同一用户轮内多次
        select_schemas 不重复衰减；跨用户轮衰减 1，未传 turn_id 时回退为按调用衰减）。
        """
        sticky = self._sticky.get(session_id)
        if not sticky:
            return
        self._sticky[session_id] = {d: t - 1 for d, t in sticky.items() if t - 1 > 0}

    # ─── 内部 ──────────────────────────────────────────────────

    @staticmethod
    def detect_domains(text: str) -> set[str]:
        """纯函数：在一段文本中关键词命中哪些 domain。可在测试中独立验证。"""
        if not text:
            return set()
        # 简单 lowercase + 子串匹配。中文关键词不会被 lower 影响。
        low = text.lower()
        triggered: set[str] = set()
        for domain, kws in DOMAIN_KEYWORDS.items():
            for kw in kws:
                kw_low = kw.lower()
                # 英文关键词加边界检查防误伤（使用非英文字符边界，兼容中英混排）；中文直接子串。
                if re.match(r"^[\x00-\x7f]+$", kw_low):
                    if re.search(r"(?<![a-zA-Z0-9])" + re.escape(kw_low) + r"(?![a-zA-Z0-9])", low):
                        triggered.add(domain)
                        break
                else:
                    if kw.lower() in low:
                        triggered.add(domain)
                        break
        return triggered

    def _activate_domains(
        self,
        user_message: str,
        session_id: Optional[str],
        turn_id: Optional[str] = None,
        _fresh: Optional[set[str]] = None,
    ) -> set[str]:
        fresh = _fresh if _fresh is not None else self.detect_domains(user_message or "")
        if not session_id or self.sticky_ttl == 0:
            return fresh

        # F-08: evict oldest sessions when sticky cache exceeds cap
        if len(self._sticky) > self._MAX_STICKY_SESSIONS:
            evict_count = self._MAX_STICKY_SESSIONS // 4
            for sid in list(self._sticky.keys())[:evict_count]:
                del self._sticky[sid]
                self._sticky_turn.pop(sid, None)

        sticky = self._sticky.get(session_id, {})
        if session_id in self._sticky:
            self._sticky.move_to_end(session_id)
        # #684：按用户轮衰减。turn_id 相同 → 同一用户轮内多次调用不衰减；
        # 不同 turn_id → 跨用户轮衰减 1；未传 turn_id → 按调用衰减（向后兼容）。
        if turn_id is not None:
            last_turn = self._sticky_turn.get(session_id)
            if last_turn == turn_id:
                decayed = dict(sticky)
            else:
                decayed = {d: t - 1 for d, t in sticky.items() if t - 1 > 0}
                self._sticky_turn[session_id] = turn_id
        else:
            decayed = {d: t - 1 for d, t in sticky.items() if t - 1 > 0}
        # 新命中的 domain 满 TTL 重置（pop+reinsert 维护 recency 插入序）。
        # sorted(fresh)：fresh 是 set —— 迭代序随 PYTHONHASHSEED 漂移会把
        # 同 turn 命中的域以随机顺序 reinsert，下方超限裁剪 `list(decayed)[-N:]`
        # 就会保留不同域（multi_domain 门测 count 63~71 波动的根因）。
        # 同 turn 命中的 recency 等价（同一轮），字典序 tie-break 保持确定性。
        for d in sorted(fresh):
            decayed.pop(d, None)
            decayed[d] = self.sticky_ttl
        # audit4 #981: 粘性域总量上限 —— 超限保留最近命中的 N 个域，
        # 防止多主题会话累积激活全部域逼近全目录。
        if len(decayed) > _MAX_ACTIVE_STICKY_DOMAINS:
            keep = list(decayed)[-_MAX_ACTIVE_STICKY_DOMAINS:]
            decayed = {d: decayed[d] for d in keep}
        self._sticky[session_id] = decayed
        return set(decayed.keys())


def _local_osm_available() -> bool:
    """本地 OSM GPKG 是否存在；60s TTL 缓存。

    #1062：GPKG 可用性只能由运维动作改变，此前每次 catalog 选择（每个
    LLM 轮）都在事件循环上做一次文件系统 stat。缓存按解析出的 GPKG 路径
    键控 —— LOCAL_GEODATA_DIR 变更（测试 monkeypatch / 运维改配）不会
    命中旧路径的缓存。
    """
    global _local_osm_cache
    try:
        from app.services.local_osm import theme_gpkg_path

        gpkg = theme_gpkg_path("pois")
        key = str(gpkg)
    except Exception:  # noqa: BLE001
        return False
    now = time.monotonic()
    cached = _local_osm_cache
    if cached is not None and cached[0] == key and (now - cached[1]) < _LOCAL_OSM_CACHE_TTL:
        return cached[2]
    try:
        available = gpkg.exists()
    except Exception:  # noqa: BLE001
        available = False
    _local_osm_cache = (key, now, available)
    return available


_local_osm_cache: Optional[tuple[str, float, bool]] = None
_LOCAL_OSM_CACHE_TTL = 60.0
