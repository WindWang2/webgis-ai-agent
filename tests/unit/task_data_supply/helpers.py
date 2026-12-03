"""Real session-ref fixtures for task supply execution tests."""
from __future__ import annotations

from typing import Any, Optional

from app.services.session_data_protocol import get_session_store


async def seed_feature_ref(
    session_id: str,
    *,
    features: Optional[list[dict[str, Any]]] = None,
) -> str:
    """Materialize a small real SessionStore ref and return its cursor id."""
    return await get_session_store().store(
        session_id,
        {"type": "FeatureCollection", "features": features or []},
        prefix="data",
    )
