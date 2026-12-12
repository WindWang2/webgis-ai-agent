"""年鉴发布版本指针与回滚（ADR-0340 WP5/WP6）服务级测试。

Oracle：审批流接入（publish 双门禁 = 审批 published + 年鉴 QA 全过）与
回滚审计测试通过 —— revert 建新版本行、rollback_of 血缘、事件入账、
无上一版 typed 409、非当前版本 409。
"""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from app.models.yearbook_publication import (
    YearbookPublication,
    YearbookPublicationEvent,
)
from app.services.local_cartography.publications import (
    YearbookPublicationError,
    list_events,
    list_versions,
    product_key_for_job,
    publish_from_batch,
    rollback_publication,
)


@pytest.fixture()
def pub_db(tmp_path):
    from sqlalchemy.orm import sessionmaker

    from app.core.database import Base

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'pub.db'}")
    factory = sessionmaker(bind=engine)
    Base.metadata.create_all(
        engine,
        tables=[YearbookPublication.__table__, YearbookPublicationEvent.__table__])
    yield factory
    engine.dispose()


def _good_result(template: str = "share", maps: int = 2) -> dict:
    return {
        "status": "completed",
        "template": template,
        "maps": [{
            "map_id": f"map-{i:03d}", "region": "成都市",
            "indicator": "地区生产总值(亿元)", "template": template,
            "status": "ok", "artifact": f"yearbook-1-map-{i:03d}.svg",
            "download_url": f"/api/v1/export/download/yearbook-1-map-{i:03d}.svg",
            "qa": {"map_id": f"map-{i:03d}", "template": template,
                   "passed": True, "issues": []},
        } for i in range(maps)],
        "qa": {
            "ordering_ok": True, "classification_consistent": True,
            "comparability_disclosed": True, "index_page_present": True,
            "sheet_grid_complete": True, "label_overrides_consistent": True,
            "preflight_passed": True, "page_count_match": True,
            "passed": True, "page_count_expected": maps,
            "page_count_rendered": maps,
        },
        "yearbook_qa": {"report_version": "yearbook_qa_report.v1",
                        "passed": True, "maps": [],
                        "summary": {"total_maps": maps}},
        "index": {"artifact": "yearbook-1-index.json",
                  "download_url": "/api/v1/export/download/yearbook-1-index.json"},
        "artifacts": {"index": "yearbook-1-index.json", "svg_count": maps},
    }


def test_product_key_is_stable_per_job():
    assert product_key_for_job(7) == "yb-7"


def test_publish_requires_approval_published(pub_db):
    with pub_db() as db:
        with pytest.raises(YearbookPublicationError) as excinfo:
            publish_from_batch(
                db, job_id=1, result_summary=_good_result(),
                actor="u1", approval_status="approved")
        assert excinfo.value.code == "yearbook_publish_not_approved"


def test_publish_requires_qa_gates_passed(pub_db):
    bad = _good_result()
    bad["qa"]["sheet_grid_complete"] = False
    bad["qa"]["passed"] = False
    with pub_db() as db:
        with pytest.raises(YearbookPublicationError) as excinfo:
            publish_from_batch(
                db, job_id=1, result_summary=bad,
                actor="u1", approval_status="published")
        assert excinfo.value.code == "yearbook_publish_qa_failed"
    # yearbook_qa 未全过同样 422
    bad2 = _good_result()
    bad2["yearbook_qa"]["passed"] = False
    with pub_db() as db:
        with pytest.raises(YearbookPublicationError) as excinfo:
            publish_from_batch(
                db, job_id=1, result_summary=bad2,
                actor="u1", approval_status="published")
        assert excinfo.value.code == "yearbook_publish_qa_failed"


def test_publish_happy_path_creates_version_and_event(pub_db):
    with pub_db() as db:
        row, event = publish_from_batch(
            db, job_id=1, result_summary=_good_result(),
            actor="u1", approval_status="published",
            project_id="p1", session_id="sess-1",
            title="成都专题图集")
        assert row.product_id == "yb-1"
        assert row.version == 1 and row.is_current
        assert row.status == "published" and row.rollback_of is None
        assert row.snapshot["snapshot_version"] == "yearbook_publication_snapshot.v1"
        assert len(row.snapshot["maps"]) == 2
        assert event.action == "publish" and event.to_version == 1
        assert event.actor == "u1"
        events = list_events(db, product_id="yb-1")
        assert [e.action for e in events] == ["publish"]


def test_republish_same_job_creates_next_version(pub_db):
    with pub_db() as db:
        publish_from_batch(db, job_id=1, result_summary=_good_result(),
                           actor="u1", approval_status="published")
        row2, event2 = publish_from_batch(
            db, job_id=1, result_summary=_good_result(maps=3),
            actor="u2", approval_status="published")
        assert row2.version == 2 and row2.is_current
        assert event2.from_version == 1 and event2.to_version == 2
        family = list_versions(db, product_id="yb-1")
        assert [r.is_current for r in family] == [False, True]


def test_rollback_creates_revert_version_with_lineage(pub_db):
    with pub_db() as db:
        v1, _ = publish_from_batch(db, job_id=1,
                                   result_summary=_good_result(maps=1),
                                   actor="u1", approval_status="published")
        v2, _ = publish_from_batch(db, job_id=1,
                                   result_summary=_good_result(maps=3),
                                   actor="u1", approval_status="published")
        v3, event = rollback_publication(db, publication_id=v2.id, actor="u9")
        # revert：v3 内容 = v1 快照（上一发布版本），历史只增不减
        assert v3.version == 3 and v3.is_current
        assert v3.rollback_of == v1.id
        assert v3.snapshot["maps"][0]["map_id"] == "map-000"
        assert len(v3.snapshot["maps"]) == 1  # v1 的 1 图内容
        assert v2.is_current is False and v2.status == "published"  # 历史保留
        assert event.action == "rollback"
        assert event.from_version == 2 and event.to_version == 3
        assert event.actor == "u9"
        assert "rollback_to_version=1" in event.detail
        events = list_events(db, product_id="yb-1")
        assert [e.action for e in events] == ["publish", "publish", "rollback"]


def test_rollback_first_version_typed_rejected(pub_db):
    with pub_db() as db:
        v1, _ = publish_from_batch(db, job_id=1,
                                   result_summary=_good_result(),
                                   actor="u1", approval_status="published")
        with pytest.raises(YearbookPublicationError) as excinfo:
            rollback_publication(db, publication_id=v1.id, actor="u9")
        assert excinfo.value.code == "yearbook_rollback_no_previous"


def test_rollback_of_non_current_typed_rejected(pub_db):
    with pub_db() as db:
        publish_from_batch(db, job_id=1, result_summary=_good_result(),
                           actor="u1", approval_status="published")
        v2, _ = publish_from_batch(db, job_id=1,
                                   result_summary=_good_result(maps=3),
                                   actor="u1", approval_status="published")
        family = list_versions(db, product_id="yb-1")
        stale = family[0]  # v1 已非当前
        assert v2.is_current and not stale.is_current
        with pytest.raises(YearbookPublicationError) as excinfo:
            rollback_publication(db, publication_id=stale.id, actor="u9")
        assert excinfo.value.code == "yearbook_rollback_not_current"


def test_rollback_unknown_publication_not_found(pub_db):
    with pub_db() as db:
        with pytest.raises(YearbookPublicationError) as excinfo:
            rollback_publication(db, publication_id="missing", actor="u9")
        assert excinfo.value.code == "yearbook_publication_not_found"


def test_double_rollback_walks_version_chain(pub_db):
    """v2 回滚建 v3（=v1 内容）；v3 再回滚 → v4（=v2 内容，按版本序）。"""
    with pub_db() as db:
        publish_from_batch(db, job_id=1, result_summary=_good_result(maps=1),
                           actor="u1", approval_status="published")
        v2, _ = publish_from_batch(db, job_id=1,
                                   result_summary=_good_result(maps=3),
                                   actor="u1", approval_status="published")
        v3, _ = rollback_publication(db, publication_id=v2.id, actor="u9")
        v4, event = rollback_publication(db, publication_id=v3.id, actor="u9")
        assert v4.version == 4 and v4.rollback_of == v2.id
        assert len(v4.snapshot["maps"]) == 3  # v2 内容
        assert event.from_version == 3 and event.to_version == 4


def test_publish_concurrent_version_conflict_typed_409(pub_db, monkeypatch):
    """并发同产品发布撞 (product_id, version) 唯一键 → typed conflict
    （review P2-4：不再让 IntegrityError 裸奔 500）。

    竞态窗口用「过期读」模拟：并发赢家在版本计算（family 读）之后、
    flush 之前落行 —— 单会话里等价于 list_versions 返回不含赢家的
    陈旧快照，flush 照样撞真实唯一键。
    """
    from datetime import datetime, timezone

    import app.services.local_cartography.publications as pub_mod

    with pub_db() as db:
        row, _ = publish_from_batch(
            db, job_id=1, result_summary=_good_result(),
            actor="u1", approval_status="published")
        assert row.version == 1
        # 并发赢家抢先落 version=2（publish 将计算出的下一版本）。
        now = datetime.now(timezone.utc)
        db.add(YearbookPublication(
            id="pub-ghost", product_id="yb-1", version=2,
            is_current=False, batch_job_id=1, title="并发赢家",
            status="published", snapshot={}, rollback_of=None,
            published_by="u2", published_at=now,
            created_at=now, updated_at=now))
        db.commit()
        # 过期读：版本计算只看到 v1（并发赢家尚不可见）。
        monkeypatch.setattr(
            pub_mod, "list_versions",
            lambda db, *, product_id: [row])
        with pytest.raises(YearbookPublicationError) as ei:
            publish_from_batch(
                db, job_id=1, result_summary=_good_result(),
                actor="u1", approval_status="published")
        assert ei.value.code == "yearbook_publication_version_conflict"
        # 会话已回滚干净：家族仍是两行，is_current 未被破坏。
        family = list_versions(db, product_id="yb-1")
        assert sorted(v.version for v in family) == [1, 2]


def test_rollback_concurrent_version_conflict_typed_409(pub_db):
    """回滚建新行撞并发同版本 → typed conflict（同 P2-4 语义）。"""
    from datetime import datetime, timezone

    with pub_db() as db:
        row1, _ = publish_from_batch(
            db, job_id=1, result_summary=_good_result(),
            actor="u1", approval_status="published")
        row2, _ = publish_from_batch(
            db, job_id=1, result_summary=_good_result(),
            actor="u1", approval_status="published", title="v2")
        assert (row1.version, row2.version) == (1, 2)
        # 并发赢家抢注 version=3（rollback 将计算 2+1=3）。
        now = datetime.now(timezone.utc)
        db.add(YearbookPublication(
            id="pub-ghost3", product_id="yb-1", version=3,
            is_current=False, batch_job_id=1, title="并发赢家",
            status="published", snapshot={}, rollback_of=None,
            published_by="u2", published_at=now,
            created_at=now, updated_at=now))
        db.commit()
        with pytest.raises(YearbookPublicationError) as ei:
            rollback_publication(
                db, publication_id=row2.id, actor="u1",
                detail="回滚到 v1")
        assert ei.value.code == "yearbook_publication_version_conflict"
