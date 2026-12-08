"""System Config API - 管理 LLM 和 Skills 的运行时配置

⚠️ 安全：本路由的所有端点要求 admin 角色（Depends(require_admin)）。
审计 S29：之前仅 Depends(get_current_user) —— 这只验证 JWT 合法性，
不验证角色；任何登录用户（包括通过公开注册的）都能改 LLM 配置（把
流量重定向到攻击者日志端点窃取所有 prompt）或上传 Python 技能文件
（写盘 + importlib.exec_module 等同 RCE）。
"""
import logging
import asyncio
import os
import time
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File

import httpx

from app.api.routes.chat import get_engine, get_registry
from app.tools.skills import load_skills
from app.core.auth import require_admin
from app.core.config import settings
from app.schemas.config_schema import (
    LLMConfig,
    LLMConfigRequest,
    LLMConfigResponse,
    LLMConfigUpdateResponse,
    LLMTestRequest,
    LLMTestResponse,
    RagTestRequest,
    RagTestResponse,
    RefreshSkillsResponse,
    SkillListItem,
    SkillUploadResponse,
    SkillsListResponse,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/config", tags=["配置管理"])


def _write_new_file(path: str, content: bytes) -> None:
    """原子创建新文件（O_CREAT|O_EXCL）。

    ``Path.exists()`` 检查与 ``write_bytes`` 之间无原子性：两个同名技能上传
    并发时都能通过 409 守卫。用独占创建把「已存在」判定交给内核，输家
    拿到 :class:`FileExistsError`。
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise


def _validate_or_reject_skill_code(code: str) -> None:
    """Validate skill code via AST deny-list. Raises HTTPException on failure.

    If the validator module cannot be imported, the upload is REJECTED (not skipped)
    to prevent unvalidated code execution.
    """
    try:
        from app.tools.skills import _validate_skill_code  # type: ignore
    except ImportError:
        raise HTTPException(
            status_code=500,
            detail="安全校验模块不可用，拒绝上传以防止未校验代码执行",
        )
    validation_errors = _validate_skill_code(code)
    if validation_errors:
        raise HTTPException(
            status_code=400,
            detail=f"技能代码未通过安全检查: {'; '.join(validation_errors)}",
        )

# 允许的技能文件扩展名
_ALLOWED_SKILL_EXTS = {".py", ".md"}

# audit4 #1005: 连通性测试去抖缓存（key -> 上次成功时刻的 monotonic 时间）
_LLM_TEST_CACHE: dict[str, float] = {}

@router.get("/llm", response_model=LLMConfigResponse)
async def get_llm_config(_user: dict = Depends(require_admin)) -> LLMConfigResponse:
    """获取当前 LLM 配置（admin only）"""
    return LLMConfigResponse(**get_engine().get_config())

@router.post("/llm", response_model=LLMConfigUpdateResponse)
async def update_llm_config(
    req: LLMConfigRequest,
    _user: dict = Depends(require_admin),
) -> LLMConfigUpdateResponse:
    """更新 LLM 配置（admin only）"""
    if _user.get("org_id") not in (None, ""):
        raise HTTPException(
            status_code=403,
            detail="org admins cannot change the process-global LLM config",
        )
    if settings.is_production():
        raise HTTPException(status_code=403, detail="生产配置请通过部署环境统一更新，避免多实例配置不一致")
    # SEC-04: 启动时的 _validate_no_ssrf 只在进程启动跑一次；运行时改 base_url
    # 时必须重新校验，否则 admin (或被接管账号) 可把 LLM 流量重定向到内网 /
    # 云元数据端点 (SSRF)。复用 config.py 的同一份校验逻辑。
    if req.base_url:
        try:
            await asyncio.to_thread(settings._validate_no_ssrf, req.base_url, field="base_url")
        except ValueError as e:
            logger.warning(f"base_url SSRF validation failed: {e}")
            raise HTTPException(status_code=400, detail="base_url 校验失败: 不允许使用该 URL")
    get_engine().update_config(
        base_url=req.base_url,
        model=req.model,
        api_key=req.api_key,
        use_prompt_caching=req.use_prompt_caching
    )
    # ADR-0288（W08，#2061）：Pi 子进程在 spawn 时快照 LLM 配置 —— 更新后
    # 按配置代漂移在 turn 边界换代 worker（在飞 turn 不切半套，跑完换）。
    # 期望/生效分开披露；换代失败留给 lazy respawn 兜底，绝不如实报成功。
    recycled = 0
    deferred = 0
    try:
        from app.agent_pi_bridge import get_bridge_pool

        # 只扫已存在的 worker（不主动 spawn）；无池 = Pi 尚未启动 —— 下次
        # spawn 自然用新配置，无需换代。
        pool = get_bridge_pool()
        for bridge in (list(pool.bridges) if pool is not None else []):
            if await bridge.recycle_if_config_stale():
                recycled += 1
            elif bridge.config_generation_stale():
                deferred += 1  # 在飞 turn 延迟换代（新 turn 用新代）
    except Exception:  # noqa: BLE001 — 换代是尽力而为，更新本身已生效
        logger.warning("[config/llm] Pi worker recycle sweep failed", exc_info=True)
    expected_gen = ""
    try:
        from app.services.chat.model_config import config_generation

        expected_gen = config_generation()
    except Exception:  # noqa: BLE001
        expected_gen = ""
    return LLMConfigUpdateResponse(
        status="ok",
        config=LLMConfig(**get_engine().get_config()),
        expected_generation=expected_gen or None,
        pi_workers_recycled=recycled,
        pi_workers_deferred=deferred,
    )


def _provider_error_detail(err: httpx.HTTPError) -> str:
    """Return stable actionable status without upstream response bodies or URLs."""
    if isinstance(err, httpx.HTTPStatusError):
        return f"上游返回 HTTP {err.response.status_code}，请检查模型与凭证配置"
    return "网络连接失败，请检查服务地址与网络"



@router.post("/llm/test", response_model=LLMTestResponse)
async def test_llm_config(
    req: LLMTestRequest,
    _user: dict = Depends(require_admin),
) -> LLMTestResponse:
    """LLM 连通性测试（admin only，#390）。

    向 provider 发一次最小补全请求，验证 base_url + api_key + model
    组合真实可用。字段缺省时回退到引擎当前生效的配置（前端测试按钮
    不携带 apiKey —— 真实 key 由服务端持有）。本端点不持久化任何配置。

    失败返回 502 + 错误详情（不再有"永远成功"的假测试）；base_url
    先过 SSRF 校验（与 POST /llm 同一套逻辑）。
    """
    engine = get_engine()
    base_url = (req.base_url or engine.base_url or "").rstrip("/")
    model = req.model or engine.model
    from urllib.parse import urlsplit

    if req.base_url and req.api_key is None:
        def origin(value: str) -> tuple[str, str | None, int]:
            parsed = urlsplit(value)
            return (parsed.scheme.lower(), parsed.hostname, parsed.port or
                    (443 if parsed.scheme.lower() == "https" else 80))

        try:
            changed_origin = origin(base_url) != origin(engine.base_url or "")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="无效的服务端点 URL") from exc
        if changed_origin:
            raise HTTPException(status_code=400, detail="测试不同服务端点时必须显式提供 API Key")
    api_key = req.api_key if req.api_key is not None else engine.api_key

    if not base_url or not model:
        raise HTTPException(status_code=400, detail="base_url 与 model 不能为空")
    if not api_key:
        raise HTTPException(status_code=400, detail="API Key 未配置，无法测试连通性")
    try:
        await asyncio.to_thread(settings._validate_no_ssrf, base_url, field="base_url")
    except ValueError as e:
        logger.warning(f"base_url SSRF validation failed: {e}")
        raise HTTPException(status_code=400, detail="base_url 校验失败: 不允许使用该 URL")

    try:
        from app.services.chat.llm_client import LLMConfig, test_llm_connection
        cfg = LLMConfig(base_url=base_url, model=model, api_key=api_key)
        # audit4 #1005: 同配置 60s 去抖 —— 连通性测试是幂等小调用，反复点击
        # 此前每次都全额计费。
        cache_key = f"{base_url}|{model}|{hash(api_key or '')}"
        now = time.monotonic()
        hit = _LLM_TEST_CACHE.get(cache_key)
        if hit is not None and now - hit < 60.0:
            return LLMTestResponse(status="ok", detail=f"连接成功: {model}（60s 内已验证，复用缓存结果）")
        await test_llm_connection(cfg)
        _LLM_TEST_CACHE[cache_key] = now
        if len(_LLM_TEST_CACHE) > 32:
            oldest = min(_LLM_TEST_CACHE, key=_LLM_TEST_CACHE.get)
            _LLM_TEST_CACHE.pop(oldest, None)
    except httpx.HTTPError as e:
        logger.warning(f"LLM connectivity test failed: {e}")
        raise HTTPException(status_code=502, detail=f"连接失败: {_provider_error_detail(e)}")
    except Exception:
        logger.exception("LLM connectivity test failed unexpectedly")
        raise HTTPException(status_code=502, detail="连接测试失败，请检查服务配置或稍后重试")

    return LLMTestResponse(status="ok", detail=f"连接成功: {model}")


async def _check_rag_store() -> str:
    """校验后端实际使用的知识库存储（当前为内置本地 FAISS 向量库）。

    返回就绪描述；任何一步失败抛异常，由调用方转成 502 + 错误详情。
    """
    from app.services import rag_service
    from app.services.rag.faiss_store import INDEX_DIR

    def probe() -> str:
        os.makedirs(INDEX_DIR, exist_ok=True)
        if not os.access(INDEX_DIR, os.W_OK):
            raise RuntimeError(f"向量库目录不可写: {INDEX_DIR}")
        metadata = rag_service._default_store.load_metadata()
        chunks = len(metadata.get("chunks", [])) if isinstance(metadata, dict) else 0
        return f"内置本地向量库（FAISS）就绪，已索引 {chunks} 个分块"

    return await asyncio.to_thread(probe)


@router.post("/rag/test", response_model=RagTestResponse)
async def test_rag_config(
    req: RagTestRequest,
    _user: dict = Depends(require_admin),
) -> RagTestResponse:
    """知识库连通性测试（admin only，#390）。

    当前后端检索使用内置本地 FAISS 向量库（无外部向量数据库依赖），
    因此本端点校验该存储的真实健康状态（目录可写 + 元数据可读）。
    请求中的 address/collection 仅作展示，后端当前不使用；响应返回
    store 类型供前端如实展示。
    """
    try:
        detail = await _check_rag_store()
    except Exception as e:
        logger.warning(f"RAG store health check failed: {e}")
        raise HTTPException(status_code=502, detail=f"知识库不可用: {e}")
    return RagTestResponse(status="ok", store="local-faiss", detail=detail)

@router.get("/skills", response_model=SkillsListResponse)
async def list_skills(_user: dict = Depends(require_admin)) -> SkillsListResponse:
    """列出当前已加载的技能（.py + .md）"""
    skills_dir = "app/skills"
    if not os.path.exists(skills_dir):
        return SkillsListResponse(skills=[])

    skills = []
    for filename in os.listdir(skills_dir):
        if filename.startswith("__"):
            continue
        filepath = os.path.join(skills_dir, filename)
        if filename.endswith(".py"):
            skills.append(SkillListItem(
                name=filename,
                type="python",
                size=os.path.getsize(filepath)
            ))
        elif filename.endswith(".md"):
            skills.append(SkillListItem(
                name=filename,
                type="workflow",
                size=os.path.getsize(filepath)
            ))
    return SkillsListResponse(skills=skills)

@router.post("/skills/upload", response_model=SkillUploadResponse)
async def upload_skill(
    file: UploadFile = File(...),
    _user: dict = Depends(require_admin),
) -> SkillUploadResponse:
    """上传并热加载技能脚本（admin only）

    SECURITY: 写入 .py 后会被 importlib.exec_module 执行 → 等同于 RCE。
    严格鉴权 + 文件名清洗 + 扩展名白名单 + AST 校验。
    """
    if settings.is_production() or not settings.ALLOW_RUNTIME_SKILL_UPLOAD:
        raise HTTPException(status_code=403, detail="运行时技能上传已关闭；请通过审核后的镜像发布技能")
    if _user.get("org_id") not in (None, ""):
        raise HTTPException(status_code=403, detail="org admins cannot upload process-executed skills")
    skills_dir = "app/skills"
    if not os.path.exists(skills_dir):
        os.makedirs(skills_dir)

    # —— 文件名清洗：剥离任何路径分隔符与 .. ——
    raw_name = file.filename or ""
    safe_name = Path(raw_name).name  # 取最末段
    if not safe_name or safe_name.startswith("."):
        raise HTTPException(status_code=400, detail="非法文件名")

    ext = Path(safe_name).suffix.lower()
    if ext not in _ALLOWED_SKILL_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"仅允许 {sorted(_ALLOWED_SKILL_EXTS)} 扩展名",
        )

    # SEC-F6 同款：先读 cap+1 字节，超限在整段缓冲进内存之前拒绝 ——
    # 无上限的 file.read() 让直连（绕过 nginx 100M 限制）的大 body 直接
    # OOM API 进程。技能是 .py/.md 纯文本，2MB 已远超合理脚本尺寸。
    _MAX_SKILL_UPLOAD_BYTES = 2 * 1024 * 1024
    content = await file.read(_MAX_SKILL_UPLOAD_BYTES + 1)
    if len(content) > _MAX_SKILL_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="技能文件大小超过限制 2MB")

    # 解析 skills.md (如果是 MD 文件)
    # security F-24：非法 UTF-8 → 422（此前未捕获 UnicodeDecodeError → 500）
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=422, detail="技能文件必须是 UTF-8 文本") from None

    if ext == ".md":
        import re
        code_blocks = re.findall(r"```python\n([\s\S]*?)```", text)
        if not code_blocks:
            raise HTTPException(status_code=400, detail="No python code block found in MD file")
        # 仅取第一个代码块生成 .py
        py_filename = Path(safe_name).stem + ".py"
        code_to_write = code_blocks[0]
        file_path = os.path.join(skills_dir, py_filename)
    else:
        code_to_write = text
        file_path = os.path.join(skills_dir, safe_name)

    # security F-24：保留名（__init__.py 等 dunder 文件）不可被上传覆盖
    if os.path.basename(file_path).startswith("__"):
        raise HTTPException(status_code=400, detail="保留文件名不可上传")

    # —— AST 沙箱校验：复用 create_new_skill 的 deny-list ——
    _validate_or_reject_skill_code(code_to_write)

    # 最终路径必须落在 skills_dir 之内（防御 symlink/绝对路径残留）
    resolved = Path(file_path).resolve()
    skills_root = Path(skills_dir).resolve()
    if skills_root not in resolved.parents and resolved != skills_root:
        raise HTTPException(status_code=400, detail="路径越界")
    if resolved.exists():
        raise HTTPException(status_code=409, detail="禁止覆盖已安装的技能")

    if ext == ".md":
        data = code_to_write.encode("utf-8")
    else:
        data = content
    try:
        await asyncio.to_thread(_write_new_file, file_path, data)
    except FileExistsError:
        raise HTTPException(status_code=409, detail="禁止覆盖已安装的技能") from None

    # audit ISSUE-011（#1337）：admin 上传即「批准」—— 把 .py 的 sha256 登记
    # 进 skills-lock.json runtime_skills，之后 load_skills 才放行该文件。
    # agent 通道（create_new_skill）无此动作 → 产出留在 quarantine。
    if file_path.endswith(".py"):
        from app.tools.skills import approve_runtime_skill

        if not await asyncio.to_thread(approve_runtime_skill, os.path.basename(file_path), file_path, skills_dir):
            await asyncio.to_thread(Path(file_path).unlink, missing_ok=True)
            raise HTTPException(status_code=503, detail="技能完整性锁不可写，技能未获批准")

    # 重新加载（能力代际：先取 before —— load_skills 内部会做 anchored 刷新）
    try:
        from app.services.chat.pi_tool_spec import current_registry_generation

        _gen_before = current_registry_generation()
    except Exception:  # noqa: BLE001 — 观测面绝不阻断
        _gen_before = ""
    await asyncio.to_thread(load_skills, get_registry(), skills_dir)
    try:
        from app.services.chat.pi_capability_epoch import refresh_evidence

        _epoch_evidence = refresh_evidence(_gen_before, current_registry_generation())
    except Exception:  # noqa: BLE001 — 观测面绝不阻断
        _epoch_evidence = None
    # Issue #399: 显式 RCE 警示 —— 该文件将在主进程内被 importlib.exec_module
    # 执行（等同 RCE）。AST deny-list 只是防御纵深，不是安全边界；记录上传者
    # 便于审计追溯。
    logger.warning(
        "Skill uploaded by %s: %s — executes in-process via exec_module "
        "(RCE-equivalent if malicious; deny-list is defense-in-depth only)",
        # #759: 依赖返回形如 {user_id, role, org_id, user: User} —— 此前读
        # username/sub 两个不存在的键，审计行永远是 "unknown"。
        _user.get("user_id")
        or getattr(_user.get("user"), "username", None)
        or "unknown",
        os.path.basename(file_path),
    )
    return SkillUploadResponse(
        status="ok",
        filename=os.path.basename(file_path),
        security="warning: skill code executes in-process via importlib.exec_module "
        "(RCE-equivalent if malicious); AST deny-list is defense-in-depth, "
        "not a sandbox",
        capability_epoch=_epoch_evidence,
    )

@router.post("/skills/refresh", response_model=RefreshSkillsResponse)
async def refresh_skills(_user: dict = Depends(require_admin)) -> RefreshSkillsResponse:
    if settings.is_production():
        raise HTTPException(status_code=403, detail="生产技能请通过审核后的镜像统一发布")
    """手动触发技能刷新（admin only）"""
    try:
        from app.services.chat.pi_tool_spec import current_registry_generation

        _gen_before = current_registry_generation()
    except Exception:  # noqa: BLE001 — 观测面绝不阻断
        _gen_before = ""
    await asyncio.to_thread(load_skills, get_registry())
    try:
        from app.services.chat.pi_capability_epoch import refresh_evidence

        _epoch_evidence = refresh_evidence(_gen_before, current_registry_generation())
    except Exception:  # noqa: BLE001 — 观测面绝不阻断
        _epoch_evidence = None
    return RefreshSkillsResponse(status="ok", capability_epoch=_epoch_evidence)
