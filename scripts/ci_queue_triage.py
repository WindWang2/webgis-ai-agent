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

三条过期规则：
  R1 运行所属 PR 分支的最新 PR 已合并或关闭（head_branch 非默认分支时反查
     ``gh pr list --head <branch> --state all``，取编号最大的一条；无 PR 的
     分支无法判定，保守保留）。
  R2 默认分支（master）上的运行提交不是当前 origin/<default> 头部。push 与
     schedule/workflow_dispatch 都可能落在被取代的提交上——schedule 运行的
     head_branch 恒为默认分支、只能按 SHA 判新度（12-16 分诊实测即按此口径
     取消过被取代的 nightly）。
  R3 同一工作流对同一提交存在多条活动运行时，只保留最早一条，其余过期。

提交比较一律使用完整 40 位十六进制哈希：gh 返回的 head_sha 与 origin 头部
均经 FULL_SHA_RE 校验，禁止短哈希/前缀比较；任一侧校验不过即跳过比较、
保留运行并打印告警，绝不误取消（TriageInvariantError → 退出码 2）。

用法：
  python scripts/ci_queue_triage.py             # 只打印建议清单（只读）
  python scripts/ci_queue_triage.py --json      # 机器可读输出（stdout 即契约，
                                                # --apply 的进度信息走 stderr）
  python scripts/ci_queue_triage.py --apply     # 取消建议清单中的过期运行

退出码：0 成功（含建议清单为空）；1 gh 调用失败；2 内部不变量被破坏
（如 40 位哈希校验失败）。需在仓库检出内运行（gh 由 origin remote 解析
仓库，或显式传 --repo）。单次扫描上限 200 条运行，覆盖排队积压场景。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Callable

# 活动状态全集（REST 枚举里 completed 之外的全部；requested 极少见，一并纳入）
ACTIVE_STATUSES = frozenset({"queued", "pending", "waiting", "in_progress", "requested"})
# 提交比较必须完整 40 位（禁止位数不一致的短哈希比较——位数不同一律拒绝比较）
FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
# gh 已合并/已关闭的 PR state（gh pr list --json state 输出大写枚举）
DEAD_PR_STATES = frozenset({"MERGED", "CLOSED"})
GH_TIMEOUT_SECONDS = 60
RUN_SCAN_LIMIT = 200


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
class Verdict:
    """单条运行的三规则判定结果。stale=False 时 reason 为空串。"""

    run: Run
    stale: bool
    reason: str
    warning: str  # 保留但带告警（如 SHA 非 40 位无法比较）；无告警为空串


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


def triage(
    runs: list[Run],
    *,
    default_branch: str,
    tip_sha: str,
    latest_pr: Callable[[str], tuple[int, str] | None],
) -> list[Verdict]:
    """对活动运行逐条套用 R1/R2/R3。runs 需已按创建时间升序（parse 保证）。"""
    if not FULL_SHA_RE.match(tip_sha):
        raise TriageInvariantError(
            f"origin/{default_branch} 头部不是完整 40 位哈希：{tip_sha!r}——拒绝分诊"
        )
    verdicts: list[Verdict] = []
    earliest: dict[tuple[str, str], Run] = {}
    for run in runs:
        reasons: list[str] = []
        warning = ""
        key = (run.workflow, run.head_sha)
        first = earliest.get(key)
        if first is not None:
            # R3 已判过期（重复）：不再重复反查 PR / 比对头部，理由以 R3 为准
            reasons.append(f"R3 与 run {first.run_id} 同工作流同提交重复（保留最早一条）")
        else:
            earliest[key] = run
            if run.head_branch == default_branch:
                # R2：默认分支上的运行（push/schedule/dispatch）按 SHA 与头部比较。
                # 位数不足 40 时禁止比较（防止短哈希误判），保留并告警。
                if not FULL_SHA_RE.match(run.head_sha):
                    warning = f"head_sha 非完整 40 位（{run.head_sha or '空'}），R2 跳过比较并保留"
                elif run.head_sha != tip_sha:
                    reasons.append(
                        f"R2 默认分支运行提交不是 origin/{default_branch} 头部"
                        f"（{run.head_sha[:12]}… ≠ {tip_sha[:12]}…）"
                    )
            else:
                # R1：PR 分支反查最新 PR（编号最大的一条；无 PR 无法判定 → 保留）
                pr = latest_pr(run.head_branch)
                if pr is not None:
                    number, state = pr
                    if state in DEAD_PR_STATES:
                        reasons.append(
                            f"R1 分支 {run.head_branch} 的 PR #{number} 已"
                            f"{'合并' if state == 'MERGED' else '关闭'}"
                        )
        reason = "；".join(reasons)
        verdicts.append(Verdict(run=run, stale=bool(reason), reason=reason, warning=warning))
    return verdicts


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


def _gh_json(args: list[str]) -> Any:
    return json.loads(_gh_text(args))


def gh_repo_slug(repo: str | None) -> str:
    """显式 --repo 优先；否则由 gh 按 origin remote 解析。"""
    if repo:
        return repo
    return _gh_text(["repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"])


def gh_default_branch_tip(repo: str, default_branch: str) -> str:
    """origin/<default> 头部的完整 40 位哈希（gh api 保证与远端一致）。"""
    tip = _gh_text(["api", f"repos/{repo}/commits/{default_branch}", "--jq", ".sha"])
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


@lru_cache(maxsize=None)
def gh_latest_pr(repo: str, branch: str) -> tuple[int, str] | None:
    """分支 → 最新 PR（编号最大）。同分支多运行只反查一次。"""
    rows = _gh_json(
        ["pr", "list", "--repo", repo, "--head", branch, "--state", "all",
         "--limit", "50", "--json", "number,state"]
    )
    if not rows:
        return None
    latest = max(rows, key=lambda row: row["number"])
    return int(latest["number"]), str(latest["state"])


def gh_cancel_run(repo: str, run_id: int) -> None:
    _gh_text(["run", "cancel", str(run_id), "--repo", repo])


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default=None, help="owner/repo（缺省由 gh 按 origin remote 解析）")
    parser.add_argument("--default-branch", default="master", help="默认分支（R2 的比较基准，缺省 master）")
    parser.add_argument("--json", action="store_true", help="机器可读输出（JSON）")
    parser.add_argument("--apply", action="store_true", help="取消建议清单中的过期运行（默认只打印）")
    args = parser.parse_args(argv)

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

    def _latest_pr(branch: str) -> tuple[int, str] | None:
        return gh_latest_pr(repo, branch)

    try:
        verdicts = triage(runs, default_branch=args.default_branch, tip_sha=tip_sha,
                          latest_pr=_latest_pr)
    except TriageInvariantError as exc:
        print(f"[ci-queue-triage] 不变量被破坏：{exc}", file=sys.stderr)
        return 2
    except TriageError as exc:
        # triage 内的反查（gh_latest_pr）也可能失败（网络断等）——统一错误
        # 消息路径，不让异常裸逃逸。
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
        # 不破坏两条流各自的契约。
        print(f"--apply：开始取消以上 {len(stale)} 条（不碰保留清单）…", file=sys.stderr)
        failures = 0
        for verdict in stale:
            try:
                gh_cancel_run(repo, verdict.run.run_id)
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
