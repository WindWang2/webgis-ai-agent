"""Verify same-shard order independence: default vs reversed module order.

Runs one shard's manifest twice through the CI shard command (local -n 2
caliber) — once in default order, once reversed — and compares the
failed/error test sets from both junitxml reports. A shard is
order-independent when the two failure sets are identical (an empty set on
a green shard trivially satisfies this). Cross-worker file assignment
changes together with intra-worker order under ``--dist loadfile``, so a
reversed manifest exercises both dimensions.

Failure-set equality alone is not evidence: an interrupted run or truncated
junitxml can leave both sets empty. The adjudicator therefore refuses when a
pytest exit code is outside {0, 1}, when testcase counts differ, or when they
fall below the manifest's module count (--expected-modules).

Two-order evidence for a full shard takes two full shard runs; use
--compare-only with two pre-recorded junitxml files to re-adjudicate
existing runs without re-executing.

Usage:
    python scripts/check_shard_order_independence.py --shard 4
    python scripts/check_shard_order_independence.py --compare-only \
        --xml-a pass-a.xml --xml-b pass-b.xml --expected-modules 488
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from backend_test_shards import discover_modules, partition_modules  # noqa: E402

PYTEST_CALIBER = [
    "-n", "2", "--dist", "loadfile", "--no-cov",
    "--timeout=180", "--timeout-method=thread",
    "-m", "not perf and not cartography and not real_services",
    "-q", "-rfE",
]


def failing_test_ids(junitxml: Path) -> set[str]:
    """Collect failed/errored test ids from a junitxml report (skips ignored)."""
    failures: set[str] = set()
    for case in ET.parse(junitxml).getroot().iter("testcase"):
        failed = case.find("failure") is not None or case.find("error") is not None
        if failed:
            failures.add(f"{case.attrib['classname']}::{case.attrib['name']}")
    return failures


def _case_count(junitxml: Path) -> int:
    return sum(1 for _ in ET.parse(junitxml).getroot().iter("testcase"))


def run_order(modules: list[str], shard: int, tag: str, log_dir: Path,
              cwd: Path) -> tuple[Path, int, int]:
    """Run one order; returns (junitxml, pytest exit code, manifest module count)."""
    manifest = log_dir / f"shard{shard}-{tag}-targets.txt"
    junitxml = log_dir / f"shard{shard}-{tag}.xml"
    log = log_dir / f"shard{shard}-{tag}.log"
    manifest.write_text("\n".join(modules) + "\n")
    command = [sys.executable, "-m", "pytest", *PYTEST_CALIBER,
               f"--junitxml={junitxml}", f"@{manifest}"]
    with log.open("w") as sink:
        completed = subprocess.run(command, cwd=cwd, stdout=sink,
                                   stderr=subprocess.STDOUT)
    print(f"[{tag}] pytest exit={completed.returncode} modules={len(modules)} log={log}")
    return junitxml, completed.returncode, len(modules)


def compare(xml_a: Path, xml_b: Path, *, exit_a: int | None = None,
            exit_b: int | None = None,
            expected_modules: int | None = None) -> int:
    """Adjudicate two runs; refuses on interrupted runs / truncated reports.

    Failure-set equality alone is not evidence: a worker crash, SIGTERM or a
    truncated junitxml can leave both failure sets empty. Any pytest exit code
    outside {0 (all passed), 1 (tests failed)} is treated as an interrupted
    run; testcase counts must match and cover the manifest's module count.
    """
    problems: list[str] = []
    for tag, code in (("a", exit_a), ("b", exit_b)):
        if code is not None and code not in (0, 1):
            problems.append(f"{tag}: pytest interrupted (exit={code})")
    count_a, count_b = _case_count(xml_a), _case_count(xml_b)
    print(f"a({xml_a.name}) testcases={count_a}")
    print(f"b({xml_b.name}) testcases={count_b}")
    if count_a != count_b:
        problems.append(f"testcase count mismatch: a={count_a} b={count_b}")
    if expected_modules is not None and min(count_a, count_b) < expected_modules:
        problems.append(
            f"testcase count below module count "
            f"(min={min(count_a, count_b)} < modules={expected_modules}) — "
            "report likely truncated or modules collected empty")
    set_a, set_b = failing_test_ids(xml_a), failing_test_ids(xml_b)
    print(f"a({xml_a.name}) failed/errored: {len(set_a)}")
    print(f"b({xml_b.name}) failed/errored: {len(set_b)}")
    only_a, only_b = set_a - set_b, set_b - set_a
    if problems:
        for problem in problems:
            print(f"PROBLEM: {problem}")
        print("ORDER-INDEPENDENCE FAILED: evidence invalid")
        return 2
    if not only_a and not only_b:
        print("ORDER-INDEPENDENCE OK: failure sets identical")
        return 0
    for label, diff in (("only-in-a", only_a), ("only-in-b", only_b)):
        print(f"{label} ({len(diff)}):")
        for test_id in sorted(diff):
            print(f"  {test_id}")
    print("ORDER-INDEPENDENCE FAILED: failure sets differ")
    return 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shard", type=int, choices=range(1, 7))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--log-dir", type=Path,
                        default=Path(tempfile.gettempdir()) / "shard-order-check")
    parser.add_argument("--compare-only", action="store_true",
                        help="compare two existing junitxml files, no pytest run")
    parser.add_argument("--xml-a", type=Path)
    parser.add_argument("--xml-b", type=Path)
    parser.add_argument("--expected-modules", type=int,
                        help="manifest module count both reports must cover "
                             "(guards against truncated/empty collection)")
    args = parser.parse_args()

    if args.compare_only:
        if not (args.xml_a and args.xml_b):
            parser.error("--compare-only requires --xml-a and --xml-b")
        raise SystemExit(compare(args.xml_a, args.xml_b,
                                 expected_modules=args.expected_modules))
    if args.shard is None:
        parser.error("--shard is required unless --compare-only")
    if not (args.root.resolve() == ROOT.resolve()):
        # pytest runs with cwd=ROOT; a foreign --root would make manifest
        # paths (relative to that root) resolve against the wrong tree.
        parser.error("--root is only supported at the repository root")

    modules = partition_modules(discover_modules(args.root))[args.shard - 1]
    if not modules:
        parser.error("Empty shard: refusing pytest's implicit full-suite fallback")
    args.log_dir.mkdir(parents=True, exist_ok=True)
    xml_a, exit_a, modules_n = run_order(modules, args.shard, "a", args.log_dir, ROOT)
    xml_b, exit_b, _ = run_order(list(reversed(modules)), args.shard, "b",
                                 args.log_dir, ROOT)
    raise SystemExit(compare(xml_a, xml_b, exit_a=exit_a, exit_b=exit_b,
                             expected_modules=modules_n))


if __name__ == "__main__":
    main()
