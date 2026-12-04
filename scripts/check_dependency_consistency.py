#!/usr/bin/env python3
"""依赖一致性守护：requirements 约束 vs lock 钉版（P1 基线门禁 2026-12-03）。

断言 requirements.txt 里每个需求都被 requirements.lock 的某个 ``==`` 钉版
满足：缺钉版（missing_pin）或钉版不满足约束（version_conflict）都算冲突，
退出码 1（#1512 依赖上界闸的姊妹闸：bounds 闸管"约束本身"，本闸管
"约束与 lock 一致"）。历史事故：#2345 之前 requirements.txt 的 pypdf
下界（>=7.2.0）与 lock 钉版（7.0.x）漂移，两条 CI 车道以难归因的方式
装错版本。

比对面仅为 requirements.txt vs requirements.lock：lock 由
``uv pip compile requirements.txt`` 生成、只含生产依赖钉版，dev 需求
（requirements-dev.txt）不在 lock 内、不在比对面。

纯标准库（不 import packaging / 不联网 / 不改 lock 与 requirements）——
contract 车道在 ``pip install`` **之前**调用本脚本，届时不能假设任何
第三方包在场。

用法：
    python scripts/check_dependency_consistency.py [requirements [lock]]
缺省对仓库根的 requirements.txt vs requirements.lock；多余参数报错退出 2。
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REQ = REPO_ROOT / "requirements.txt"
DEFAULT_LOCK = REPO_ROOT / "requirements.lock"

# 需求行：name[extras] specifiers ; marker —— name 之后的整段算约束（marker 丢弃）。
_REQ_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*(.*)$")
# lock 行：唯一被采信的形态是 name==version（uv pip compile 产物；
# `    # via ...` 注释行与续行注释一律跳过）。
_LOCK_PIN = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([^\s;#]+)")


@dataclass(frozen=True)
class Issue:
    kind: str                 # "missing_pin" | "version_conflict"
    package: str              # PEP 503 规范化包名
    requirement: str          # 需求侧原始约束（无约束时 "<any>"）
    lock_version: str         # lock 钉版（缺失时 "<absent>"）

    def message(self) -> str:
        if self.kind == "missing_pin":
            return (
                f"{self.package}: requirements 要求 {self.requirement}，"
                f"但 lock 无对应 == 钉版（lock: {self.lock_version}）")
        return (
            f"{self.package}: requirements 约束 {self.requirement} "
            f"与 lock 钉版 {self.lock_version} 冲突")


def canonicalize(name: str) -> str:
    """PEP 503：小写 + 连续 ``-_.`` 归一为 ``-``。"""
    return re.sub(r"[-_.]+", "-", name).lower()


def _strip_continuations(lines: list[str]) -> list[str]:
    """合并行尾 ``\\`` 续行（pip 需求文件语义）。"""
    out: list[str] = []
    buf = ""
    for line in lines:
        if line.rstrip().endswith("\\"):
            buf += line.rstrip()[:-1] + " "
            continue
        out.append(buf + line)
        buf = ""
    if buf:
        out.append(buf)
    return out


def _is_ignored_line(line: str) -> bool:
    stripped = line.strip()
    return (not stripped
            or stripped.startswith("#")
            or stripped.startswith("-")
            )  # -r/-c/--index-url/--hash 等 pip 选项不参与一致性比对


def _version_key(version: str) -> tuple:
    """简化 PEP 440 排序键 ``(release, pre_rank, pre_n, post_n, dev_n)``：

    - release 段丢尾部零（``2.41.0`` == ``2.41``）；
    - pre_rank：final(2) > rc/beta/alpha(0/1) > dev —— ``2.41.0rc1 < 2.41.0``；
    - postN 计入 release 之后（``1.4.1.post1 > 1.4.1``）。
    只覆盖 lock/requirements 里实际出现的形态；无法解析的段按 0 处理。
    """
    v = version.strip().lower().split("+", 1)[0]

    dev_n = 0
    m = re.search(r"(?:[._-]|^)dev\.?(\d*)", v)
    if m:
        dev_n = int(m.group(1) or 0)
        v = v[:m.start()]

    post_n = -1
    m = re.search(r"(?:[._-]|^)post\.?(\d*)", v)
    if m:
        post_n = int(m.group(1) or 0)
        v = v[:m.start()]

    pre_rank, pre_n = 2, 0  # 2 = 正式版
    m = re.search(r"(?:[._-]|^|(?<=\d))(rc|a|b|c|alpha|beta)\.?(\d*)", v)
    if m:
        pre_rank = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "c": 1, "rc": 1}[m.group(1)]
        pre_n = int(m.group(2) or 0)
        v = v[:m.start()]

    nums: list[int] = []
    for seg in re.split(r"[._-]", v):
        if seg:
            nums.append(int(seg) if seg.isdigit() else 0)
    while nums and nums[-1] == 0:
        nums.pop()
    return (tuple(nums), pre_rank, pre_n, post_n, dev_n)


def _release_nums(version: str) -> tuple[int, ...]:
    """原始 release 数字段（不丢尾零）—— ``~=`` 兼容段前缀专用：
    ``~=3.0.0`` 的前缀是 ``(3, 0)``，不能被尾零弹出吞掉。"""
    v = version.strip().lower().split("+", 1)[0]
    for pattern in (r"(?:[._-]|^)dev\.?(\d*)", r"(?:[._-]|^)post\.?(\d*)",
                    r"(?:[._-]|^|(?<=\d))(?:rc|a|b|c|alpha|beta)\.?(\d*)"):
        m = re.search(pattern, v)
        if m:
            v = v[:m.start()]
    nums = []
    for seg in re.split(r"[._-]", v):
        if seg:
            nums.append(int(seg) if seg.isdigit() else 0)
    return tuple(nums)


def _satisfies(lock_version: str, specifiers: str) -> bool:
    """判断 lock 钉版是否满足需求侧约束串（如 ``>=2.0.25,<2.1``）。"""
    lock_key = _version_key(lock_version)
    for op_text in specifiers.split(","):
        op_text = op_text.strip()
        if not op_text:
            continue
        m = re.fullmatch(r"(===|==|!=|>=|<=|>|<|~=)\s*([^\s,]+)", op_text)
        if m is None:
            # 非版本约束（URL/通配等）——按不参与判定处理，避免误报。
            continue
        op, ref = m.groups()
        if op in ("==", "===") and ref.endswith(".*"):
            # ==2.* / ==2.1.* 通配钉版：按原始 release 数字段前缀比较
            prefix = _release_nums(ref[:-2])
            ok = _release_nums(lock_version)[:len(prefix)] == prefix
            if not ok:
                return False
            continue
        ref_key = _version_key(ref.rstrip(".*"))
        if op in ("==", "==="):
            ok = lock_version == ref or lock_key == ref_key
        elif op == "!=":
            ok = not (lock_version == ref or lock_key == ref_key)
        elif op == ">=":
            ok = lock_key >= ref_key
        elif op == "<=":
            ok = lock_key <= ref_key
        elif op == ">":
            ok = lock_key > ref_key
        elif op == "<":
            ok = lock_key < ref_key
        else:  # ~= 兼容发布段：>= ref 且 release 前缀一致（raw 段，不含尾零）
            ref_raw = _release_nums(ref)
            prefix = ref_raw[:-1] if len(ref_raw) > 1 else ref_raw
            ok = (lock_key >= ref_key
                  and _release_nums(lock_version)[:len(prefix)] == prefix)
        if not ok:
            return False
    return True


def _parse_requirements(lines: list[str]) -> dict[str, str]:
    """name（规范化）-> 约束串（无约束记 "<any>"；marker/注释/extras 丢弃）。"""
    reqs: dict[str, str] = {}
    for line in _strip_continuations(lines):
        if _is_ignored_line(line):
            continue
        req_part = line.split(";", 1)[0]           # 丢弃环境标记
        req_part = req_part.split("#", 1)[0]       # 行内注释
        m = _REQ_NAME.match(req_part)
        if m is None:
            continue
        name = canonicalize(m.group(1))
        specifiers = (m.group(3) or "").strip()
        reqs[name] = specifiers if specifiers else "<any>"
    return reqs


def _parse_lock(lines: list[str]) -> dict[str, str]:
    """name（规范化）-> 首个 ``==`` 钉版。"""
    pins: dict[str, str] = {}
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#") or not stripped:
            continue
        m = _LOCK_PIN.match(line)
        if m is None:
            continue
        name = canonicalize(m.group(1))
        pins.setdefault(name, m.group(2))
    return pins


def check(requirements_lines: list[str],
          lock_lines: list[str]) -> list[Issue]:
    """纯函数核心：返回需求未被 lock 满足的全部议题（稳定排序）。"""
    reqs = _parse_requirements(requirements_lines)
    pins = _parse_lock(lock_lines)
    issues: list[Issue] = []
    for name in sorted(reqs):
        spec = reqs[name]
        pin = pins.get(name)
        if pin is None:
            issues.append(Issue("missing_pin", name, spec, "<absent>"))
        elif spec != "<any>" and not _satisfies(pin, spec):
            issues.append(Issue("version_conflict", name, spec, pin))
    return issues


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) > 2:
        print("usage: check_dependency_consistency.py [requirements [lock]]",
              file=sys.stderr)
        return 2
    req_path = Path(args[0]) if len(args) >= 1 else DEFAULT_REQ
    lock_path = Path(args[1]) if len(args) >= 2 else DEFAULT_LOCK
    if not req_path.exists():
        print(f"FAIL: 需求文件不存在：{req_path}", file=sys.stderr)
        return 2
    if not lock_path.exists():
        print(f"FAIL: lock 文件不存在：{lock_path}", file=sys.stderr)
        return 2

    requirements_lines = req_path.read_text(encoding="utf-8").splitlines()
    lock_lines = lock_path.read_text(encoding="utf-8").splitlines()
    issues = check(requirements_lines, lock_lines)
    req_count = len(_parse_requirements(requirements_lines))
    if issues:
        print(f"FAIL: requirements 与 lock 不一致（{len(issues)} 处）：")
        for issue in issues:
            print(f"  - {issue.message()}")
        return 1
    print(f"OK: requirements 与 lock 一致（{req_count} 个需求全部被钉版满足）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
