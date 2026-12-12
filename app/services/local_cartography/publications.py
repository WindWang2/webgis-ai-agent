"""年鉴发布版本指针与回滚（ADR-0340 WP5/WP6）。

发布（WP5）：批量出图 job 完成 + 图集审批流（ADR-0338，draft → review →
approved → published）走完后，``publish_from_batch`` 建 ``YearbookPublication``
版本行（product = batch job 派生 ``yb-{job_id}``，version 递增）。**双门禁**
：

1. 审批面 —— ``atlas_approvals`` 行已 ``published``（QA 第 1–8 门在 atlas
   publish 动作已由 ``qa_gates_ok`` 判过）；
2. 年鉴面 —— ``result_summary.qa`` 8 门全 True + ``yearbook_qa.passed``
   （此处复核同一证据面：approval published 是前置，但发布版本指针的
   证据必须**同源复核**，不信任跨表状态）。

回滚（WP6，**revert 语义**，照 lakehouse ``rollback_branch`` 先例）：
「回滚到上一发布版本」= 上一发布版本（version 序次高、status=published）
的快照内容建**新** version 行（append-only，历史不删不显式撤销），
``rollback_of`` 指向被回滚到的版本行（血缘），``is_current`` 指针翻转；
无上一发布版本 → typed 409 ``yearbook_rollback_no_previous``。

审计：``publish`` / ``rollback`` 动作全入 ``yearbook_publication_events``
（append-only，actor / from_version / to_version / detail 入账）。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.yearbook_publication import (
    YearbookPublication,
    YearbookPublicationEvent,
)
from app.services.atlas_batch.approvals import QA_GATE_FIELDS

#: 发布快照产品版本。
SNAPSHOT_VERSION = "yearbook_publication_snapshot.v1"

_MAX_DETAIL = 2000


class YearbookPublicationError(Exception):
    """typed 发布/回滚错误（路由映射：NOT_FOUND→404，非法/并发→409，证据→422）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def product_key_for_job(job_id: int) -> str:
    """batch job → 稳定产品键（同 job 的多次发布/回滚共享版本族）。"""
    return f"yb-{int(job_id)}"


def list_versions(
    db: Session, *, product_id: str
) -> List[YearbookPublication]:
    """产品版本族（version 升序 —— 时间线可重放）。"""
    return list(
        db.execute(
            select(YearbookPublication)
            .where(YearbookPublication.product_id == product_id)
            .order_by(YearbookPublication.version.asc())
        ).scalars().all()
    )


def get_publication(
    db: Session, publication_id: str
) -> Optional[YearbookPublication]:
    return db.execute(
        select(YearbookPublication).where(YearbookPublication.id == publication_id)
    ).scalar_one_or_none()


def list_events(
    db: Session, *, product_id: str
) -> List[YearbookPublicationEvent]:
    return list(
        db.execute(
            select(YearbookPublicationEvent)
            .where(YearbookPublicationEvent.product_id == product_id)
            .order_by(YearbookPublicationEvent.created_at.asc(),
                      YearbookPublicationEvent.id.asc())
        ).scalars().all()
    )


def _snapshot_from_result(
    job_id: int,
    result_summary: Any,
) -> Dict[str, Any]:
    """job result → 冻结发布快照（map 清单 + QA 摘要；发布后不可变）。"""
    summary = result_summary if isinstance(result_summary, dict) else {}
    maps = []
    for m in summary.get("maps") or []:
        if not isinstance(m, dict) or m.get("status") != "ok":
            continue
        maps.append({
            "map_id": m.get("map_id"),
            "region": m.get("region"),
            "indicator": m.get("indicator"),
            "template": m.get("template"),
            "artifact": m.get("artifact"),
            "download_url": m.get("download_url"),
            "passed": ((m.get("qa") or {}).get("passed")
                       if isinstance(m.get("qa"), dict) else None),
        })
    index = summary.get("index") if isinstance(summary.get("index"), dict) else {}
    return {
        "snapshot_version": SNAPSHOT_VERSION,
        "batch_job_id": int(job_id),
        "template": summary.get("template"),
        "maps": maps,
        "index": {
            "artifact": index.get("artifact"),
            "download_url": index.get("download_url"),
        },
        "qa": {
            # 门字段 = approval.QA_GATE_FIELDS 权威词表（单一事实源零漂移）。
            "gates": {k: summary["qa"].get(k)
                      for k in QA_GATE_FIELDS
                      if isinstance(summary.get("qa"), dict)},
            "passed": summary.get("qa", {}).get("passed")
            if isinstance(summary.get("qa"), dict) else None,
            "yearbook_qa_passed": (summary.get("yearbook_qa") or {}).get("passed")
            if isinstance(summary.get("yearbook_qa"), dict) else None,
        },
    }


def publish_from_batch(
    db: Session,
    *,
    job_id: int,
    result_summary: Any,
    actor: str,
    approval_status: Optional[str],
    project_id: Optional[str] = None,
    session_id: Optional[str] = None,
    owner_token: Optional[str] = None,
    title: str = "",
    detail: str = "",
) -> Tuple[YearbookPublication, YearbookPublicationEvent]:
    """批量出图 → 发布版本行（**双门禁**：审批 published + 年鉴 QA 全过）。

    返回 (版本行, 事件)；typed 拒绝：``yearbook_publish_not_approved``
    （审批面）/ ``yearbook_publish_qa_failed``（年鉴面）/ 幂等键 =
    (product, snapshot 内容不变 → 仍落新版本行？)——同一 job 的重复发布
    是**新版本**（显式动作显式入账，不静默复用）。
    """
    if approval_status != "published":
        raise YearbookPublicationError(
            "yearbook_publish_not_approved",
            f"审批状态 {approval_status!r} ≠ published（先走 ADR-0338 审批流）")
    summary = result_summary if isinstance(result_summary, dict) else {}
    yearbook_qa = (summary.get("yearbook_qa")
                   if isinstance(summary.get("yearbook_qa"), dict) else {})
    from app.services.atlas_batch.approvals import qa_gates_ok

    gates_ok, failed = qa_gates_ok(summary)
    if not gates_ok or yearbook_qa.get("passed") is not True:
        raise YearbookPublicationError(
            "yearbook_publish_qa_failed",
            "发布门禁未全通过: "
            + ", ".join(failed[:8])
            + ("; yearbook_qa 未全过" if yearbook_qa.get("passed") is not True else ""))
    product_id = product_key_for_job(job_id)
    family = list_versions(db, product_id=product_id)
    version = (family[-1].version + 1) if family else 1
    now = _utcnow()
    row = YearbookPublication(
        product_id=product_id,
        version=version,
        is_current=True,
        batch_job_id=int(job_id),
        title=str(title or summary.get("template") or f"年鉴批量出图 #{job_id}")[:300],
        status="published",
        snapshot=_snapshot_from_result(job_id, summary),
        rollback_of=None,
        published_by=str(actor or ""),
        published_at=now,
        project_id=project_id,
        session_id=session_id,
        owner_token=owner_token,
        created_at=now,
        updated_at=now,
    )
    if family:
        for old in family:
            old.is_current = False
    db.add(row)
    try:
        db.flush()
    except IntegrityError as ex:  # 并发同产品同版本撞 uq：typed 409
        db.rollback()
        raise YearbookPublicationError(
            "yearbook_publication_version_conflict",
            f"product {product_id} version {version} 并发冲突"
            "（另一请求已发布同版本）") from ex
    event = YearbookPublicationEvent(
        product_id=product_id,
        publication_id=row.id,
        action="publish",
        actor=str(actor or ""),
        from_version=family[-1].version if family else None,
        to_version=version,
        detail=str(detail or f"batch_job={job_id}")[:_MAX_DETAIL],
        created_at=now,
    )
    db.add(event)
    db.commit()
    db.refresh(row)
    return row, event


def rollback_publication(
    db: Session,
    *,
    publication_id: str,
    actor: str,
    detail: str = "",
) -> Tuple[YearbookPublication, YearbookPublicationEvent]:
    """回滚当前发布版本到上一发布版本（revert 建新行；typed 409 面见码）。

    - ``yearbook_publication_not_found`` → 404；
    - ``yearbook_rollback_not_current``：目标不是当前发布版本（is_current）；
    - ``yearbook_rollback_no_previous``：无上一发布版本（首版不可回滚）。
    """
    row = get_publication(db, publication_id)
    if row is None:
        raise YearbookPublicationError(
            "yearbook_publication_not_found",
            f"publication {publication_id} 不存在")
    if row.status != "published" or not row.is_current:
        raise YearbookPublicationError(
            "yearbook_rollback_not_current",
            f"publication {publication_id} 非当前发布版本"
            f"（status={row.status}, is_current={row.is_current}）")
    previous = db.execute(
        select(YearbookPublication)
        .where(
            YearbookPublication.product_id == row.product_id,
            YearbookPublication.version < row.version,
            YearbookPublication.status == "published",
        )
        .order_by(YearbookPublication.version.desc())
        .limit(1)
    ).scalar_one_or_none()
    if previous is None:
        raise YearbookPublicationError(
            "yearbook_rollback_no_previous",
            f"product {row.product_id} 无上一发布版本（首版不可回滚）")
    now = _utcnow()
    new_row = YearbookPublication(
        product_id=row.product_id,
        version=row.version + 1,
        is_current=True,
        batch_job_id=previous.batch_job_id,
        title=previous.title,
        status="published",
        snapshot=previous.snapshot,
        rollback_of=previous.id,
        published_by=str(actor or ""),
        published_at=now,
        project_id=row.project_id,
        session_id=row.session_id,
        owner_token=row.owner_token,
        created_at=now,
        updated_at=now,
    )
    row.is_current = False
    db.add(new_row)
    try:
        db.flush()
    except IntegrityError as ex:  # 并发回滚撞同版本：typed 409
        db.rollback()
        raise YearbookPublicationError(
            "yearbook_publication_version_conflict",
            f"product {row.product_id} version {row.version + 1} 并发冲突"
            "（另一请求已回滚产生同版本）") from ex
    event = YearbookPublicationEvent(
        product_id=row.product_id,
        publication_id=new_row.id,
        action="rollback",
        actor=str(actor or ""),
        from_version=row.version,
        to_version=new_row.version,
        detail=str(detail or f"rollback_to_version={previous.version}")[:_MAX_DETAIL],
        created_at=now,
    )
    db.add(event)
    db.commit()
    db.refresh(new_row)
    return new_row, event


__all__ = [
    "SNAPSHOT_VERSION",
    "YearbookPublicationError",
    "get_publication",
    "list_events",
    "list_versions",
    "product_key_for_job",
    "publish_from_batch",
    "rollback_publication",
]
