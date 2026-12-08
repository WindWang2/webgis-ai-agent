"""ref payload 共享取回（singleflight）——从 session_data_redis.py 拆出。

god-module 退场拆分（GOAL-20261206-P1 WP7e）：per-key 去重管理器与共享
GET+parse 入口。session_data_redis re-export 保持既有导入路径不变。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.services.session_data_redis import RedisSessionStore

# 单例初始化必须落在本模块：`global` 语句绑定的是本模块命名空间，
# 拆分时该行留在 session_data_redis.py 会导致本函数冷调用 NameError
#（test_issue_1626_session_infra_residual 实测红，2026-12-07 修复）。
_ref_fetch_flight = None

def _get_ref_fetch_flight():
    """惰性单例：ref payload GET+parse 的 per-key 去重管理器。"""
    global _ref_fetch_flight
    if _ref_fetch_flight is None:
        from app.services.mvt import SingleFlightManager

        _ref_fetch_flight = SingleFlightManager(max_inflight=128)
    return _ref_fetch_flight


def _reset_ref_fetch_flight_for_tests() -> None:
    """仅供测试使用：清空 singleflight 单例。"""
    global _ref_fetch_flight
    _ref_fetch_flight = None


async def ref_fetch_shared(store: "RedisSessionStore", session_id: str,
                           ref_id: str, data_key: str):
    """一次 (session, ref) 的 Redis GET + parse，per-key singleflight 去重。

    返回 ``(parsed, raw_len, fetch_epoch)``（epoch 在飞行体内捕获，见
    ``_fetch_shared_payload``）；非 JSON payload 返回 ``(raw_str, None,
    fetch_epoch)``（照原样返回、不入缓存，与既有语义一致）；键不存在返回
    ``None``。共享构建失败（leader 异常传播给等待者）时降级为直接重取一次
    —— 崩溃不传染，重复计算有界。
    """
    flight = _get_ref_fetch_flight()
    key = ("ref_payload", session_id, ref_id)
    try:
        return await flight.run(
            key, lambda: store._fetch_shared_payload(session_id, ref_id, data_key)
        )
    except Exception:  # noqa: BLE001 - leader 崩溃/共享失败 → 诚实降级直接重取
        return await store._fetch_shared_payload(session_id, ref_id, data_key)
