"""运行对比（ADR-0358 WP3）—— 两次运行的结构化差异（纯只读）。

数据面全部来自既有投影列（``input_refs`` / ``outputs`` / ``state`` /
``code_sha256`` / ``duration_ms``），不新增第二套投影：

- 脚本指纹：``code_sha256`` 相等且非空才算 same（双侧指纹缺席不冒充相同）；
- 变量摘要：只在名称与类型层面比较（state 投影本就不含对象本体）；
- 导入包：名称 + 版本层面比较（state.packages 差集投影）；
- 产物清单：outputs 冻结快照的文件名集合差；
- 耗时：两侧 duration_ms 与 delta（任一缺席如实置 None）。

方向语义：``added`` = 仅 target 有，``removed`` = 仅 source 有。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from app.models.python_exec_run import PythonExecRun


def _input_refs(row: PythonExecRun) -> list[str]:
    raw: list[object] = row.input_refs if isinstance(row.input_refs, list) else []
    return [str(r) for r in raw]


def _artifact_filenames(row: PythonExecRun) -> list[str]:
    raw: list[object] = row.outputs if isinstance(row.outputs, list) else []
    names: list[str] = []
    for item in raw:
        if isinstance(item, dict) and item.get("filename"):
            name = str(item["filename"]).strip()
            if name:
                names.append(name)
    return names


def _variable_types(row: PythonExecRun) -> dict[str, str]:
    raw: dict[str, object] = row.state if isinstance(row.state, dict) else {}
    out: dict[str, str] = {}
    variables = raw.get("variables")
    for item in variables if isinstance(variables, list) else []:
        if isinstance(item, dict) and item.get("name"):
            out[str(item["name"])[:128]] = str(item.get("type") or "")[:64]
    return out


def _package_versions(row: PythonExecRun) -> dict[str, str]:
    raw: dict[str, object] = row.state if isinstance(row.state, dict) else {}
    out: dict[str, str] = {}
    packages = raw.get("packages")
    for item in packages if isinstance(packages, list) else []:
        if isinstance(item, dict) and item.get("name"):
            out[str(item["name"])[:128]] = str(item.get("version") or "")[:64]
    return out


def _set_diff(source: list[str], target: list[str]) -> dict[str, list[str]]:
    s, t = set(source), set(target)
    return {
        "added": sorted(t - s),
        "removed": sorted(s - t),
    }


def build_run_compare(source: PythonExecRun, target: PythonExecRun) -> dict[str, object]:
    """两次运行行 → 对比投影（调用方负责会话归属守卫）。"""
    source_sha = str(source.code_sha256 or "")
    target_sha = str(target.code_sha256 or "")
    source_vars = _variable_types(source)
    target_vars = _variable_types(target)
    variables_added = sorted(set(target_vars) - set(source_vars))
    variables_removed = sorted(set(source_vars) - set(target_vars))
    type_changed = [
        {"name": name, "source_type": source_vars[name], "target_type": target_vars[name]}
        for name in sorted(set(source_vars) & set(target_vars))
        if source_vars[name] != target_vars[name]
    ]
    source_pkgs = _package_versions(source)
    target_pkgs = _package_versions(target)
    packages_added = [
        {"name": name, "version": target_pkgs[name]}
        for name in sorted(set(target_pkgs) - set(source_pkgs))
    ]
    packages_removed = [
        {"name": name, "version": source_pkgs[name]}
        for name in sorted(set(source_pkgs) - set(target_pkgs))
    ]
    version_changed = [
        {"name": name, "source_version": source_pkgs[name], "target_version": target_pkgs[name]}
        for name in sorted(set(source_pkgs) & set(target_pkgs))
        if source_pkgs[name] != target_pkgs[name]
    ]
    source_ms: Optional[int] = source.duration_ms if isinstance(source.duration_ms, int) else None
    target_ms: Optional[int] = target.duration_ms if isinstance(target.duration_ms, int) else None
    delta_ms = (target_ms - source_ms) if (source_ms is not None and target_ms is not None) else None
    return {
        "source_run_id": str(source.id),
        "target_run_id": str(target.id),
        "script": {
            "same": bool(source_sha) and bool(target_sha) and source_sha == target_sha,
            "source_sha256": source_sha,
            "target_sha256": target_sha,
            "source_bytes": int(source.code_bytes or 0),
            "target_bytes": int(target.code_bytes or 0),
            "source_label": str(source.script_label or "<inline>"),
            "target_label": str(target.script_label or "<inline>"),
        },
        "input_refs": _set_diff(_input_refs(source), _input_refs(target)),
        "artifacts": _set_diff(_artifact_filenames(source), _artifact_filenames(target)),
        "variables": {
            "added": variables_added,
            "removed": variables_removed,
            "type_changed": type_changed,
        },
        "packages": {
            "added": packages_added,
            "removed": packages_removed,
            "version_changed": version_changed,
        },
        "duration_ms": {
            "source": source_ms,
            "target": target_ms,
            "delta": delta_ms,
        },
        "status": {"source": str(source.status), "target": str(target.status)},
    }
