"""上传数据管理工具 - 供 AI Agent 调用"""
import json
import logging
from pathlib import Path
from typing import Optional

from app.tools.registry import ToolRegistry, tool
from app.core.config import settings
from app.tools._utils import db_session
from app.models.upload import UploadRecord
from app.utils.path import validate_data_path
from app.lib.runtime.context import current_runtime_context

logger = logging.getLogger(__name__)


def _resolve_session_id(provided: Optional[str]) -> Optional[str]:
    """Return the session id the caller is actually authorized for.

    The ``session_id`` argument an LLM passes to a tool is untrusted — a
    prompt-injection payload (e.g. inside an uploaded file the agent reads) can
    coax the model into naming another user's session id, and these tools used
    to query ``UploadRecord`` by that id with no ownership proof (the HTTP
    upload routes do verify ownership). The runtime context carries the
    verified session id this turn is bound to (propagated through
    ``asyncio.to_thread`` into sync tools). If a verified id exists and the
    LLM-supplied id disagrees, deny (return None -> empty / NOT_FOUND) rather
    than exfiltrate another session's uploads.
    """
    ctx = current_runtime_context()
    verified = getattr(ctx, "session_id", None)
    if verified:
        return verified if provided in (None, verified) else None
    # #2156 P3：无 runtime context 时 fail closed —— 旧实现直接信任 LLM 提供
    # 的 id，任何未 bind_runtime_context 的执行路径（Celery 路由的同步工具、
    # 子代理、harness_runner）都可用注入的 session_id 读其它会话的
    # 上传/快照。经 registry dispatch 的正常链路总会绑定 context（可信
    # session_id 注入），fail closed 不影响正常用户。
    return None


def register_upload_tools(registry: ToolRegistry):
    """注册上传数据相关工具"""

    @tool(registry,
          tier=2, domains=["dataset"], name="list_uploaded_data",
          capabilities=['workspace_state_inspection'],
          description="列出当前会话中用户上传的 GIS 数据文件列表。返回文件名、类型、格式、要素数量等摘要信息。",
          side_effect="pure",
          network=False,
          deterministic=False,
          latency_class="fast",
          memory_class="light",
          scale_class="small",
          tags=["上传", "数据列表", "uploads", "会话数据", "文件"],
          output_semantic_type="list",
          result_size_policy="bounded",
          failure_modes=["empty_result"],
          )
    def list_uploaded_data(session_id: Optional[str] = None) -> dict:
        """列出上传数据"""
        session_id = _resolve_session_id(session_id)
        if not session_id:
            return {
                "success": True,
                "uploads": [],
                "count": 0,
                "message": "当前没有上传的数据文件。您可以在左侧面板上传 GeoJSON、Shapefile、GeoTIFF、CSV 等格式的 GIS 数据。"
            }
        with db_session() as db:
            query = db.query(UploadRecord).order_by(UploadRecord.upload_time.desc())
            query = query.filter(UploadRecord.session_id == session_id)
            # P3 api-contract：多取 1 条探测截断——仅 limit(50) 时 LLM 无法
            # 区分「正好 50 条」与「还有更多」，回 truncated 标志（同
            # inventory_layers 的 count/total/truncated 契约）。
            records = query.limit(51).all()
            truncated = len(records) > 50
            records = records[:50]
            # ORM 实例会在离开 with 时 detach 且 commit 后过期。属性必须在
            # 会话内投影为纯 Python 值；此前在会话外读取直接抛
            # DetachedInstanceError（QA Case 9 r2）。
            items = [
                {
                    "id": r.id,
                    "original_name": r.original_name,
                    "file_type": r.file_type,
                    "format": r.format,
                    "crs": r.crs,
                    "geometry_type": r.geometry_type,
                    "feature_count": r.feature_count,
                    "bbox": r.bbox,
                    "file_size_mb": round(r.file_size / 1024 / 1024, 2),
                }
                for r in records
            ]

        if not items:
            return {
                "success": True,
                "uploads": [],
                "count": 0,
                "message": "当前没有上传的数据文件。您可以在左侧面板上传 GeoJSON、Shapefile、GeoTIFF、CSV 等格式的 GIS 数据。"
            }

        return {
            "success": True,
            "uploads": items,
            "count": len(items),
            "truncated": truncated,
        }

    @tool(registry,
          tier=2, domains=["dataset"], name="get_upload_info",
          capabilities=['workspace_state_inspection'],
          description="获取某个上传数据文件的详细信息，包括坐标范围、属性字段等。可用于分析用户上传的数据概况。",
          param_descriptions={
              "upload_id": "上传记录的 ID（从 list_uploaded_data 获取）"
          },
          side_effect="pure",
          network=False,
          deterministic=True,
          latency_class="fast",
          memory_class="light",
          scale_class="small",
          tags=["上传", "详情", "属性字段", "坐标范围", "元数据", "upload info"],
          output_semantic_type="text",
          result_size_policy="inline_small",
          required_context=["uploaded_data"],
          failure_modes=["missing_data"],
          )
    def get_upload_info(upload_id: int, session_id: Optional[str] = None) -> dict:
        """获取上传数据详情"""
        session_id = _resolve_session_id(session_id)
        with db_session() as db:
            record = db.query(UploadRecord).filter(UploadRecord.id == upload_id).first()
            if not record or not session_id or record.session_id != session_id:
                # 抛 KeyError — registry.dispatch 会将其包成
                # {"success": False, "code": "NOT_FOUND", ...} 标准错误格式（V3.x 不变式）
                raise KeyError(f"未找到 ID 为 {upload_id} 的上传记录")

            # 会话关闭前投影全部需要的 ORM 属性（包括后续路径读取用到的字段）。
            info = {
                "id": record.id,
                "original_name": record.original_name,
                "file_type": record.file_type,
                "format": record.format,
                "crs": record.crs,
                "geometry_type": record.geometry_type,
                "feature_count": record.feature_count,
                "bbox": record.bbox,
                "file_size_mb": round(record.file_size / 1024 / 1024, 2),
                "upload_time": record.upload_time.isoformat() if record.upload_time else None,
            }
            filename = record.filename

        # 矢量数据：读取属性字段和 meta.json
        if info["file_type"] == "vector":
            try:
                safe_path = validate_data_path(filename, settings.DATA_DIR)
            except ValueError as e:
                raise KeyError(f"文件路径校验失败: {e}")
            geojson_path = Path(safe_path)
            meta_path = geojson_path.parent / "meta.json"

            if meta_path.exists():
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                info["attributes"] = meta.get("attributes", [])
                if isinstance(meta.get("od_table"), dict):
                    info["od_table"] = meta["od_table"]
                # register_ref=true 的上传会把会话 ref 绑定写回 meta；工具链
                # 需要它直接把上传表喂给空间/OD/制图工具（此前只能拿到
                # 数字 upload_id，拿不到 session_ref —— QA Case 9 r2）。
                binding = meta.get("registered_session_ref")
                if (
                    isinstance(binding, dict)
                    and binding.get("session_id") == session_id
                    and isinstance(binding.get("ref_id"), str)
                ):
                    info["session_ref"] = binding["ref_id"]

            # 读取 GeoJSON 前几条特征的属性作为示例
            # PERF-F9: never full-parse the file just to sample 3 features —
            # a 50 MB upload cost 1-3s + a full memory spike per call. A
            # bounded prefix read finds the first few "properties" objects
            # via a streaming decoder; if that fails, degrade to meta.json
            # attributes only.
            if geojson_path.exists():
                try:
                    from app.utils.geojson_prefix_sampler import sample_feature_properties

                    sampled = sample_feature_properties(geojson_path, count=3, max_bytes=262_144)
                    if sampled:
                        info["sample_properties"] = sampled
                except Exception as e:  # noqa: BLE001 — sampling is best-effort
                    logger.warning(f"读取 GeoJSON 示例失败: {e}")

        # 栅格数据：读取 meta.json
        elif info["file_type"] == "raster":
            try:
                safe_path = validate_data_path(filename, settings.DATA_DIR)
            except ValueError as e:
                raise KeyError(f"文件路径校验失败: {e}")
            meta_path = Path(safe_path).parent / "meta.json"
            if meta_path.exists():
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                info["band_count"] = meta.get("band_count")
                info["width"] = meta.get("width")
                info["height"] = meta.get("height")
                info["dtype"] = meta.get("dtype")

        if info.get("session_ref") and isinstance(info.get("od_table"), dict):
            info["next_action"] = {
                "tool": "od_flow_edges",
                "arguments": {
                    "od_table_ref": info["session_ref"],
                    "operation": "preview",
                    "top_n": 50,
                    "aggregate": "bidirectional",
                },
                "instruction": "用返回 product_ref 与 mapspec_revision 直接 operation=apply；不要 legacy build、prepare_dataset 或重复检索。",
            }

        return {"success": True, **info}
