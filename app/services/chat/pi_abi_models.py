"""Pi 工具回调 ABI 的请求 / 应答 / 错误类型（owned by bridge, not pi_tools route）。

原先定义在 :mod:`app.agent_pi_bridge`。拆成不依赖桥接本体的叶子模块，是为了
让应答整形类的辅助模块（``pi_dispatch_responses`` 等）不必 import 桥接
（防环）。桥接模块原样重导出：既有的 ``from app.agent_pi_bridge import
PiToolRequest`` 与 ``except PiRpcError`` 全部不变。
"""
from typing import Any, Optional

from pydantic import BaseModel


class PiToolRequest(BaseModel):
    """Request from Pi extension to execute a GIS tool."""
    toolCallId: str
    name: str
    arguments: dict[str, object] = {}
    sessionId: Optional[str] = None
    turnToken: Optional[str] = None
    # Set only by the authenticated HTTP adapter after token verification.
    # The extension never supplies this field as routing authority.
    verifiedTurnId: Optional[str] = None
    # ADR-0224 fingerprint echo：dump v3 的 per-tool ``spec.fingerprint``
    # 原样回传（缺席 = master 兼容不校验；值非权限——权限仍是 secret +
    # token + live-turn；无 surfaceFingerprint 字段，面级指纹为 receipt
    # 私有值）。完整语义见 pi_bridge_surface_gate 模块 docstring。
    toolFingerprint: Optional[str] = None


class PiToolResponse(BaseModel):
    """Response from tool execution back to Pi extension."""
    toolCallId: str
    content: list[dict[str, object]]
    details: Any = None
    isError: bool = False


class PiRpcError(Exception):
    """Error from Pi RPC."""
    pass


class PiVendorReportedError(PiRpcError):
    """The vendor process is alive and answered this RPC with ``success:false``.

    Distinguishes a vendor-side rejection from host-side transport/process
    failures (both still surface as plain :class:`PiRpcError`). Every existing
    ``except PiRpcError`` handler keeps working unchanged.
    """


class PiTurnContextUnavailable(PiRpcError):
    """A verified callback has no matching local turn caller authority."""
