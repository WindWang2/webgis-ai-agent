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
        latest_pr=lambda branch: pr_map.get(branch),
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
