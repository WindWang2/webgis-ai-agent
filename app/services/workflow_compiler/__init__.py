"""Session → Workflow 草稿编译器（ADR-0317）。

编译是「计划不是执行」：只读会话轨迹（turn journal 成功事实 + assistant
消息的 tool_calls 参数），确定性投影为既有 ``WorkflowCreate`` 面，再以
workflow_runtime 的 estimate / plan_feasibility 产出预估与校验。
不建第二调度器，不改 workflow_runtime 执行语义。
"""
from app.services.workflow_compiler.from_session import (
    CompiledCall,
    CompileTrace,
    EmptyTraceError,
    ProjectNotWritableError,
    SessionCompileResult,
    build_steps,
    compile_fingerprint,
    compile_session_to_workflow,
    dedupe_consecutive,
    estimate_payload,
    extract_successful_calls,
)

__all__ = [
    "CompiledCall",
    "CompileTrace",
    "EmptyTraceError",
    "ProjectNotWritableError",
    "SessionCompileResult",
    "build_steps",
    "compile_fingerprint",
    "compile_session_to_workflow",
    "dedupe_consecutive",
    "estimate_payload",
    "extract_successful_calls",
]
