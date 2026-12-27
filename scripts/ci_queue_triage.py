#!/usr/bin/env python3
"""过期 CI 运行分诊工具（默认只读打印建议清单；--apply 才执行取消）。

背景：账号级自托管执行器实际并发约 1（12-17 实测），而工作流治理契约
（tests/test_ci_workflow_governance_contract.py）锁定的不变量是顶层并发组
cancel-in-progress 只对 pull_request 为真——master push 与 schedule 运行不会被
自动取消。合并多个 PR 后，已合并/已关闭分支的运行、被新提交取代的 master
运行、同工作流同提交的重复运行会占住队列，头部的验证排不上队。本工具按
下列三条规则识别过期运行，默认只打印建议清单；人工确认后用 --apply 取消
（只取消清单内的运行；当前头部提交的运行最多按 R3「同工作流同提交保留
最早」保留一条，不会被全部取消）。

三条过期规则（--rules 可选子集，缺省全开）：
  R1 运行所属 PR 已合并或关闭。head_branch 非默认分支时反查
     ``gh pr list --head <branch> --state all``（该过滤只按分支名，fork 上同名
     分支的 PR 一并返回）并做**归属判定**（select_run_pr，R4 review F169）：
     ① PR 的 headRefOid 与运行 head_sha 精确对号（fork / 上游一视同仁）；
     ② 否则只认头在本仓库的同名分支 PR——fork PR 永不匹配上游分支运行（修复前
       取编号最大的一条，fork 同名 PR 关闭后上游分支的在途运行会被 --apply 误取消）；
     ③ pull_request 运行与同名 fork PR 并存且 SHA 对不上 → 归属不明，保守保留。
     无 PR 的分支无法判定，同样保守保留。
  R2 默认分支（master）上的运行提交不是当前 origin/<default> 头部。push 与
     schedule/workflow_dispatch 都可能落在被取代的提交上——schedule 运行的
     head_branch 恒为默认分支、只能按 SHA 判新度（12-16 分诊实测即按此口径
     取消过被取代的 nightly）。
  R3 同一工作流对同一提交、同一触发事件的重复活动运行，只保留最早一条，
     其余过期（review P2-2：键含 event——PR 的 pull_request 运行与合并后的
     master push 运行共享同一 merge-commit SHA，不含 event 会把头部 push
     run 误判为 PR run 的重复并取消之，而 pull_request 运行永不触发部署）。

在途部署保护：R2/R3 命中的运行若仍含有**进行中（status=in_progress）**的
job，一律保留并打印告警——master push / schedule 运行可能正承载在途部署链
（release-gate → build → deploy-prod）。全 queued/pending 的运行没有正在
执行面（单并发执行器下积压的正是这类），不受守卫拦截，否则守卫会让 R2/R3
对本工具的主打场景（排队积压清理）失效。R1 不受此守卫约束（PR 已合并/
关闭，其运行纯属遗留垃圾，取消无部署风险）。

提交比较一律使用完整 40 位十六进制哈希：gh 返回的 head_sha 与 origin 头部
均经 FULL_SHA_RE 校验，禁止短哈希/前缀比较；任一侧校验不过即跳过比较、
保留运行并打印告警，绝不误取消（TriageInvariantError → 退出码 2）。

gh 调用加固（12-18 实测：4 次分诊尝试 3 次因 GitHub 接口 TLS handshake
timeout 整体中止）：读接口（repo view / api / run list / pr list）经有界
重试——指数退避（1s 起步），至多 5 次；除确定性 4xx 语义错误（401/403/
404/422 与凭据类，限流 403 放行重试）外均重试（瞬时超时/连接/EOF/5xx/
坏 JSON 截断为主命中面）。取消命令本身不自动重试（避免重复取消语义不明），
由落地复核 + force-cancel 回退兜底。--apply 的每条取消在命令被接受后复核
落地状态（间隔见 CANCEL_VERIFY_DELAYS_SECONDS；状态未知/仍活动即视为未
落地），回退 GitHub force-cancel 端点（12-17 夜实测：7 条卡在排队的 run
常规 cancel 不落地，force-cancel 全部 10 秒内落地）并在回退后再查一次
（仍活动只告警不失败——已下达的强制取消不因复核时序误报）。回退只对建议
清单内的运行发生（--apply 循环只迭代 stale 清单），头部运行结构性不被触碰。

用法：
  python scripts/ci_queue_triage.py             # 只打印建议清单（只读）
  python scripts/ci_queue_triage.py --json      # 机器可读输出（stdout 即契约，
                                                # --apply 的进度信息走 stderr）
  python scripts/ci_queue_triage.py --apply     # 取消建议清单中的过期运行
  python scripts/ci_queue_triage.py --rules R1,R3 --r3-events push --apply
                                                # 规则子集与 R3 事件域（2026-12-20
                                                # P1 WP4：push 自动化即此组合；
                                                # R3 限定 push 事件，dispatch/
                                                # schedule 的同提交重复留给手动
                                                # 确认车道）

退出码：0 成功（含建议清单为空）；1 gh 调用失败；2 内部不变量被破坏
（如 40 位哈希校验失败；--rules/--r3-events 参数非法亦为 2）。需在仓库
检出内运行（gh 由 origin remote 解析仓库，或显式传 --repo）。单次扫描上限
200 条运行，覆盖排队积压场景。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Callable, Sequence

# 活动状态全集（REST 枚举里 completed 之外的全部；requested 极少见，一并纳入）
ACTIVE_STATUSES = frozenset({"queued", "pending", "waiting", "in_progress", "requested"})
# 提交比较必须完整 40 位（禁止位数不一致的短哈希比较——位数不同一律拒绝比较）
FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
# gh 已合并/已关闭的 PR state（gh pr list --json state 输出大写枚举）
DEAD_PR_STATES = frozenset({"MERGED", "CLOSED"})
GH_TIMEOUT_SECONDS = 60
RUN_SCAN_LIMIT = 200

# 有效规则集（--rules 的取值域；缺省全部启用）
VALID_RULES = frozenset({"R1", "R2", "R3"})
DEFAULT_RULES = frozenset({"R1", "R2", "R3"})
# R2/R3 受在途部署保护；R1（已合并/已关闭 PR 的遗留运行）不受约束
GUARDED_RULES = frozenset({"R2", "R3"})

# gh 读接口的有界重试：至多 5 次（含首次），指数退避 1s/2s/4s/8s。
GH_RETRY_ATTEMPTS = 5
GH_RETRY_BASE_DELAY_SECONDS = 1.0
# 瞬时类失败特征（TLS handshake timeout / 连接 reset / EOF / 5xx / 限流）
_RETRYABLE_GH_MARKERS = (
    "timed out", "timeout", "tls", "handshake", "connection", "eof",
    "econnreset", "econnaborted", "502", "503", "504", "bad gateway",
    "service unavailable", "rate limit", "abuse", "temporary",
)
# 确定性客户端错误（重试无意义；403 若是限流会被上面的 override 放行）
_NON_RETRYABLE_GH_MARKERS = (
    "http 401", "http 403", "http 404", "http 422",
    "bad credentials", "gh: not logged in",
)

# --apply 落地复核节奏：常规 cancel 被 API 接受后等 10s 查一次状态，两次
# 仍未落地（仍 queued 等）即回退 force-cancel（12-17 夜实测 force-cancel
# 全部 10 秒内落地；常规 cancel 有 32 分钟才落地的个案，长等不划算——
# force-cancel 的终态与常规取消一致，只是更强制）。
CANCEL_VERIFY_DELAYS_SECONDS: tuple[float, ...] = (10.0, 10.0)


class TriageError(RuntimeError):
    """gh 调用失败（网络/权限/参数）→ 退出码 1。"""


class TriageInvariantError(TriageError):
    """内部不变量被破坏（40 位哈希校验失败等）→ 退出码 2，绝不带病比较。"""


@dataclass(frozen=True)
class Run:
    """gh run list --json 的一行（只保留分诊相关字段）。"""

    run_id: int
    workflow: str
    head_branch: str
    head_sha: str
    event: str
    status: str
    created_at: str
    display_title: str
    url: str


@dataclass(frozen=True)
class PullRequestRef:
    """``gh pr list --json`` 一行中 R1 归属判定所需的字段。"""

    number: int
    state: str
    #: PR 当前头提交（headRefOid）；缺失为空串 = 未知（永不参与精确对号）。
    head_sha: str = ""
    #: 头是否在本仓库（gh 的 isCrossRepository 取反；缺失时按头仓库 owner 与
    #: 本仓库 owner 比较）。None = 未知：无法证明头在本仓库 → 不匹配上游运行。
    same_repo: bool | None = None


@dataclass(frozen=True)
class Verdict:
    """单条运行的三规则判定结果。stale=False 时 reason 与 rule 为空。"""

    run: Run
    stale: bool
    reason: str
    warning: str  # 保留但带告警（如 SHA 非 40 位无法比较；R2/R3 在途守卫保留）；无告警为空串
    rule: str = ""  # 命中的规则（"R1"/"R2"/"R3"）；保留为空串


# ---------------------------------------------------------------------------
# 纯函数层（夹具可测；不做任何 IO）
# ---------------------------------------------------------------------------


def parse_active_runs(
    rows: list[dict[str, Any]], warn: Callable[[str], None] | None = None
) -> list[Run]:
    """从 gh run list --json 的行数组解析活动运行，按创建时间升序。

    gh 行数据异常（缺 databaseId / headSha=null）不致命：缺 id 的行跳过
    （无法取消），null 字段一律降级为空串（后续按「无法判定」保留）。
    createdAt 缺失的运行在 R3「保留最早」排序中按最晚处理——创建时间未知
    的重复运行保守取消、有据可查的保留。
    """
    runs: list[Run] = []
    for row in rows:
        if row.get("status") not in ACTIVE_STATUSES:
            continue
        run_id = row.get("databaseId")
        if run_id is None:
            if warn is not None:
                warn(f"跳过缺 databaseId 的活动运行行：{row.get('url') or row!r}")
            continue
        runs.append(
            Run(
                run_id=int(run_id),
                workflow=row.get("workflowName") or "",
                head_branch=row.get("headBranch") or "",
                head_sha=row.get("headSha") or "",
                event=row.get("event") or "",
                status=row["status"],
                created_at=row.get("createdAt") or "",
                display_title=row.get("displayTitle") or "",
                url=row.get("url") or "",
            )
        )
    # 创建时间未知的排最晚（R3 视为最新 → 重复时取消它、保留有据可查的）
    return sorted(runs, key=lambda r: (not r.created_at, r.created_at, r.run_id))


def select_run_pr(run: Run, prs: Sequence[PullRequestRef]) -> PullRequestRef | None:
    """运行 → 其所属 PR（R1 反查的归属判定，R4 review F169）；判不出 → None（保守保留）。

    ``gh pr list --head <branch>`` 只按分支名过滤，fork 上同名分支的 PR 会一并
    返回——修复前「取编号最大的一条」会让 fork 同名 PR 的关闭把上游分支的在途
    运行判成过期。判定次序：

    1. 精确对号：PR 的 headRefOid == run.head_sha，双方都是完整 40 位哈希才比
       （空串 / 短哈希的「相等」不是证据）；pull_request 运行 fork / 上游一视同仁，
       push 运行只认本仓库 PR（同一提交也可能被 fork PR 引用）；
    2. 否则只认头在本仓库（``same_repo is True``）的同名分支 PR，取编号最大的
       一条——push 运行必然属于本仓库分支，fork PR 永不匹配上游分支运行；
    3. pull_request 运行若与同名 fork PR / 归属未知的 PR 并存且 SHA 对不上：
       归属不明，宁可不取消。
    """
    exact = [
        pr for pr in prs
        if FULL_SHA_RE.match(pr.head_sha) and pr.head_sha == run.head_sha
        and (run.event != "push" or pr.same_repo is True)
    ]
    if exact:
        return max(exact, key=lambda pr: pr.number)
    own = [pr for pr in prs if pr.same_repo is True]
    if run.event == "push" or all(pr.same_repo is True for pr in prs):
        return max(own, key=lambda pr: pr.number) if own else None
    return None


def triage(
    runs: list[Run],
    *,
    default_branch: str,
    tip_sha: str,
    latest_pr: Callable[[Run], tuple[int, str] | None],
    rules: frozenset[str] = DEFAULT_RULES,
    protected_run_ids: frozenset[int] = frozenset(),
    r3_events: frozenset[str] | None = None,
) -> list[Verdict]:
    """对活动运行逐条套用启用的规则。runs 需已按创建时间升序（parse 保证）。

    rules：启用的规则子集（--rules）。protected_run_ids：含进行中作业的运行
    id 集合（IO 层实测后传入）——R2/R3 命中这些运行时改为保留并告警（在途
    部署保护）；若同一运行同时满足 R1，则 R1 优先（R1 无守卫）。
    latest_pr：运行 → 其所属 PR 的 (编号, state)，判不出 → None（归属判定见
    select_run_pr：按运行而非仅按分支名反查，fork 同名 PR 不匹配上游运行）。
    r3_events：R3 去重的事件域白名单（None = 全部事件，缺省行为不变；
    --r3-events push 为无人值守车道限定）。「保留最早、取消最新」只对 push
    事件的同提交重复运行无条件正确（最早那条验证同一提交并完成 deploy）；
    dispatch 运行携带操作员输入（两次 dispatch 输入可不同，如补发的 rollback
    确认）、schedule 是新鲜的 nightly——无人值守车道若对这两类事件自动
    「取消最新」，会静默丢掉操作员/调度的最新意图（review P1-1，2026-12-20；
    在途部署保护只覆盖已开跑的运行，纯 queued 的不设防）。
    """
    unknown = rules - VALID_RULES
    if unknown:
        raise TriageInvariantError(f"未知规则：{sorted(unknown)}（合法值：{sorted(VALID_RULES)}）")
    if not FULL_SHA_RE.match(tip_sha):
        raise TriageInvariantError(
            f"origin/{default_branch} 头部不是完整 40 位哈希：{tip_sha!r}——拒绝分诊"
        )
    verdicts: list[Verdict] = []
    earliest: dict[tuple[str, str, str], Run] = {}
    for run in runs:
        reasons: list[str] = []
        warning = ""
        rule = ""
        # R3 去重键含 event（review P2-2）：pull_request 与 push 运行可共享
        # 同一 merge-commit SHA，跨事件判重会误杀头部 push run。
        # r3_events 限定事件域（review P1-1）：白名单外的运行既不作为「最早」
        # 被记录，也不被判重取消。同键运行的 event 必然一致（键含 event），
        # 资格在键内均匀，先按资格短路即可。
        key = (run.workflow, run.head_sha, run.event)
        r3_eligible = r3_events is None or run.event in r3_events
        first = earliest.get(key) if r3_eligible else None
        if r3_eligible and first is None:
            earliest[key] = run
        # R1 的 PR 反查只在启用 R1 且非默认分支时发生（省 API 调用）；
        # gh_branch_pull_requests 的 lru_cache 使同一分支的重复反查免费。
        pr: tuple[int, str] | None = None
        if "R1" in rules and run.head_branch != default_branch:
            pr = latest_pr(run)
        r1_applies = pr is not None and pr[1] in DEAD_PR_STATES

        if first is not None and "R3" in rules:
            if run.run_id in protected_run_ids and not r1_applies:
                verdicts.append(Verdict(
                    run=run, stale=False, reason="",
                    warning="R3 命中重复但运行含进行中作业，按在途部署保护保留",
                ))
                continue
            if run.run_id not in protected_run_ids:
                # R3 已判过期（重复）：不再重复比对头部，理由以 R3 为准
                reasons.append(f"R3 与 run {first.run_id} 同工作流同提交重复（保留最早一条）")
                rule = "R3"
        if not reasons:
            if run.head_branch == default_branch:
                # R2：默认分支上的运行（push/schedule/dispatch）按 SHA 与头部比较。
                # 位数不足 40 时禁止比较（防止短哈希误判），保留并告警。
                if "R2" in rules and not FULL_SHA_RE.match(run.head_sha):
                    warning = f"head_sha 非完整 40 位（{run.head_sha or '空'}），R2 跳过比较并保留"
                elif "R2" in rules and run.head_sha != tip_sha:
                    if run.run_id in protected_run_ids:
                        warning = "R2 命中被取代提交但运行含进行中作业，按在途部署保护保留"
                    else:
                        reasons.append(
                            f"R2 默认分支运行提交不是 origin/{default_branch} 头部"
                            f"（{run.head_sha[:12]}… ≠ {tip_sha[:12]}…）"
                        )
                        rule = "R2"
            elif pr is not None and pr[1] in DEAD_PR_STATES:
                number, state = pr
                reasons.append(
                    f"R1 分支 {run.head_branch} 的 PR #{number} 已"
                    f"{'合并' if state == 'MERGED' else '关闭'}"
                )
                rule = "R1"
        reason = "；".join(reasons)
        verdicts.append(Verdict(run=run, stale=bool(reason), reason=reason,
                                warning=warning, rule=rule))
    return verdicts


def stale_run_ids_with_guard_candidates(verdicts: list[Verdict]) -> list[int]:
    """需要实测「是否含进行中作业」的运行：R2/R3 命中的建议清单成员。"""
    return [v.run.run_id for v in verdicts if v.stale and v.rule in GUARDED_RULES]


def format_report(
    verdicts: list[Verdict],
    *,
    repo: str,
    default_branch: str,
    tip_sha: str,
    apply_mode: bool,
) -> str:
    """人类可读报告（stdout 即契约；[过期] 行下附单条取消命令）。"""
    mode = "APPLY（将取消下方建议清单）" if apply_mode else "只读（加 --apply 才会取消）"
    lines = [
        f"== CI 队列分诊：{mode} ==",
        f"仓库 {repo} ｜ 默认分支 {default_branch} ｜ origin/{default_branch} 头部 {tip_sha[:12]}…",
        f"活动运行（queued/pending/waiting/in_progress）共 {len(verdicts)} 条：",
    ]
    for verdict in verdicts:
        run = verdict.run
        tag = "过期" if verdict.stale else "保留"
        lines.append(
            f"  [{tag}] run {run.run_id}  {run.workflow}  {run.event}  "
            f"{run.head_branch}@{run.head_sha[:12]}…  创建 {run.created_at}  {run.display_title}"
        )
        if verdict.reason:
            lines.append(f"         └ {verdict.reason}")
        if verdict.warning:
            lines.append(f"         ⚠ {verdict.warning}")
    stale = [v for v in verdicts if v.stale]
    if not stale:
        lines.append("建议清单为空：队列中没有过期运行（当前头部运行全部保留）。")
    else:
        lines.append(f"建议取消 {len(stale)} 条：")
        for verdict in stale:
            lines.append(
                f"  gh run cancel {verdict.run.run_id} --repo {repo}  # {verdict.reason}"
            )
        if not apply_mode:
            lines.append("确认无误后加 --apply 执行以上取消（只取消清单内运行）。")
    return "\n".join(lines)


def to_json_payload(
    verdicts: list[Verdict],
    *,
    repo: str,
    default_branch: str,
    tip_sha: str,
) -> dict[str, Any]:
    """机器可读输出（--json）。"""
    return {
        "repo": repo,
        "default_branch": default_branch,
        "tip_sha": tip_sha,
        "generated_at": datetime.now(UTC).isoformat(),
        "runs": [
            {
                "run_id": v.run.run_id,
                "workflow": v.run.workflow,
                "head_branch": v.run.head_branch,
                "head_sha": v.run.head_sha,
                "event": v.run.event,
                "status": v.run.status,
                "created_at": v.run.created_at,
                "display_title": v.run.display_title,
                "url": v.run.url,
                "stale": v.stale,
                "rule": v.rule,
                "reason": v.reason,
                "warning": v.warning,
            }
            for v in verdicts
        ],
        "stale_ids": [v.run.run_id for v in verdicts if v.stale],
    }


# ---------------------------------------------------------------------------
# IO 层（gh 子进程；测试通过 monkeypatch 以上纯函数与以下薄封装替身）
# ---------------------------------------------------------------------------


def _is_transient_gh_error(exc: BaseException) -> bool:
    """是否值得重试：瞬时类失败（超时/连接/EOF/5xx/限流）重试；
    确定性 4xx 语义错误不重试。403 若为限流（rate limit / abuse）则放行重试。"""
    text = str(exc).lower()
    if "rate limit" in text or "abuse" in text:
        return True
    return not any(marker in text for marker in _NON_RETRYABLE_GH_MARKERS)


def _gh_with_retry(
    action: Callable[[], Any],
    *,
    describe: str,
    attempts: int | None = None,
    base_delay: float | None = None,
    sleep: Callable[[float], None] | None = None,
) -> Any:
    """有界重试原语：指数退避，至多 attempts 次（含首次）；仅瞬时类失败重试。

    默认参数从模块全局在调用时解析（而非 def 时绑定），测试可整体替换
    GH_RETRY_ATTEMPTS / GH_RETRY_BASE_DELAY_SECONDS。
    """
    total = GH_RETRY_ATTEMPTS if attempts is None else attempts
    delay0 = GH_RETRY_BASE_DELAY_SECONDS if base_delay is None else base_delay
    wait = sleep if sleep is not None else time.sleep
    for attempt in range(1, total + 1):
        try:
            return action()
        except (TriageError, json.JSONDecodeError) as exc:
            if attempt >= total or not _is_transient_gh_error(exc):
                raise
            delay = delay0 * (2 ** (attempt - 1))
            print(
                f"[ci-queue-triage] gh 调用失败（第 {attempt}/{total} 次），"
                f"{delay:g}s 后重试：{describe}: {exc}",
                file=sys.stderr,
            )
            wait(delay)
    raise AssertionError("unreachable: retry 循环必然 return 或 raise")


def _gh_text(args: list[str]) -> str:
    try:
        completed = subprocess.run(
            ["gh", *args], capture_output=True, text=True, timeout=GH_TIMEOUT_SECONDS
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise TriageError(f"gh 执行失败: gh {' '.join(args)}: {exc}") from exc
    if completed.returncode != 0:
        raise TriageError(
            f"gh 退出码 {completed.returncode}: gh {' '.join(args)}\n{completed.stderr.strip()}"
        )
    return completed.stdout.strip()


def _gh_text_retrying(args: list[str], **retry_kw: Any) -> str:
    return _gh_with_retry(
        lambda: _gh_text(args), describe=f"gh {' '.join(args)}", **retry_kw
    )


def _gh_json(args: list[str], **retry_kw: Any) -> Any:
    try:
        return _gh_with_retry(
            lambda: json.loads(_gh_text(args)),
            describe=f"gh {' '.join(args)}",
            **retry_kw,
        )
    except json.JSONDecodeError as exc:
        # 重试耗尽仍是坏 JSON（瞬时截断或 gh 行为变化）：统一进 TriageError
        # 退出码契约，不让 ValueError 裸逃逸。
        raise TriageError(f"gh 输出不是合法 JSON: gh {' '.join(args)}: {exc}") from exc


def gh_repo_slug(repo: str | None) -> str:
    """显式 --repo 优先；否则由 gh 按 origin remote 解析。"""
    if repo:
        return repo
    return _gh_text_retrying(["repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"])


def gh_default_branch_tip(repo: str, default_branch: str) -> str:
    """origin/<default> 头部的完整 40 位哈希（gh api 保证与远端一致）。"""
    tip = _gh_text_retrying(["api", f"repos/{repo}/commits/{default_branch}", "--jq", ".sha"])
    if not FULL_SHA_RE.match(tip):
        raise TriageInvariantError(
            f"origin/{default_branch} 头部不是完整 40 位哈希：{tip!r}——拒绝分诊"
        )
    return tip


def gh_list_active_runs(repo: str) -> list[Run]:
    rows = _gh_json(
        [
            "run", "list", "--repo", repo, "--limit", str(RUN_SCAN_LIMIT), "--json",
            "databaseId,headBranch,headSha,status,workflowName,event,createdAt,"
            "displayTitle,url",
        ]
    )
    return parse_active_runs(rows, warn=lambda msg: print(f"[ci-queue-triage] 告警：{msg}"))


def _parse_pull_request(row: Any, base_owner: str) -> PullRequestRef | None:
    """``gh pr list --json`` 一行 → PullRequestRef；缺编号 / 非映射的行跳过。

    fork 判别优先用 gh 的 ``isCrossRepository``；字段缺失（旧版 gh）时退回
    「头仓库 owner == 本仓库 owner」；两者皆无 → same_repo=None（未知：不匹配
    上游运行，fail-safe = 保留）。
    """
    if not isinstance(row, dict):
        return None
    raw_number = row.get("number")
    if isinstance(raw_number, bool):
        return None
    if isinstance(raw_number, int):
        number = raw_number
    elif isinstance(raw_number, str) and raw_number.strip().isdigit():
        number = int(raw_number)
    else:
        return None
    cross = row.get("isCrossRepository")
    owner = row.get("headRepositoryOwner")
    owner_login = ""
    if isinstance(owner, dict):
        login = owner.get("login")
        owner_login = login.strip().casefold() if isinstance(login, str) else ""
    elif isinstance(owner, str):
        owner_login = owner.strip().casefold()
    same_repo: bool | None
    if isinstance(cross, bool):
        same_repo = not cross
    elif owner_login:
        same_repo = owner_login == base_owner.strip().casefold()
    else:
        same_repo = None
    head_sha = row.get("headRefOid")
    return PullRequestRef(
        number=number,
        state=str(row.get("state") or ""),
        head_sha=head_sha.strip() if isinstance(head_sha, str) else "",
        same_repo=same_repo,
    )


@lru_cache(maxsize=None)
def gh_branch_pull_requests(repo: str, branch: str) -> tuple[PullRequestRef, ...]:
    """分支名 → 该名下的全部 PR（含 fork；gh 的 ``--head`` 只按分支名过滤）。

    同分支多运行只反查一次。调用形态保持
    ``gh pr list --repo R --head B --state all --limit 50 --json …``，仅增补
    归属判定所需字段（headRefOid / isCrossRepository / headRepositoryOwner）。
    """
    base_owner = repo.split("/", 1)[0]
    rows = _gh_json(
        ["pr", "list", "--repo", repo, "--head", branch, "--state", "all",
         "--limit", "50", "--json", "number,state,headRefOid,isCrossRepository,headRepositoryOwner"]
    )
    if not isinstance(rows, list):
        raise TriageError(f"gh pr list 输出不是行数组: gh pr list --repo {repo} --head {branch}")
    return tuple(
        ref for ref in (_parse_pull_request(row, base_owner) for row in rows) if ref is not None
    )


def gh_latest_pr(repo: str, run: Run) -> tuple[int, str] | None:
    """运行所属 PR 的 (编号, state)；判不出 → None（保守保留）。"""
    selected = select_run_pr(run, gh_branch_pull_requests(repo, run.head_branch))
    if selected is None:
        return None
    return selected.number, selected.state


def gh_cancel_run(repo: str, run_id: int) -> None:
    # 取消命令不自动重试（重复取消语义不明）；失败由调用方按清单隔离计数，
    # 「接受但不落地」的情形由 cancel_with_landing_check 复核 + 回退兜底。
    _gh_text(["run", "cancel", str(run_id), "--repo", repo])


def gh_force_cancel_run(repo: str, run_id: int) -> None:
    """GitHub force-cancel 端点：常规 cancel 对卡在排队的 run 不落地时的
    落地手段（12-17 夜实测 4 条常规 cancel 被接受但不落地，force-cancel
    全部 10 秒内落地 completed/cancelled）。"""
    _gh_text(["api", "-X", "POST", f"repos/{repo}/actions/runs/{run_id}/force-cancel"])


def gh_run_status(repo: str, run_id: int) -> str:
    """run 当前状态（落地复核用；读接口，走有界重试）。"""
    return _gh_text_retrying(
        ["api", f"repos/{repo}/actions/runs/{run_id}", "--jq", ".status"]
    )


def gh_run_has_in_progress_jobs(repo: str, run_id: int) -> bool:
    """run 是否仍含进行中（status=in_progress）的 job——R2/R3 在途部署保护
    的依据（review P2-1：只认 in_progress；全 queued/pending 的运行没有正在
    执行面，不受守卫拦截，否则守卫对排队积压场景失效）。读接口，走有界
    重试。单 run 的 job 条目数远小于 100（Pipeline 24），不分页。"""
    out = _gh_text_retrying(
        [
            "api",
            f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100",
            "--jq",
            '[.jobs[] | select(.status == "in_progress")] | length',
        ]
    )
    try:
        count = sum(int(part) for part in out.split()) if out.strip() else 0
    except ValueError as exc:
        raise TriageError(f"gh jobs 查询输出不可解析: {out!r}") from exc
    return count > 0


def cancel_with_landing_check(
    repo: str,
    run_id: int,
    *,
    cancel: Callable[[str, int], None] | None = None,
    force_cancel: Callable[[str, int], None] | None = None,
    run_status: Callable[[str, int], str] | None = None,
    sleep: Callable[[float], None] | None = None,
    verify_delays: tuple[float, ...] | None = None,
    pre_cancel_check: Callable[[str, int], bool] | None = None,
) -> str:
    """常规取消 + 落地复核；未落地（状态仍活动/未知）时回退 force-cancel。

    返回 "cancelled"（常规取消落地）或 "force-cancelled"（回退强制取消）。
    状态查询返回空串按「未知 → 未落地」处理（review P2-3：绝不把未知状态
    误判成已落地而跳过回退）。force-cancel 后再查一次落地；仍活动只打
    stderr 告警、不报失败——强制取消已下达，不因复核时序误报（12-17 教训：
    force-cancel 全部 10 秒内落地，此处只为可见性）。仅对 --apply 建议清单
    内的运行被调用（main 循环只迭代 stale）；头部运行结构性不可达。
    默认依赖在调用时从模块全局解析（测试可替换）。
    """
    cancel_fn = cancel if cancel is not None else gh_cancel_run
    force_fn = force_cancel if force_cancel is not None else gh_force_cancel_run
    status_fn = run_status if run_status is not None else gh_run_status
    wait = sleep if sleep is not None else time.sleep
    delays = CANCEL_VERIFY_DELAYS_SECONDS if verify_delays is None else verify_delays

    def _landed(status: str) -> bool:
        # 空串 = 未知 → 不算落地（保守：宁可多一次 force-cancel 复核）
        return bool(status) and status not in ACTIVE_STATUSES

    # F365：快照与取消非原子——真正执行取消/强取消前重新拉取守卫状态，
    # 若候选已进入 in_progress（如刚启动 deploy-prod）立即放弃取消。
    if pre_cancel_check is not None and not pre_cancel_check(repo, run_id):
        print(
            f"[ci-queue-triage] run {run_id} 取消前复核命中在途作业保护，跳过取消",
            file=sys.stderr,
        )
        return "skipped-protected"
    cancel_fn(repo, run_id)
    status = status_fn(repo, run_id).strip().lower()
    for delay in delays:
        if _landed(status):
            return "cancelled"
        wait(delay)
        status = status_fn(repo, run_id).strip().lower()
    if _landed(status):
        return "cancelled"
    print(
        f"[ci-queue-triage] run {run_id} 常规取消未落地（status={status or '未知'}），"
        "回退 force-cancel",
        file=sys.stderr,
    )
    if pre_cancel_check is not None and not pre_cancel_check(repo, run_id):
        print(
            f"[ci-queue-triage] run {run_id} force-cancel 前复核命中在途作业保护，"
            "放弃强制取消（常规取消已下达，请人工复核）",
            file=sys.stderr,
        )
        return "skipped-protected"
    force_fn(repo, run_id)
    confirm = status_fn(repo, run_id).strip().lower()
    if not confirm or confirm in ACTIVE_STATUSES:
        print(
            f"[ci-queue-triage] run {run_id} force-cancel 后仍未见落地"
            f"（status={confirm or '未知'}），请人工复核",
            file=sys.stderr,
        )
    return "force-cancelled"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_rules(chunks: list[str] | None) -> frozenset[str]:
    """解析 --rules（逗号分隔或多次出现）；空/缺省 → 全部三条。

    非法值抛 TriageError（CLI 捕获后以 argparse error 形式退出码 2）。
    """
    if not chunks:
        return DEFAULT_RULES
    rules = frozenset(
        tok.strip().upper() for chunk in chunks for tok in chunk.split(",") if tok.strip()
    )
    unknown = rules - VALID_RULES
    if unknown:
        raise TriageError(
            f"--rules 含非法值：{sorted(unknown)}（合法值：{sorted(VALID_RULES)}）"
        )
    return rules or DEFAULT_RULES


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default=None, help="owner/repo（缺省由 gh 按 origin remote 解析）")
    parser.add_argument("--default-branch", default="master", help="默认分支（R2 的比较基准，缺省 master）")
    parser.add_argument("--json", action="store_true", help="机器可读输出（JSON）")
    parser.add_argument("--apply", action="store_true", help="取消建议清单中的过期运行（默认只打印）")
    parser.add_argument(
        "--rules",
        action="append",
        default=None,
        help="启用规则子集（R1/R2/R3，逗号分隔或多次出现；缺省全部三条）。"
             "push 自动化跑 R1 + R3（R3 经 --r3-events 限定事件域）；"
             "手动触发可选全部；定时只读建议全开。",
    )
    parser.add_argument(
        "--r3-events",
        default=None,
        help="R3 去重的事件域白名单（逗号分隔，如 push；缺省 = 全部事件）。"
             "无人值守车道（push 自动化）必须限定 push：dispatch/schedule 的"
             "同提交重复各有语义（操作员输入 / 新鲜 nightly），自动「取消最新」"
             "会丢最新意图（review P1-1）。",
    )
    args = parser.parse_args(argv)

    try:
        rules = parse_rules(args.rules)
    except TriageError as exc:
        parser.error(str(exc))  # 退出码 2（用法错误与不变量同码，docstring 已注记）

    # --r3-events 解析：空/缺省 → None（全部事件，行为不变）；非法事件名
    # 直接报用法错误（与 --rules 同码退出 2），防止拼写错误静默放大事件域。
    r3_events: frozenset[str] | None = None
    if args.r3_events:
        known_events = {"push", "pull_request", "schedule", "workflow_dispatch"}
        events = frozenset(tok.strip() for tok in args.r3_events.split(",") if tok.strip())
        unknown_events = events - known_events
        if unknown_events:
            parser.error(
                f"--r3-events 含非法事件名：{sorted(unknown_events)}"
                f"（合法值：{sorted(known_events)}）"
            )
        r3_events = events

    try:
        repo = gh_repo_slug(args.repo)
        runs = gh_list_active_runs(repo)
        tip_sha = gh_default_branch_tip(repo, args.default_branch)
    except TriageInvariantError as exc:
        # 必须先于 TriageError（父类）捕获：同一不变量（40 位哈希）在两个
        # 出口都返回 2，与 docstring 退出码契约一致。
        print(f"[ci-queue-triage] 不变量被破坏：{exc}", file=sys.stderr)
        return 2
    except TriageError as exc:
        print(f"[ci-queue-triage] 失败：{exc}", file=sys.stderr)
        return 1

    def _latest_pr(run: Run) -> tuple[int, str] | None:
        return gh_latest_pr(repo, run)

    try:
        verdicts = triage(runs, default_branch=args.default_branch, tip_sha=tip_sha,
                          latest_pr=_latest_pr, rules=rules, r3_events=r3_events)
        # 在途部署保护（WP4）：R2/R3 命中的候选运行逐条实测是否仍含进行中
        # 作业；含则二次判定时守卫保留（R1 命中不守卫——已合并 PR 的遗留
        # 运行无部署风险）。只在规则交集非空且候选非空时产生额外 API 调用。
        if rules & GUARDED_RULES:
            candidates = stale_run_ids_with_guard_candidates(verdicts)
            if candidates:
                protected = frozenset(
                    run_id for run_id in candidates
                    if gh_run_has_in_progress_jobs(repo, run_id)
                )
                if protected:
                    verdicts = triage(runs, default_branch=args.default_branch,
                                      tip_sha=tip_sha, latest_pr=_latest_pr,
                                      rules=rules, protected_run_ids=protected,
                                      r3_events=r3_events)
    except TriageInvariantError as exc:
        print(f"[ci-queue-triage] 不变量被破坏：{exc}", file=sys.stderr)
        return 2
    except TriageError as exc:
        # triage 内的反查（gh_latest_pr / gh_run_has_in_progress_jobs）也可能
        # 失败（网络断等）——统一错误消息路径，不让异常裸逃逸。
        print(f"[ci-queue-triage] 失败：{exc}", file=sys.stderr)
        return 1

    stale = [v for v in verdicts if v.stale]
    if args.json:
        print(json.dumps(to_json_payload(verdicts, repo=repo, default_branch=args.default_branch,
                                         tip_sha=tip_sha), ensure_ascii=False, indent=2))
    else:
        print(format_report(verdicts, repo=repo, default_branch=args.default_branch,
                            tip_sha=tip_sha, apply_mode=args.apply))

    if args.apply and stale:
        # 进度信息一律走 stderr：--json 模式下 stdout 必须保持单一 JSON 文档
        # （stdout 即契约）；人类可读模式的清单已在上方 stdout，进度走 stderr
        # 不破坏两条流各自的契约。循环只迭代 stale 清单：force-cancel 回退
        # 因此只可能发生在建议清单内的运行上。
        print(f"--apply：开始取消以上 {len(stale)} 条（不碰保留清单）…", file=sys.stderr)
        failures = 0
        # F365：R2/R3 受守卫候选在实际取消瞬间重查 jobs（快照之后的 queued→in_progress
        # 变化不得再被按旧清单取消）；查询失败保守跳过（fail-closed）。
        guarded_ids = set(stale_run_ids_with_guard_candidates(verdicts))
        for verdict in stale:
            try:
                pre_check: Callable[[str, int], bool] | None = None
                if verdict.run.run_id in guarded_ids:
                    def pre_check(r: str, rid: int) -> bool:
                        try:
                            return not gh_run_has_in_progress_jobs(r, rid)
                        except TriageError as exc:
                            print(
                                f"  run {rid} 取消前守卫查询失败（保守跳过）：{exc}",
                                file=sys.stderr,
                            )
                            return False
                outcome = cancel_with_landing_check(
                    repo, verdict.run.run_id, pre_cancel_check=pre_check,
                )
                if outcome == "skipped-protected":
                    print(f"  已跳过 run {verdict.run.run_id}（取消前复核命中在途作业保护）",
                          file=sys.stderr)
                elif outcome == "force-cancelled":
                    print(f"  已强制取消 run {verdict.run.run_id}（常规取消未落地）",
                          file=sys.stderr)
                else:
                    print(f"  已取消 run {verdict.run.run_id}", file=sys.stderr)
            except TriageError as exc:
                failures += 1
                print(f"  取消 run {verdict.run.run_id} 失败：{exc}", file=sys.stderr)
        if failures:
            print(f"[ci-queue-triage] {failures} 条取消失败", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
