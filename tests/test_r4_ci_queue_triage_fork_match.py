"""R4 review（2026-12-23）F169 / F170 回归：CI 队列分诊的 PR 归属 + 部署/回滚互斥。

F169：``gh_latest_pr`` 此前对 ``--head <branch>`` 取编号最大的 PR（跨全部仓库）。
fork 上同名分支的 PR 一旦关闭，上游同名分支的在途运行就会被 R1 判成「PR 已
关闭」并在下次 master push 时被 ``--apply`` 取消。修复后按归属判定：

  1. 头提交精确对号（PR ``headRefOid`` == run ``head_sha``，fork / 上游一视同仁）；
  2. 否则只认头在本仓库的同名分支 PR —— fork PR 永不匹配上游分支运行；
  3. pull_request 运行与同名 fork PR 并存且 SHA 对不上 → 归属不明，保守保留。

F170：deploy-prod（push）与 rollback（workflow_dispatch）此前并发组不同，可同时
操作同一生产 Compose 项目。修复后两个 job 共享同一 job 级并发组（cancel 固定
false）；顶层仍按事件类型隔离（#1657：rollback 不被 master push run 堵住/取消）。

固定夹具、不触网：gh 出口全部打桩。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "ci_queue_triage.py"
REPO_SLUG = "WindWang2/webgis-ai-agent"
TIP = "b828b3f904d042294cdb510bf13ff3ad5c567433"  # origin/master 头部（40 位）

UP = "a1" * 20       # 上游分支当前头
OLD_UP = "c3" * 20   # 上游分支旧提交（PR 运行落后于分支头）
FORK = "b2" * 20     # fork PR 头
BRANCH = "feat/shared-name"


def _load_script():
    name = "ci_queue_triage_r4_under_test"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # dataclass 解析注解要求模块已注册进 sys.modules（与 tests/test_ci_queue_triage.py 同款）
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod():
    return _load_script()


def _run(mod, run_id, *, branch=BRANCH, sha=UP, event="push", status="queued",
         created="2026-12-22T10:00:00Z"):
    return mod.Run(
        run_id=run_id, workflow="CI/CD Pipeline", head_branch=branch, head_sha=sha,
        event=event, status=status, created_at=created, display_title=f"run {run_id}",
        url=f"https://example.invalid/run/{run_id}",
    )


def _pr(mod, number, state, *, sha, same_repo):
    """same_repo：头是否在本仓库（True 上游分支 / False fork / None 未知）。"""
    return mod.PullRequestRef(number=number, state=state, head_sha=sha, same_repo=same_repo)


def _own(mod, number, state, *, sha=UP):
    """头在本仓库（base repo）的分支 PR。"""
    return _pr(mod, number, state, sha=sha, same_repo=True)


def _fork(mod, number, state, *, sha=FORK):
    return _pr(mod, number, state, sha=sha, same_repo=False)


def _triage(mod, runs, prs, *, rules=frozenset({"R1", "R2", "R3"})):
    """纯函数 triage + 归属判定（gh 出口在 IO 层，这里直接喂夹具）。

    ``triage`` 的回调契约是 运行 → (编号, state) | None，与 ``gh_latest_pr`` 同形。
    """
    def _latest(run):
        selected = mod.select_run_pr(run, prs)
        return None if selected is None else (selected.number, selected.state)

    return mod.triage(
        runs, default_branch="master", tip_sha=TIP, latest_pr=_latest, rules=rules,
    )


def _stale(verdicts):
    return [v.run.run_id for v in verdicts if v.stale]


# ---------------------------------------------------------------------------
# F169：fork PR 永不匹配上游分支运行
# ---------------------------------------------------------------------------


def test_closed_fork_pr_does_not_stale_upstream_branch_run(mod):
    """缺陷现场：上游分支在途运行 + fork 上同名分支的 PR 已关闭（编号更大）。

    修复前 ``max(number)`` 取到 fork PR → CLOSED → R1 取消上游运行。
    """
    runs = [_run(mod, 1)]
    verdicts = _triage(mod, runs, [_fork(mod, 3000, "CLOSED")])
    assert _stale(verdicts) == []
    assert verdicts[0].stale is False


def test_closed_fork_pr_does_not_stale_upstream_pr_run_either(mod):
    runs = [_run(mod, 2, event="pull_request")]
    assert _stale(_triage(mod, runs, [_fork(mod, 3000, "CLOSED")])) == []


def test_upstream_branch_run_matches_its_own_pr_ignoring_fork(mod):
    """正常路径保持：上游分支的 PR 已合并 → 运行过期（即便 fork 同名 PR 编号更大、
    且仍 OPEN）。"""
    runs = [_run(mod, 3)]
    prs = [_own(mod, 2990, "MERGED"), _fork(mod, 3000, "OPEN")]
    verdicts = _triage(mod, runs, prs)
    assert _stale(verdicts) == [3]
    assert "R1" in verdicts[0].reason and "#2990" in verdicts[0].reason


def test_upstream_open_pr_run_is_kept_even_if_fork_pr_closed(mod):
    runs = [_run(mod, 4, event="pull_request")]
    prs = [_own(mod, 2990, "OPEN"), _fork(mod, 3000, "CLOSED")]
    assert _stale(_triage(mod, runs, prs)) == []


def test_fork_pr_run_matches_its_own_pr_by_head_sha(mod):
    """fork PR 的运行仍按头提交对号到自己的 PR —— R1 对 fork PR 的遗留运行照常生效。"""
    runs = [_run(mod, 5, event="pull_request", sha=FORK)]
    verdicts = _triage(mod, runs, [_own(mod, 2990, "MERGED"), _fork(mod, 3000, "CLOSED")])
    assert _stale(verdicts) == [5]
    assert "#3000" in verdicts[0].reason


def test_fork_pr_run_is_never_misattributed_to_same_repo_pr(mod):
    """镜像缺陷：fork PR 运行（OPEN）+ 同名上游 PR（MERGED）—— 不得把 fork 运行
    当成上游 PR 的遗留运行取消。"""
    runs = [_run(mod, 6, event="pull_request", sha=FORK)]
    prs = [_own(mod, 2990, "MERGED"), _fork(mod, 3000, "OPEN")]
    assert _stale(_triage(mod, runs, prs)) == []


def test_same_repo_pr_run_behind_branch_tip_still_matches(mod):
    """上游 PR 的旧提交运行（分支头已前进）：无同名 fork PR 时按上游 PR 判定
    （既有行为不变）。"""
    runs = [_run(mod, 7, event="pull_request", sha=OLD_UP)]
    assert _stale(_triage(mod, runs, [_own(mod, 2990, "MERGED", sha=UP)])) == [7]


def test_ambiguous_pr_run_is_kept(mod):
    """pull_request 运行的 SHA 对不上任何 PR，且同名 fork PR 与上游 PR 并存：
    归属不明 → 保守保留（宁可不取消，绝不误取消）。"""
    runs = [_run(mod, 8, event="pull_request", sha=OLD_UP)]
    prs = [_own(mod, 2990, "MERGED"), _fork(mod, 3000, "CLOSED")]
    assert _stale(_triage(mod, runs, prs)) == []


def test_push_run_never_adopts_a_fork_pr(mod):
    """push 运行必然属于本仓库分支：只认同仓库 PR，fork PR（任何状态）一律不匹配。"""
    for state in ("CLOSED", "MERGED"):
        runs = [_run(mod, 9, sha=OLD_UP)]
        assert _stale(_triage(mod, runs, [_fork(mod, 3000, state)])) == [], state


def test_push_run_never_adopts_a_fork_pr_even_when_sha_matches(mod):
    """fork PR 可以引用上游同一提交，但 push 运行的归属仍是本仓库分支。"""
    runs = [_run(mod, 9, sha=FORK)]
    assert _stale(_triage(mod, runs, [_fork(mod, 3000, "CLOSED", sha=FORK)])) == []


def test_identity_match_requires_full_40_hex_on_both_sides(mod):
    """空串 / 短哈希不得「相等即对号」（"" == "" 会把未知 SHA 的 PR 误配给任何运行）。"""
    unknown = mod.PullRequestRef(number=3000, state="CLOSED", head_sha="",
                                 same_repo=False)
    assert mod.select_run_pr(_run(mod, 10, sha=""), [unknown]) is None
    short = mod.PullRequestRef(number=3001, state="CLOSED", head_sha=FORK[:8],
                               same_repo=False)
    assert mod.select_run_pr(_run(mod, 11, sha=FORK[:8]), [short]) is None


def test_unknown_fork_status_cannot_match_upstream_run(mod):
    """gh 没给出 fork 判别字段（旧版 gh / 字段缺失）：无法证明头在本仓库 → 不匹配
    上游运行（fail-safe = 保留）。"""
    unknown = mod.PullRequestRef(number=3000, state="CLOSED", head_sha=OLD_UP,
                                 same_repo=None)
    # 运行的头提交与该 PR 对不上（UP ≠ OLD_UP）：无法证明头在本仓库 → 不匹配
    assert mod.select_run_pr(_run(mod, 12), [unknown, _fork(mod, 3001, "OPEN")]) is None
    # 但头提交精确对号时归属明确——即便 fork 判别字段缺失，也是这个 PR 的运行
    assert mod.select_run_pr(_run(mod, 12, event="pull_request", sha=OLD_UP), [unknown]).number == 3000


def test_select_run_pr_prefers_exact_head_over_newer_number(mod):
    """精确对号优先于编号：上游 PR 的运行不被编号更大的 fork PR 抢走。"""
    prs = [_own(mod, 2990, "OPEN"), _fork(mod, 3000, "CLOSED")]
    assert mod.select_run_pr(_run(mod, 13), prs).number == 2990


# ---------------------------------------------------------------------------
# F169：IO 层 —— gh 调用形态保持，只增补归属所需字段
# ---------------------------------------------------------------------------


_ROWS = [
    {"number": 2990, "state": "MERGED", "headRefOid": UP, "isCrossRepository": False,
     "headRepositoryOwner": {"login": "WindWang2"}},
    {"number": 3000, "state": "CLOSED", "headRefOid": FORK, "isCrossRepository": True,
     "headRepositoryOwner": {"login": "fork-friend"}},
    {"number": 3001, "state": "OPEN", "headRefOid": None, "isCrossRepository": None,
     "headRepositoryOwner": {"login": "WindWang2"}},
    {"number": 3002, "state": "OPEN", "headRefOid": None, "isCrossRepository": None,
     "headRepositoryOwner": None},
]


def test_gh_pr_list_shape_kept_and_identity_fields_requested(mod, monkeypatch):
    captured: dict[str, list[str]] = {}

    def _fake(args, **retry_kw):
        captured["args"] = list(args)
        return _ROWS

    monkeypatch.setattr(mod, "_gh_json", _fake)
    prs = mod.gh_branch_pull_requests(REPO_SLUG, BRANCH)
    args = captured["args"]
    # 调用形态保持：gh pr list --repo R --head B --state all --limit 50 --json ...
    assert args[:8] == ["pr", "list", "--repo", REPO_SLUG, "--head", BRANCH, "--state", "all"]
    assert args[8:10] == ["--limit", "50"] and args[10] == "--json"
    fields = set(args[11].split(","))
    assert {"number", "state", "headRefOid", "isCrossRepository", "headRepositoryOwner"} <= fields
    assert [(p.number, p.state, p.same_repo) for p in prs] == [
        (2990, "MERGED", True), (3000, "CLOSED", False),
        (3001, "OPEN", True),   # fork 标志缺失 → 按 head owner == base owner 兜底
        (3002, "OPEN", None),   # 两者皆缺 → 未知
    ]


def test_gh_branch_pull_requests_degrades_on_malformed_rows(mod, monkeypatch):
    mod.gh_branch_pull_requests.cache_clear()  # lru_cache 跨用例隔离
    monkeypatch.setattr(mod, "_gh_json", lambda args, **kw: [
        {"number": None, "state": "OPEN"},
        {"number": "7", "state": "MERGED", "headRefOid": 12345},
        "not-a-dict",
        {"number": 8, "state": "OPEN", "isCrossRepository": "false"},
    ])
    prs = mod.gh_branch_pull_requests(REPO_SLUG, BRANCH)
    assert [(p.number, p.head_sha, p.same_repo) for p in prs] == [(7, "", None), (8, "", None)]


# ---------------------------------------------------------------------------
# F169：--apply 端到端（gh 出口全部打桩）
# ---------------------------------------------------------------------------


def _wire_main(mod, monkeypatch, *, runs, pr_rows, tip=TIP):
    mod.gh_branch_pull_requests.cache_clear()  # lru_cache 跨用例隔离
    cancelled: list[int] = []
    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: REPO_SLUG)
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: runs)
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, branch: tip)
    monkeypatch.setattr(mod, "_gh_json", lambda args, **kw: pr_rows)
    monkeypatch.setattr(mod, "gh_run_has_in_progress_jobs", lambda repo, run_id: False)
    monkeypatch.setattr(mod, "gh_cancel_run", lambda repo, run_id: cancelled.append(run_id))
    monkeypatch.setattr(mod, "gh_run_status", lambda repo, run_id: "completed")
    monkeypatch.setattr(mod, "CANCEL_VERIFY_DELAYS_SECONDS", (0.0,))
    return cancelled


def test_main_apply_spares_upstream_run_shadowed_by_closed_fork_pr(mod, monkeypatch, capsys):
    cancelled = _wire_main(mod, monkeypatch, runs=[_run(mod, 21)], pr_rows=[
        {"number": 3000, "state": "CLOSED", "headRefOid": FORK, "isCrossRepository": True,
         "headRepositoryOwner": {"login": "fork-friend"}},
    ])
    assert mod.main(["--apply"]) == 0
    assert cancelled == []
    assert "[保留]" in capsys.readouterr().out


def test_main_apply_still_cancels_merged_upstream_pr_run(mod, monkeypatch, capsys):
    cancelled = _wire_main(mod, monkeypatch, runs=[_run(mod, 22)], pr_rows=[
        {"number": 2990, "state": "MERGED", "headRefOid": UP, "isCrossRepository": False,
         "headRepositoryOwner": {"login": "WindWang2"}},
    ])
    assert mod.main(["--apply"]) == 0
    assert cancelled == [22]
    assert "已取消 run 22" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# F170：deploy-prod 与 rollback 的 job 级互斥
# ---------------------------------------------------------------------------

PRODUCTION_MUTEX_JOBS = ("deploy-prod", "rollback")


def test_production_deploy_and_rollback_share_one_job_level_mutex():
    doc = yaml.safe_load((REPO / ".github" / "workflows" / "production.yml").read_text(encoding="utf-8"))
    jobs = doc["jobs"]
    groups = set()
    for job_id in PRODUCTION_MUTEX_JOBS:
        block = jobs[job_id]["concurrency"]
        groups.add(block["group"])
        # 在途的生产变更绝不被并发组取消（半应用的 compose up 比排队更糟）
        assert block["cancel-in-progress"] is False, job_id
    assert len(groups) == 1, groups
    # 只有这两个 job 驱动生产 Compose —— 其余 job 不得落入同一互斥组
    assert [j for j, spec in jobs.items()
            if j not in PRODUCTION_MUTEX_JOBS
            and (spec.get("concurrency") or {}).get("group") in groups] == []


def test_production_top_level_concurrency_still_isolates_event_name():
    """#1657 契约保持：rollback（workflow_dispatch）不被 master push run 堵住/取消。"""
    doc = yaml.safe_load((REPO / ".github" / "workflows" / "production.yml").read_text(encoding="utf-8"))
    assert "github.event_name" in doc["concurrency"]["group"]
    assert "github.event_name == 'pull_request'" in doc["concurrency"]["cancel-in-progress"]
