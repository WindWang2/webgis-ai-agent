#!/usr/bin/env python3
"""已合并 PR 是否真正到达主干的守卫（#2470 丢失事故的机器判定）。

背景：#2470（World Bank 边界地址 SSRF 修复）在 GitHub 上显示为已合并，
但合并目标是功能分支 feat/qa-open-api-scenes，且合并发生在该分支合入
master（#2462）之后 —— 修复没有落到主干，`worldbank_choropleth` 的 SSRF
门在一段时间内不生效，事后靠人工发现并用 #2471 移植回来。

判定口径：对最近 N 天（默认 7 天）状态为 merged 的每个 PR：
  - head 提交是 origin/master 的祖先 → 到达主干（合并提交路径正常）；
  - 不是祖先 → 告警；其中 base 分支不是 master 的列为「丢失」
    （base==master 且 head 不是祖先：squash / rebase 合并的常态，
    单独提示人工确认，不计入丢失）；
  - 丢失项若等价补丁（相同 patch-id，``git cherry``）已在主干 —— #2471 式
    移植恢复 —— 列「已移植」（告警级留痕，不计丢失：CI 不因已处置的历史
    事故持续失败）。

只报告：不自动改写或关闭任何 PR。发现丢失项时退出码 1（ci-queue-triage.yml
push 触发的追加一步以此让作业失败），并用 --summary 把清单写入
GITHUB_STEP_SUMMARY。判定核心（``classify`` / ``within_window``）为纯函数，
测试以注入 is_ancestor / is_patch_restored 的固定夹具覆盖三种合并形态
（不触网、不调 git）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

REPO_SLUG = "WindWang2/webgis-ai-agent"

# gh pr list 单页上限：最近 7 天的合并量远小于该值；仓库合并节奏下 200
# 足以覆盖窗口，防静默截断再乘 --limit。
_MAX_PRS = 200

ON_MASTER = "on_master"
LOST = "lost"
WARNING = "warning"  # base==master 但 head 不是祖先（squash/rebase 常态）
RESTORED = "restored"  # head 未直接进主干，但等价补丁已在主干（#2471 式移植）


@dataclass(frozen=True)
class MergedPr:
    """gh pr list --json 的一条最小投影（字段名与 gh 输出一一对应）。"""

    number: int
    title: str
    base_ref: str
    head_ref: str
    head_sha: str
    merged_at: str  # ISO-8601 UTC（gh 输出形如 2026-12-18T15:37:00Z）
    url: str = ""

    @classmethod
    def from_json(cls, item: dict) -> "MergedPr":
        return cls(
            number=int(item["number"]),
            title=str(item.get("title", "")),
            base_ref=str(item.get("baseRefName", "")),
            head_ref=str(item.get("headRefName", "")),
            head_sha=str(item.get("headRefOid", "")),
            merged_at=str(item.get("mergedAt", "")),
            url=str(item.get("url", "")),
        )


@dataclass(frozen=True)
class Verdict:
    pr: MergedPr
    status: str  # ON_MASTER / LOST / WARNING
    # 告警/丢失的原因短语（status 为 ON_MASTER 时为空）
    detail: str = ""
    matched_master_ref: str = ""

    @property
    def lost(self) -> bool:
        return self.status == LOST


def within_window(prs: list[MergedPr], *, now: datetime, days: int) -> list[MergedPr]:
    """过滤出 mergedAt 落在最近 ``days`` 天窗口内的 PR。

    mergedAt 缺失 / 不可解析的条目保守保留（宁可多报，不可漏报）。
    """
    cutoff = now - timedelta(days=days)
    kept: list[MergedPr] = []
    for pr in prs:
        try:
            merged = datetime.fromisoformat(pr.merged_at.replace("Z", "+00:00"))
        except ValueError:
            kept.append(pr)
            continue
        if merged.tzinfo is None:
            merged = merged.replace(tzinfo=timezone.utc)
        if merged >= cutoff:
            kept.append(pr)
    return kept


def classify(
    prs: list[MergedPr],
    *,
    master_ref: str,
    is_ancestor: Callable[[str, str], bool],
    is_patch_restored: Callable[[str, str], bool] | None = None,
) -> list[Verdict]:
    """纯判定核心：is_ancestor(sha, master_ref) 由调用方注入（git / 测试桩）。

    is_patch_restored(sha, master_ref) 可选注入：head 未进主干但等价补丁
    （相同 patch-id）已在主干 —— #2471 式移植，内容已恢复，列 RESTORED
    （告警级，不计丢失：CI 不因已移植的历史事故持续失败，仍大声留痕供
    人工确认移植完整性）。

    - head 是 master 祖先 → ON_MASTER；
    - 不是祖先且 base != master → LOST（#2470 形态：合进功能分支且未进主干）；
      若等价补丁已在主干 → RESTORED；
    - 不是祖先但 base == master → WARNING（squash/rebase 合并的常态，人工确认）。
    """
    verdicts: list[Verdict] = []
    for pr in prs:
        if not pr.head_sha or len(pr.head_sha) != 40:
            verdicts.append(
                Verdict(pr, WARNING, f"head SHA 非完整 40 位（{pr.head_sha!r}），拒绝判定", master_ref)
            )
            continue
        if is_ancestor(pr.head_sha, master_ref):
            verdicts.append(Verdict(pr, ON_MASTER, "", master_ref))
            continue
        if pr.base_ref == master_ref or pr.base_ref == "master":
            verdicts.append(
                Verdict(
                    pr,
                    WARNING,
                    "base 为 master 但 head 不是主干祖先（squash/rebase 合并？请人工确认）",
                    master_ref,
                )
            )
            continue
        if is_patch_restored is not None and is_patch_restored(pr.head_sha, master_ref):
            verdicts.append(
                Verdict(
                    pr,
                    RESTORED,
                    f"head 未直接进入主干（合并目标是功能分支 {pr.base_ref}），"
                    "但等价补丁已在主干 —— 疑似移植恢复（#2471 形态），请人工确认移植完整性",
                    master_ref,
                )
            )
            continue
        verdicts.append(
            Verdict(
                pr,
                LOST,
                f"合并目标是功能分支 {pr.base_ref} 且 head 未进入主干"
                "（同形态先例：#2470 依赖 #2471 移植）",
                master_ref,
            )
        )
    return verdicts


# ── CLI 侧：gh / git 取数与判定接线（测试不触此层）────────────────────────


def _run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def fetch_merged_prs(repo: str, *, days: int, gh: str = "gh") -> list[MergedPr]:
    """gh pr list 拉取最近 ``days`` 天的 merged PR（ISO 时间过滤在本地做）。"""
    proc = _run(
        [
            gh, "pr", "list",
            "--repo", repo,
            "--state", "merged",
            "--limit", str(_MAX_PRS),
            "--json", "number,title,baseRefName,headRefName,headRefOid,mergedAt,url",
        ]
    )
    items = json.loads(proc.stdout or "[]")
    prs = [MergedPr.from_json(item) for item in items]
    return within_window(prs, now=datetime.now(timezone.utc), days=days)


def _is_ancestor(sha: str, master_ref: str) -> bool:
    """git merge-base --is-ancestor；head 对象本地缺失时按 SHA 补取。

    已合并进主干的 head 必在 origin/master 历史里（checkout depth=1 后
    ``git fetch origin master`` 即可判定）；已丢失 PR 的 head 只活在功能
    分支上，分支可能已删 —— GitHub 开启 allowAnySHA1InWant，按对象补取。
    """
    probe = _run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], check=False)
    if probe.returncode != 0:
        _run(["git", "fetch", "--no-tags", "origin", sha])
    proc = _run(["git", "merge-base", "--is-ancestor", sha, master_ref], check=False)
    if proc.returncode not in (0, 1):
        raise RuntimeError(f"git merge-base 失败: {proc.stderr.strip()}")
    return proc.returncode == 0


def _is_patch_restored(sha: str, master_ref: str) -> bool:
    """等价补丁已在主干（patch-id 相同，cherry-pick / rebase 移植形态）。

    ``git cherry <upstream> <head>`` 逐行输出 head 相对 upstream 未达的提交：
    ``-`` 开头 = 该提交的 patch-id 在 upstream 已存在。**全部行均为 ``-``
    才判已移植**（保守方向：head 血统里混有任何 ``+``——部分移植/含未达
    新提交——都不算恢复，宁可多报丢失也不掩盖）。
    """
    probe = _run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], check=False)
    if probe.returncode != 0:
        _run(["git", "fetch", "--no-tags", "origin", sha])
    proc = _run(["git", "cherry", master_ref, sha], check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"git cherry 失败: {proc.stderr.strip()}")
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    return bool(lines) and all(line.startswith("-") for line in lines)


def render_text(verdicts: list[Verdict]) -> str:
    if not verdicts:
        return "检查窗口内没有已合并 PR，未发现丢失项。"
    lines: list[str] = []
    for v in verdicts:
        pr = v.pr
        meta = f"head={pr.head_sha[:12]} base={pr.base_ref} branch={pr.head_ref} {pr.url}"
        if v.status == ON_MASTER:
            lines.append(f"  #{pr.number} ✅ 到达主干（base={pr.base_ref}）")
        elif v.status == LOST:
            lines.append(f"  #{pr.number} ❌ 丢失 — {v.detail}\n      {meta}")
        elif v.status == RESTORED:
            lines.append(f"  #{pr.number} 🟡 已移植 — {v.detail}\n      {meta}")
        else:
            lines.append(f"  #{pr.number} ⚠️ 告警 — {v.detail}\n      {meta}")
    return "\n".join(lines)


def render_summary(verdicts: list[Verdict], *, repo: str, days: int) -> str:
    """GITHUB_STEP_SUMMARY 表格（含丢失/告警/已移植清单）。"""
    lost = [v for v in verdicts if v.lost]
    warned = [v for v in verdicts if v.status in (WARNING, RESTORED)]
    ok = [v for v in verdicts if v.status == ON_MASTER]
    lines = [
        "## 已合并 PR 到达主干守卫（只报告）",
        "",
        f"- 仓库 `{repo}` ｜ 窗口最近 {days} 天 ｜ merged PR **{len(verdicts)}** 条",
        f"- ✅ 到达主干 {len(ok)} ｜ ⚠️ 告警/已移植 {len(warned)} ｜ ❌ 丢失 **{len(lost)}**",
        "",
    ]
    if lost or warned:
        lines += ["| PR | 判定 | base | head | 说明 |", "|---|---|---|---|---|"]
        for v in lost + warned:
            icon = "❌ 丢失" if v.lost else ("🟡 已移植" if v.status == RESTORED else "⚠️ 告警")
            lines.append(
                f"| #{v.pr.number} | {icon} | {v.pr.base_ref} | `{v.pr.head_sha[:12]}` "
                f"| {v.detail} |"
            )
        lines += [
            "",
            "> 丢失项需人工移植（先例：#2470 → #2471）；已移植项请人工确认移植"
            "完整性；告警项多为 squash 合并的常态。",
        ]
    else:
        lines.append("最近窗口内不存在丢失项。")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="已合并 PR 是否到达主干的守卫（只报告）")
    parser.add_argument("--repo", default=REPO_SLUG, help=f"GitHub 仓库（默认 {REPO_SLUG}）")
    parser.add_argument("--days", type=int, default=7, help="回看窗口（天，默认 7）")
    parser.add_argument("--master-ref", default="origin/master", help="主干引用（默认 origin/master）")
    parser.add_argument("--gh", default="gh", help="gh 可执行文件路径")
    parser.add_argument("--json", action="store_true", dest="as_json", help="以 JSON 输出判定")
    parser.add_argument(
        "--summary",
        action="store_true",
        help="把清单写入 GITHUB_STEP_SUMMARY（存在该环境变量时）",
    )
    args = parser.parse_args(argv)

    prs = fetch_merged_prs(args.repo, days=args.days, gh=args.gh)
    verdicts = classify(
        prs,
        master_ref=args.master_ref,
        is_ancestor=_is_ancestor,
        is_patch_restored=_is_patch_restored,
    )
    lost = [v for v in verdicts if v.lost]

    if args.as_json:
        print(
            json.dumps(
                {
                    "repo": args.repo,
                    "master_ref": args.master_ref,
                    "days": args.days,
                    "checked": len(verdicts),
                    "lost": [
                        {
                            "number": v.pr.number,
                            "title": v.pr.title,
                            "base": v.pr.base_ref,
                            "head": v.pr.head_ref,
                            "head_sha": v.pr.head_sha,
                            "url": v.pr.url,
                            "detail": v.detail,
                        }
                        for v in lost
                    ],
                    "warnings": [
                        {"number": v.pr.number, "base": v.pr.base_ref, "detail": v.detail}
                        for v in verdicts
                        if v.status in (WARNING, RESTORED)
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(
            f"已合并 PR 到达主干守卫：最近 {args.days} 天 merged {len(verdicts)} 条，"
            f"丢失 {len(lost)} 条"
        )
        print(render_text(verdicts))

    if args.summary and os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(render_summary(verdicts, repo=args.repo, days=args.days))

    return 1 if lost else 0


if __name__ == "__main__":
    sys.exit(main())
