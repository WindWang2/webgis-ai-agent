"""任务队列服务 - Celery 初始化"""
import logging
from collections import OrderedDict
from celery import Celery
from app.core.config import settings

logger = logging.getLogger(__name__)

# 初始化 Celery
# 当不使用 Redis 时，使用 memory 代理以避免连接错误
broker_url = settings.CELERY_BROKER_URL if settings.USE_REDIS else "memory://"
result_backend = settings.CELERY_RESULT_BACKEND if settings.USE_REDIS else None

celery_app = Celery(
    "webgis_tasks",
    broker=broker_url,
    backend=result_backend,
# V9 data-lifecycle：数据质量评估 + GC 计划执行 durable job（P1/P5）。
# ADR-0192：时空动态仿真推演 durable job（hydro_diffusion / traffic_propagation）。
include=["app.services.spatial_tasks", "app.tasks.explorer.task_chain", "app.services.geocompute.tasks",
         "app.services.data_quality.jobs", "app.services.topology_workbench.jobs", "app.services.data_lifecycle.jobs",
         "app.services.simulation.tasks", "app.services.atlas_batch.tasks", "app.services.batch_production.tasks",
         "app.services.gis_harness.method_experiment.prediction_jobs",
         "app.services.task_data_supply.tasks",
         # ADR-0331：workflow 定时调度 tick 的 Celery 包装（beat/运维显式
         # 调用；应用内通路是 lifespan _periodic_workflow_schedule_tick——
         # 单一 tick 语义，见 schedules.py docstring）。
         "app.services.workflow_runtime.schedule_tasks",
         # ADR-0356：通知出站投递任务（celery countdown 链——仓内无 beat，
         # 链式自我重投即调度，不新增调度器）。
         "app.services.workflow_runtime.notification_delivery"]
)

# ── GeoCompute V5 异构队列（audit 06 §6.1 step 1）────────────────────────
# profile 词表与 queue_for_node 的真值在 durable.py（调度语义归执行面）；
# 这里只负责把每个 profile 声明为一个具名队列 + 默认队列。
#
# 单 worker 部署语义不变（CRITICAL）：docker-compose.yml 的 celery-worker
# 以 `-Q celery,<全部 profile 队列>` 启动、消费**所有**队列 —— 队列只是
# 就位的路由真相，运维按 profile 拆 worker（各自 -Q 子集）之前不产生任何
# 行为差异。Redis 缺席时 task_always_eager=True，队列完全不参与路由。
from kombu import Queue  # noqa: E402

from app.services.geocompute.durable import (  # noqa: E402
    DEFAULT_QUEUE as _GEOCOMPUTE_DEFAULT_QUEUE,
    EXECUTION_QUEUE_PROFILES as _GEOCOMPUTE_PROFILES,
    queue_name_for_profile as _queue_name_for_profile,
)

GEOCOMPUTE_PROFILE_QUEUES: tuple[str, ...] = tuple(
    _queue_name_for_profile(p) for p in _GEOCOMPUTE_PROFILES
)

#: 全部已声明队列名（默认队列 + 全部 profile 队列）。任务中心的手工 retry
#: （jobs.py send_task 路径）据此校验 dispatch_spec.queue 的亲和目标 ——
#: 未声明/缺失的队列名一律忽略，让按任务名的默认路由接管（绝不投递到
#: 没有消费者声明的队列）。
DECLARED_QUEUE_NAMES: frozenset[str] = frozenset(
    {_GEOCOMPUTE_DEFAULT_QUEUE, *GEOCOMPUTE_PROFILE_QUEUES}
)

_task_queues = [Queue(_GEOCOMPUTE_DEFAULT_QUEUE)] + [
    Queue(name) for name in GEOCOMPUTE_PROFILE_QUEUES
]
# 具名路由（声明性兜底）：geocompute 节点任务的实际路由发生在派发点
# （durable.dispatch_node 传 apply_async(queue=...)，显式选项优先于
# routes）。这些条目保证**按任务名**的无队列投递（如任务中心的手工
# retry 走 send_task）确定性地落在默认队列 —— 全队列 worker 一定能取走，
# 而不是被静默丢进未声明队列。profile 别名条目让每个已声明队列都有
# 按名寻址的路由（工具/测试可据此校验 routes↔queues 覆盖关系）。
_task_routes = {
    "app.services.geocompute.tasks.run_geocompute_node": {
        "queue": _GEOCOMPUTE_DEFAULT_QUEUE,
    },
    **{
        f"geocompute.{profile}": {"queue": _queue_name_for_profile(profile)}
        for profile in _GEOCOMPUTE_PROFILES
    },
}


# 常规配置
celery_app.conf.update(
    task_always_eager=not settings.USE_REDIS,  # 如果不使用 Redis，则同步执行任务
    task_eager_propagates=True,                # Eager 模式下抛出异常
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=3600,  # 1小时超时
    # GeoCompute V5：每个 profile 一个具名队列 + 默认队列（见上方注释）。
    task_queues=_task_queues,
    task_routes=_task_routes,
    # #386：broker/backend 的 socket 超时压到 1-2s —— 前端每 3s 轮询任务状态，
    # Redis 不可达/慢响应时若长时间挂起，轮询请求会堆满事件循环线程池并卡住
    # 所有并发 SSE 流。2s 超时让 /tasks/status 在 backend 不可用时快速降级
    # 为 UNKNOWN（get_task_status 已捕获所有异常），而不是阻塞 120s。
    broker_connection_timeout=2,
    broker_transport_options={
        "socket_connect_timeout": 2,
        "socket_timeout": 2,
    },
    redis_socket_timeout=2,
    redis_socket_connect_timeout=2,
    result_backend_transport_options={
        "socket_connect_timeout": 2,
        "socket_timeout": 2,
    },
    # ADR-0052: worker 崩溃语义。
    #   acks_late=True             → 执行完成后才 ack
    #   reject_on_worker_lost=False→ 不主动 requeue：重投会重复执行不可逆的 GIS
    #                                操作。durable job 的入口守卫拒绝重复投递
    #                                （已终态直接跳过），stale 清扫负责把「worker
    #                                没了但状态仍是 running」的 job 收敛为 stale，
    #                                用户因此不会永远看到 running。
    task_acks_late=True,
    task_reject_on_worker_lost=False,
    # 软超时留出清理窗口：任务体能在 SoftTimeLimitExceeded 时删掉临时产物，
    # 而不是被硬杀后留下半个 GeoTIFF。
    task_soft_time_limit=3300,
)

# Platform V4（ADR-0131 D4）：worker 生命周期信号（online/draining/offline +
# 有界 drain）。防御性挂接——无信号环境（eager/测试）下 no-op；prefork 模式
# 的 warm shutdown 由 Celery 自身协调，本挂接补齐观测面与 solo/线程池路径。
from app.services.jobs.worker_lifecycle import install_celery_lifecycle_signals  # noqa: E402

install_celery_lifecycle_signals()

# 自动发现任务
celery_app.autodiscover_tasks(["app.services"])

class TaskQueueService:
    DEFAULT_RETRY_POLICY = {
        'max_retries': 3,
        'interval_start': 5,
        'interval_step': 10,
        'interval_max': 60,
    }

    # 审计 S34：celery task_id → user_id 映射，用于状态/撤销端点的所有权校验
    # P2 (F29): 该 dict 原本只增不减 —— 每次 Celery 提交都永久增长一个条目
    # （explorer orchestrator 按任务注册），进程生命周期内无界。改为 LRU 有界：
    # 超过 _OWNERS_MAX_ENTRIES 时逐出最旧条目。所有权校验在任务存续期内有效
    # （过期条目回退为「不属于该用户」→ 端点 404，与「从未注册」语义一致，
    # 因为 durable job 行才是任务中心的权威事实源）。
    _task_owners: "OrderedDict[str, str]" = OrderedDict()
    _OWNERS_MAX_ENTRIES = 20_000

    @classmethod
    def register_owner(cls, task_id: str, user_id: str) -> None:
        """记录 celery task_id 所属用户。仅在已知归属时调用。"""
        if user_id:
            cls._task_owners[task_id] = user_id
            cls._task_owners.move_to_end(task_id)
            while len(cls._task_owners) > cls._OWNERS_MAX_ENTRIES:
                cls._task_owners.popitem(last=False)

    @classmethod
    def verify_owner(cls, task_id: str, user_id: str) -> bool:
        """验证用户是否拥有该 task_id。不存在或不属于该用户均返回 False。"""
        owner = cls._task_owners.get(task_id)
        if owner is None:
            return False
        # 命中即刷新 recency，热任务不被 LRU 逐出。
        cls._task_owners.move_to_end(task_id)
        return owner == user_id

    @staticmethod
    def submit_task(
        task_name: str,
        *args,
        retry: bool = False,
        retry_policy: dict = None,
        callback: str = None,
        user_id: str = None,
        **kwargs
    ) -> str:
        """提交任务到队列"""
        try:
            send_kwargs = {}
            if retry:
                policy = retry_policy if retry_policy is not None else TaskQueueService.DEFAULT_RETRY_POLICY
                send_kwargs['retry'] = True
                send_kwargs['retry_policy'] = policy
            if callback:
                send_kwargs['link'] = celery_app.signature(callback)
            result = celery_app.send_task(task_name, args=args, kwargs=kwargs, **send_kwargs)
            if user_id:
                TaskQueueService.register_owner(result.id, user_id)
            return result.id
        except Exception as e:
            logger.error(f"Failed to submit task {task_name}: {e}")
            raise

    @staticmethod
    def get_task_status(task_id: str) -> dict:
        """查询任务状态（审计 S34：不返回 traceback 给客户端）。

        ADR-0052：结果后端不可用时优雅降级。没有 Redis 时 backend 是
        DisabledBackend，读 AsyncResult 会抛 AttributeError —— 之前这会让
        `/tasks/status/{id}` 直接 500。现在返回 UNKNOWN，让调用方（以及新任务中心）
        改用 durable job 行作为事实源。
        """
        try:
            result = celery_app.AsyncResult(task_id)
            info = result.info
            return {
                "task_id": task_id,
                "status": result.status,
                "result": result.result if result.ready() else None,
                "progress": info.get("progress", 0) if isinstance(info, dict) else 0,
            }
        except Exception as e:  # noqa: BLE001 —— 后端不可用不应让端点 500
            logger.warning(f"Celery result backend unavailable for {task_id}: {e}")
            return {"task_id": task_id, "status": "UNKNOWN", "result": None, "progress": 0}

    @staticmethod
    def revoke_task(task_id: str) -> bool:
        """撤销任务"""
        try:
            celery_app.control.revoke(task_id, terminate=True)
            return True
        except Exception as e:
            logger.error(f"Failed to revoke task {task_id}: {e}")
            return False
