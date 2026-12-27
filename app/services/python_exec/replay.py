"""运行回放（ADR-0358 WP4）—— 历史运行 → 只读草稿（不建行、不执行）。

诚实口径：
- **script_path 运行**：工作区是脚本原文的权威（模型「代码不落库」），
  草稿读工作区文件带入全文；读取带字节帽（超帽诚实缺席，不冒充原文）；
  读取后按原始字节重算 sha256 与行上 ``code_sha256`` 比对 —— 工作区脚本
  已漂移时以 ``code_source="workspace_script_drifted"`` 如实披露
  （与执行面指纹复核同口径，回放面不冒充「原脚本」）；脚本文件是硬链接
  （内容属于工作区外的另一个文件名，F01 止血）→ ``code_available=false`` +
  ``code_source="workspace_script_hardlink"``，绝不带回原文；
- **inline 运行**：原文从未落库（隐私口径，``python_exec_run.py``）——
  草稿 ``code_available=false`` + ``code_source="inline_unretained"``，
  不伪造代码；
- 不自动执行：端点只返回草稿投影，运行由用户确认后经既有 ``POST /runs``
  提交，并以 ``replay_of`` 参数回指标来源运行（服务端校验后落
  ``replay_of_run_id``）。
"""
from __future__ import annotations

import hashlib
import logging
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from app.models.python_exec_run import PythonExecRun

logger = logging.getLogger(__name__)

_INLINE_LABEL = "<inline>"

#: 草稿代码字节帽（与响应模型 ``code`` 的 256KiB 上限一致；超帽诚实缺席）。
_MAX_DRAFT_CODE_BYTES = 256 * 1024


def _workspace_script_path(row: PythonExecRun) -> Optional[str]:
    """行 → 工作区脚本相对路径（inline 返回 None）。

    ``script_label`` 存 save_as 或 script_path（≤300 截断）或
    ``"<inline>"``；非 inline 标签即工作区路径候选（与
    ``_script_fingerprint`` 同一读取口径）。
    """
    label = str(row.script_label or "").strip()
    if not label or label == _INLINE_LABEL:
        return None
    return label


def build_replay_draft(row: PythonExecRun) -> dict[str, object]:
    """运行行 → 回放草稿投影（只读；调用方负责会话归属守卫）。"""
    script_path = _workspace_script_path(row)
    code: Optional[str] = None
    code_available = False
    if script_path is None:
        code_source = "inline_unretained"
    else:
        try:
            from app.services.python_exec.workspace import (
                ensure_workspace,
                is_multi_link_file,
                read_single_link_bytes,
                resolve_workspace_path,
            )

            ws_root = ensure_workspace(str(row.session_id))
            script_file = resolve_workspace_path(
                ws_root, script_path, allow_internal=False)
            if not script_file.is_file():
                code_source = "workspace_script_missing"
            elif is_multi_link_file(script_file):
                # F01 止血：硬链接脚本的内容属于工作区外的另一个文件名 —— 诚实
                # 缺席，绝不带回原文。
                code_source = "workspace_script_hardlink"
            elif script_file.stat().st_size > _MAX_DRAFT_CODE_BYTES:
                # 超帽：诚实缺席（不截断冒充原文）。
                code_source = "workspace_script_too_large"
            else:
                # F315：read_single_link_bytes 内强制出生时间（非外来移入）+ 单链接检查
                raw = read_single_link_bytes(script_file, workspace_root=ws_root)
                if raw is None:
                    # lstat 与 open 之间被换成硬链接 —— 打开后的 fstat 复核命中。
                    code_source = "workspace_script_hardlink"
                else:
                    code = raw.decode("utf-8", errors="replace")
                    code_available = True
                    # 指纹漂移披露（review P2-3）：与执行面复核同口径 —— 行上
                    # 指纹非空且与当前文件原始字节不一致 → drifted。
                    recorded_sha = str(getattr(row, "code_sha256", "") or "")
                    fresh_sha = hashlib.sha256(raw).hexdigest()
                    code_source = (
                        "workspace_script"
                        if not recorded_sha or fresh_sha == recorded_sha
                        else "workspace_script_drifted"
                    )
        except Exception:  # noqa: BLE001 — 草稿是增值面，读取失败诚实缺席不 500
            logger.warning(
                "[python_exec_replay] workspace script unreadable run=%s path=%s",
                row.id, script_path, exc_info=True,
            )
            code_source = "workspace_script_unreadable"
    refs: list[object] = row.input_refs if isinstance(row.input_refs, list) else []
    requirements: list[str] = (
        [str(r) for r in row.env_requirements]
        if isinstance(row.env_requirements, list) else []
    )
    return {
        "source_run_id": str(row.id),
        "session_id": str(row.session_id),
        "code": code,
        "code_available": code_available,
        "code_source": code_source,
        "script_path": script_path,
        "input_refs": [str(r) for r in refs],
        "env_requirements": requirements,
        "replay_of": str(row.id),
        "source_status": str(row.status),
        "source_script_label": str(row.script_label or "<inline>"),
        "source_sha256": str(row.code_sha256 or ""),
    }
