"""ModelOpsService —— agent 工具层唯一入口（ADR-0119 §2）。

聚合 registry/providers/engine/evaluation/cancel；工具层只见 typed
capabilities 与结果，不触 provider internals（Epic §N）。异步工具经
``asyncio.to_thread`` offload（引擎为同步有界执行）。
"""
from __future__ import annotations

from app.contracts.modelops import (
    InferenceProgress,
    LineageEvent,
    ModelHistory,
    VersionHistory,
    WarmPoolRecord,
    WarmPoolStatus,
)

import asyncio
import logging
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.lib.cancellation import CancellationToken
from app.lib.modelops.compatibility import InputProfile, qualify
from app.lib.modelops.errors import ModelOpsError
from app.lib.modelops.resources import batch_for_budget
from app.lib.geo_raster.reader import RasterReader
from app.services.modelops.config import ModelOpsSettings
from app.services.modelops.engine import InferenceEngine, InferenceRequest, InferenceResult
from app.services.modelops.evaluation_service import (
    DriftEvaluationRequest,
    EvaluationRequest,
    EvaluationService,
)
from app.services.modelops.package_store import ModelPackageStore
from app.services.modelops.providers.base import ProviderRegistry, resolve_device_plan
from app.services.modelops.registry import ModelRegistryStore
from app.services.modelops.reuse import ReuseStore
from app.services.modelops.seeds import seed_providers, seed_registry

logger = logging.getLogger(__name__)


def normalize_scope(
    *, session_id: Optional[str] = None, project_id: Optional[str] = None
) -> Dict[str, str]:
    if bool(session_id) == bool(project_id):
        raise ModelOpsError("owner scope requires exactly one of session_id / project_id")
    return {"session_id": session_id} if session_id else {"project_id": project_id}  # type: ignore[return-value]


class ModelOpsService:
    """进程级 ModelOps 门面（懒初始化；种子幂等）。"""

    def __init__(self, settings: Optional[ModelOpsSettings] = None) -> None:
        self._settings = settings or ModelOpsSettings.load()
        self._registry = ModelRegistryStore(self._settings)
        self._packages = ModelPackageStore(self._settings.registry_dir / "packages")
        self._providers = ProviderRegistry()
        seed_providers(self._providers)
        self._wire_dl_providers()
        self._wire_remote_providers()
        seed_registry(self._registry, self._providers)
        self._reuse = ReuseStore(
            self._settings.registry_dir / "reuse",
            max_entries=self._settings.reuse_max_entries,
            max_bytes=self._settings.reuse_max_bytes,
        )
        # V3 §E：GPU 探测（GeoCompute probe 优先）+ VRAM 账本 + warm pool。
        from app.services.modelops.scheduling import (
            VramLedger,
            WarmPoolManager,
            probe_gpu_devices,
        )

        self._gpu_devices = probe_gpu_devices()
        self._ledger = VramLedger(
            devices=self._gpu_devices,
            fallback_budget_bytes=self._settings.vram_budget_bytes,
        )
        # Platform 11 / WP-D：单窗 embedding cache（0 条目 = 禁用）。
        from app.services.modelops.embedding_cache import EmbeddingCache

        self._embed_cache = (
            EmbeddingCache(
                self._settings.registry_dir / "embed_cache",
                max_entries=self._settings.embed_cache_max_entries,
                max_bytes=self._settings.embed_cache_max_bytes,
                max_entry_bytes=self._settings.embed_cache_max_entry_bytes,
            )
            if self._settings.embed_cache_max_entries > 0
            else None
        )
        self._engine = InferenceEngine(
            self._registry,
            self._providers,
            self._settings,
            reuse_store=self._reuse,
            vram_ledger=self._ledger,
            gpu_devices=self._gpu_devices,
            embedding_cache=self._embed_cache,
        )
        self._warm_pool = WarmPoolManager(
            self._engine.loaded_cache, self._registry, self._providers
        )
        self._settle_warm_pool()
        # V3 §F：模型 lineage / 指标 / 部署状态（side-car append-only）。
        from app.services.modelops.lineage import ModelLineageStore

        self._lineage = ModelLineageStore(self._settings.registry_dir / "lineage")
        # Platform 11 / WP-E：文本/多模态 seam（默认不接线 = typed 拒绝；
        # "stub" = 确定性参考 encoder，仅离线验证，结果显式标注 stub）。
        from app.lib.modelops.multimodal import SemanticClassMap, StubTextEncoder

        self._semantic_map = SemanticClassMap(
            StubTextEncoder()
            if self._settings.text_encoder == "stub"
            else None
        )
        self._evaluation = EvaluationService()
        self._cancel_lock = threading.Lock()
        self._cancel_tokens: Dict[str, Tuple[CancellationToken, Dict[str, str]]] = {}

    def _settle_warm_pool(self) -> None:
        """启动时把 settings 声明的 warm pool 钉进 loaded cache（幂等）。"""
        for model_id in self._settings.warm_pool:
            self._warm_pool.pin(model_id.strip())

    def warm_pool_status(self) -> WarmPoolStatus:
        """warm pool / GPU 账本状态（观测面）。"""
        return {
            "pinned": self._warm_pool.status(),
            "vram_ledger": self._ledger.snapshot(),
        }

    def pin_warm_pool(self, model_id: str, *, device: str = "cpu") -> WarmPoolRecord:
        """运行期把一个模型钉进 warm pool（幂等；typed 结果不抛）。"""
        return self._warm_pool.pin(model_id, device=device)

    # ── lineage / 指标（V3 §F）───────────────────────────────────────
    def record_training_metrics(
        self,
        model_id: str,
        model_version: str,
        *,
        metrics: dict[str, object],
        actor: str = "",
    ) -> LineageEvent:
        """登记一个模型版本的训练指标（append-only lineage 事件）。"""
        return self._lineage.append(
            model_id, model_version,
            event_type="training_metrics", payload={"metrics": metrics}, actor=actor,
        )

    def record_evaluation_ref(
        self,
        model_id: str,
        model_version: str,
        *,
        data_object_id: Optional[str] = None,
        metrics_summary: Optional[dict[str, object]] = None,
        dataset_refs: Optional[List[str]] = None,
        actor: str = "",
    ) -> LineageEvent:
        """登记一次评估（data_object 引用 + 摘要 + 数据 lineage）。"""
        payload: dict[str, object] = {
            "evaluation_data_object_id": data_object_id,
            "metrics_summary": metrics_summary or {},
            "dataset_refs": dataset_refs or [],
        }
        return self._lineage.append(
            model_id, model_version,
            event_type="evaluation", payload=payload, actor=actor,
        )

    def set_deployment_state(
        self,
        model_id: str,
        model_version: str,
        *,
        promote: bool,
        stage: str = "production",
        actor: str = "",
    ) -> LineageEvent:
        """晋升 / 退役一个模型版本（append-only；状态为推导值）。"""
        if promote:
            return self._lineage.append(
                model_id, model_version,
                event_type="promotion", payload={"stage": stage}, actor=actor,
            )
        return self._lineage.append(
            model_id, model_version, event_type="retirement", payload={}, actor=actor,
        )

    def model_history(
        self,
        model_id: str,
        *,
        model_version: Optional[str] = None,
    ) -> ModelHistory:
        """模型 lineage 时间线 + 推导状态（工具面/前端消费）。"""
        events = self._lineage.history(model_id, model_version)
        versions: dict[str, VersionHistory] = {}
        for event in events:
            version = str(event.get("model_version"))
            entry = versions.setdefault(version, {"events": [], "deployment_state": "registered"})
            entry["events"].append(event)
            if event.get("event_type") == "promotion":
                entry["deployment_state"] = (event.get("payload") or {}).get("stage") or "production"
            elif event.get("event_type") == "retirement":
                entry["deployment_state"] = "retired"
        return {"model_id": model_id, "versions": versions, "event_count": len(events)}

    def model_metrics(
        self, model_id: str, *, model_version: str
    ) -> Optional[dict[str, object]]:
        """最近一次训练/评估指标（registry inspect 的伴生查询）。"""
        return self._lineage.latest_metrics(model_id, model_version)

    def _wire_dl_providers(self) -> None:
        """V3 §B：ONNX Runtime / TorchScript / subprocess provider 接线。

        探测驱动：onnxruntime 缺席时 provider 仍注册（capabilities 如实
        反映 devices/tasks），load 时 typed 失败——注册面永不冒充可用，
        也不因运行时缺席而拒绝注册（honest failure，不阻塞主路径）。
        """
        from app.services.modelops.providers.onnx_adapter import OnnxRuntimeProvider
        from app.services.modelops.providers.subprocess_adapter import (
            SubprocessWorkerProvider,
            parse_worker_allowlist,
        )
        from app.services.modelops.providers.torch_adapter import TorchScriptProvider

        for provider in (
            OnnxRuntimeProvider(self._packages),
            TorchScriptProvider(self._packages),
        ):
            try:
                self._providers.register(provider)
            except Exception as exc:  # noqa: BLE001 — 单 provider 注册失败不阻断启动
                logger.warning(
                    "dl provider %s not registered: %s",
                    provider.capabilities().provider_id, exc,
                )
        try:
            allowlist = parse_worker_allowlist(self._settings.subprocess_workers)
        except Exception as exc:  # noqa: BLE001 — operator 配置错误不阻断启动
            logger.warning("subprocess worker allowlist rejected: %s", exc)
            return
        for slot, script_path in allowlist.items():
            try:
                self._providers.register(
                    SubprocessWorkerProvider(
                        slot,
                        script_path,
                        packages=self._packages,
                        deadline_s=self._settings.subprocess_deadline_s,
                    )
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("subprocess provider %s not registered: %s", slot, exc)

    # ── 注册面（V3 §B：真实包的注册唯一入口）────────────────────────
    def register_model(
        self,
        descriptor: Any,
        *,
        owner_scope: Dict[str, str],
        package_bytes: Optional[bytes] = None,
        registered_by: str = "",
    ) -> dict[str, object]:
        """注册一个模型（真实包过 package_security 门 + 内容寻址落盘）。

        descriptor 接受 :class:`GeoModelDescriptor` 或其 JSON dict
        （工具面友好）；synthetic（无包）种子路径仍走 ``seeds.py``。
        """
        from app.lib.modelops.descriptor import GeoModelDescriptor
        from app.lib.modelops.package_security import (
            SINGLE_FILE_FORMAT_SUFFIXES,
            inspect_archive,
            inspect_model_file,
        )

        if not isinstance(descriptor, GeoModelDescriptor):
            descriptor = GeoModelDescriptor.model_validate(descriptor)
        package_report: Optional[dict[str, object]] = None
        if package_bytes is not None:
            single_suffix = SINGLE_FILE_FORMAT_SUFFIXES.get(descriptor.artifact_format)
            if single_suffix is not None:
                report = inspect_model_file(
                    package_bytes,
                    expected_checksum=descriptor.checksum,
                    allowed_suffix=single_suffix,
                )
            else:
                report = inspect_archive(package_bytes, expected_checksum=descriptor.checksum)
            package_report = report.as_dict()
            self._packages.persist(descriptor, package_bytes)
        record = self._registry.register(
            descriptor,
            owner_scope=owner_scope,
            registered_by=registered_by or "modelops.service.register_model",
            package_report=package_report,
            known_provider_refs=self._providers.has,
        )
        return {
            "model_id": record.descriptor.model_id,
            "model_version": record.descriptor.model_version,
            "checksum": record.descriptor.checksum,
            "owner_scope": dict(record.owner_scope),
            "package_stored": package_bytes is not None,
            "seq": record.seq,
        }

    def _wire_remote_providers(self) -> None:
        """operator allowlist 中的 endpoint → 每个注册一个 remote 实例。

        实例 id = ``remote@<endpoint>``；descriptor.provider_type 必须
        = remote_endpoint 且 provider_ref 指向本实例（C1 门照常生效）。
        """
        from app.services.modelops.providers.remote_client import (
            RemoteEndpointPolicy,
            RemoteInferenceProvider,
        )

        policy = RemoteEndpointPolicy(allowlist=tuple(self._settings.remote_allowlist))
        for endpoint in self._settings.remote_allowlist:
            try:
                self._providers.register(
                    RemoteInferenceProvider(endpoint, provider_id=f"remote@{endpoint}", policy=policy)
                )
            except Exception as exc:  # noqa: BLE001 — 非法 allowlist 条目不阻断启动
                logger.warning("remote provider for %s not registered: %s", endpoint, exc)

    # ── 查询面（Epic §N：list/inspect/estimate）─────────────────────
    def list_models(
        self,
        *,
        session_id: Optional[str] = None,
        project_id: Optional[str] = None,
        task_type: Optional[str] = None,
    ) -> List[dict[str, object]]:
        records = self._registry.list_models(
            session_id=session_id, project_id=project_id, task_type=task_type
        )
        return [
            {
                "model_id": r.descriptor.model_id,
                "model_version": r.descriptor.model_version,
                "task_types": list(r.descriptor.task_types),
                "provider_type": r.descriptor.provider_type,
                "checksum": r.descriptor.checksum[:12] + "…",
                "owner_scope": r.owner_scope,
                "license": r.descriptor.license,
            }
            for r in records
        ]

    def inspect_model(
        self,
        model_id: str,
        *,
        model_version: Optional[str] = None,
        session_id: Optional[str] = None,
        project_id: Optional[str] = None,
    ) -> dict[str, object]:
        record = self._registry.resolve(
            model_id, model_version,
            session_id=session_id, project_id=project_id,
        )
        d = record.descriptor
        caps = self._providers.get(d.provider_ref).capabilities()
        return {
            "descriptor": d.as_dict(),
            "provider_capabilities": caps.as_dict(),
            "owner_scope": record.owner_scope,
            "revision": record.revision,
            "package_report": record.package_report,
            # V3 §F：lineage 摘要（指标/评估/部署状态）。
            "lineage": {
                "deployment_state": self._lineage.deployment_state(d.model_id, d.model_version),
                "latest_metrics": self._lineage.latest_metrics(d.model_id, d.model_version),
                "event_count": len(self._lineage.load(d.model_id, d.model_version)),
            },
        }

    def check_compatibility(
        self,
        model_id: str,
        source_uri: str,
        *,
        session_id: Optional[str] = None,
        project_id: Optional[str] = None,
        allowed_roots: Optional[List[Path]] = None,
    ) -> dict[str, object]:
        self._gate_source_uri(source_uri, allowed_roots=self._scope_roots(session_id, project_id, allowed_roots))
        record = self._registry.resolve(
            model_id, None, session_id=session_id, project_id=project_id
        )
        profile = self._input_profile(source_uri)
        report = qualify(record.descriptor, profile)
        return {
            "model_id": record.descriptor.model_id,
            "input_profile": profile.as_dict(),
            "compatibility": report.as_dict(),
        }

    def estimate_resources(
        self,
        model_id: str,
        source_uri: str,
        *,
        session_id: Optional[str] = None,
        project_id: Optional[str] = None,
        allowed_roots: Optional[List[Path]] = None,
    ) -> dict[str, object]:
        self._gate_source_uri(source_uri, allowed_roots=self._scope_roots(session_id, project_id, allowed_roots))
        record = self._registry.resolve(
            model_id, None, session_id=session_id, project_id=project_id
        )
        d = record.descriptor
        provider = self._providers.get(d.provider_ref)
        caps = provider.capabilities()
        device_plan = resolve_device_plan(d, caps)
        estimate = provider.estimate_resources(d, batch=1, device=device_plan.device)
        with RasterReader.open(source_uri) as reader:
            meta = reader.metadata()
        # F303：资源估算只需要 tile 计数与 context 尺寸；先纯算术做
        # MAX_TILES_PER_RUN 同口径预算拦截，绝不物化全量 TileSpec。
        from app.lib.modelops.errors import PlanningError
        from app.lib.modelops.planning import DEFAULT_MAX_TILES, estimated_tile_count

        n_tiles = estimated_tile_count(d, raster_height=meta.height, raster_width=meta.width)
        if n_tiles > DEFAULT_MAX_TILES:
            raise PlanningError(
                f"tile plan needs {n_tiles} tiles > per-run cap {DEFAULT_MAX_TILES}; "
                "increase chip size / stride or tile the request externally",
                correction_hint="increase chip size / stride or estimate on a smaller raster",
            )
        ctx_w, ctx_h = d.spatial.context_size
        batch = batch_for_budget(
            chip_hw=(ctx_h, ctx_w),
            input_channels=d.input_bands,
            output_channels=len(d.class_schema.classes) + 1 if d.class_schema else 4,
            bytes_budget=max(1024, self._settings.vram_budget_bytes),
            max_batch=caps.max_batch,
            recommended_batch=estimate.recommended_batch,
        )
        return {
            "model_id": d.model_id,
            "device": device_plan.device,
            "batch": batch,
            "tiles": n_tiles,
            "estimated_vram_bytes": estimate.vram_bytes * batch,
            "estimated_host_ram_bytes": estimate.host_ram_bytes * batch,
            "externally_enforced": estimate.externally_enforced,
        }

    # ── 推理面 ──────────────────────────────────────────────────────
    def run_inference(
        self,
        request: InferenceRequest,
        *,
        progress: Optional[Callable[[InferenceProgress], None]] = None,
        cancel_key: Optional[str] = None,
        allowed_roots: Optional[List[Path]] = None,
    ) -> InferenceResult:
        # R1-M5：取消键 = 本次 run 的唯一键（run_id），绝不默认 model_id
        # （同模型并发跑会互相覆盖取消令牌）。
        import uuid as _uuid
        roots = self._scope_roots(request.owner_scope.get("session_id"), request.owner_scope.get("project_id"), allowed_roots)
        self._gate_source_uri(request.source_uri, allowed_roots=roots)
        if request.source_uri_b is not None:
            self._gate_source_uri(request.source_uri_b, allowed_roots=roots)

        key = cancel_key or _uuid.uuid4().hex[:16]
        request = _replace_request(request, run_key=key)
        token = self._register_cancel(run_key=key, owner_scope=request.owner_scope)
        try:
            return self._engine.run(request, cancel_token=token, progress=progress)
        finally:
            self._unregister_cancel(key, token)

    async def run_inference_async(
        self, request: InferenceRequest, *, progress: Optional[Callable[[InferenceProgress], None]] = None,
        cancel_key: Optional[str] = None,
        allowed_roots: Optional[List[Path]] = None,
    ) -> InferenceResult:
        import uuid as _uuid

        # SEC-06：LLM 工具面不再绕过 source-path 门 —— 服务层是所有调用者
        # （工具/HTTP/内部）的唯一入口，默认只放行 DATA_DIR 数据域。
        roots = self._scope_roots(request.owner_scope.get("session_id"), request.owner_scope.get("project_id"), allowed_roots)
        self._gate_source_uri(request.source_uri, allowed_roots=roots)
        if request.source_uri_b is not None:
            self._gate_source_uri(request.source_uri_b, allowed_roots=roots)
        key = cancel_key or _uuid.uuid4().hex[:16]
        request = _replace_request(request, run_key=key)
        token = self._register_cancel(run_key=key, owner_scope=request.owner_scope)
        try:
            return await asyncio.to_thread(
                self._engine.run, request, cancel_token=token, progress=progress
            )
        finally:
            self._unregister_cancel(key, token)

    def cancel(
        self,
        key: str,
        *,
        reason: str = "cancelled by caller",
        owner_scope: Optional[Dict[str, str]] = None,
    ) -> bool:
        with self._cancel_lock:
            entry = self._cancel_tokens.get(key)
        if entry is None:
            return False
        token, token_scope = entry
        # Review F246: a caller may only cancel its own owner-scoped run;
        # mismatched scopes behave exactly like an unknown key (no existence
        # oracle).
        if owner_scope is not None and dict(token_scope) != dict(owner_scope):
            return False
        return token.cancel(reason)

    def _register_cancel(
        self, *, run_key: str, owner_scope: Optional[Dict[str, str]] = None
    ) -> CancellationToken:
        token = CancellationToken(job_id=run_key)
        scope = dict(owner_scope or {})
        with self._cancel_lock:
            if run_key in self._cancel_tokens:
                raise ModelOpsError(
                    f"cancel key {run_key!r} already in flight "
                    "(pass a distinct cancel_key or omit it)"
                )
            self._cancel_tokens[run_key] = (token, scope)
        return token

    def _unregister_cancel(self, run_key: str, token: CancellationToken) -> None:
        with self._cancel_lock:
            entry = self._cancel_tokens.get(run_key)
            if entry is not None and entry[0] is token:
                self._cancel_tokens.pop(run_key, None)

    async def check_compatibility_async(self, model_id: str, source_uri: str, **kw: Any) -> dict[str, object]:
        """R2-M10：GDAL IO 不上事件循环。"""
        return await asyncio.to_thread(
            self.check_compatibility, model_id, source_uri, **kw
        )

    async def estimate_resources_async(self, model_id: str, source_uri: str, **kw: Any) -> dict[str, object]:
        """R2-M10：plan_tiles/reader 不上事件循环（C-1 同源守门）。"""
        return await asyncio.to_thread(
            self.estimate_resources, model_id, source_uri, **kw
        )

    # ── GeoPrompt artifact 编译（Platform 11）────────────────────────
    def _data_dir_roots(self) -> List[Path]:
        """HTTP 面 source gate 同口径：``settings.DATA_DIR``。"""
        from app.core.config import settings

        return [Path(settings.DATA_DIR).resolve()]

    def _default_allowed_roots(self) -> List[Path]:
        """DATA_DIR + ModelOps registry 数据域（artifact 引用根）。"""
        roots = self._data_dir_roots()
        registry = getattr(self._settings, "registry_dir", None)
        if registry:
            roots.append(Path(registry).resolve())
        return roots

    def _scope_roots(self, session_id: Optional[str], project_id: Optional[str],
                     allowed_roots: Optional[List[Path]]) -> List[Path]:
        if allowed_roots is not None:
            return allowed_roots
        from app.services.scoped_raster_paths import scoped_raster_roots

        roots = scoped_raster_roots(session_id=session_id, project_id=project_id)
        scope = {"session_id": session_id} if session_id else {"project_id": project_id}
        key = "_".join(f"{name}-{value}" for name, value in sorted(scope.items()))
        roots.append((self._settings.registry_dir / "outputs" / key).resolve())
        return roots

    @staticmethod
    def _gate_path(
        uri: str,
        *,
        what: str,
        roots: Optional[List[Path]],
        error_cls: type,
    ) -> str:
        """解析后的本地路径必须落在非空授权 roots 之一；空 roots 拒绝。"""
        if not roots:
            raise error_cls(f"{what} requires nonempty authorized roots")
        if uri.startswith("/vsi") or "://" in uri:
            raise error_cls(f"{what} must be a local file in the owner scope")
        p = Path(uri)
        try:
            resolved = p.resolve()
        except OSError as exc:
            raise error_cls(f"{what} path {uri!r} could not be resolved") from exc
        for root in roots:
            try:
                resolved.relative_to(Path(root).resolve())
                return uri
            except ValueError:
                continue
        raise error_cls(
            f"{what} must resolve inside the platform data directory",
            correction_hint="copy the raster into the platform data directory, "
            "or use a trusted in-process call with explicit allowed_roots",
        )

    def _gate_source_uri(
        self, source_uri: str, *, allowed_roots: Optional[List[Path]] = None
    ) -> str:
        roots = (
            allowed_roots
            if allowed_roots is not None
            else self._data_dir_roots()
        )
        return self._gate_path(
            str(source_uri), what="source_uri", roots=roots, error_cls=ModelOpsError
        )

    def compile_geo_prompt(
        self,
        artifact_payload: dict[str, object],
        source_uri: str,
        *,
        mask_root: Optional[Path] = None,
        allowed_roots: Optional[List[Path]] = None,
    ) -> dict[str, object]:
        """GeoPrompt artifact → 运行时 PromptSpec + 审计。

        IO 全部有界 + fail-closed：mask sidecar 内容寻址（sha256 校验后
        才读）、reference-layer 满幅读取前先做像素上限检查；相对 mask
        路径必须显式提供 ``mask_root``（绝不静默按 CWD 解析）。
        ``allowed_roots``（SEC-06）：未提供时默认 = ``settings.DATA_DIR``
        （``source_uri``）与 DATA_DIR+registry（``mask_ref.path`` /
        ``reference_layer.uri``）—— 工具面与 HTTP 面同一道门，模型控制的
        越界绝对路径 typed 拒绝；显式传入则两者都以传入根为准（受信进程内
        调用者的豁免口，``[]`` = 关闭门，历史语义）。
        返回 ``{"artifact_id", "audit", "prompt"}``（prompt 含数组先验，
        仅进程内消费）。
        """
        from app.lib.data.fingerprints import sha256_of_file
        from app.lib.modelops.errors import PromptArtifactError
        from app.lib.modelops.geo_prompt import (
            MAX_COMPILED_MASK_PIXELS,
            GeoPromptArtifact,
            compile_prompt,
        )

        artifact = GeoPromptArtifact.from_payload(artifact_payload)
        if allowed_roots is None:
            from app.core.runtime_context import current_runtime_context
            context = current_runtime_context()
            allowed_roots = self._scope_roots(getattr(context, "session_id", None), getattr(context, "project_id", None), None)
        source_roots = allowed_roots
        ref_roots = allowed_roots
        source_uri = self._gate_path(
            source_uri, what="source_uri", roots=source_roots,
            error_cls=PromptArtifactError,
        )
        with RasterReader.open(source_uri) as reader:
            meta = reader.metadata()
            transform = reader.dataset.transform

        def _gate_ref_path(uri: str, *, what: str) -> str:
            return self._gate_path(
                uri, what=what, roots=ref_roots, error_cls=PromptArtifactError
            )

        def _read_full_band(uri: str, band: int, *, what: str):
            gated = _gate_ref_path(uri, what=what)
            with RasterReader.open(gated) as r:
                m = r.metadata()
                if m.width * m.height > MAX_COMPILED_MASK_PIXELS:
                    raise PromptArtifactError(
                        f"{what} exceeds pixel cap {MAX_COMPILED_MASK_PIXELS} "
                        f"({m.width}x{m.height})"
                    )
                return r.read_window((0, 0, m.width, m.height), bands=[band])

        def mask_loader(path: str, band: int):
            p = Path(path)
            if not p.is_absolute():
                if mask_root is None:
                    raise PromptArtifactError(
                        f"relative mask path {path!r} requires mask_root",
                        correction_hint="pass mask_root or an absolute sidecar path",
                    )
                p = Path(mask_root) / p
            gated = _gate_ref_path(str(p), what="mask sidecar")
            # review fix：不回显实际 digest 前缀（HTTP 面的 sha256 oracle）。
            try:
                digest = sha256_of_file(gated)
            except OSError as exc:
                raise PromptArtifactError(
                    f"mask sidecar {gated!r} could not be read"
                ) from exc
            if artifact.mask_ref is not None and digest != artifact.mask_ref.sha256:
                raise PromptArtifactError(
                    "mask sidecar content does not match the declared digest",
                    correction_hint="re-export the sidecar and update the "
                    "artifact digest",
                )
            return _read_full_band(gated, band, what="mask sidecar")

        compiled = compile_prompt(
            artifact,
            transform=transform,
            raster_crs=meta.crs,
            raster_height=meta.height,
            raster_width=meta.width,
            mask_loader=mask_loader if artifact.mask_ref is not None else None,
            reference_reader=(
                lambda uri, band: _read_full_band(uri, band, what="reference layer")
            )
            if artifact.reference_layer is not None
            else None,
        )
        return {
            "artifact_id": artifact.artifact_id,
            "audit": compiled.audit.as_dict(),
            "prompt": compiled.prompt,
        }

    def run_prompt_refine(
        self,
        model_id: str,
        source_uri: str,
        candidates_path: str,
        candidate_index: int,
        *,
        session_id: Optional[str] = None,
        project_id: Optional[str] = None,
        allowed_roots: Optional[List[Path]] = None,
    ) -> Tuple[Any, dict[str, object]]:
        """候选精化（WP-C/G）：选定候选栅格化为内容寻址 mask sidecar →
        先验 artifact → 重新推理。

        返回 ``(InferenceResult, refined_from_meta)``。refine 是显式二次
        提交——不修改原 run；sidecar 落在 registry_dir/prompt_refs（内容
        寻址命名，可审计）。
        """
        import hashlib as _hashlib
        import json as _json
        import os as _os
        import uuid as _uuid

        import numpy as np
        import rasterio
        from rasterio import features as _features
        from shapely.geometry import shape as _shape

        from app.lib.data.fingerprints import sha256_of_file
        from app.lib.geo_raster.reader import RasterReader
        from app.lib.modelops.errors import ModelOpsError
        from app.lib.modelops.geo_prompt import MAX_COMPILED_MASK_PIXELS
        from app.services.modelops.engine import InferenceRequest

        # SEC-06：refine 也走同一道 source-path 门（工具面的 source_uri 由
        # 模型控制，不能被当任意本地栅格读取器）。
        roots = self._scope_roots(session_id, project_id, allowed_roots)
        source_uri = self._gate_source_uri(source_uri, allowed_roots=roots)
        candidates_path = self._gate_path(candidates_path, what="candidates_path", roots=roots, error_cls=ModelOpsError)
        cand_path = Path(candidates_path)
        if not cand_path.exists():
            raise ModelOpsError(
                f"prompt candidates artifact not found: {candidates_path!r}",
                correction_hint="re-run with return_candidates=True first",
            )
        if cand_path.stat().st_size > 16 * 1024 * 1024:
            raise ModelOpsError("prompt candidates exceed 16MiB JSON budget")
        try:
            features = _json.loads(
                cand_path.read_text(encoding="utf-8")
            ).get("features", [])
        except (ValueError, OSError) as exc:
            raise ModelOpsError(
                f"candidates artifact is not readable JSON: {exc}"
            ) from exc
        chosen = []
        for f in features:
            if (f.get("properties") or {}).get("candidate") != int(candidate_index):
                continue
            geometry = f.get("geometry")
            if geometry is None:
                raise ModelOpsError(
                    "candidates artifact contains a feature without geometry",
                    correction_hint="re-run the producing inference",
                )
            try:
                chosen.append(_shape(geometry))
            except (TypeError, ValueError) as exc:
                raise ModelOpsError(
                    f"candidate geometry is not valid GeoJSON: {exc}"
                ) from exc
        if not chosen:
            available = sorted(
                {(f.get("properties") or {}).get("candidate") for f in features}
            )
            raise ModelOpsError(
                f"candidate {candidate_index} not present (available: {available})",
                correction_hint="pick one of the available candidate indexes",
            )
        uri = source_uri
        with RasterReader.open(uri) as reader:
            meta = reader.metadata()
            transform = reader.dataset.transform
        if meta.width * meta.height > MAX_COMPILED_MASK_PIXELS:
            # review fix：refine 栅格化与其他先验物化路径同上限。
            raise ModelOpsError(
                f"refine rasterization exceeds pixel cap "
                f"{MAX_COMPILED_MASK_PIXELS} ({meta.width}x{meta.height})"
            )
        try:
            mask = _features.rasterize(
                ((geom, 1) for geom in chosen),
                out_shape=(meta.height, meta.width),
                transform=transform,
                fill=0,
                dtype="uint8",
            ).astype(bool)
        except (ValueError, TypeError) as exc:
            raise ModelOpsError(
                f"candidate rasterization failed: {exc}"
            ) from exc
        if not mask.any():
            raise ModelOpsError(
                "chosen candidate rasterizes to an empty mask on this grid",
                correction_hint="candidate/source grid mismatch — rerun the "
                "original inference on this source",
            )
        scope_key = "_".join(f"{key}-{value}" for key, value in sorted(normalize_scope(session_id=session_id, project_id=project_id).items()))
        ref_dir = self._settings.registry_dir / "outputs" / scope_key / "prompt_refs"
        ref_dir.mkdir(parents=True, exist_ok=True)
        # review fix：sidecar 以**掩膜内容**寻址（同内容重 refine 复用同一
        # 文件——prompt_refs 不随 run 数线性增长）。但掩膜字节只覆盖几何
        # 形状：两个不同源栅格（不同 CRS/transform/尺寸）可产出相同掩膜字节，
        # 此时复用前者 sidecar 会把错误的 georef 带给后者 → refine 结果静默
        # 错位。故网格身份（CRS + transform + 尺寸）一并进摘要。
        grid_digest = _hashlib.sha256(
            f"{meta.crs}|{tuple(meta.transform or [])}|{meta.width}x{meta.height}"
            .encode("utf-8")
        ).hexdigest()
        mask_digest = _hashlib.sha256(
            np.ascontiguousarray(mask).tobytes()
        ).hexdigest()
        sidecar = ref_dir / f"refine-{mask_digest[:16]}-{grid_digest[:16]}-c{int(candidate_index)}.tif"
        if not sidecar.exists():
            # 原子发布：先写同目录 tmp 再 os.replace —— 并发 refine 的读者
            # 绝不会读到半写的最终 sidecar（否则 sha256 不符/掩膜损坏）。
            tmp_sidecar = sidecar.with_name(
                f"{sidecar.name}.tmp.{_os.getpid()}.{_uuid.uuid4().hex[:8]}"
            )
            try:
                with rasterio.open(
                    tmp_sidecar, "w", driver="GTiff", width=meta.width, height=meta.height,
                    count=1, dtype="uint8", crs=meta.crs, transform=transform,
                ) as dst:
                    dst.write(mask.astype("uint8"), 1)
                _os.replace(tmp_sidecar, sidecar)
            finally:
                tmp_sidecar.unlink(missing_ok=True)
        payload = {
            "mask_ref": {
                "path": str(sidecar),
                "sha256": sha256_of_file(str(sidecar)),
                "band": 1,
            }
        }
        compiled = self.compile_geo_prompt(payload, uri, allowed_roots=roots)
        scope = normalize_scope(session_id=session_id, project_id=project_id)
        result = self.run_inference(InferenceRequest(
            model_id=model_id,
            source_uri=uri,
            owner_scope=scope,
            prompt=compiled["prompt"],
            prompt_artifact_id=compiled["artifact_id"],
            prompt_audit=compiled["audit"],
        ), allowed_roots=roots)
        return result, {
            "candidate": int(candidate_index),
            "source_run_candidates": str(cand_path),
            "prior_pixels": int(mask.sum()),
            "sidecar": str(sidecar),
        }

    # ── 评估 / 复用 / provenance ────────────────────────────────────
    def evaluate(self, request: EvaluationRequest, *, allowed_roots: Optional[List[Path]] = None) -> dict[str, object]:
        self._gate_eval_paths(request, allowed_roots=allowed_roots)
        report = self._evaluation.evaluate(request)
        self._record_eval_lineage(request.model_id, request.model_version, report)
        return report

    def evaluate_drift(self, request: DriftEvaluationRequest, *, allowed_roots: Optional[List[Path]] = None) -> dict[str, object]:
        """漂移评估（V3 §G）+ 自动 lineage 记录（model_id 提供时）。"""
        self._gate_eval_paths(request, allowed_roots=allowed_roots)
        report = self._evaluation.evaluate_drift(request)
        self._record_eval_lineage(request.model_id, request.model_version, report)
        return report

    def _record_eval_lineage(
        self,
        model_id: Optional[str],
        model_version: Optional[str],
        report: dict[str, object],
    ) -> None:
        if not model_id or not model_version:
            return
        try:
            metrics_summary = {
                k: report.get(k)
                for k in ("metrics", "miou", "agreement_miou",
                          "class_distribution_psi", "confidence_psi", "boundary")
                if report.get(k) is not None
            }
            self._lineage.append(
                model_id, model_version,
                event_type="evaluation",
                payload={
                    "evaluation_data_object_id": (report.get("artifact") or {}).get("data_object_id"),
                    "metrics_summary": metrics_summary,
                },
                actor="modelops.evaluation",
            )
        except Exception as exc:  # noqa: BLE001 — lineage 记录失败不毁评估
            logger.warning("evaluation lineage append failed: %s", exc)

    def _gate_eval_paths(
        self, request: Any, *, allowed_roots: Optional[List[Path]] = None
    ) -> None:
        """评估族输入栅格的路径门（SEC-06）：与推理族 ``_gate_source_uri``
        同一道门 —— ``predictions_path`` / ``references_path`` / 可选
        ``confidence_path`` / ``regions_path`` 全部解析后必须落在
        ``settings.DATA_DIR``（或受信调用者显式 ``allowed_roots``），
        模型控制的路径不能被当任意本地栅格读取器。
        """
        roots = self._scope_roots(request.owner_scope.get("session_id"), request.owner_scope.get("project_id"), allowed_roots)
        if request.output_dir is not None:
            target = Path(request.output_dir).resolve()
            if not any(target.is_relative_to(Path(root).resolve()) for root in roots):
                raise ModelOpsError("evaluation output_dir escapes owner roots")
        for attr in ("predictions_path", "references_path", "baseline_path", "current_path",
                     "confidence_path", "regions_path", "baseline_confidence_path", "current_confidence_path"):
            uri = getattr(request, attr, None)
            if uri is None:
                continue
            self._gate_path(str(uri), what=attr, roots=roots, error_cls=ModelOpsError)

    async def evaluate_async(
        self, request: EvaluationRequest, *, allowed_roots: Optional[List[Path]] = None
    ) -> dict[str, object]:
        # SEC-06：LLM 工具面不再绕过 source-path 门 —— 服务层是所有调用者
        # （工具/HTTP/内部）的唯一入口，默认只放行 DATA_DIR 数据域。
        self._gate_eval_paths(request, allowed_roots=allowed_roots)
        return await asyncio.to_thread(self.evaluate, request, allowed_roots=allowed_roots)

    async def evaluate_drift_async(self, request: DriftEvaluationRequest) -> dict[str, object]:
        return await asyncio.to_thread(self.evaluate_drift, request)

    def compare_results(
        self,
        manifest_a: dict[str, object],
        manifest_b: dict[str, object],
    ) -> dict[str, object]:
        """两个推理 manifest 的差异对比（模型/参数/性能/复用身份）。"""
        def side(manifest: dict[str, object]) -> dict[str, object]:
            perf = manifest.get("performance") or {}
            return {
                "model": (manifest.get("model") or {}).get("model_id"),
                "model_version": (manifest.get("model") or {}).get("model_version"),
                "checksum": str((manifest.get("model") or {}).get("checksum") or "")[:12],
                "provider": (manifest.get("provider") or {}).get("provider_ref"),
                "device": (manifest.get("device_plan") or {}).get("device"),
                "batch": (manifest.get("device_plan") or {}).get("batch"),
                "miou": None,
                "pixels_per_s": perf.get("pixels_per_s"),
                "tiles_per_s": perf.get("tiles_per_s"),
                "bytes_read": perf.get("bytes_read"),
                "cache": {"hits": perf.get("cache_hits"), "misses": perf.get("cache_misses")},
            }

        a, b = side(manifest_a), side(manifest_b)
        differences = {k: {"a": a.get(k), "b": b.get(k)} for k in a if a.get(k) != b.get(k)}
        return {"a": a, "b": b, "differences": differences}

    def inspect_provenance(
        self,
        manifest: dict[str, object],
        *,
        section: Optional[str] = None,
    ) -> dict[str, object]:
        """manifest 检视（section = model|provider|input|preprocess|tile_plan|
        postprocess|performance|outputs；默认全部——已 redact）。"""
        if section:
            if section not in manifest:
                raise ModelOpsError(f"manifest has no section {section!r}")
            return {section: manifest[section]}
        return manifest

    def reuse_stats(self, *, owner_scope: Dict[str, str]) -> dict[str, object]:
        return self._reuse.stats(owner_scope=owner_scope)

    # ── embedding cache 观测/失效（Platform 11）──────────────────────
    def embedding_cache_stats(self) -> dict[str, object]:
        """cache 状态（entries/bytes/hits/misses/evictions/digest_failures）。"""
        if self._embed_cache is None:
            return {"enabled": False}
        return {"enabled": True, **self._embed_cache.stats()}

    # ── 语义类映射（Platform 11 / WP-E）─────────────────────────────
    def semantic_encoder_caps(self) -> dict[str, object]:
        """文本 encoder 能力（None = 未接线，语义面 typed 拒绝）。"""
        caps = self._semantic_map.encoder_caps
        return {"wired": caps is not None, **(caps.as_dict() if caps else {})}

    def register_semantic_classes(
        self, class_names: List[str], *, replace: bool = False
    ) -> dict[str, object]:
        """注册类别原型（无 encoder = MultimodalUnsupported，不伪装）。"""
        return self._semantic_map.register(class_names, replace=replace)

    def new_semantic_class_map(self) -> Any:
        """Review F8: a fresh per-call class map sharing the wired encoder.

        Tools must not mutate the process-global ``_semantic_map`` across an
        await (concurrent sessions would see each other's classes).
        """
        from app.lib.modelops.multimodal import SemanticClassMap

        return SemanticClassMap(self._semantic_map._encoder)

    def semantic_zero_shot(
        self, embedding: List[float], *, top_k: int = 1
    ) -> dict[str, object]:
        """chip embedding → 类别原型余弦排序（typed 拒绝缺席路径）。"""
        return self._semantic_map.map_embedding(embedding, top_k=top_k)

    def invalidate_embedding_cache(
        self,
        *,
        model_id: Optional[str] = None,
        asset_sha: Optional[str] = None,
    ) -> int:
        """部分失效（模型升级 model_id / 资产变更 asset_sha）；返回清除条数。"""
        if self._embed_cache is None:
            return 0
        if not model_id and not asset_sha:
            raise ModelOpsError(
                "invalidate_embedding_cache requires model_id or asset_sha",
                correction_hint="pass the upgraded model id or the changed asset sha",
            )
        return self._embed_cache.invalidate(model_id=model_id, asset_sha=asset_sha)

    # ── internals ───────────────────────────────────────────────────
    @staticmethod
    def _input_profile(source_uri: str) -> InputProfile:
        with RasterReader.open(source_uri) as reader:
            meta = reader.metadata()
            try:
                mask = reader.read_mask(
                    (0, 0, min(meta.width, 256), min(meta.height, 256))
                )
                nodata_ratio = float((mask == 0).sum()) / float(max(1, mask.size))
            except Exception:  # noqa: BLE001 — 采样失败 = 未知
                nodata_ratio = 0.0
        # #1208：复用引擎的米/像素口径（R1-C3）—— 地理 CRS（度）返回 0=未知，
        # 不参与分辨率判定。此前独立实现把度/像素当米，check_compatibility 与
        # run_inference 对同一输入会给出互相矛盾的分辨率结论。
        m_per_px = InferenceEngine._meters_per_pixel(meta)
        return InputProfile(
            width=meta.width,
            height=meta.height,
            band_count=meta.count,
            dtype=meta.dtype,
            crs=meta.crs,
            m_per_px=m_per_px,
            nodata=meta.nodata,
            nodata_ratio=nodata_ratio,
        )


def _replace_request(request: InferenceRequest, *, run_key: str) -> InferenceRequest:
    """frozen dataclass 的 run_key 注入（取消键 = run_id 的唯一通道）。"""
    from dataclasses import replace

    return replace(request, run_key=run_key)


_SERVICE: Optional[ModelOpsService] = None
_SERVICE_LOCK = threading.Lock()


def get_modelops_service(settings: Optional[ModelOpsSettings] = None) -> ModelOpsService:
    global _SERVICE
    if _SERVICE is None:
        with _SERVICE_LOCK:
            if _SERVICE is None:
                _SERVICE = ModelOpsService(settings)
    return _SERVICE


def reset_modelops_service() -> None:
    """测试钩子（进程单例复位）。"""
    global _SERVICE
    with _SERVICE_LOCK:
        _SERVICE = None
