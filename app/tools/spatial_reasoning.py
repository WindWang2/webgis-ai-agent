"""Spatial reasoning rule library and LLM tool."""
import logging
import json
from typing import Literal, Optional

from pydantic import BaseModel, Field, ValidationError

from app.tools.registry import ToolRegistry, tool
from app.tools._utils import std_error_response
from app.services.chat.llm_client import call_llm
from app.lib.geo_processor.core import _repair_json

logger = logging.getLogger(__name__)

SPATIAL_RULES = {
    "traffic": {
        "category": "交通影响规则",
        "rules": [
            "暴雨天气道路通行能力下降 20-40%",
            "早高峰时段道路饱和度增加 30-50%",
            "地铁换乘站 500m 范围内步行可达性极高",
            "单车道发生事故后通行能力下降 50-70%",
            "限行政策对区域交通流量产生显著影响",
        ],
    },
    "commercial": {
        "category": "商业选址规则",
        "rules": [
            "学校周边 200m 范围内禁止开设娱乐场所",
            "餐饮工作日午餐客流约等于办公人口 x 0.3",
            "社区店辐射半径通常为 500-800m",
            "便利店竞争饱和度超过 3 家后盈利能力下降",
            "购物中心 1km 范围内同业态小店客流下降 20-40%",
        ],
    },
    "urban_planning": {
        "category": "城市规划规则",
        "rules": [
            "小学服务半径 500m",
            "初中服务半径 1000m",
            "社区医院服务半径 1.5-3km",
            "15分钟生活圈覆盖居民日常需求",
            "公园绿地 500m 覆盖率目标 >90%",
        ],
    },
    "real_estate": {
        "category": "房地产规则",
        "rules": [
            "地铁站 500m 内房价溢价 +15-25%",
            "地铁换乘站房价溢价 +20-30%",
            "公园 300m 内房价溢价 +5-10%",
            "高压线/垃圾站 200m 内房价折价 -10-20%",
            "学区房溢价 +20-50%",
        ],
    },
    "environment": {
        "category": "环境灾害规则",
        "rules": [
            "暴雨内涝风险区积水深度 30-100cm",
            "台风中心 50km 范围内停工停课概率 >80%",
            "PM2.5 >150 建议取消户外活动",
            "地震烈度 6 度以上砖混结构受损风险显著增加",
        ],
    },
}


class SpatialReasoningArgs(BaseModel):
    query: str = Field(..., description="空间推理查询")
    context: dict = Field(default_factory=dict, description="额外上下文数据")
    reasoning_depth: Literal["brief", "standard", "deep"] = Field(
        default="standard", description="推理深度: brief/standard/deep"
    )


class ReasoningStep(BaseModel):
    step: int = Field(..., description="步骤序号")
    fact: str = Field(..., description="事实或规则引用")
    source: str = Field(..., description="规则来源类别")


class SpatialReasoningResult(BaseModel):
    type: str = Field(default="spatial_reasoning", description="结果类型")
    conclusion: str = Field(..., description="推理结论")
    reasoning_chain: list[ReasoningStep] = Field(..., description="推理链")
    confidence: float = Field(..., ge=0.0, le=1.0, description="置信度 0-1")
    uncertainty: str = Field(..., description="不确定性说明")
    recommendations: list[str] = Field(default_factory=list, description="建议列表")


def _build_system_prompt() -> str:
    """构建包含规则库的系统提示词。"""
    lines = [
        "你是一名空间规则推理专家。请基于以下规则库对用户的空间问题进行可解释的逻辑推理。",
        "",
        "=== 空间规则库 ===",
        "",
    ]
    for key, value in SPATIAL_RULES.items():
        lines.append(f"【{value['category']}】({key})")
        for rule in value["rules"]:
            lines.append(f"  - {rule}")
        lines.append("")
    lines.extend(
        [
            "=== 输出要求 ===",
            "- 推理过程必须引用具体规则",
            "- 置信度应基于数据完整性和规则适用性评估 (0.0-1.0)",
            "- 对于不确定的部分，明确说明不确定性来源",
            "- 给出可操作的建议",
            "- 输出必须是有效的 JSON 格式",
            "",
            "=== 置信度标准 ===",
            "- 0.9-1.0: 规则直接适用，数据充分",
            "- 0.7-0.89: 规则基本适用，少量假设",
            "- 0.5-0.69: 规则部分适用，存在不确定性",
            "- 0.3-0.49: 规则适用性较弱，需谨慎",
            "- 0.0-0.29: 缺乏适用规则或数据，高度不确定",
        ]
    )
    return "\n".join(lines)


def _build_user_prompt(query: str, context: dict, depth: str) -> str:
    """构建用户提示词。"""
    depth_instructions = {
        "brief": "简要推理：给出核心结论和关键依据，控制在3步以内。",
        "standard": "标准推理：给出完整推理链，引用具体规则，评估置信度。",
        "deep": "深度推理：多角度分析，考虑规则冲突与边界条件，给出详细的不确定性分析和多情景建议。",
    }

    lines = [
        f"用户查询: {query}",
        f"推理深度: {depth} - {depth_instructions.get(depth, depth_instructions['standard'])}",
        "",
    ]
    if context:
        lines.append("=== 上下文数据 ===")
        for k, v in context.items():
            lines.append(f"{k}: {v}")
        lines.append("")
    lines.extend(
        [
            "=== 输出格式示例 ===",
            "{",
            '  "type": "spatial_reasoning",',
            '  "conclusion": "推理结论文本",',
            '  "reasoning_chain": [',
            '    {"step": 1, "fact": "引用的事实", "source": "规则类别"}',
            "  ],",
            '  "confidence": 0.85,',
            '  "uncertainty": "不确定性说明",',
            '  "recommendations": ["建议1", "建议2"]',
            "}",
        ]
    )
    return "\n".join(lines)


def _real_llm_enabled() -> bool:
    import os
    return os.environ.get("SPATIAL_REASONING_USE_REAL_LLM", "").lower() == "true"


def _unavailable_result() -> dict:
    """#437：真实推演未启用时的诚实结果。

    旧实现默认返回一条与查询无关的编造结论（confidence=0.75、无 mock 标记），
    经 plan-mode execute_plan / admin /tools/execute（tier-3 门控路径）持久化
    进历史后会驱动用户可见的结论，且 is_suspicious_result 无法识别。现在默认
    返回显式标记的「不可用」错误（success=False → is_suspicious_result 命中，
    计划步骤不会据此打勾），并带 correction_hint 引导下一步（Exception As
    Thought）。真实推演只在 SPATIAL_REASONING_USE_REAL_LLM=true 时发生。
    """
    return std_error_response(
        "spatial_reasoning 真实推演未启用（SPATIAL_REASONING_USE_REAL_LLM 未设置为 true），"
        "无法对该查询给出可靠结论；本工具不会在未启用时编造结论。",
        code="TOOL_UNAVAILABLE",
        error_type="FeatureDisabled",
        correction_hint=(
            "如需规则推演，请设置环境变量 SPATIAL_REASONING_USE_REAL_LLM=true "
            "（并配置 LLM_API_KEY / LLM_BASE_URL）后重试；或改用基于真实图层的 "
            "数据工具（如 buffer_analysis / nearest_facility / spatial_query）完成分析。"
        ),
    )


async def _call_llm(system_prompt: str, user_prompt: str) -> dict:
    """空间推理 LLM 调用。

    #437：未启用真实 LLM 时返回显式标记的「不可用」结果，绝不返回编造的
    模拟结论。启用（SPATIAL_REASONING_USE_REAL_LLM=true）后调用真实 LLM
    服务（app.services.chat.llm_client.call_llm）。
    """
    if not _real_llm_enabled():
        logger.debug("_call_llm real reasoning disabled (SPATIAL_REASONING_USE_REAL_LLM not set)")
        return _unavailable_result()
    return await _call_llm_real(system_prompt, user_prompt)


def _parse_llm_json(content: str) -> Optional[dict]:
    """Parse JSON from LLM content, with repair fallback."""
    content = content.strip()
    # Remove common markdown code fences
    if content.startswith("```"):
        lines = content.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        content = "\n".join(lines).strip()

    try:
        return json.loads(content)
    except (json.JSONDecodeError, TypeError):
        repaired = _repair_json(content)
        try:
            return json.loads(repaired)
        except (json.JSONDecodeError, TypeError):
            return None


async def _call_llm_real(system_prompt: str, user_prompt: str) -> dict:
    """Real LLM service call (only invoked when SPATIAL_REASONING_USE_REAL_LLM=true)."""

    logger.debug("_call_llm_real invoking LLM service")

    # audit4 #997: 走单一解析点（SPATIAL 角色）—— 此前直读 settings，
    # admin 运行时改配后本调用点仍用旧配置（同进程两套生效配置）。
    from app.services.chat.model_config import ModelRole, resolve_llm_config
    cfg = resolve_llm_config(ModelRole.SPATIAL)

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    try:
        response = await call_llm(cfg, messages)
        # ADR-0332 WP4：用量入账（先于解析）。会话归属经可信 RuntimeContext
        # （ToolRegistry.dispatch 已在执行期绑定 session_id；HTTP 链路路由层
        # 预绑、内部调用 dispatch 补绑）。无归属 → unattributed 行（不编造
        # 归属）。带外入账走 chat_usage_records（ADR-0329 D1 红线：合成行
        # 不写 chat_turn_runtime，避免污染 budget admission 的 cumulative/
        # last_input —— WP5 起 admission 合流读 oob 行，双写会重复计数）。
        try:
            from app.core.runtime_context import current_runtime_context
            from app.services.chat.model_runtime.usage_ledger import (
                record_out_of_band_call,
            )

            ctx = current_runtime_context()
            ctx_session = str(getattr(ctx, "session_id", "") or "") if ctx else ""
            record_out_of_band_call(
                session_id=ctx_session,
                caller="spatial_reasoning",
                response=response,
                model=str(getattr(cfg, "model", "") or ""),
                requested_model=str(getattr(cfg, "model", "") or ""),
                unattributed_ok=True,
            )
        except Exception:  # noqa: BLE001 — 记账绝不打断工具主流程
            logger.debug("[SpatialReasoning] usage record failed", exc_info=True)
        content = (response.get("choices") or [{}])[0].get("message", {}).get("content", "")

        if not content:
            logger.warning("[SpatialReasoning] LLM returned empty content")
            return _error_result("LLM 返回空响应")

        parsed = _parse_llm_json(content)
        if parsed is None:
            return _error_result("LLM 响应无法解析为有效 JSON")

        result = SpatialReasoningResult.model_validate(parsed)
        return result.model_dump()

    except ValidationError as e:
        logger.warning(f"[SpatialReasoning] LLM response validation failed: {e}")
        return _error_result(f"LLM 响应结构不符合预期: {e}")
    except Exception as e:
        logger.error(f"[SpatialReasoning] LLM call failed: {type(e).__name__}: {e}")
        return _error_result(f"LLM 调用失败: {type(e).__name__}")


def _error_result(message: str) -> dict:
    """Return a structured error response matching SpatialReasoningResult schema.

    #529: carries the canonical failure markers (success=False + code +
    message) so the dispatch error path classifies it as a failure — the
    pre-fix shape had no success/code keys and was treated as success
    (marked completed, retries lied "已成功执行", plans advanced past it).
    """
    return {
        "type": "spatial_reasoning",
        "success": False,
        "code": "spatial_reasoning_error",
        "message": message,
        "conclusion": "推演过程中发生错误",
        "reasoning_chain": [],
        "confidence": 0.0,
        "uncertainty": message,
        "recommendations": ["请检查 LLM 服务配置 (LLM_API_KEY, LLM_BASE_URL)", "或稍后重试"],
    }


async def spatial_reasoning(
    query: str,
    context: dict = None,
    reasoning_depth: str = "standard",
) -> dict:
    """空间规则推演核心逻辑。"""
    if context is None:
        context = {}

    system_prompt = _build_system_prompt()
    user_prompt = _build_user_prompt(query, context, reasoning_depth)

    try:
        llm_result = await _call_llm(system_prompt, user_prompt)
        # #437：诚实错误（success=False，含 correction_hint）直通 —— 不进
        # SpatialReasoningResult 校验（那会丢掉 correction_hint 并把「不可用」
        # 包装成一条空壳结论）。
        if isinstance(llm_result, dict) and llm_result.get("success") is False:
            return llm_result
        result = SpatialReasoningResult.model_validate(llm_result)
        return result.model_dump()
    except (ValueError, TypeError, RuntimeError, OSError) as e:
        logger.error(f"[SpatialReasoning] Failed: {e}")
        return {
            "type": "spatial_reasoning",
            "success": False,
            "code": "spatial_reasoning_error",
            "conclusion": "推演过程中发生错误",
            "reasoning_chain": [],
            "confidence": 0.0,
            "uncertainty": f"错误: {str(e)}",
            "recommendations": ["请稍后重试，或简化问题后再次询问"],
        }


def register_spatial_reasoning(registry: ToolRegistry):
    """注册空间推理工具到 ToolRegistry。"""

    @tool(
        registry,
        name="spatial_reasoning",
        capabilities=['scenario_simulation'],
        description="空间规则推演：基于地理/城市规划规则库，对空间现象进行可解释的逻辑推理。适用于趋势分析、选址对比、空间关联分析等场景。",
        tier=3,
        domains=["what_if"],
        args_model=SpatialReasoningArgs,
        network=False,
        deterministic=False,
        latency_class="medium",
        memory_class="light",
        scale_class="small",
        tags=["空间推理", "规则推演", "选址", "reasoning", "规则库", "可解释"],
        output_semantic_type="text",
        result_size_policy="inline_small",
        failure_modes=["empty_result"],
    )
    async def _spatial_reasoning_wrapper(
        query: str,
        context: dict = None,
        reasoning_depth: str = "standard",
    ) -> dict:
        return await spatial_reasoning(query, context, reasoning_depth)
