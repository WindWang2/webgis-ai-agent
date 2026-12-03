"""Independent task-supply worker process used by WP06 restart evidence tests.

This is a real process boundary, but it deliberately avoids a Celery broker: the
process invokes the registered durable task body directly against shared SQLite
and a shared Redis-protocol SessionStore.  The only controlled seam is the
fetch/adapter boundary; MaterializationService and ref readback remain real.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db-path", required=True)
    parser.add_argument("--redis-url", required=True)
    parser.add_argument("--job-id", required=True, type=int)
    parser.add_argument("--marker", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--started")
    parser.add_argument("--gate")
    parser.add_argument("--crash-point", default="")
    args = parser.parse_args()

    os.environ["USE_REDIS"] = "true"
    os.environ["REDIS_URL"] = args.redis_url
    os.environ["DATABASE_URL"] = f"sqlite:///{args.db_path}"
    os.environ["CELERY_BROKER_URL"] = "memory://"
    os.environ["CELERY_RESULT_BACKEND"] = "cache+memory://"
    os.environ.setdefault("JWT_SECRET_KEY", "wp06-process-test-secret")

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.schemas.data_fabric_schema import QueryResult
    from app.services.data_fabric.fingerprint import dataset_fingerprint_service
    from app.services.data_fabric.materialization_service import materialization_service
    from app.services.session_data import session_data_manager
    from app.services.session_data_protocol import set_active_session_store
    from app.services.task_data_supply import execution
    from app.services.task_data_supply.tasks import execute_durable_plan_job

    set_active_session_store(session_data_manager)
    engine = create_engine(
        f"sqlite:///{args.db_path}", connect_args={"timeout": 30}
    )
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    class _Factory:
        def __call__(self):
            return sessions()

    def _features():
        return [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [104.0, 30.7]},
                "properties": {"name": "process-school-a", "grade": "primary"},
            },
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [104.1, 30.8]},
                "properties": {"name": "process-school-b", "grade": "secondary"},
            },
        ]

    async def _controlled_execute(session_id, step, *, caller_identity=None):
        if args.started:
            Path(args.started).write_text("claimed\n", encoding="utf-8")
        if args.gate:
            deadline = time.monotonic() + 30
            while not Path(args.gate).exists():
                if time.monotonic() >= deadline:
                    raise TimeoutError("worker gate was not released")
                time.sleep(0.02)
        features = _features()
        sha = dataset_fingerprint_service.calculate_data_fingerprint(features)
        result = await materialization_service.materialize(
            step.candidate_id,
            QueryResult(
                dataset_id=step.candidate_id,
                features=features,
                total_count=len(features),
                returned_count=len(features),
                result_mode="features",
                metadata={
                    "query_evidence": {
                        "content_sha256": sha,
                        "rows_returned": len(features),
                        "rows_fetched": len(features),
                        "response_bytes": 512,
                        "fetched_bbox": [104.0, 30.7, 104.1, 30.8],
                    }
                },
            ),
            session_id=session_id,
            task_supply_dedup_key=step.dedup_key,
        )
        if result.get("success") is False:
            return "failed", "", None, str(result.get("error") or "materialization failed")
        with Path(args.marker).open("a", encoding="utf-8") as handle:
            handle.write(f"{step.role}\n")
        return "completed", str(result["ref_id"]), len(features), "process fixture"

    execution._execute_step = _controlled_execute

    def _fault(point, _payload):
        if args.crash_point and point == args.crash_point:
            os._exit(86)

    result = execute_durable_plan_job(
        args.job_id,
        session_factory=_Factory(),
        fault_injector=_fault,
    )
    Path(args.result).write_text(
        json.dumps(result, ensure_ascii=False, default=str), encoding="utf-8"
    )
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
