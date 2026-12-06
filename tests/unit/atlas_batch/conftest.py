"""REST grid 测试共享 fixtures（ADR-0327 / GOAL-20261205-P3 WP1）。

cartography 面 ``test_atlas_jobs_api`` 的 ``api_env`` / ``spec_store`` 是模块级
fixture（跨包不可自动发现）—— 此处经 import 挂载到本目录 conftest 命名空间
（pytest 惯例：conftest 里 import 的 fixture 对本目录测试可见），保持单一
事实源不复制 DB/Celery 装配代码。
"""
from tests.cartography.atlas_batch.test_atlas_jobs_api import (  # noqa: F401
    api_env,
    spec_store,
)
