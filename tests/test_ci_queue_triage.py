"""scripts/ci_queue_triage.py 的分诊规则回归（固定夹具，不触网）。

覆盖任务书要求的三类过期运行判定：
  R1 PR 分支的最新 PR 已合并/关闭 → 过期；
  R2 默认分支运行提交 ≠ origin/master 头部 → 过期（push 与 schedule 同规）；
  R3 同工作流同提交重复运行 → 只保留最早一条；
以及：头部运行不被误判（push@tip / schedule@tip / OPEN PR / 无 PR 分支）、
完整 40 位哈希守卫（短哈希拒绝比较、禁止前缀比较）、--apply 只取消过期清单。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "ci_queue_triage.py"

# 真实基线哈希（origin/master @ b828b3f90，40 位）与一个确定的旧提交哈希
TIP = "b828b3f904d042294cdb510bf13ff3ad5c567433"
OLD = "314a441fa" + "0" * 31

REPO_SLUG = "WindWang2/webgis-ai-agent"


def _load_script():
    name = "ci_queue_triage_under_test"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # dataclass 解析注解要求模块已注册进 sys.modules（否则 exec_module 抛
    # AttributeError: 'NoneType' object has no attribute '__dict__'）
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod():
    return _load_script()


def _run(
    mod,
    run_id: int,
    *,
    branch: str = "master",
    sha: str = TIP,
    workflow: str = "CI/CD Pipeline",
    event: str = "push",
    status: str = "queued",
    created: str = "2026-12-16T08:46:11Z",
):
    return mod.Run(
        run_id=run_id,
        workflow=workflow,
        head_branch=branch,
        head_sha=sha,
        event=event,
        status=status,
        created_at=created,
        display_title=f"run {run_id}",
        url=f"https://example.invalid/run/{run_id}",
    )


def _triage(mod, runs, *, tip: str = TIP, pr_map: dict[str, tuple[int, str]] | None = None):
    pr_map = pr_map or {}
    return mod.triage(
        runs,
        default_branch="master",
        tip_sha=tip,
        # 反查按运行（而非仅分支名）进行（F169）；夹具仍按分支名映射
        latest_pr=lambda run: pr_map.get(run.head_branch),
    )


def _stale_ids(verdicts):
    return [v.run.run_id for v in verdicts if v.stale]


# ---------------------------------------------------------------------------
# R1：PR 分支的最新 PR 已合并 / 已关闭
# ---------------------------------------------------------------------------


def test_rule1_run_on_merged_pr_branch_is_stale(mod):
    runs = [_run(mod, 1, branch="feat/merged-a", event="pull_request")]
    verdicts = _triage(mod, runs, pr_map={"feat/merged-a": (2456, "MERGED")})
    assert _stale_ids(verdicts) == [1]
    assert "R1" in verdicts[0].reason and "#2456" in verdicts[0].reason


def test_rule1_run_on_closed_pr_branch_is_stale(mod):
    runs = [_run(mod, 2, branch="fix/closed-b", event="pull_request")]
    verdicts = _triage(mod, runs, pr_map={"fix/closed-b": (2400, "CLOSED")})
    assert _stale_ids(verdicts) == [2]
    assert "已关闭" in verdicts[0].reason


def test_rule1_run_on_open_pr_branch_is_kept(mod):
    """头部运行不误判：OPEN PR 的分支运行必须保留。"""
    runs = [_run(mod, 3, branch="feat/qa-open-api-scenes", event="pull_request")]
    verdicts = _triage(mod, runs, pr_map={"feat/qa-open-api-scenes": (2462, "OPEN")})
    assert _stale_ids(verdicts) == []


def test_rule1_branch_without_pr_is_kept(mod):
    """无 PR 的分支（如 release/**）无法判定，保守保留。"""
    runs = [_run(mod, 4, branch="release/2.0", event="push")]
    verdicts = _triage(mod, runs)
    assert _stale_ids(verdicts) == []


# ---------------------------------------------------------------------------
# R2：默认分支运行提交不是 origin/master 头部
# ---------------------------------------------------------------------------


def test_rule2_master_push_run_on_old_commit_is_stale(mod):
    runs = [_run(mod, 10, branch="master", event="push", sha=OLD)]
    verdicts = _triage(mod, runs)
    assert _stale_ids(verdicts) == [10]
    assert "R2" in verdicts[0].reason


def test_rule2_master_schedule_run_on_old_commit_is_stale(mod):
    """schedule 运行 head_branch 恒为默认分支，只能按 SHA 判新度（12-16 口径）。"""
    runs = [_run(mod, 11, branch="master", event="schedule", sha=OLD)]
    verdicts = _triage(mod, runs)
    assert _stale_ids(verdicts) == [11]


def test_head_runs_at_tip_are_not_misjudged(mod):
    """头部运行不误判：push@tip 与 schedule@tip 都保留。"""
    runs = [
        _run(mod, 12, branch="master", event="push", sha=TIP, created="2026-12-16T08:46:11Z"),
        _run(mod, 13, branch="master", event="schedule", sha=TIP,
             workflow="quality-e2e", created="2026-12-16T13:38:19Z"),
    ]
    verdicts = _triage(mod, runs)
    assert _stale_ids(verdicts) == []


def test_full_sha_comparison_rejects_prefix_match(mod):
    """禁止前缀比较：run SHA 只与 tip 前 8 位相同也必须判过期。"""
    prefix_only_sha = TIP[:8] + "0" * 32
    assert prefix_only_sha != TIP
    runs = [_run(mod, 14, branch="master", event="push", sha=prefix_only_sha)]
    verdicts = _triage(mod, runs)
    assert _stale_ids(verdicts) == [14]


def test_short_sha_run_is_kept_with_warning(mod):
    """位数不足 40 的运行 SHA：拒绝比较（不误取消），保留并带告警。"""
    runs = [_run(mod, 15, branch="master", event="push", sha=TIP[:8])]
    verdicts = _triage(mod, runs)
    assert _stale_ids(verdicts) == []
    assert "40 位" in verdicts[0].warning


def test_short_tip_sha_aborts_triage(mod):
    """origin 头部本身不是 40 位 → 内部不变量错误，拒绝分诊。"""
    runs = [_run(mod, 16, branch="master", event="push", sha=OLD)]
    with pytest.raises(mod.TriageInvariantError):
        _triage(mod, runs, tip=TIP[:12])


# ---------------------------------------------------------------------------
# R3：同工作流同提交重复运行只保留最早一条
# ---------------------------------------------------------------------------


def test_rule3_duplicate_runs_keep_earliest(mod):
    runs = [
        _run(mod, 21, branch="master", event="schedule", sha=TIP, workflow="quality-e2e",
             created="2026-12-16T13:38:19Z"),
        _run(mod, 22, branch="master", event="schedule", sha=TIP, workflow="quality-e2e",
             created="2026-12-17T02:30:00Z"),
    ]
    verdicts = _triage(mod, runs)
    assert _stale_ids(verdicts) == [22]
    assert "R3" in verdicts[1].reason and "21" in verdicts[1].reason


def test_rule3_same_sha_different_workflow_both_kept(mod):
    """不同工作流对同一提交各一条是正常头部组合（Pipeline + quality-e2e）。"""
    runs = [
        _run(mod, 23, branch="master", event="push", sha=TIP, workflow="CI/CD Pipeline"),
        _run(mod, 24, branch="master", event="schedule", sha=TIP, workflow="quality-e2e"),
    ]
    verdicts = _triage(mod, runs)
    assert _stale_ids(verdicts) == []


# ---------------------------------------------------------------------------
# gh 行解析与 CLI（monkeypatch 薄封装，不触网）
# ---------------------------------------------------------------------------


def test_parse_active_runs_filters_completed(mod):
    rows = [
        {"databaseId": 31, "status": "completed", "headBranch": "master", "headSha": TIP,
         "workflowName": "contract", "event": "push", "createdAt": "2026-12-16T08:46:11Z",
         "displayTitle": "t", "url": "u"},
        {"databaseId": 32, "status": "queued", "headBranch": "master", "headSha": OLD,
         "workflowName": "CI/CD Pipeline", "event": "push", "createdAt": "2026-12-16T09:00:00Z",
         "displayTitle": "t", "url": "u"},
        {"databaseId": 33, "status": "in_progress", "headBranch": "master", "headSha": OLD,
         "workflowName": "CI/CD Pipeline", "event": "push", "createdAt": "2026-12-16T08:00:00Z",
         "displayTitle": "t", "url": "u"},
    ]
    runs = mod.parse_active_runs(rows)
    assert [r.run_id for r in runs] == [33, 32]  # completed 被滤掉；按创建时间升序


def test_main_dry_run_prints_suggestions_and_cancels_nothing(mod, monkeypatch, capsys):
    runs = [
        _run(mod, 41, branch="feat/merged-a", event="pull_request", sha=OLD),
        _run(mod, 42, branch="master", event="push", sha=TIP),
    ]
    cancelled: list[int] = []
    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: runs)
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, branch: TIP)
    monkeypatch.setattr(mod, "gh_latest_pr", lambda repo, branch: (2456, "MERGED"))
    monkeypatch.setattr(mod, "gh_cancel_run", lambda repo, run_id: cancelled.append(run_id))

    assert mod.main([]) == 0
    out = capsys.readouterr().out
    assert "[过期]" in out and "[保留]" in out
    assert "gh run cancel 41" in out
    assert cancelled == []  # 默认只读：不执行任何取消


def test_main_json_output_lists_stale_ids(mod, monkeypatch, capsys):
    runs = [_run(mod, 43, branch="master", event="push", sha=OLD)]
    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: runs)
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, branch: TIP)
    monkeypatch.setattr(mod, "gh_latest_pr", lambda repo, branch: None)
    # R2 候选会触发在途守卫实测（WP4）：无进行中作业 → 建议清单不变。
    monkeypatch.setattr(mod, "gh_run_has_in_progress_jobs", lambda repo, run_id: False)

    import json

    assert mod.main(["--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["stale_ids"] == [43]
    assert payload["tip_sha"] == TIP


def test_main_apply_cancels_only_stale_list(mod, monkeypatch, capsys):
    runs = [
        _run(mod, 44, branch="feat/merged-a", event="pull_request", sha=OLD),  # R1 过期
        _run(mod, 45, branch="master", event="push", sha=TIP),                 # 头部保留
        _run(mod, 46, branch="master", event="schedule", sha=OLD),             # R2 过期
    ]
    cancelled: list[int] = []
    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: runs)
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, branch: TIP)
    monkeypatch.setattr(mod, "gh_latest_pr", lambda repo, branch: (2456, "MERGED"))
    monkeypatch.setattr(mod, "gh_cancel_run", lambda repo, run_id: cancelled.append(run_id))
    # R2 候选（46）触发在途守卫实测：无进行中作业 → 建议清单不变。
    monkeypatch.setattr(mod, "gh_run_has_in_progress_jobs", lambda repo, run_id: False)
    # 落地复核（WP3）：常规取消后状态查询返回 completed（已落地）→ 不回退；
    # 复核间隔压成 0 避免真实 sleep。
    monkeypatch.setattr(mod, "gh_run_status", lambda repo, run_id: "completed")
    monkeypatch.setattr(mod, "gh_force_cancel_run",
                        lambda repo, run_id: (_ for _ in ()).throw(AssertionError("不应回退")))
    monkeypatch.setattr(mod, "CANCEL_VERIFY_DELAYS_SECONDS", (0.0,))

    assert mod.main(["--apply"]) == 0
    assert cancelled == [44, 46]  # 只取消建议清单；头部运行 45 不被碰
    captured = capsys.readouterr()
    assert "已取消 run 44" in captured.err and "已取消 run 46" in captured.err
    assert "已取消" not in captured.out  # 取消进度不污染 stdout（P1-1）
    assert "[过期]" in captured.out and "[保留]" in captured.out


def test_main_empty_queue_reports_clean(mod, monkeypatch, capsys):
    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: [])
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, branch: TIP)

    assert mod.main([]) == 0
    assert "建议清单为空" in capsys.readouterr().out


def test_main_gh_failure_returns_one(mod, monkeypatch, capsys):
    def _boom(repo):
        raise mod.TriageError("gh 假性网络 EOF")

    monkeypatch.setattr(mod, "gh_repo_slug", _boom)
    assert mod.main([]) == 1
    assert "gh 假性网络 EOF" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# 清偿面回归（独立 review P1-1/P2-1/P2-2/P2-3/P3-4）：退出码契约与
# gh 行数据异常的降级路径
# ---------------------------------------------------------------------------


def test_main_tip_invariant_returns_two(mod, monkeypatch, capsys):
    """40 位哈希守卫在 gh 出口（gh_default_branch_tip）触发 → 退出码 2，
    与 triage() 内同一守卫的出口一致（P2-1）。"""
    def _bad_tip(repo, branch):
        raise mod.TriageInvariantError("origin/master 头部不是完整 40 位哈希")

    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: [])
    monkeypatch.setattr(mod, "gh_default_branch_tip", _bad_tip)
    assert mod.main([]) == 2
    assert "不变量被破坏" in capsys.readouterr().err


def test_main_apply_partial_failure_returns_one(mod, monkeypatch, capsys):
    """--apply 单条取消失败 → 整体退出码 1（其余成功取消不受影响）。"""
    runs = [
        _run(mod, 51, branch="feat/merged-a", event="pull_request", sha=OLD),
        _run(mod, 52, branch="master", event="push", sha=TIP),
    ]
    cancelled: list[int] = []

    def _flaky_cancel(repo, run_id):
        if run_id == 51:
            raise mod.TriageError("取消超时")
        cancelled.append(run_id)

    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: runs)
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, branch: TIP)
    monkeypatch.setattr(mod, "gh_latest_pr", lambda repo, branch: (2456, "MERGED"))
    monkeypatch.setattr(mod, "gh_cancel_run", _flaky_cancel)
    monkeypatch.setattr(mod, "gh_run_status", lambda repo, run_id: "completed")
    monkeypatch.setattr(mod, "CANCEL_VERIFY_DELAYS_SECONDS", (0.0,))
    assert mod.main(["--apply"]) == 1
    assert cancelled == []  # 只有清单内 51 一条、且它失败
    assert "取消超时" in capsys.readouterr().err


def test_main_json_apply_stdout_is_pure_json(mod, monkeypatch, capsys):
    """--json --apply 组合：stdout 必须是单一 JSON 文档，取消进度走 stderr（P1-1）。"""
    import json

    runs = [
        _run(mod, 53, branch="feat/merged-a", event="pull_request", sha=OLD),
        _run(mod, 54, branch="master", event="push", sha=TIP),
    ]
    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: runs)
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, branch: TIP)
    monkeypatch.setattr(mod, "gh_latest_pr", lambda repo, branch: (2456, "MERGED"))
    monkeypatch.setattr(mod, "gh_cancel_run", lambda repo, run_id: None)
    monkeypatch.setattr(mod, "gh_run_status", lambda repo, run_id: "completed")
    monkeypatch.setattr(mod, "CANCEL_VERIFY_DELAYS_SECONDS", (0.0,))

    assert mod.main(["--json", "--apply"]) == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)  # 不抛 Extra data = stdout 纯净
    assert payload["stale_ids"] == [53]
    assert "已取消 run 53" in captured.err
    assert "已取消" not in captured.out


def test_gh_row_anomalies_degrade_without_crash(mod):
    """gh 行数据异常不崩（P2-3）：headSha=null → 空串保留并告警；缺
    databaseId 的活动行跳过（warn 回调收到提示）；createdAt 缺失在 R3
    排序中按最晚处理（有据可查的重复运行被保留）。"""
    rows = [
        {"databaseId": 61, "status": "queued", "headBranch": "master",
         "headSha": None, "workflowName": "CI/CD Pipeline", "event": "push",
         "createdAt": "2026-12-16T08:46:11Z", "displayTitle": "t", "url": "u"},
        {"databaseId": None, "status": "queued", "headBranch": "master",
         "headSha": OLD, "workflowName": "CI/CD Pipeline", "event": "push",
         "createdAt": "2026-12-16T09:00:00Z", "displayTitle": "t", "url": "u"},
        {"databaseId": 63, "status": "queued", "headBranch": "master",
         "headSha": TIP, "workflowName": "quality-e2e", "event": "schedule",
         "createdAt": None, "displayTitle": "t", "url": "u"},
    ]
    warnings: list[str] = []
    runs = mod.parse_active_runs(rows, warn=warnings.append)
    assert [r.run_id for r in runs] == [61, 63]  # 62 缺 id 被跳过
    assert any("databaseId" in w for w in warnings)
    assert runs[0].head_sha == ""  # null → 空串，不崩

    verdicts = _triage(mod, runs)
    by_id = {v.run.run_id: v for v in verdicts}
    assert not by_id[61].stale and "40 位" in by_id[61].warning
    assert not by_id[63].stale  # createdAt 缺失但唯一运行，不受 R3 影响

    dup = [
        _run(mod, 64, branch="master", event="schedule", sha=TIP,
             workflow="quality-e2e", created="2026-12-17T02:30:00Z"),
        mod.Run(run_id=65, workflow="quality-e2e", head_branch="master",
                head_sha=TIP, event="schedule", status="queued",
                created_at="", display_title="t", url="u"),  # 时间未知
    ]
    dup_verdicts = _triage(mod, sorted(dup, key=lambda r: (not r.created_at, r.created_at, r.run_id)))
    assert _stale_ids(dup_verdicts) == [65]  # 时间未知的重复运行被判过期（保守取消）


# ---------------------------------------------------------------------------
# WP3：gh 读接口有界重试（指数退避 ≤5 次；取消命令不重试；坏 JSON 收敛进
# TriageError 退出码契约）——12-18 夜 4 次分诊 3 次因 TLS handshake timeout
# 整体中止的根因修复
# ---------------------------------------------------------------------------


def test_gh_json_retries_transient_failures_then_succeeds(mod, monkeypatch):
    """瞬时失败（TLS handshake timeout）：指数退避重试后成功。"""
    import json as _json

    rows = [{"databaseId": 70, "status": "queued", "headBranch": "master",
             "headSha": TIP, "workflowName": "contract", "event": "push",
             "createdAt": "2026-12-18T15:55:23Z", "displayTitle": "t", "url": "u"}]
    calls: list[list[str]] = []

    def _flaky(args):
        calls.append(list(args))
        if len(calls) < 3:
            raise mod.TriageError(f"gh 执行失败: gh {' '.join(args)}: TLS handshake timeout")
        return _json.dumps(rows)

    monkeypatch.setattr(mod, "_gh_text", _flaky)
    sleeps: list[float] = []
    out = mod._gh_json(["run", "list"], attempts=5, base_delay=1.0, sleep=sleeps.append)
    assert [r["databaseId"] for r in out] == [70]
    assert len(calls) == 3  # 失败 2 次后第 3 次成功
    assert sleeps == [1.0, 2.0]  # 指数退避 1s → 2s


def test_gh_json_retry_exhausted_raises_triage_error(mod, monkeypatch):
    """重试耗尽：最后一个瞬时错误原样抛出（TriageError → 退出码 1）。"""

    def _always(args):
        raise mod.TriageError(f"gh 执行失败: gh {' '.join(args)}: connection reset")

    monkeypatch.setattr(mod, "_gh_text", _always)
    attempts: list[int] = []
    with pytest.raises(mod.TriageError):
        mod._gh_json(["run", "list"], attempts=4, base_delay=0,
                     sleep=lambda s: attempts.append(s))
    assert len(attempts) == 3  # 4 次尝试之间退避 3 次


def test_gh_json_does_not_retry_client_errors(mod, monkeypatch):
    """确定性 4xx（HTTP 404）不重试：一次失败即抛。"""
    calls: list[list[str]] = []

    def _client_err(args):
        calls.append(list(args))
        raise mod.TriageError(f"gh 退出码 1: gh {' '.join(args)}\nHTTP 404 Not Found")

    monkeypatch.setattr(mod, "_gh_text", _client_err)
    with pytest.raises(mod.TriageError):
        mod._gh_json(["api", "repos/x/y"], attempts=5, base_delay=0, sleep=lambda s: None)
    assert len(calls) == 1


def test_gh_json_retries_truncated_json_then_wraps_garbage(mod, monkeypatch):
    """坏 JSON 也走重试（瞬时截断可自愈）；耗尽后收敛为 TriageError 而非裸 ValueError。"""
    payloads = iter(['{"broken', '[]'])

    def _truncated(args):
        return next(payloads)

    monkeypatch.setattr(mod, "_gh_text", _truncated)
    assert mod._gh_json(["run", "list"], attempts=5, base_delay=0, sleep=lambda s: None) == []

    def _garbage(args):
        return "not json at all"

    monkeypatch.setattr(mod, "_gh_text", _garbage)
    with pytest.raises(mod.TriageError):
        mod._gh_json(["run", "list"], attempts=2, base_delay=0, sleep=lambda s: None)


def test_main_gh_retry_exhausted_aborts_and_cancels_nothing(mod, monkeypatch, capsys):
    """重试耗尽 → 整体中止（退出码 1），--apply 也不取消任何运行。"""
    import json as _json

    calls: list[list[str]] = []

    def _flaky_then_ok(args):
        calls.append(list(args))
        if args[:2] == ["run", "list"]:
            raise mod.TriageError(f"gh 执行失败: gh {' '.join(args)}: TLS handshake timeout")
        if args[:2] == ["repo", "view"]:
            return _json.dumps({"nameWithOwner": REPO_SLUG})
        return TIP  # api commits

    monkeypatch.setattr(mod, "_gh_text", _flaky_then_ok)
    monkeypatch.setattr(mod, "GH_RETRY_ATTEMPTS", 3)  # 调用时解析 → 可整体压缩
    monkeypatch.setattr(mod, "GH_RETRY_BASE_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(mod, "gh_latest_pr", lambda repo, branch: None)
    cancelled: list[int] = []
    monkeypatch.setattr(mod, "gh_cancel_run", lambda repo, run_id: cancelled.append(run_id))

    assert mod.main(["--apply", "--repo", REPO_SLUG]) == 1
    assert cancelled == []  # 扫描阶段失败 → 整体中止，不取消任何运行
    assert "重试" in capsys.readouterr().err


def test_cancel_command_itself_is_not_retried(mod, monkeypatch, capsys):
    """--apply 的取消命令失败 → 不自动重试（单条计 1 次失败，循环继续）。"""
    runs = [_run(mod, 81, branch="feat/merged-a", event="pull_request", sha=OLD)]
    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: runs)
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, branch: TIP)
    monkeypatch.setattr(mod, "gh_latest_pr", lambda repo, branch: (2456, "MERGED"))
    cancel_calls: list[int] = []

    def _cancel_boom(repo, run_id):
        cancel_calls.append(run_id)
        raise mod.TriageError("gh 退出码 1: gh run cancel: HTTP 409 Conflict")

    monkeypatch.setattr(mod, "gh_cancel_run", _cancel_boom)
    assert mod.main(["--apply"]) == 1
    assert cancel_calls == [81]  # 只调用一次，无自动重试
    assert "409" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# WP3：常规取消未落地 → force-cancel 回退（12-17 夜 7 条卡排队的实测）
# ---------------------------------------------------------------------------


def test_cancel_with_landing_check_lands_normally(mod):
    """常规取消后状态离开活动集 → 不回退，返回 cancelled。"""
    delays: list[float] = []
    statuses = iter(["queued", "completed"])  # 取消后短暂仍 queued → 落地

    def _status(repo, run_id):
        return next(statuses)

    outcome = mod.cancel_with_landing_check(
        REPO_SLUG, 91,
        cancel=lambda repo, run_id: None,
        force_cancel=lambda repo, run_id: (_ for _ in ()).throw(AssertionError("不应回退")),
        run_status=_status,
        sleep=delays.append,
        verify_delays=(3.0, 7.0),
    )
    assert outcome == "cancelled"
    assert delays == [3.0]  # 第一次复核即落地，不再等第二次


def test_cancel_with_landing_check_falls_back_to_force_cancel(mod, capsys):
    """状态两次复核仍在活动集 → 恰好回退一次 force-cancel；回退后仍未见落地
    只告警不失败（review P2-3：已下达的强制取消不因复核时序误报）。"""
    sleeps: list[float] = []
    forced: list[int] = []
    outcome = mod.cancel_with_landing_check(
        REPO_SLUG, 92,
        cancel=lambda repo, run_id: None,
        force_cancel=lambda repo, run_id: forced.append(run_id),
        run_status=lambda repo, run_id: "queued",
        sleep=sleeps.append,
        verify_delays=(10.0, 10.0),
    )
    assert outcome == "force-cancelled"
    assert sleeps == [10.0, 10.0]
    assert forced == [92]
    assert "仍未见落地" in capsys.readouterr().err


def test_cancel_with_landing_check_empty_status_is_not_landed(mod, capsys):
    """状态查询返回空串 = 未知 → 不误判为已落地，照常回退（review P2-3）。"""
    forced: list[int] = []
    outcome = mod.cancel_with_landing_check(
        REPO_SLUG, 93,
        cancel=lambda repo, run_id: None,
        force_cancel=lambda repo, run_id: forced.append(run_id),
        run_status=lambda repo, run_id: "",
        sleep=lambda s: None,
        verify_delays=(0.0,),
    )
    assert outcome == "force-cancelled"
    assert forced == [93]
    assert "未知" in capsys.readouterr().err


def test_main_apply_force_cancel_failure_returns_one(mod, monkeypatch, capsys):
    """force-cancel 回退本身失败 → 计 1 条失败、整体退出码 1（契约覆盖）。"""
    runs = [_run(mod, 94, branch="feat/merged-a", event="pull_request", sha=OLD)]
    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: runs)
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, branch: TIP)
    monkeypatch.setattr(mod, "gh_latest_pr", lambda repo, branch: (2456, "MERGED"))
    monkeypatch.setattr(mod, "gh_run_has_in_progress_jobs", lambda repo, run_id: False)
    monkeypatch.setattr(mod, "gh_cancel_run", lambda repo, run_id: None)
    monkeypatch.setattr(mod, "gh_run_status", lambda repo, run_id: "queued")  # 永不落地

    def _force_boom(repo, run_id):
        raise mod.TriageError("force-cancel 被拒绝 (HTTP 409)")

    monkeypatch.setattr(mod, "gh_force_cancel_run", _force_boom)
    monkeypatch.setattr(mod, "CANCEL_VERIFY_DELAYS_SECONDS", (0.0,))
    assert mod.main(["--apply"]) == 1
    assert "409" in capsys.readouterr().err


def test_is_transient_gh_error_classification(mod):
    """403+限流放行重试；裸 4xx 语义错误不重试（review P3 测试缺口）。"""
    assert mod._is_transient_gh_error(mod.TriageError("HTTP 403 ... rate limit exceeded")) is True
    assert mod._is_transient_gh_error(mod.TriageError("gh 退出码 1: HTTP 403 Forbidden")) is False
    assert mod._is_transient_gh_error(mod.TriageError("gh 退出码 1: HTTP 404 Not Found")) is False
    assert mod._is_transient_gh_error(mod.TriageError("TLS handshake timeout")) is True
    assert mod._is_transient_gh_error(mod.TriageError("connection reset by peer")) is True


def test_guard_probe_filters_in_progress_jobs_only(mod, monkeypatch):
    """守卫探测只认 status=in_progress 的 job（review P2-1：全 queued 的积压
    运行不受保护，R2/R3 对主打场景保持有效）。"""
    captured: dict[str, str] = {}

    def _capture(args):
        captured["jq"] = args[-1]
        return "2"

    monkeypatch.setattr(mod, "_gh_text", _capture)
    assert mod.gh_run_has_in_progress_jobs(REPO_SLUG, 95) is True
    assert 'select(.status == "in_progress")' in captured["jq"]
    assert 'select(.status != "completed")' not in captured["jq"]


def test_r3_does_not_kill_head_push_run_sharing_merge_sha(mod):
    """对抗推演（review P2-2）：PR 的 pull_request 运行与合并后的 master
    push 运行共享同一 merge-commit SHA——修复前 R3 键不含 event，会把
    后创建的头部 push run 当成 PR run 的重复取消之（而 pull_request 运行
    永不触发部署）；修复后 push run 保留、PR run 按 R1 正常判过期。"""
    runs = [
        _run(mod, 120, branch="feat/merged-a", event="pull_request", sha=TIP,
             workflow="CI/CD Pipeline", created="2026-12-18T15:40:00Z"),
        _run(mod, 121, branch="master", event="push", sha=TIP,
             workflow="CI/CD Pipeline", created="2026-12-18T15:55:00Z"),
    ]
    verdicts = _triage(mod, runs, pr_map={"feat/merged-a": (2471, "MERGED")})
    assert _stale_ids(verdicts) == [120]  # 只有 PR run 过期（R1）；头部 push run 保留
    assert verdicts[0].rule == "R1"
    assert verdicts[1].stale is False


def test_main_apply_falls_back_to_force_cancel_when_not_landing(mod, monkeypatch, capsys):
    """--apply 端到端：常规取消不落地 → 自动 force-cancel；头部运行零触碰。"""
    runs = [
        _run(mod, 82, branch="feat/merged-a", event="pull_request", sha=OLD),
        _run(mod, 83, branch="master", event="push", sha=TIP),
    ]
    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: runs)
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, branch: TIP)
    monkeypatch.setattr(mod, "gh_latest_pr", lambda repo, branch: (2456, "MERGED"))
    cancelled: list[int] = []
    monkeypatch.setattr(mod, "gh_cancel_run", lambda repo, run_id: cancelled.append(run_id))
    monkeypatch.setattr(mod, "gh_run_status", lambda repo, run_id: "queued")  # 永不落地
    forced: list[int] = []
    monkeypatch.setattr(mod, "gh_force_cancel_run",
                        lambda repo, run_id: forced.append(run_id))
    monkeypatch.setattr(mod, "CANCEL_VERIFY_DELAYS_SECONDS", (0.0,))

    assert mod.main(["--apply"]) == 0
    assert cancelled == [82] and forced == [82]
    captured = capsys.readouterr()
    assert "常规取消未落地" in captured.err and "已强制取消 run 82" in captured.err
    assert "83" not in captured.err.split("--apply：开始取消")[1]  # 头部运行不被碰
    assert "已取消" not in captured.out


# ---------------------------------------------------------------------------
# WP4：--rules 规则子集与 R2/R3 在途部署保护
# ---------------------------------------------------------------------------


def test_parse_rules_variants(mod):
    """逗号分隔 / 多次出现 / 大小写 / 缺省 → 全集；非法值报错。"""
    assert mod.parse_rules(None) == {"R1", "R2", "R3"}
    assert mod.parse_rules(["R1,R2"]) == {"R1", "R2"}
    assert mod.parse_rules(["R1", "R3"]) == {"R1", "R3"}
    assert mod.parse_rules(["r1"]) == {"R1"}
    assert mod.parse_rules([""]) == {"R1", "R2", "R3"}  # 空串回退全集
    with pytest.raises(mod.TriageError):
        mod.parse_rules(["R9"])


def _triage_rules(mod, runs, *, rules, protected=frozenset(),
                  pr_map: dict[str, tuple[int, str]] | None = None,
                  r3_events: frozenset[str] | None = None):
    return mod.triage(
        runs, default_branch="master", tip_sha=TIP,
        latest_pr=lambda run: (pr_map or {}).get(run.head_branch),
        rules=frozenset(rules), protected_run_ids=frozenset(protected),
        r3_events=r3_events,
    )


def test_rules_r1_only_skips_r2_and_r3(mod):
    runs = [
        _run(mod, 101, branch="master", event="push", sha=OLD),  # 仅 R2 命中
        _run(mod, 102, branch="master", event="schedule", sha=TIP,
             workflow="quality-e2e", created="2026-12-17T02:30:00Z"),  # 最早
        _run(mod, 103, branch="master", event="schedule", sha=TIP,
             workflow="quality-e2e", created="2026-12-18T02:30:00Z"),  # 仅 R3 命中
        _run(mod, 104, branch="feat/merged-a", event="pull_request", sha=OLD),  # R1 命中
    ]
    verdicts = _triage_rules(mod, runs, rules={"R1"},
                             pr_map={"feat/merged-a": (2456, "MERGED")})
    assert _stale_ids(verdicts) == [104]  # R2/R3 关闭时对应运行全部保留
    assert {v.rule for v in verdicts if v.stale} == {"R1"}


def test_rules_r2_only_keeps_merged_pr_branch(mod):
    runs = [
        _run(mod, 105, branch="master", event="push", sha=OLD),
        _run(mod, 106, branch="feat/merged-a", event="pull_request", sha=OLD),
    ]
    verdicts = _triage_rules(mod, runs, rules={"R2"},
                             pr_map={"feat/merged-a": (2456, "MERGED")})
    assert _stale_ids(verdicts) == [105]


# ── WP4（2026-12-20 P1）：--r3-events 事件域限定（review P1-1 清偿）──────────
# 「保留最早、取消最新」只对 push 事件的同提交重复无条件正确；dispatch 携带
# 操作员输入（两次 dispatch 输入可不同，如补发的 rollback 确认）、schedule
# 是新鲜 nightly——无人值守车道对这两类事件自动取消会静默丢最新意图。
# 在途部署保护只覆盖已开跑的运行（纯 queued 不设防），不能兜底。


def test_r3_events_push_scope_spares_dispatch_and_schedule(mod):
    """--r3-events push：同 workflow+sha 的 dispatch/schedule 重复不被判重。

    push 重复仍正常去重（保留最早）；dispatch/schedule 全部保留——它们只能
    经手动 APPLY 车道处置。
    """
    runs = [
        _run(mod, 130, branch="master", event="push", sha=TIP,
             created="2026-12-20T10:00:00Z"),  # push 最早 → 保留
        _run(mod, 131, branch="master", event="push", sha=TIP,
             created="2026-12-20T11:00:00Z"),  # push 重复 → R3 取消
        _run(mod, 132, branch="master", event="workflow_dispatch", sha=TIP,
             created="2026-12-20T12:00:00Z"),  # dispatch 最早 → 保留
        _run(mod, 133, branch="master", event="workflow_dispatch", sha=TIP,
             created="2026-12-20T13:00:00Z"),  # dispatch 重复 → 事件域外，保留
        _run(mod, 134, branch="master", event="schedule", sha=TIP,
             workflow="quality-e2e", created="2026-12-20T02:30:00Z"),  # schedule 最早
        _run(mod, 135, branch="master", event="schedule", sha=TIP,
             workflow="quality-e2e", created="2026-12-21T02:30:00Z"),  # schedule 重复 → 保留
    ]
    verdicts = _triage_rules(mod, runs, rules={"R1", "R3"}, r3_events=frozenset({"push"}))
    assert _stale_ids(verdicts) == [131]
    assert {v.rule for v in verdicts if v.stale} == {"R3"}


def test_r3_events_none_keeps_all_events_default(mod):
    """缺省（--r3-events 未传）= 全部事件，向后兼容：每键取消最新。"""
    runs = [
        _run(mod, 140, branch="master", event="workflow_dispatch", sha=TIP,
             created="2026-12-20T12:00:00Z"),
        _run(mod, 141, branch="master", event="workflow_dispatch", sha=TIP,
             created="2026-12-20T13:00:00Z"),  # 缺省语义：判重取消最新
        _run(mod, 142, branch="master", event="schedule", sha=TIP,
             workflow="quality-e2e", created="2026-12-20T02:30:00Z"),
        _run(mod, 143, branch="master", event="schedule", sha=TIP,
             workflow="quality-e2e", created="2026-12-21T02:30:00Z"),
    ]
    verdicts = _triage_rules(mod, runs, rules={"R1", "R3"})
    assert _stale_ids(verdicts) == [141, 143]


def test_r3_events_invalid_value_cli_exits_two(mod, capsys):
    """--r3-events 拼写错误 → 用法错误退出码 2（与 --rules 同码），防静默放大事件域。"""
    with pytest.raises(SystemExit) as excinfo:
        mod.main(["--rules", "R1,R3", "--r3-events", "pussh"])
    assert excinfo.value.code == 2
    assert "--r3-events" in capsys.readouterr().err


def test_rules_invalid_value_cli_exits_two(mod, capsys):
    """--rules R9 → 用法错误退出码 2（docstring 已注记与不变量同码）。"""
    with pytest.raises(SystemExit) as excinfo:
        mod.main(["--rules", "R9"])
    assert excinfo.value.code == 2
    assert "非法" in capsys.readouterr().err


def test_cli_r1_only_mode_never_probes_in_progress_jobs(mod, monkeypatch, capsys):
    """push 自动化（--rules R1）：R2/R3 关闭 → 守卫探测零调用（省 API）。"""
    import json as _json

    runs = [
        _run(mod, 107, branch="master", event="push", sha=OLD),  # R2 候选（不启用）
        _run(mod, 108, branch="feat/merged-a", event="pull_request", sha=OLD),
    ]
    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: runs)
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, branch: TIP)
    monkeypatch.setattr(mod, "gh_latest_pr", lambda repo, branch: (2456, "MERGED"))
    probes: list[int] = []
    monkeypatch.setattr(mod, "gh_run_has_in_progress_jobs",
                        lambda repo, run_id: probes.append(run_id) or False)

    assert mod.main(["--json", "--rules", "R1"]) == 0
    payload = _json.loads(capsys.readouterr().out)
    assert payload["stale_ids"] == [108]
    assert probes == []  # R1-only 不做在途作业探测


def test_r2_run_with_in_progress_jobs_is_kept_with_warning(mod):
    """R2 命中被取代提交但含进行中作业 → 守卫保留 + 告警（在途部署保护）。"""
    runs = [_run(mod, 110, branch="master", event="push", sha=OLD, status="in_progress")]
    verdicts = _triage_rules(mod, runs, rules={"R1", "R2", "R3"}, protected={110})
    assert _stale_ids(verdicts) == []
    assert "进行中" in verdicts[0].warning and verdicts[0].rule == ""


def test_r3_duplicate_with_in_progress_jobs_kept_earliest_still_kept(mod):
    """R3 重复对中：含进行中作业的后者被守卫保留，最早一条照常保留。"""
    runs = [
        _run(mod, 111, branch="master", event="schedule", sha=TIP,
             workflow="quality-e2e", created="2026-12-17T02:30:00Z"),
        _run(mod, 112, branch="master", event="schedule", sha=TIP,
             workflow="quality-e2e", created="2026-12-18T02:30:00Z"),
    ]
    verdicts = _triage_rules(mod, runs, rules={"R1", "R2", "R3"}, protected={112})
    assert _stale_ids(verdicts) == []
    assert "进行中" in verdicts[1].warning


def test_r1_is_not_guarded_by_in_progress_jobs(mod):
    """R1（已合并 PR 的遗留运行）不受在途守卫约束：即使列入 protected 仍判过期。"""
    runs = [_run(mod, 113, branch="feat/merged-a", event="pull_request", sha=OLD)]
    verdicts = _triage_rules(mod, runs, rules={"R1", "R2", "R3"}, protected={113},
                             pr_map={"feat/merged-a": (2456, "MERGED")})
    assert _stale_ids(verdicts) == [113]
    assert verdicts[0].rule == "R1"


def test_r3_guarded_duplicate_still_stale_when_r1_applies(mod):
    """R3 受保护但同一运行满足 R1（已合并 PR 分支）→ R1 优先照判过期。"""
    branch = "feat/merged-a"
    runs = [
        _run(mod, 114, branch=branch, event="pull_request", sha=OLD,
             created="2026-12-17T02:30:00Z"),
        _run(mod, 115, branch=branch, event="pull_request", sha=OLD,
             created="2026-12-18T02:30:00Z"),
    ]
    verdicts = _triage_rules(mod, runs, rules={"R1", "R2", "R3"}, protected={115},
                             pr_map={branch: (2456, "MERGED")})
    # 两条都过期：最早一条 114 本就 R1 命中；后一条 115 的 R3 被守卫拦下，
    # 但 R1 无守卫 → 仍以 R1 记因判过期。
    assert _stale_ids(verdicts) == [114, 115]
    assert verdicts[1].rule == "R1"


def test_main_r2_guard_keeps_run_and_reports_warning(mod, monkeypatch, capsys):
    """端到端：R2 候选含进行中作业 → 建议清单为空，告警出现在输出。"""
    import json as _json

    runs = [
        _run(mod, 116, branch="master", event="push", sha=OLD, status="in_progress"),
        _run(mod, 117, branch="master", event="push", sha=TIP),
    ]
    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: runs)
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, branch: TIP)
    monkeypatch.setattr(mod, "gh_latest_pr", lambda repo, branch: None)
    probed: list[int] = []
    monkeypatch.setattr(mod, "gh_run_has_in_progress_jobs",
                        lambda repo, run_id: probed.append(run_id) or True)

    assert mod.main(["--json"]) == 0
    payload = _json.loads(capsys.readouterr().out)
    assert payload["stale_ids"] == []  # R2 候选被守卫保留
    assert probed == [116]  # 只探测 R2/R3 候选，头部运行 117 不探测
    guarded = [r for r in payload["runs"] if r["run_id"] == 116][0]
    assert guarded["stale"] is False and "进行中" in guarded["warning"]
