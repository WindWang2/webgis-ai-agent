"""Versioned local schema bootstrap using the same revisions as deployment."""
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect
from sqlalchemy.engine import Engine

#: 本地启动托管水位（#2123 迁移 watermark 残余）：启动路径只把 schema 推进到
#: 该 revision（含），**不追 alembic head**。水位之上的修订由显式
#: 维护面掌管（deploy/maintenance-upgrade.sh / `alembic upgrade head` 一次性
#: 容器，见 docs/DEPLOYMENT.md）——0102 凭据切换要求全部写入者静默，普通
#: 启动绝不能在 head 漂移时隐式扩大启动面。
#:
#: GOAL-20261205-P1（WP3）+ ADR-0334：0103→0116。0104-0116 均为加性列/表
#: 操作，无静默切换面；不上抬则 0111 的 workflow_instances 租约/批产列、
#: 0116 的 workflow_runs 血缘列不在启动面，init_db 的 create_all 见表已存在
#: 即跳过 → fresh SQLite 缺列（no such column: workflow_instances.batch_job_id
#: / workflow_runs.parent_run_id）。新修订毕业后按原机制继续上抬本常量。
#: 注意 0106（COALESCE 唯一索引）：水位纳入后，存量 SQLite 库若已有
#: (org_id 归一, name) 重复行，普通启动会在建索引时 IntegrityError 响亮
#: 失败（非静默；与维护路径同语义）——需先清重再启动。新修订毕业后上抬本
#: 常量，并同步 tests/unit/test_review_migration_cutover.py 的水位断言。
#:
#: ADR-0338（12-12 P4）：0116→0118。0117/0118 均为加性表/列（0118 另含
#: atlas_templates 旧行的 lineage_id 常量回填）——不上抬则 fresh SQLite 的
#: workflows/atlas_templates 停在 0116/0117 形态，init_db 的 create_all
#: 见表已存在即跳过 → 缺列（no such column: workflows.template_visibility）。
#:
#: ADR-0341（12-13 P4）：0118→0119。0119 纯加性新表（notifications/
#: subscriptions/slas/role_grants）+ workflow_budgets(+events) 加列——
#: create_all 建出的 fresh 库需 0119 新表在册，故水位随之上抬。
#: ADR-0346（12-16 P4）：0119→0122。0120（年鉴，已合）/0122 本波均为
#: 加性表；0122 另含 atlas_approvals 加列（approval_mode/required_approvals）
#: —— create_all 不给既有表补列，存量 SQLite 必须走迁移到达 fresh 形态。
#:
#: R4 review F160（12-23）：0122→0128。0123/0126/0127 给 python_exec_runs 加
#: 11 列（mode/state/result_data/result_images/lease_until；staged_inputs/
#: created_files/modified_files；env_lock/env_requirements/replay_of_run_id），
#: 0123 另把 ck_python_exec_run_status 词表放宽（新增 queued；batch 重建、两
#: 方言等价）；0124/0126 为加性新表（通知订阅/投递、python_exec_session_locks），
#: 0128 给 workflow_notification_deliveries 加 self_heal_count。全部幂等加性、
#: 无静默切换面、无数据回填——水位停在 0122 时 fresh SQLite 的 create_all 见
#: python_exec_runs 已存在即跳过，比模型少 11 列（no such column:
#: python_exec_runs.mode，工作台运行 API 全部失败），契约测试把水位钉在 0122
#: 故测试套件仍绿。回归钉子见 tests/unit/test_r4_platform_fixes.py（fresh 库
#: 按启动序列建出后，库内每张表的列覆盖 ORM 模型）。
#:
#: R5 review F210（12-25）：0128→0129。0129 给
#: workflow_notification_subscriptions 加 channel_config 列并放宽渠道 CHECK；
#: 水位停在 0128 时 fresh SQLite 的 create_all 见订阅表已存在即跳过，缺
#: channel_config（no such column: workflow_notification_subscriptions.channel_config）。
#: R6 后续（12-30，#qa25 组 A / 迁移 0133）：0129→0133。0133 为加性新表
#: product_expression_audit（append-only 审计；create_all 亦能建出新表，
#: 但水位对齐 head 是 F210 教训纪律——启动迁移路径与维护面一致）。
_MANAGED_WATERMARK = "0133_product_expression_audit"


def upgrade_sqlite_schema(engine: Engine) -> None:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "migrations"))
    target = _MANAGED_WATERMARK
    # Reserve SQLite's writer before inspecting the version. Other bootstraps
    # wait, then inspect the committed schema, rather than racing create/ALTER.
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            tables = set(inspect(connection).get_table_names())
            current = MigrationContext.configure(connection).get_current_revision()
            if tables - {"alembic_version"} and current is None:
                raise RuntimeError(
                    "Unversioned SQLite database: startup refused. Back up the database, "
                    "compare its schema with a known Alembic revision, stamp only that "
                    "verified revision, then run alembic upgrade head with all writers stopped. "
                    "Do not stamp head to bypass migrations. See docs/DEPLOYMENT.md."
                )
            if current != target:
                # upgrade 到 target 在当前版本已是 target 的后代（维护面越过
                # 水位）时是 no-op —— 启动路径绝不回退维护面推进过的 schema。
                config.attributes["connection"] = connection
                command.upgrade(config, target)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
