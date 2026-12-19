"""scripts/check_merged_prs_on_master.py 的判定回归（固定夹具，不触网不调 git）。

任务书要求的三种合并形态：
  1. 合并进主干（head 是 origin/master 祖先）→ 到达；
  2. 合并进功能分支且随后进入主干（head 经功能分支的合并提交可到达）→ 到达；
  3. 合并进功能分支且未进入主干（head 不可到达，base ≠ master）→ 丢失
     （#2470 事故形态：显示已合并但修复没落到主干，靠 #2471 人工移植）。
另钉：squash 形态（base=master、head 非祖先）只告警不计丢失、窗口过滤、
短 SHA 拒绝判定（fail-closed）、JSON/摘要渲染与退出码语义。
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "check_merged_prs_on_master.py"

TIP = "a" * 40
MERGED_TO_MASTER_HEAD = "b" * 40  # 直接合入 master 的 head
FEATURE_HEAD = "c" * 40           # 合进功能分支的 head
SQUASH_HEAD = "d" * 40            # base=master 的 squash head（不在主干历史）

NOW = datetime(2026, 12, 19, 16, 0, 0, tzinfo=timezone.utc)


def _load_script():
    name = "check_merged_prs_on_master_under_test"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod():
    return _load_script()


def _pr(
    mod,
    number: int,
    *,
    base: str = "master",
    head_sha: str = TIP,
    merged_at: str = "2026-12-18T15:37:00Z",
    title: str = "",
) -> "mod.MergedPr":  # type: ignore[valid-type]
    return mod.MergedPr(
        number=number,
        title=title or f"PR #{number}",
        base_ref=base,
        head_ref=f"feat/{number}",
        head_sha=head_sha,
        merged_at=merged_at,
        url=f"https://github.com/x/repo/pull/{number}",
    )


# ---------------------------------------------------------------------------
# 三种合并形态（任务书验收项）
# ---------------------------------------------------------------------------


def test_case1_merged_into_master_arrives(mod):
    """形态 1：合并进主干 → head 是祖先 → 到达。"""
    prs = [_pr(mod, 1, base="master", head_sha=MERGED_TO_MASTER_HEAD)]
    verdicts = mod.classify(prs, master_ref="origin/master", is_ancestor=lambda sha, ref: sha == MERGED_TO_MASTER_HEAD)
    assert verdicts[0].status == mod.ON_MASTER
    assert not verdicts[0].lost


def test_case2_merged_to_feature_branch_later_landed_on_master(mod):
    """形态 2：合并进功能分支、功能分支随后合入 master → head 经祖先链到达。

    #2462 形态：功能分支先合了 #2470（15:37），随后 15:33…… 时序上分支合入
    master 的 merge commit 把 head 带进主干历史 —— is_ancestor 为真。
    """
    prs = [_pr(mod, 2, base="feat/qa-open-api-scenes", head_sha=FEATURE_HEAD)]
    # 功能分支合并使 FEATURE_HEAD 成为 master 祖先（由第二父提交带入）。
    verdicts = mod.classify(prs, master_ref="origin/master", is_ancestor=lambda sha, ref: sha == FEATURE_HEAD)
    assert verdicts[0].status == mod.ON_MASTER
    assert not verdicts[0].lost


def test_case3_merged_to_feature_branch_missing_from_master_is_lost(mod):
    """形态 3：合并进功能分支且未进入主干 → 丢失（#2470 事故形态）。"""
    prs = [_pr(mod, 3, base="feat/qa-open-api-scenes", head_sha=FEATURE_HEAD)]
    verdicts = mod.classify(prs, master_ref="origin/master", is_ancestor=lambda sha, ref: False)
    assert len(verdicts) == 1
    assert verdicts[0].status == mod.LOST
    assert verdicts[0].lost
    assert "feat/qa-open-api-scenes" in verdicts[0].detail  # base 分支必须出现在判定里


def test_case3b_transplanted_patch_on_master_is_restored_not_lost(mod):
    """形态 3 变体（#2471 形态）：head 未进主干但等价补丁已在主干 → 已移植。

    内容已恢复的历史事故不重复计丢失（CI 不持续失败），但必须告警级留痕
    供人工确认移植完整性。
    """
    prs = [_pr(mod, 12, base="feat/qa-open-api-scenes", head_sha=FEATURE_HEAD)]
    verdicts = mod.classify(
        prs,
        master_ref="origin/master",
        is_ancestor=lambda sha, ref: False,
        is_patch_restored=lambda sha, ref: True,
    )
    assert len(verdicts) == 1
    assert verdicts[0].status == mod.RESTORED
    assert not verdicts[0].lost
    assert "移植" in verdicts[0].detail


def test_patch_restored_detection_is_opt_in(mod):
    """不注入 is_patch_restored（等价补丁未知）→ 保持丢失判定（fail-closed）。"""
    prs = [_pr(mod, 13, base="feat/scene", head_sha=FEATURE_HEAD)]
    verdicts = mod.classify(
        prs,
        master_ref="origin/master",
        is_ancestor=lambda sha, ref: False,
        is_patch_restored=lambda sha, ref: False,
    )
    assert verdicts[0].status == mod.LOST


# ---------------------------------------------------------------------------
# 边界形态
# ---------------------------------------------------------------------------


def test_squash_base_master_head_missing_is_warning_not_lost(mod):
    """base=master 且 head 非祖先（squash/rebase 常态）→ 告警，不计丢失。"""
    prs = [_pr(mod, 4, base="master", head_sha=SQUASH_HEAD)]
    verdicts = mod.classify(prs, master_ref="origin/master", is_ancestor=lambda sha, ref: False)
    assert verdicts[0].status == mod.WARNING
    assert not verdicts[0].lost


def test_short_sha_is_refused_fail_closed(mod):
    """短 SHA / 空 SHA 拒绝判定（禁前缀比较，ci_queue_triage 同款纪律）。"""
    prs = [_pr(mod, 5, base="feat/x", head_sha="c" * 12)]
    verdicts = mod.classify(prs, master_ref="origin/master", is_ancestor=lambda sha, ref: True)
    assert verdicts[0].status == mod.WARNING
    assert not verdicts[0].lost
    assert "40 位" in verdicts[0].detail


# ---------------------------------------------------------------------------
# 窗口过滤
# ---------------------------------------------------------------------------


def test_within_window_filters_old_merges(mod):
    fresh = _pr(mod, 6, merged_at="2026-12-18T00:00:00Z")
    stale = _pr(mod, 7, merged_at="2026-12-10T00:00:00Z")  # > 7 天
    kept = mod.within_window([fresh, stale], now=NOW, days=7)
    assert [p.number for p in kept] == [6]


def test_within_window_keeps_unparsable_merged_at(mod):
    """mergedAt 不可解析保守保留（宁可多报，不可漏报）。"""
    broken = _pr(mod, 8, merged_at="")
    kept = mod.within_window([broken], now=NOW, days=7)
    assert [p.number for p in kept] == [8]


def test_window_boundary_exactly_days_old_is_included(mod):
    """「最近 7 天」含边界：恰好 7 天前合并的 PR 仍在窗口内（>= 语义）。"""
    exactly = _pr(mod, 9, merged_at=(NOW - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert [p.number for p in mod.within_window([exactly], now=NOW, days=7)] == [9]
    fresh = _pr(mod, 10, merged_at=(NOW - timedelta(days=7) + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert [p.number for p in mod.within_window([fresh], now=NOW, days=7)] == [10]


# ---------------------------------------------------------------------------
# 渲染与判定统计
# ---------------------------------------------------------------------------


def test_render_summary_lists_lost_and_warning(mod):
    transplanted_head = "f" * 40  # 等价补丁已在主干（#2471 形态）
    prs = [
        _pr(mod, 1, base="master", head_sha=MERGED_TO_MASTER_HEAD),
        _pr(mod, 2, base="feat/scene", head_sha=FEATURE_HEAD),
        _pr(mod, 3, base="master", head_sha=SQUASH_HEAD),
        _pr(mod, 14, base="feat/other", head_sha=transplanted_head),
    ]
    verdicts = mod.classify(
        prs,
        master_ref="origin/master",
        is_ancestor=lambda sha, ref: sha == MERGED_TO_MASTER_HEAD,
        is_patch_restored=lambda sha, ref: sha == transplanted_head,
    )
    summary = mod.render_summary(verdicts, repo="x/repo", days=7)
    assert "| #2 | ❌ 丢失 | feat/scene |" in summary
    assert "| #3 | ⚠️ 告警 | master |" in summary
    assert "| #14 | 🟡 已移植 | feat/other |" in summary
    assert "#2470" in summary  # 先例引用必须在场


def test_render_text_empty_window(mod):
    text = mod.render_text([])
    assert "没有已合并 PR" in text


# ---------------------------------------------------------------------------
# _is_patch_restored 的 git-cherry 判定语义（stub _run，不触真实 git）
# ---------------------------------------------------------------------------


class _Proc:
    def __init__(self, stdout: str, returncode: int = 0):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = ""


def _stub_git_cherry(monkeypatch, mod, cherry_stdout: str):
    """stub mod._run：cat-file 放行对象存在，cherry 返回给定输出。"""

    def fake_run(cmd, *, check=True):
        if cmd[1] == "cat-file":
            return _Proc("", 0)
        assert cmd[1] == "cherry", f"unexpected git subcommand: {cmd}"
        return _Proc(cherry_stdout)

    monkeypatch.setattr(mod, "_run", fake_run)


def test_patch_restored_all_equivalent_is_true(monkeypatch, mod):
    """全部行带 -（head 血统的补丁均在主干）→ 已移植。"""
    _stub_git_cherry(monkeypatch, mod, f"- {FEATURE_HEAD}\n- {'9' * 40}\n")
    assert mod._is_patch_restored(FEATURE_HEAD, "origin/master") is True


def test_patch_restored_partial_transplant_is_false(monkeypatch, mod):
    """部分移植（血统混有 + 未达提交）→ 不算已移植（保守：宁可多报丢失）。"""
    _stub_git_cherry(monkeypatch, mod, f"- {FEATURE_HEAD}\n+ {'8' * 40}\n")
    assert mod._is_patch_restored(FEATURE_HEAD, "origin/master") is False


def test_patch_restored_all_plus_is_false(monkeypatch, mod):
    """全部 +（无任何等价补丁）→ 未移植。"""
    _stub_git_cherry(monkeypatch, mod, f"+ {FEATURE_HEAD}\n")
    assert mod._is_patch_restored(FEATURE_HEAD, "origin/master") is False


def test_patch_restored_empty_output_is_false(monkeypatch, mod):
    """cherry 无输出（不可达/空血统）→ 不判已移植（fail-closed）。"""
    _stub_git_cherry(monkeypatch, mod, "")
    assert mod._is_patch_restored(FEATURE_HEAD, "origin/master") is False


def test_from_json_projection(mod):
    item = {
        "number": 11,
        "title": "t",
        "baseRefName": "feat/b",
        "headRefName": "feat/h",
        "headRefOid": "e" * 40,
        "mergedAt": "2026-12-18T15:37:00Z",
        "url": "https://github.com/x/repo/pull/11",
    }
    pr = mod.MergedPr.from_json(item)
    assert pr.base_ref == "feat/b"
    assert pr.head_sha == "e" * 40
